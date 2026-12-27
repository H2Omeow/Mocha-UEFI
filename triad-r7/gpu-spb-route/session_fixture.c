/* Host-only. WDF objects model two driver domains. Final file close belongs to
 * the last reference, so a leaked Connect reference suppresses Disconnect. */
#define _POSIX_C_SOURCE 200809L
#include "session.h"
#include "../gpu-pmic-connection/open.h"
#include "../gpu-smps45-state/spb_read.h"
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(e) do { if (!(e)) { fprintf(stderr,"session_fixture:%d: %s\n",__LINE__,#e); abort(); } } while (0)
#define PT(e) CHECK((e) == 0)
struct WDFDEVICE__ { void *context; };
struct _FILE_OBJECT { SPBTARGET target; atomic_uint refs; };
struct WDFFILEOBJECT__ { WDFDEVICE controller; PFILE_OBJECT file; };
struct SPBTARGET__ {
    struct WDFFILEOBJECT__ wrapper;
    struct _FILE_OBJECT file;
    const WCHAR *tag;
    int connected;
};
struct WDFIOTARGET__ { SPBTARGET target; PFILE_OBJECT reported; };
static struct WDFDEVICE__ child, host;
static SPB_CONTROLLER_CONFIG config = { .Size = sizeof(config) };
static WDF_PNPPOWER_EVENT_CALLBACKS power = { .Size = sizeof(power) };
static MOCHA_SPB_SESSION session;
static MOCHA_PMIC_REQUEST ticket;
static int list;
static const unsigned char wire[] = { MOCHA_TEST_CRS_BYTES };
static const WCHAR tag[] = {'0','0','0','0','7','1','5','3','a','1','b','2','c','3','d','4',0};
static const WCHAR other_tag[] = {'0','0','0','0','7','1','5','3','a','1','b','2','c','3','d','5',0};
static const MOCHA_PMIC_BINDING binding = {{&child,&host,0,0}, &list, 0xa1b2c3d4,0x7153,
    SmpsBusBase,0x100,SmpsRegisterBytes,wire,sizeof(wire)};
static struct SPBTARGET__ targets[32];
static struct WDFIOTARGET__ io;
static PFILE_OBJECT report_other, keep, release_in_read;
static const WCHAR *next_tag;
static atomic_uint refs, derefs, opens, closes, disconnects, reads, drops, publications;
static unsigned next, byte;
static int keep_open, fail_byte = -1;
static const MOCHA_SMPS45_VIEW zero = {0}, good = {2,3,1,1,19,1,1260000};

enum { NoPause, AtConnect, AtRead, AtClose };
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
static int pause_at, paused, proceed, draining, joining, force_timeout;
static _Thread_local int worker;
static void checkpoint(int where)
{
    PT(pthread_mutex_lock(&gate));
    if (worker && where == pause_at && !paused) {
        paused = 1;
        PT(pthread_cond_broadcast(&changed));
        while (!proceed) PT(pthread_cond_wait(&changed,&gate));
    }
    PT(pthread_mutex_unlock(&gate));
}
static void await(int *flag)
{
    PT(pthread_mutex_lock(&gate));
    while (!*flag) PT(pthread_cond_wait(&changed,&gate));
    PT(pthread_mutex_unlock(&gate));
}
static void resume(void)
{
    PT(pthread_mutex_lock(&gate)); proceed = 1;
    PT(pthread_cond_broadcast(&changed)); PT(pthread_mutex_unlock(&gate));
}
void KeInitializeMutex(KMUTEX *m, unsigned level) { CHECK(!level); PT(pthread_mutex_init(m,NULL)); }
int KeWaitForMutexObject(KMUTEX *m, int reason, int mode, int alertable, LARGE_INTEGER *t)
{ CHECK(reason == Executive && mode == KernelMode && !alertable && !t); return pthread_mutex_lock(m); }
int KeReleaseMutex(KMUTEX *m, int wait) { CHECK(!wait); return pthread_mutex_unlock(m); }
void ExInitializeFastMutex(FAST_MUTEX *m) { PT(pthread_mutex_init(m,NULL)); }
void ExAcquireFastMutex(FAST_MUTEX *m) { PT(pthread_mutex_lock(m)); }
void ExReleaseFastMutex(FAST_MUTEX *m) { PT(pthread_mutex_unlock(m)); }
void KeInitializeEvent(KEVENT *e, int kind, int initial)
{ CHECK(kind == NotificationEvent); PT(pthread_mutex_init(&e->lock,NULL)); PT(pthread_cond_init(&e->changed,NULL)); e->signaled = initial; }
void KeClearEvent(KEVENT *e)
{ PT(pthread_mutex_lock(&e->lock)); e->signaled=0; PT(pthread_mutex_unlock(&e->lock)); }
int KeSetEvent(KEVENT *e, int inc, int wait)
{
    CHECK(!inc && !wait); PT(pthread_mutex_lock(&e->lock)); e->signaled=1;
    PT(pthread_cond_broadcast(&e->changed)); PT(pthread_mutex_unlock(&e->lock)); return 0;
}
NTSTATUS KeWaitForSingleObject(void *object, int reason, int mode, int alertable, LARGE_INTEGER *timeout)
{
    KEVENT *e = object;
    CHECK(reason == Executive && mode == KernelMode && !alertable);
    PT(pthread_mutex_lock(&gate));
    if (e == &session.Power.Idle) {
        CHECK(timeout && timeout->QuadPart == -10000LL*PmicMaxDrainMs);
        if (force_timeout) { force_timeout=0; PT(pthread_mutex_unlock(&gate)); return STATUS_TIMEOUT; }
        draining = 1;
    } else { CHECK(e == &session.Stopped && !timeout); joining = 1; }
    PT(pthread_cond_broadcast(&changed)); PT(pthread_mutex_unlock(&gate));
    PT(pthread_mutex_lock(&e->lock));
    while (!e->signaled) PT(pthread_cond_wait(&e->changed,&e->lock));
    PT(pthread_mutex_unlock(&e->lock)); return STATUS_SUCCESS;
}
static unsigned context_attempts;
void *MochaHostContext(WDFDEVICE d) { return d->context; }
NTSTATUS WdfObjectAllocateContext(WDFDEVICE d, WDF_OBJECT_ATTRIBUTES *a, void **out)
{
    ++context_attempts;
    if (d->context) { *out = d->context; return (NTSTATUS)0x40000000u; } /* STATUS_OBJECT_NAME_EXISTS */
    d->context = *out = calloc(1,a->bytes); CHECK(*out); return STATUS_SUCCESS;
}
WDFFILEOBJECT SpbTargetGetFileObject(SPBTARGET t) { return &t->wrapper; }
WDFDEVICE WdfFileObjectGetDevice(WDFFILEOBJECT f) { return f->controller; }
PFILE_OBJECT WdfFileObjectWdmGetFileObject(WDFFILEOBJECT f) { return f->file; }
void SpbTargetGetConnectionParameters(SPBTARGET t, SPB_CONNECTION_PARAMETERS *p)
{ CHECK(p->Size == sizeof(*p)); checkpoint(AtConnect); p->ConnectionTag=t->tag; }

static void put(PFILE_OBJECT f)
{
    unsigned before = atomic_fetch_sub(&f->refs,1);
    CHECK(before);
    if (before == 1 && f->target->connected) {
        f->target->connected=0; ++disconnects;
        config.EvtSpbTargetDisconnect(f->target->wrapper.controller,f->target);
    }
}
intptr_t ObReferenceObject(void *obj)
{ PFILE_OBJECT f=obj; CHECK(atomic_fetch_add(&f->refs,1)>0); ++refs; return 0; }
intptr_t ObDereferenceObject(void *obj) { ++derefs; put(obj); return 0; }
static SPBTARGET create(const WCHAR *connection_tag)
{
    CHECK(next < sizeof(targets)/sizeof(targets[0]));
    SPBTARGET t=&targets[next++];
    t->wrapper=(struct WDFFILEOBJECT__){&host,&t->file}; t->tag=connection_tag;
    t->file.target=t; atomic_store(&t->file.refs,1);
    NTSTATUS status=config.EvtSpbTargetConnect(&host,t);
    if (status != STATUS_SUCCESS) { CHECK(status == STATUS_SHARING_VIOLATION); put(&t->file); return NULL; }
    t->connected=1;
    return t;
}
int MochaPmicOpenAssigned(void *d, void *l, unsigned low, unsigned high, void **out)
{
    CHECK(d==&child && l==&list && low==binding.IdLow && high==binding.IdHigh && !io.target);
    SPBTARGET t=create(next_tag ? next_tag : tag);
    if (!t) return 0;
    io=(struct WDFIOTARGET__){t, report_other ? report_other : &t->file};
    if (keep_open) { CHECK(!keep); keep=&t->file; atomic_fetch_add(&keep->refs,1); }
    *out=&io; ++opens; byte=0; return 1;
}
WDFDEVICE WdfIoTargetGetDevice(WDFIOTARGET t) { CHECK(t==&io && io.target); return &child; }
PFILE_OBJECT WdfIoTargetWdmGetTargetFileObject(WDFIOTARGET t) { CHECK(t==&io && io.target); return t->reported; }
void MochaPmicCloseAssigned(void *t)
{
    CHECK(t==&io && io.target); checkpoint(AtClose);
    PFILE_OBJECT f=&io.target->file; io.target=NULL; ++closes; put(f);
}
int MochaSmps45ReadByte(void *target, unsigned reg, unsigned char *out)
{
    static const unsigned regs[]={0x44,0x28,0x2b,0x2b,0x28,0x44};
    static const unsigned char data[]={1,0x76,0x93,0x93,0x76,1};
    CHECK(target==&io && io.target && io.reported==&io.target->file && byte<6 && reg==regs[byte]);
    CHECK(atomic_load(&io.target->file.refs)>=2);
    checkpoint(AtRead);
    if (release_in_read) {
        put(release_in_read); release_in_read=NULL;
        CHECK(session.Target==io.target && session.File==io.reported);
    }
    ++reads; *out=data[byte]; return (int)byte++ != fail_byte;
}
static void drop(void *cookie, const MOCHA_PMIC_REQUEST *r)
{
    CHECK(cookie==&session && r->Client==&child && r->Controller==&host && !io.target);
    MOCHA_PMIC_REQUEST rejected={0};
    CHECK(!MochaSpbPublish(&session,&binding,drop,&session,&rejected)); ++drops;
}
static void publish(void)
{ CHECK(MochaSpbPublish(&session,&binding,drop,&session,&ticket)); ++publications; }
static void enter(void)
{ CHECK(power.EvtDeviceD0Entry(&child,0)==0 && power.EvtDeviceD0Entry(&host,0)==0); publish(); }
static void observe(const MOCHA_PMIC_REQUEST *r, int expected)
{
    MOCHA_SMPS45_VIEW out=good;
    int result=MochaPmicSampleSession(&session,r,&out);
    CHECK(result==expected && !memcmp(&out,expected==SmpsObserved ? &good : &zero,sizeof(out)));
}
static void *sample_thread(void *expected) { worker=1; observe(&ticket,*(int*)expected); return NULL; }
static void *exit_thread(void *device) { CHECK(power.EvtDeviceD0Exit(device,0)==0); return NULL; }
static void *external_connect(void *out) { worker=1; *(SPBTARGET*)out=create(tag); return NULL; }
static void race(int point, WDFDEVICE first, WDFDEVICE second, int expected)
{
    pthread_t sampler, a, b;
    pause_at=point; paused=proceed=draining=joining=0; force_timeout=1;
    unsigned before=drops;
    PT(pthread_create(&sampler,NULL,sample_thread,&expected)); await(&paused);
    PT(pthread_create(&a,NULL,exit_thread,first)); await(&draining);
    PT(pthread_create(&b,NULL,exit_thread,second)); await(&joining);
    CHECK(drops==before && session.Target==NULL && session.File==NULL);
    observe(&ticket,PmicSampleUnavailable);
    resume(); PT(pthread_join(sampler,NULL)); PT(pthread_join(a,NULL)); PT(pthread_join(b,NULL));
    CHECK(drops==before+1 && !force_timeout); pause_at=NoPause;
}
int main(void)
{
    MochaSpbSessionInit(&session);
    CHECK(!MochaSpbConfigurePower(&power) && !MochaSpbConfigureTargets(&config));
    CHECK(MochaSpbConfigurePower(&power)<0 && MochaSpbConfigureTargets(&config)<0);
    CHECK(!MochaSpbAttach(&session,&host,MochaSpbHost) && !MochaSpbAttach(&session,&child,MochaSpbChild));
    /* A rejected role must not consume a fresh device's only typed context. */
    MOCHA_SPB_SESSION retry, third;
    struct WDFDEVICE__ rejected = {0};
    MochaSpbSessionInit(&retry); MochaSpbSessionInit(&third);
    CHECK(MochaSpbAttach(&session,&rejected,MochaSpbHost) == STATUS_INVALID_DEVICE_STATE);
    CHECK(!rejected.context && !MochaSpbGetSession(&rejected));
    CHECK(!MochaSpbAttach(&retry,&rejected,MochaSpbHost));
    CHECK(retry.Controller == &rejected && MochaSpbGetSession(&rejected) == &retry);
    CHECK(MochaSpbAttach(&third,&rejected,MochaSpbHost) == STATUS_INVALID_DEVICE_STATE);
    CHECK(!third.Controller && MochaSpbGetSession(&rejected) == &retry);
    unsigned attempts = context_attempts;
    CHECK(!retry.Child);
    CHECK(MochaSpbAttach(&retry,&rejected,MochaSpbChild) == STATUS_INVALID_DEVICE_STATE);
    CHECK(!retry.Child && retry.Controller == &rejected && context_attempts == attempts);
    free(rejected.context);
    CHECK(!MochaSpbPublish(&session,&binding,drop,&session,&ticket));
    enter(); observe(&ticket,SmpsObserved); CHECK(!session.Target && !session.File);
    SPBTARGET foreign=create(other_tag); CHECK(foreign && !session.Target);
    report_other=&foreign->file; unsigned before=reads; observe(&ticket,PmicSampleRouteRejected);
    CHECK(reads==before && !session.Target); report_other=NULL; put(&foreign->file);
    SPBTARGET occupied=create(tag); CHECK(occupied && session.Target==occupied);
    observe(&ticket,PmicSampleRouteRejected); CHECK(reads==before && session.Target==occupied); put(&occupied->file);
    next_tag=other_tag; observe(&ticket,PmicSampleRouteRejected); CHECK(reads==before); next_tag=NULL;
    for (int i=0;i<6;++i) { fail_byte=i; observe(&ticket,SmpsReadFailed); CHECK(!session.Target); }
    fail_byte=-1;
    keep_open=1; observe(&ticket,SmpsObserved); keep_open=0;
    CHECK(keep && keep->refs==1 && session.Target==keep->target);
    MOCHA_PMIC_REQUEST old=ticket;
    CHECK(!power.EvtDeviceD0Exit(&host,0)); CHECK(!session.Target && !session.File);
    CHECK(!MochaSpbPublish(&session,&binding,drop,&session,&ticket));
    CHECK(!power.EvtDeviceD0Entry(&host,0)); publish();
    observe(&old,PmicSampleStale); release_in_read=keep; keep=NULL; observe(&ticket,SmpsObserved);
    CHECK(!release_in_read && !session.Target);
    race(AtRead,&child,&host,SmpsObserved); enter();
    race(AtClose,&host,&child,SmpsObserved); enter();
    race(AtConnect,&host,&child,PmicSampleRouteRejected); enter();
    /* External create saw the old epoch, then stopped in the provider. */
    pthread_t stale; SPBTARGET delayed=NULL;
    pause_at=AtConnect; paused=proceed=0; PT(pthread_create(&stale,NULL,external_connect,&delayed)); await(&paused);
    CHECK(!power.EvtDeviceD0Exit(&child,0) && !power.EvtDeviceD0Entry(&child,0)); publish();
    resume(); PT(pthread_join(stale,NULL)); CHECK(delayed && !session.Target); put(&delayed->file);
    pause_at=NoPause; observe(&ticket,SmpsObserved); CHECK(!power.EvtDeviceD0Exit(&host,0));
    CHECK(refs==derefs && opens==closes && drops==publications && !session.Target && !session.File);
    for (unsigned i=0;i<next;++i) CHECK(!targets[i].file.refs && !targets[i].connected);
    printf("{\"attach_cases\":4,\"dual_exit_races\":3,\"forced_wait_timeouts\":3,\"old_close_during_new_read\":1,"
           "\"connect_across_epoch\":1,\"read_faults\":6,\"opens\":%u,\"closes\":%u,"
           "\"references\":%u,\"dereferences\":%u,\"disconnects\":%u,\"reads\":%u,\"drops\":%u}\n",
           opens,closes,refs,derefs,disconnects,reads,drops);
    free(child.context); free(host.context); return 0;
}

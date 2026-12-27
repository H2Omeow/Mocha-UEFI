/* Offline only: the real rundown, sampler and decoder call these host boundaries. */
#define _POSIX_C_SOURCE 200809L
#include "rundown.h"
#include "../gpu-pmic-connection/open.h"
#include "../gpu-smps45-state/spb_read.h"
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

/* Time bounds diagnose a lost rendezvous; no test depends on elapsed time. */
enum { WatchdogMs = 8000 };
static int point = -1, fail_read = -1;
static void fail(const char *expr, int line, int code)
{
    fprintf(stderr, "host_fixture:%d: %s (error=%d, point=%d, fail_read=%d)\n",
            line, expr, code, point, fail_read);
    _Exit(EXIT_FAILURE);
}
#define CHECK(e) do { if (!(e)) fail(#e, __LINE__, 0); } while (0)
#define PT(e) do { int err_ = (e); if (err_) fail(#e, __LINE__, err_); } while (0)

static struct timespec deadline(clockid_t clock_id, int64_t ns)
{
    struct timespec t;
    CHECK(clock_gettime(clock_id, &t) == 0);
    t.tv_sec += (time_t)(ns / 1000000000LL);
    t.tv_nsec += (long)(ns % 1000000000LL);
    if (t.tv_nsec >= 1000000000L) { ++t.tv_sec; t.tv_nsec -= 1000000000L; }
    return t;
}

static void lock(pthread_mutex_t *m)
{
    struct timespec end = deadline(CLOCK_REALTIME, WatchdogMs * 1000000LL);
    PT(pthread_mutex_timedlock(m, &end));
}
static void unlock(pthread_mutex_t *m) { PT(pthread_mutex_unlock(m)); }
static void notify(pthread_cond_t *c) { PT(pthread_cond_broadcast(c)); }
static void init_cond(pthread_cond_t *c)
{
    pthread_condattr_t a;
    PT(pthread_condattr_init(&a));
    PT(pthread_condattr_setclock(&a, CLOCK_MONOTONIC));
    PT(pthread_cond_init(c, &a));
    PT(pthread_condattr_destroy(&a));
}
static void await_flag(pthread_cond_t *c, pthread_mutex_t *m, const int *flag)
{
    struct timespec end = deadline(CLOCK_MONOTONIC, WatchdogMs * 1000000LL);
    while (!*flag) PT(pthread_cond_timedwait(c, m, &end));
}

void ExInitializeFastMutex(FAST_MUTEX *m) { PT(pthread_mutex_init(m, NULL)); }
void ExAcquireFastMutex(FAST_MUTEX *m) { lock(m); }
void ExReleaseFastMutex(FAST_MUTEX *m) { unlock(m); }

void KeInitializeEvent(KEVENT *e, int type, int initial)
{
    CHECK(type == NotificationEvent && (initial == TRUE || initial == FALSE));
    PT(pthread_mutex_init(&e->lock, NULL));
    init_cond(&e->changed);
    e->signaled = initial;
    e->parked = e->timeouts = e->wakeups = 0;
    e->hold_timeout = e->at_timeout = e->return_timeout = 0;
}
void KeClearEvent(KEVENT *e)
{
    lock(&e->lock);
    e->signaled = 0;
    unlock(&e->lock);
}
int KeSetEvent(KEVENT *e, int increment, int wait)
{
    int was;
    CHECK(increment == IO_NO_INCREMENT && wait == FALSE);
    lock(&e->lock);
    was = e->signaled;
    e->signaled = 1; /* NotificationEvent stays signaled until explicitly cleared. */
    notify(&e->changed);
    unlock(&e->lock);
    return was;
}
NTSTATUS KeWaitForSingleObject(void *object, int reason, int mode, int alertable,
                               LARGE_INTEGER *timeout)
{
    KEVENT *e = object;
    NTSTATUS result = STATUS_SUCCESS;
    CHECK(e && reason == Executive && mode == KernelMode && !alertable && timeout);
    int64_t ticks = timeout->QuadPart;
    CHECK(ticks <= 0 && ticks >= -10000LL * PmicMaxDrainMs);
    struct timespec end = deadline(CLOCK_MONOTONIC, -ticks * 100);
    lock(&e->lock);
    if (!e->signaled) {
        ++e->parked;
        notify(&e->changed);
        while (!e->signaled) {
            int err = ticks ? pthread_cond_timedwait(&e->changed, &e->lock, &end) : ETIMEDOUT;
            if (err == ETIMEDOUT && !e->signaled) { result = STATUS_TIMEOUT; break; }
            if (err != ETIMEDOUT) PT(err);
        }
        --e->parked;
        if (result == STATUS_SUCCESS) ++e->wakeups;
        else {
            ++e->timeouts;
            if (e->hold_timeout) {
                /* Already timed out: let unpin/SetEvent run before returning that status. */
                e->at_timeout = 1;
                notify(&e->changed);
                await_flag(&e->changed, &e->lock, &e->return_timeout);
            }
        }
    }
    unlock(&e->lock);
    return result;
}

/* The tokens are ordinary C objects. Values resembling addresses are compared
 * as integers only. Each successful open gets its own synthetic target object. */
enum { NoPause = -1, AtOpen, AtRead, Six = 6, AtClose = AtRead + Six };
static const unsigned char route[] = {
    0x8e,0x19,0,2,0,1,2,0,0,1,6,0,0x80,0x1a,6,0,0x58,0,
    0x5c,'_','S','B','.','I','2','C','5',0
};
_Static_assert(sizeof(route) == PmicRouteBytes, "full synthetic child route");
static const unsigned char regs[Six]  = {0x44,0x28,0x2b,0x2b,0x28,0x44};
static const unsigned char bytes[Six] = {0x01,0x76,0x93,0x93,0x76,0x01};
static const MOCHA_SMPS45_VIEW good = {2,3,1,1,19,1,1260000}, zero = {0};
static int client, controller, list, other, other_bus;
static MOCHA_PMIC_RUNDOWN state;
static const MOCHA_PMIC_REQUEST sentinel = {&other, &other_bus, 17, 23};
static MOCHA_PMIC_BINDING binding(const unsigned char *wire)
{
    MOCHA_PMIC_BINDING b = {{&client,&controller,0,0}, &list, 0xa1b2u,0x8badf00du,
                            0x7000d000u,0x100,1,wire,sizeof(route)};
    return b;
}
static int same_ticket(const MOCHA_PMIC_REQUEST *a, const MOCHA_PMIC_REQUEST *b)
{
    return a->Client == b->Client && a->Controller == b->Controller &&
           a->EpochLow == b->EpochLow && a->EpochHigh == b->EpochHigh;
}
static int same_view(const MOCHA_SMPS45_VIEW *a, const MOCHA_SMPS45_VIEW *b)
{
    return a->ActiveMode == b->ActiveMode && a->StatusField == b->StatusField &&
           a->SleepMode == b->SleepMode && a->RoofFloor == b->RoofFloor &&
           a->Selector == b->Selector && a->DoubleRange == b->DoubleRange &&
           a->NominalUv == b->NominalUv;
}

enum { CallerOwns, SessionOwns, Released };
struct hold { MOCHA_PMIC_REQUEST ticket; int owner; unsigned drops; };
struct counts { unsigned opens, reads, closes, drops; };
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed;
static struct counts io;
static struct hold *active;
static int targets[64], *live, inside, arrived, resume_io;
static unsigned next_byte;

static struct counts snapshot(void)
{
    lock(&gate);
    struct counts c = io;
    unlock(&gate);
    return c;
}
static void checkpoint(int stage) /* called inside a board callback, gate locked */
{
    CHECK(!inside && active && active->owner == SessionOwns);
    inside = 1;
    if (stage == point) {
        CHECK(!arrived);
        arrived = 1;
        notify(&changed);
        await_flag(&changed, &gate, &resume_io);
    }
    CHECK(active && active->owner == SessionOwns);
}
int MochaPmicOpenAssigned(void *device, void *translated, unsigned low, unsigned high, void **out)
{
    lock(&gate);
    CHECK(device == &client && translated == &list && low == 0xa1b2u && high == 0x8badf00du);
    CHECK(out && !*out && !live && io.opens < sizeof(targets)/sizeof(targets[0]));
    checkpoint(AtOpen);
    live = &targets[io.opens++];
    *out = live;
    next_byte = 0;
    inside = 0;
    unlock(&gate);
    return 1;
}
int MochaSmps45ReadByte(void *target, unsigned reg, unsigned char *out)
{
    lock(&gate);
    unsigned i = next_byte++;
    CHECK(out && live && target == live && i < Six && reg == regs[i]);
    checkpoint(AtRead + (int)i);
    ++io.reads;
    int ok = (int)i != fail_read;
    if (ok) *out = bytes[i];
    inside = 0;
    unlock(&gate);
    return ok;
}
void MochaPmicCloseAssigned(void *target)
{
    lock(&gate);
    CHECK(live && target == live && next_byte == (unsigned)(fail_read < 0 ? Six : fail_read + 1));
    checkpoint(AtClose);
    live = NULL;
    ++io.closes;
    inside = 0;
    unlock(&gate);
}

static void drop(void *cookie, const MOCHA_PMIC_REQUEST *retired);
static void refused(const MOCHA_PMIC_BINDING *b, MOCHA_PMIC_DROP callback)
{
    struct hold candidate = {0}; /* Caller owns this independent hold. */
    MOCHA_PMIC_REQUEST t = sentinel;
    CHECK(MochaPmicPublish(&state, b, callback, &candidate, &t) == 0);
    CHECK(same_ticket(&t, &sentinel) && candidate.owner == CallerOwns && !candidate.drops);
}
static void refuse_good(void)
{
    MOCHA_PMIC_BINDING b = binding(route);
    refused(&b, drop);
}
static void drop(void *cookie, const MOCHA_PMIC_REQUEST *retired)
{
    struct hold *h = cookie;
    lock(&gate);
    CHECK(h && h == active && h->owner == SessionOwns && !h->drops);
    CHECK(retired && same_ticket(retired, &h->ticket));
    CHECK(!inside && !live && io.opens == io.closes);
    unlock(&gate);

    refuse_good(); /* Reentry also catches a callback mistakenly made under Guard. */
    CHECK(MochaPmicDrain(&state, retired, 0) == PmicDrainRefused);
    lock(&gate);
    h->owner = Released;
    ++h->drops;
    ++io.drops;
    active = NULL;
    unlock(&gate);
    refuse_good(); /* Still cannot publish until the entire callback returns. */
}
static void publish(struct hold *h)
{
    /* Stable, writable caller storage; poisoning it after transfer detects borrowing. */
    static unsigned char source_wire[sizeof(route)];
    static MOCHA_PMIC_BINDING source;
    MOCHA_PMIC_REQUEST t = sentinel;
    memcpy(source_wire, route, sizeof(route));
    source = binding(source_wire);
    CHECK(h->owner == CallerOwns && !h->drops && !active);
    CHECK(MochaPmicPublish(&state, &source, drop, h, &t) == 1);
    CHECK(t.Client == &client && t.Controller == &controller && (t.EpochLow || t.EpochHigh));
    h->ticket = t;
    h->owner = SessionOwns;
    active = h;
    source = (MOCHA_PMIC_BINDING){0};
    memset(source_wire, 0xa5, sizeof(source_wire));
}
static void denied_sample(const MOCHA_PMIC_REQUEST *ticket)
{
    MOCHA_SMPS45_VIEW view = good; /* A previous nonzero observation must not leak out. */
    struct counts before = snapshot();
    CHECK(MochaPmicRundownSample(&state, ticket, &view) != SmpsObserved);
    CHECK(same_view(&view, &zero));
    struct counts after = snapshot();
    CHECK(after.opens == before.opens && after.reads == before.reads && after.closes == before.closes);
}
static void bad_ticket(const MOCHA_PMIC_REQUEST *t)
{
    denied_sample(t);
    CHECK(!MochaPmicSeal(&state, t));
    CHECK(MochaPmicDrain(&state, t, 0) == PmicDrainRefused);
}
static void malformed(void)
{
    MOCHA_PMIC_BINDING b = binding(route);
    refused(NULL, drop);
    refused(&b, NULL);
#define BAD(member, value) do { b = binding(route); b.member = (value); refused(&b, drop); } while (0)
    BAD(Current.Client, NULL); BAD(Current.Controller, NULL); BAD(Current.Controller, &client);
    BAD(Current.EpochLow, 1); BAD(Current.EpochHigh, 1); BAD(Translated, NULL);
    BAD(ControllerBase, 0x7000c000u); BAD(ControllerLength, 0xff); BAD(RegisterBytes, 2);
    BAD(Descriptor, NULL); BAD(DescriptorBytes, sizeof(route)-1); BAD(DescriptorBytes, sizeof(route)+1);
#undef BAD
    b = binding(route); b.IdLow = b.IdHigh = 0; refused(&b, drop);
    unsigned char damaged[sizeof(route)];
    b = binding(damaged);
    for (unsigned i = 0; i < sizeof(route); ++i) {
        memcpy(damaged, route, sizeof(route)); damaged[i] ^= 1;
        refused(&b, drop);
    }
    CHECK(!active && !io.drops);
}

struct call { MOCHA_PMIC_REQUEST t; MOCHA_SMPS45_VIEW view; unsigned ms; int result, done; };
static void complete(struct call *c)
{
    lock(&gate); c->done = 1; notify(&changed); unlock(&gate);
}
static void *sample_thread(void *arg)
{
    struct call *c = arg;
    c->result = MochaPmicRundownSample(&state, &c->t, &c->view);
    complete(c);
    return NULL;
}
static void *drain_thread(void *arg)
{
    struct call *c = arg;
    c->result = MochaPmicDrain(&state, &c->t, c->ms);
    complete(c);
    return NULL;
}
static void finish(pthread_t thread, struct call *c)
{
    lock(&gate); await_flag(&changed, &gate, &c->done); unlock(&gate);
    PT(pthread_join(thread, NULL)); /* Nothing in the worker can block after complete(). */
}
static void wait_parked(KEVENT *e, int late)
{
    struct timespec end = deadline(CLOCK_MONOTONIC, WatchdogMs * 1000000LL);
    lock(&e->lock);
    while (late ? !e->at_timeout : !e->parked) PT(pthread_cond_timedwait(&e->changed, &e->lock, &end));
    unlock(&e->lock);
}

static void interleave(int stage, int fault, int late)
{
    struct hold h = {0};
    pthread_t sampler, waiter;
    struct counts before = snapshot();
    point = stage; fail_read = fault;
    arrived = resume_io = 0;
    publish(&h);
    struct call sample = {.t = h.ticket, .view = good};
    struct call drain = {.t = h.ticket, .ms = late ? 2 : PmicMaxDrainMs};
    MOCHA_PMIC_REQUEST wrong = h.ticket; wrong.Controller = &other_bus;

    PT(pthread_create(&sampler, NULL, sample_thread, &sample));
    lock(&gate); await_flag(&changed, &gate, &arrived); unlock(&gate);
    denied_sample(&h.ticket); /* Exclusive even before Seal. */
    CHECK(MochaPmicDrain(&state, &h.ticket, 0) == PmicDrainRefused);
    refuse_good();
    CHECK(MochaPmicSeal(&state, &h.ticket) == 1);
    bad_ticket(&wrong);
    denied_sample(&h.ticket);
    refuse_good();
    CHECK(MochaPmicDrain(&state, &h.ticket, PmicMaxDrainMs + 1u) == PmicDrainRefused);
    CHECK(MochaPmicDrain(&state, &h.ticket, 0) == PmicDrainPending);
    unsigned timeouts = state.Idle.timeouts, wakes = state.Idle.wakeups;
    CHECK(MochaPmicDrain(&state, &h.ticket, 2) == PmicDrainPending);
    CHECK(state.Idle.timeouts == timeouts + 1 && h.owner == SessionOwns && !h.drops);

    state.Idle.hold_timeout = late;
    state.Idle.at_timeout = state.Idle.return_timeout = 0;
    PT(pthread_create(&waiter, NULL, drain_thread, &drain));
    wait_parked(&state.Idle, late);
    CHECK(MochaPmicDrain(&state, &h.ticket, 0) == PmicDrainRefused);
    denied_sample(&h.ticket);
    refuse_good();
    lock(&gate); CHECK(active == &h && !h.drops); resume_io = 1; notify(&changed); unlock(&gate);
    finish(sampler, &sample);
    if (late) {
        CHECK(h.owner == SessionOwns && !h.drops && !live);
        lock(&state.Idle.lock);
        state.Idle.return_timeout = 1; notify(&state.Idle.changed);
        unlock(&state.Idle.lock);
    }
    finish(waiter, &drain);
    CHECK(sample.result == (fault < 0 ? SmpsObserved : SmpsReadFailed));
    CHECK(same_view(&sample.view, fault < 0 ? &good : &zero));
    if (late) {
        CHECK(drain.result == PmicDrainPending && h.owner == SessionOwns && !h.drops);
        denied_sample(&h.ticket); refuse_good();
        CHECK(MochaPmicDrain(&state, &h.ticket, 0) == PmicDrained);
    } else {
        CHECK(drain.result == PmicDrained && state.Idle.wakeups == wakes + 1);
    }
    CHECK(!active && h.owner == Released && h.drops == 1);
    CHECK(io.opens == before.opens + 1 && io.closes == before.closes + 1 && io.drops == before.drops + 1);
    CHECK(io.reads == before.reads + (unsigned)(fault < 0 ? Six : fault + 1));
    bad_ticket(&h.ticket);
    point = NoPause; fail_read = -1; state.Idle.hold_timeout = 0;
}

static void reissue(void)
{
    struct hold first = {0}, second = {0};
    publish(&first);
    CHECK(MochaPmicSeal(&state, &first.ticket) == 1);
    CHECK(MochaPmicDrain(&state, &first.ticket, 0) == PmicDrained);
    publish(&second);
    CHECK(first.ticket.Client == second.ticket.Client && first.ticket.Controller == second.ticket.Controller);
    CHECK(first.ticket.EpochLow != second.ticket.EpochLow || first.ticket.EpochHigh != second.ticket.EpochHigh);
    MOCHA_PMIC_REQUEST wrong[] = {first.ticket, second.ticket, second.ticket, second.ticket, second.ticket, second.ticket};
    wrong[1].Client = &other; wrong[2].Controller = &other_bus;
    wrong[3].EpochLow ^= 0x80000000u; wrong[4].EpochHigh ^= 0x80000000u;
    wrong[5].EpochLow = wrong[5].EpochHigh = 0;
    bad_ticket(NULL);
    for (unsigned i = 0; i < sizeof(wrong)/sizeof(wrong[0]); ++i) bad_ticket(&wrong[i]);
    MOCHA_SMPS45_VIEW v = {0};
    CHECK(MochaPmicRundownSample(&state, &second.ticket, &v) == SmpsObserved && same_view(&v, &good));
    CHECK(MochaPmicSeal(&state, &second.ticket) == 1);
    for (unsigned i = 0; i < sizeof(wrong)/sizeof(wrong[0]); ++i) bad_ticket(&wrong[i]);
    CHECK(second.owner == SessionOwns && !second.drops);
    CHECK(MochaPmicDrain(&state, &second.ticket, 0) == PmicDrained);
    CHECK(first.drops == 1 && second.drops == 1);
}
static void exhaustion(void)
{
    /* The only white-box control: seed the counter with no users or publication.
     * Observe rollover and terminal refusal only via issued tickets and callbacks. */
    struct hold carry = {0}, last = {0};
    state.High = UINT_MAX - 1; state.Low = UINT_MAX;
    publish(&carry);
    CHECK(carry.ticket.EpochHigh == UINT_MAX && carry.ticket.EpochLow == 0);
    CHECK(MochaPmicSeal(&state, &carry.ticket) && MochaPmicDrain(&state, &carry.ticket, 0) == PmicDrained);
    state.Low = UINT_MAX - 1;
    publish(&last);
    CHECK(last.ticket.EpochHigh == UINT_MAX && last.ticket.EpochLow == UINT_MAX);
    bad_ticket(&carry.ticket);
    CHECK(MochaPmicSeal(&state, &last.ticket) && MochaPmicDrain(&state, &last.ticket, 0) == PmicDrained);
    refuse_good(); refuse_good(); bad_ticket(&last.ticket);
    CHECK(carry.drops == 1 && last.drops == 1 && !active);
}

int main(void)
{
    init_cond(&changed);
    MochaPmicRundownInit(&state);
    malformed();
    for (int p = AtOpen; p <= AtClose; ++p) interleave(p, -1, 0);
    for (int i = 0; i < Six; ++i) interleave(AtRead + i, i, 0);
    interleave(AtClose, -1, 1);
    reissue();
    exhaustion();
    CHECK(!inside && !live && !active && io.opens == io.closes);
    printf("{\"seal_points\":%d,\"read_faults\":%d,\"late_timeout\":1,\"wakeups\":%u,"
           "\"opens\":%u,\"reads\":%u,\"closes\":%u,\"drops\":%u,\"exhaustion\":true}\n",
           AtClose - AtOpen + 1, Six, state.Idle.wakeups, io.opens, io.reads, io.closes, io.drops);
    PT(pthread_cond_destroy(&changed)); PT(pthread_mutex_destroy(&gate));
    PT(pthread_cond_destroy(&state.Idle.changed)); PT(pthread_mutex_destroy(&state.Idle.lock));
    PT(pthread_mutex_destroy(&state.Guard));
    return 0;
}

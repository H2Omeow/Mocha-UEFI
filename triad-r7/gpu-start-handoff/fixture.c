/* Offline ARM32 integration fixture. Resource addresses are values, never pointers. */
#include "start_handoff.h"
#define Run AdapterFixtureRun
#include "../qemu-gpu-lab/fixture.c"
#undef Run

/* Use actual WDK slots, including the indirect calls in the optimized fixture. */
static volatile DRIVER_INITIALIZATION_DATA ddi;
typedef __typeof__(list) FIXTURE_LIST;
static FIXTURE_LIST listB;
static DXGKRNL_INTERFACE osB;
static PVOID infoContextB;
static unsigned prepares, starts;
static ULONG sources, children;

static const DXGK_START_INFO initialA = {
    .RequiredDmaQueueEntry = 13,
    .AdapterGuid = {0x1537294b,0x786a,0xc9eb,{0x57,0x03,0x19,0x42,0xad,0xcd,0xef,0x21}},
    .AdapterLuid = {.LowPart = 0x89abcdef, .HighPart = -0x1234567}
};
static const DXGK_START_INFO initialB = {
    .RequiredDmaQueueEntry = 0,
    .AdapterGuid = {0x52431fed,0x6321,0x7905,{0x88,0xb2,0xe8,0xf5,0xaa,0x10,0xcc,0xd9}},
    .AdapterLuid = {.LowPart = 0, .HighPart = 0x23450678}
};
static const DXGK_START_INFO retryA = {
    .RequiredDmaQueueEntry = 27,
    .AdapterGuid = {0x31415926,0x5358,0x9793,{0x23,0x84,0x62,0x64,0x33,0x83,0x27,0x95}},
    .AdapterLuid = {.LowPart = 0x73045618, .HighPart = 0}
};

typedef struct {
    ULONG bar0Index, bar1Index;
    MOCHA_GPU_LINE irq[2];
} LAYOUT;
/* Line fields: assigned vector, DIRQL, affinity, descriptor index. */
static const LAYOUT original = {3,1,{{0x46,7,3,0},{0x48,7,3,2}}}; /* setup() */
static const LAYOUT second   = {0,2,{{0x75,9,1,1},{0x71,8,2,3}}};
static const LAYOUT reassign = {2,0,{{0x64,8,2,1},{0x68,7,1,3}}};

static PCM_PARTIAL_RESOURCE_DESCRIPTOR descriptor(FIXTURE_LIST *l, ULONG index)
{
    return index ? &l->three[index-1] : &l->one.List[0].PartialResourceList.PartialDescriptors[0];
}

static VOID assign(FIXTURE_LIST *l, const LAYOUT *layout)
{
    ULONG i;
    PCM_PARTIAL_RESOURCE_LIST part = &l->one.List[0].PartialResourceList;
    fill(l,sizeof(*l),0);
    l->one.Count = 1; part->Version = 1; part->Revision = 1; part->Count = 4;
    mem(descriptor(l,layout->bar0Index),0x57000000);
    mem(descriptor(l,layout->bar1Index),0x58000000);
    for (i=0; i<2; ++i) {
        const MOCHA_GPU_LINE *line = &layout->irq[i];
        PCM_PARTIAL_RESOURCE_DESCRIPTOR d = descriptor(l,line->DescriptorIndex);
        irq(d,line->Vector);
        d->u.Interrupt.Level = line->Dirql;
        d->u.Interrupt.Affinity = line->Affinity;
    }
}

static NTSTATUS APIENTRY deviceBInfo(HANDLE h, PDXGK_DEVICE_INFO device)
{
    event(5);
    if (h != &listB || !device) { failure = 10; return STATUS_UNSUCCESSFUL; }
    device->MiniportDeviceContext = infoContextB;
    device->PhysicalDeviceObject = B;
    device->TranslatedResourceList = &listB.one;
    return STATUS_SUCCESS;
}

static NTSTATUS replyStatus;
static BOOLEAN omitAssignment;

static NTSTATUS APIENTRY incompleteInfo(HANDLE h, PDXGK_DEVICE_INFO device)
{
    event(5);
    if (h != T || !device) { failure = 13; return STATUS_UNSUCCESSFUL; }
    device->MiniportDeviceContext = infoContext;
    device->PhysicalDeviceObject = A;
    if (!omitAssignment) device->TranslatedResourceList = &list.one;
    return replyStatus;
}

static BOOLEAN sameGuid(const GUID *a, const GUID *b)
{
    unsigned i;
    if (a->Data1 != b->Data1 || a->Data2 != b->Data2 || a->Data3 != b->Data3) return FALSE;
    for (i=0; i<sizeof(a->Data4); ++i) if (a->Data4[i] != b->Data4[i]) return FALSE;
    return TRUE;
}

static BOOLEAN matches(const MOCHA_GPU_START_HANDOFF *h, const DXGK_START_INFO *input,
                       const LAYOUT *layout)
{
    ULONG i;
    if (h->AdapterLuid.LowPart != input->AdapterLuid.LowPart ||
        h->AdapterLuid.HighPart != input->AdapterLuid.HighPart ||
        !sameGuid(&h->AdapterGuid,&input->AdapterGuid) ||
        h->RequiredDmaQueueEntry != input->RequiredDmaQueueEntry) return FALSE;
    for (i=0; i<2; ++i) {
        const MOCHA_GPU_RANGE *bar = &h->Resources.Aperture[i];
        const MOCHA_GPU_LINE *line = &h->Resources.Line[i], *want = &layout->irq[i];
        if (bar->Start.HighPart != 0 || bar->Start.LowPart != (i ? 0x58000000u : 0x57000000u) ||
            bar->Length != 0x01000000 || bar->DescriptorIndex != (i ? layout->bar1Index : layout->bar0Index) ||
            line->Vector != want->Vector || line->Dirql != want->Dirql ||
            line->Affinity != want->Affinity || line->DescriptorIndex != want->DescriptorIndex) return FALSE;
    }
    return TRUE;
}

static NTSTATUS prepare(PVOID ctx, const DXGK_START_INFO *si, const DXGKRNL_INTERFACE *os,
                        MOCHA_GPU_START_HANDOFF *handoff)
{
    ++prepares;
    return MochaGpuPrepareStart(ctx,si,os,handoff);
}

static NTSTATUS start(PVOID ctx, PDXGK_START_INFO si, PDXGKRNL_INTERFACE os,
                      PULONG presentCount, PULONG childCount)
{
    ++starts;
    sources = 0xfeed1234; children = 0xface5678;
    return ddi.DxgkDdiStartDevice(ctx,si,os,presentCount,childCount);
}

/* CALL/NEED and the trace digits come from the adapter fixture. Use exact
 * statuses and traces for the established collector and lifecycle operations. */
#define START_EXPECT(ctx,si,os,status,order) do { \
    CALL(start(ctx,si,os,&sources,&children),status,order); \
    NEED(sources == 0 && children == 0); \
} while (0)
#define REJECT(expr) do { \
    trace = 0; ++cases; NEED(!NT_SUCCESS(expr)); NEED(!failure); \
} while (0)
#define BAD_INPUT(ctx,si,os) do { \
    fill(&ha,sizeof(ha),0xcc); \
    REJECT(prepare(ctx,si,os,&ha)); NEED(filled(&ha,sizeof(ha),0)); \
    REJECT(start(ctx,si,os,&sources,&children)); NEED(!sources && !children); \
} while (0)

const char *Run(void)
{
    PVOID a = NULL, b = NULL, refused;
    DXGK_START_INFO sa, sb;
    MOCHA_GPU_START_HANDOFF ha, hb;
    NTSTATUS st;
    char *pos;

    cases = checks = prepares = starts = failure = 0;
    allocs = frees = refCalls = derefCalls = refs[0] = refs[1] = 0;
    slotLive[0] = slotLive[1] = noPool = infoFailure = 0; validResource = 1;
    fill(&list,sizeof(list),0); setup(); infoPdo = A;
    assign(&listB,&second);
    copy(&osB,&dxgk,sizeof(osB));
    osB.DeviceHandle = &listB; osB.DxgkCbGetDeviceInformation = deviceBInfo;
    dxgk.Version = DXGKDDI_INTERFACE_VERSION_WIN8;
    ddi.Version = DXGKDDI_INTERFACE_VERSION;
    ddi.DxgkDdiAddDevice = MochaGpuAddDevice;
    ddi.DxgkDdiStartDevice = MochaGpuStartDevice;
    ddi.DxgkDdiRemoveDevice = MochaGpuRemoveDevice;
    copy(&sa,&initialA,sizeof(sa)); copy(&sb,&initialB,sizeof(sb));

    expected = A; mode = Donor; refused = (PVOID)(ULONG_PTR)1;
    CALL(ddi.DxgkDdiAddDevice(A,&refused),STATUS_NO_SUCH_DEVICE,0x12);
    NEED(!refused && !allocs && !refCalls);
    mode = Regular; noPool = 1; refused = (PVOID)(ULONG_PTR)1;
    CALL(ddi.DxgkDdiAddDevice(A,&refused),STATUS_INSUFFICIENT_RESOURCES,0x123);
    NEED(!refused && !allocs && !refCalls);
    noPool = 0;
    CALL(ddi.DxgkDdiAddDevice(A,&a),STATUS_SUCCESS,0x1234);
    expected = B;
    CALL(ddi.DxgkDdiAddDevice(B,&b),STATUS_SUCCESS,0x1234);
    NEED(a && b && a != b && refs[0] == 1 && refs[1] == 1);
    infoContext = a; infoContextB = b;

    expected = A; fill(&ha,sizeof(ha),0xcc); fill(&hb,sizeof(hb),0xcc);
    CALL(prepare(a,&sa,&dxgk,&ha),STATUS_SUCCESS,0x512); NEED(matches(&ha,&initialA,&original));
    START_EXPECT(a,&sa,&dxgk,STATUS_DEVICE_NOT_READY,0x512);
    expected = B;
    CALL(prepare(b,&sb,&osB,&hb),STATUS_SUCCESS,0x512); NEED(matches(&hb,&initialB,&second));
    START_EXPECT(b,&sb,&osB,STATUS_DEVICE_NOT_READY,0x512);

    /* Both assignments just passed for their own Add PDO. Reuse the successful
     * output buffers: failing the collector must erase even the start metadata. */
    expected = A;
    CALL(prepare(a,&sa,&osB,&ha),STATUS_NO_SUCH_DEVICE,5); NEED(filled(&ha,sizeof(ha),0));
    START_EXPECT(a,&sa,&osB,STATUS_NO_SUCH_DEVICE,5);
    NEED(matches(&hb,&initialB,&second));
    expected = B;
    CALL(prepare(b,&sb,&dxgk,&hb),STATUS_NO_SUCH_DEVICE,5); NEED(filled(&hb,sizeof(hb),0));
    START_EXPECT(b,&sb,&dxgk,STATUS_NO_SUCH_DEVICE,5);

    expected = A; mode = Donor; fill(&ha,sizeof(ha),0xcc);
    CALL(prepare(a,&sa,&dxgk,&ha),STATUS_NO_SUCH_DEVICE,0x512); NEED(filled(&ha,sizeof(ha),0));
    START_EXPECT(a,&sa,&dxgk,STATUS_NO_SUCH_DEVICE,0x512);
    mode = Regular; validResource = 0; fill(&ha,sizeof(ha),0xcc);
    CALL(prepare(a,&sa,&dxgk,&ha),STATUS_DEVICE_CONFIGURATION_ERROR,0x512); NEED(filled(&ha,sizeof(ha),0));
    START_EXPECT(a,&sa,&dxgk,STATUS_DEVICE_CONFIGURATION_ERROR,0x512);
    validResource = 1; infoFailure = 1; fill(&ha,sizeof(ha),0xcc);
    CALL(prepare(a,&sa,&dxgk,&ha),STATUS_ACCESS_DENIED,5); NEED(filled(&ha,sizeof(ha),0));
    START_EXPECT(a,&sa,&dxgk,STATUS_ACCESS_DENIED,5);
    infoFailure = 0;

    /* The callback may fill even a complete reply before returning failure.
     * Retry against the same successfully used output for each reply. */
    {
        DXGKCB_GET_DEVICE_INFORMATION normal = dxgk.DxgkCbGetDeviceInformation;
        static const NTSTATUS statuses[] = {STATUS_ACCESS_DENIED, STATUS_PENDING, STATUS_SUCCESS};
        static const NTSTATUS expectedStatuses[] = {STATUS_ACCESS_DENIED, STATUS_UNSUCCESSFUL,
                                                   STATUS_DEVICE_CONFIGURATION_ERROR};
        for (unsigned i = 0; i < RTL_NUMBER_OF(statuses); ++i) {
            CALL(prepare(a,&sa,&dxgk,&ha),STATUS_SUCCESS,0x512);
            NEED(matches(&ha,&initialA,&original));
            replyStatus = statuses[i]; omitAssignment = i == 2;
            dxgk.DxgkCbGetDeviceInformation = incompleteInfo;
            CALL(prepare(a,&sa,&dxgk,&ha),expectedStatuses[i],i == 2 ? 0x512u : 5u);
            NEED(filled(&ha,sizeof(ha),0));
            START_EXPECT(a,&sa,&dxgk,expectedStatuses[i],i == 2 ? 0x512u : 5u);
            dxgk.DxgkCbGetDeviceInformation = normal;
        }
        CALL(prepare(a,&sa,&dxgk,&ha),STATUS_SUCCESS,0x512);
        NEED(matches(&ha,&initialA,&original));
    }

    BAD_INPUT(NULL,&sa,&dxgk);
    BAD_INPUT(a,NULL,&dxgk);
    BAD_INPUT(a,&sa,NULL);
    REJECT(prepare(a,&sa,&dxgk,NULL));
    sa.AdapterLuid.LowPart = 0; sa.AdapterLuid.HighPart = 0;
    BAD_INPUT(a,&sa,&dxgk);
    copy(&sa,&initialA,sizeof(sa)); dxgk.Version = DXGKDDI_INTERFACE_VERSION_WIN8 - 1;
    BAD_INPUT(a,&sa,&dxgk);
    dxgk.Version = DXGKDDI_INTERFACE_VERSION_WIN8;

    /* No exact error code is specified for invalid count slots. Distinguish
     * their rejection from the valid-assignment/no-backend result. */
    REJECT(st = start(a,&sa,&dxgk,NULL,&children)); NEED(!children && st != STATUS_DEVICE_NOT_READY);
    REJECT(st = start(a,&sa,&dxgk,&sources,NULL)); NEED(!sources && st != STATUS_DEVICE_NOT_READY);
    REJECT(st = start(a,&sa,&dxgk,&sources,&sources)); NEED(!sources && st != STATUS_DEVICE_NOT_READY);
    REJECT(st = start(a,&sa,&dxgk,NULL,NULL)); NEED(st != STATUS_DEVICE_NOT_READY);

    assign(&list,&reassign); copy(&sa,&retryA,sizeof(sa));
    CALL(prepare(a,&sa,&dxgk,&ha),STATUS_SUCCESS,0x512); NEED(matches(&ha,&retryA,&reassign));
    START_EXPECT(a,&sa,&dxgk,STATUS_DEVICE_NOT_READY,0x512);
    expected = B;
    CALL(prepare(b,&sb,&osB,&hb),STATUS_SUCCESS,0x512); NEED(matches(&hb,&initialB,&second));
    CALL(ddi.DxgkDdiRemoveDevice(b),STATUS_SUCCESS,0x67);
    NEED(refs[0] == 1 && !refs[1] && slotLive[0] && !slotLive[1]);
    expected = A;
    START_EXPECT(a,&sa,&dxgk,STATUS_DEVICE_NOT_READY,0x512);
    CALL(ddi.DxgkDdiRemoveDevice(a),STATUS_SUCCESS,0x67);
    NEED(!refs[0] && !refs[1] && !slotLive[0] && !slotLive[1]);
    NEED(allocs == 2 && frees == 2 && refCalls == 2 && derefCalls == 2);

    pos = text(report,"PASS calls="); pos = number(pos,cases);
    pos = text(pos," prepares="); pos = number(pos,prepares);
    pos = text(pos," starts="); pos = number(pos,starts);
    pos = text(pos," checks="); pos = number(pos,checks);
    pos = text(pos," allocations="); pos = number(pos,allocs);
    pos = text(pos," frees="); pos = number(pos,frees);
    pos = text(pos," references="); pos = number(pos,refCalls);
    pos = text(pos," dereferences="); pos = number(pos,derefCalls);
    *pos++ = '\n'; *pos = 0; return report;
}

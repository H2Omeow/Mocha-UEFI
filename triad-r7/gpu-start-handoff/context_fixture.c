/* Offline replay through the candidate's normal Add, Prepare, Start and Remove. */
#include "fixture.c"

C_ASSERT(__builtin_offsetof(DRIVER_INITIALIZATION_DATA, DxgkDdiAddDevice) == 4);
C_ASSERT(__builtin_offsetof(DRIVER_INITIALIZATION_DATA, DxgkDdiStartDevice) == 8);
C_ASSERT(__builtin_offsetof(DEVICE_OBJECT, DeviceExtension) == 0x28);
C_ASSERT(sizeof(DXGKRNL_INTERFACE) == 0x84); /* the build selects 0x300e */
C_ASSERT(__builtin_offsetof(DXGKRNL_INTERFACE, DeviceHandle) == 8);
C_ASSERT(__builtin_offsetof(DXGKRNL_INTERFACE, DxgkCbGetDeviceInformation) == 16);
C_ASSERT(sizeof(DXGK_DEVICE_INFO) == 0x38);
C_ASSERT(__builtin_offsetof(DXGK_DEVICE_INFO, MiniportDeviceContext) == 0);
C_ASSERT(__builtin_offsetof(DXGK_DEVICE_INFO, PhysicalDeviceObject) == 4);
C_ASSERT(__builtin_offsetof(DXGK_DEVICE_INFO, TranslatedResourceList) == 16);

enum REPLY_KIND { OwnContext, OtherContext, ExplicitNull, Omitted, ReplyKinds };
static HANDLE replyHandle;
static PDEVICE_OBJECT replyPdo;
static PCM_RESOURCE_LIST replyAssignment;
static PVOID fieldValue;
static enum REPLY_KIND kind;
static unsigned queries, writes;

static NTSTATUS APIENTRY comparisonInfo(HANDLE h, PDXGK_DEVICE_INFO i)
{
    event(5);
    if (h != replyHandle || !i || i->MiniportDeviceContext != NULL) {
        failure = 11;
        return STATUS_INVALID_PARAMETER;
    }
    ++queries;
    if (kind != Omitted) {
        i->MiniportDeviceContext = fieldValue;
        ++writes;
    }
    i->PhysicalDeviceObject = replyPdo;
    i->TranslatedResourceList = replyAssignment;
    return STATUS_SUCCESS;
}

/* Each handle has a fixed context/list. Both synthetic Add operations own A. */
static PVOID sharedContexts[2];

static NTSTATUS APIENTRY sharedPdoInfo(HANDLE h, PDXGK_DEVICE_INFO i)
{
    event(5);
    if (!i || (h != T && h != &listB)) { failure = 12; return STATUS_INVALID_PARAMETER; }
    ++queries;
    ++writes;
    i->MiniportDeviceContext = sharedContexts[h != T];
    i->PhysicalDeviceObject = A;
    i->TranslatedResourceList = h == T ? &list.one : &listB.one;
    return STATUS_SUCCESS;
}

const char *ContextRun(void)
{
    PVOID ctx[2] = {NULL, NULL};
    PDEVICE_OBJECT pdos[2] = {A, B};
    DXGK_START_INFO startInfo[2];
    MOCHA_GPU_START_HANDOFF received;
    PDXGKRNL_INTERFACE interfaces[2] = {&dxgk, &osB};
    char outcomes[2*2*ReplyKinds*2 + 1], shared[2*2*2 + 1], *next = outcomes, *pos;
    unsigned owner, cross, k;
    NTSTATUS st;

    setup();
    assign(&listB, &second);
    copy(&osB, &dxgk, sizeof(osB));
    osB.DeviceHandle = &listB;
    dxgk.DxgkCbGetDeviceInformation = osB.DxgkCbGetDeviceInformation = comparisonInfo;
    copy(&startInfo[0], &initialA, sizeof(initialA));
    copy(&startInfo[1], &initialB, sizeof(initialB));
    ddi.Version = DXGKDDI_INTERFACE_VERSION;
    ddi.DxgkDdiAddDevice = MochaGpuAddDevice;
    ddi.DxgkDdiStartDevice = MochaGpuStartDevice;
    ddi.DxgkDdiRemoveDevice = MochaGpuRemoveDevice;
    mode = Regular;
    for (owner = 0; owner < 2; ++owner) {
        expected = pdos[owner];
        CALL(ddi.DxgkDdiAddDevice(expected, &ctx[owner]), STATUS_SUCCESS, 0x1234);
    }
    NEED(ctx[0] && ctx[1] && ctx[0] != ctx[1] && refs[0] == 1 && refs[1] == 1);

    for (owner = 0; owner < 2; ++owner) {
        PDXGKRNL_INTERFACE os = interfaces[owner];
        const LAYOUT *layout = owner ? &second : &original;
        expected = pdos[owner];
        replyHandle = os->DeviceHandle;
        replyAssignment = owner ? &listB.one : &list.one;
        for (cross = 0; cross < 2; ++cross) {
            /* Change only the reported PDO. Handle, LUID and resource list stay fixed. */
            replyPdo = pdos[owner ^ cross];
            for (k = 0; k < ReplyKinds; ++k) {
                unsigned before = queries;
                BOOLEAN match = !cross && k == OwnContext;
                kind = (enum REPLY_KIND)k;
                fieldValue = kind == OwnContext ? ctx[owner] : kind == OtherContext ? ctx[owner ^ 1] : NULL;
                fill(&received, sizeof(received), 0xcc);
                CALL(st = prepare(ctx[owner], &startInfo[owner], os, &received),
                     match ? STATUS_SUCCESS : STATUS_NO_SUCH_DEVICE, match ? 0x512u : 5u);
                *next++ = st == STATUS_SUCCESS ? 'S' : 'D';
                NEED(match ? matches(&received, &startInfo[owner], layout) : filled(&received, sizeof(received), 0));
                CALL(st = start(ctx[owner], &startInfo[owner], os, &sources, &children),
                     match ? STATUS_DEVICE_NOT_READY : STATUS_NO_SUCH_DEVICE, match ? 0x512u : 5u);
                *next++ = st == STATUS_DEVICE_NOT_READY ? 'N' : 'D';
                NEED(!sources && !children && queries == before + 2);
            }
        }
    }
    *next = 0;
    for (owner = 0; owner < 2; ++owner) {
        expected = pdos[owner];
        CALL(ddi.DxgkDdiRemoveDevice(ctx[owner]), STATUS_SUCCESS, 0x67);
    }
    NEED(!refs[0] && !refs[1] && !slotLive[0] && !slotLive[1]);
    NEED(allocs == 2 && frees == 2 && refCalls == 2 && derefCalls == 2);
    NEED(cases == 36 && prepares == 16 && starts == 16 && queries == 32 && writes == 24);

    expected = A;
    for (owner = 0; owner < 2; ++owner)
        CALL(ddi.DxgkDdiAddDevice(A, &sharedContexts[owner]), STATUS_SUCCESS, 0x1234);
    NEED(sharedContexts[0] && sharedContexts[1] && sharedContexts[0] != sharedContexts[1] && refs[0] == 2);
    dxgk.DxgkCbGetDeviceInformation = osB.DxgkCbGetDeviceInformation = sharedPdoInfo;
    next = shared;
    for (owner = 0; owner < 2; ++owner) {
        const LAYOUT *layout = owner ? &second : &original;
        for (cross = 0; cross < 2; ++cross) {
            PDXGKRNL_INTERFACE os = interfaces[owner ^ cross];
            /* A crossed call reuses the immediately preceding successful output. */
            CALL(st = prepare(sharedContexts[owner], &startInfo[owner], os, &received),
                 cross ? STATUS_NO_SUCH_DEVICE : STATUS_SUCCESS, cross ? 5u : 0x512u);
            *next++ = st == STATUS_SUCCESS ? 'S' : 'D';
            NEED(cross ? filled(&received, sizeof(received), 0) : matches(&received, &startInfo[owner], layout));
            CALL(st = start(sharedContexts[owner], &startInfo[owner], os, &sources, &children),
                 cross ? STATUS_NO_SUCH_DEVICE : STATUS_DEVICE_NOT_READY, cross ? 5u : 0x512u);
            *next++ = st == STATUS_DEVICE_NOT_READY ? 'N' : 'D';
            NEED(!sources && !children);
        }
    }
    *next = 0;
    for (owner = 0; owner < 2; ++owner)
        CALL(ddi.DxgkDdiRemoveDevice(sharedContexts[owner]), STATUS_SUCCESS, 0x67);
    NEED(!refs[0] && !refs[1] && !slotLive[0] && !slotLive[1]);
    NEED(allocs == 4 && frees == 4 && refCalls == 4 && derefCalls == 4);
    NEED(cases == 48 && prepares == 20 && starts == 20 && queries == 40 && writes == 32);
    pos = text(report, "PASS matrix="); pos = text(pos, outcomes);
    pos = text(pos, " shared="); pos = text(pos, shared);
    pos = text(pos, " queries="); pos = number(pos, queries);
    pos = text(pos, " writes="); pos = number(pos, writes);
    pos = text(pos, " checks="); pos = number(pos, checks);
    *pos = 0;
    return report;
}

#include "start_handoff.h"

/* The held kit's offsetof spells a null-based address expression. Use the
 * compiler intrinsic where available so these remain integer constants. */
#ifdef __clang__
#define START_OFFSET(member) __builtin_offsetof(DXGK_START_INFO, member)
#else
#define START_OFFSET(member) FIELD_OFFSET(DXGK_START_INFO, member)
#endif

C_ASSERT(DXGKDDI_INTERFACE_VERSION >= DXGKDDI_INTERFACE_VERSION_WIN8);
C_ASSERT(sizeof(DXGK_START_INFO) == 28);
C_ASSERT(START_OFFSET(RequiredDmaQueueEntry) == 0);
C_ASSERT(START_OFFSET(AdapterGuid) == 4);
C_ASSERT(START_OFFSET(AdapterLuid) == 20);
C_ASSERT(sizeof(LUID) == 8 && sizeof(GUID) == 16);

#pragma code_seg(push, "PAGE")

static VOID clear_handoff(MOCHA_GPU_START_HANDOFF *out)
{
    volatile UCHAR *p = (volatile UCHAR *)out;
    for (SIZE_T i = 0; i < sizeof(*out); ++i) p[i] = 0;
}

_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaGpuPrepareStart(PVOID context, const DXGK_START_INFO *start,
    const DXGKRNL_INTERFACE *dxgk, MOCHA_GPU_START_HANDOFF *out)
{
    NTSTATUS st;
    if (!out) return STATUS_INVALID_PARAMETER;
    clear_handoff(out);
    if (!context || !start || !dxgk ||
        dxgk->Size < FIELD_OFFSET(DXGKRNL_INTERFACE, Version) + sizeof(dxgk->Version) ||
        dxgk->Version < DXGKDDI_INTERFACE_VERSION_WIN8 ||
        (!start->AdapterLuid.LowPart && !start->AdapterLuid.HighPart))
        return STATUS_INVALID_PARAMETER;

    st = MochaGpuCollectAdapterAssignment(context, dxgk, &out->Resources);
    if (st != STATUS_SUCCESS) {
        clear_handoff(out);
        return NT_SUCCESS(st) ? STATUS_UNSUCCESSFUL : st;
    }
    out->AdapterLuid = start->AdapterLuid;
    out->AdapterGuid = start->AdapterGuid;
    out->RequiredDmaQueueEntry = start->RequiredDmaQueueEntry;
    return STATUS_SUCCESS;
}

_Use_decl_annotations_
NTSTATUS MochaGpuStartDevice(CONST PVOID context, PDXGK_START_INFO start,
    PDXGKRNL_INTERFACE dxgk, PULONG sources, PULONG children)
{
    MOCHA_GPU_START_HANDOFF handoff;
    NTSTATUS st;
    if (sources) *sources = 0;
    if (children) *children = 0;
    if (!sources || !children || sources == children) return STATUS_INVALID_PARAMETER;
    st = MochaGpuPrepareStart(context, start, dxgk, &handoff);
    if (st != STATUS_SUCCESS) return st;
    /* No board power/clock/reset backend owns the GPU. Do not access it or
     * tell dxgkrnl an adapter has started merely because the assignment fits. */
    return STATUS_DEVICE_NOT_READY;
}

#pragma code_seg(pop)

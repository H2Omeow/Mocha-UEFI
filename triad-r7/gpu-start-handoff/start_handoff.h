#ifndef MOCHA_GPU_START_HANDOFF_H
#define MOCHA_GPU_START_HANDOFF_H

#include "../qemu-gpu-lab/adapter.h"

/* By-value metadata for one serialized StartDevice invocation, not a lease. */
typedef struct {
    LUID AdapterLuid;
    ULONG RequiredDmaQueueEntry;
    GUID AdapterGuid;
    MOCHA_GPU_START_RESOURCES Resources;
} MOCHA_GPU_START_HANDOFF;

/* Live, aligned kernel arguments from the same call. Output is exclusive and
 * disjoint from all inputs. Failure clears it. No PnP pointer is retained. */
_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaGpuPrepareStart(PVOID Context, const DXGK_START_INFO *StartInfo,
    const DXGKRNL_INTERFACE *Dxgk, MOCHA_GPU_START_HANDOFF *Out);

DXGKDDI_START_DEVICE MochaGpuStartDevice;

#endif

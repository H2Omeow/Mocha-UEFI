#ifndef MOCHA_GPU_ADAPTER_H
#define MOCHA_GPU_ADAPTER_H

#include "../gpu-start-resources/start_resources.h"

/* Entry types are from the real WDK, not an emulated registration table. */
DXGKDDI_ADD_DEVICE MochaGpuAddDevice;
DXGKDDI_REMOVE_DEVICE MochaGpuRemoveDevice;

/* Only for an in-lifetime context returned by AddDevice, with serialized
 * removal. Produces only resource metadata, never a StartDevice status. */
_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaGpuCollectAdapterAssignment(PVOID MiniportDeviceContext,
    const DXGKRNL_INTERFACE *Dxgk, MOCHA_GPU_START_RESOURCES *Out);

#endif

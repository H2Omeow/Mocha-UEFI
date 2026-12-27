#include "adapter.h"

/* This is the collector's existing exact-PDO identity check. The small lab
 * patch gives it external linkage, leaving its body and the old caller alone. */
NTSTATUS MochaGpuCheckAdapterPdo(PDEVICE_OBJECT Pdo);

#define ADAPTER_TAG 'AGoM'

typedef struct {
    PDEVICE_OBJECT Pdo; /* one explicitly owned object reference */
} MOCHA_ADAPTER;

#pragma code_seg(push, "PAGE")

_Use_decl_annotations_
NTSTATUS MochaGpuAddDevice(PDEVICE_OBJECT PhysicalDeviceObject,
                            PVOID *MiniportDeviceContext)
{
    MOCHA_ADAPTER *a;
    NTSTATUS st;
    if (!MiniportDeviceContext) return STATUS_INVALID_PARAMETER;
    *MiniportDeviceContext = NULL;
    if (!PhysicalDeviceObject) return STATUS_INVALID_PARAMETER;
    st = MochaGpuCheckAdapterPdo(PhysicalDeviceObject);
    if (st != STATUS_SUCCESS) return st;
    a = ExAllocatePoolWithTag(NonPagedPoolNx, sizeof(*a), ADAPTER_TAG);
    if (!a) return STATUS_INSUFFICIENT_RESOURCES;
    ObReferenceObject(PhysicalDeviceObject);
    a->Pdo = PhysicalDeviceObject;
    *MiniportDeviceContext = a;
    return STATUS_SUCCESS;
}

_Use_decl_annotations_
NTSTATUS MochaGpuCollectAdapterAssignment(PVOID MiniportDeviceContext,
    const DXGKRNL_INTERFACE *Dxgk, MOCHA_GPU_START_RESOURCES *Out)
{
    const MOCHA_ADAPTER *a = MiniportDeviceContext;
    /* Null context follows the collector's failure/invalidation path too. */
    return MochaGpuCollectStartResourcesEx(Dxgk, a ? a->Pdo : NULL, MiniportDeviceContext, Out);
}

_Use_decl_annotations_
NTSTATUS MochaGpuRemoveDevice(PVOID MiniportDeviceContext)
{
    MOCHA_ADAPTER *a = MiniportDeviceContext;
    if (!a) return STATUS_INVALID_PARAMETER;
    ObDereferenceObject(a->Pdo);
    ExFreePoolWithTag(a, ADAPTER_TAG);
    return STATUS_SUCCESS;
}

#pragma code_seg(pop)

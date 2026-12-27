/* Binding symbols and layout witness only for the host ARM replay. */
#include "prepare.h"
const WDFFUNC *WdfFunctions;
PWDF_DRIVER_GLOBALS WdfDriverGlobals;
const ULONG MochaPwrFrameworkAbi[] = {
    WdfFunctionTableNumEntries, WdfCmResourceListGetCountTableIndex,
    WdfCmResourceListGetDescriptorTableIndex, WdfObjectGetTypedContextWorkerTableIndex,
    sizeof(WDF_PNPPOWER_EVENT_CALLBACKS), FIELD_OFFSET(WDF_PNPPOWER_EVENT_CALLBACKS, EvtDevicePrepareHardware),
    FIELD_OFFSET(WDF_PNPPOWER_EVENT_CALLBACKS, EvtDeviceReleaseHardware), sizeof(WDF_OBJECT_ATTRIBUTES),
    FIELD_OFFSET(WDF_OBJECT_ATTRIBUTES, ContextTypeInfo), FIELD_OFFSET(WDF_OBJECT_ATTRIBUTES, ContextSizeOverride),
    sizeof(WDF_OBJECT_CONTEXT_TYPE_INFO), FIELD_OFFSET(WDF_OBJECT_CONTEXT_TYPE_INFO, ContextSize),
    FIELD_OFFSET(WDF_OBJECT_CONTEXT_TYPE_INFO, UniqueType), sizeof(CM_PARTIAL_RESOURCE_DESCRIPTOR),
    CmResourceTypeMemory, CmResourceShareDeviceExclusive, CM_RESOURCE_MEMORY_READ_ONLY,
    FIELD_OFFSET(CM_PARTIAL_RESOURCE_DESCRIPTOR,u.Memory.Start), FIELD_OFFSET(CM_PARTIAL_RESOURCE_DESCRIPTOR,u.Memory.Length)
};

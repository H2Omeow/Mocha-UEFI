/* Only the no-entry ARMNT test image supplies these KMDF binding globals. */
#include "allocation.h"
const WDFFUNC *WdfFunctions;
PWDF_DRIVER_GLOBALS WdfDriverGlobals;

C_ASSERT(WdfFunctionTableNumEntries == 448);
C_ASSERT(WdfCmResourceListGetCountTableIndex == 304);
C_ASSERT(WdfCmResourceListGetDescriptorTableIndex == 305);
C_ASSERT(sizeof(CM_PARTIAL_RESOURCE_DESCRIPTOR) == 16);
C_ASSERT(__builtin_offsetof(CM_PARTIAL_RESOURCE_DESCRIPTOR, u.Interrupt.Vector) == 8);
C_ASSERT(__builtin_offsetof(CM_PARTIAL_RESOURCE_DESCRIPTOR, u.Interrupt.Affinity) == 12);
C_ASSERT(__builtin_offsetof(CM_PARTIAL_RESOURCE_DESCRIPTOR, u.Connection.IdLowPart) == 8);
C_ASSERT(__builtin_offsetof(CM_PARTIAL_RESOURCE_DESCRIPTOR, u.Connection.IdHighPart) == 12);
C_ASSERT(sizeof(MOCHA_HOST_ASSIGNMENT) == 16 && sizeof(MOCHA_CHILD_ASSIGNMENT) == 12);

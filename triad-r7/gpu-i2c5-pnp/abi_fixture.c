/* Compile-time only. The replay reads these ARMNT fields and dispatch-table slots. */
#include "lifecycle.h"

#define AT(type, field, off) C_ASSERT(__builtin_offsetof(type, field) == (off))
#define SIGNATURE(fn, ...) C_ASSERT(__builtin_types_compatible_p( \
    __typeof__(&(fn)), NTSTATUS (*)(__VA_ARGS__)))

C_ASSERT(sizeof(WDFDEVICE) == 4 && sizeof(NTSTATUS) == 4 && sizeof(ULONG) == 4);
C_ASSERT(sizeof(MOCHA_I2C5_CYCLE) == 16);
AT(MOCHA_I2C5_CYCLE, Device, 0);
AT(MOCHA_I2C5_CYCLE, Role, 4);
AT(MOCHA_I2C5_CYCLE, Low, 8);
AT(MOCHA_I2C5_CYCLE, High, 12);
SIGNATURE(MochaI2c5ConfigureHost, WDF_PNPPOWER_EVENT_CALLBACKS *, WDF_OBJECT_ATTRIBUTES *);
SIGNATURE(MochaI2c5ConfigureChild, WDF_PNPPOWER_EVENT_CALLBACKS *, WDF_OBJECT_ATTRIBUTES *);
SIGNATURE(MochaI2c5InitRecord, WDFDEVICE, ULONG);
SIGNATURE(MochaI2c5GetCycle, WDFDEVICE, ULONG, MOCHA_I2C5_CYCLE *);
SIGNATURE(MochaI2c5DescribeHost, WDFDEVICE, const MOCHA_I2C5_CYCLE *, MOCHA_HOST_ASSIGNMENT *);
SIGNATURE(MochaI2c5DescribeChild, WDFDEVICE, const MOCHA_I2C5_CYCLE *, MOCHA_CHILD_ASSIGNMENT *);

C_ASSERT(sizeof(WDF_PNPPOWER_EVENT_CALLBACKS) == 72);
AT(WDF_PNPPOWER_EVENT_CALLBACKS, EvtDeviceD0Entry, 4);
AT(WDF_PNPPOWER_EVENT_CALLBACKS, EvtDeviceD0Exit, 12);
AT(WDF_PNPPOWER_EVENT_CALLBACKS, EvtDevicePrepareHardware, 20);
AT(WDF_PNPPOWER_EVENT_CALLBACKS, EvtDeviceReleaseHardware, 24);
C_ASSERT(sizeof(WDF_OBJECT_ATTRIBUTES) == 32);
AT(WDF_OBJECT_ATTRIBUTES, ExecutionLevel, 12);
AT(WDF_OBJECT_ATTRIBUTES, SynchronizationScope, 16);
AT(WDF_OBJECT_ATTRIBUTES, ParentObject, 20);
AT(WDF_OBJECT_ATTRIBUTES, ContextSizeOverride, 24);
AT(WDF_OBJECT_ATTRIBUTES, ContextTypeInfo, 28);
C_ASSERT(sizeof(WDF_OBJECT_CONTEXT_TYPE_INFO) == 20);
AT(WDF_OBJECT_CONTEXT_TYPE_INFO, ContextSize, 8);
AT(WDF_OBJECT_CONTEXT_TYPE_INFO, UniqueType, 12);

C_ASSERT(WdfFunctionTableNumEntries == 448);
C_ASSERT(WdfObjectGetTypedContextWorkerTableIndex == 202);
C_ASSERT(WdfCmResourceListGetCountTableIndex == 304);
C_ASSERT(WdfCmResourceListGetDescriptorTableIndex == 305);
C_ASSERT(WdfWaitLockCreateTableIndex == 312);
C_ASSERT(WdfWaitLockAcquireTableIndex == 313);
C_ASSERT(WdfWaitLockReleaseTableIndex == 314);

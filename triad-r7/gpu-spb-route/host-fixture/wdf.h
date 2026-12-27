#ifndef MOCHA_ROUTE_HOST_WDF_H
#define MOCHA_ROUTE_HOST_WDF_H
#include <ntddk.h>

typedef struct WDFDEVICE__ *WDFDEVICE;
typedef struct WDFIOTARGET__ *WDFIOTARGET;
typedef struct WDFFILEOBJECT__ *WDFFILEOBJECT;
WDFDEVICE WdfIoTargetGetDevice(WDFIOTARGET target);
PFILE_OBJECT WdfIoTargetWdmGetTargetFileObject(WDFIOTARGET target);
WDFDEVICE WdfFileObjectGetDevice(WDFFILEOBJECT file);
PFILE_OBJECT WdfFileObjectWdmGetFileObject(WDFFILEOBJECT file);
typedef int WDF_POWER_DEVICE_STATE;
typedef NTSTATUS EVT_WDF_DEVICE_D0_ENTRY(WDFDEVICE, WDF_POWER_DEVICE_STATE);
typedef NTSTATUS EVT_WDF_DEVICE_D0_EXIT(WDFDEVICE, WDF_POWER_DEVICE_STATE);
typedef struct { unsigned Size; EVT_WDF_DEVICE_D0_ENTRY *EvtDeviceD0Entry;
                 EVT_WDF_DEVICE_D0_EXIT *EvtDeviceD0Exit; } WDF_PNPPOWER_EVENT_CALLBACKS;
typedef struct { size_t bytes; } WDF_OBJECT_ATTRIBUTES;
void *MochaHostContext(WDFDEVICE d);
#define WDF_DECLARE_CONTEXT_TYPE_WITH_NAME(type, name) \
    static inline type *name(WDFDEVICE d) { return MochaHostContext(d); }
#define WDF_OBJECT_ATTRIBUTES_INIT_CONTEXT_TYPE(a, type) ((a)->bytes = sizeof(type))
NTSTATUS WdfObjectAllocateContext(WDFDEVICE d, WDF_OBJECT_ATTRIBUTES *a, void **context);
#endif

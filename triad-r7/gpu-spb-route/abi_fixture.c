/* Compile-time checks. Binding storage only for the controller test image. */
#include "route.h"
C_ASSERT(sizeof(PFILE_OBJECT) == 4 && sizeof(WDFDEVICE) == 4);
C_ASSERT(SpbFunctionTableNumEntries == 13 && SpbTargetGetFileObjectTableIndex == 6);
C_ASSERT(WdfFunctionTableNumEntries == 448);
C_ASSERT(WdfFileObjectGetDeviceTableIndex == 139 && WdfFileObjectWdmGetFileObjectTableIndex == 140);
C_ASSERT(WdfIoTargetGetDeviceTableIndex == 174 && WdfIoTargetWdmGetTargetFileObjectTableIndex == 180);
C_ASSERT(__builtin_offsetof(SPB_CONTROLLER_CONFIG, EvtSpbTargetConnect) == 0xc);
C_ASSERT(__builtin_offsetof(SPB_CONTROLLER_CONFIG, EvtSpbTargetDisconnect) == 0x10);
C_ASSERT(__builtin_offsetof(WDF_FILEOBJECT_CONFIG, EvtDeviceFileCreate) == 4);
C_ASSERT(__builtin_offsetof(WDF_FILEOBJECT_CONFIG, EvtFileClose) == 8);
C_ASSERT(__builtin_offsetof(WDF_FILEOBJECT_CONFIG, EvtFileCleanup) == 12);
C_ASSERT(SpbTargetGetConnectionParametersTableIndex == 5);
C_ASSERT(WdfCxDeviceInitSetFileObjectConfigTableIndex == 400 && WdfRequestCompleteTableIndex == 263);
SPBFUNC SpbFunctions[SpbFunctionTableNumEntries];
PSPB_DRIVER_GLOBALS SpbDriverGlobals;

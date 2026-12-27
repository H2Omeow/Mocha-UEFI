/* A link test only. No initialization table can be reached from DriverEntry. */
#include <ntddk.h>
#include <dispmprt.h>

#if DXGKDDI_INTERFACE_VERSION != DXGKDDI_INTERFACE_VERSION_WIN8
#error This experiment pins the public Win8/WDDM 1.2 interface layout.
#endif
C_ASSERT(sizeof(void *) == 4);

DRIVER_INITIALIZE DriverEntry;
NTSTATUS DriverEntry(PDRIVER_OBJECT driver, PUNICODE_STRING registry)
{
    UNREFERENCED_PARAMETER(driver);
    UNREFERENCED_PARAMETER(registry);
    return STATUS_NOT_SUPPORTED;
}

static DXGKDDI_ADD_DEVICE RejectDevice;
static NTSTATUS RejectDevice(IN_CONST_PDEVICE_OBJECT pdo, OUT_PPVOID context)
{
    UNREFERENCED_PARAMETER(pdo);
    *context = NULL;
    return STATUS_NOT_SUPPORTED;
}

/* Kept only by the linker's /include, not exported or called. All remaining
 * callbacks are deliberately absent: neither table is usable for a driver. */
NTSTATUS MochaLinkReference(PDRIVER_OBJECT driver, PUNICODE_STRING registry)
{
#if defined(PROBE_DOD)
    static KMDDOD_INITIALIZATION_DATA table = {
        .Version = DXGKDDI_INTERFACE_VERSION,
        .DxgkDdiAddDevice = RejectDevice,
    };
    return DxgkInitializeDisplayOnlyDriver(driver, registry, &table);
#elif defined(PROBE_FULL)
    static DRIVER_INITIALIZATION_DATA table = {
        .Version = DXGKDDI_INTERFACE_VERSION,
        .DxgkDdiAddDevice = RejectDevice,
    };
    return DxgkInitialize(driver, registry, &table);
#else
#error Select a link probe variant.
#endif
}

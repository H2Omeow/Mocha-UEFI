#include <ntddk.h>

DRIVER_INITIALIZE DriverEntry;
DRIVER_UNLOAD ProbeUnload;

VOID ProbeUnload(PDRIVER_OBJECT driver)
{
    UNREFERENCED_PARAMETER(driver);
}

NTSTATUS DriverEntry(PDRIVER_OBJECT driver, PUNICODE_STRING registry_path)
{
    OBJECT_ATTRIBUTES attributes;
    UNICODE_STRING value = RTL_CONSTANT_STRING(L"ProbeEntry");
    ULONG marker = 15035;
    HANDLE key;
    NTSTATUS status;

    InitializeObjectAttributes(&attributes, registry_path,
                               OBJ_CASE_INSENSITIVE | OBJ_KERNEL_HANDLE, NULL, NULL);
    status = ZwOpenKey(&key, KEY_SET_VALUE, &attributes);
    if (!NT_SUCCESS(status))
        return status;
    status = ZwSetValueKey(key, &value, 0, REG_DWORD, &marker, sizeof(marker));
    ZwClose(key);
    if (NT_SUCCESS(status))
        driver->DriverUnload = ProbeUnload;
    return status;
}

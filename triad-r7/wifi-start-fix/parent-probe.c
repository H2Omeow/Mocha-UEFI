/* QEMU test guest only: which step of the F2 driver's start says "not supported"? Every status goes to the device's registry key. */
#include <ntddk.h>
#include <wdf.h>
#include <initguid.h>
#include <devpkey.h>
#include <ntddsd.h>
DRIVER_INITIALIZE DriverEntry; EVT_WDF_DRIVER_DEVICE_ADD Add; EVT_WDF_DEVICE_PREPARE_HARDWARE Prepare; EVT_WDF_DEVICE_D0_ENTRY D0;
static WCHAR text[300];
static void note(WDFKEY k, PCWSTR n, ULONG v) { UNICODE_STRING s; RtlInitUnicodeString(&s, n); WdfRegistryAssignULong(k, &s, v); }
static void prop(WDFKEY k, PDEVICE_OBJECT pdo, const DEVPROPKEY *key, PCWSTR n, PCWSTR n2)
{
    ULONG bytes = 0; DEVPROPTYPE kind = 0; UNICODE_STRING s, v; NTSTATUS st;
    RtlZeroMemory(text, sizeof(text));
    st = IoGetDevicePropertyData(pdo, key, LOCALE_NEUTRAL, 0, sizeof(text) - 2, text, &bytes, &kind); note(k, n, (ULONG)st);
    if (NT_SUCCESS(st) && kind == DEVPROP_TYPE_STRING) { RtlInitUnicodeString(&s, n2); RtlInitUnicodeString(&v, text); WdfRegistryAssignUnicodeString(k, &s, &v); }
    else if (NT_SUCCESS(st)) note(k, n2, *(ULONG *)text);
}
static void ask(WDFDEVICE d, BOOLEAN sd)
{
    PDEVICE_OBJECT pdo = WdfDeviceWdmGetPhysicalDevice(d); WDFKEY k; SDBUS_INTERFACE_STANDARD bus; NTSTATUS st;
    if (!NT_SUCCESS(WdfDeviceOpenRegistryKey(d, PLUGPLAY_REGKEY_DEVICE, KEY_ALL_ACCESS, WDF_NO_OBJECT_ATTRIBUTES, &k))) return;
    if (!sd) {
        prop(k, pdo, &DEVPKEY_Device_Parent, L"Add_Parent", L"Add_Parent_is"); WdfRegistryClose(k); return;
    }
    prop(k, pdo, &DEVPKEY_Device_Parent, L"Start_Parent", L"Start_Parent_is");
    prop(k, pdo, &DEVPKEY_Device_InstanceId, L"Start_Instance", L"Start_Instance_is");
    prop(k, pdo, &DEVPKEY_Device_ContainerId, L"Start_Container", L"Start_Container_is");
    prop(k, pdo, &DEVPKEY_Device_LocationInfo, L"Start_Location", L"Start_Location_is");
    prop(k, pdo, &DEVPKEY_Device_LocationPaths, L"Start_Paths", L"Start_Paths_is");
    prop(k, pdo, &DEVPKEY_Device_BusNumber, L"Start_BusNumber", L"Start_BusNumber_is");
    prop(k, pdo, &DEVPKEY_Device_Address, L"Start_Address", L"Start_Address_is");
    RtlZeroMemory(&bus, sizeof(bus));
    st = SdBusOpenInterface(pdo, &bus, sizeof(bus), SDBUS_INTERFACE_VERSION); note(k, L"Start_SdBusOpenInterface", (ULONG)st);
    if (NT_SUCCESS(st)) bus.InterfaceDereference(bus.Context);
    WdfRegistryClose(k);
}
NTSTATUS Prepare(WDFDEVICE d, WDFCMRESLIST a, WDFCMRESLIST b) { UNREFERENCED_PARAMETER(a); UNREFERENCED_PARAMETER(b); ask(d, TRUE); return STATUS_SUCCESS; }
NTSTATUS Add(WDFDRIVER driver, PWDFDEVICE_INIT init)
{
    WDFDEVICE d; WDF_PNPPOWER_EVENT_CALLBACKS p; NTSTATUS st; UNREFERENCED_PARAMETER(driver);
    WDF_PNPPOWER_EVENT_CALLBACKS_INIT(&p); p.EvtDevicePrepareHardware = Prepare; WdfDeviceInitSetPnpPowerEventCallbacks(init, &p);
    st = WdfDeviceCreate(&init, WDF_NO_OBJECT_ATTRIBUTES, &d); if (NT_SUCCESS(st)) ask(d, FALSE); return st;
}
NTSTATUS DriverEntry(PDRIVER_OBJECT o, PUNICODE_STRING r) { WDF_DRIVER_CONFIG c; WDF_DRIVER_CONFIG_INIT(&c, Add); return WdfDriverCreate(o, r, WDF_NO_OBJECT_ATTRIBUTES, &c, WDF_NO_HANDLE); }

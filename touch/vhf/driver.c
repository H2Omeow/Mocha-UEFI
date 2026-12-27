#include <ntddk.h>
#include <wdf.h>
#include <vhf.h>
#include "poll.h"

/* This GUID and variable are shared with the firmware runtime service. */
static GUID mocha_guid = { 0x885735a1, 0xb302, 0x48d0,
    { 0x89, 0x20, 0x4d, 0x4f, 0x43, 0x48, 0x54, 0x50 } };
static UNICODE_STRING mocha_variable = RTL_CONSTANT_STRING(L"MochaTouchState");
static const GUID stats_guid = MOCHA_DIAG_GUID;

typedef struct _MOCHA_DEVICE {
    VHFHANDLE vhf;
    WDFTIMER timer;
    BOOLEAN polling;
    WDFWAITLOCK lock;
    MochaPoll poll;
    WDFSPINLOCK stats_lock;
    MochaVhfStats published;
    ULONG last_start;
    BOOLEAN have_start;
} MOCHA_DEVICE, *PMOCHA_DEVICE;

WDF_DECLARE_CONTEXT_TYPE_WITH_NAME(MOCHA_DEVICE, MochaContext)

DRIVER_INITIALIZE DriverEntry;
EVT_WDF_DRIVER_DEVICE_ADD MochaDeviceAdd;
EVT_WDF_DEVICE_PREPARE_HARDWARE MochaPrepare;
EVT_WDF_DEVICE_RELEASE_HARDWARE MochaRelease;
EVT_WDF_DEVICE_D0_ENTRY MochaD0Entry;
EVT_WDF_DEVICE_D0_EXIT MochaD0Exit;
EVT_WDF_TIMER MochaTimer;
EVT_VHF_ASYNC_OPERATION MochaGetFeature;
EVT_WDFDEVICE_WDM_IRP_PREPROCESS MochaControl;

static ULONG clock_units(ULONG divisor)
{
    LARGE_INTEGER ticks;
    ticks.QuadPart = KeQueryInterruptTime();
    return RtlExtendedLargeIntegerDivide(ticks, divisor, NULL).LowPart;
}

static int emit_report(void *context, MtAction action, MtPoint point, MtScreen screen)
{
    PMOCHA_DEVICE device = (PMOCHA_DEVICE)context;
    uint8_t bytes[MOCHA_INPUT_REPORT_SIZE];
    HID_XFER_PACKET packet;
    NTSTATUS status;
    MochaVhfStats *s = &device->poll.stats;
    UNREFERENCED_PARAMETER(screen);
    mocha_make_report(bytes, action, point, (uint16_t)clock_units(1000));
    /* With VHF default buffering, the packet can be reused on return. */
    packet.reportBuffer = bytes;
    packet.reportBufferLen = sizeof(bytes);
    packet.reportId = MOCHA_INPUT_REPORT_ID;
    status = VhfReadReportSubmit(device->vhf, &packet);
    s->submit_status = (ULONG)status;
    if (!NT_SUCCESS(status)) {
        ++s->submit_fail;
        return MT_EMIT_FAILED;
    }
    ++s->submit_ok;
    switch (action) {
    case MT_DOWN: ++s->down; break;
    case MT_UPDATE: ++s->moves; break;
    case MT_UP: ++s->up; break;
    case MT_CANCEL: ++s->cancel; break;
    }
    return MT_EMIT_DELIVERED;
}

VOID MochaGetFeature(PVOID context, VHFOPERATIONHANDLE operation,
                     PVOID operation_context, PHID_XFER_PACKET packet)
{
    NTSTATUS status = STATUS_INVALID_PARAMETER;
    UNREFERENCED_PARAMETER(context);
    UNREFERENCED_PARAMETER(operation_context);
    if (packet && mocha_get_feature(packet->reportId, packet->reportBuffer,
                                    packet->reportBufferLen))
        status = STATUS_SUCCESS;
    (void)VhfAsyncOperationComplete(operation, status);
}

/* Only the polling/D0 owner writes the live counters. Readers take a short
 * copy lock. No firmware call or HID submission holds this spin lock. */
static void publish(PMOCHA_DEVICE device)
{
    WdfSpinLockAcquire(device->stats_lock);
    device->published = device->poll.stats;
    WdfSpinLockRelease(device->stats_lock);
}

NTSTATUS MochaControl(WDFDEVICE wdf_device, PIRP irp)
{
    PIO_STACK_LOCATION stack = IoGetCurrentIrpStackLocation(irp);
    NTSTATUS status = STATUS_BUFFER_TOO_SMALL;
    if (stack->Parameters.DeviceIoControl.IoControlCode != IOCTL_MOCHA_GET_STATS) {
        IoSkipCurrentIrpStackLocation(irp);
        return WdfDeviceWdmDispatchPreprocessedIrp(wdf_device, irp);
    }
    irp->IoStatus.Information = 0;
    if (stack->Parameters.DeviceIoControl.OutputBufferLength >= sizeof(MochaVhfStats) &&
        irp->AssociatedIrp.SystemBuffer) {
        PMOCHA_DEVICE device = MochaContext(wdf_device);
        WdfSpinLockAcquire(device->stats_lock);
        *(MochaVhfStats *)irp->AssociatedIrp.SystemBuffer = device->published;
        WdfSpinLockRelease(device->stats_lock);
        irp->IoStatus.Information = sizeof(MochaVhfStats);
        status = STATUS_SUCCESS;
    }
    irp->IoStatus.Status = status;
    IoCompleteRequest(irp, IO_NO_INCREMENT);
    return status;
}

VOID MochaTimer(WDFTIMER timer)
{
    WDFDEVICE wdf_device = (WDFDEVICE)WdfTimerGetParentObject(timer);
    PMOCHA_DEVICE device = MochaContext(wdf_device);
    MochaPoll *p = &device->poll;
    MochaVhfStats *s = &p->stats;
    uint8_t bytes[MT_SIZE];
    ULONG start, end, delay, period, length = sizeof(bytes), attributes = 0;
    NTSTATUS status;

    (void)WdfWaitLockAcquire(device->lock, NULL);
    if (!device->polling) {
        WdfWaitLockRelease(device->lock);
        return;
    }
    start = clock_units(10000);
    if (device->have_start) {
        s->gap_ms = start - device->last_start;
        if (s->gap_ms > s->max_gap_ms) s->max_gap_ms = s->gap_ms;
    }
    device->last_start = start;
    device->have_start = TRUE;
    if (p->work) {
        /* Keep the original edge until VHF accepts it. A second MTCH read
         * here could consume the release that follows a rejected DOWN. */
        mocha_deliver(p, start, emit_report, device);
    } else {
        ++s->polls;
        s->in_read = 1;
        publish(device);
        status = ExGetFirmwareEnvironmentVariable(&mocha_variable, &mocha_guid,
                                                   bytes, &length, &attributes);
        end = clock_units(10000);
        s->read_ms = end - start;
        s->in_read = 0;
        mocha_read_result(p, (ULONG)status, bytes, length, end);
        mocha_deliver(p, end, emit_report, device);
    }
    publish(device);
    period = !p->work && s->read_status == MOCHA_VARIABLE_NOT_FOUND ? MT_IDLE_MS : MT_POLL_MS;
    delay = mocha_next_delay(start, clock_units(10000), period);
    WdfTimerStart(timer, WDF_REL_TIMEOUT_IN_MS(delay));
    WdfWaitLockRelease(device->lock);
}

NTSTATUS MochaPrepare(WDFDEVICE wdf_device, WDFCMRESLIST raw, WDFCMRESLIST translated)
{
    PMOCHA_DEVICE device = MochaContext(wdf_device);
    VHF_CONFIG config;
    NTSTATUS status;
    UNREFERENCED_PARAMETER(raw);
    UNREFERENCED_PARAMETER(translated);
    VHF_CONFIG_INIT(&config, WdfDeviceWdmGetDeviceObject(wdf_device),
                    (USHORT)mocha_report_descriptor_size, (PUCHAR)mocha_report_descriptor);
    config.VhfClientContext = device;
    config.EvtVhfAsyncOperationGetFeature = MochaGetFeature;
    status = VhfCreate(&config, &device->vhf);
    if (!NT_SUCCESS(status)) return status;
    status = VhfStart(device->vhf);
    if (!NT_SUCCESS(status)) {
        VhfDelete(device->vhf, TRUE);
        device->vhf = NULL;
    }
    return status;
}

NTSTATUS MochaRelease(WDFDEVICE wdf_device, WDFCMRESLIST translated)
{
    PMOCHA_DEVICE device = MochaContext(wdf_device);
    UNREFERENCED_PARAMETER(translated);
    if (device->vhf) {
        VhfDelete(device->vhf, TRUE);
        device->vhf = NULL;
    }
    /* Removing the HID collection also retires its pending reads/contact.
       Remember a held finger across resource rebalance until a real lift. */
    {
        int wait_for_lift = device->poll.contact.wait_for_lift;
        RtlZeroMemory(&device->poll.contact, sizeof(device->poll.contact));
        device->poll.contact.wait_for_lift = wait_for_lift;
        device->poll.work = device->poll.stats.pending = MOCHA_NONE;
        publish(device);
    }
    return STATUS_SUCCESS;
}

NTSTATUS MochaD0Entry(WDFDEVICE wdf_device, WDF_POWER_DEVICE_STATE previous)
{
    PMOCHA_DEVICE device = MochaContext(wdf_device);
    UNREFERENCED_PARAMETER(previous);
    (void)WdfWaitLockAcquire(device->lock, NULL);
    device->polling = TRUE;
    device->have_start = FALSE;
    device->poll.stats.running = 1;
    publish(device);
    WdfTimerStart(device->timer, WDF_REL_TIMEOUT_IN_MS(1));
    WdfWaitLockRelease(device->lock);
    return STATUS_SUCCESS;
}

NTSTATUS MochaD0Exit(WDFDEVICE wdf_device, WDF_POWER_DEVICE_STATE target)
{
    PMOCHA_DEVICE device = MochaContext(wdf_device);
    UNREFERENCED_PARAMETER(target);
    (void)WdfWaitLockAcquire(device->lock, NULL);
    device->polling = FALSE;
    WdfWaitLockRelease(device->lock);
    /* A waiting callback must be able to acquire the lock and exit. */
    WdfTimerStop(device->timer, TRUE);
    device->poll.stats.running = 0;
    mocha_stop(&device->poll, clock_units(10000), emit_report, device);
    publish(device);
    return STATUS_SUCCESS;
}

NTSTATUS MochaDeviceAdd(WDFDRIVER driver, PWDFDEVICE_INIT init)
{
    WDF_PNPPOWER_EVENT_CALLBACKS power;
    WDF_OBJECT_ATTRIBUTES attributes;
    WDF_TIMER_CONFIG timer;
    WDFDEVICE wdf_device;
    PMOCHA_DEVICE device;
    NTSTATUS status;
    UNREFERENCED_PARAMETER(driver);

    WDF_PNPPOWER_EVENT_CALLBACKS_INIT(&power);
    power.EvtDevicePrepareHardware = MochaPrepare;
    power.EvtDeviceReleaseHardware = MochaRelease;
    power.EvtDeviceD0Entry = MochaD0Entry;
    power.EvtDeviceD0Exit = MochaD0Exit;
    WdfDeviceInitSetPnpPowerEventCallbacks(init, &power);
    WDF_OBJECT_ATTRIBUTES_INIT_CONTEXT_TYPE(&attributes, MOCHA_DEVICE);
    attributes.ExecutionLevel = WdfExecutionLevelPassive;
    attributes.SynchronizationScope = WdfSynchronizationScopeNone;
    status = WdfDeviceInitAssignWdmIrpPreprocessCallback(init, MochaControl, IRP_MJ_DEVICE_CONTROL, NULL, 0);
    if (!NT_SUCCESS(status)) return status;
    status = WdfDeviceCreate(&init, &attributes, &wdf_device);
    if (!NT_SUCCESS(status)) return status;
    device = MochaContext(wdf_device);

    WDF_OBJECT_ATTRIBUTES_INIT(&attributes);
    attributes.ParentObject = wdf_device;
    status = WdfSpinLockCreate(&attributes, &device->stats_lock);
    if (!NT_SUCCESS(status)) return status;
    device->poll.stats.magic = MOCHA_STATS_MAGIC;
    device->poll.stats.version = MOCHA_STATS_VERSION;
    device->poll.stats.size = sizeof(MochaVhfStats);
    device->poll.stats.decode = MOCHA_NO_DECODE;
    publish(device);
    status = WdfDeviceCreateDeviceInterface(wdf_device, &stats_guid, NULL);
    if (!NT_SUCCESS(status)) return status;
    status = WdfWaitLockCreate(&attributes, &device->lock);
    if (!NT_SUCCESS(status)) return status;
    /* KMDF passive timers run on a system worker thread and are one-shot. */
    WDF_TIMER_CONFIG_INIT(&timer, MochaTimer);
    timer.AutomaticSerialization = FALSE;
    attributes.ExecutionLevel = WdfExecutionLevelPassive;
    timer.UseHighResolutionTimer = TRUE;
    status = WdfTimerCreate(&timer, &attributes, &device->timer);
    if (status == STATUS_NOT_SUPPORTED || status == STATUS_INVALID_PARAMETER) {
        timer.UseHighResolutionTimer = FALSE;
        status = WdfTimerCreate(&timer, &attributes, &device->timer);
    }
    return status;
}

NTSTATUS DriverEntry(PDRIVER_OBJECT object, PUNICODE_STRING registry_path)
{
    WDF_DRIVER_CONFIG config;
    WDF_DRIVER_CONFIG_INIT(&config, MochaDeviceAdd);
    return WdfDriverCreate(object, registry_path, WDF_NO_OBJECT_ATTRIBUTES,
                           &config, WDF_NO_HANDLE);
}

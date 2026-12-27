/* SPDX-License-Identifier: GPL-2.0 */
/*
 * mochacpu.sys, second step: tells temperatures, speed and supply of the processors, and sets their speed when a program asks for it.
 *
 * It is a driver without a device in the firmware's tables: a service that somebody starts (sc start mochacpu) and stops. It does
 * not start with Windows. If it ever stopped the tablet, the next start of Windows would be without it.
 */
#include "soc.h"

#define FRESH_MS 250
#define WATCH_MS 100

_Static_assert(MOCHA_CPU_READ == CTL_CODE(FILE_DEVICE_UNKNOWN, 0x800, METHOD_BUFFERED, FILE_READ_ACCESS), "code");
_Static_assert(MOCHA_CPU_SET == CTL_CODE(FILE_DEVICE_UNKNOWN, 0x801, METHOD_BUFFERED, FILE_WRITE_ACCESS), "code");
_Static_assert(sizeof(struct mocha_cpu_reading) == 4 * (31 + 3 * MOCHA_SENSORS + MOCHA_ZONES + MOCHA_CLOCKS + MOCHA_FUSES), "no holes");

DRIVER_INITIALIZE DriverEntry;
static DRIVER_UNLOAD Unload;
_Dispatch_type_(IRP_MJ_CREATE) _Dispatch_type_(IRP_MJ_CLOSE) static DRIVER_DISPATCH OpenClose;
_Dispatch_type_(IRP_MJ_CLEANUP) static DRIVER_DISPATCH Cleanup;
_Dispatch_type_(IRP_MJ_SHUTDOWN) static DRIVER_DISPATCH Shutdown;
static KSTART_ROUTINE Watch;
_Dispatch_type_(IRP_MJ_DEVICE_CONTROL) static DRIVER_DISPATCH Control;

static struct {
	struct soc soc;
	KGUARDED_MUTEX one;			/* one reading or change at a time */
	struct mocha_cpu_reading last;
	ULONGLONG when;				/* of the last one, 100 ns; 0: none yet */
	PFILE_OBJECT owner;			/* the handle that asked for the speed; compared, never used */
	PKTHREAD watch;
	KEVENT stop;
} all;

static UNICODE_STRING device_name = RTL_CONSTANT_STRING(L"\\Device\\MochaCpu");
static UNICODE_STRING link_name = RTL_CONSTANT_STRING(L"\\DosDevices\\MochaCpu");

static PUCHAR map(ULONG address)
{
	PHYSICAL_ADDRESS a;

	a.QuadPart = address;
	return MmMapIoSpaceEx(a, PAGE_BYTES, PAGE_READWRITE | PAGE_NOCACHE);
}

NTSTATUS soc_map(struct soc *s)
{
	s->car = map(CAR_BASE);
	s->fuse = map(FUSE_PAGE);
	s->thermal = map(THERMAL_BASE);
	s->bus = map(BUS_BASE);
	s->pmc = map(PMC_PAGE);
	return s->car && s->fuse && s->thermal && s->bus && s->pmc ? STATUS_SUCCESS : STATUS_INSUFFICIENT_RESOURCES;
}

void soc_unmap(struct soc *s)
{
	PUCHAR *all_of_them[] = { &s->car, &s->fuse, &s->thermal, &s->bus, &s->pmc };
	ULONG i;

	for (i = 0; i < RTL_NUMBER_OF(all_of_them); ++i) {
		if (*all_of_them[i])
			MmUnmapIoSpace(*all_of_them[i], PAGE_BYTES);
		*all_of_them[i] = NULL;
	}
}

static void look(struct mocha_cpu_reading *to)
{
	ULONGLONG now;

	KeAcquireGuardedMutex(&all.one);
	now = KeQueryInterruptTime();
	if (!all.when || now - all.when >= FRESH_MS * 10000ull) {
		RtlZeroMemory(&all.last, sizeof(all.last));
		all.last.version = MOCHA_CPU_VERSION;
		all.last.bytes = sizeof(all.last);
		thermal_read(&all.soc, &all.last);
		clock_read(&all.soc, &all.last);
		rail_read(&all.soc, &all.last);
		level_read(&all.soc, &all.last);
		all.when = now = KeQueryInterruptTime();
	}
	*to = all.last;
	to->age_ms = (ULONG)((now - all.when) / 10000);
	KeReleaseGuardedMutex(&all.one);
}

/* Above everything that programs do: they may keep all processors busy. */
static void Watch(PVOID unused)
{
	LARGE_INTEGER pause;
	u32 changes;

	UNREFERENCED_PARAMETER(unused);
	KeSetPriorityThread(KeGetCurrentThread(), LOW_REALTIME_PRIORITY);
	pause.QuadPart = -WATCH_MS * 10000ll;
	while (KeWaitForSingleObject(&all.stop, Executive, KernelMode, FALSE, &pause) == STATUS_TIMEOUT) {
		KeAcquireGuardedMutex(&all.one);
		changes = all.soc.changes;
		level_watch(&all.soc);
		if (all.soc.changes != changes)
			all.when = 0;				/* what was read before is not true any more */
		KeReleaseGuardedMutex(&all.one);
	}
}

static NTSTATUS watch_start(void)
{
	HANDLE thread;
	NTSTATUS status;

	KeInitializeEvent(&all.stop, NotificationEvent, FALSE);
	status = PsCreateSystemThread(&thread, THREAD_ALL_ACCESS, NULL, NULL, NULL, Watch, NULL);
	if (!NT_SUCCESS(status))
		return status;
	/* The handle is good, and so is the thread behind it: this cannot fail. */
	status = ObReferenceObjectByHandle(thread, SYNCHRONIZE, *PsThreadType, KernelMode, (PVOID *)&all.watch, NULL);
	ZwClose(thread);
	return status;
}

static NTSTATUS set(const struct mocha_cpu_request *q, PFILE_OBJECT who)
{
	NTSTATUS status;

	if (q->version != MOCHA_CPU_VERSION)
		return STATUS_REVISION_MISMATCH;
	KeAcquireGuardedMutex(&all.one);
	status = all.watch ? level_set(&all.soc, q->khz, q->limit) : STATUS_DEVICE_NOT_READY;
	if (NT_SUCCESS(status))
		all.owner = who;
	all.when = 0;
	KeReleaseGuardedMutex(&all.one);
	return status;
}

static void back(ULONG why)
{
	KeAcquireGuardedMutex(&all.one);
	level_back(&all.soc, why);
	all.owner = NULL;
	all.when = 0;
	KeReleaseGuardedMutex(&all.one);
}

static NTSTATUS finish(PIRP irp, NTSTATUS status, ULONG bytes)
{
	irp->IoStatus.Status = status;
	irp->IoStatus.Information = bytes;
	IoCompleteRequest(irp, IO_NO_INCREMENT);
	return status;
}

static NTSTATUS OpenClose(PDEVICE_OBJECT device, PIRP irp)
{
	UNREFERENCED_PARAMETER(device);
	return finish(irp, STATUS_SUCCESS, 0);
}

/* The last program has closed this handle, or it has ended, however it ended. */
static NTSTATUS Cleanup(PDEVICE_OBJECT device, PIRP irp)
{
	UNREFERENCED_PARAMETER(device);
	if (IoGetCurrentIrpStackLocation(irp)->FileObject == all.owner)
		back(MOCHA_BACK_CLOSED);
	return finish(irp, STATUS_SUCCESS, 0);
}

/* The firmware finds everything as it left it. */
static NTSTATUS Shutdown(PDEVICE_OBJECT device, PIRP irp)
{
	UNREFERENCED_PARAMETER(device);
	back(MOCHA_BACK_SHUTDOWN);
	KeAcquireGuardedMutex(&all.one);
	if (all.soc.level <= 0)
		trip_off(&all.soc);
	KeReleaseGuardedMutex(&all.one);
	return finish(irp, STATUS_SUCCESS, 0);
}

static NTSTATUS Control(PDEVICE_OBJECT device, PIRP irp)
{
	const PIO_STACK_LOCATION at = IoGetCurrentIrpStackLocation(irp);

	UNREFERENCED_PARAMETER(device);
	if (at->Parameters.DeviceIoControl.IoControlCode == MOCHA_CPU_SET) {
		if (at->Parameters.DeviceIoControl.InputBufferLength < sizeof(struct mocha_cpu_request))
			return finish(irp, STATUS_BUFFER_TOO_SMALL, 0);
		return finish(irp, set(irp->AssociatedIrp.SystemBuffer, at->FileObject), 0);
	}
	if (at->Parameters.DeviceIoControl.IoControlCode != MOCHA_CPU_READ)
		return finish(irp, STATUS_INVALID_DEVICE_REQUEST, 0);
	if (at->Parameters.DeviceIoControl.OutputBufferLength < sizeof(struct mocha_cpu_reading))
		return finish(irp, STATUS_BUFFER_TOO_SMALL, 0);
	look(irp->AssociatedIrp.SystemBuffer);
	return finish(irp, STATUS_SUCCESS, sizeof(struct mocha_cpu_reading));
}

static void Unload(PDRIVER_OBJECT driver)
{
	IoUnregisterShutdownNotification(driver->DeviceObject);
	(void)IoDeleteSymbolicLink(&link_name);
	if (all.watch) {
		KeSetEvent(&all.stop, IO_NO_INCREMENT, FALSE);
		KeWaitForSingleObject(all.watch, Executive, KernelMode, FALSE, NULL);
		ObDereferenceObject(all.watch);
	}
	level_back(&all.soc, 0);
	if (all.soc.level <= 0) {			/* else the switch-off at 97 degrees has to go on without the driver */
		trip_off(&all.soc);
		thermal_stop(&all.soc);
	}
	rail_close(&all.soc);
	soc_unmap(&all.soc);
	IoDeleteDevice(driver->DeviceObject);
}

NTSTATUS DriverEntry(PDRIVER_OBJECT driver, PUNICODE_STRING path)
{
	PDEVICE_OBJECT device;
	NTSTATUS status;

	UNREFERENCED_PARAMETER(path);
	RtlZeroMemory(&all, sizeof(all));
	KeInitializeGuardedMutex(&all.one);
	status = IoCreateDevice(driver, 0, &device_name, FILE_DEVICE_UNKNOWN, FILE_DEVICE_SECURE_OPEN, FALSE, &device);
	if (!NT_SUCCESS(status))
		return status;
	status = soc_map(&all.soc);
	if (NT_SUCCESS(status))
		status = IoCreateSymbolicLink(&link_name, &device_name);
	if (!NT_SUCCESS(status)) {
		soc_unmap(&all.soc);
		IoDeleteDevice(device);
		return status;
	}
	/* Without temperatures it stays all the same, so that a program can ask why. */
	(void)thermal_start(&all.soc);
	(void)trip_on(&all.soc);
	(void)level_start(&all.soc);
	(void)watch_start();
	(void)IoRegisterShutdownNotification(device);
	driver->MajorFunction[IRP_MJ_CREATE] = OpenClose;
	driver->MajorFunction[IRP_MJ_CLOSE] = OpenClose;
	driver->MajorFunction[IRP_MJ_CLEANUP] = Cleanup;
	driver->MajorFunction[IRP_MJ_SHUTDOWN] = Shutdown;
	driver->MajorFunction[IRP_MJ_DEVICE_CONTROL] = Control;
	driver->DriverUnload = Unload;
	return STATUS_SUCCESS;
}

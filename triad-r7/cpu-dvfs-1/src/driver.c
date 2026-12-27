/* SPDX-License-Identifier: GPL-2.0 */
/*
 * mochacpu.sys, first step: tells temperatures, speed and supply of the processors, and changes none of them.
 *
 * It is a driver without a device in the firmware's tables: a service that somebody starts (sc start mochacpu) and stops. It does
 * not start with Windows. If it ever stopped the tablet, the next start of Windows would be without it.
 */
#include "soc.h"

#define FRESH_MS 250

_Static_assert(MOCHA_CPU_READ == CTL_CODE(FILE_DEVICE_UNKNOWN, 0x800, METHOD_BUFFERED, FILE_READ_ACCESS), "code");
_Static_assert(sizeof(struct mocha_cpu_reading) == 4 * (21 + 3 * MOCHA_SENSORS + MOCHA_ZONES + MOCHA_CLOCKS + MOCHA_FUSES), "no holes");

DRIVER_INITIALIZE DriverEntry;
static DRIVER_UNLOAD Unload;
_Dispatch_type_(IRP_MJ_CREATE) _Dispatch_type_(IRP_MJ_CLOSE) static DRIVER_DISPATCH OpenClose;
_Dispatch_type_(IRP_MJ_DEVICE_CONTROL) static DRIVER_DISPATCH Control;

static struct {
	struct soc soc;
	KGUARDED_MUTEX one;			/* one reading at a time */
	struct mocha_cpu_reading last;
	ULONGLONG when;				/* of the last one, 100 ns; 0: none yet */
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
	return s->car && s->fuse && s->thermal && s->bus ? STATUS_SUCCESS : STATUS_INSUFFICIENT_RESOURCES;
}

void soc_unmap(struct soc *s)
{
	PUCHAR *all_of_them[] = { &s->car, &s->fuse, &s->thermal, &s->bus };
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
		all.when = now = KeQueryInterruptTime();
	}
	*to = all.last;
	to->age_ms = (ULONG)((now - all.when) / 10000);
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

static NTSTATUS Control(PDEVICE_OBJECT device, PIRP irp)
{
	const PIO_STACK_LOCATION at = IoGetCurrentIrpStackLocation(irp);

	UNREFERENCED_PARAMETER(device);
	if (at->Parameters.DeviceIoControl.IoControlCode != MOCHA_CPU_READ)
		return finish(irp, STATUS_INVALID_DEVICE_REQUEST, 0);
	if (at->Parameters.DeviceIoControl.OutputBufferLength < sizeof(struct mocha_cpu_reading))
		return finish(irp, STATUS_BUFFER_TOO_SMALL, 0);
	look(irp->AssociatedIrp.SystemBuffer);
	return finish(irp, STATUS_SUCCESS, sizeof(struct mocha_cpu_reading));
}

static void Unload(PDRIVER_OBJECT driver)
{
	(void)IoDeleteSymbolicLink(&link_name);
	thermal_stop(&all.soc);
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
	driver->MajorFunction[IRP_MJ_CREATE] = OpenClose;
	driver->MajorFunction[IRP_MJ_CLOSE] = OpenClose;
	driver->MajorFunction[IRP_MJ_DEVICE_CONTROL] = Control;
	driver->DriverUnload = Unload;
	return STATUS_SUCCESS;
}

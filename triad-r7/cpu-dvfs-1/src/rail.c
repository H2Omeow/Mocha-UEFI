/* SPDX-License-Identifier: GPL-2.0 */
/*
 * The processors' supply: SMPS123 of the power chip TPS65913, at 0x58 on I2C5. Four registers are read, none is written.
 *
 * The bus is shared. The graphics driver switches the GPU's supply on it, the driver of the USB port will use it, too. Who wants to
 * use it takes \BaseNamedObjects\MochaI2C5BusV1 (../../usb-otg-1/README.md, section 4). The graphics driver makes this event; the
 * others only open it. If it is not there, the graphics driver is an old one that would talk in between: then the bus is not
 * touched, and the answer is STATUS_OBJECT_NAME_NOT_FOUND.
 *
 * The packets are those of the graphics driver (../../gpu-windows-driver/hw/power.c), which are known to work on the board. The
 * controller is left as it was found: the firmware switches the tablet off with it.
 */
#include "soc.h"

#define RST_ENB_I2C5		(1u << 15)
#define CNFG			0x00
#define   PACKETS		(1u << 11 | 1u << 10)
#define   SEND			(1u << 9)
#define TX			0x50
#define RX			0x54
#define FIFO_CONTROL		0x5c
#define FIFO_STATUS		0x60
#define   EMPTY			(8u << 4)
#define STATUS			0x68
#define   DONE			(1u << 7)
#define   REFUSED		(1u << 3 | 1u << 2)
#define CHIP			(0x58u << 1)
#define READ_IT			(1u << 19)
#define REPEAT			(1u << 16)
#define SMPS12_CTRL		0x20
#define LOCK_MS			100
#define GIVE_UP			10

static NTSTATUS find_lock(struct soc *s)
{
	static UNICODE_STRING name = RTL_CONSTANT_STRING(L"\\BaseNamedObjects\\MochaI2C5BusV1");
	OBJECT_ATTRIBUTES oa;
	NTSTATUS status;

	if (s->bus_lock)
		return STATUS_SUCCESS;
	InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	status = ZwOpenEvent(&s->bus_lock_handle, EVENT_ALL_ACCESS, &oa);
	if (!NT_SUCCESS(status)) {
		s->bus_lock_handle = NULL;
		return status;
	}
	status = ObReferenceObjectByHandle(s->bus_lock_handle, EVENT_ALL_ACCESS, *ExEventObjectType, KernelMode, (PVOID *)&s->bus_lock,
					   NULL);
	if (!NT_SUCCESS(status)) {
		(void)ZwClose(s->bus_lock_handle);
		s->bus_lock_handle = NULL;
		s->bus_lock = NULL;
	}
	return status;
}

void rail_close(struct soc *s)
{
	if (s->bus_lock)
		ObDereferenceObject(s->bus_lock);
	if (s->bus_lock_handle)
		(void)ZwClose(s->bus_lock_handle);
	s->bus_lock = NULL;
	s->bus_lock_handle = NULL;
}

static BOOLEAN bus_free(struct soc *s)
{
	if (!(rd(s->car, ENB_H) & RST_ENB_I2C5) || (rd(s->car, RST_H) & RST_ENB_I2C5))
		return FALSE;
	return (rd(s->bus, CNFG) & (PACKETS | SEND)) == PACKETS && (rd(s->bus, FIFO_STATUS) & 0xff) == EMPTY;
}

/* Until one of the bits is there. At most 10 ms, but not after the chip has refused. */
static NTSTATUS wait_for(struct soc *s, u32 r, u32 bits)
{
	u32 i;

	for (i = 0; i < 1000; ++i) {
		if (rd(s->bus, STATUS) & REFUSED)
			return STATUS_NO_SUCH_DEVICE;
		if (rd(s->bus, r) & bits)
			return STATUS_SUCCESS;
		KeStallExecutionProcessor(10);
	}
	return STATUS_IO_TIMEOUT;
}

static NTSTATUS packet(struct soc *s, u32 address, u32 *data)
{
	NTSTATUS status = STATUS_SUCCESS;

	wr(s->bus, STATUS, rd(s->bus, STATUS));
	wr(s->bus, TX, 1u << 4 | 1u << 16);
	wr(s->bus, TX, 0);				/* one byte */
	wr(s->bus, TX, address);
	if (address & READ_IT) {
		status = wait_for(s, FIFO_STATUS, 15);
		if (NT_SUCCESS(status))
			*data = rd(s->bus, RX) & 0xff;
	} else {
		wr(s->bus, TX, *data);
	}
	if (NT_SUCCESS(status))
		status = wait_for(s, STATUS, DONE);
	if (NT_SUCCESS(status) && (rd(s->bus, FIFO_STATUS) & 0xff) != EMPTY)
		status = STATUS_DEVICE_PROTOCOL_ERROR;
	if (!NT_SUCCESS(status)) {			/* empty queues for whoever comes next */
		wr(s->bus, FIFO_CONTROL, rd(s->bus, FIFO_CONTROL) | 3);
		KeStallExecutionProcessor(100);
	}
	return status;
}

static NTSTATUS chip_read(struct soc *s, u32 r, u32 *value)
{
	NTSTATUS status = packet(s, CHIP | REPEAT, &r);

	return NT_SUCCESS(status) ? packet(s, CHIP | 1 | READ_IT, value) : status;
}

/* 0.5 V is 6, 10 mV for each step; all of it twice with the upper bit, which is the range in VOLTAGE. In FORCE that bit has another
 * meaning: it tells which of the two registers counts. */
static u32 millivolts(u32 v)
{
	const u32 code = v & 0x7f, mv = !code ? 0 : code < 6 ? 500 : 500 + (code - 6) * 10;

	return v & 0x80 ? 2 * mv : mv;
}

void rail_read(struct soc *s, struct mocha_cpu_reading *r)
{
	LARGE_INTEGER wait;
	u32 i;

	if (s->bus_failures >= GIVE_UP) {
		r->rail = STATUS_IO_DEVICE_ERROR;
		return;
	}
	r->rail = find_lock(s);
	if (!NT_SUCCESS(r->rail))
		return;
	wait.QuadPart = -10000ll * LOCK_MS;
	if (KeWaitForSingleObject(s->bus_lock, Executive, KernelMode, FALSE, &wait) != STATUS_SUCCESS) {
		r->rail = STATUS_DEVICE_BUSY;
		return;
	}
	r->rail = bus_free(s) ? STATUS_SUCCESS : STATUS_DEVICE_NOT_READY;
	for (i = 0; i < RTL_NUMBER_OF(r->rail_register) && NT_SUCCESS(r->rail); ++i)
		r->rail = chip_read(s, SMPS12_CTRL + i, &r->rail_register[i]);
	KeSetEvent(s->bus_lock, IO_NO_INCREMENT, FALSE);
	if (!NT_SUCCESS(r->rail)) {
		++s->bus_failures;
		return;
	}
	s->bus_failures = 0;
	r->rail_mv[0] = millivolts((r->rail_register[2] & 0x7f) | (r->rail_register[3] & 0x80));
	r->rail_mv[1] = millivolts(r->rail_register[3]);
}

/* The GK20A under Windows: what ../hw needs from the system, and what the rest of the driver asks of an engine.
 *
 * A context of Windows is a channel of the hardware. One buffer runs at a time, and the driver's own fence behind it says
 * when it is done. The worker thread sleeps until the interrupt, or for a moment if none comes, and looks itself each time.
 * Any error at all: the reason is kept and the GPU loses its power at once. It gets it back when Windows resets the
 * adapter, with all channels, in some ten milliseconds.
 *
 * The lock keeps ../hw to one caller at a time. It may be held while memory.c hands out pages, never the other way round. */
#include "mgp.h"
#include "../hw/gk20a.h"
#ifdef MGP_MODEL
#include "../test/vm_model.h"			/* a GPU in software: only in one of the builds for the virtual machine */
#endif

#define FIRMWARE	L"\\SystemRoot\\System32\\drivers\\NETB_img.bin"
#define FIRMWARE_MOST	(256u << 10)
#define WINDOW_BYTES	(64u << 10)		/* of BAR1: the 512 bytes of each channel, and a page before them */
#define PAGING_US	2000000			/* for 1024 words of copies, up to 1.6 GB: far more than Windows ever asks for */

C_ASSERT((int)MAP_BAR0 == GK_BAR0 && (int)MAP_BAR1 == GK_BAR1 && (int)MAP_CAR == GK_CAR && (int)MAP_PMC == GK_PMC &&
	 (int)MAP_MC == GK_MC && (int)MAP_I2C5 == GK_I2C && (int)MAPS == GK_BLOCKS);
C_ASSERT(VA_BITS == GK_VA_BITS && KERNEL_PDE == GK_KERNEL_ENTRY);
C_ASSERT(MOCHA_GPU_NOTES == GK_NOTES && MOCHA_GPU_DUMP == GK_DUMP);

typedef struct _GPU {
	struct gk20a G;
	KMUTEX Lock;
	PVOID File;
	BOOLEAN Graphics;			/* worth trying: the firmware is there, and it has not failed yet */
	BOOLEAN Patient;			/* what runs now is not given up because Windows is in a hurry */
	ULONG Starts, Stops, Last;
	MOCHA_GPU_STATE Shown;
} GPU;

/* ------------------------------------------------------------------ what ../hw asks for */

static u32 Read(void *context, u32 block, u32 offset)
{
	ADAPTER *a = context;

#ifdef MGP_MODEL
	return MgpModelRead(a, block, offset);
#else
	return READ_REGISTER_ULONG((volatile ULONG *)(a->Map[block].Va + offset));
#endif
}

static void Write(void *context, u32 block, u32 offset, u32 value)
{
	ADAPTER *a = context;

#ifdef MGP_MODEL
	MgpModelWrite(a, block, offset, value);
#else
	WRITE_REGISTER_ULONG((volatile ULONG *)(a->Map[block].Va + offset), value);
#endif
}

static u64 Time(void *context)
{
	LARGE_INTEGER f, t;

	UNREFERENCED_PARAMETER(context);
	t = KeQueryPerformanceCounter(&f);
	return (u64)t.QuadPart / (u64)f.QuadPart * 1000000 + (u64)t.QuadPart % (u64)f.QuadPart * 1000000 / (u64)f.QuadPart;
}

/* At least that long. A sleep ends with a tick of the system clock, which may come early, so the time is looked at. */
static void Wait(void *context, u32 us)
{
	LARGE_INTEGER sleep;
	u64 end;

	if (us < 2000) {
		for (; us > 50; us -= 50)
			KeStallExecutionProcessor(50);
		KeStallExecutionProcessor(us);
		return;
	}
	end = Time(context) + us;
	sleep.QuadPart = -10ll * us;
	do
		KeDelayExecutionThread(KernelMode, FALSE, &sleep);
	while (Time(context) < end);
}

static void Rest(void *context, u32 us)
{
	ADAPTER *a = context;
	LARGE_INTEGER sleep;

	if (us < 50) {
		KeStallExecutionProcessor(us);
		return;
	}
	sleep.QuadPart = -10ll * us;
	KeWaitForSingleObject(&a->Signal, Executive, KernelMode, FALSE, &sleep);
}

static void Barrier(void *context)
{
	UNREFERENCED_PARAMETER(context);
	_DataSynchronizationBarrier();
}

static void *Take(void *context, u32 bytes, u64 *pa)
{
	UINT64 at = 0;
	PVOID va = MgpKernelTake(context, bytes, &at);

	*pa = at;
	return va;
}

static u64 Map(void *context, u64 pa, u32 pages, u32 how)
{
	return MgpKernelMap(context, pa, pages, how == GK_CACHED ? 0 : how == GK_READ_ONLY ? PTE_VOLATILE | PTE_READ_ONLY :
										    PTE_VOLATILE);
}

static int Hurry(void *context)
{
	ADAPTER *a = context;
	GPU *x = a->EngineState;

	return x && !x->Patient && MgpHurry(a);
}

static void Settle(void *context)
{
	MgpSettle(context);
}

static void Stage(void *context, u32 at)
{
	MgpAttemptAt(context, at);
}

/* ------------------------------------------------------------------ helpers */

static VOID Lock(GPU *x)
{
	KeWaitForSingleObject(&x->Lock, Executive, KernelMode, FALSE, NULL);
}

static VOID Release(GPU *x)
{
	KeReleaseMutex(&x->Lock, FALSE);
}

static NTSTATUS Status(const GPU *x, int e)
{
	switch (e) {
	case GK_OK:
		return STATUS_SUCCESS;
	case GK_NO_MEMORY:
		return STATUS_INSUFFICIENT_RESOURCES;
	case GK_STOPPED:
		return STATUS_CANCELLED;
	default:				/* one of ours: 'G', where the start was, what it was */
		return (NTSTATUS)(0xe0470000u | x->G.at << 8 | (ULONG)e);
	}
}

static VOID Describe(const GPU *x, MOCHA_GPU_STATE *s)
{
	const struct gk20a *g = &x->G;
	ULONG i;

	s->engine = MOCHA_GPU_ENGINE_GK20A;
	s->at = g->at;
	s->error = g->error;
	s->on = (unsigned)g->on;
	s->graphics = (unsigned)g->graphics;
	s->remap = (unsigned)g->remap;
	s->starts = x->Starts;
	s->stops = x->Stops;
	s->last = x->Last;
	s->boot0 = g->boot0;
	s->enables = g->enables;
	s->broken = g->broken;
	s->pll_us = g->pll_us;
	s->ready_us = g->ready_us;
	s->start_us = g->start_us;
	s->image_bytes = g->image_bytes;
	s->zcull_bytes = g->zcull_bytes;
	s->counter_bytes = g->counter_bytes;
	s->fbps = g->fbps;
	s->zculls = g->zculls;
	s->fault_in = g->fault_in;
	for (i = 0; i < RTL_NUMBER_OF(s->fault); ++i)
		s->fault[i] = g->fault[i];
	for (i = 0; i < RTL_NUMBER_OF(s->odd); ++i)
		s->odd[i] = g->odd[i];
	s->methods_done = g->methods_done;
	s->dumped = g->dumped;
	for (i = 0; i < GK_DUMP; ++i)
		s->dump[i] = g->dump[i];
	s->notes = g->notes;
	for (i = 0; i < GK_NOTES; ++i) {
		s->note[i].what = g->note[i].what;
		s->note[i].a = g->note[i].a;
		s->note[i].b = g->note[i].b;
		s->note[i].us = g->note[i].us;
	}
}

/* Into the registry, under the lock. */
static VOID Keep(ADAPTER *a, GPU *x, PCWSTR name)
{
	RtlZeroMemory(&x->Shown, sizeof(x->Shown));
	x->Shown.magic = MOCHA_GPU_STATE_MAGIC;
	x->Shown.abi = MOCHA_GPU_ABI;
	x->Shown.bytes = sizeof(x->Shown);
	x->Shown.interrupts = (unsigned)a->Counts[N_INTERRUPT];
	Describe(x, &x->Shown);
	MgpKeep(name, &x->Shown, sizeof(x->Shown));
}

/* Something went wrong. The GPU is switched off before it does more, and stays off until Windows resets the adapter. */
static NTSTATUS Broken(ADAPTER *a, GPU *x, int e, FAULT *f)
{
	int write = 0;
	u64 va = 0;

	x->Last = (ULONG)e;
	++x->Stops;
	if (f && gk_page_fault(&x->G, &va, &write)) {
		f->Page = TRUE;
		f->Write = write != 0;
		f->Va = va;
	} else if (f) {
		f->Code = (ULONG)e << 24 | x->G.fault_in << 20 | (x->G.fault[0] & 0xfffff);
	}
	Keep(a, x, L"StateFault");
	gk_stop(&x->G);
	return Status(x, e);
}

/* Off, and from the beginning. If the graphics unit does not come up, the rest of the GPU is started without it. */
static int Begin(ADAPTER *a, GPU *x)
{
	int e;

	x->Patient = TRUE;
	++x->Starts;
	e = gk_start(&x->G, x->Graphics);
	if (e && x->Graphics && x->G.at >= GK_AT_GRAPHICS_RESET) {
		x->Last = (ULONG)e;
		Keep(a, x, L"StateGraphics");
		x->Graphics = FALSE;
		++x->Starts;
		e = gk_start(&x->G, 0);
	}
	if (e)
		x->Last = (ULONG)e;
	a->Info.graphics_ready = (unsigned)x->G.graphics;
	Keep(a, x, L"State");
	x->Patient = FALSE;
	return e;
}

/* NVIDIA's firmware for the graphics unit, out of the tablet's own Android. Without it the driver can only copy. It is
 * looked at by size and checksum only, in ../hw/gr.c. */
static NTSTATUS ReadFirmware(GPU *x)
{
	FILE_STANDARD_INFORMATION info;
	OBJECT_ATTRIBUTES oa;
	IO_STATUS_BLOCK io;
	UNICODE_STRING name;
	NTSTATUS status;
	HANDLE file;

	RtlInitUnicodeString(&name, FIRMWARE);
	InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	status = ZwCreateFile(&file, FILE_READ_DATA | SYNCHRONIZE, &oa, &io, NULL, FILE_ATTRIBUTE_NORMAL, FILE_SHARE_READ, FILE_OPEN,
			      FILE_SYNCHRONOUS_IO_NONALERT | FILE_NON_DIRECTORY_FILE, NULL, 0);
	if (!NT_SUCCESS(status))
		return status;
	status = ZwQueryInformationFile(file, &io, &info, sizeof(info), FileStandardInformation);
	if (NT_SUCCESS(status) && (info.EndOfFile.QuadPart <= 0 || info.EndOfFile.QuadPart > FIRMWARE_MOST))
		status = STATUS_FILE_INVALID;
	if (NT_SUCCESS(status)) {
		x->File = ExAllocatePoolWithTag(NonPagedPoolNx, (SIZE_T)info.EndOfFile.QuadPart, MGP_TAG);
		status = x->File ? ZwReadFile(file, NULL, NULL, NULL, &io, x->File, (ULONG)info.EndOfFile.QuadPart, NULL, NULL) :
				   STATUS_NO_MEMORY;
		if (NT_SUCCESS(status) && io.Information == (ULONG_PTR)info.EndOfFile.QuadPart) {
			x->G.firmware = x->File;
			x->G.firmware_bytes = (u32)info.EndOfFile.QuadPart;
		}
	}
	ZwClose(file);
	return status;
}

static NTSTATUS MapRegisters(ADAPTER *a)
{
#ifdef MGP_MODEL
	return MgpModelStart(a);
#else
	static const struct { ULONG Which, Pa; } soc[] = {
		{ MAP_CAR, 0x60006000 }, { MAP_PMC, 0x7000e000 }, { MAP_MC, 0x70019000 }, { MAP_I2C5, 0x7000d000 }
	};
	NTSTATUS status = MgpMap(a, MAP_BAR0, (UINT64)a->Bar0.QuadPart, a->Bar0Bytes);
	ULONG i;

	if (NT_SUCCESS(status))
		status = MgpMap(a, MAP_BAR1, (UINT64)a->Bar1.QuadPart, WINDOW_BYTES);
	for (i = 0; i < RTL_NUMBER_OF(soc) && NT_SUCCESS(status); ++i)
		status = MgpMap(a, soc[i].Which, soc[i].Pa, PAGE_SIZE);
	return status;
#endif
}

/* ------------------------------------------------------------------ what the driver asks of an engine */

static VOID Discard(ADAPTER *a, GPU *x)
{
	a->EngineState = NULL;			/* an interrupt routine that comes now finds nothing */
	MgpSettle(a);
	if (x->File)
		ExFreePoolWithTag(x->File, MGP_TAG);
	ExFreePoolWithTag(x, MGP_TAG);
}

static NTSTATUS Start(ADAPTER *a)
{
	static const struct gk_os os = { NULL, Read, Write, Wait, Rest, Time, Barrier, Take, Map, Hurry, Settle, Stage };
	GPU *x = ExAllocatePoolWithTag(NonPagedPoolNx, sizeof(*x), MGP_TAG);
	NTSTATUS status;
	int e;

	if (!x)
		return STATUS_NO_MEMORY;
	RtlZeroMemory(x, sizeof(*x));
	KeInitializeMutex(&x->Lock, 0);
	x->G.os = os;
	x->G.os.context = a;
	x->G.kernel_leaf = a->Kernel.Pa;
	a->EngineState = x;
	status = MapRegisters(a);
	if (NT_SUCCESS(status)) {
		MgpRecord(a, L"firmware", ReadFirmware(x));
		Lock(x);
		e = gk_prepare(&x->G);
		x->Graphics = !e && x->G.firmware;
		status = Status(x, e);
		if (NT_SUCCESS(status))
			status = MgpAttempt(a);		/* from here on the hardware is touched */
		if (NT_SUCCESS(status))
			status = Status(x, Begin(a, x));
		Release(x);
	}
	if (!NT_SUCCESS(status)) {
		Discard(a, x);
		return status;
	}
	a->Info.engine = MOCHA_GPU_ENGINE_GK20A;
	a->Info.boot0 = x->G.boot0;
	a->Info.chipset = x->G.boot0 >> 20 & 0x1ff;
	a->Info.clock_khz = 252000;
	a->Info.gpcs = a->Info.tpcs = 1;
	a->Info.class_3d = 0xa297;
	a->Info.class_compute = 0xa0c0;
	a->Info.class_copy = 0xa0b5;
	a->Info.class_2d = 0x902d;
	a->Info.class_m2mf = 0xa040;
	return STATUS_SUCCESS;
}

static VOID Stop(ADAPTER *a)
{
	GPU *x = a->EngineState;

	Lock(x);
	gk_stop(&x->G);
	Keep(a, x, L"State");
	Release(x);
	Discard(a, x);
}

static NTSTATUS Power(ADAPTER *a, BOOLEAN on)
{
	GPU *x = a->EngineState;
	NTSTATUS status = STATUS_SUCCESS;

	Lock(x);
	if (on)
		status = Status(x, Begin(a, x));
	else
		gk_stop(&x->G);
	Release(x);
	return status;
}

static NTSTATUS OpenContext(ADAPTER *a, MGP_CONTEXT *c)
{
	GPU *x = a->EngineState;

	Lock(x);
	c->Engine = gk_open(&x->G, 0);		/* its page directory comes later, in SetRoot() */
	Release(x);
	return c->Engine ? STATUS_SUCCESS : STATUS_INSUFFICIENT_RESOURCES;
}

static VOID CloseContext(ADAPTER *a, MGP_CONTEXT *c)
{
	GPU *x = a->EngineState;

	if (!x)
		return;
	Lock(x);
	gk_close(&x->G, c->Engine);
	Release(x);
	c->Engine = NULL;
}

static VOID SetRoot(ADAPTER *a, MGP_CONTEXT *c)
{
	GPU *x = a->EngineState;
	int e;

	Lock(x);
	e = gk_set_root(&x->G, c->Engine, c->Root);
	if (e)
		Broken(a, x, e, NULL);
	Release(x);
}

static VOID FlushTlb(ADAPTER *a, UINT64 root)
{
	GPU *x = a->EngineState;
	int e;

	Lock(x);
	e = gk_flush_tlb(&x->G, root);
	if (e)
		Broken(a, x, e, NULL);
	Release(x);
}

static NTSTATUS Copy(ADAPTER *a, MGP_CONTEXT *c, const PAGING_RECORD *r)
{
	GPU *x = a->EngineState;
	NTSTATUS status = STATUS_DEVICE_NOT_READY;
	int e;

	Lock(x);
	if (x->G.on) {
		e = r->Kind == PG_COPY ?
			gk_copy(&x->G, c->Engine, r->Dma.Destination, r->Dma.Source, r->Dma.Length, PAGING_US) :
			gk_fill(&x->G, c->Engine, r->Dma.Destination, r->Dma.Pattern, r->Dma.Length, PAGING_US);
		status = e && e != GK_STOPPED ? Broken(a, x, e, NULL) : Status(x, e);
	}
	Release(x);
	return status;
}

static NTSTATUS Run(ADAPTER *a, MGP_CONTEXT *c, UINT64 va, ULONG bytes, FAULT *f)
{
	GPU *x = a->EngineState;
	struct gk_segment s = { va, bytes };
	LARGE_INTEGER pause;
	NTSTATUS status;
	int e, done;

	pause.QuadPart = -20000;			/* 2 ms: only if an interrupt should be lost */
	Lock(x);
	if (!x->G.on) {					/* switched off by an error outside of any buffer */
		Release(x);
		f->Code = x->Last << 24;
		return STATUS_DEVICE_NOT_READY;
	}
	e = gk_submit(&x->G, c->Engine, &s, bytes != 0);
	for (;;) {
		done = !e && gk_done(&x->G, c->Engine);
		if (!e)
			e = gk_service(&x->G);		/* an error counts, also one that did not keep the fence away */
		if (e || done)
			break;
		Release(x);
		KeWaitForSingleObject(&a->Signal, Executive, KernelMode, FALSE, &pause);
		if (MgpHurry(a))
			return STATUS_CANCELLED;	/* whoever wants that also switches the GPU off */
		Lock(x);
	}
	status = e ? Broken(a, x, e, f) : STATUS_SUCCESS;
	Release(x);
	return status;
}

static BOOLEAN Interrupt(ADAPTER *a)
{
	GPU *x = a->EngineState;

	return x && gk_interrupt(&x->G);
}

static UINT64 Clock(ADAPTER *a, UINT64 *frequency)
{
	UINT64 ticks = 0;
	GPU *x;

	InterlockedIncrement(&a->Inside);
	x = a->EngineState;
	if (x)
		ticks = gk_clock(&x->G);
	InterlockedDecrement(&a->Inside);
	*frequency = GK_CLOCK_HZ;
	return ticks;
}

static VOID State(ADAPTER *a, MOCHA_GPU_STATE *s)
{
	GPU *x = a->EngineState;

	Lock(x);
	Describe(x, s);
	Release(x);
}

const ENGINE MgpGk20aEngine = { "GK20A", Start, Stop, Power, OpenContext, CloseContext, SetRoot, FlushTlb, Copy, Run,
				Interrupt, Clock, State };

/* The GK20A under Windows: what ../hw needs from the system, and what the rest of the driver asks of an engine.
 *
 * A context of Windows is a channel of the hardware. One buffer runs at a time, and the driver's own fence behind it says
 * when it is done. The worker thread sleeps until the interrupt, or for a moment if none comes, and looks itself each time.
 * Any error at all: the reason is kept and the GPU loses its power at once. It gets it back when Windows resets the
 * adapter, with all channels, in some ten milliseconds.
 *
 * The lock keeps ../hw to one caller at a time. It may be held while memory.c hands out pages, never the other way round. */
#include "screen.h"

#define FIRMWARE	L"\\SystemRoot\\System32\\drivers\\NETB_img.bin"
#define FIRMWARE_MOST	(256u << 10)
#define WINDOW_BYTES	(64u << 10)		/* of BAR1: the 512 bytes of each channel, and a page before them */
#define PAGING_US	2000000			/* for 1024 words of copies, up to 1.6 GB: far more than Windows ever asks for */
#define PRESENT_US	2000000
#define SPIN_US		300			/* so long a buffer is waited for without sleep: many are done by then */
#define SPIN_STEP	5
#define FINE		10000			/* 1 ms, in units of 100 ns */
#define BUS_WAIT	(-15000000ll)		/* 1.5 s */
#define GICD		0x50041000		/* the interrupt controller; ../../cpu-ap-board */
#define ICTLR		0x60004000		/* the older one, whose fifth part has the same lines; Linux: drivers/irqchip/irq-tegra.c */
#define WISH_US		3000000
#define CLOCK_LINES	100			/* in the history, and one in five seconds at most */
#define LINE		189			/* SPI 157; the second line is the next one. ../../gpu-acpi-providers */

C_ASSERT((int)MAP_BAR0 == GK_BAR0 && (int)MAP_BAR1 == GK_BAR1 && (int)MAP_CAR == GK_CAR && (int)MAP_PMC == GK_PMC &&
	 (int)MAP_MC == GK_MC && (int)MAP_I2C5 == GK_I2C && (int)MAP_FUSE == GK_FUSE && (int)MAP_THERMAL == GK_THERMAL &&
	 (int)MAP_GICD == GK_BLOCKS);
C_ASSERT(VA_BITS == GK_VA_BITS && KERNEL_PDE == GK_KERNEL_ENTRY);
C_ASSERT(MOCHA_GPU_NOTES == GK_NOTES && MOCHA_GPU_DUMP == GK_DUMP && MOCHA_GPU_LEVELS == GK_LEVELS);
C_ASSERT(MOCHA_GPU_HELD_CHIP == (int)GK_HELD_CHIP && MOCHA_GPU_HELD_SETTING == (int)GK_HELD_SETTING && MOCHA_GPU_HELD_SESSION == (int)GK_HELD_SESSION &&
	 MOCHA_GPU_HELD_ERRORS == (int)GK_HELD_ERRORS && MOCHA_GPU_HELD_NO_HEAT == (int)GK_HELD_NO_HEAT && MOCHA_GPU_HELD_HOT == (int)GK_HELD_HOT);

typedef struct _GPU {
	struct gk20a G;
	KMUTEX Lock;
	PVOID File;
	BOOLEAN Graphics;			/* worth trying: the firmware is there, and it has not failed yet */
	BOOLEAN Patient;			/* what runs now is not given up because Windows is in a hurry */
	BOOLEAN Fine;				/* the system clock ticks every millisecond because of us */
	ULONG Starts, Stops, Last;
	MOCHA_GPU_STATE Shown;
	MOCHA_GPU_TIMES Times;
	UINT64 BufferUs, PictureUs;
	MOCHA_GPU_LINES Lines;
	KIRQL Irql;				/* before Quiet() */
	ULONG Held, HeldLines;			/* why the clock was held down when the history was told last, and how often it was */
	UINT64 HeldAt;
} GPU;

/* The bus of the power chip is also used by the touch and the processor's drivers. Whoever wants it takes this event, which
 * is "free" while it is signaled; this driver makes it, the others only open it and leave the bus alone without it
 * (../../usb-otg-1/README.md, section 4). It is never closed, not even when this driver goes: a new one of the same name would
 * not be the one that the others wait for. */
static PKEVENT Bus;
static HANDLE BusHandle;
static BOOLEAN BusTaken;

/* ------------------------------------------------------------------ what ../hw asks for */

static u32 Read(void *context, u32 block, u32 offset)
{
	ADAPTER *a = context;

	return READ_REGISTER_ULONG((volatile ULONG *)(a->Map[block].Va + offset));
}

static void Write(void *context, u32 block, u32 offset, u32 value)
{
	ADAPTER *a = context;

	WRITE_REGISTER_ULONG((volatile ULONG *)(a->Map[block].Va + offset), value);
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

/* Nothing else runs on this processor, for some microseconds: between a look whether a unit has its clock, and the read of that unit. */
static void Quiet(void *context, int on)
{
	GPU *x = ((ADAPTER *)context)->EngineState;

	if (on)
		KeRaiseIrql(HIGH_LEVEL, &x->Irql);
	else
		KeLowerIrql(x->Irql);
}

/* Named objects have no place yet when Windows starts this driver; the worker tries again every second. Only under the lock
 * of the GPU, so that nobody finds the event while we use the bus without it. */
static VOID MakeBus(VOID)
{
	UNICODE_STRING name;

	if (Bus)
		return;
	RtlInitUnicodeString(&name, L"\\BaseNamedObjects\\MochaI2C5BusV1");
	Bus = IoCreateSynchronizationEvent(&name, &BusHandle);	/* free, if it is new */
}

static int TurnOnBus(void *context, int take)
{
	LARGE_INTEGER limit;

	UNREFERENCED_PARAMETER(context);
	if (!take) {
		if (BusTaken)
			KeSetEvent(Bus, IO_NO_INCREMENT, FALSE);
		BusTaken = FALSE;
		return 1;
	}
	MakeBus();
	if (!Bus)
		return 1;			/* then nobody else has found it either */
	limit.QuadPart = BUS_WAIT;
	BusTaken = KeWaitForSingleObject(Bus, Executive, KernelMode, FALSE, &limit) == STATUS_SUCCESS;
	return BusTaken;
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
	if (e == GK_CLOCK)
		x->G.pace.errors += 100;		/* the clock itself: never again in this session */
	else if (x->G.pace.level && !gk_page_fault(&x->G, &va, &write))
		++x->G.pace.errors;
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
	a->Info.features = (x->G.graphics ? MOCHA_GPU_FEATURE_PRESENT : 0) | (a->Screen ? MOCHA_GPU_FEATURE_DESKTOP : 0);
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
	static const struct { ULONG Which, Pa; } soc[] = {
		{ MAP_CAR, 0x60006000 }, { MAP_PMC, 0x7000e000 }, { MAP_MC, 0x70019000 }, { MAP_I2C5, 0x7000d000 },
		{ MAP_FUSE, 0x7000f000 }, { MAP_THERMAL, 0x700e2000 },
		{ MAP_GICD, GICD }, { MAP_ICTLR, ICTLR }
	};
	NTSTATUS status = MgpMap(a, MAP_BAR0, (UINT64)a->Bar0.QuadPart, a->Bar0Bytes);
	ULONG i;

	if (NT_SUCCESS(status))
		status = MgpMap(a, MAP_BAR1, (UINT64)a->Bar1.QuadPart, WINDOW_BYTES);
	for (i = 0; i < RTL_NUMBER_OF(soc) && NT_SUCCESS(status); ++i)
		status = MgpMap(a, soc[i].Which, soc[i].Pa, PAGE_SIZE);
	return status;
}

/* ------------------------------------------------------------------ what the driver asks of an engine */

/* The interrupt of this GPU has never arrived on the tablet, so the driver looks by itself, and how soon depends on the clock
 * that wakes it: it ticks every 15.6 ms unless somebody wants it finer. Programs do so while they play; so does this driver
 * while there is work. */
static VOID Finer(GPU *x)
{
	if (x->Fine)
		return;
	ExSetTimerResolution(FINE, TRUE);
	x->Fine = TRUE;
	++x->Times.fine;
}

static VOID Coarse(GPU *x)
{
	if (x->Fine)
		ExSetTimerResolution(0, FALSE);
	x->Fine = FALSE;
}

/* 1, 4, 16, ... */
static BOOLEAN Milestone(ULONG n)
{
	return n && !(n & (n - 1)) && !(n & 0xaaaaaaaa);
}

static VOID KeepTimes(GPU *x)
{
	x->Times.buffer_ms = (unsigned)(x->BufferUs / 1000);
	x->Times.picture_ms = (unsigned)(x->PictureUs / 1000);
	MgpKeep(L"Times", &x->Times, sizeof(x->Times));
}

/* Loads only: from the GPU's own registers and from those of the interrupt controllers that every driver's interrupt goes
 * through; the older one may stand between the GPU and the other. A line that reads as "not enabled" although Windows has connected it belongs to the other world. */
static VOID Sample(ADAPTER *a, GPU *x)
{
	static const USHORT gpu[] = { 0x100, 0x140, 0x640, 0x104, 0x144, 0x644 };
	static const UCHAR older[] = { 0x00, 0x14, 0x20, 0x2c };	/* arrived, forced, let through, first or second kind */
	const ULONG at = LINE;
	ULONG n, i;
	volatile UCHAR *gic = a->Map[MAP_GICD].Va;

	if (x->Lines.samples == MOCHA_GPU_SAMPLES)
		return;
	n = x->Lines.samples++;
	for (i = 0; i < RTL_NUMBER_OF(gpu); ++i)
		x->Lines.sample[n].gpu[i] = Read(a, GK_BAR0, gpu[i]);
#define GIC(offset) READ_REGISTER_ULONG((volatile ULONG *)(gic + (offset)))
	x->Lines.sample[n].control = GIC(0);
	x->Lines.sample[n].type = GIC(4);
	x->Lines.sample[n].group = GIC(0x080 + at / 32 * 4);
	x->Lines.sample[n].enabled = GIC(0x100 + at / 32 * 4);
	x->Lines.sample[n].pending = GIC(0x200 + at / 32 * 4);
	x->Lines.sample[n].active = GIC(0x300 + at / 32 * 4);
	x->Lines.sample[n].priority = GIC(0x400 + (at & ~3u));
	x->Lines.sample[n].processors = GIC(0x800 + (at & ~3u));
	x->Lines.sample[n].edge = GIC(0xc00 + at / 16 * 4);
#undef GIC
	for (i = 0; i < RTL_NUMBER_OF(older); ++i)
		x->Lines.sample[n].older[i] = READ_REGISTER_ULONG((volatile ULONG *)(a->Map[MAP_ICTLR].Va + (at - 32) / 32 * 0x100 + older[i]));
	x->Lines.interrupts = (unsigned)a->Counts[N_INTERRUPT];
	MgpKeep(L"Lines", &x->Lines, sizeof(x->Lines));
}

static VOID Discard(ADAPTER *a, GPU *x)
{
	a->EngineState = NULL;			/* an interrupt routine that comes now finds nothing */
	MgpSettle(a);
	if (x->File)
		ExFreePoolWithTag(x->File, MGP_TAG);
	ExFreePoolWithTag(x, MGP_TAG);
}

/* How fast it shall run, before each piece of work: under the lock, while the GPU has nothing to do. */
static int Pace(ADAPTER *a, GPU *x)
{
	struct gk_pace *p = &x->G.pace;
	int e;

	p->hold = MgpClockHome;
	e = gk_pace(&x->G);
	if (p->level) {
		a->Restless = TRUE;			/* so that Idle() comes and makes it slow */
		MgpClockRaised();
	}
	if (p->why != x->Held && x->HeldLines < CLOCK_LINES && (!x->HeldLines || Time(a) - x->HeldAt > 5000000)) {
		x->Held = p->why;
		x->HeldAt = Time(a);
		++x->HeldLines;
		MgpNote(H_CLOCK, gk_mhz(p->top), p->why | (p->heat_known && p->heat > 0 ? (ULONG)p->heat / 1000 << 16 : 0));
	}
	return e;
}

static NTSTATUS Start(ADAPTER *a)
{
	static const struct gk_os os = { NULL, Read, Write, Wait, Rest, Time, Barrier, Take, Map, Hurry, Settle, Stage,
					TurnOnBus, Quiet };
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
	x->Times.magic = MOCHA_GPU_TIMES_MAGIC;
	x->Times.bytes = sizeof(x->Times);
	x->Lines.magic = MOCHA_GPU_LINES_MAGIC;
	x->Lines.bytes = sizeof(x->Lines);
	x->Times.abi = x->Lines.abi = MOCHA_GPU_ABI;
	x->Lines.vector[0] = a->Vector[0];
	x->Lines.vector[1] = a->Vector[1];
	a->EngineState = x;
	a->Restless = TRUE;			/* Idle() makes the event for the bus */
	status = MapRegisters(a);
	if (NT_SUCCESS(status)) {
		MgpRecord(a, L"firmware", ReadFirmware(x));
		Lock(x);
		e = gk_prepare(&x->G);
		x->Graphics = !e && x->G.firmware;
		status = Status(x, e);
		if (NT_SUCCESS(status))
			status = MgpAttempt(a);		/* from here on the hardware is touched */
		if (NT_SUCCESS(status)) {
			gk_chip(&x->G);
			x->G.pace.most = MgpSetting(L"ClockMax", 0);
			x->G.pace.least = MgpSetting(L"ClockMin", 0);
			MgpClockOpen();
		}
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
	a->Info.clock_khz = gk_mhz(x->G.pace.chip) * 1000;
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
	MgpClockOver();
	MgpKeepSpeed(a);
	Coarse(x);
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
	ULONG us, sleeps = 0;
	UINT64 began;
	int e, done;

	pause.QuadPart = -10000;			/* 1 ms: only if an interrupt should be lost */
	Lock(x);
	if (!x->G.on) {					/* switched off by an error outside of any buffer */
		Release(x);
		f->Code = x->Last << 24;
		return STATUS_DEVICE_NOT_READY;
	}
	e = Pace(a, x);
	began = Time(a);
	if (!e)
		e = gk_submit(&x->G, c->Engine, &s, bytes != 0);
	for (us = 0; !e && us < SPIN_US && !gk_done(&x->G, c->Engine); us += SPIN_STEP)
		KeStallExecutionProcessor(SPIN_STEP);
	for (;;) {
		done = !e && gk_done(&x->G, c->Engine);
		if (done)
			Sample(a, x);
		if (!e)
			e = gk_service(&x->G);		/* an error counts, also one that did not keep the fence away */
		if (e || done)
			break;
		Release(x);
		Finer(x);
		a->Restless = TRUE;
		++sleeps;
		KeWaitForSingleObject(&a->Signal, Executive, KernelMode, FALSE, &pause);
		if (MgpHurry(a))
			return STATUS_CANCELLED;	/* whoever wants that also switches the GPU off */
		Lock(x);
	}
	us = (ULONG)(Time(a) - began);
	gk_worked(&x->G, us);
	status = e ? Broken(a, x, e, f) : STATUS_SUCCESS;
	Release(x);
	x->BufferUs += us;
	x->Times.buffer_most_us = max(x->Times.buffer_most_us, us);
	x->Times.quick += !sleeps;
	if (Milestone(++x->Times.buffers))
		KeepTimes(x);
	return status;
}

/* A picture for a window. What is wrong with it was found by MgpPresent(); a job that does not hold up now has been changed
 * by somebody and is left out. */
static NTSTATUS Present(ADAPTER *a, MGP_CONTEXT *c, const PRESENT_JOB *j, FAULT *f)
{
	GPU *x = a->EngineState;
	const struct gk_blit *b = &j->Blit;
	NTSTATUS status = STATUS_SUCCESS;
	UINT64 began;
	ULONG us;
	int e;

	if (!gk_blit_ok(b) || j->Turn > 3 || (j->Turn && b->fill)) {
		COUNT(a, N_PRESENT_REFUSED);
		return STATUS_SUCCESS;
	}
	Finer(x);					/* a large picture takes some milliseconds */
	a->Restless = TRUE;
	Lock(x);
	if (!x->G.on) {
		Release(x);
		f->Code = x->Last << 24;
		return STATUS_DEVICE_NOT_READY;
	}
	e = Pace(a, x);
	began = Time(a);
	if (!e)
		e = !x->G.graphics ? GK_OK : j->Turn ? gk_turn(&x->G, c->Engine, b, j->Turn, j->Part, j->Count, PRESENT_US) :
		    gk_blit(&x->G, c->Engine, b, j->Part, j->Count, PRESENT_US);
	us = (ULONG)(Time(a) - began);
	gk_worked(&x->G, us);
	if (e)
		status = e == GK_STOPPED ? STATUS_CANCELLED : Broken(a, x, e, f);
	Release(x);
	if (e)
		return status;
	COUNT(a, N_PRESENT_DONE);
	x->PictureUs += us;
	x->Times.picture_most_us = max(x->Times.picture_most_us, us);
	x->Times.rectangles += j->Count;
	x->Times.width = (unsigned)(b->dst.right - b->dst.left);
	x->Times.height = (unsigned)(b->dst.bottom - b->dst.top);
	x->Times.from_format = b->from.format;
	x->Times.from_blocks = b->from.pitch ? 0 : 0x80000000u | b->from.blocks;
	x->Times.to_format = b->to.format;
	x->Times.to_pitch = b->to.pitch;
	if (Milestone(++x->Times.pictures)) {
		KeepTimes(x);
		MgpRecord(a, L"picture", STATUS_SUCCESS);	/* the counters */
	}
	return STATUS_SUCCESS;
}

/* The desktop, or the picture of a program that has the whole screen, into one of the pictures that the panel can show. An error
 * leaves the GPU without power, and the next buffer of a program tells Windows. */
static NTSTATUS Show(ADAPTER *a, const struct gk_blit *b, ULONG turn, ULONG us)
{
	GPU *x = a->EngineState;
	NTSTATUS status = STATUS_DEVICE_NOT_READY;
	UINT64 began;
	int e;

	Finer(x);
	a->Restless = TRUE;
	Lock(x);
	if (x->G.on && x->G.graphics) {
		e = Pace(a, x);
		began = Time(a);
		if (!e)
			e = gk_show(&x->G, b, turn, us);
		gk_worked(&x->G, Time(a) - began);
		status = !e ? STATUS_SUCCESS : e == GK_STOPPED ? STATUS_CANCELLED : e == GK_NO_MEMORY ? STATUS_INVALID_PARAMETER :
			 Broken(a, x, e, NULL);
	}
	Release(x);
	return status;
}

static VOID Idle(ADAPTER *a)
{
	GPU *x = a->EngineState;
	int e;

	Coarse(x);
	Lock(x);
	MakeBus();
	e = gk_pace_idle(&x->G);
	if (e)
		Broken(a, x, e, NULL);
	Release(x);
	a->Restless = !Bus || x->G.pace.level;		/* a program may want it fast for a while */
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

static VOID Speed(ADAPTER *a, MOCHA_GPU_CLOCK *c)
{
	const unsigned wish = c->wish_mhz;
	GPU *x = a->EngineState;
	const struct gk_pace *p = &x->G.pace;
	ULONG i;

	Lock(x);
	if (wish)
		gk_wish(&x->G, wish, WISH_US);
	RtlZeroMemory(c, sizeof(*c));
	c->magic = MOCHA_GPU_CLOCK_MAGIC;
	c->abi = MOCHA_GPU_ABI;
	c->bytes = sizeof(*c);
	c->wish_mhz = wish;
	c->mhz = gk_mhz(p->level);
	c->most_mhz = gk_mhz(p->top);
	c->chip_mhz = gk_mhz(p->chip);
	c->held = p->why;
	c->sku = p->sku;
	c->speedo = p->speedo;
	c->leakage = p->leakage;
	c->heat_known = (unsigned)p->heat_known;
	c->heat = p->heat;
	c->hottest = p->hottest;
	c->load = p->load;
	c->changes = p->changes;
	c->change_most_us = p->change_most_us;
	c->errors = p->errors;
	c->set_most = p->most;
	c->set_least = p->least;
	for (i = 0; i < GK_LEVELS; ++i) {
		c->level[i].mhz = gk_mhz(i);
		c->level[i].needs_mv = p->needs[i];
		c->level[i].counted_khz = p->counted[i];
		c->level[i].ms = (unsigned)((p->us[i] + (i == p->level && p->entered ? Time(a) - p->entered : 0)) / 1000);
	}
	Release(x);
}

const ENGINE MgpGk20aEngine = { "GK20A", Start, Stop, Power, OpenContext, CloseContext, SetRoot, FlushTlb, Copy, Run,
				Present, Show, Idle, Interrupt, Clock, State, Speed };

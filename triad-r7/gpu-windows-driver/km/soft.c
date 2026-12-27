/* The test engine: no hardware. Fills and copies are done by the processor through the same page tables that the GPU
 * would read, so that a virtual machine can check the memory side of the driver. Never used on the tablet. */
#include "mgp.h"

/* Interrupts that reached the driver while the lines were tried, and how many lines were tried */
static volatile LONG Trying, Arrived;

static NTSTATUS Start(ADAPTER *a)
{
	a->Info.engine = MOCHA_GPU_ENGINE_SOFT;
	return STATUS_SUCCESS;
}

/* Does Windows connect the device's interrupt lines? They belong to nothing in the virtual machine, so its interrupt
 * controller (a GICv2, distributor at 0x08000000) is told that they are pending, one after the other. */
static VOID TryLines(ADAPTER *a)
{
	static const ULONG line[2] = { 0xbd, 0xbe };
	static BOOLEAN tried;
	PHYSICAL_ADDRESS pa;
	LARGE_INTEGER pause;
	volatile ULONG *gic;
	LONG seen = 0;
	int i;

	if (tried || !a->Interrupts)
		return;
	tried = TRUE;
	pa.QuadPart = 0x08000000;
	gic = MmMapIoSpace(pa, PAGE_SIZE, MmNonCached);
	if (!gic)
		return;
	pause.QuadPart = -200000;			/* 20 ms */
	for (i = 0; i < 2; ++i) {
		InterlockedExchange(&Arrived, 0);
		InterlockedExchange(&Trying, 1);
		WRITE_REGISTER_ULONG(&gic[(0x200 + line[i] / 32 * 4) / 4], 1ul << (line[i] & 31));
		KeDelayExecutionThread(KernelMode, FALSE, &pause);
		InterlockedExchange(&Trying, 0);
		seen |= min(Arrived, 0xff) << (8 * i);
	}
	MmUnmapIoSpace((PVOID)gic, PAGE_SIZE);
	MgpRecord(a, L"interrupt lines", (NTSTATUS)seen);
}

static VOID Stop(ADAPTER *a)
{
	UNREFERENCED_PARAMETER(a);
}

static NTSTATUS Power(ADAPTER *a, BOOLEAN on)
{
	UNREFERENCED_PARAMETER(a);
	UNREFERENCED_PARAMETER(on);
	return STATUS_SUCCESS;
}

static NTSTATUS OpenContext(ADAPTER *a, MGP_CONTEXT *c)
{
	UNREFERENCED_PARAMETER(a);
	UNREFERENCED_PARAMETER(c);
	return STATUS_SUCCESS;
}

static VOID CloseContext(ADAPTER *a, MGP_CONTEXT *c)
{
	UNREFERENCED_PARAMETER(a);
	UNREFERENCED_PARAMETER(c);
}

static VOID SetRoot(ADAPTER *a, MGP_CONTEXT *c)
{
	UNREFERENCED_PARAMETER(a);
	UNREFERENCED_PARAMETER(c);
}

static VOID FlushTlb(ADAPTER *a, UINT64 root)
{
	UNREFERENCED_PARAMETER(a);
	UNREFERENCED_PARAMETER(root);
}

static NTSTATUS Copy(ADAPTER *a, MGP_CONTEXT *c, const PAGING_RECORD *r)
{
	UNREFERENCED_PARAMETER(a);
	UNREFERENCED_PARAMETER(c);
	UNREFERENCED_PARAMETER(r);
	return STATUS_NOT_SUPPORTED;			/* memory.c does it */
}

/* One page of the GPU's address space, mapped for the processor. */
static PUCHAR Page(ADAPTER *a, UINT64 root, UINT64 va, PVOID *map)
{
	PHYSICAL_ADDRESS pa;
	UINT64 entry;

	*map = NULL;
	if (!MgpWalk(a, root, va, &entry))
		return NULL;
	pa.QuadPart = (LONGLONG)((entry & 0xfffffff0ull) << 8);
	*map = MmMapIoSpace(pa, PAGE_SIZE, MmWriteCombined);
	return *map ? (PUCHAR)*map + (va & (PAGE_SIZE - 1)) : NULL;
}

/* What the test program puts in its buffer: "MPGT", then groups of four words: 1 = store (address low, high, value),
 * 2 = the value at an address must be (low, high, value), 3 = never end. Everything else is left alone. */
static NTSTATUS Run(ADAPTER *a, MGP_CONTEXT *c, UINT64 va, ULONG bytes, FAULT *f)
{
	PVOID map, target;
	ULONG *p, *t, i, words = (min(bytes, PAGE_SIZE - (ULONG)(va & (PAGE_SIZE - 1)))) / 4;
	NTSTATUS status = STATUS_SUCCESS;
	LARGE_INTEGER pause;

	TryLines(a);
	pause.QuadPart = -100000;			/* 10 ms */
	p = (ULONG *)Page(a, c->Root, va, &map);
	if (!p) {
		f->Page = TRUE;
		f->Va = va;
		return bytes ? STATUS_ACCESS_VIOLATION : STATUS_SUCCESS;
	}
	if (words && p[0] == 0x5447504d)
		for (i = 1; i + 4 <= words && NT_SUCCESS(status) && p[i]; i += 4) {
			while (p[i] == 3 && !MgpHurry(a))
				KeDelayExecutionThread(KernelMode, FALSE, &pause);
			if (p[i] == 3) {
				status = STATUS_CANCELLED;
				break;
			}
			t = (ULONG *)Page(a, c->Root, p[i + 1] | (UINT64)p[i + 2] << 32, &target);
			if (!t) {
				f->Page = f->Write = TRUE;
				f->Va = p[i + 1] | (UINT64)p[i + 2] << 32;
				status = STATUS_ACCESS_VIOLATION;
				break;
			}
			if (p[i] == 1)
				*t = p[i + 3];
			else if (*t != p[i + 3])
				status = STATUS_DATA_ERROR;
			MmUnmapIoSpace(target, PAGE_SIZE);
		}
	MmUnmapIoSpace(map, PAGE_SIZE);
	return status;
}

static BOOLEAN Interrupt(ADAPTER *a)
{
	UNREFERENCED_PARAMETER(a);
	if (!Trying)
		return FALSE;
	InterlockedIncrement(&Arrived);
	return TRUE;
}

static UINT64 Clock(ADAPTER *a, UINT64 *frequency)
{
	LARGE_INTEGER f, t;

	UNREFERENCED_PARAMETER(a);
	t = KeQueryPerformanceCounter(&f);
	*frequency = (UINT64)f.QuadPart;
	return (UINT64)t.QuadPart;
}

static VOID State(ADAPTER *a, MOCHA_GPU_STATE *s)
{
	UNREFERENCED_PARAMETER(a);
	s->engine = MOCHA_GPU_ENGINE_SOFT;
}

const ENGINE MgpSoftEngine = { "soft", Start, Stop, Power, OpenContext, CloseContext, SetRoot, FlushTlb, Copy, Run, Interrupt,
			       Clock, State };

/* A virtual machine has no GK20A. In the build "model" the registers that ../hw reads and writes are those of the GPU in
 * ../model, which lives in this driver's own memory, follows the page tables that Windows had written, and raises the first
 * interrupt line of the device through the virtual machine's interrupt controller. So all of ../km and ../hw runs under the
 * real graphics kernel, with real interrupts, and only the chip itself is made up. When its rail goes on or off, a line
 * goes to the serial port of the virtual machine, so that the last thing before the machine stops can be seen, too. */
#include "../km/mgp.h"
#include "../model/model.h"
#include "vm_model.h"

#define LINE		0xbdu			/* the first interrupt of ACPI\MOCH0016 */
#define GIC		0x08000000u		/* distributor of QEMU's machine "virt" */
#define UART		0x09000000u		/* its serial port, a PL011 that the firmware has set up */
#define MC_INTR_0	0x100u
#define MC_INTR_EN_0	0x140u
#define KEPT		16

static struct {
	ADAPTER *Adapter;
	struct gk_model *Model;
	volatile ULONG *Gic, *Uart;
	int Rail;
	volatile LONG Shut;			/* the interrupt routine has closed the line; the model learns of it later */
	volatile LONG Raised;
	ULONG Troubles;
	struct { UINT64 Pa; PVOID Va; } Page[KEPT];
	ULONG Next;
} Vm;

static void *PageOf(void *context, u64 pa)
{
	ADAPTER *a = context;
	PHYSICAL_ADDRESS at;
	ULONG i;

	if (pa >= a->Kernel.Pa && pa < a->Kernel.Pa + a->Kernel.Bytes)
		return a->Kernel.Va + (pa - a->Kernel.Pa);
	if (pa >= a->Tables.Pa && pa < a->Tables.Pa + a->Tables.Bytes)
		return a->Tables.Va + (pa - a->Tables.Pa);
	for (i = 0; i < KEPT; ++i)
		if (Vm.Page[i].Va && Vm.Page[i].Pa == pa)
			return Vm.Page[i].Va;
	i = Vm.Next++ % KEPT;
	if (Vm.Page[i].Va)
		MmUnmapIoSpace(Vm.Page[i].Va, PAGE_SIZE);
	at.QuadPart = (LONGLONG)pa;
	Vm.Page[i].Pa = pa;
	Vm.Page[i].Va = MmMapIoSpace(at, PAGE_SIZE, MmWriteCombined);
	return Vm.Page[i].Va;
}

static void Leave(void *context, void *page)
{
	UNREFERENCED_PARAMETER(context);
	UNREFERENCED_PARAMETER(page);
}

static VOID Forget(VOID)
{
	ULONG i;

	for (i = 0; i < KEPT; ++i)
		if (Vm.Page[i].Va) {
			MmUnmapIoSpace(Vm.Page[i].Va, PAGE_SIZE);
			Vm.Page[i].Va = NULL;
		}
}

/* The first complaints of the model go into the record: its words, then two numbers. */
static void Trouble(void *context, const char *what, u32 a, u32 b)
{
	WCHAR name[80];
	ULONG numbers[2] = { a, b };

	UNREFERENCED_PARAMETER(context);
	if (KeGetCurrentIrql() != PASSIVE_LEVEL || ++Vm.Troubles > 20)
		return;
	if (NT_SUCCESS(RtlStringCchPrintfW(name, RTL_NUMBER_OF(name), L"TROUBLE %u %S", Vm.Troubles, what)))
		MgpKeep(name, numbers, sizeof(numbers));
}

static u64 Micro(void *context)
{
	LARGE_INTEGER f, t;

	UNREFERENCED_PARAMETER(context);
	t = KeQueryPerformanceCounter(&f);
	return (u64)t.QuadPart / (u64)f.QuadPart * 1000000 + (u64)t.QuadPart % (u64)f.QuadPart * 1000000 / (u64)f.QuadPart;
}

static VOID Tell(const char *text)
{
	ULONG i;

	while (*text) {
		for (i = 0; i < 10000 && (READ_REGISTER_ULONG(&Vm.Uart[0x18 / 4]) & 0x20); ++i)	/* full */
			KeStallExecutionProcessor(1);
		WRITE_REGISTER_ULONG(&Vm.Uart[0], (UCHAR)*text++);
	}
}

/* The machine stays on when the device is stopped and started again, and so does this. */
NTSTATUS MgpModelStart(ADAPTER *a)
{
	PHYSICAL_ADDRESS pa;

	Vm.Adapter = a;
	if (Vm.Model) {
		Vm.Model->io.context = a;
		return STATUS_SUCCESS;
	}
	Vm.Model = ExAllocatePoolWithTag(NonPagedPoolNx, sizeof(*Vm.Model), MGP_TAG);
	pa.QuadPart = GIC;
	Vm.Gic = MmMapIoSpace(pa, PAGE_SIZE, MmNonCached);
	pa.QuadPart = UART;
	Vm.Uart = MmMapIoSpace(pa, PAGE_SIZE, MmNonCached);
	if (!Vm.Model || !Vm.Gic || !Vm.Uart)
		return STATUS_NO_MEMORY;
	RtlZeroMemory(Vm.Model, sizeof(*Vm.Model));
	Vm.Model->bar0 = ExAllocatePoolWithTag(NonPagedPoolNx, 1u << 24, MGP_TAG);
	if (!Vm.Model->bar0)
		return STATUS_NO_MEMORY;
	RtlZeroMemory(Vm.Model->bar0, 1u << 24);
	Vm.Model->io.context = a;
	Vm.Model->io.page = PageOf;
	Vm.Model->io.leave = Leave;
	Vm.Model->io.trouble = Trouble;
	Vm.Model->io.time = Micro;
	gk_model_reset(Vm.Model);
	return STATUS_SUCCESS;
}

/* Before a thread does anything: what the interrupt routine left. */
static VOID Turn(VOID)
{
	if (InterlockedExchange(&Vm.Shut, 0))
		gk_model_write(Vm.Model, GK_BAR0, MC_INTR_EN_0, 0);
}

static VOID Line(VOID)
{
	if (!gk_model_line(Vm.Model))
		InterlockedExchange(&Vm.Raised, 0);
	else if (!Vm.Shut && !InterlockedExchange(&Vm.Raised, 1))
		WRITE_REGISTER_ULONG(&Vm.Gic[(0x200 + LINE / 32 * 4) / 4], 1ul << (LINE & 31));
}

ULONG MgpModelRead(ADAPTER *a, ULONG block, ULONG offset)
{
	ULONG v;

	UNREFERENCED_PARAMETER(a);
	if (KeGetCurrentIrql() > APC_LEVEL)		/* the interrupt routine or somebody who reads the clock */
		return offset == MC_INTR_EN_0 ? 0 : gk_model_read(Vm.Model, block, offset);
	Turn();
	if (block == GK_BAR0 && offset == MC_INTR_0)	/* somebody looks whether there is something: work that waits, too */
		gk_model_step(Vm.Model);
	v = gk_model_read(Vm.Model, block, offset);
	Line();
	Forget();
	return v;
}

VOID MgpModelWrite(ADAPTER *a, ULONG block, ULONG offset, ULONG value)
{
	UNREFERENCED_PARAMETER(a);
	if (KeGetCurrentIrql() > APC_LEVEL) {
		InterlockedExchange(&Vm.Raised, 0);
		InterlockedExchange(&Vm.Shut, 1);	/* the one store that the interrupt routine makes */
		return;
	}
	Turn();
	gk_model_write(Vm.Model, block, offset, value);
	Line();
	Forget();
	if (Vm.Rail != Vm.Model->rail) {
		Vm.Rail = Vm.Model->rail;
		Tell(Vm.Rail ? "MODEL GK20A: rail on\r\n" : "MODEL GK20A: rail off\r\n");
	}
}

/* The display controller of the Tegra K1, as far as this driver needs it: is window A as the firmware left it, where in memory
 * is the picture that it shows, and how large is it before it is enlarged to the panel. Position, colour format and line distance
 * never change. From ../../display-modes-3/km/panel.c, which works on the tablet; new is the start address, which is a value like
 * the others: written into the set that is being put together, it takes effect between two frames.
 *
 * Register numbers and the order of the writes: U-Boot drivers/video/tegra/dc.c, Linux drivers/gpu/drm/tegra/dc.c. The filter
 * table is the one of the tablet's own kernel: every output pixel is a mixture of its two neighbours. */
#include "screen.h"

NTSYSAPI NTSTATUS NTAPI ZwQuerySystemInformation(ULONG What, PVOID Buffer, ULONG Bytes, PULONG Needed);
#define SYSTEM_BOOT_GRAPHICS	126

typedef struct _BOOT_PICTURE {			/* what the loader handed over; ntoskrnl 15035 copies these 32 bytes */
	UINT64 Base;
	ULONG Width, Height, PixelsPerLine, Flags, Format, Rotation;
} BOOT_PICTURE;

/* Controller A, by word */
#define DC_PA			0x54200000u
#define DC_BYTES		0x3000u
#define INT_STATUS		0x037
#define   WIN_A_UNDERFLOW	(1u << 8)
#define STATE_ACCESS		0x040		/* 0: reads and writes go to the set that is being put together */
#define STATE_CONTROL		0x041
#define   ACT_REQ		0x003u		/* general, window A */
#define   UPDATE		(ACT_REQ << 8)
#define WINDOW_HEADER		0x042
#define   WINDOW_A		(1u << 4)
#define H_FILTER(i)		(0x601 + (i))
#define V_FILTER(i)		(0x619 + (i))
#define WIN_OPTIONS		0x700
#define   WIN_ENABLE		(1u << 30)
#define   FILTERS		(1u << 8 | 1u << 10)	/* horizontal, vertical */
#define WIN_DEPTH		0x703
#define   B8G8R8A8		12u
#define WIN_POSITION		0x704
#define WIN_SIZE		0x705
#define WIN_PRESCALED		0x706		/* lines, bytes of a line */
#define WIN_H_FIRST		0x707
#define WIN_V_FIRST		0x708
#define WIN_DDA			0x709		/* step per output line and pixel, in 1/4096 */
#define WIN_STRIDE		0x70a
#define WIN_START		0x800

/* Units that answer even if the controller does not */
#define CAR_PA			0x60006000u
#define CAR_RESET_L		(0x004 / 4)
#define CAR_CLOCK_L		(0x010 / 4)
#define   DISPLAY_AND_HOST	(1u << 27 | 1u << 28)
#define PMC_PAGE		0x7000e000u	/* it begins with the real-time clock; the power controller is at 0x400 */
#define PMC_POWER		((0x400 + 0x038) / 4)
#define   POWER_DISPLAY		(1u << 18)

const PICTURE_SIZE MgpModes[MODES] = {
	{ PANEL_W, PANEL_H, FALSE }, { 1200, 1600, TRUE }, { 1080, 1440, TRUE }, { 960, 1280, TRUE }, { 768, 1024, FALSE },
	{ 600, 800, TRUE },
};
FOUND MgpFound;
static volatile ULONG *Dc;
static BOOLEAN Table;				/* the filter table is loaded */

static ULONG Read(ULONG r)
{
	return READ_REGISTER_ULONG(&Dc[r]);
}

static VOID Write(ULONG r, ULONG v)
{
	WRITE_REGISTER_ULONG(&Dc[r], v);
}

static volatile ULONG *Map(ULONG pa, SIZE_T bytes)
{
	PHYSICAL_ADDRESS address;

	address.QuadPart = pa;
	return MmMapIoSpaceEx(address, bytes, PAGE_READWRITE | PAGE_NOCACHE);
}

/* Only the firmware of this tablet makes a first picture of the panel's size. Should Windows not know the picture: the name of
 * the machine that it has noted. */
static NTSTATUS Machine(VOID)
{
	static const WCHAR name[] = L"Xiaomi Mi Pad";
	UCHAR buffer[sizeof(KEY_VALUE_PARTIAL_INFORMATION) + 128];
	KEY_VALUE_PARTIAL_INFORMATION *value = (KEY_VALUE_PARTIAL_INFORMATION *)buffer;
	BOOT_PICTURE boot;
	OBJECT_ATTRIBUTES oa;
	UNICODE_STRING text;
	NTSTATUS status;
	HANDLE key;
	ULONG bytes;

	if ((__builtin_arm_mrc(15, 0, 0, 0, 0) & 0xff0ffff0u) != 0x410fc0f0u)	/* Cortex-A15 */
		return STATUS_NOT_SUPPORTED;
	RtlZeroMemory(&boot, sizeof(boot));
	status = ZwQuerySystemInformation(SYSTEM_BOOT_GRAPHICS, &boot, sizeof(boot), NULL);
	MgpKeep(L"BootPicture", &boot, sizeof(boot));
	if (NT_SUCCESS(status)) {
		if (boot.Width != PANEL_W || boot.Height != PANEL_H || boot.PixelsPerLine != PANEL_W ||
		    boot.Base < 0x80000000u || boot.Base > 0xffffffffu - SCREEN_BYTES || (boot.Base & (PAGE_SIZE - 1)))
			return STATUS_GRAPHICS_INVALID_DISPLAY_ADAPTER;
		MgpFound.Base = boot.Base;
		MgpFound.BootInfo = 1;
		return STATUS_SUCCESS;
	}
	RtlInitUnicodeString(&text, L"\\Registry\\Machine\\System\\HardwareConfig\\Current");
	InitializeObjectAttributes(&oa, &text, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	status = ZwOpenKey(&key, KEY_QUERY_VALUE, &oa);
	if (!NT_SUCCESS(status))
		return status;
	RtlInitUnicodeString(&text, L"SystemProductName");
	RtlZeroMemory(buffer, sizeof(buffer));
	status = ZwQueryValueKey(key, &text, KeyValuePartialInformation, value, sizeof(buffer), &bytes);
	ZwClose(key);
	if (NT_SUCCESS(status) && (value->Type != REG_SZ || value->DataLength < sizeof(name) ||
				   RtlCompareMemory(value->Data, name, sizeof(name) - sizeof(WCHAR)) != sizeof(name) - sizeof(WCHAR)))
		status = STATUS_NOT_SUPPORTED;
	return status;
}

/* A register of a unit without clock or power does not answer, and the processor waits for it for good; so these come first. */
static NTSTATUS Alive(VOID)
{
	volatile ULONG *car = Map(CAR_PA, PAGE_SIZE), *pmc = Map(PMC_PAGE, PAGE_SIZE);
	FOUND *f = &MgpFound;

	if (car) {
		f->Clock = READ_REGISTER_ULONG(&car[CAR_CLOCK_L]);
		f->Reset = READ_REGISTER_ULONG(&car[CAR_RESET_L]);
		MmUnmapIoSpace((PVOID)car, PAGE_SIZE);
	}
	if (pmc) {
		f->Power = READ_REGISTER_ULONG(&pmc[PMC_POWER]);
		MmUnmapIoSpace((PVOID)pmc, PAGE_SIZE);
	}
	if (!car || !pmc)
		return STATUS_INSUFFICIENT_RESOURCES;
	if ((f->Clock & DISPLAY_AND_HOST) != DISPLAY_AND_HOST || (f->Reset & DISPLAY_AND_HOST) || !(f->Power & POWER_DISPLAY))
		return STATUS_DEVICE_POWERED_OFF;
	return STATUS_SUCCESS;
}

static NTSTATUS WindowA(VOID)
{
	FOUND *f = &MgpFound;

	if (!Dc)
		Dc = Map(DC_PA, DC_BYTES);
	if (!Dc)
		return STATUS_INSUFFICIENT_RESOURCES;
	f->Header = Read(WINDOW_HEADER);
	Write(STATE_ACCESS, 0);
	Write(WINDOW_HEADER, WINDOW_A);
	f->Options = Read(WIN_OPTIONS);
	f->Depth = Read(WIN_DEPTH);
	f->Position = Read(WIN_POSITION);
	f->Size = Read(WIN_SIZE);
	f->Prescaled = Read(WIN_PRESCALED);
	f->Dda = Read(WIN_DDA);
	f->Stride = Read(WIN_STRIDE);
	f->Start = Read(WIN_START);
	if (f->Options != WIN_ENABLE || f->Depth != B8G8R8A8 || f->Position || f->Size != (PANEL_H << 16 | PANEL_W) ||
	    f->Prescaled != (PANEL_H << 16 | PITCH) || f->Stride != PITCH)
		return STATUS_GRAPHICS_INVALID_DISPLAY_ADAPTER;
	if (f->BootInfo ? f->Start != (ULONG)f->Base
			: f->Start < 0x80000000u || f->Start > 0xffffffffu - SCREEN_BYTES || (f->Start & (PAGE_SIZE - 1)))
		return STATUS_GRAPHICS_INVALID_DISPLAY_ADAPTER;
	f->Base = f->Start;
	return STATUS_SUCCESS;
}

/* Everything that has to be right before this driver takes the screen. Changes nothing that can be seen. */
NTSTATUS MgpPanelFind(VOID)
{
	NTSTATUS status;

	RtlZeroMemory(&MgpFound, sizeof(MgpFound));
	Table = FALSE;
	status = Machine();
	if (NT_SUCCESS(status))
		status = Alive();
	if (NT_SUCCESS(status))
		status = WindowA();
	MgpKeep(L"Panel", &MgpFound, sizeof(MgpFound));
	if (!NT_SUCCESS(status))
		MgpPanelForget();
	return status;
}

VOID MgpPanelForget(VOID)
{
	if (Dc)
		MmUnmapIoSpace((PVOID)Dc, DC_BYTES);
	Dc = NULL;
}

/* The set that has been put together is taken over at the next frame boundary, all of it at once. */
static VOID TakeOver(VOID)
{
	Write(STATE_CONTROL, UPDATE);
	Write(STATE_CONTROL, ACT_REQ);
}

/* Shows the picture at pa, from the next frame on; 0: goes on with the one that there is, and only MgpPanelPending() is of
 * interest. The whole picture must be in memory by now. */
VOID MgpPanelShow(ULONG pa)
{
	if (!Dc)
		return;
	Write(STATE_ACCESS, 0);
	Write(WINDOW_HEADER, WINDOW_A);
	if (pa)
		Write(WIN_START, pa);
	TakeOver();
}

/* Has the frame boundary after MgpPanelShow() not come yet? */
BOOLEAN MgpPanelPending(VOID)
{
	return Dc && (Read(STATE_CONTROL) & ACT_REQ);
}

static VOID Pause(BOOLEAN patient)
{
	LARGE_INTEGER ms;

	ms.QuadPart = -10000;
	if (patient)
		KeDelayExecutionThread(KernelMode, FALSE, &ms);
	else
		KeStallExecutionProcessor(1000);
}

/* Floor: the last output pixel must not reach past the last one of the picture. */
static ULONG Step(ULONG from, ULONG to)
{
	return ((from - 1) << 12) / (to - 1);
}

/* The new set of values takes effect between two frames. Mode 0 at MgpFound.Base is what the firmware had set, bit for bit.
 * patient: may sleep */
NTSTATUS MgpPanelSwitch(ULONG mode, ULONG pa, BOOLEAN patient)
{
	const PICTURE_SIZE *m = &MgpModes[mode];
	ULONG i, dda = MgpFound.Dda, options = MgpFound.Options;

	if (!Dc)
		return mode ? STATUS_NOT_SUPPORTED : STATUS_SUCCESS;
	if (m->Smooth) {
		dda = Step(m->H, PANEL_H) << 16 | Step(m->W, PANEL_W);
		options |= FILTERS;
	} else if (mode) {
		dda = 0x08000800;			/* the exact half: every pixel twice, sharp */
	}
	Write(STATE_ACCESS, 0);
	Write(WINDOW_HEADER, WINDOW_A);
	if (m->Smooth && !Table) {
		for (i = 0; i < 16; ++i) {
			Write(H_FILTER(i), (8 * i) << 16 | (128 - 8 * i) << 8);
			Write(V_FILTER(i), 128 - 8 * i);
		}
		Table = TRUE;
	}
	Write(WIN_PRESCALED, (ULONG)m->H << 16 | m->W * 4u);
	Write(WIN_H_FIRST, 0);
	Write(WIN_V_FIRST, 0);
	Write(WIN_DDA, dda);
	Write(WIN_OPTIONS, options);
	Write(WIN_START, pa);
	TakeOver();
	for (i = 0; i < 100; ++i) {			/* one frame is 17 ms */
		if (!MgpPanelPending())
			return STATUS_SUCCESS;
		Pause(patient);
	}
	return STATUS_IO_TIMEOUT;
}

ULONG MgpPanelUnderflow(VOID)
{
	ULONG status;

	if (!Dc)
		return 0;
	status = Read(INT_STATUS) & WIN_A_UNDERFLOW;
	if (status)
		Write(INT_STATUS, WIN_A_UNDERFLOW);	/* writing the one takes it away */
	return status;
}

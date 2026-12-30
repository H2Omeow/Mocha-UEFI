/* The driver with the screen: the graphics kernel's part of a session with the desktop, from the start to the shutdown. whole.py
 * runs it and looks at the panel: whenever the driver reports a picture as shown, every pixel of it has to be there. */
#include "whole.c"
#include "../km/screen.h"

#define SMALL	5u				/* 600 by 800, twice enlarged */
#define SIDEWAYS 0x100u				/* 800 by 600: as large as the desktop, not as the panel */
C_ASSERT(MODES == 6);

typedef struct _VIEW {				/* a picture that Windows may want on the screen */
	ULONG Address, Width, Height, Pitch, Blocks, Pages;	/* whole.py reads these */
	ULONG Pfn[3072];
	PICTURE P;
} VIEW;
VIEW View[6];
const ULONG Places[] = { FIELD_OFFSET(SCREEN, Pa), FIELD_OFFSET(SCREEN, Va), FIELD_OFFSET(ADAPTER, Aperture), sizeof(VIEW),
			 FIELD_OFFSET(ADAPTER, Dead) };
PVOID const Entries[] = { &D.DxgkDdiIsSupportedVidPn, &D.DxgkDdiEnumVidPnCofuncModality, &D.DxgkDdiCommitVidPn,
			  &D.DxgkDdiSetVidPnSourceVisibility, &D.DxgkDdiRecommendMonitorModes, &D.DxgkDdiUpdateActiveVidPnPresentPath,
			  &D.DxgkDdiQueryVidPnHWCapability, &D.DxgkDdiRecommendFunctionalVidPn, &Context };
static ULONG NextOffset;			/* in the aperture; the first picture is at address 0 */

static VOID Aperture(VIEW *v, BOOLEAN there)
{
	static struct { MDL Mdl; PFN_NUMBER Pfn[3072 + 7]; } m;
	DXGKARG_BUILDPAGINGBUFFER p;
	ULONG i;

	RtlZeroMemory(&p, sizeof(p));
	if (there) {
		for (i = 0; i < v->Pages; ++i)
			m.Pfn[7 + i] = v->Pfn[i];
		p.Operation = DXGK_OPERATION_MAP_APERTURE_SEGMENT;
		p.MapApertureSegment.SegmentId = SEG_APERTURE;
		p.MapApertureSegment.OffsetInPages = v->Address >> PAGE_SHIFT;
		p.MapApertureSegment.NumberOfPages = v->Pages;
		p.MapApertureSegment.pMdl = &m.Mdl;
		p.MapApertureSegment.MdlOffset = 7;
	} else {
		p.Operation = DXGK_OPERATION_UNMAP_APERTURE_SEGMENT;
		p.UnmapApertureSegment.SegmentId = SEG_APERTURE;
		p.UnmapApertureSegment.OffsetInPages = v->Address >> PAGE_SHIFT;
		p.UnmapApertureSegment.NumberOfPages = v->Pages;
	}
	Paging(&p);
}

/* May this picture go to the panel while the desktop lies this way (D3DDDI_ROTATION)? What the graphics kernel of 15035 looks at when the
 * desktop program begins with a new picture (dxgkrnl.sys, 0xb7068 to 0xb7170). All bits in Rotation: the driver does not say. */
static NTSTATUS Fits(ULONG n, ULONG lies)
{
	DXGKARG_DESCRIBEALLOCATION d;
	NTSTATUS status;

	RtlZeroMemory(&d, sizeof(d));
	d.hAllocation = Objects[n];
	d.Flags.CheckDisplayMode = 1;
	d.Rotation = (D3DDDI_ROTATION)~0;
	status = D.DxgkDdiDescribeAllocation(A, &d);
	if (!NT_SUCCESS(status))
		return status;
	if (d.Width != View[n].Width || d.Height != View[n].Height || ((ULONG)d.Rotation != ~0u && (ULONG)d.Rotation != lies))
		return STATUS_GRAPHICS_PRESENT_MODE_CHANGED;
	return d.RefreshRate.Denominator ? STATUS_SUCCESS : STATUS_INVALID_PARAMETER;
}

/* blocks: as mochaum.dll makes them; otherwise the picture that GDI draws into, as the graphics kernel asks for it */
static VOID Make(ULONG n, ULONG mode, BOOLEAN blocks)
{
	const ULONG upright = Screen(SC_SIZE, mode & 0xff), size = mode & SIDEWAYS ? upright << 16 | upright >> 16 : upright;
	DXGKARG_GETSTANDARDALLOCATIONDRIVERDATA g;
	D3DKMDT_SHAREDPRIMARYSURFACEDATA s;
	DXGKARG_DESCRIBEALLOCATION d;
	VIEW *v = &View[n];
	MOCHA_GPU_ALLOCATION *i = &v->P.Info;
	ULONG first, k;

	v->Width = size >> 16;
	v->Height = size & 0xffff;
	if (blocks) {
		RtlZeroMemory(i, sizeof(*i));
		i->magic = MOCHA_GPU_ALLOCATION_MAGIC;
		i->abi = MOCHA_GPU_ABI;
		i->flags = MOCHA_GPU_ALLOC_SCREEN;
		i->format = D3DDDIFMT_A8R8G8B8;
		i->width = v->Width;
		i->height = v->Height;
		i->layout = MOCHA_GPU_BLOCKS(0x40);
		i->bytes = (UINT64)((v->Width * 4 + 63) & ~63u) * ((v->Height + 127) & ~127u);
	} else {
		RtlZeroMemory(&g, sizeof(g));
		RtlZeroMemory(&s, sizeof(s));
		s.Width = v->Width;
		s.Height = v->Height;
		s.Format = D3DDDIFMT_X8R8G8B8;
		g.StandardAllocationType = D3DKMDT_STANDARDALLOCATION_SHAREDPRIMARYSURFACE;
		g.pCreateSharedPrimarySurfaceData = &s;
		CHECK(D.DxgkDdiGetStandardAllocationDriverData(A, &g) == STATUS_SUCCESS);
		g.pAllocationPrivateDriverData = i;
		CHECK(D.DxgkDdiGetStandardAllocationDriverData(A, &g) == STATUS_SUCCESS);
		CHECK(i->flags == (MOCHA_GPU_ALLOC_SCREEN | MOCHA_GPU_ALLOC_CPU) && i->pitch >= v->Width * 4 && !i->layout);
	}
	v->Pitch = i->pitch;
	v->Blocks = i->layout & 0xfff;
	v->Pages = (ULONG)((i->bytes + PAGE_SIZE - 1) >> PAGE_SHIFT);
	Allocate(Device, &v->P, n);
	CHECK(Made.FlagsWddm2.AccessedPhysically && Made.FlagsWddm2.CpuVisible == !blocks);
	RtlZeroMemory(&d, sizeof(d));
	d.hAllocation = Objects[n];
	CHECK(D.DxgkDdiDescribeAllocation(A, &d) == STATUS_SUCCESS && d.Width == v->Width && d.RefreshRate.Numerator == 60 && !d.Rotation);
	for (k = D3DDDI_ROTATION_IDENTITY; k <= D3DDDI_ROTATION_270; ++k)
		CHECK(Fits(n, k) == STATUS_SUCCESS);
	first = (ULONG)(ULONG_PTR)Pages(v->Pages) >> PAGE_SHIFT;
	for (k = 0; k < v->Pages; ++k)				/* no two pages follow on each other */
		v->Pfn[k] = first + v->Pages - 1 - k;
	v->Address = NextOffset << PAGE_SHIFT;
	NextOffset += v->Pages;
	Aperture(v, TRUE);
	Screen(SC_PICTURE, (ULONG_PTR)v);
	Screen(SC_PAINT, n);
}

/* As the graphics kernel does it: at the level of an interrupt, and any moment may be right for it. */
static NTSTATUS WantAs(ULONG n, HANDLE allocation, UINT contexts)
{
	DXGKARG_SETVIDPNSOURCEADDRESS s;
	NTSTATUS status;

	RtlZeroMemory(&s, sizeof(s));
	s.PrimarySegment = SEG_APERTURE;
	s.PrimaryAddress.QuadPart = View[n].Address;
	s.hAllocation = allocation;
	s.ContextCount = contexts;
	s.Context[0] = contexts ? User : NULL;
	Level(9);
	status = D.DxgkDdiSetVidPnSourceAddress(A, &s);
	Level(0);
	return status;
}

static NTSTATUS Want(ULONG n) { return WantAs(n, Objects[n], 0); }

/* Until Windows has been told, and how many milliseconds that took. */
static ULONG Until(ULONG n)
{
	ULONG ms;

	for (ms = 0; ms < 200 && LastShown.QuadPart != View[n].Address; ++ms)
		Later(1);
	return ms;
}

/* The desktop program hands a picture over. The graphics kernel of 15035 (dxgkrnl.sys, 0x61904, and the documentation of DxgkDdiPresent)
 * gives the driver no buffer then, because the driver says FlipOnVSyncMmIo; anything but a yes ends the desktop program's device, and it
 * begins again: that was the black screen of version 5. Only after a yes the address follows. */
static NTSTATUS HandOver(ULONG n)
{
	DXGK_PRESENTALLOCATIONINFO list[RTL_NUMBER_OF(List)];
	const DXGKARG_PRESENT before = P;
	const ULONG flips = A->Screen->Record.flips_bare;
	NTSTATUS status;

	RtlCopyMemory(list, List, sizeof(list));
	Prepare(&View[n].P, &View[n].P, 0, 0, (LONG)View[n].Width, (LONG)View[n].Height);
	List[DXGK_PRESENT_DESTINATION_INDEX].hDeviceSpecificAllocation = NULL;
	List[DXGK_PRESENT_DESTINATION_INDEX].AllocationVirtualAddress = 0;
	P.Flags.Value = 4;
	P.FlipInterval = D3DDDI_FLIPINTERVAL_ONE;
	P.DmaBufferGpuVirtualAddress = 0;
	status = D.DxgkDdiPresent(User, &P);
	CHECK(!P.pDmaBuffer && !P.pDmaBufferPrivateData && A->Screen->Record.flips_bare == flips + 1);
	RtlCopyMemory(List, list, sizeof(list));
	P = before;
	return status;
}

static VOID FlipAt(ULONG n, ULONG line)
{
	Check(line, HandOver(n) == STATUS_SUCCESS, "taken");
	Check(line, Want(n) == STATUS_SUCCESS, "wanted");
	Check(line, Until(n) < 50, "in time");
	Check(line, !Screen(SC_WRONG, n), "shown");
}
#define Flip(n) FlipAt(n, __LINE__)

static VOID Vsync(BOOLEAN on)
{
	CHECK(D.DxgkDdiControlInterrupt(A, DXGK_INTERRUPT_CRTC_VSYNC, on) == STATUS_SUCCESS);
}

/* Windows sets the flag for pictures of programs that know nothing of how the tablet is held. */
static VOID Sideways(const PICTURE *from, SCREEN *x)
{
	static struct { ULONG View, From, Width, Height, Blocks, Turn; LONG Left, Top; ULONG Count; RECT R[2]; } t;
	const ULONG on = x->Record.turned, there = x->Record.turned_placed, whole = x->Record.turned_whole;
	const LONG w = 600, h = 800;			/* the panel */
	RECT r[2];
	ULONG turn, lost;

	t.View = 4;
	t.From = (ULONG_PTR)Art[from->Place];
	t.Width = from->S.width;
	t.Height = from->S.height;
	t.Blocks = from->S.blocks;
	for (turn = 1; turn <= 3; ++turn) {
		CHECK(Screen(SC_TURN, turn | (turn & 1) << 4) == STATUS_SUCCESS && x->Turn == turn);
		t.Turn = turn;
		/* a window on the desktop as the user sees it, and two parts of it can be seen */
		Screen(SC_WIPE, 4);
		Prepare(from, &View[4].P, 50, 40, 383, 257);
		P.Flags.Value = 0x81;
		r[0].left = 50, r[0].top = 40, r[0].right = 150, r[0].bottom = 257;
		r[1].left = 200, r[1].top = 100, r[1].right = 383, r[1].bottom = 200;
		P.pDstSubRects = r;
		P.SubRectCnt = t.Count = 2;
		RtlCopyMemory(t.R, r, sizeof(r));
		t.Left = 50;
		t.Top = 40;
		CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS && !Screen(SC_TURNED, (ULONG_PTR)&t));
		Later(40);
		CHECK(!Screen(SC_WRONG, 4));
		/* the same, but told is where on the panel it goes */
		if (turn & 1) {
			Screen(SC_WIPE, 4);
			Prepare(from, &View[4].P, 30, 60, 247, 393);
			P.Flags.Value = 0x81;
			t.Left = turn == 1 ? h - 393 : 60;
			t.Top = turn == 1 ? 30 : w - 247;
			t.Count = 1;
			t.R[0].left = t.Left, t.R[0].top = t.Top, t.R[0].right = t.Left + 333, t.R[0].bottom = t.Top + 217;
			CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS && !Screen(SC_TURNED, (ULONG_PTR)&t));
		}
		/* one color: a piece at the desktop's upper left, seen from the panel at three other corners */
		Screen(SC_WIPE, 4);
		Prepare(NULL, &View[4].P, 0, 0, 100, 50);
		P.Flags.Value = 0x82;
		P.Color = 0xff102030;
		CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS);
#define DOT(px, py) (*(ULONG *)((View[4].Pfn[((py) * View[4].Pitch + (px) * 4) >> PAGE_SHIFT] << PAGE_SHIFT) + \
				((py) * View[4].Pitch + (px) * 4) % PAGE_SIZE) & 0xffffff)	/* it has no alpha */
		CHECK((DOT(0, 799) == 0x102030) == (turn == 1) && (DOT(49, 700) == 0x102030) == (turn == 1) && DOT(50, 700) == 0x345678);
		CHECK((DOT(599, 799) == 0x102030) == (turn == 2) && (DOT(500, 750) == 0x102030) == (turn == 2) && DOT(499, 750) == 0x345678);
		CHECK((DOT(599, 0) == 0x102030) == (turn == 3) && (DOT(550, 99) == 0x102030) == (turn == 3) && DOT(550, 100) == 0x345678);
		CHECK(DOT(0, 0) == 0x345678);
		/* the desktop program has turned its picture itself */
		Flip(3);
		/* and should somebody forget it: */
		if (turn & 1) {
			CHECK(Want(5) == STATUS_SUCCESS && Until(5) < 50 && !Screen(SC_WRONG_TURNED, 5 | turn << 4));
			Later(40);
		}
		Flip(4);
	}
	CHECK(x->Record.turned == on + 3 + 3 && x->Record.turned_placed == there + 2 && x->Record.turned_whole == whole + 2);
	CHECK(Screen(SC_TURN, 0) == STATUS_SUCCESS && !x->Turn && x->Record.turns >= 4);
	lost = x->Record.lost;				/* held upright such a picture has no sense */
	CHECK(Want(5) == STATUS_SUCCESS && Until(5) < 50 && x->Record.lost > lost && !Screen(SC_WRONG, 4));
	/* and the flag has none */
	Screen(SC_WIPE, 4);
	Prepare(from, &View[4].P, 20, 30, 353, 247);
	P.Flags.Value = 0x81;
	t.Turn = 0;
	t.Left = 20;
	t.Top = 30;
	t.Count = 1;
	t.R[0] = P.DstRect;
	CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS && !Screen(SC_TURNED, (ULONG_PTR)&t));
	Flip(4);
}

static VOID Caps(VOID)
{
	static DXGK_DRIVERCAPS c;
	DXGK_DISPLAY_DRIVERCAPS_EXTENSION e;
	DXGKARG_QUERYADAPTERINFO q;
	DXGK_CHILD_DESCRIPTOR child[2];
	DXGK_CHILD_STATUS status;
	DXGK_DEVICE_DESCRIPTOR d;
	static UCHAR edid[256];

	RtlZeroMemory(&q, sizeof(q));
	q.Type = DXGKQAITYPE_DRIVERCAPS;
	q.pOutputData = &c;
	q.OutputDataSize = sizeof(c);
	CHECK(D.DxgkDdiQueryAdapterInfo(A, &q) == STATUS_SUCCESS);
	CHECK(c.SupportNonVGA && c.SupportDirectFlip && c.SupportSmoothRotation && !c.HybridDiscrete && c.MaxQueuedFlipOnVSync == 1 &&
	      c.FlipCaps.FlipOnVSyncMmIo && !c.MaxPointerWidth && c.MemoryManagementCaps.SectionBackedPrimary);
	q.Type = DXGKQAITYPE_DISPLAY_DRIVERCAPS_EXTENSION;
	q.pOutputData = &e;
	q.OutputDataSize = sizeof(e);
	CHECK(D.DxgkDdiQueryAdapterInfo(A, &q) == STATUS_SUCCESS && e.VirtualModeSupport);
	RtlFillMemory(child, sizeof(child), 0xee);
	CHECK(D.DxgkDdiQueryChildRelations(Context, child, sizeof(child)) == STATUS_SUCCESS);
	CHECK(child[0].ChildDeviceType == TypeVideoOutput && !child[0].ChildUid && !child[1].ChildDeviceType);
	RtlZeroMemory(&status, sizeof(status));
	status.Type = StatusConnection;
	CHECK(D.DxgkDdiQueryChildStatus(Context, &status, TRUE) == STATUS_SUCCESS && status.HotPlug.Connected);
	d.DescriptorOffset = 0;
	d.DescriptorLength = 128;
	d.DescriptorBuffer = edid;
	CHECK(D.DxgkDdiQueryDeviceDescriptor(Context, 0, &d) == STATUS_SUCCESS && d.DescriptorLength == 128);
	CHECK(Screen(SC_EDID, (ULONG_PTR)edid) == 1);
	d.DescriptorOffset = 128;
	CHECK(D.DxgkDdiQueryDeviceDescriptor(Context, 0, &d) == STATUS_MONITOR_NO_MORE_DESCRIPTOR_DATA);
}

static VOID Know(BOOLEAN there)
{
	RtlZeroMemory(&First, sizeof(First));
	First.TargetId = D3DDDI_ID_UNINITIALIZED;
	if (!there)
		return;
	First.Width = 1536;
	First.Height = 2048;
	First.Pitch = 6144;
	First.ColorFormat = D3DDDIFMT_A8R8G8B8;
	First.PhysicAddress.QuadPart = Screen(SC_START, 0);
}

static VOID Drop(ULONG n)
{
	DXGKARG_CLOSEALLOCATION c = { 1, &View[n].P.Open };
	DXGKARG_DESTROYALLOCATION d;

	Aperture(&View[n], FALSE);
	CHECK(D.DxgkDdiCloseAllocation(Device, &c) == STATUS_SUCCESS);
	RtlZeroMemory(&d, sizeof(d));
	d.NumAllocations = 1;
	d.pAllocationList = &Objects[n];
	CHECK(D.DxgkDdiDestroyAllocation(A, &d) == STATUS_SUCCESS);
}

/* second: there is memory for two pictures of the driver's own */
ULONG Desktop(PDRIVER_INITIALIZE entry, ULONG second)
{
	const ULONG base = Screen(SC_START, 0);
	PICTURE from;
	DXGK_DISPLAY_INFORMATION info;
	DXGKARG_GETSCANLINE line;
	DXGKARG_SUBMITCOMMANDVIRTUAL s;
	DXGKARG_SYSTEM_DISPLAY_ENABLE_FLAGS flags;
	D3DDDIFORMAT format;
	ULONG i, n, sources, children, frames, copies, *words;
	UINT width, height;
	SCREEN *x;

	Set(SET_NAMES, 1);
	Screen(SC_SECOND, second);
	Know(TRUE);
	CHECK(Up(entry, &sources, &children) == STATUS_SUCCESS && sources == 1 && children == 1);
	x = A->Screen;
	CHECK(x && x->Buffers == 1 + second && Screen(SC_LISTED, 0) == 0 && Screen(SC_LATCH, 0) == 1);
	CHECK(A->Info.features == (MOCHA_GPU_FEATURE_PRESENT | MOCHA_GPU_FEATURE_DESKTOP) && Screen(SC_START, 0) == base);
	Screen(SC_VIEWS, (ULONG_PTR)x);
	Caps();
	Program();
	Later(300);
	CHECK(!Frames && Screen(SC_START, 0) == base);			/* until Windows wants something, the firmware's picture stays */

	/* the first size and the first picture, whose address is 0 */
	Make(0, 0, TRUE);
	Make(1, 0, TRUE);
	CHECK(Screen(SC_CHOOSE, 0) == STATUS_SUCCESS && !Screen(SC_WRONG, ~0u));
	LastShown.QuadPart = -1;
	Vsync(TRUE);
	Flip(0);
	Flip(1);
	Flip(0);
	CHECK(x->Record.drawn == 3 && !x->Record.lost && !x->Record.late);

	/* without a new picture nothing is copied, but every frame is reported */
	copies = x->Record.drawn;
	frames = Frames;
	Later(1000);
	CHECK(Frames - frames >= 58 && Frames - frames <= 62 && x->Record.drawn == copies);
	CHECK(x->Period > 16000 && x->Period < 17300);
	line.VidPnTargetId = 0;
	CHECK(D.DxgkDdiGetScanLine(A, &line) == STATUS_SUCCESS && line.ScanLine < 2048);
	Vsync(FALSE);
	Later(100);
	frames = Frames;
	Later(1000);
	CHECK(Frames == frames);
	Flip(1);							/* told all the same */
	CHECK(Frames == frames + 1);
	Vsync(TRUE);

	/* two wishes at once: only the last one has to be seen, and it has to be reported */
	CHECK(Want(0) == STATUS_SUCCESS && Want(1) == STATUS_SUCCESS && Want(0) == STATUS_SUCCESS);
	CHECK(Until(0) < 80);
	Later(60);
	CHECK(!Screen(SC_WRONG, 0) && LastShown.QuadPart == View[0].Address);

	/* the other sizes, each with a picture of its own, and Windows' way of asking for them */
	CHECK(Screen(SC_MODES, 0) > 20);
	for (i = 1; i < MODES; ++i) {
		n = i == SMALL ? 3 : 2;
		CHECK(Screen(SC_CHOOSE, i) == STATUS_SUCCESS && !Screen(SC_WRONG, ~0u));	/* black, not the old picture */
		Make(n, i, TRUE);
		Flip(n);
		if (n != 2)
			break;
		Drop(n);
	}
	Drop(0);
	Drop(1);

	/* GDI's own picture: a copy into it is seen at once, and what the processor draws within a second */
	Make(4, SMALL, FALSE);
	Flip(4);
	PageKind = 0;
	for (i = 0; i < View[4].Pages; ++i)
		MapPages(PLACE(1) + i * PAGE_SIZE, View[4].Pfn[i] << PAGE_SHIFT, 1, FALSE);
	PageKind = 0xfe;
	View[4].P.S.va = PLACE(1);
	RtlZeroMemory(&from, sizeof(from));
	from.Info.magic = MOCHA_GPU_ALLOCATION_MAGIC;
	from.Info.abi = MOCHA_GPU_ABI;
	from.Info.format = D3DDDIFMT_A8R8G8B8;
	from.Info.width = 333;
	from.Info.height = 217;
	from.Info.layout = MOCHA_GPU_BLOCKS(0x40);
	from.Info.bytes = 1408 * 256;
	Allocate(Device, &from, 0);
	Paint(&from);
	Prepare(&from, &View[4].P, 20, 30, 353, 247);
	copies = x->Record.redrawn;
	CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS);
	Later(40);
	CHECK(x->Record.redrawn > copies && !Screen(SC_WRONG, 4));
	Screen(SC_PAINT, 4);
	CHECK(Screen(SC_WRONG, 4));
	Later(620);
	CHECK(!Screen(SC_WRONG, 4));

	/* the tablet held sideways and upside down */
	Make(5, SMALL | SIDEWAYS, TRUE);
	Sideways(&from, x);
	Drop(5);

	/* should there be a buffer for it, it is empty and comes to its end */
	Prepare(NULL, &View[3].P, 0, 0, 600, 800);
	P.Flags.Value = 4;
	i = Done;
	P.pDmaBuffer = Dma + DMA_BYTES;
	P.DmaSize = DMA_BYTES;
	P.pDmaBufferPrivateData = Private;
	P.DmaBufferPrivateDataSize = sizeof(Private);
	CHECK(D.DxgkDdiPresent(User, &P) == STATUS_SUCCESS && (PUCHAR)P.pDmaBuffer > Dma + DMA_BYTES);
	RtlZeroMemory(&s, sizeof(s));
	s.hContext = User;
	s.DmaBufferVirtualAddress = DMA;
	s.DmaBufferSize = (UINT)((PUCHAR)P.pDmaBuffer - (Dma + DMA_BYTES));
	s.pDmaBufferPrivateData = Private;
	s.DmaBufferPrivateDataSize = sizeof(Private);
	s.SubmissionFenceId = ++Fence;
	s.Flags.Present = 1;
	CHECK(D.DxgkDdiSubmitCommandVirtual(A, &s) == STATUS_SUCCESS);
	Let();
	CHECK(Done == i + 1 && !Faults);
	Flip(3);

	/* Windows says only the address: it is the picture that was handed over last */
	i = x->Record.nameless;
	CHECK(HandOver(4) == STATUS_SUCCESS && HandOver(3) == STATUS_SUCCESS && WantAs(3, NULL, 1) == STATUS_SUCCESS && Until(3) < 50);
	Later(40);
	CHECK(!Screen(SC_WRONG, 3) && x->Record.nameless == i + 1);
	CHECK(HandOver(4) == STATUS_SUCCESS && WantAs(4, NULL, 1) == STATUS_SUCCESS && Until(4) < 50 && !Screen(SC_WRONG, 4));
	Flip(3);
	Prepare(NULL, &View[3].P, 0, 0, 600, 800);
	P.Flags.Value = 4;

	/* what is refused is written down */
	i = x->Record.refused;
	P.pDmaBuffer = Dma + DMA_BYTES;
	P.DmaSize = 8;
	CHECK(D.DxgkDdiPresent(User, &P) == STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER && x->Record.refused == i + 1 && x->Record.refused_flags == 4 &&
	      x->Record.refused_status == (unsigned)STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER && x->Record.refused_size == 8);

	/* hidden: black, and Windows still hears of its pictures */
	CHECK(Screen(SC_VISIBLE, 0) == STATUS_SUCCESS);
	Later(40);
	CHECK(!Screen(SC_WRONG, ~0u) && Want(4) == STATUS_SUCCESS && Until(4) < 50 && !Screen(SC_WRONG, ~0u));
	CHECK(Screen(SC_VISIBLE, 1) == STATUS_SUCCESS);
	Later(40);
	CHECK(!Screen(SC_WRONG, 4));

	/* a picture whose pages are gone: it is not shown, but reported; and then the next one */
	Aperture(&View[3], FALSE);
	copies = x->Record.lost;
	CHECK(Want(3) == STATUS_SUCCESS && Until(3) < 50 && x->Record.lost > copies && !Screen(SC_WRONG, 4));
	Aperture(&View[3], TRUE);
	Flip(4);
	Flip(3);

	/* a program breaks the GPU: the desktop stays, Windows resets, and it goes on */
	words = (ULONG *)(Dma + DMA_BYTES);
	words[0] = 0x20040004;
	words[1] = (ULONG)(HOLE >> 32);
	words[2] = (ULONG)HOLE;
	words[3] = 0xcafe;
	words[4] = 0x01100002;
	RtlZeroMemory(Private, sizeof(Private));
	s.DmaBufferSize = 20;
	s.Flags.Value = 0;
	s.SubmissionFenceId = ++Fence;
	CHECK(D.DxgkDdiSubmitCommandVirtual(A, &s) == STATUS_SUCCESS);
	Later(40);
	CHECK(Faults == 1 && !Ask(ASK_ON) && !Screen(SC_WRONG, 3));
	CHECK(Want(4) == STATUS_SUCCESS && Until(4) < 50);		/* the GPU is off; Windows must not wait */
	CHECK(D.DxgkDdiResetFromTimeout(A) == STATUS_SUCCESS && Ask(ASK_ON) && !A->Dead);
	CHECK(A->Info.features == (MOCHA_GPU_FEATURE_PRESENT | MOCHA_GPU_FEATURE_DESKTOP));
	Later(40);
	CHECK(!Screen(SC_WRONG, 4));					/* drawn after all */
	Flip(3);

	/* off, as at the shutdown, and on again */
	CHECK(Screen(SC_LATCH, 0) == 1);
	Screen(SC_CALLBACK, 0);
	CHECK(Screen(SC_LATCH, 0) == 0 && Screen(SC_LATCH, 1) == 1);
	CHECK(D.DxgkDdiSetPowerState(Context, DISPLAY_ADAPTER_HW_ID, PowerDeviceD3, PowerActionShutdown) == STATUS_SUCCESS);
	Later(600);					/* there is something to write down, and it must not reach the card any more */
	CHECK(!Ask(ASK_ON) && Screen(SC_START, 0) == base && Screen(SC_SIZE, ~0u) == (1536 << 16 | 2048) && !Screen(SC_WRONG, ~0u));
	Screen(SC_CALLBACK, 2);					/* it was no shutdown: the devices come back first, then the notice */
	CHECK(D.DxgkDdiSetPowerState(Context, DISPLAY_ADAPTER_HW_ID, PowerDeviceD0, PowerActionNone) == STATUS_SUCCESS);
	Screen(SC_CALLBACK, 1);
	CHECK(Screen(SC_LATCH, 0) == 1 && Screen(SC_VISIBLE, 1) == STATUS_SUCCESS);
	Flip(4);						/* 3 has been reported before */
	Flip(3);

	/* the user switches it off by force: what is in the registry by then has to tell why */
	x->Since -= 11 * 1000000ull;
	Later(100);
	CHECK(Screen(SC_KEPT, 40) >= 11000 && Screen(SC_KEPT, 33) == x->Record.flips && Screen(SC_KEPT, 35) == x->Record.refused &&
	      Screen(SC_KEPT, 41) == 1);

	/* ten minutes without trouble */
	x->Since -= 601 * 1000000ull;
	Later(100);
	CHECK(Screen(SC_LATCH, 0) == 0 && Screen(SC_LATCH, 1) == 1);

	/* the GPU does not come back: pictures in lines are still shown, and the next start is one without the screen */
	Set(SET_BUS, 0);
	CHECK(D.DxgkDdiResetFromTimeout(A) == STATUS_SUCCESS && A->Dead && Screen(SC_LATCH, 0) == 0x100);
	Flip(4);
	CHECK(x->Record.by_cpu && !Screen(SC_WRONG, 4));
	CHECK(Want(3) == STATUS_SUCCESS && Until(3) < 50 && !Screen(SC_WRONG, 4));
	Set(SET_BUS, 1);
	CHECK(D.DxgkDdiResetFromTimeout(A) == STATUS_SUCCESS && Ask(ASK_ON));
	Later(40);
	CHECK(!Screen(SC_WRONG, 3));

	/* a blue screen: as large as the panel, drawn by the processor */
	if (!second) {
		CHECK(D.DxgkDdiSetPowerState(Context, 7, PowerDeviceD3, PowerActionNone) == STATUS_SUCCESS);
		RtlZeroMemory(&flags, sizeof(flags));
		Level(15);
		D.DxgkDdiResetDevice(Context);
		CHECK(D.DxgkDdiSystemDisplayEnable(Context, 0, &flags, &width, &height, &format) == STATUS_SUCCESS);
		CHECK(width == 1536 && height == 2048 && format == D3DDDIFMT_X8R8G8B8);
		words = (ULONG *)Art[2];
		for (i = 0; i < 64 * 32; ++i)
			words[i] = 0x00123456 + i;
		D.DxgkDdiSystemDisplayWrite(Context, words, 64, 32, 256, 1500, 2030);
		Level(0);
		CHECK(Screen(SC_START, 0) == base && Screen(SC_SIZE, ~0u) == (1536 << 16 | 2048));
		CHECK(((ULONG *)base)[2030 * 1536 + 1500] == 0x00123456 && ((ULONG *)base)[2047 * 1536 + 1535] == 0x00123456 + 17 * 64 + 35 &&
		      !((ULONG *)base)[2029 * 1536 + 1500]);
	}

	/* the end: the other driver finds what the firmware had left, but black */
	Vsync(FALSE);
	copies = x->Record.drawn;
	Drop(3);
	Drop(4);
	View[0].P = from;
	View[0].Pages = 0;
	Drop(0);
	Leave();
	RtlFillMemory(&info, sizeof(info), 0xee);
	CHECK(D.DxgkDdiStopDeviceAndReleasePostDisplayOwnership(Context, 0, &info) == STATUS_SUCCESS);
	CHECK(info.Width == 1536 && info.Height == 2048 && info.Pitch == 6144 && info.ColorFormat == D3DDDIFMT_A8R8G8B8 &&
	      info.PhysicAddress.QuadPart == base && !info.TargetId);
	CHECK(!A->Screen && Screen(SC_START, 0) == base && Screen(SC_SIZE, ~0u) == (1536 << 16 | 2048) && !Screen(SC_WRONG, ~0u));
	CHECK(D.DxgkDdiRemoveDevice(Context) == STATUS_SUCCESS);
	D.DxgkDdiUnload();
	return copies;
}

static BOOLEAN PanelThere(VOID)
{
	DXGK_CHILD_STATUS status;

	RtlZeroMemory(&status, sizeof(status));
	status.Type = StatusConnection;
	CHECK(D.DxgkDdiQueryChildStatus(Context, &status, TRUE) == STATUS_SUCCESS);
	return status.HotPlug.Connected;
}

/* The black start of version 6: the desktop program has made its device and asks for nothing more. how 0: the first new plug helps;
 * 1: none does, until long after the last one; 2: none, and the user ends it with the power key; 3: the setting says never; 4: there is
 * no desktop program at all */
ULONG Missing(PDRIVER_INITIALIZE entry, ULONG how)
{
	DXGKARG_CREATEDEVICE device;
	ULONG sources, children, i;
	SCREEN *x;

	Set(SET_NAMES, 1);
	Know(TRUE);
	CHECK(Up(entry, &sources, &children) == STATUS_SUCCESS && sources == 1);
	x = A->Screen;
	Screen(SC_VIEWS, (ULONG_PTR)x);
	Screen(SC_PROGRAM, 2);					/* some other program comes first, and draws for windows only */
	Program();
	CHECK(!x->Record.composers && Screen(SC_VISIBLE, 0) == STATUS_SUCCESS);
	if (how == 4) {
		x->Deadline -= 80 * 1000000ull;
		Later(9000);
		CHECK(!Plugs);
		Later(1600);
		CHECK(Plugs == 1 && Unplugged);
		goto end;
	}
	Later(1000);
	Screen(SC_PROGRAM, 1);
	RtlZeroMemory(&device, sizeof(device));
	device.hKmdProcess = Process;
	CHECK(D.DxgkDdiCreateDevice(A, &device) == STATUS_SUCCESS && x->Record.composers == 1);
	Later(19000);
	CHECK(!Plugs && PanelThere());
	Later(1600);
	if (how == 3) {
		CHECK(!Plugs && Screen(SC_LATCH, 0) == 1);
		goto end;
	}
	for (i = 1; i <= (how ? 3u : 1u); ++i) {
		CHECK(Plugs == 2 * i - 1 && Unplugged && !PanelThere() && x->Record.replugs == i);
		CHECK(Screen(SC_NO_PANEL, 0) == STATUS_SUCCESS && !Screen(SC_WRONG, ~0u));
		Later(2100);
		CHECK(Plugs == 2 * i && !Unplugged && PanelThere());
		if (how) {
			CHECK(Screen(SC_LATCH, 0) == 1);
			x->Deadline -= 20 * 1000000ull;
			Later(6000);				/* half a minute from the last time, less what has just been left out */
			CHECK(Plugs == 2 * i);
			Later(2500);
		}
	}
	if (how) {
		CHECK(Plugs == 6 && x->Record.given_up == 1 && Screen(SC_LATCH, 0) == 0x100);
		Later(5000);
		CHECK(Plugs == 6 && x->Record.given_up == 1);
	}
	if (how == 2) {						/* black to the end: an orderly end does not make it a good one */
		x->Since -= 100 * 1000000ull;
		Screen(SC_CALLBACK, 0);
		CHECK(Screen(SC_LATCH, 0) == 0x100 && Screen(SC_LATCH, 1) == 0);
		goto end;
	}
	Screen(SC_PROGRAM, 1);
	Make(5, SMALL, TRUE);
	CHECK(Screen(SC_CHOOSE, SMALL) == STATUS_SUCCESS);
	LastShown.QuadPart = -1;
	Flip(5);
	Later(1100);
	CHECK(Screen(SC_LATCH, 0) == 1 && x->Record.first_ms);
	x->Deadline -= 60 * 1000000ull;
	Later(2000);
	CHECK(Plugs == (how ? 6 : 2));				/* never again */
	Drop(5);
	Screen(SC_CALLBACK, 0);
	CHECK(Screen(SC_LATCH, 0) == 0 && Screen(SC_LATCH, 1) == 1);
end:
	Later(600);
	CHECK(Screen(SC_KEPT, 0) == MOCHA_GPU_SCREEN_MAGIC || how > 2);
	CHECK(Screen(SC_HISTORY, how) == 0);
	return 0;
}

/* One start of Windows: with the screen (1), without it (0), or not at all (2). how 1: the user switches the tablet off by force,
 * 2: Windows shuts down */
ULONG Begin(PDRIVER_INITIALIZE entry, ULONG how)
{
	ULONG sources, children;
	NTSTATUS status;

	Set(SET_NAMES, 1);
	Know(TRUE);
	Refused = (NTSTATUS)Screen(SC_LATCH, 2);
	status = Up(entry, &sources, &children);
	if (NT_SUCCESS(status)) {
		CHECK(sources == children && sources == (D.DxgkDdiCommitVidPn != NULL) && sources == !Screen(SC_LISTED, 0));
		if (sources) {
			Program();
			Make(5, SMALL, TRUE);
			CHECK(Screen(SC_CHOOSE, SMALL) == STATUS_SUCCESS);
			LastShown.QuadPart = -1;
			Flip(5);
			Later(1100);				/* what was asked for is on the card by now */
			if (Ask(ASK_HEAT)) {			/* a program that wants it fast */
				Speed(852);
				Make(4, SMALL, TRUE);
				Flip(4);
			}
		}
		if (how == 2 && sources)
			Screen(SC_CALLBACK, 0);
	}
	Screen(SC_LATCH, 0x100 + (NT_SUCCESS(status) ? sources : 2));
	return 0;
}

/* The desktop program makes its picture for the panel and drops it unseen, and Windows has written down again how the desktop lies. */
static VOID MakeAndDrop(ULONG after)
{
	Screen(SC_PROGRAM, 1);
	CHECK(Screen(SC_CHOOSE, SMALL) == STATUS_SUCCESS);
	Make(5, SMALL, TRUE);
	Later(30);
	Screen(SC_PROGRAM, after);				/* whoever is there when it goes */
	Drop(5);
}

/* What the black starts of versions 6 and 7 looked like from here. how 0: the desktop was there, then the user signs out while it lies
 * sideways, twice; 1: nothing helps; 2: it is upright, so that cannot be the reason; 3, 4: the settings say no; 5: the desktop lies sideways
 * and gets one size after the other, and as long as nothing is refused there is nothing to help */
ULONG Dropped(PDRIVER_INITIALIZE entry, ULONG how)
{
	ULONG sources, children, i;
	SCREEN *x;

	Set(SET_NAMES, 1);
	Know(TRUE);
	CHECK(Screen(SC_LIES, 0) == 2);
	CHECK(Up(entry, &sources, &children) == STATUS_SUCCESS && sources == 1);
	CHECK(Screen(SC_LIES, 0) == (how == 4 ? 2u : 0u));	/* long before a program of Windows comes */
	x = A->Screen;
	CHECK(x->Record.upright == (how == 4 ? 0u : 2u) && !x->Record.upright_status);
	Screen(SC_VIEWS, (ULONG_PTR)x);
	Screen(SC_PROGRAM, 1);
	Program();
	Later(1000);
	if (!how) {
		CHECK(Screen(SC_CHOOSE, SMALL) == STATUS_SUCCESS);
		Make(4, SMALL, TRUE);
		LastShown.QuadPart = -1;
		Flip(4);
		Make(3, SMALL, TRUE);				/* another size: the new one is there, and nothing goes for a while */
		Later(2600);
		CHECK(!Plugs && !x->Record.dropped);
		Flip(3);
		Drop(4);
		Later(2600);
		Screen(SC_PROGRAM, 2);				/* some other program for the whole screen changes its mind */
		Make(4, SMALL, TRUE);
		Drop(4);
		Later(2600);
		CHECK(!Plugs && !x->Record.dropped);
		Screen(SC_PROGRAM, 1);
		Drop(3);
		Later(2600);					/* the desktop program has ended in an orderly way */
		CHECK(!Plugs && !x->Record.dropped);
		for (i = 1; i <= 2; ++i) {
			Screen(SC_LIES, 1);
			MakeAndDrop(0);
			Later(500);
			CHECK(Plugs == 2 * i - 2);
			Later(1600);
			CHECK(Plugs == 2 * i - 1 && Unplugged && !PanelThere() && Screen(SC_LIES, 0) == 0);
			CHECK(Screen(SC_NO_PANEL, 0) == STATUS_SUCCESS && !Screen(SC_WRONG, ~0u));
			Screen(SC_LIES, 1);			/* Windows notes how it was */
			Later(2100);
			CHECK(Plugs == 2 * i && !Unplugged && PanelThere() && Screen(SC_LIES, 0) == 0);
			CHECK(x->Record.dropped == i && x->Record.rescues == i && x->Record.corrected == 2 * i && x->Rescues == 1);
			Screen(SC_PROGRAM, 1);
			CHECK(Screen(SC_CHOOSE, SMALL) == STATUS_SUCCESS);
			Make(4, SMALL, TRUE);
			LastShown.QuadPart = -1;
			Flip(4);
			CHECK(!x->Rescues);
			Later(2600);
			CHECK(Plugs == 2 * i);
			Drop(4);
		}
		CHECK(Screen(SC_LATCH, 0) == 1);
	} else if (how == 5) {
		for (i = 1; i <= MODES; ++i) {
			Screen(SC_LIES, 1);
			Screen(SC_PROGRAM, 1);
			CHECK(Screen(SC_CHOOSE, i % MODES) == STATUS_SUCCESS);
			Make(5, i % MODES, TRUE);
			if (NT_SUCCESS(Fits(5, D3DDDI_ROTATION_270))) {
				LastShown.QuadPart = -1;
				Flip(5);
			}					/* otherwise it goes unseen */
			Later(100);
			Drop(5);
			Later(2600);
			CHECK(!Plugs && !x->Record.dropped && Screen(SC_LIES, 0) == 2);	/* the desktop stays as the user has it */
		}
	} else if (how == 1) {
		for (i = 1; i <= 3; ++i) {
			Screen(SC_LIES, 1);
			MakeAndDrop(1);
			Later(2100);
			CHECK(Plugs == 2 * i - 1 && Unplugged);
			CHECK(Screen(SC_NO_PANEL, 0) == STATUS_SUCCESS);
			Later(2100);
			CHECK(Plugs == 2 * i && !Unplugged && x->Record.rescues == i && x->Record.replugs == i);
		}
		Screen(SC_LIES, 1);
		MakeAndDrop(1);
		Later(3000);
		CHECK(Plugs == 6 && x->Record.dropped == 4 && !x->Record.given_up && Screen(SC_LATCH, 0) == 1);
		x->Deadline -= 25 * 1000000ull;
		Later(3000);
		CHECK(Plugs == 6 && x->Record.given_up == 1 && Screen(SC_LATCH, 0) == 0x100);
	} else {
		if (how != 2)
			Screen(SC_LIES, 1);
		MakeAndDrop(1);
		Later(3000);
		CHECK(!Plugs && x->Record.dropped == 1 && !x->Record.rescues && !x->Record.corrected);
		x->Deadline = min(x->Deadline, x->Since);
		Later(1100);
		CHECK(Plugs == (how == 3 ? 0u : 1u));		/* what version 7 did stays */
	}
	x->Since -= 11 * 1000000ull;
	Screen(SC_CALLBACK, 0);
	Later(600);
	CHECK(Screen(SC_DROPS, how) == 0);
	return 0;
}

/* ------------------------------------------------------------------ the clock */

static PICTURE From, To;

/* One picture for a window, at that wish; is it right, and how fast is the GPU now? */
static ULONG Picture(ULONG wish)
{
	if (wish)
		Speed(wish);
	Wipe(&To);
	Prepare(&From, &To, 9, 7, 106, 70);
	CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS && !Wrong(&From, &To, 9, 7, &P.DstRect, 1));
	return Ask(ASK_MHZ);
}

/* How fast the GPU may be, from the start to the end, and all that gets in between. */
ULONG Fast(PDRIVER_INITIALIZE entry, ULONG settings)
{
	static const ULONG heat[][2] = { { 60000, 852 }, { 76000, 684 }, { 80000, 396 }, { 95000, 252 } };
	ULONG sources, children, i, faults, *words;
	DXGKARG_SUBMITCOMMANDVIRTUAL s;
	MOCHA_GPU_CLOCK c;

	Set(SET_NAMES, 1);
	Know(TRUE);
	CHECK(Up(entry, &sources, &children) == STATUS_SUCCESS && sources == 1 && Ask(ASK_MHZ) == 252);
	Screen(SC_VIEWS, (ULONG_PTR)A->Screen);
	Program();
	From.Info.magic = MOCHA_GPU_ALLOCATION_MAGIC;
	From.Info.abi = MOCHA_GPU_ABI;
	From.Info.format = D3DDDIFMT_A8R8G8B8;
	From.Info.width = 97;
	From.Info.height = 63;
	From.Info.layout = MOCHA_GPU_BLOCKS(0x40);
	From.Info.bytes = 512 * 128;
	Allocate(Device, &From, 0);
	CHECK(Window(&To.Info, 121, 83, D3DDDIFMT_A8R8G8B8) == STATUS_SUCCESS);
	Allocate(Device, &To, 1);
	Paint(&From);

	if (settings) {						/* ClockMax 700, ClockMin 400 */
		Set(SET_ARMED, 1);
		Set(SET_HEAT, 40000);
		CHECK(Picture(852) == 684 && Speed(0).held == MOCHA_GPU_HELD_SETTING);
		for (i = 0; i < 40; ++i) {
			Later(100);
			Picture(0);
		}
		CHECK(Ask(ASK_MHZ) == 396);
		c = Speed(0);
		CHECK(c.set_most == 700 && c.set_least == 400 && c.most_mhz == 684);
		goto end;
	}

	/* nobody measures, or nobody has armed the switch-off */
	CHECK(Picture(852) == 252 && Speed(0).held == MOCHA_GPU_HELD_NO_HEAT && !Speed(0).heat_known);
	Set(SET_HEAT, 40000);
	Later(150);
	CHECK(Picture(852) == 252 && Speed(0).held == MOCHA_GPU_HELD_NO_HEAT && Ask(ASK_FASTEST) == 252);
	Set(SET_ARMED, 1);
	Later(150);
	CHECK(Picture(852) == 852 && !Speed(0).held);
	c = Speed(0);
	CHECK(c.mhz == 852 && c.most_mhz == 852 && c.heat_known && c.heat == 40000 && c.changes == 1 && !c.errors);
	Later(5);
	Picture(852);
	i = Speed(0).level[9].counted_khz;
	CHECK(i > 850000 && i < 854000);

	/* each speed that a program can ask for */
	for (i = 0; i < MOCHA_GPU_LEVELS; ++i)
		CHECK(Picture(c.level[i].mhz) == c.level[i].mhz);

	/* the heat comes and goes */
	for (i = 0; i < RTL_NUMBER_OF(heat); ++i) {
		Set(SET_HEAT, heat[i][0]);
		Later(150);
		CHECK(Picture(852) == heat[i][1]);
	}
	c = Speed(0);
	CHECK(c.held == MOCHA_GPU_HELD_HOT && c.hottest == 95000);
	Set(SET_HEAT, 50000);
	for (i = 0; i < 100 && Picture(852) != 852; ++i)
		Later(150);
	CHECK(i > 55 && i < 80);				/* a step a second */

	/* no work: slow, and the driver's thread sleeps for good */
	Later(6000);
	CHECK(Ask(ASK_MHZ) == 252 && !A->Restless && !Ask(ASK_FINE));

	/* off and on, and a reset, from the highest speed: the start is as slow as ever */
	CHECK(Picture(852) == 852);
	CHECK(D.DxgkDdiResetFromTimeout(A) == STATUS_SUCCESS && D.DxgkDdiRestartFromTimeout(A) == STATUS_SUCCESS);
	CHECK(Ask(ASK_ON) && Ask(ASK_MHZ) == 252);
	CHECK(Picture(852) == 852);
	CHECK(D.DxgkDdiSetPowerState(Context, DISPLAY_ADAPTER_HW_ID, PowerDeviceD3, PowerActionNone) == STATUS_SUCCESS && !Ask(ASK_ON));
	CHECK(D.DxgkDdiSetPowerState(Context, DISPLAY_ADAPTER_HW_ID, PowerDeviceD0, PowerActionNone) == STATUS_SUCCESS && Ask(ASK_MHZ) == 252);

	/* Windows ends: at once back, and it stays so. If it goes on after all, it may be fast again. */
	CHECK(Picture(852) == 852);
	Screen(SC_CALLBACK, 2);
	CHECK(Picture(852) == 852 && Screen(SC_CLOCK, 0) == 1 && !Screen(SC_CLOCK, 1));
	Screen(SC_CALLBACK, 3);
	CHECK(Picture(852) == 252 && Speed(0).held == MOCHA_GPU_HELD_SESSION && Screen(SC_CLOCK, 0) == 0);
	Screen(SC_CALLBACK, 1);
	CHECK(Picture(852) == 852 && Screen(SC_CLOCK, 0) == 1);

	/* a program's own mistake says nothing about the clock */
	for (i = 0; i < 3; ++i) {
		CHECK(Picture(852) == 852);
		faults = Faults;
		MapPages(PLACE(1), 0, ART_PAGES, FALSE);
		CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS && Faults == faults + 1 && !Ask(ASK_ON));
		CHECK(D.DxgkDdiResetFromTimeout(A) == STATUS_SUCCESS && D.DxgkDdiRestartFromTimeout(A) == STATUS_SUCCESS);
		PageKind = 0;
		MapPages(PLACE(1), (ULONG_PTR)Art[1], ART_PAGES, FALSE);
		PageKind = 0xfe;
	}
	CHECK(!Speed(0).errors);
	/* any other error does: the second one ends it for this session */
	for (i = 0; i < 2; ++i) {
		CHECK(Picture(852) == 852);
		Set(SET_COMPLAINT, 1);
		words = (ULONG *)(Dma + DMA_BYTES);		/* "store this word" */
		words[0] = 0x20040004;
		words[1] = (ULONG)(PLACE(2) >> 32);
		words[2] = (ULONG)PLACE(2);
		words[3] = 0xcafe;
		words[4] = 0x01100002;
		RtlZeroMemory(&s, sizeof(s));
		RtlZeroMemory(Private, sizeof(Private));
		s.hContext = User;
		s.DmaBufferVirtualAddress = DMA;
		s.DmaBufferSize = 20;
		s.pDmaBufferPrivateData = Private;
		s.DmaBufferPrivateDataSize = sizeof(Private);
		s.SubmissionFenceId = ++Fence;
		faults = Faults;
		CHECK(D.DxgkDdiSubmitCommandVirtual(A, &s) == STATUS_SUCCESS);
		Let();
		CHECK(!Ask(ASK_ON) && Faults == faults + 1 && LastFault.DmaPageFaulted.FaultErrorCode.DeviceSpecificCode);
		CHECK(D.DxgkDdiResetFromTimeout(A) == STATUS_SUCCESS && D.DxgkDdiRestartFromTimeout(A) == STATUS_SUCCESS);
	}
	CHECK(Picture(852) == 252 && Speed(0).held == MOCHA_GPU_HELD_ERRORS && Speed(0).errors == 2);
end:
	for (i = 0; i < 2; ++i) {
		DXGKARG_CLOSEALLOCATION a = { 1, i ? &To.Open : &From.Open };
		DXGKARG_DESTROYALLOCATION d;

		CHECK(D.DxgkDdiCloseAllocation(Device, &a) == STATUS_SUCCESS);
		RtlZeroMemory(&d, sizeof(d));
		d.NumAllocations = 1;
		d.pAllocationList = &Objects[i];
		CHECK(D.DxgkDdiDestroyAllocation(A, &d) == STATUS_SUCCESS);
	}
	Leave();
	CHECK(D.DxgkDdiStopDevice(Context) == STATUS_SUCCESS && !Ask(ASK_ON) && Screen(SC_CLOCK, 0) == 0 && Screen(SC_CLOCK, 1) == 1);
	CHECK(D.DxgkDdiRemoveDevice(Context) == STATUS_SUCCESS);
	D.DxgkDdiUnload();
	return 0;
}

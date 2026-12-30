/* The graphics kernel's part, played for the finished mochagpu.sys: whole.py runs both, instruction by instruction, on this
 * computer. The calls are those that Windows 15035 makes, in its order; the structures are Microsoft's own. The memory manager's
 * tables are built through the driver, as in life. The other half of Windows, the kernel's functions, is played by whole.py. */
#include "../km/present.h"
#include "blocks.h"

#define PLAYED __declspec(dllimport)
PLAYED VOID Let(VOID);				/* the driver's thread runs until it sleeps for good */
PLAYED VOID Later(ULONG ms);			/* the same, but time goes by, and a sleep with an end comes to it */
PLAYED VOID Level(ULONG irql);
PLAYED VOID Dpc(VOID);				/* Deferred() soon, at its level */
PLAYED PVOID Pages(ULONG count);		/* memory; its address is also the physical one */
PLAYED VOID Check(ULONG line, BOOLEAN good, const char *what);
PLAYED ULONG Ask(ULONG what);			/* of whole.py: */
enum { ASK_BLITS, ASK_ON, ASK_SWITCHED_ON, ASK_FINE, ASK_BUS, ASK_MHZ, ASK_FASTEST, ASK_HEAT };
PLAYED VOID Set(ULONG what, ULONG value);
enum { SET_INTERRUPTS, SET_NAMES, SET_HYBRID, SET_BUS, SET_HEAT, SET_ARMED, SET_COMPLAINT };	/* heat: 1/1000 degree, 0: not measured */
PLAYED ULONG Screen(ULONG what, ULONG_PTR value);	/* of whole.py, only in desktop.c */

#define CHECK(c) Check(__LINE__, (BOOLEAN)!!(c), #c)
#define ART	0x10000000ull			/* the pictures' place in the program's address space */
#define PLACE(n) (ART + ((UINT64)(n) << 22))
#define ART_PAGES 1024u
#define DMA	0x20000000ull
#define HOLE	0x30000000ull			/* nothing is there */

static DRIVER_INITIALIZATION_DATA D;
static ADAPTER *A;				/* what AddDevice returned; the test may look inside */
static PVOID Context;
static ULONG Done, Faults, LastFence, Frames;
static PHYSICAL_ADDRESS LastShown;
enum { SC_REPORTED, SC_PICTURE, SC_PAINT, SC_CHOOSE, SC_VISIBLE, SC_WRONG, SC_START, SC_SIZE, SC_VIEWS, SC_EDID, SC_LATCH, SC_CALLBACK, SC_LISTED,
       SC_SECOND, SC_MODES, SC_NETWORKS, SC_TURN, SC_WIPE, SC_TURNED, SC_WRONG_TURNED, SC_KEPT, SC_PROGRAM, SC_NO_PANEL,
       SC_HISTORY, SC_LIES, SC_DROPS, SC_CLOCK };
static DXGKARGCB_NOTIFY_INTERRUPT_DATA LastFault;
static DXGK_DISPLAY_INFORMATION First;		/* the picture that the firmware has left, as Windows knows it */
static NTSTATUS Refused;			/* what Windows says when the driver asks for the screen */
static PUCHAR Tables;				/* as the memory manager has mapped our segment */
static UINT Fence;

/* ------------------------------------------------------------------ what the driver calls */

NTSTATUS NTAPI Initialize(PDRIVER_OBJECT driver, PUNICODE_STRING path, DRIVER_INITIALIZATION_DATA *d)
{
	RtlCopyMemory(&D, d, sizeof(D));
	return STATUS_SUCCESS;
}

static NTSTATUS APIENTRY DeviceInformation(HANDLE device, PDXGK_DEVICE_INFO info)
{
	static struct { CM_RESOURCE_LIST List; CM_PARTIAL_RESOURCE_DESCRIPTOR More[3]; } r;
	CM_PARTIAL_RESOURCE_DESCRIPTOR *p = r.List.List[0].PartialResourceList.PartialDescriptors;
	ULONG i;

	r.List.Count = 1;
	r.List.List[0].PartialResourceList.Count = 4;
	for (i = 0; i < 2; ++i) {
		p[i].Type = CmResourceTypeMemory;
		p[i].u.Memory.Start.QuadPart = 0x57000000 + i * 0x1000000;
		p[i].u.Memory.Length = 0x1000000;
		p[2 + i].Type = CmResourceTypeInterrupt;
		p[2 + i].u.Interrupt.Vector = 0x91 + i;
	}
	info->TranslatedResourceList = &r.List;
	return STATUS_SUCCESS;
}

static NTSTATUS APIENTRY Acquire(HANDLE device, PDXGK_DISPLAY_INFORMATION info)
{
	*info = First;
	return Refused;
}

static VOID APIENTRY NotifyInterrupt(HANDLE adapter, DXGKARGCB_NOTIFY_INTERRUPT_DATA *d)
{
	if (d->InterruptType == DXGK_INTERRUPT_DMA_COMPLETED) {
		++Done;
		LastFence = d->DmaCompleted.SubmissionFenceId;
	} else if (d->InterruptType == DXGK_INTERRUPT_DMA_PAGE_FAULTED) {
		++Faults;
		LastFault = *d;
	} else if (d->InterruptType == DXGK_INTERRUPT_CRTC_VSYNC) {
		++Frames;
		CHECK(!d->CrtcVsync.VidPnTargetId && d->CrtcVsync.PhysicalAdapterMask == 1 && d->Flags.ValidPhysicalAdapterMask);
		if (d->CrtcVsync.PhysicalAddress.QuadPart != LastShown.QuadPart)
			Screen(SC_REPORTED, (ULONG_PTR)d->CrtcVsync.PhysicalAddress.LowPart);
		LastShown = d->CrtcVsync.PhysicalAddress;
	}
}

static NTSTATUS APIENTRY SynchronizeExecution(HANDLE device, PKSYNCHRONIZE_ROUTINE routine, PVOID context, ULONG message,
					      PBOOLEAN result)
{
	Level(9);
	*result = routine(context);
	Level(0);
	return STATUS_SUCCESS;
}

static BOOLEAN APIENTRY QueueDpc(HANDLE device) { Dpc(); return TRUE; }
static VOID APIENTRY NotifyDpc(HANDLE adapter) { }

static NTSTATUS APIENTRY Reserve(HANDLE adapter, DXGKARGCB_RESERVEGPUVIRTUALADDRESSRANGE *r)
{
	CHECK(r->BaseAddress == KERNEL_VA && r->SizeInBytes == KERNEL_VA_BYTES);
	r->StartVirtualAddress = r->BaseAddress;
	return STATUS_SUCCESS;
}

static HANDLE Objects[8];			/* D3DKMT_HANDLE n is the driver's allocation Objects[n] */
static PVOID APIENTRY AcquireHandle(const DXGKARGCB_GETHANDLEDATA *g, PDXGKARG_RELEASE_HANDLE release)
{
	*release = (DXGKARG_RELEASE_HANDLE)0x5a5a;
	return Objects[g->hObject];
}
static VOID APIENTRY ReleaseHandle(const DXGKARGCB_RELEASEHANDLEDATA r) { CHECK(r.ReleaseHandle == (HANDLE)0x5a5a); }

BOOLEAN Interrupt(VOID) { return D.DxgkDdiInterruptRoutine(Context, 0); }
VOID Deferred(VOID) { D.DxgkDdiDpcRoutine(Context); }

/* ------------------------------------------------------------------ the memory manager's part */

static HANDLE System, User;			/* contexts */
static PUCHAR Dma;				/* DMA_BYTES for paging, and as much for the program's */
static PUCHAR Art[5];
static ULONG RootAt, LeafAt[8];

static VOID Paging(DXGKARG_BUILDPAGINGBUFFER *p)
{
	static PAGING_ENTRY private[256];
	DXGKARG_SUBMITCOMMANDVIRTUAL s;
	ULONG before = Done;
	NTSTATUS status;

	do {
		p->pDmaBuffer = Dma;
		p->DmaSize = DMA_BYTES;
		p->pDmaBufferPrivateData = private;
		p->DmaBufferPrivateDataSize = sizeof(private);
		p->hSystemContext = System;
		status = D.DxgkDdiBuildPagingBuffer(A, p);
		CHECK(NT_SUCCESS(status) || status == STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER);
		if (p->pDmaBufferPrivateData == private)
			break;				/* the processor has done it already */
		RtlZeroMemory(&s, sizeof(s));
		s.hContext = System;
		s.DmaBufferSize = (UINT)((PUCHAR)p->pDmaBuffer - Dma);
		s.pDmaBufferPrivateData = private;
		s.DmaBufferPrivateDataSize = (UINT)((PUCHAR)p->pDmaBufferPrivateData - (PUCHAR)private);
		s.SubmissionFenceId = ++Fence;
		s.Flags.Paging = 1;
		before = Done;
		CHECK(D.DxgkDdiSubmitCommandVirtual(A, &s) == STATUS_SUCCESS);
		Let();
		CHECK(Done == before + 1 && LastFence == Fence);
	} while (status == STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER);
}

static ULONG PageKind = 0xfe;				/* blocks; 0: lines */

/* pa 0: nothing there any more */
static VOID MapPages(UINT64 va, ULONG_PTR pa, ULONG count, BOOLEAN first)
{
	static DXGK_PTE e[ART_PAGES];
	DXGKARG_BUILDPAGINGBUFFER p;
	ULONG i, dir = (ULONG)(va >> LEAF_SHIFT);

	RtlZeroMemory(e, sizeof(e));
	for (i = 0; i < count; ++i) {
		e[i].Valid = pa != 0;
		e[i].PageAddress = (pa >> PAGE_SHIFT) + i;
	}
	RtlZeroMemory(&p, sizeof(p));
	p.Operation = DXGK_OPERATION_UPDATE_PAGE_TABLE;
	p.UpdatePageTable.pPageTableEntries = e;
	p.UpdatePageTable.StartIndex = (UINT)(va >> PAGE_SHIFT) & (LEAF_ENTRIES - 1);
	p.UpdatePageTable.NumPageTableEntries = count;
	p.UpdatePageTable.DriverProtection = (UINT64)PageKind << 32;
	p.UpdatePageTable.UpdateMode = DXGK_PAGETABLEUPDATE_GPU_PHYSICAL;
	p.UpdatePageTable.PageTableAddress.GpuPhysical.SegmentId = SEG_TABLES;
	p.UpdatePageTable.PageTableAddress.GpuPhysical.SegmentOffset = LeafAt[dir];
	Paging(&p);
	if (first) {					/* the table goes into the directory */
		RtlZeroMemory(e, sizeof(e[0]));
		e[0].Valid = 1;
		e[0].Segment = SEG_TABLES;
		e[0].PageTableAddress = LeafAt[dir] >> PAGE_SHIFT;
		p.MultipassOffset = 0;
		p.UpdatePageTable.PageTableLevel = 1;
		p.UpdatePageTable.StartIndex = dir;
		p.UpdatePageTable.NumPageTableEntries = 1;
		p.UpdatePageTable.PageTableAddress.GpuPhysical.SegmentOffset = RootAt;
		Paging(&p);
	}
	RtlZeroMemory(&p, sizeof(p));
	p.Operation = DXGK_OPERATION_FLUSH_TLB;
	p.FlushTlb.RootPageTableAddress.SegmentId = SEG_TABLES;
	p.FlushTlb.RootPageTableAddress.SegmentOffset = RootAt;
	Paging(&p);
}

/* ------------------------------------------------------------------ pictures */

typedef struct { MOCHA_GPU_ALLOCATION Info; HANDLE Open; struct gk_surface S; ULONG Place; } PICTURE;

static DXGK_ALLOCATIONINFO Made;			/* the last one */

static VOID Allocate(HANDLE device, PICTURE *x, ULONG n)
{
	DXGKARG_CREATEALLOCATION c;
	DXGK_ALLOCATIONINFO i;
	DXGKARG_OPENALLOCATION o;
	DXGK_OPENALLOCATIONINFO oi;

	RtlZeroMemory(&c, sizeof(c));
	RtlZeroMemory(&i, sizeof(i));
	c.NumAllocations = 1;
	c.pAllocationInfo = &i;
	i.pPrivateDriverData = &x->Info;
	i.PrivateDriverDataSize = sizeof(x->Info);
	CHECK(D.DxgkDdiCreateAllocation(A, &c) == STATUS_SUCCESS && i.hAllocation && i.Size >= x->Info.bytes);
	Made = i;
	Objects[n] = i.hAllocation;
	RtlZeroMemory(&o, sizeof(o));
	RtlZeroMemory(&oi, sizeof(oi));
	o.NumAllocations = 1;
	o.pOpenAllocation = &oi;
	oi.hAllocation = n;
	oi.pPrivateDriverData = &x->Info;
	oi.PrivateDriverDataSize = sizeof(x->Info);
	CHECK(D.DxgkDdiOpenAllocation(device, &o) == STATUS_SUCCESS && oi.hDeviceSpecificAllocation);
	x->Open = oi.hDeviceSpecificAllocation;
	x->Place = n;
	x->S.va = PLACE(n);
	x->S.width = x->Info.width;
	x->S.height = x->Info.height;
	x->S.pitch = x->Info.layout ? 0 : x->Info.pitch;
	x->S.blocks = x->Info.layout & 0xfff;
	PageKind = x->S.pitch ? 0 : 0xfe;		/* as the memory manager does it with what the program's half says */
	MapPages(PLACE(n), (ULONG_PTR)Art[n], ART_PAGES, FALSE);
	PageKind = 0xfe;
}

static ULONG *At(const PICTURE *x, ULONG px, ULONG py) { return (ULONG *)(Art[x->Place] + pixel_offset(&x->S, 4, px, py)); }

/* What dxgkrnl asks for when it brings a window's memory to another adapter: the size first, then the data. */
static NTSTATUS Window(MOCHA_GPU_ALLOCATION *info, ULONG width, ULONG height, D3DDDIFORMAT format)
{
	DXGKARG_GETSTANDARDALLOCATIONDRIVERDATA g;
	D3DKMDT_GDISURFACEDATA s;
	NTSTATUS status;

	RtlZeroMemory(&g, sizeof(g));
	RtlZeroMemory(&s, sizeof(s));
	s.Width = width;
	s.Height = height;
	s.Format = format;
	s.Type = D3DKMDT_GDISURFACE_TEXTURE_CROSSADAPTER;
	g.StandardAllocationType = D3DKMDT_STANDARDALLOCATION_GDISURFACE;
	g.pCreateGdiSurfaceData = &s;
	CHECK(D.DxgkDdiGetStandardAllocationDriverData(A, &g) == STATUS_SUCCESS &&
	      g.AllocationPrivateDriverDataSize == sizeof(*info) && !g.ResourcePrivateDriverDataSize);
	g.pAllocationPrivateDriverData = info;
	status = D.DxgkDdiGetStandardAllocationDriverData(A, &g);
	if (NT_SUCCESS(status) && format)
		CHECK(s.Pitch == ((width * 4 + 127) & ~127u) && info->bytes >= (UINT64)s.Pitch * height);
	return status;
}

/* ------------------------------------------------------------------ Present, as dxgkrnl calls it */

static DXGK_PRESENTALLOCATIONINFO List[DXGK_PRESENT_MAX_INDEX + 1];
static DXGKARG_PRESENT P;
static UCHAR Private[USER_PRIVATE];
static ULONG Submissions;

static VOID Prepare(const PICTURE *from, const PICTURE *to, LONG left, LONG top, LONG right, LONG bottom)
{
	RtlZeroMemory(&P, sizeof(P));
	RtlZeroMemory(List, sizeof(List));
	P.pAllocationInfo = List;
	if (from) {
		List[DXGK_PRESENT_SOURCE_INDEX].hDeviceSpecificAllocation = from->Open;
		List[DXGK_PRESENT_SOURCE_INDEX].AllocationVirtualAddress = from->S.va;
		P.SrcRect.right = (LONG)from->S.width;
		P.SrcRect.bottom = (LONG)from->S.height;
	}
	List[DXGK_PRESENT_DESTINATION_INDEX].hDeviceSpecificAllocation = to->Open;
	List[DXGK_PRESENT_DESTINATION_INDEX].AllocationVirtualAddress = to->S.va;
	P.DstRect.left = left;
	P.DstRect.top = top;
	P.DstRect.right = right;
	P.DstRect.bottom = bottom;
	P.SubRectCnt = 1;
	P.pDstSubRects = &P.DstRect;
	P.Flags.Blt = 1;
	P.DmaBufferGpuVirtualAddress = DMA;
}

/* All of it, however many buffers it takes. flag: Windows says that it is a present; otherwise only the address tells. */
static NTSTATUS Present(BOOLEAN flag, BOOLEAN run)
{
	DXGKARG_SUBMITCOMMANDVIRTUAL s;
	DXGK_PRESENTALLOCATIONINFO before[RTL_NUMBER_OF(List)];
	NTSTATUS status;
	UINT most = 0;

	RtlCopyMemory(before, List, sizeof(before));
	do {
		P.pDmaBuffer = Dma + DMA_BYTES;
		P.DmaSize = DMA_BYTES;
		P.pDmaBufferPrivateData = Private;
		P.DmaBufferPrivateDataSize = sizeof(Private);
		RtlFillMemory(Dma + DMA_BYTES, 64, 0xff);
		status = D.DxgkDdiPresent(User, &P);
		CHECK(RtlCompareMemory(before, List, sizeof(before)) == sizeof(before) && P.DmaSize == DMA_BYTES);
		if (!NT_SUCCESS(status) && status != STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER) {
			CHECK(P.pDmaBuffer == Dma + DMA_BYTES && P.pDmaBufferPrivateData == Private);
			return status;
		}
		CHECK((PUCHAR)P.pDmaBuffer > Dma + DMA_BYTES && (PUCHAR)P.pDmaBufferPrivateData > Private &&
		      (PUCHAR)P.pDmaBufferPrivateData <= Private + sizeof(Private));
		if (++most > 9) {
			CHECK(!"it never comes to the last part");
			return STATUS_UNSUCCESSFUL;
		}
		RtlZeroMemory(&s, sizeof(s));
		s.hContext = User;
		s.DmaBufferVirtualAddress = DMA;
		s.DmaBufferSize = (UINT)((PUCHAR)P.pDmaBuffer - (Dma + DMA_BYTES));
		s.pDmaBufferPrivateData = Private;
		s.DmaBufferPrivateDataSize = sizeof(Private);
		s.SubmissionFenceId = ++Fence;
		s.Flags.Present = s.Flags.RedirectedPresent = flag;
		CHECK(D.DxgkDdiSubmitCommandVirtual(A, &s) == STATUS_SUCCESS);
		++Submissions;
		RtlFillMemory(Private, sizeof(Private), 0xee);	/* it is Windows' again */
		if (run)
			Let();
	} while (status == STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER);
	return status;
}

/* Is every pixel of the window that of the picture, or what it was, 0x12345678? */
static ULONG Wrong(const PICTURE *from, const PICTURE *to, LONG left, LONG top, const RECT *r, ULONG count)
{
	ULONG x, y, i, wrong = 0, v;
	LONG sx, sy;

	for (y = 0; y < to->S.height; ++y)
		for (x = 0; x < to->S.width; ++x) {
			v = *At(to, x, y);
			for (i = 0; i < count; ++i)
				if ((LONG)x >= r[i].left && (LONG)x < r[i].right && (LONG)y >= r[i].top && (LONG)y < r[i].bottom)
					break;
			sx = (LONG)x - left;
			sy = (LONG)y - top;
			if (i == count || sx < 0 || sy < 0 || sx >= (LONG)from->S.width || sy >= (LONG)from->S.height)
				wrong += v != 0x12345678;
			else
				wrong += (v ^ *At(from, (ULONG)sx, (ULONG)sy)) != 0;
		}
	return wrong;
}

static VOID Wipe(const PICTURE *x)
{
	ULONG i, *p = (ULONG *)Art[x->Place];

	for (i = 0; i < x->Info.bytes / 4; ++i)
		p[i] = 0x12345678;
}

static VOID Paint(const PICTURE *x)
{
	ULONG px, py;

	for (py = 0; py < x->S.height; ++py)
		for (px = 0; px < x->S.width; ++px)
			*At(x, px, py) = 0xff000000 | px << 16 | py << 8 | ((px ^ py) & 255);
}

/* ------------------------------------------------------------------ all of it */

static VOID Hybrid(BOOLEAN wanted)
{
	static DXGK_DRIVERCAPS caps;
	DXGKARG_QUERYADAPTERINFO q;

	RtlZeroMemory(&q, sizeof(q));
	q.Type = DXGKQAITYPE_DRIVERCAPS;
	q.pOutputData = &caps;
	q.OutputDataSize = sizeof(caps);
	CHECK(D.DxgkDdiQueryAdapterInfo(A, &q) == STATUS_SUCCESS);
	CHECK(caps.HybridDiscrete == wanted && !caps.HybridIntegrated && caps.MemoryManagementCaps.CrossAdapterResource);
}

static VOID Contexts(HANDLE device, BOOLEAN system)
{
	DXGKARG_CREATECONTEXT c;
	DXGKARG_SETROOTPAGETABLE r;

	RtlZeroMemory(&c, sizeof(c));
	c.EngineAffinity = 1;
	c.Flags.SystemContext = system;
	c.Flags.VirtualAddressing = 1;
	CHECK(D.DxgkDdiCreateContext(device, &c) == STATUS_SUCCESS);
	*(system ? &System : &User) = c.hContext;
	CHECK(c.ContextInfo.DmaBufferPrivateDataSize == (system ? DMA_PRIVATE : USER_PRIVATE));
	RtlZeroMemory(&r, sizeof(r));
	r.hContext = c.hContext;
	r.Address.SegmentId = SEG_TABLES;
	r.Address.SegmentOffset = RootAt;
	r.NumEntries = ROOT_ENTRIES;
	D.DxgkDdiSetRootPageTable(A, &r);
}

static HANDLE Device, Process;

static ULONG Plugs;				/* how often the driver has said that the panel comes or goes */
static BOOLEAN Unplugged;

static NTSTATUS APIENTRY IndicateChildStatus(HANDLE adapter, PDXGK_CHILD_STATUS c)
{
	CHECK(adapter == (HANDLE)0x3456 && c->Type == StatusConnection && !c->ChildUid);
	CHECK(!c->HotPlug.Connected == !Unplugged);		/* it goes, it comes */
	Unplugged = !c->HotPlug.Connected;
	++Plugs;
	return STATUS_SUCCESS;
}

/* From the entry to the end of StartDevice. */
static NTSTATUS Up(PDRIVER_INITIALIZE entry, ULONG *sources, ULONG *children)
{
	static WCHAR path[] = L"\\Registry\\Machine\\System\\CurrentControlSet\\Services\\mochagpu";
	static DXGKRNL_INTERFACE dxgk;
	UNICODE_STRING name = { sizeof(path) - sizeof(WCHAR), sizeof(path), path };
	DXGK_START_INFO start;

	CHECK(entry((PDRIVER_OBJECT)0x1234, &name) == STATUS_SUCCESS && D.DxgkDdiPresent);
	CHECK(D.DxgkDdiAddDevice((PDEVICE_OBJECT)0x2345, &Context) == STATUS_SUCCESS);
	A = Context;
	RtlZeroMemory(&start, sizeof(start));
	dxgk.Size = sizeof(dxgk);
	dxgk.DeviceHandle = (HANDLE)0x3456;
	dxgk.DxgkCbGetDeviceInformation = DeviceInformation;
	dxgk.DxgkCbNotifyInterrupt = NotifyInterrupt;
	dxgk.DxgkCbSynchronizeExecution = SynchronizeExecution;
	dxgk.DxgkCbQueueDpc = QueueDpc;
	dxgk.DxgkCbNotifyDpc = NotifyDpc;
	dxgk.DxgkCbReserveGpuVirtualAddressRange = Reserve;
	dxgk.DxgkCbAcquireHandleData = AcquireHandle;
	dxgk.DxgkCbReleaseHandleData = ReleaseHandle;
	dxgk.DxgkCbAcquirePostDisplayOwnership = Acquire;
	dxgk.DxgkCbIndicateChildStatus = IndicateChildStatus;
	dxgk.DxgkCbQueryVidPnInterface = (DXGKCB_QUERYVIDPNINTERFACE)(ULONG_PTR)Screen(SC_NETWORKS, 0);
	*sources = *children = 7;
	return D.DxgkDdiStartDevice(Context, &start, &dxgk, sources, children);
}

static VOID Program(VOID)
{
	DXGKARG_CREATEPROCESS process;
	DXGKARG_CREATEDEVICE device;
	ULONG i;

	/* a program: its tables, two contexts, pictures */
	Tables = A->Tables.Va;
	RootAt = 0;
	for (i = 0; i < RTL_NUMBER_OF(LeafAt); ++i)
		LeafAt[i] = 0x40000 * (i + 1);
	RtlZeroMemory(&process, sizeof(process));
	CHECK(D.DxgkDdiCreateProcess(A, &process) == STATUS_SUCCESS);
	RtlZeroMemory(&device, sizeof(device));
	device.hKmdProcess = process.hKmdProcess;
	CHECK(D.DxgkDdiCreateDevice(A, &device) == STATUS_SUCCESS);
	Device = device.hDevice;
	Process = process.hKmdProcess;
	Contexts(Device, TRUE);
	Contexts(Device, FALSE);
	Dma = Pages(2 * DMA_BYTES >> PAGE_SHIFT);
	for (i = 0; i < RTL_NUMBER_OF(Art); ++i) {
		Art[i] = Pages(ART_PAGES);
		MapPages(PLACE(i), (ULONG_PTR)Art[i], ART_PAGES, !i);
	}
	MapPages(DMA, (ULONG_PTR)(Dma + DMA_BYTES), DMA_BYTES >> PAGE_SHIFT, TRUE);
}

static VOID Leave(VOID)
{
	CHECK(D.DxgkDdiDestroyContext(User) == STATUS_SUCCESS && D.DxgkDdiDestroyContext(System) == STATUS_SUCCESS);
	CHECK(D.DxgkDdiDestroyDevice(Device) == STATUS_SUCCESS);
	CHECK(D.DxgkDdiDestroyProcess(A, Process) == STATUS_SUCCESS);
}

/* As a program asks: how fast is it, and how fast it shall be for the next three seconds. */
static MOCHA_GPU_CLOCK Speed(ULONG wish)
{
	static MOCHA_GPU_CLOCK c;
	DXGKARG_ESCAPE e;

	RtlFillMemory(&c, sizeof(c), 0x77);
	RtlZeroMemory(&e, sizeof(e));
	c.magic = MOCHA_GPU_CLOCK_MAGIC;
	c.abi = MOCHA_GPU_ABI;
	c.bytes = sizeof(c);
	c.wish_mhz = wish;
	e.hDevice = Device;
	e.pPrivateDriverData = &c;
	e.PrivateDriverDataSize = sizeof(c) - 1;
	CHECK(D.DxgkDdiEscape(A, &e) == STATUS_INVALID_PARAMETER);
	e.PrivateDriverDataSize = sizeof(c);
	CHECK(D.DxgkDdiEscape(A, &e) == STATUS_SUCCESS && c.magic == MOCHA_GPU_CLOCK_MAGIC && c.bytes == sizeof(c) && c.wish_mhz == wish);
	CHECK(c.sku == 0x27 && c.speedo == 1991 && c.chip_mhz == 852 && c.level[9].mhz == 852 && c.level[9].needs_mv == 1080);
	return c;
}

ULONG Test(PDRIVER_INITIALIZE entry, ULONG interrupts)
{
	static RECT many[700];
	static PICTURE picture, large, silent, vague, window, bytes;
	DXGKARG_SUBMITCOMMANDVIRTUAL s;
	RECT r[2];
	ULONG i, x, y, n, done, blits, sources, children, *words;

	Set(SET_INTERRUPTS, interrupts);
	CHECK(Up(entry, &sources, &children) == STATUS_SUCCESS && !sources && !children);
	CHECK(!D.DxgkDdiCommitVidPn && !D.DxgkDdiSetVidPnSourceAddress && !D.DxgkDdiSetPalette && Screen(SC_LISTED, 0) == 1);
	CHECK(A->Info.graphics_ready && A->Info.features == MOCHA_GPU_FEATURE_PRESENT && Ask(ASK_ON));
	Hybrid(TRUE);
	Set(SET_HYBRID, 0);
	Hybrid(FALSE);
	Set(SET_HYBRID, 2);

	/* the bus: first there is no place for names, then the event is made, and it is free */
	Later(3000);
	CHECK(!Ask(ASK_BUS));
	Set(SET_NAMES, 1);
	Later(3000);
	CHECK(Ask(ASK_BUS) == 1);

	Program();

	/* mochaum.dll's picture: in blocks. 333 by 217, so that nothing fits exactly */
	picture.Info.magic = MOCHA_GPU_ALLOCATION_MAGIC;
	picture.Info.abi = MOCHA_GPU_ABI;
	picture.Info.format = D3DDDIFMT_A8R8G8B8;
	picture.Info.width = 333;
	picture.Info.height = 217;
	picture.Info.layout = MOCHA_GPU_BLOCKS(0x40);
	picture.Info.bytes = 1408 * 256;
	silent = vague = picture;
	Allocate(Device, &picture, 0);
	silent.Info.format = silent.Info.layout = 0;		/* what version 3 of it says: nothing */
	Allocate(Device, &silent, 1);
	vague.Info.layout = 0;					/* a format, and no word about how it is stored */
	Allocate(Device, &vague, 5);
	large.Info = picture.Info;
	large.Info.width = 666;
	large.Info.height = 434;
	large.Info.bytes = 2688 * 512;
	Allocate(Device, &large, 2);
	CHECK(Window(&window.Info, 401, 303, D3DDDIFMT_A8R8G8B8) == STATUS_SUCCESS);
	Allocate(Device, &window, 3);
	for (i = 1; i < 1500; i += 15)				/* the desktop's adapter counts its lines this way, too */
		CHECK(Window(&bytes.Info, i, 3, D3DDDIFMT_A8R8G8B8) == STATUS_SUCCESS);
	CHECK(Window(&bytes.Info, 5000, 1, D3DDDIFMT_UNKNOWN) == STATUS_SUCCESS && bytes.Info.bytes == 8192 && !bytes.Info.format);
	Allocate(Device, &bytes, 4);
	CHECK(Window(&bytes.Info, 0, 10, D3DDDIFMT_A8R8G8B8) == STATUS_NOT_SUPPORTED);
	Paint(&picture);
	Wipe(&window);

	/* the whole picture */
	Prepare(&picture, &window, 20, 30, 353, 247);
	done = Done;
	CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS && Done == done + 1 && LastFence == Fence && !Faults);
	CHECK(!Wrong(&picture, &window, 20, 30, &P.DstRect, 1));

	/* only what can be seen of it; and the window's edge cuts it */
	Wipe(&window);
	Prepare(&picture, &window, 100, -10, 433, 207);
	r[0].left = 90, r[0].top = -10, r[0].right = 180, r[0].bottom = 50;
	r[1].left = 250, r[1].top = 60, r[1].right = 433, r[1].bottom = 207;
	P.pDstSubRects = r;
	P.SubRectCnt = 2;
	CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS);
	CHECK(!Wrong(&picture, &window, 100, -10, r, 2));

	/* so many parts that one buffer does not hold them; without Windows' flag */
	Wipe(&window);
	Prepare(&picture, &window, 0, 0, 333, 217);
	for (n = 0; n < RTL_NUMBER_OF(many); ++n) {
		many[n].left = n % 28 * 11, many[n].top = n / 28 * 8;
		many[n].right = many[n].left + 7, many[n].bottom = many[n].top + 5;
	}
	P.pDstSubRects = many;
	P.SubRectCnt = n;
	Submissions = 0;
	blits = Ask(ASK_BLITS);
	CHECK(Present(FALSE, TRUE) == STATUS_SUCCESS && Submissions == 3 && Ask(ASK_BLITS) - blits == n);
	for (y = 0, i = 0; y < 217; ++y)
		for (x = 0; x < 333; ++x)
			i += *At(&window, x, y) != (x < 308 && y < 200 && x % 11 < 7 && y % 8 < 5 ? *At(&picture, x, y) : 0x12345678);
	CHECK(!i);

	/* rectangles that lie in a program's memory are not looked at */
	Wipe(&window);
	Prepare(&picture, &window, 0, 0, 333, 217);
	P.pDstSubRects = (const RECT *)0x08000000;
	P.SubRectCnt = 5;
	CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS && !Wrong(&picture, &window, 0, 0, &P.DstRect, 1));

	/* half as large; one color */
	for (y = 0; y < 434; ++y)
		for (x = 0; x < 666; ++x)
			*At(&large, x, y) = *At(&picture, x / 2, y / 2);
	Wipe(&window);
	Prepare(&large, &window, 5, 7, 338, 224);
	CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS && !Wrong(&picture, &window, 5, 7, &P.DstRect, 1));
	Prepare(NULL, &window, 0, 0, 401, 303);
	P.Flags.Value = 2;
	P.Color = 0xff102030;
	CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS);
	for (y = 0, i = 0; y < 303; ++y)
		for (x = 0; x < 401; ++x)
			i += *At(&window, x, y) != 0xff102030;
	CHECK(!i);

	/* without the screen nobody tells the driver that Windows ends, so it stays slow */
	Set(SET_ARMED, 1);
	Set(SET_HEAT, 40000);
	Later(150);
	CHECK(Speed(852).mhz == 252);
	Prepare(&picture, &window, 0, 0, 333, 217);
	CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS && Ask(ASK_MHZ) == 252 && Speed(0).held == MOCHA_GPU_HELD_SESSION && Speed(0).heat == 40000);

	/* what has to be refused: Windows then goes the old way */
	done = Done;
	Prepare(&silent, &window, 0, 0, 333, 217);
	CHECK(Present(TRUE, TRUE) == STATUS_NOT_SUPPORTED);
	Prepare(&vague, &window, 0, 0, 333, 217);
	CHECK(Present(TRUE, TRUE) == STATUS_NOT_SUPPORTED);
	Prepare(&picture, &bytes, 0, 0, 333, 217);
	CHECK(Present(TRUE, TRUE) == STATUS_NOT_SUPPORTED);
	Prepare(&picture, &window, 0, 0, 333, 217);
	P.Flags.Value = 4;				/* a flip */
	CHECK(Present(TRUE, TRUE) == STATUS_NOT_SUPPORTED);
	P.Flags.Value = 0x81;				/* a turned copy */
	CHECK(Present(TRUE, TRUE) == STATUS_NOT_SUPPORTED);
	Prepare(&picture, &window, 0, 0, 333, 217);
	P.SrcRect.right = 334;
	CHECK(Present(TRUE, TRUE) == STATUS_INVALID_PARAMETER);
	Prepare(&picture, &window, 0, 0, 0, 217);
	CHECK(Present(TRUE, TRUE) == STATUS_INVALID_PARAMETER);
	Prepare(&picture, &window, 0, 0, 333, 217);
	P.pDmaBuffer = Dma + DMA_BYTES;
	P.pDmaBufferPrivateData = Private;
	P.DmaSize = 8;
	P.DmaBufferPrivateDataSize = sizeof(Private);
	CHECK(D.DxgkDdiPresent(User, &P) == STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER && P.pDmaBuffer == Dma + DMA_BYTES);
	P.pDmaBuffer = NULL;				/* a copy cannot do without one */
	P.DmaSize = DMA_BYTES;
	CHECK(D.DxgkDdiPresent(User, &P) == STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER && !P.pDmaBuffer);
	List[DXGK_PRESENT_SOURCE_INDEX].hDeviceSpecificAllocation = NULL;
	CHECK(Present(TRUE, TRUE) == STATUS_NOT_SUPPORTED);
	CHECK(Done == done);

	/* a program's own buffer: "store this word", from its own memory; and one that Windows calls a present, but is not ours */
	words = (ULONG *)(Dma + DMA_BYTES);
	words[0] = 0x20040004;
	words[1] = (ULONG)(PLACE(4) >> 32);
	words[2] = (ULONG)PLACE(4);
	words[3] = 0xcafe;
	words[4] = 0x01100002;
	RtlZeroMemory(&s, sizeof(s));
	s.hContext = User;
	s.DmaBufferVirtualAddress = DMA;
	s.DmaBufferSize = 20;
	s.pDmaBufferPrivateData = Private;
	s.DmaBufferPrivateDataSize = sizeof(Private);
	RtlZeroMemory(Private, sizeof(Private));
	s.SubmissionFenceId = ++Fence;
	s.Flags.Present = 1;
	*(ULONG *)Art[4] = 0;
	CHECK(D.DxgkDdiSubmitCommandVirtual(A, &s) == STATUS_SUCCESS);
	Let();
	CHECK(LastFence == Fence && !*(ULONG *)Art[4]);
	s.Flags.Value = 0;
	s.SubmissionFenceId = ++Fence;
	CHECK(D.DxgkDdiSubmitCommandVirtual(A, &s) == STATUS_SUCCESS);
	Let();
	CHECK(LastFence == Fence && *(ULONG *)Art[4] == 0xcafe);

	/* rest: the system clock ticks as before */
	CHECK(Ask(ASK_FINE) == 1);
	Later(2500);
	CHECK(!Ask(ASK_FINE));

	/* Somebody has closed the window's memory: the job goes wrong, Windows hears of it and resets, and all goes on. */
	MapPages(PLACE(3), 0, ART_PAGES, FALSE);
	Prepare(&picture, &window, 0, 0, 333, 217);
	done = Done;
	CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS && Done == done && Faults == 1);
	CHECK((LastFault.DmaPageFaulted.PageFaultFlags & DXGK_PAGE_FAULT_ADAPTER_RESET_REQUIRED) &&
	      LastFault.DmaPageFaulted.FaultedVirtualAddress == PLACE(3) && LastFault.DmaPageFaulted.FaultedFenceId == Fence);
	CHECK(!Ask(ASK_ON) && Ask(ASK_BUS) == 1);
	CHECK(D.DxgkDdiResetFromTimeout(A) == STATUS_SUCCESS && D.DxgkDdiRestartFromTimeout(A) == STATUS_SUCCESS);
	Let();
	CHECK(Ask(ASK_ON) && Ask(ASK_BUS) == 1);
	PageKind = 0;
	MapPages(PLACE(3), (ULONG_PTR)Art[3], ART_PAGES, FALSE);
	PageKind = 0xfe;
	Wipe(&window);
	CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS && !Wrong(&picture, &window, 0, 0, &P.DstRect, 1) && Faults == 1);

	/* a reset while two of them wait: they are dropped */
	CHECK(Present(TRUE, FALSE) == STATUS_SUCCESS && Present(TRUE, FALSE) == STATUS_SUCCESS);
	CHECK(D.DxgkDdiResetFromTimeout(A) == STATUS_SUCCESS && A->Completed == Fence);
	Let();

	/* off and on; and while it is off somebody else has the bus for good */
	CHECK(D.DxgkDdiSetPowerState(Context, DISPLAY_ADAPTER_HW_ID, PowerDeviceD3, PowerActionShutdown) == STATUS_SUCCESS);
	CHECK(!Ask(ASK_ON));
	n = Ask(ASK_SWITCHED_ON);
	Set(SET_BUS, 0);
	CHECK(D.DxgkDdiSetPowerState(Context, DISPLAY_ADAPTER_HW_ID, PowerDeviceD0, PowerActionNone) == STATUS_SUCCESS);
	CHECK(!Ask(ASK_ON) && Ask(ASK_SWITCHED_ON) == n && A->Dead);
	CHECK(Present(TRUE, TRUE) == STATUS_NOT_SUPPORTED);
	Set(SET_BUS, 1);
	CHECK(D.DxgkDdiResetFromTimeout(A) == STATUS_SUCCESS && Ask(ASK_ON) && !A->Dead);
	Wipe(&window);
	CHECK(Present(TRUE, TRUE) == STATUS_SUCCESS && !Wrong(&picture, &window, 0, 0, &P.DstRect, 1));
	CHECK(!interrupts == !A->Counts[N_INTERRUPT]);

	/* the end */
	for (i = 0; i < 6; ++i) {
		DXGKARG_CLOSEALLOCATION c = { 1, NULL };
		DXGKARG_DESTROYALLOCATION d;
		HANDLE open = (i == 0 ? &picture : i == 1 ? &silent : i == 2 ? &large : i == 3 ? &window : i == 4 ? &bytes : &vague)->Open;

		c.pOpenHandleList = &open;
		CHECK(D.DxgkDdiCloseAllocation(Device, &c) == STATUS_SUCCESS);
		RtlZeroMemory(&d, sizeof(d));
		d.NumAllocations = 1;
		d.pAllocationList = &Objects[i];
		CHECK(D.DxgkDdiDestroyAllocation(A, &d) == STATUS_SUCCESS);
	}
	Leave();
	CHECK(D.DxgkDdiStopDevice(Context) == STATUS_SUCCESS && !Ask(ASK_ON) && Ask(ASK_BUS) == 1 && !Ask(ASK_FINE));
	CHECK(D.DxgkDdiRemoveDevice(Context) == STATUS_SUCCESS);
	D.DxgkDdiUnload();
	return Submissions;
}

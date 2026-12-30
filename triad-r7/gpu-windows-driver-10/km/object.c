/* The objects of the graphics kernel that need a part of ours: processes, devices, contexts, allocations. */
#include "screen.h"

static PVOID New(SIZE_T bytes)
{
	PVOID p = ExAllocatePoolWithTag(NonPagedPoolNx, bytes, MGP_TAG);

	if (p)
		RtlZeroMemory(p, bytes);
	return p;
}

static VOID Link(ADAPTER *a, LIST_ENTRY *list, LIST_ENTRY *entry)
{
	KIRQL irql;

	KeAcquireSpinLock(&a->Lock, &irql);
	InsertTailList(list, entry);
	KeReleaseSpinLock(&a->Lock, irql);
}

static VOID Unlink(ADAPTER *a, LIST_ENTRY *entry)
{
	KIRQL irql;

	KeAcquireSpinLock(&a->Lock, &irql);
	RemoveEntryList(entry);
	KeReleaseSpinLock(&a->Lock, irql);
}

/* ------------------------------------------------------------------ processes: an address space each */

NTSTATUS APIENTRY MgpCreateProcess(IN_CONST_HANDLE hAdapter, INOUT_PDXGKARG_CREATEPROCESS p)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	DXGKARGCB_RESERVEGPUVIRTUALADDRESSRANGE r;
	PROCESS *x;
	NTSTATUS status;

	COUNT(a, N_PROCESS);
	x = New(sizeof(*x));
	if (!x)
		return STATUS_NO_MEMORY;
	x->Adapter = a;
	x->Runtime = p->hDxgkProcess;
	x->Flags = p->Flags;
	/* The last directory entry leads to our own page table in every process, so no program may get an address there. */
	RtlZeroMemory(&r, sizeof(r));
	r.hDxgkProcess = p->hDxgkProcess;
	r.SizeInBytes = KERNEL_VA_BYTES;
	r.Alignment = PAGE_SIZE;
	r.BaseAddress = KERNEL_VA;
	status = a->Dxgk.DxgkCbReserveGpuVirtualAddressRange(a->Dxgk.DeviceHandle, &r);
	if (NT_SUCCESS(status) && r.StartVirtualAddress != KERNEL_VA)
		status = STATUS_CONFLICTING_ADDRESSES;
	if (!NT_SUCCESS(status)) {
		MgpRecord(a, L"reserve", status);
		ExFreePoolWithTag(x, MGP_TAG);
		return status;
	}
	Link(a, &a->Processes, &x->Link);
	MgpNote(H_PROCESS, p->Flags.Value, LOW(x));
	p->hKmdProcess = x;
	return STATUS_SUCCESS;
}

NTSTATUS APIENTRY MgpDestroyProcess(IN_CONST_HANDLE hAdapter, IN_CONST_HANDLE hKmdProcess)
{
	PROCESS *x = (PROCESS *)hKmdProcess;

	MgpNote(H_PROCESS_END, 0, LOW(x));
	Unlink((ADAPTER *)hAdapter, &x->Link);
	ExFreePoolWithTag(x, MGP_TAG);
	return STATUS_SUCCESS;
}

/* ------------------------------------------------------------------ devices */

NTSTATUS APIENTRY MgpCreateDevice(IN_CONST_HANDLE hAdapter, INOUT_PDXGKARG_CREATEDEVICE p)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	DEVICE *d = New(sizeof(*d));

	if (!d)
		return STATUS_NO_MEMORY;
	COUNT(a, N_DEVICE);
	d->Adapter = a;
	d->Runtime = p->hDevice;
	d->Flags = p->Flags;
	d->Process = (PROCESS *)p->hKmdProcess;
	if (d->Process)
		InterlockedIncrement(&d->Process->Devices);
	p->hDevice = d;
	MgpNote(H_DEVICE, d->Flags.Value, LOW(d));
	MgpScreenAwaited(a);
	return STATUS_SUCCESS;
}

NTSTATUS APIENTRY MgpDestroyDevice(IN_CONST_HANDLE hDevice)
{
	DEVICE *d = (DEVICE *)hDevice;

	MgpNote(H_DEVICE_END, 0, LOW(d));
	if (d->Process)
		InterlockedDecrement(&d->Process->Devices);
	ExFreePoolWithTag(d, MGP_TAG);
	return STATUS_SUCCESS;
}

/* ------------------------------------------------------------------ contexts: a hardware channel each */

NTSTATUS APIENTRY MgpCreateContext(IN_CONST_HANDLE hDevice, INOUT_PDXGKARG_CREATECONTEXT p)
{
	DEVICE *d = (DEVICE *)hDevice;
	ADAPTER *a = d->Adapter;
	MGP_CONTEXT *c;
	NTSTATUS status;

	if (p->NodeOrdinal || (p->EngineAffinity & ~1u) || p->Flags.SystemProtectedContext)
		return STATUS_INVALID_PARAMETER;
	if (a->Dead && !p->Flags.SystemContext) {
		COUNT(a, N_CONTEXT_REFUSED);
		return STATUS_DEVICE_NOT_READY;
	}
	c = New(sizeof(*c));
	if (!c)
		return STATUS_NO_MEMORY;
	c->Adapter = a;
	c->Device = d;
	c->Runtime = p->hContext;
	c->Flags = p->Flags;
	status = a->Engine->OpenContext(a, c);
	if (!NT_SUCCESS(status)) {
		MgpRecord(a, L"context", status);
		ExFreePoolWithTag(c, MGP_TAG);
		return status;
	}
	COUNT(a, N_CONTEXT);
	Link(a, &a->Contexts, &c->Link);
	RtlZeroMemory(&p->ContextInfo, sizeof(p->ContextInfo));
	p->ContextInfo.DmaBufferSize = DMA_BYTES;
	p->ContextInfo.DmaBufferSegmentSet = 1u << (SEG_APERTURE - 1);
	/* the context for paging uses the buffers of the segment query */
	p->ContextInfo.DmaBufferPrivateDataSize = p->Flags.SystemContext ? DMA_PRIVATE : USER_PRIVATE;
	p->ContextInfo.AllocationListSize = p->Flags.GdiContext ? 256 : 0;
	p->ContextInfo.PatchLocationListSize = 0;
	p->ContextInfo.Caps.NoPatchingRequired = p->Flags.VirtualAddressing;
	p->ContextInfo.PagingCompanionNodeId = 0;
	p->hContext = c;
	MgpNote(H_CONTEXT, c->Flags.Value, LOW(d));
	return STATUS_SUCCESS;
}

NTSTATUS APIENTRY MgpDestroyContext(IN_CONST_HANDLE hContext)
{
	MGP_CONTEXT *c = (MGP_CONTEXT *)hContext;
	ADAPTER *a = c->Adapter;

	MgpNote(H_CONTEXT_END, 0, LOW(c->Device));
	Unlink(a, &c->Link);
	a->Engine->CloseContext(a, c);
	ExFreePoolWithTag(c, MGP_TAG);
	return STATUS_SUCCESS;
}

VOID APIENTRY MgpSetRootPageTable(IN_CONST_HANDLE hAdapter, IN_CONST_PDXGKARG_SETROOTPAGETABLE p)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	MGP_CONTEXT *c = (MGP_CONTEXT *)p->hContext;
	UINT64 *table, root = 0;

	COUNT(a, N_ROOT);
	if (p->Address.SegmentId == SEG_TABLES && p->NumEntries <= ROOT_ENTRIES)
		root = a->Tables.Pa + p->Address.SegmentOffset;
	table = root ? MgpTable(a, root, ROOT_BYTES) : NULL;
	if (!table || (root & (PAGE_SIZE - 1))) {
		c->Root = 0;
		MgpRecord(a, L"root", STATUS_INVALID_ADDRESS);
		return;
	}
	table[KERNEL_PDE] = PDE_SMALL(a->Kernel.Pa);
	_DataSynchronizationBarrier();
	c->Root = root;
	a->Engine->SetRoot(a, c);
}

SIZE_T APIENTRY MgpGetRootPageTableSize(IN_CONST_HANDLE hAdapter, INOUT_PDXGKARG_GETROOTPAGETABLESIZE p)
{
	UNREFERENCED_PARAMETER(hAdapter);
	p->NumberOfPte = ROOT_ENTRIES;
	return ROOT_BYTES;
}

/* ------------------------------------------------------------------ allocations: pages of system memory */

static UINT BytesPerPixel(D3DDDIFORMAT f)
{
	switch (f) {
	case D3DDDIFMT_A8R8G8B8: case D3DDDIFMT_X8R8G8B8: case D3DDDIFMT_A8B8G8R8: case D3DDDIFMT_X8B8G8R8:
	case D3DDDIFMT_A2R10G10B10: case D3DDDIFMT_A2B10G10R10:
		return 4;
	case D3DDDIFMT_A16B16G16R16F:
		return 8;
	case D3DDDIFMT_R5G6B5: case D3DDDIFMT_X1R5G5B5: case D3DDDIFMT_A1R5G5B5:
		return 2;
	case D3DDDIFMT_A8: case D3DDDIFMT_L8: case D3DDDIFMT_P8:
		return 1;
	default:
		return 0;
	}
}

/* Linear surfaces the way other adapters read them too: lines of 128 bytes, a multiple of four of them. */
static BOOLEAN Linear(MOCHA_GPU_ALLOCATION *i, UINT width, UINT height, D3DDDIFORMAT format)
{
	UINT bpp = BytesPerPixel(format);
	UINT64 bytes;

	if (!bpp || !width || !height || width > 16384 || height > 16384)
		return FALSE;
	RtlZeroMemory(i, sizeof(*i));
	i->magic = MOCHA_GPU_ALLOCATION_MAGIC;
	i->abi = MOCHA_GPU_ABI;
	i->flags = MOCHA_GPU_ALLOC_CPU;
	i->format = format;
	i->width = width;
	i->height = height;
	i->pitch = (width * bpp + 127) & ~127u;
	bytes = (UINT64)i->pitch * ((height + 3) & ~3u);
	i->bytes = (bytes + PAGE_SIZE - 1) & ~(UINT64)(PAGE_SIZE - 1);
	return TRUE;
}

/* The graphics kernel also makes plain memory this way, "width" bytes of it, and so do other adapters that share some. */
static BOOLEAN Plain(MOCHA_GPU_ALLOCATION *i, UINT bytes)
{
	if (!bytes || bytes > 1u << 30)
		return FALSE;
	RtlZeroMemory(i, sizeof(*i));
	i->magic = MOCHA_GPU_ALLOCATION_MAGIC;
	i->abi = MOCHA_GPU_ABI;
	i->flags = MOCHA_GPU_ALLOC_CPU;
	i->width = i->pitch = bytes;
	i->height = 1;
	i->bytes = (bytes + PAGE_SIZE - 1) & ~(PAGE_SIZE - 1);
	return TRUE;
}

NTSTATUS APIENTRY MgpCreateAllocation(IN_CONST_HANDLE hAdapter, INOUT_PDXGKARG_CREATEALLOCATION p)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	RESOURCE *resource = p->Flags.Resource ? (RESOURCE *)p->hResource : NULL;
	BOOLEAN own = p->Flags.Resource && !resource;
	MOCHA_GPU_ALLOCATION info;
	DXGK_ALLOCATIONINFO *i;
	ALLOCATION *x;
	NTSTATUS status = STATUS_SUCCESS;
	UINT n, done = 0, reserved;
	BOOLEAN physical;

	if (own) {
		resource = New(sizeof(*resource));
		if (!resource)
			return STATUS_NO_MEMORY;
	}
	for (n = 0; n < p->NumAllocations; ++n) {
		i = &p->pAllocationInfo[n];
		if (!i->pPrivateDriverData || i->PrivateDriverDataSize < sizeof(info)) {
			status = STATUS_INVALID_PARAMETER;
			break;
		}
		RtlCopyMemory(&info, i->pPrivateDriverData, sizeof(info));
		if (info.magic != MOCHA_GPU_ALLOCATION_MAGIC || info.abi != MOCHA_GPU_ABI || !info.bytes ||
		    info.bytes > 1ull << 30 || (info.flags & ~(MOCHA_GPU_ALLOC_CPU | MOCHA_GPU_ALLOC_SCREEN))) {
			COUNT(a, N_ALLOCATION_REFUSED);
			status = STATUS_GRAPHICS_DRIVER_MISMATCH;
			break;
		}
		x = New(sizeof(*x));
		if (!x) {
			status = STATUS_NO_MEMORY;
			break;
		}
		x->Adapter = a;
		x->Resource = resource;
		x->Info = info;
		x->Bytes = (SIZE_T)((info.bytes + PAGE_SIZE - 1) & ~(UINT64)(PAGE_SIZE - 1));
		reserved = i->FlagsWddm2.Value & 0xfff83800u;		/* bits that the graphics kernel keeps for itself */
		physical = i->FlagsWddm2.AccessedPhysically;
		i->Alignment = PAGE_SIZE;
		i->Size = x->Bytes;
		i->PitchAlignedSize = 0;
		i->HintedBank.Value = 0;
		i->PreferredSegment.Value = 0;
		/* The memory manager keeps the pages in system memory: without AccessedPhysically it does not even map them
		 * into the aperture. The GPU reaches them through its page tables only. */
		i->PreferredSegment.SegmentId0 = SEG_APERTURE;
		i->SupportedReadSegmentSet = 1u << (SEG_APERTURE - 1);
		i->SupportedWriteSegmentSet = 1u << (SEG_APERTURE - 1);
		i->EvictionSegmentSet = 0;
		i->PhysicalAdapterIndex = 0;
		i->hAllocation = x;
		i->FlagsWddm2.Value = reserved;
		i->FlagsWddm2.CpuVisible = (info.flags & MOCHA_GPU_ALLOC_CPU) != 0;
		i->FlagsWddm2.DisableLargePageMapping = 1;
		/* a picture for the screen has to have a place in the aperture: that is the address that Windows shows it by */
		i->FlagsWddm2.AccessedPhysically = a->Screen && (physical || (info.flags & MOCHA_GPU_ALLOC_SCREEN));
		i->pAllocationUsageHint = NULL;
		i->AllocationPriority = D3DDDI_ALLOCATIONPRIORITY_NORMAL;
		if (resource)
			++resource->Count;
		++done;
		COUNT(a, N_ALLOCATION);
		if (info.flags & MOCHA_GPU_ALLOC_SCREEN)
			MgpNote(H_PICTURE, info.width << 16 | info.height, info.flags | LOW(x));
	}
	if (!NT_SUCCESS(status)) {
		while (done--) {
			ExFreePoolWithTag(p->pAllocationInfo[done].hAllocation, MGP_TAG);
			p->pAllocationInfo[done].hAllocation = NULL;
			if (resource)
				--resource->Count;
		}
		if (own)
			ExFreePoolWithTag(resource, MGP_TAG);
		return status;
	}
	for (n = 0; n < p->NumAllocations; ++n)
		MgpScreenOffered(a, p->pAllocationInfo[n].hAllocation);
	if (own)
		p->hResource = resource;
	return STATUS_SUCCESS;
}

NTSTATUS APIENTRY MgpDestroyAllocation(IN_CONST_HANDLE hAdapter, IN_CONST_PDXGKARG_DESTROYALLOCATION p)
{
	UINT n;

	for (n = 0; n < p->NumAllocations; ++n) {
		if (((const ALLOCATION *)p->pAllocationList[n])->Info.flags & MOCHA_GPU_ALLOC_SCREEN)
			MgpNote(H_CLOSE, 0, LOW(p->pAllocationList[n]));
		MgpScreenDropped(hAdapter, p->pAllocationList[n]);
		ExFreePoolWithTag(p->pAllocationList[n], MGP_TAG);
	}
	if (p->Flags.DestroyResource && p->hResource)
		ExFreePoolWithTag(p->hResource, MGP_TAG);
	return STATUS_SUCCESS;
}

NTSTATUS APIENTRY MgpDescribeAllocation(IN_CONST_HANDLE hAdapter, INOUT_PDXGKARG_DESCRIBEALLOCATION p)
{
	ALLOCATION *x = (ALLOCATION *)p->hAllocation;

	UNREFERENCED_PARAMETER(hAdapter);
	p->Width = x->Info.format ? x->Info.width : (UINT)x->Bytes;
	p->Height = x->Info.format ? x->Info.height : 1;
	p->Format = (D3DDDIFORMAT)x->Info.format;
	p->MultisampleMethod.NumSamples = 1;
	p->MultisampleMethod.NumQualityLevels = 0;
	p->RefreshRate.Numerator = x->Info.flags & MOCHA_GPU_ALLOC_SCREEN ? PANEL_HZ : 0;
	p->RefreshRate.Denominator = x->Info.flags & MOCHA_GPU_ALLOC_SCREEN ? 1 : 0;
	p->PrivateDriverFormatAttribute = 0;
	/* Flags and Rotation are reserved (documentation of DXGKARG_DESCRIBEALLOCATION) and stay as they come. Before the desktop program
	 * gets the screen, the graphics kernel of 15035 writes "not said" (all bits) into Rotation, and everything else has to be how the
	 * desktop lies, or it refuses with STATUS_GRAPHICS_PRESENT_MODE_CHANGED (dxgkrnl.sys, 0xb70ea to 0xb7132 and 0xe16d2). Up to
	 * version 9 "upright" stood here: whenever the desktop lay sideways and the desktop program began anew, it dropped its picture. */
	return STATUS_SUCCESS;
}

NTSTATUS APIENTRY MgpGetStandardAllocationDriverData(IN_CONST_HANDLE hAdapter,
						     INOUT_PDXGKARG_GETSTANDARDALLOCATIONDRIVERDATA p)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	D3DKMDT_GDISURFACEDATA *gdi;
	MOCHA_GPU_ALLOCATION i;
	BOOLEAN ok;
	UINT *pitch = NULL;

	p->ResourcePrivateDriverDataSize = 0;
	if (!p->pAllocationPrivateDriverData) {
		p->AllocationPrivateDriverDataSize = sizeof(i);
		return STATUS_SUCCESS;
	}
	if (p->AllocationPrivateDriverDataSize < sizeof(i))
		return STATUS_BUFFER_TOO_SMALL;
	switch (p->StandardAllocationType) {
	case D3DKMDT_STANDARDALLOCATION_SHAREDPRIMARYSURFACE:
		ok = Linear(&i, p->pCreateSharedPrimarySurfaceData->Width, p->pCreateSharedPrimarySurfaceData->Height,
			    p->pCreateSharedPrimarySurfaceData->Format);
		if (a->Screen)
			i.flags |= MOCHA_GPU_ALLOC_SCREEN;
		break;
	case D3DKMDT_STANDARDALLOCATION_SHADOWSURFACE:
		ok = Linear(&i, p->pCreateShadowSurfaceData->Width, p->pCreateShadowSurfaceData->Height,
			    p->pCreateShadowSurfaceData->Format);
		pitch = &p->pCreateShadowSurfaceData->Pitch;
		break;
	case D3DKMDT_STANDARDALLOCATION_STAGINGSURFACE:
		ok = Linear(&i, p->pCreateStagingSurfaceData->Width, p->pCreateStagingSurfaceData->Height, D3DDDIFMT_A8R8G8B8);
		pitch = &p->pCreateStagingSurfaceData->Pitch;
		break;
	case D3DKMDT_STANDARDALLOCATION_GDISURFACE:
		/* TEXTURE_CROSSADAPTER: a window's memory, made by the adapter that puts the desktop together, is opened by one
		 * of our devices. The other side counts the same way, or the picture would be torn. */
		gdi = p->pCreateGdiSurfaceData;
		COUNT(a, gdi->Type == D3DKMDT_GDISURFACE_TEXTURE_CROSSADAPTER ? N_SURFACE_SHARED : N_SURFACE_GDI);
		ok = gdi->Format == D3DDDIFMT_UNKNOWN ? Plain(&i, gdi->Width) : Linear(&i, gdi->Width, gdi->Height, gdi->Format);
		pitch = &gdi->Pitch;
		break;
	default:
		return STATUS_NOT_SUPPORTED;
	}
	if (!ok)
		return STATUS_NOT_SUPPORTED;
	if (pitch)
		*pitch = i.pitch;
	RtlCopyMemory(p->pAllocationPrivateDriverData, &i, sizeof(i));
	p->AllocationPrivateDriverDataSize = sizeof(i);
	return STATUS_SUCCESS;
}

NTSTATUS APIENTRY MgpOpenAllocation(IN_CONST_HANDLE hDevice, IN_CONST_PDXGKARG_OPENALLOCATION p)
{
	DEVICE *d = (DEVICE *)hDevice;
	ADAPTER *a = d->Adapter;
	DXGKARGCB_GETHANDLEDATA get;
	DXGKARGCB_RELEASEHANDLEDATA release;
	OPENED *o;
	UINT n;

	for (n = 0; n < p->NumAllocations; ++n) {
		o = New(sizeof(*o));
		if (!o)
			goto fail;
		RtlZeroMemory(&get, sizeof(get));
		RtlZeroMemory(&release, sizeof(release));
		get.hObject = p->pOpenAllocation[n].hAllocation;
		get.Type = DXGK_HANDLE_ALLOCATION;
		release.Type = DXGK_HANDLE_ALLOCATION;
		o->Device = d;
		o->Allocation = a->Dxgk.DxgkCbAcquireHandleData(&get, &release.ReleaseHandle);
		if (release.ReleaseHandle)
			a->Dxgk.DxgkCbReleaseHandleData(release);
		if (!o->Allocation) {
			ExFreePoolWithTag(o, MGP_TAG);
			goto fail;
		}
		p->pOpenAllocation[n].hDeviceSpecificAllocation = o;
	}
	return STATUS_SUCCESS;
fail:
	while (n--) {
		ExFreePoolWithTag(p->pOpenAllocation[n].hDeviceSpecificAllocation, MGP_TAG);
		p->pOpenAllocation[n].hDeviceSpecificAllocation = NULL;
	}
	return STATUS_INVALID_PARAMETER;
}

NTSTATUS APIENTRY MgpCloseAllocation(IN_CONST_HANDLE hDevice, IN_CONST_PDXGKARG_CLOSEALLOCATION p)
{
	UINT n;

	UNREFERENCED_PARAMETER(hDevice);
	for (n = 0; n < p->NumAllocations; ++n)
		if (p->pOpenHandleList[n])
			ExFreePoolWithTag(p->pOpenHandleList[n], MGP_TAG);
	return STATUS_SUCCESS;
}

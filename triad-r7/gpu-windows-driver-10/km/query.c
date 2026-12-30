/* What the adapter can do. */
#include "mgp.h"

static NTSTATUS Answer(const DXGKARG_QUERYADAPTERINFO *q, const void *data, SIZE_T bytes)
{
	if (!q->pOutputData || q->OutputDataSize < bytes)
		return STATUS_BUFFER_TOO_SMALL;
	RtlZeroMemory(q->pOutputData, q->OutputDataSize);
	RtlCopyMemory(q->pOutputData, data, bytes);
	return STATUS_SUCCESS;
}

static NTSTATUS DriverCaps(ADAPTER *a, const DXGKARG_QUERYADAPTERINFO *q)
{
	DXGK_DRIVERCAPS c;

	RtlZeroMemory(&c, sizeof(c));
	c.HighestAcceptableAddress.QuadPart = 0xffffffff;	/* all memory of the tablet is below 4 GiB */
	c.InterruptMessageNumber = 0;				/* line interrupts */
	c.WDDMVersion = DXGKDDI_WDDMv2_2;
	c.PresentationCaps.NoCacheCoherentApertureMemory = 1;
	c.FlipCaps.FlipOnVSyncMmIo = 1;				/* 15035 refuses a 2.x driver without it, even one without a screen */
	c.SchedulingCaps.MultiEngineAware = 1;
	c.SchedulingCaps.PreemptionAware = 1;
	c.SchedulingCaps.CancelCommandAware = 1;
	c.SchedulingCaps.LowIrqlPreemptCommand = 1;
	c.MemoryManagementCaps.VirtualAddressingSupported = 1;
	c.MemoryManagementCaps.GpuMmuSupported = 1;
	c.MemoryManagementCaps.CrossAdapterResource = 1;
	c.GpuEngineTopology.NbAsymetricProcessingNodes = 1;
	/* the hardware does one buffer at a time; what waits can be taken back */
	c.PreemptionCaps.GraphicsPreemptionGranularity = D3DKMDT_GRAPHICS_PREEMPTION_DMA_BUFFER_BOUNDARY;
	c.PreemptionCaps.ComputePreemptionGranularity = D3DKMDT_COMPUTE_PREEMPTION_DMA_BUFFER_BOUNDARY;
	c.SupportPerEngineTDR = TRUE;
	/* An adapter without a screen beside another one that has it. Only then does DXGI ask for the window's memory in a form
	 * that both can use (dxgi.dll of 15035); otherwise every picture takes the way through GDI. It would also change the order
	 * of the adapters, but only next to one that calls itself HybridIntegrated, and there is none here. */
	c.HybridDiscrete = !a->Screen && MgpSetting(L"HybridDiscrete", 1) != 0;
	/* With the screen: one picture at a time is on its way to the panel (screen.c); no part of it is laid over another, and the
	 * mouse pointer is drawn by Windows. SupportDirectFlip has to be set, or a strict setting of Windows refuses the driver; as
	 * no segment has the flag for it, the graphics kernel takes it back by itself. */
	if (a->Screen) {
		c.MaxQueuedFlipOnVSync = 1;
		c.MemoryManagementCaps.SectionBackedPrimary = 1;
		c.SupportNonVGA = TRUE;
		c.SupportDirectFlip = TRUE;
		c.SupportSmoothRotation = TRUE;		/* turning changes nothing on the panel, so it does not get dark */
	}
	return Answer(q, &c, sizeof(c));
}

static NTSTATUS GpuMmuCaps(const DXGKARG_QUERYADAPTERINFO *q)
{
	DXGK_GPUMMUCAPS c;

	RtlZeroMemory(&c, sizeof(c));
	c.ReadOnlyMemorySupported = 1;
	/* one buffer at a time, and the tables are written between two buffers */
	c.PageTableUpdateRequireAddressSpaceIdle = 1;
	c.PageTableUpdateMode = DXGK_PAGETABLEUPDATE_GPU_PHYSICAL;
	c.VirtualAddressBitCount = VA_BITS;
	c.LeafPageTableSizeFor64KPagesInBytes = 0;
	c.PageTableLevelCount = 2;
	return Answer(q, &c, sizeof(c));
}

static NTSTATUS PageTableLevel(const DXGKARG_QUERYADAPTERINFO *q)
{
	const DXGK_QUERYPAGETABLELEVELDESCIN *in = q->pInputData;
	DXGK_PAGE_TABLE_LEVEL_DESC d;

	if (!in || q->InputDataSize < sizeof(*in) || in->PhysicalAdapterIndex || in->LevelIndex > 1)
		return STATUS_INVALID_PARAMETER;
	RtlZeroMemory(&d, sizeof(d));
	d.PageTableIndexBitCount = in->LevelIndex ? VA_BITS - LEAF_SHIFT : LEAF_SHIFT - PAGE_SHIFT;
	d.PageTableSegmentId = SEG_TABLES;
	d.PagingProcessPageTableSegmentId = SEG_TABLES;
	d.PageTableSizeInBytes = in->LevelIndex ? ROOT_BYTES : LEAF_BYTES;
	d.PageTableAlignmentInBytes = PAGE_SIZE;
	return Answer(q, &d, sizeof(d));
}

NTSTATUS APIENTRY MgpQueryAdapterInfo(IN_CONST_HANDLE hAdapter, IN_CONST_PDXGKARG_QUERYADAPTERINFO q)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	DXGK_PHYSICALADAPTERCAPS p;
	DXGK_DISPLAY_DRIVERCAPS_EXTENSION e;
	UINT zero = 0;

	COUNT(a, N_QUERY);
	switch (q->Type) {
	case DXGKQAITYPE_UMDRIVERPRIVATE:
		MgpNote(H_ASKED, 0, 0);
		return Answer(q, &a->Info, sizeof(a->Info));
	case DXGKQAITYPE_DRIVERCAPS:
		return DriverCaps(a, q);
	case DXGKQAITYPE_QUERYSEGMENT4:
		return MgpQuerySegments(a, q);
	case DXGKQAITYPE_GPUMMUCAPS:
		return GpuMmuCaps(q);
	case DXGKQAITYPE_PAGETABLELEVELDESC:
		return PageTableLevel(q);
	case DXGKQAITYPE_PHYSICALADAPTERCAPS:
		if (!q->pInputData || q->InputDataSize < sizeof(UINT) || *(const UINT *)q->pInputData)
			return STATUS_INVALID_PARAMETER;
		RtlZeroMemory(&p, sizeof(p));
		p.NumExecutionNodes = 1;
		p.PagingNodeIndex = 0;			/* paging runs on the same node, in order with the rest */
		p.DxgkPhysicalAdapterHandle = a->Dxgk.DeviceHandle;
		p.Flags.GpuMmuSupported = 1;
		return Answer(q, &p, sizeof(p));
	case DXGKQAITYPE_DISPLAY_DRIVERCAPS_EXTENSION:
		if (!a->Screen)
			return STATUS_NOT_SUPPORTED;
		RtlZeroMemory(&e, sizeof(e));
		e.VirtualModeSupport = 1;		/* the size of the desktop may differ from the panel's */
		return Answer(q, &e, sizeof(e));
	case DXGKQAITYPE_NUMPOWERCOMPONENTS:
		return Answer(q, &zero, sizeof(zero));
	default:
		return STATUS_NOT_SUPPORTED;
	}
}

NTSTATUS APIENTRY MgpGetNodeMetadata(IN_CONST_HANDLE hAdapter, UINT NodeOrdinalAndAdapterIndex,
				     OUT_PDXGKARG_GETNODEMETADATA m)
{
	UNREFERENCED_PARAMETER(hAdapter);
	if (DXGKNODEMETADATA_GETNODEORDINAL(NodeOrdinalAndAdapterIndex) ||
	    DXGKNODEMETADATA_GETPHYSICALADAPTERINDEX(NodeOrdinalAndAdapterIndex))
		return STATUS_INVALID_PARAMETER;
	RtlZeroMemory(m, sizeof(*m));
	m->EngineType = DXGK_ENGINE_TYPE_3D;
	m->GpuMmuSupported = TRUE;
	m->IoMmuSupported = FALSE;
	RtlStringCchCopyW(m->FriendlyName, RTL_NUMBER_OF(m->FriendlyName), L"GK20A");
	return STATUS_SUCCESS;
}

NTSTATUS APIENTRY MgpCalibrateGpuClock(IN_CONST_HANDLE hAdapter, IN UINT32 NodeOrdinal, IN UINT32 EngineOrdinal,
				       OUT_PDXGKARG_CALIBRATEGPUCLOCK c)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	LARGE_INTEGER cpu;
	UINT64 frequency = 0;

	if (NodeOrdinal || EngineOrdinal)
		return STATUS_INVALID_PARAMETER;
	RtlZeroMemory(c, sizeof(*c));
	c->GpuClockCounter = a->Engine ? a->Engine->Clock(a, &frequency) : 0;
	cpu = KeQueryPerformanceCounter(NULL);
	c->CpuClockCounter = (UINT64)cpu.QuadPart;
	c->GpuFrequency = frequency;
	return STATUS_SUCCESS;
}

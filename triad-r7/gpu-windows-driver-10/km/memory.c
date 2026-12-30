/* Memory: the two segments, the page tables of the GK20A, the kernel driver's own part of every address space, and the
 * paging operations of the memory manager. */
#include "mgp.h"

/* ------------------------------------------------------------------ our own memory */

BOOLEAN MgpTake(BLOCK *b, SIZE_T bytes)
{
	PHYSICAL_ADDRESS low, high, none;

	low.QuadPart = 0;
	high.QuadPart = 0xffffffff;
	none.QuadPart = 0;
	/* write-combined: the GPU does not see the processor's cache */
	b->Va = MmAllocateContiguousMemorySpecifyCache(bytes, low, high, none, MmWriteCombined);
	if (!b->Va)
		return FALSE;
	b->Bytes = bytes;
	b->Pa = (UINT64)MmGetPhysicalAddress(b->Va).QuadPart;
	RtlZeroMemory(b->Va, bytes);
	return TRUE;
}

VOID MgpGive(BLOCK *b)
{
	if (b->Va)
		MmFreeContiguousMemorySpecifyCache(b->Va, b->Bytes, MmWriteCombined);
	RtlZeroMemory(b, sizeof(*b));
}

NTSTATUS MgpMemoryStart(ADAPTER *a)
{
	SIZE_T bytes;
	LARGE_INTEGER pause;
	int tries;

	/* Contiguous memory gets scarcer the longer Windows runs. Other drivers give some back during the start, so try the
	 * larger sizes again before going down. */
	pause.QuadPart = -1000000;			/* 100 ms */
	for (tries = 0; tries < 4 && !a->Tables.Va; ++tries) {
		for (bytes = TABLE_BYTES_MAX; bytes >= TABLE_BYTES_MIN && !MgpTake(&a->Tables, bytes); bytes /= 2)
			;
		if (!a->Tables.Va)
			KeDelayExecutionThread(KernelMode, FALSE, &pause);
	}
	if (!a->Tables.Va || !MgpTake(&a->Kernel, KERNEL_BYTES))
		goto fail;
	a->Aperture = ExAllocatePoolWithTag(NonPagedPoolNx, (APERTURE_BYTES >> PAGE_SHIFT) * sizeof(ULONG), MGP_TAG);
	if (!a->Aperture)
		goto fail;
	RtlZeroMemory(a->Aperture, (APERTURE_BYTES >> PAGE_SHIFT) * sizeof(ULONG));

	/* the kernel leaf table comes first; it is at the end of every directory */
	a->KernelLeaf = (UINT64 *)a->Kernel.Va;
	a->KernelUsed = LEAF_BYTES;
	RtlInitializeBitMap(&a->KernelPages, a->KernelBits, LEAF_ENTRIES);
	RtlClearAllBits(&a->KernelPages);
	RtlSetBit(&a->KernelPages, 0);			/* address 0 of the part stays free, so that 0 means none */
	ExInitializeFastMutex(&a->KernelLock);
	return STATUS_SUCCESS;
fail:
	MgpMemoryStop(a);
	return STATUS_INSUFFICIENT_RESOURCES;
}

VOID MgpMemoryStop(ADAPTER *a)
{
	MgpGive(&a->Tables);
	MgpGive(&a->Kernel);
	if (a->Aperture)
		ExFreePoolWithTag(a->Aperture, MGP_TAG);
	a->Aperture = NULL;
	a->KernelLeaf = NULL;
	a->KernelUsed = 0;
}

/* Pages of the kernel block, zeroed. They are never given back one by one. */
PVOID MgpKernelTake(ADAPTER *a, SIZE_T bytes, UINT64 *pa)
{
	PUCHAR va = NULL;

	bytes = (bytes + PAGE_SIZE - 1) & ~(SIZE_T)(PAGE_SIZE - 1);
	ExAcquireFastMutex(&a->KernelLock);
	if (bytes <= a->Kernel.Bytes - a->KernelUsed) {
		va = a->Kernel.Va + a->KernelUsed;
		*pa = a->Kernel.Pa + a->KernelUsed;
		a->KernelUsed += bytes;
	}
	ExReleaseFastMutex(&a->KernelLock);
	return va;
}

/* Maps physical pages into the kernel part of every address space, for as long as the adapter runs. ../hw knows of every new
 * mapping and flushes before the next submission (gk_submit()). */
UINT64 MgpKernelMap(ADAPTER *a, UINT64 pa, ULONG pages, UINT64 flags)
{
	ULONG at, i;

	if (!a->KernelLeaf || !pages || (pa & (PAGE_SIZE - 1)))
		return 0;
	ExAcquireFastMutex(&a->KernelLock);
	at = RtlFindClearBitsAndSet(&a->KernelPages, pages, 1);
	if (at != 0xffffffff) {
		for (i = 0; i < pages; ++i)
			a->KernelLeaf[at + i] = PTE_ADDRESS(pa + (UINT64)i * PAGE_SIZE) | PTE_VALID | flags;
		_DataSynchronizationBarrier();
	}
	ExReleaseFastMutex(&a->KernelLock);
	return at == 0xffffffff ? 0 : KERNEL_VA + (UINT64)at * PAGE_SIZE;
}

UINT64 MgpKernelReserve(ADAPTER *a, ULONG pages)
{
	ULONG at;

	ExAcquireFastMutex(&a->KernelLock);
	at = RtlFindClearBitsAndSet(&a->KernelPages, pages, 1);
	ExReleaseFastMutex(&a->KernelLock);
	return at == 0xffffffff ? 0 : KERNEL_VA + (UINT64)at * PAGE_SIZE;
}

UINT64 MgpAperturePage(ADAPTER *a, UINT64 page)
{
	return page < APERTURE_BYTES >> PAGE_SHIFT ? (UINT64)a->Aperture[page] << PAGE_SHIFT : 0;
}

/* Puts pages of the aperture segment, which lie anywhere in memory, behind addresses that were reserved. The GPU may still know
 * what was there before; whoever uses them lets it forget (gk_show()). */
BOOLEAN MgpKernelPlace(ADAPTER *a, UINT64 va, UINT64 page, ULONG pages, UINT64 flags)
{
	ULONG at = (ULONG)((va - KERNEL_VA) >> PAGE_SHIFT), i;
	UINT64 pa;

	if (va < KERNEL_VA || at >= LEAF_ENTRIES || pages > LEAF_ENTRIES - at || page >= APERTURE_BYTES >> PAGE_SHIFT)
		return FALSE;
	for (i = 0; i < pages; ++i) {
		pa = MgpAperturePage(a, page + i);
		if (!pa)
			return FALSE;
		a->KernelLeaf[at + i] = PTE_ADDRESS(pa) | PTE_VALID | flags;
	}
	_DataSynchronizationBarrier();
	return TRUE;
}

/* ------------------------------------------------------------------ page tables */

/* The processor's view of page tables that the memory manager keeps in SEG_TABLES. */
UINT64 *MgpTable(ADAPTER *a, UINT64 pa, SIZE_T bytes)
{
	if (!a->Tables.Va || (pa & 7) || pa < a->Tables.Pa || bytes > a->Tables.Bytes ||
	    pa - a->Tables.Pa > a->Tables.Bytes - bytes)
		return NULL;
	return (UINT64 *)(a->Tables.Va + (pa - a->Tables.Pa));
}

static UINT64 PhysicalOf(ADAPTER *a, UINT segment, UINT64 page)
{
	if (segment == 0)				/* system memory */
		return page << PAGE_SHIFT;
	if (segment == SEG_TABLES && page < a->Tables.Bytes >> PAGE_SHIFT)
		return a->Tables.Pa + (page << PAGE_SHIFT);
	if (segment == SEG_APERTURE && page < APERTURE_BYTES >> PAGE_SHIFT && a->Aperture[page])
		return (UINT64)a->Aperture[page] << PAGE_SHIFT;
	return 0;
}

/* What the GPU's page tables say about an address. */
BOOLEAN MgpWalk(ADAPTER *a, UINT64 root, UINT64 va, UINT64 *entry)
{
	UINT64 *dir = MgpTable(a, root, ROOT_BYTES), *leaf, pde;
	ULONG index = (ULONG)(va >> LEAF_SHIFT);

	if (!dir || index >= ROOT_ENTRIES)
		return FALSE;
	pde = dir[index];
	if (!(pde >> 32 & 1))
		return FALSE;
	leaf = index == KERNEL_PDE ? a->KernelLeaf : MgpTable(a, (pde >> 32 & 0xfffffff0ull) << 8, LEAF_BYTES);
	if (!leaf)
		return FALSE;
	*entry = leaf[va >> PAGE_SHIFT & (LEAF_ENTRIES - 1)];
	return (*entry & PTE_VALID) != 0;
}

/* The GPU stores a page in one of 256 ways, its kind. Those with compression need a memory for the compression bits that
 * nobody sets up here, so each is replaced by the same layout without it, as the K1 driver of NVIDIA does
 * (gk20a/kind_gk20a.c, gk20a_init_uncompressed_kind_map). */
static ULONG Kind(UINT64 protection)
{
	ULONG k = (ULONG)(protection >> 32) & 0xff;

	if (k <= 0x10)
		return k ? 0x01 : 0x00;			/* pitch; Z16 */
	if (k <= 0x25)
		return 0x11;				/* S8Z24 */
	if (k <= 0x45)
		return 0x26 + (k - 0x26) % 4;		/* V8Z24, four layouts */
	if (k <= 0x5a)
		return 0x46;				/* Z24S8 */
	if (k < 0x7b)
		return 0x00;				/* Z24V8: the K1 does not have it */
	if (k <= 0x8a)
		return 0x7b;				/* ZF32 */
	if (k <= 0xa6)
		return 0x8b + (k - 0x8b) % 4;		/* X8Z24_X16V8S8, four layouts */
	if (k <= 0xc2)
		return 0xa7 + (k - 0xa7) % 4;		/* ZF32_X16V8S8, four layouts */
	if ((k >= 0xc3 && k <= 0xc8) || (k >= 0xce && k <= 0xd7))
		return 0xc3;				/* ZF32_X24S8 */
	if (k == 0xcc || k == 0xcd || (k >= 0xd8 && k <= 0xfb) || k == 0xfe)
		return 0xfe;				/* colours: generic 16Bx2 */
	return 0x00;
}

static UINT64 Encode(ADAPTER *a, const DXGK_PTE *e, UINT level, UINT64 protection)
{
	UINT64 pa;

	if (!e->Valid)
		return 0;
	pa = PhysicalOf(a, (UINT)e->Segment, level ? e->PageTableAddress : e->PageAddress);
	if (!pa) {
		COUNT(a, N_PAGING_REFUSED);
		return 0;
	}
	if (level)
		return PDE_SMALL(pa);
	return PTE_ADDRESS(pa) | PTE_VALID | PTE_VOLATILE | PTE_KIND(Kind(protection)) |
	       (e->ReadOnly ? PTE_READ_ONLY : 0);
}

static VOID WriteEntries(ADAPTER *a, UINT64 *table, ULONG start, ULONG count, ULONG root, const UINT64 *entry, BOOLEAN repeat)
{
	ULONG i;

	for (i = 0; i < count; ++i)
		table[start + i] = entry[repeat ? 0 : i];
	if (root)				/* the memory manager does not know about our part */
		table[KERNEL_PDE] = PDE_SMALL(a->Kernel.Pa);
	_DataSynchronizationBarrier();
}

/* ------------------------------------------------------------------ the paging operations */

static BOOLEAN Append(DXGKARG_BUILDPAGINGBUFFER *p, const PAGING_RECORD *r, const UINT64 *entries, PUCHAR *start)
{
	ULONG payload = r->Kind == PG_UPDATE ? r->Update.Count * sizeof(UINT64) : 0;

	if (p->DmaSize < r->Bytes || p->DmaBufferPrivateDataSize < sizeof(PAGING_ENTRY))
		return FALSE;
	if (!*start)
		*start = p->pDmaBuffer;
	RtlCopyMemory(p->pDmaBuffer, r, sizeof(*r));
	if (payload)
		RtlCopyMemory((PUCHAR)p->pDmaBuffer + sizeof(*r), entries, payload);
	p->pDmaBuffer = (PUCHAR)p->pDmaBuffer + r->Bytes;
	p->DmaSize -= r->Bytes;
	return TRUE;
}

static NTSTATUS UpdatePageTable(ADAPTER *a, DXGKARG_BUILDPAGINGBUFFER *p, PUCHAR *start)
{
	DXGK_BUILDPAGINGBUFFER_UPDATEPAGETABLE *u = &p->UpdatePageTable;
	BOOLEAN repeat = u->Flags.Repeat != 0;
	UINT entries = u->PageTableLevel ? ROOT_ENTRIES : LEAF_ENTRIES, n, chunk, i, done = p->MultipassOffset;
	UINT64 table, *cpu, buffer[64];
	PAGING_RECORD r;

	if (u->PageTableLevel > 1 || !u->NumPageTableEntries || u->StartIndex >= entries ||
	    u->NumPageTableEntries > entries - u->StartIndex || !u->pPageTableEntries || u->Flags.Use64KBPages)
		return STATUS_INVALID_PARAMETER;

	if (u->UpdateMode == DXGK_PAGETABLEUPDATE_CPU_VIRTUAL) {
		/* The first tables, before anything can be submitted. The pointer is the memory manager's own mapping of our
		 * segment; the same page is written through ours. */
		COUNT(a, N_UPDATE_CPU);
		if (!u->PageTableAddress.CpuVirtual)
			return STATUS_INVALID_PARAMETER;
		table = (UINT64)MmGetPhysicalAddress(u->PageTableAddress.CpuVirtual).QuadPart;
		cpu = MgpTable(a, table, (SIZE_T)entries * sizeof(UINT64));
		if (!cpu)
			return STATUS_INVALID_ADDRESS;
		if (repeat) {
			buffer[0] = Encode(a, u->pPageTableEntries, u->PageTableLevel, u->DriverProtection);
			WriteEntries(a, cpu, u->StartIndex, u->NumPageTableEntries, u->PageTableLevel, buffer, TRUE);
			return STATUS_SUCCESS;
		}
		for (n = 0; n < u->NumPageTableEntries; n += chunk) {
			chunk = min(u->NumPageTableEntries - n, (UINT)RTL_NUMBER_OF(buffer));
			for (i = 0; i < chunk; ++i)
				buffer[i] = Encode(a, u->pPageTableEntries + n + i, u->PageTableLevel, u->DriverProtection);
			WriteEntries(a, cpu, u->StartIndex + n, chunk, u->PageTableLevel, buffer, FALSE);
		}
		return STATUS_SUCCESS;
	}
	if (u->UpdateMode != DXGK_PAGETABLEUPDATE_GPU_PHYSICAL || u->PageTableAddress.GpuPhysical.SegmentId != SEG_TABLES)
		return STATUS_NOT_SUPPORTED;
	COUNT(a, N_UPDATE);
	table = a->Tables.Pa + u->PageTableAddress.GpuPhysical.SegmentOffset;
	if (!MgpTable(a, table, (SIZE_T)entries * sizeof(UINT64)))
		return STATUS_INVALID_ADDRESS;

	/* the entries are encoded into the DMA buffer; what does not fit goes into the next one */
	while (done < u->NumPageTableEntries) {
		n = u->NumPageTableEntries - done;
		if (p->DmaSize < sizeof(r) + sizeof(UINT64) || p->DmaBufferPrivateDataSize < sizeof(PAGING_ENTRY)) {
			p->MultipassOffset = done;
			return STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER;
		}
		n = min(n, (UINT)((p->DmaSize - sizeof(r)) / sizeof(UINT64)));
		r.Kind = PG_UPDATE;
		r.Bytes = sizeof(r) + n * sizeof(UINT64);
		r.Update.Table = table;
		r.Update.Start = u->StartIndex + done;
		r.Update.Count = n;
		r.Update.Root = u->PageTableLevel;
		RtlCopyMemory(p->pDmaBuffer, &r, sizeof(r));
		cpu = (UINT64 *)((PUCHAR)p->pDmaBuffer + sizeof(r));
		for (i = 0; i < n; ++i)
			cpu[i] = Encode(a, u->pPageTableEntries + (repeat ? 0 : done + i), u->PageTableLevel, u->DriverProtection);
		if (!*start)
			*start = p->pDmaBuffer;
		p->pDmaBuffer = (PUCHAR)p->pDmaBuffer + r.Bytes;
		p->DmaSize -= r.Bytes;
		done += n;
	}
	p->MultipassOffset = 0;
	return STATUS_SUCCESS;
}

NTSTATUS APIENTRY MgpBuildPagingBuffer(IN_CONST_HANDLE hAdapter, IN_PDXGKARG_BUILDPAGINGBUFFER p)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	PUCHAR start = NULL;
	PAGING_ENTRY *entry;
	PAGING_RECORD r;
	NTSTATUS status = STATUS_SUCCESS;
	SIZE_T i, at;
	PPFN_NUMBER pfn;

	RtlZeroMemory(&r, sizeof(r));
	switch (p->Operation) {
	case DXGK_OPERATION_MAP_APERTURE_SEGMENT:
		COUNT(a, N_MAP);
		if (p->MapApertureSegment.SegmentId != SEG_APERTURE || p->MapApertureSegment.Flags.CacheCoherent ||
		    p->MapApertureSegment.OffsetInPages > APERTURE_BYTES >> PAGE_SHIFT ||
		    p->MapApertureSegment.NumberOfPages > (APERTURE_BYTES >> PAGE_SHIFT) - p->MapApertureSegment.OffsetInPages)
			return STATUS_INVALID_PARAMETER;
		pfn = MmGetMdlPfnArray(p->MapApertureSegment.pMdl) + p->MapApertureSegment.MdlOffset;
		for (i = 0; i < p->MapApertureSegment.NumberOfPages; ++i)
			a->Aperture[p->MapApertureSegment.OffsetInPages + i] = (ULONG)pfn[i];
		return STATUS_SUCCESS;
	case DXGK_OPERATION_UNMAP_APERTURE_SEGMENT:
		COUNT(a, N_UNMAP);
		at = p->UnmapApertureSegment.OffsetInPages;
		if (p->UnmapApertureSegment.SegmentId != SEG_APERTURE || at > APERTURE_BYTES >> PAGE_SHIFT ||
		    p->UnmapApertureSegment.NumberOfPages > (APERTURE_BYTES >> PAGE_SHIFT) - at)
			return STATUS_INVALID_PARAMETER;
		for (i = 0; i < p->UnmapApertureSegment.NumberOfPages; ++i)
			a->Aperture[at + i] = 0;
		return STATUS_SUCCESS;
	case DXGK_OPERATION_DISCARD_CONTENT:		/* no compression, so there is nothing to forget */
	case DXGK_OPERATION_NOTIFY_RESIDENCY:
		return STATUS_SUCCESS;
	case DXGK_OPERATION_TRANSFER:			/* only at a reset, with nothing to move */
		return p->Transfer.TransferSize ? STATUS_NOT_SUPPORTED : STATUS_SUCCESS;
	case DXGK_OPERATION_UPDATE_PAGE_TABLE:
		status = UpdatePageTable(a, p, &start);
		break;
	case DXGK_OPERATION_FLUSH_TLB:
		COUNT(a, N_FLUSH);
		if (p->FlushTlb.RootPageTableAddress.SegmentId != SEG_TABLES)
			return STATUS_INVALID_PARAMETER;
		r.Kind = PG_FLUSH;
		r.Bytes = sizeof(r);
		r.Flush.Root = a->Tables.Pa + p->FlushTlb.RootPageTableAddress.SegmentOffset;
		break;
	case DXGK_OPERATION_VIRTUAL_FILL:
		COUNT(a, N_FILL);
		r.Kind = PG_FILL;
		r.Bytes = sizeof(r);
		r.Dma.Destination = p->FillVirtual.DestinationVirtualAddress;
		r.Dma.Length = p->FillVirtual.FillSizeInBytes;
		r.Dma.Pattern = p->FillVirtual.FillPattern;
		break;
	case DXGK_OPERATION_VIRTUAL_TRANSFER:
		COUNT(a, N_COPY);
		r.Kind = PG_COPY;
		r.Bytes = sizeof(r);
		r.Dma.Source = p->TransferVirtual.SourceVirtualAddress;
		r.Dma.Destination = p->TransferVirtual.DestinationVirtualAddress;
		r.Dma.Length = p->TransferVirtual.TransferSizeInBytes;
		break;
	default:
		COUNT(a, N_OTHER_OP);
		return STATUS_NOT_SUPPORTED;
	}
	if ((r.Kind == PG_FILL || r.Kind == PG_COPY) &&
	    (!r.Dma.Length || (r.Dma.Length | r.Dma.Destination | r.Dma.Source) & 3 || !p->hSystemContext))
		return STATUS_INVALID_PARAMETER;
	if (r.Kind && !Append(p, &r, NULL, &start))
		return STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER;
	if (start && (NT_SUCCESS(status) || status == STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER)) {
		entry = p->pDmaBufferPrivateData;
		entry->Magic = PAGING_MAGIC;
		entry->Bytes = (ULONG)((PUCHAR)p->pDmaBuffer - start);
		entry->Cpu = start;
		entry->System = p->hSystemContext;
		p->pDmaBufferPrivateData = entry + 1;
		p->DmaBufferPrivateDataSize -= sizeof(*entry);
	}
	return status;
}

/* One page of an address space, mapped for the processor. */
static PUCHAR Page(ADAPTER *a, UINT64 root, UINT64 va, PVOID *map)
{
	PHYSICAL_ADDRESS pa;
	UINT64 entry;

	*map = NULL;
	if (!MgpWalk(a, root, va, &entry))
		return NULL;
	pa.QuadPart = (LONGLONG)((entry & 0xfffffff0ull) << 8);
	*map = MmMapIoSpace(pa, PAGE_SIZE, MmWriteCombined);	/* as the memory manager maps these pages itself */
	return *map ? (PUCHAR)*map + (va & (PAGE_SIZE - 1)) : NULL;
}

/* A fill or a copy without the GPU: when it is off, and in the test engine. */
NTSTATUS MgpCopyByCpu(ADAPTER *a, UINT64 root, const PAGING_RECORD *r)
{
	UINT64 left = r->Dma.Length, to = r->Dma.Destination, from = r->Dma.Source;
	BOOLEAN copy = r->Kind == PG_COPY;
	PVOID mapTo, mapFrom;
	PUCHAR d, s;
	ULONG chunk, i;

	while (left) {
		chunk = PAGE_SIZE - (ULONG)(to & (PAGE_SIZE - 1));
		if (copy)
			chunk = min(chunk, PAGE_SIZE - (ULONG)(from & (PAGE_SIZE - 1)));
		if (chunk > left)
			chunk = (ULONG)left;
		mapFrom = NULL;
		d = Page(a, root, to, &mapTo);
		s = copy ? Page(a, root, from, &mapFrom) : d;
		if (d && s && copy)
			RtlCopyMemory(d, s, chunk);
		else if (d && s)
			for (i = 0; i < chunk; i += 4)
				*(volatile ULONG *)(d + i) = r->Dma.Pattern;
		_DataSynchronizationBarrier();
		if (mapTo)
			MmUnmapIoSpace(mapTo, PAGE_SIZE);
		if (mapFrom)
			MmUnmapIoSpace(mapFrom, PAGE_SIZE);
		if (!d || !s)
			return STATUS_ACCESS_VIOLATION;
		to += chunk;
		from += chunk;
		left -= chunk;
	}
	return STATUS_SUCCESS;
}

/* Carries out the records of one entry, in order. Called by the worker when everything before it has finished. */
NTSTATUS MgpPagingEntry(ADAPTER *a, const PAGING_ENTRY *e, MGP_CONTEXT *system)
{
	const PAGING_RECORD *r;
	ULONG at;
	UINT64 *table;
	NTSTATUS status;

	if (e->Magic != PAGING_MAGIC || !e->Cpu || (e->Bytes & 7))
		return STATUS_INVALID_PARAMETER;
	for (at = 0; at < e->Bytes; at += r->Bytes) {
		r = (const PAGING_RECORD *)((PUCHAR)e->Cpu + at);
		if (e->Bytes - at < sizeof(*r) || r->Bytes < sizeof(*r) || r->Bytes > e->Bytes - at)
			return STATUS_INVALID_PARAMETER;
		switch (r->Kind) {
		case PG_UPDATE:
			table = MgpTable(a, r->Update.Table, (SIZE_T)(r->Update.Root ? ROOT_ENTRIES : LEAF_ENTRIES) * 8);
			if (!table || r->Bytes != sizeof(*r) + r->Update.Count * sizeof(UINT64))
				return STATUS_INVALID_PARAMETER;
			WriteEntries(a, table, r->Update.Start, r->Update.Count, r->Update.Root, (const UINT64 *)(r + 1), FALSE);
			break;
		case PG_FLUSH:
			a->Engine->FlushTlb(a, r->Flush.Root);
			break;
		case PG_FILL:
		case PG_COPY:
			if (!system || !system->Root)
				return STATUS_INVALID_DEVICE_STATE;
			status = a->Engine->Copy(a, system, r);
			if (!NT_SUCCESS(status) && !MgpHurry(a)) {
				COUNT(a, N_BY_CPU);
				status = MgpCopyByCpu(a, system->Root, r);
			}
			if (!NT_SUCCESS(status))
				return status;
			break;
		default:
			return STATUS_INVALID_PARAMETER;
		}
	}
	return STATUS_SUCCESS;
}

/* ------------------------------------------------------------------ the segments */

NTSTATUS MgpQuerySegments(ADAPTER *a, const DXGKARG_QUERYADAPTERINFO *q)
{
	const DXGK_QUERYSEGMENTIN4 *in = q->pInputData;
	DXGK_QUERYSEGMENTOUT4 *out = q->pOutputData;
	DXGK_SEGMENTDESCRIPTOR4 d;

	if (!in || q->InputDataSize < sizeof(*in) || !out || q->OutputDataSize < sizeof(*out) || in->PhysicalAdapterIndex)
		return STATUS_INVALID_PARAMETER;
	COUNT(a, N_SEGMENTS);
	if (!out->NbSegment) {				/* first call: only the number */
		out->NbSegment = 2;
		return STATUS_SUCCESS;
	}
	if (out->NbSegment != 2 || !out->pSegmentDescriptor || out->SegmentDescriptorStride < sizeof(d))
		return STATUS_INVALID_PARAMETER;
	RtlZeroMemory(&d, sizeof(d));
	d.Flags.CpuVisible = 1;
	d.Flags.PopulatedFromSystemMemory = 1;
	d.Flags.LocalBudgetGroup = 1;
	d.BaseAddress.QuadPart = (LONGLONG)a->Tables.Pa;
	d.CpuTranslatedAddress.QuadPart = (LONGLONG)a->Tables.Pa;
	d.Size = a->Tables.Bytes;
	d.CommitLimit = a->Tables.Bytes;
	RtlCopyMemory(out->pSegmentDescriptor, &d, sizeof(d));
	RtlZeroMemory(&d, sizeof(d));
	d.Flags.Aperture = 1;
	d.Size = APERTURE_BYTES;
	d.CommitLimit = APERTURE_BYTES;
	RtlCopyMemory(out->pSegmentDescriptor + out->SegmentDescriptorStride, &d, sizeof(d));
	out->PagingBufferSegmentId = SEG_APERTURE;
	out->PagingBufferSize = DMA_BYTES;
	out->PagingBufferPrivateDataSize = DMA_PRIVATE;
	return STATUS_SUCCESS;
}

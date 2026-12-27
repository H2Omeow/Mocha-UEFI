/* Pictures for windows.
 *
 * A program draws into a picture of its own and calls Present. Which memory the window has at that moment, and which part of
 * it can be seen, only the graphics kernel knows, so it is the kernel driver that copies (Microsoft, "DxgkDdiPresent"). The
 * window's memory is a surface that belongs to another adapter, the one that puts the desktop together: lines of 128 bytes,
 * never in a processor's cache. Our picture usually lies in the GPU's own blocks; mochaum.dll says how when it makes it.
 *
 * Nothing is written into the DMA buffer but a few empty words. What is to be done stands in its private data, which
 * programs cannot see, and the worker lets the 2D engine do it with commands from the driver's own memory, as it does with
 * the memory manager's copies: the DMA buffer may be in a processor's cache, where the GPU does not see it. */
#include "present.h"

#define EMPTY	16					/* bytes that are taken of the DMA buffer */

static ULONG Pixels(ULONG format)
{
	switch (format) {
	case D3DDDIFMT_A8R8G8B8:
		return GK_BGRA8;
	case D3DDDIFMT_X8R8G8B8:
		return GK_BGRX8;
	case D3DDDIFMT_A8B8G8R8:
		return GK_RGBA8;
	case D3DDDIFMT_X8B8G8R8:
		return GK_RGBX8;
	case D3DDDIFMT_A2B10G10R10:
		return GK_RGB10A2;
	case D3DDDIFMT_A2R10G10B10:
		return GK_BGR10A2;
	case D3DDDIFMT_A16B16G16R16F:
		return GK_RGBA16F;
	case D3DDDIFMT_R5G6B5:
		return GK_B5G6R5;
	default:
		return 0;
	}
}

static BOOLEAN Surface(const DXGK_PRESENTALLOCATIONINFO *i, struct gk_surface *s)
{
	const OPENED *o = i->hDeviceSpecificAllocation;
	const MOCHA_GPU_ALLOCATION *info;
	UINT64 bytes;

	if (!o || !o->Allocation)
		return FALSE;
	info = &o->Allocation->Info;
	s->va = i->AllocationVirtualAddress;
	s->width = info->width;
	s->height = info->height;
	s->format = Pixels(info->format);
	s->pitch = info->layout ? 0 : info->pitch;
	s->blocks = info->layout & 0xfff;
	if (!info->layout && !info->pitch)
		return FALSE;				/* a program that does not say how it is stored: mochaum.dll 1 to 3 */
	bytes = gk_surface_bytes(s);
	return bytes && bytes <= o->Allocation->Bytes;
}

static NTSTATUS Refuse(ADAPTER *a, NTSTATUS status)
{
	COUNT(a, N_PRESENT_REFUSED);
	return status;
}

NTSTATUS APIENTRY MgpPresent(IN_CONST_HANDLE hContext, INOUT_PDXGKARG_PRESENT p)
{
	ADAPTER *a = ((MGP_CONTEXT *)hContext)->Adapter;
	PRESENT_JOB *j = p->pDmaBufferPrivateData;
	const RECT *parts = p->pDstSubRects;
	ULONG count = p->SubRectCnt, first = p->MultipassOffset, room;

	COUNT(a, N_PRESENT);
	if (!a->Info.graphics_ready || a->Dead)
		return Refuse(a, STATUS_NOT_SUPPORTED);
	/* this adapter has no screen to turn to another picture, and it did not offer the rest */
	if (p->Flags.Value != 1 && p->Flags.Value != 2)
		return Refuse(a, STATUS_NOT_SUPPORTED);
	/* The rectangles come from the graphics kernel, from its own memory. Should they ever not, all is copied: they only say
	 * what need not be. */
	if (!count || !parts || (ULONG_PTR)parts < (ULONG_PTR)MmSystemRangeStart) {
		parts = &p->DstRect;
		count = 1;
	}
	if (first >= count)
		return Refuse(a, STATUS_INVALID_PARAMETER);
	if (!j || p->DmaBufferPrivateDataSize < PRESENT_BYTES(1) || p->DmaSize < EMPTY)
		return STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER;

	RtlZeroMemory(j, PRESENT_BYTES(0));
	j->Blit.fill = p->Flags.ColorFill;
	j->Blit.color = p->Color;
	if (!Surface(&p->pAllocationInfo[DXGK_PRESENT_DESTINATION_INDEX], &j->Blit.to) ||
	    (!j->Blit.fill && !Surface(&p->pAllocationInfo[DXGK_PRESENT_SOURCE_INDEX], &j->Blit.from)))
		return Refuse(a, STATUS_NOT_SUPPORTED);
	RtlCopyMemory(&j->Blit.dst, &p->DstRect, sizeof(RECT));
	if (!j->Blit.fill)
		RtlCopyMemory(&j->Blit.src, &p->SrcRect, sizeof(RECT));
	if (!gk_blit_ok(&j->Blit))
		return Refuse(a, STATUS_INVALID_PARAMETER);

	room = (p->DmaBufferPrivateDataSize - PRESENT_BYTES(0)) / sizeof(RECT);
	j->Count = min(room, count - first);
	RtlCopyMemory(j->Part, parts + first, j->Count * sizeof(RECT));
	j->Buffer = p->DmaBufferGpuVirtualAddress;
	j->Magic = PRESENT_MAGIC;
	RtlZeroMemory(p->pDmaBuffer, EMPTY);
	p->pDmaBuffer = (PUCHAR)p->pDmaBuffer + EMPTY;
	p->pDmaBufferPrivateData = (PUCHAR)j + PRESENT_BYTES(j->Count);
	if (first + j->Count < count) {			/* submitted as it is, and then we are asked for the rest */
		p->MultipassOffset = first + j->Count;
		return STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER;
	}
	return STATUS_SUCCESS;
}

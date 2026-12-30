/* Pictures for windows.
 *
 * A program draws into a picture of its own and calls Present. Which memory the window has at that moment, and which part of
 * it can be seen, only the graphics kernel knows, so it is the kernel driver that copies (Microsoft, "DxgkDdiPresent"). The
 * window's memory is a surface that belongs to another adapter, the one that puts the desktop together: lines of 128 bytes,
 * never in a processor's cache. Our picture usually lies in the GPU's own blocks; mochaum.dll says how when it makes it.
 *
 * Nothing is written into the DMA buffer but a few empty words. What is to be done stands in its private data, which
 * programs cannot see, and the worker lets the 2D engine do it with commands from the driver's own memory, as it does with
 * the memory manager's copies: the DMA buffer may be in a processor's cache, where the GPU does not see it.
 *
 * With the screen (screen.c) the target may also be the picture that the panel shows; then it is shown again. If the tablet is
 * held sideways, the desktop program and most others draw their pictures turned, and nothing is to be done. For the rest
 * Windows sets a flag, and the picture is turned while it is copied (Microsoft, "Supporting Rotation in a Display Miniport
 * Driver"). */
#include "screen.h"

#define EMPTY	16					/* bytes that are taken of the DMA buffer */
#define ROTATE	0x80u					/* DXGK_PRESENTFLAGS.Rotate */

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

/* How an allocation is stored, for the 2D engine. */
BOOLEAN MgpSurface(const MOCHA_GPU_ALLOCATION *info, UINT64 va, struct gk_surface *s)
{
	UINT64 bytes;

	s->va = va;
	s->width = info->width;
	s->height = info->height;
	s->format = Pixels(info->format);
	s->pitch = info->layout ? 0 : info->pitch;
	s->blocks = info->layout & 0xfff;
	if (!info->layout && !info->pitch)
		return FALSE;				/* a program that does not say how it is stored: mochaum.dll 1 to 3 */
	bytes = gk_surface_bytes(s);
	return bytes && bytes <= info->bytes;
}

static BOOLEAN Surface(const DXGK_PRESENTALLOCATIONINFO *i, struct gk_surface *s)
{
	const OPENED *o = i->hDeviceSpecificAllocation;

	return o && o->Allocation && MgpSurface(&o->Allocation->Info, i->AllocationVirtualAddress, s);
}

/* From the desktop, as the user sees it, to the panel, which is w wide and h high: a quarter to the left for each turn. */
static struct gk_rect OnPanel(const struct gk_rect *r, ULONG turn, LONG w, LONG h)
{
	switch (turn) {
	case 1:
		return (struct gk_rect){ r->top, h - r->right, r->bottom, h - r->left };
	case 2:
		return (struct gk_rect){ w - r->right, h - r->bottom, w - r->left, h - r->top };
	case 3:
		return (struct gk_rect){ w - r->bottom, r->left, w - r->top, r->right };
	default:
		return *r;
	}
}

/* Do the rectangles of a turned copy already say where the pixels go on the panel? Microsoft does not say whose coordinates
 * they are. If the picture keeps its size, the size tells it; otherwise they are the desktop's, unless they do not fit there.
 * Upside down there is nothing to see it by. */
static BOOLEAN Placed(const struct gk_blit *b, ULONG turn)
{
	const LONG w = b->dst.right - b->dst.left, h = b->dst.bottom - b->dst.top;
	const LONG sw = b->src.right - b->src.left, sh = b->src.bottom - b->src.top;

	if (!(turn & 1))
		return FALSE;
	if (!b->fill && w != h && ((w == sw && h == sh) || (w == sh && h == sw)))
		return w == sh;
	return (b->dst.right > (LONG)b->to.height || b->dst.bottom > (LONG)b->to.width) &&
	       b->dst.right <= (LONG)b->to.width && b->dst.bottom <= (LONG)b->to.height;
}

/* Windows tells nobody why a picture did not come, and the desktop program begins all over again: so it is written down. */
static NTSTATUS Refuse(ADAPTER *a, const DXGKARG_PRESENT *p, NTSTATUS status)
{
	COUNT(a, N_PRESENT_REFUSED);
	MgpNote(H_REFUSED, p->Flags.Value, (ULONG)status);
	if (a->Screen) {
		++a->Screen->Record.refused;
		a->Screen->Record.refused_flags = p->Flags.Value;
		a->Screen->Record.refused_status = (unsigned)status;
		a->Screen->Record.refused_size = p->pDmaBuffer ? p->DmaSize : 0;
	}
	return status;
}

NTSTATUS APIENTRY MgpPresent(IN_CONST_HANDLE hContext, INOUT_PDXGKARG_PRESENT p)
{
	ADAPTER *a = ((MGP_CONTEXT *)hContext)->Adapter;
	PRESENT_JOB *j = p->pDmaBufferPrivateData;
	const RECT *parts = p->pDstSubRects;
	const OPENED *opened;
	ULONG count = p->SubRectCnt, first = p->MultipassOffset, room, turn = 0, i;
	BOOLEAN placed = TRUE;

	COUNT(a, N_PRESENT);
	/* The screen turns to another picture. The display controller is told that, not the GPU (MgpSourceAddress(), later): there is
	 * nothing to do here, and Windows knows it. It gives no buffer to a driver that says FlipOnVSyncMmIo, so none may be asked for.
	 * Should there be one, it stays empty and comes to its end. That works without the GPU, too. */
	if (a->Screen && p->Flags.Flip) {
		COUNT(a, N_FLIP);
		++a->Screen->Record.flips;
		opened = p->pAllocationInfo ? p->pAllocationInfo[DXGK_PRESENT_SOURCE_INDEX].hDeviceSpecificAllocation : NULL;
		MgpNote(H_FLIP, p->Flags.Value, opened ? LOW(opened->Allocation) : 0);
		MgpScreenHanded(a, opened);
		if (!p->pDmaBuffer) {
			++a->Screen->Record.flips_bare;
			return STATUS_SUCCESS;
		}
		if (p->DmaSize < EMPTY)
			return Refuse(a, p, STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER);
		if (j && p->DmaBufferPrivateDataSize >= sizeof(j->Magic))
			j->Magic = 0;
		RtlZeroMemory(p->pDmaBuffer, EMPTY);
		p->pDmaBuffer = (PUCHAR)p->pDmaBuffer + EMPTY;
		return STATUS_SUCCESS;
	}
	if (!a->Info.graphics_ready || a->Dead)
		return Refuse(a, p, STATUS_NOT_SUPPORTED);
	if (a->Screen && p->Flags.Rotate)
		turn = a->Screen->Turn;
	/* it did not offer the rest */
	if ((p->Flags.Value & ~(a->Screen ? ROTATE : 0)) != 1 && (p->Flags.Value & ~(a->Screen ? ROTATE : 0)) != 2)
		return Refuse(a, p, STATUS_NOT_SUPPORTED);
	/* The rectangles come from the graphics kernel, from its own memory. Should they ever not, all is copied: they only say
	 * what need not be. */
	if (!count || !parts || (ULONG_PTR)parts < (ULONG_PTR)MmSystemRangeStart) {
		parts = &p->DstRect;
		count = 1;
	}
	if (first >= count)
		return Refuse(a, p, STATUS_INVALID_PARAMETER);
	if (!j || !p->pDmaBuffer || p->DmaBufferPrivateDataSize < PRESENT_BYTES(1) || p->DmaSize < EMPTY)
		return Refuse(a, p, STATUS_GRAPHICS_INSUFFICIENT_DMA_BUFFER);

	RtlZeroMemory(j, PRESENT_BYTES(0));
	j->Blit.fill = p->Flags.ColorFill;
	j->Blit.color = p->Color;
	if (!Surface(&p->pAllocationInfo[DXGK_PRESENT_DESTINATION_INDEX], &j->Blit.to) ||
	    (!j->Blit.fill && !Surface(&p->pAllocationInfo[DXGK_PRESENT_SOURCE_INDEX], &j->Blit.from)))
		return Refuse(a, p, STATUS_NOT_SUPPORTED);
	RtlCopyMemory(&j->Blit.dst, &p->DstRect, sizeof(RECT));
	if (!j->Blit.fill)
		RtlCopyMemory(&j->Blit.src, &p->SrcRect, sizeof(RECT));
	if (turn) {
		placed = Placed(&j->Blit, turn);
		if (!placed)
			j->Blit.dst = OnPanel(&j->Blit.dst, turn, (LONG)j->Blit.to.width, (LONG)j->Blit.to.height);
		if (!first)
			++*(placed ? &a->Screen->Record.turned_placed : &a->Screen->Record.turned);
	}
	if (!gk_blit_ok(&j->Blit))
		return Refuse(a, p, STATUS_INVALID_PARAMETER);

	room = (p->DmaBufferPrivateDataSize - PRESENT_BYTES(0)) / sizeof(RECT);
	j->Count = min(room, count - first);
	RtlCopyMemory(j->Part, parts + first, j->Count * sizeof(RECT));
	for (i = 0; i < j->Count && !placed; ++i)
		j->Part[i] = OnPanel(&j->Part[i], turn, (LONG)j->Blit.to.width, (LONG)j->Blit.to.height);
	j->Turn = j->Blit.fill ? 0 : turn;		/* one color looks the same from all sides */
	j->Buffer = p->DmaBufferGpuVirtualAddress;
	j->Target = ((const OPENED *)p->pAllocationInfo[DXGK_PRESENT_DESTINATION_INDEX].hDeviceSpecificAllocation)->Allocation;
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

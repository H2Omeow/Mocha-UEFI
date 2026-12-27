/* The picture gets to the screen: Windows hands over an image in ordinary memory and the parts of it that have changed, and the
 * processor copies them into the frame buffer, turned if the tablet is held sideways. That is what Microsoft's driver does, too;
 * a smaller size means that there is less to copy, and less for Windows to draw. */
#include "mdm.h"

static ULONG Microseconds(LONGLONG since)
{
	LARGE_INTEGER frequency, now = KeQueryPerformanceCounter(&frequency);

	return (ULONG)((now.QuadPart - since) * 1000000 / frequency.QuadPart);
}

static BOOLEAN Sideways(ULONG rotation)
{
	return rotation == D3DKMDT_VPPR_ROTATE90 || rotation == D3DKMDT_VPPR_ROTATE270;
}

/* A piece of the source, at most TILE_W wide and TILE_H high, lies in the tile. Each of its rows or columns becomes one run
 * in the frame buffer, written from left to right.
 *	ROTATE90	x runs from the last line upwards, y from left to right
 *	ROTATE180	both backwards
 *	ROTATE270	x runs from the first line downwards, y from right to left */
static VOID PutTile(SCREEN *s, LONG w, LONG h, LONG x, LONG y, LONG n, LONG m, ULONG rotation)
{
	PULONG tile = s->Tile, run = tile + TILE_W * TILE_H;
	LONG i, j;

	if (rotation == D3DKMDT_VPPR_ROTATE180) {
		for (j = 0; j < m; ++j) {
			for (i = 0; i < n; ++i)
				run[i] = tile[j * TILE_W + n - 1 - i];
			MdmCopyRows(s->Frame + (h - 1 - y - j) * PITCH + (w - x - n) * 4, 0, run, 0, n * 4, 1);
		}
		return;
	}
	for (i = 0; i < n; ++i) {
		if (rotation == D3DKMDT_VPPR_ROTATE90) {
			for (j = 0; j < m; ++j)
				run[j] = tile[j * TILE_W + i];
			MdmCopyRows(s->Frame + (h - 1 - x - i) * PITCH + y * 4, 0, run, 0, m * 4, 1);
		} else {
			for (j = 0; j < m; ++j)
				run[j] = tile[(m - 1 - j) * TILE_W + i];
			MdmCopyRows(s->Frame + (x + i) * PITCH + (w - y - m) * 4, 0, run, 0, m * 4, 1);
		}
	}
}

/* One rectangle, in coordinates of the source image. That image is as large as the mode; if it still has to be turned by a
 * quarter, width and height are exchanged. Returns 1 if the source could not be read. */
static ULONG Draw(SCREEN *s, const UCHAR *source, LONG pitch, const RECT *wanted, ULONG rotation)
{
	const LONG w = MdmModes[s->Mode].W, h = MdmModes[s->Mode].H;
	const LONG sw = Sideways(rotation) ? h : w, sh = Sideways(rotation) ? w : h;
	const LONG left = Clip(wanted->left, 0, sw), right = Clip(wanted->right, 0, sw);
	const LONG top = Clip(wanted->top, 0, sh), bottom = Clip(wanted->bottom, 0, sh);
	LONG x, y, n, m;

	if (left >= right || top >= bottom)
		return 0;
	if (rotation == D3DKMDT_VPPR_IDENTITY)
		return MdmCopyRows(s->Frame + top * PITCH + left * 4, PITCH, source + top * pitch + left * 4, pitch,
				   (right - left) * 4, bottom - top);
	for (y = top; y < bottom; y += m) {
		m = min(TILE_H - y % TILE_H, bottom - y);
		for (x = left; x < right; x += n) {
			n = min(TILE_W - x % TILE_W, right - x);
			if (MdmCopyRows(s->Tile, TILE_W * 4, source + y * pitch + x * 4, pitch, n * 4, m))
				return 1;
			PutTile(s, w, h, x, y, n, m, rotation);
		}
	}
	return 0;
}

NTSTATUS APIENTRY MdmPresent(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_PRESENT_DISPLAYONLY p)
{
	SCREEN *s = context;
	const LONGLONG begun = KeQueryPerformanceCounter(NULL).QuadPart;
	const RECT everything = { 0, 0, PANEL_H, PANEL_H };	/* Draw cuts it to size */
	ULONG i, faults = 0, rotation, time;

	if (p->VidPnSourceId || p->BytesPerPixel != 4 || !p->pSource)
		return STATUS_INVALID_PARAMETER;
	KeAcquireGuardedMutex(&s->Lock);
	if (!s->Active || !s->Visible || s->Asleep) {
		InterlockedIncrement(&s->Counts[N_INVISIBLE]);
		KeReleaseGuardedMutex(&s->Lock);
		return STATUS_SUCCESS;
	}
	rotation = p->Flags.Rotate ? s->Rotation : D3DKMDT_VPPR_IDENTITY;
	if (p->Pitch < (LONG)(Sideways(rotation) ? MdmModes[s->Mode].H : MdmModes[s->Mode].W) * 4) {
		KeReleaseGuardedMutex(&s->Lock);
		return STATUS_INVALID_PARAMETER;
	}
	if (s->Whole) {
		faults = Draw(s, p->pSource, p->Pitch, &everything, rotation);
		InterlockedIncrement(&s->Counts[N_WHOLE]);
	} else {
		/* What was moved is in the image at its new place already. */
		for (i = 0; i < p->NumMoves && !faults; ++i)
			faults = Draw(s, p->pSource, p->Pitch, &p->pMoves[i].DestRect, rotation);
		for (i = 0; i < p->NumDirtyRects && !faults; ++i)
			faults = Draw(s, p->pSource, p->Pitch, &p->pDirtyRect[i], rotation);
		InterlockedExchangeAdd(&s->Counts[N_RECTS], p->NumMoves + p->NumDirtyRects);
	}
	s->Whole = faults != 0;				/* a picture that broke off is made up for with the next one */
	time = Microseconds(begun);
	s->LastPresent = time;
	if ((LONG)time > s->LongestPresent)
		s->LongestPresent = time;
	InterlockedIncrement(&s->Counts[N_PRESENTS]);
	if (faults)
		InterlockedIncrement(&s->Counts[N_FAULTS]);
	KeReleaseGuardedMutex(&s->Lock);
	return STATUS_SUCCESS;
}

VOID MdmBlack(SCREEN *s)
{
	if (s->Frame)
		RtlZeroMemory(s->Frame, SCREEN_BYTES);
}

/* ------------------------------------------------------------------ the blue screen
 * Windows has stopped; no locks, no waiting for threads. It gets the panel's own size, because whatever has gone wrong may have
 * to do with the enlarging. */

NTSTATUS APIENTRY MdmCrashEnable(PVOID context, D3DDDI_VIDEO_PRESENT_TARGET_ID target, PDXGKARG_SYSTEM_DISPLAY_ENABLE_FLAGS flags,
				 UINT *width, UINT *height, D3DDDIFORMAT *format)
{
	SCREEN *s = context;

	if (!s->Frame)
		return STATUS_UNSUCCESSFUL;
	MdmPanelSwitch(0, FALSE);
	s->Mode = 0;
	MdmBlack(s);
	*width = Sideways(s->Rotation) ? PANEL_H : PANEL_W;
	*height = Sideways(s->Rotation) ? PANEL_W : PANEL_H;
	*format = D3DDDIFMT_X8R8G8B8;
	return STATUS_SUCCESS;
}

VOID APIENTRY MdmCrashWrite(PVOID context, PVOID source, UINT width, UINT height, UINT stride, UINT left, UINT top)
{
	SCREEN *s = context;
	const ULONG sw = Sideways(s->Rotation) ? PANEL_H : PANEL_W, sh = Sideways(s->Rotation) ? PANEL_W : PANEL_H;
	ULONG x, y, column, line;
	const ULONG *row;

	for (y = 0; y < height && top + y < sh; ++y) {
		row = (const ULONG *)((const UCHAR *)source + y * stride);
		for (x = 0; x < width && left + x < sw; ++x) {
			switch (s->Rotation) {
			case D3DKMDT_VPPR_ROTATE90:
				line = PANEL_H - 1 - left - x;
				column = top + y;
				break;
			case D3DKMDT_VPPR_ROTATE180:
				line = PANEL_H - 1 - top - y;
				column = PANEL_W - 1 - left - x;
				break;
			case D3DKMDT_VPPR_ROTATE270:
				line = left + x;
				column = PANEL_W - 1 - top - y;
				break;
			default:
				line = top + y;
				column = left + x;
				break;
			}
			*(volatile ULONG *)(s->Frame + line * PITCH + column * 4) = row[x];
		}
	}
	InterlockedIncrement(&s->Counts[N_CRASH_WRITES]);
}

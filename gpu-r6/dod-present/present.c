/* Offline DOD callback for captured ordinary BGRX pixel arrays; no device entry. */
#include <ntddk.h>
#include <dispmprt.h>

#if DXGKDDI_INTERFACE_VERSION != DXGKDDI_INTERFACE_VERSION_WIN8
#error Expected the public WDDM 1.2 DOD table.
#endif
#define W 1536u
#define H 2048u
#define RECT_MAX 256u
#define PITCH_MAX 65536u
#define TAG 0x4d435031u

/* The owner supplies stable, already accessible, synchronized kernel arrays.
 * No allocation, mapping, user pointer capture, or physical address discovery. */
typedef struct {
    ULONG Tag, Width, Height;
    ULONG *Shadow;
    ULONG ShadowPitch, ShadowBytes;
    const ULONG *CapturedSource;
    ULONG SourceBytes;
} CAPTURE;
C_ASSERT(sizeof(CAPTURE) == 32);
C_ASSERT(sizeof(DXGKARG_PRESENT_DISPLAYONLY) == 40);
C_ASSERT(sizeof(D3DKMT_MOVE_RECT) == 24 && sizeof(RECT) == 16);
C_ASSERT(sizeof(KMDDOD_INITIALIZATION_DATA) == 164);
C_ASSERT(__builtin_offsetof(KMDDOD_INITIALIZATION_DATA, DxgkDdiPresentDisplayOnly) == 128);

static int span(const void *p, ULONG n)
{
    ULONG_PTR base = (ULONG_PTR)p;
    return base && !(base & 3u) && n && n - 1u <= MAXULONG - base;
}
static int overlaps(const void *p, ULONG n, const void *q, ULONG m)
{
    ULONG_PTR a = (ULONG_PTR)p, b = (ULONG_PTR)q;
    return n && m && (a <= b ? b-a < n : a-b < m);
}
static int plane(const void *p, ULONG pitch, ULONG n)
{
    return pitch >= W*4 && pitch <= PITCH_MAX && !(pitch & 3u) &&
           n >= (H-1)*pitch + W*4 && span(p, n);
}
static ULONG area(const RECT *r)
{
    if (r->left < 0 || r->top < 0 || r->right > (LONG)W || r->bottom > (LONG)H ||
        r->left >= r->right || r->top >= r->bottom) return 0;
    return (ULONG)(r->right-r->left) * (ULONG)(r->bottom-r->top);
}
static void move_rect(ULONG *dst, ULONG stride, const D3DKMT_MOVE_RECT *m)
{
    const RECT *r = &m->DestRect;
    ULONG w = (ULONG)(r->right-r->left), h = (ULONG)(r->bottom-r->top);
    for (ULONG i = 0; i < h; ++i) {
        ULONG y = r->top > m->SourcePoint.y ? h-1-i : i;
        ULONG *s = dst + ((ULONG)m->SourcePoint.y+y)*stride + m->SourcePoint.x;
        ULONG *d = dst + ((ULONG)r->top+y)*stride + r->left;
        if (r->top == m->SourcePoint.y && r->left > m->SourcePoint.x) {
            for (ULONG x = w; x; --x) d[x-1] = s[x-1];
        } else {
            for (ULONG x = 0; x < w; ++x) d[x] = s[x];
        }
    }
}

static DXGKDDI_PRESENTDISPLAYONLY MochaPresent;
static NTSTATUS APIENTRY MochaPresent(IN_CONST_HANDLE adapter, IN_CONST_PDXGKARG_PRESENT_DISPLAYONLY a)
{
    const CAPTURE *c = (const CAPTURE *)adapter;
    if (!span(c, sizeof(*c)) || !span(a, sizeof(*a))) return STATUS_INVALID_PARAMETER;
    if (c->Tag != TAG || c->Width != W || c->Height != H || a->VidPnSourceId != 0 ||
        a->BytesPerPixel != 4 || a->Flags.Value != 0 || a->pfnPresentDisplayOnlyProgress)
        return STATUS_NOT_SUPPORTED;
    if (!plane(c->Shadow,c->ShadowPitch,c->ShadowBytes) ||
        a->NumMoves > RECT_MAX || a->NumDirtyRects > RECT_MAX-a->NumMoves) return STATUS_INVALID_PARAMETER;
    ULONG mb = a->NumMoves*sizeof(*a->pMoves), db = a->NumDirtyRects*sizeof(*a->pDirtyRect);
    if ((mb && !span(a->pMoves,mb)) || (db && !span(a->pDirtyRect,db)) ||
        overlaps(c->Shadow,c->ShadowBytes,c,sizeof(*c)) || overlaps(c->Shadow,c->ShadowBytes,a,sizeof(*a)) ||
        overlaps(c->Shadow,c->ShadowBytes,a->pMoves,mb) || overlaps(c->Shadow,c->ShadowBytes,a->pDirtyRect,db))
        return STATUS_INVALID_PARAMETER;
    if (db && (a->pSource != c->CapturedSource || !plane(a->pSource,(ULONG)a->Pitch,c->SourceBytes) ||
        overlaps(c->Shadow,c->ShadowBytes,a->pSource,c->SourceBytes))) return STATUS_INVALID_PARAMETER;
    /* Bound total work as well as list lengths. No shadow writes until every
     * operation has a valid source, destination and budget. */
    ULONG budget = 4u*W*H;
    for (ULONG i = 0; i < a->NumMoves; ++i) {
        const D3DKMT_MOVE_RECT *m = a->pMoves+i;
        const RECT *r = &m->DestRect;
        ULONG pixels = area(r);
        if (!pixels || m->SourcePoint.x < 0 || m->SourcePoint.y < 0 ||
            (ULONG)m->SourcePoint.x > W-(ULONG)(r->right-r->left) ||
            (ULONG)m->SourcePoint.y > H-(ULONG)(r->bottom-r->top)) return STATUS_INVALID_PARAMETER;
        if (pixels > budget) return STATUS_NOT_SUPPORTED;
        budget -= pixels;
    }
    for (ULONG i = 0; i < a->NumDirtyRects; ++i) {
        ULONG pixels = area(a->pDirtyRect+i);
        if (!pixels) return STATUS_INVALID_PARAMETER;
        if (pixels > budget) return STATUS_NOT_SUPPORTED;
        budget -= pixels;
    }
    ULONG stride = c->ShadowPitch/4;
    for (ULONG i = 0; i < a->NumMoves; ++i) move_rect(c->Shadow,stride,a->pMoves+i);
    for (ULONG i = 0; i < a->NumDirtyRects; ++i) {
        const RECT *r = a->pDirtyRect+i;
        for (LONG y = r->top; y < r->bottom; ++y) {
            ULONG *d = c->Shadow + (ULONG)y*stride;
            const ULONG *s = c->CapturedSource + (ULONG)y*((ULONG)a->Pitch/4);
            for (LONG x = r->left; x < r->right; ++x) d[x] = s[x];
        }
    }
    return STATUS_SUCCESS;
}

/* Test callers dispatch through the actual compiler-laid-out DDI slot.
 * Incomplete by design: no DriverEntry or OS registration. */
__declspec(dllexport) const KMDDOD_INITIALIZATION_DATA MochaPresentTable = {
    .Version = DXGKDDI_INTERFACE_VERSION,
    .DxgkDdiPresentDisplayOnly = MochaPresent,
};

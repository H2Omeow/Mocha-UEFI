#include "span.h"

int MochaGpuDescribeSubmitSpan(const MOCHA_SUBMIT_SCOPE *scope,
    const DXGKARG_SUBMITCOMMAND *p, const MOCHA_SUBMIT_MAPPING *m,
    struct mocha_gp_span *out)
{
    const ULONGLONG limit = (ULONGLONG)1 << 34;
    ULONGLONG base, va;
    UINT bytes, start, end, words;

    if (!scope || !p || !m || !out)
        return MOCHA_SLICE_ARGUMENT;
    if (p->Flags.Value || p->DmaBufferVirtualAddress)
        return MOCHA_SLICE_PACKET;
    if (!scope->Adapter || !scope->Context || !scope->Lease ||
        p->hContext != scope->Context || m->Owner.Adapter != scope->Adapter ||
        m->Owner.Context != scope->Context || m->Owner.Lease != scope->Lease)
        return MOCHA_SLICE_OWNER;

    bytes = p->DmaBufferSize;
    if (!bytes || p->DmaBufferSegmentId != m->SegmentId ||
        bytes != m->BufferBytes ||
        p->DmaBufferPhysicalAddress.QuadPart != m->PhysicalBase.QuadPart ||
        m->PhysicalBase.QuadPart < 0 ||
        (ULONGLONG)m->PhysicalBase.QuadPart > (ULONGLONG)MAXLONGLONG - (bytes - 1u))
        return MOCHA_SLICE_BACKING;

    /* The physical address is an identity check, never an address conversion. */
    base = m->ChannelBase;
    start = p->DmaBufferSubmissionStartOffset;
    end = p->DmaBufferSubmissionEndOffset;
    if (base < 0x08000000u || base >= limit || (base & 3u) ||
        bytes > limit - base || start >= end || end > bytes || ((start | end) & 3u))
        return MOCHA_SLICE_RANGE;
    words = (end - start) >> 2;
    if (words > 0xffffu)
        return MOCHA_SLICE_RANGE;

    va = base + start;
    out->va_lo = (UINT)va;
    out->va_hi = (UINT)(va >> 32);
    out->words = words;
    return MOCHA_SLICE_OK;
}

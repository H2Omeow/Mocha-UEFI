#include "lifetime.h"

enum book_phase { CLOSED, OPEN, CLOSING };
enum ref_state { FREE, PRIVATE, EXPOSED };

static int same_key(const struct mocha_gpu_book *b, const struct mocha_gpu_key *k)
{
    const MOCHA_SUBMIT_SCOPE *o = &b->Binding.Map.Owner;
    return k->Book == b && k->Epoch == b->Binding.Epoch && k->Scope.Lease == o->Lease &&
        k->Scope.Adapter == o->Adapter && k->Scope.Context == o->Context;
}

static struct mocha_gpu_ref *resolve(struct mocha_gpu_book *b, const struct mocha_gpu_ticket *t)
{
    struct mocha_gpu_ref *r;
    if (b->Phase == CLOSED || t->Book != b || t->Slot >= MOCHA_GPU_REFS || !t->Serial ||
        t->Epoch != b->Binding.Epoch || t->Lease != b->Binding.Map.Owner.Lease)
        return NULL;
    r = &b->Refs[t->Slot];
    return r->State != FREE && r->Serial == t->Serial ? r : NULL;
}

int MochaGpuBindBacking(struct mocha_gpu_book *b, const struct mocha_gpu_binding *v)
{
    const ULONGLONG limit = (ULONGLONG)1 << 34;
    if (!b || !v) return MOCHA_LIFE_ARG;
    if (b->Phase != CLOSED) return MOCHA_LIFE_PHASE;
    if (!v->Epoch || !v->Map.Owner.Adapter || !v->Map.Owner.Context ||
        v->Map.Owner.Lease <= b->Binding.Map.Owner.Lease) return MOCHA_LIFE_STALE;
    if (!v->Map.BufferBytes || (v->Map.BufferBytes & 3u) || v->Map.PhysicalBase.QuadPart < 0 ||
        (ULONGLONG)v->Map.PhysicalBase.QuadPart > (ULONGLONG)MAXLONGLONG - (v->Map.BufferBytes - 1u) ||
        v->Map.ChannelBase < 0x08000000u || v->Map.ChannelBase >= limit ||
        (v->Map.ChannelBase & 3u) || v->Map.BufferBytes > limit - v->Map.ChannelBase)
        return MOCHA_LIFE_BACKING;
    if (b->LastSerial == ~(ULONGLONG)0) return MOCHA_LIFE_LIMIT;
    b->Binding.Map.Owner.Adapter = v->Map.Owner.Adapter;
    b->Binding.Map.Owner.Context = v->Map.Owner.Context;
    b->Binding.Map.Owner.Lease = v->Map.Owner.Lease;
    b->Binding.Map.SegmentId = v->Map.SegmentId;
    b->Binding.Map.BufferBytes = v->Map.BufferBytes;
    b->Binding.Map.PhysicalBase = v->Map.PhysicalBase;
    b->Binding.Map.ChannelBase = v->Map.ChannelBase;
    b->Binding.Epoch = v->Epoch;
    b->Binding.Node = v->Node;
    b->Binding.Engine = v->Engine;
    b->Phase = OPEN;
    return MOCHA_LIFE_OK;
}

int MochaGpuStageHeld(struct mocha_gpu_book *b, const struct mocha_gpu_key *k,
    const DXGKARG_SUBMITCOMMAND *p, const struct mocha_gpu_queue *q, struct mocha_gpu_proposal *out)
{
    UINT i, slot = MOCHA_GPU_REFS;
    struct mocha_gp_span s;
    struct mocha_gp_plan plan;
    int rc;
    if (!b || !k || !p || !q || !out) return MOCHA_LIFE_ARG;
    if (b->Phase != OPEN) return MOCHA_LIFE_PHASE;
    if (!same_key(b, k)) return MOCHA_LIFE_STALE;
    /* Non-null hContext supplies the node binding. Packet.NodeOrdinal is
     * specified for null hContext; it is not the routing authority here. */
    if (p->EngineOrdinal != b->Binding.Engine) return MOCHA_LIFE_ROUTE;
    rc = MochaGpuDescribeSubmitSpan(&k->Scope, p, &b->Binding.Map, &s);
    if (rc) return MOCHA_LIFE_SLICE + rc;
    for (i = 0; i < MOCHA_GPU_REFS; ++i) {
        const struct mocha_gpu_ref *r = &b->Refs[i];
        if (r->State == PRIVATE || (r->State != FREE && r->Fence == p->SubmissionFenceId))
            return MOCHA_LIFE_BUSY;
        if (r->State == FREE && slot == MOCHA_GPU_REFS) slot = i;
    }
    if (slot == MOCHA_GPU_REFS || b->LastSerial == ~(ULONGLONG)0) return MOCHA_LIFE_LIMIT;
    rc = mocha_gp_stage(q->Shadow, q->Bytes, &q->Ring, &s, 1, &plan);
    if (rc) return MOCHA_LIFE_RING + rc;
    /* Staging succeeded; no fallible action remains. */
    b->Refs[slot].Serial = ++b->LastSerial;
    b->Refs[slot].Fence = p->SubmissionFenceId;
    b->Refs[slot].State = PRIVATE;
    out->Ticket.Epoch = b->Binding.Epoch;
    out->Ticket.Lease = k->Scope.Lease;
    out->Ticket.Serial = b->LastSerial;
    out->Ticket.Book = b;
    out->Ticket.Slot = slot;
    out->Plan = plan;
    return MOCHA_LIFE_OK;
}

int MochaGpuExpose(struct mocha_gpu_book *b, const struct mocha_gpu_ticket *t)
{
    struct mocha_gpu_ref *r;
    if (!b || !t) return MOCHA_LIFE_ARG;
    if (b->Phase != OPEN) return MOCHA_LIFE_PHASE;
    r = resolve(b, t);
    if (!r) return MOCHA_LIFE_STALE;
    if (r->State != PRIVATE) return MOCHA_LIFE_PHASE;
    r->State = EXPOSED;
    return MOCHA_LIFE_OK;
}

int MochaGpuDiscard(struct mocha_gpu_book *b, const struct mocha_gpu_ticket *t)
{
    struct mocha_gpu_ref *r;
    if (!b || !t) return MOCHA_LIFE_ARG;
    r = resolve(b, t);
    if (!r) return MOCHA_LIFE_STALE;
    if (r->State != PRIVATE) return MOCHA_LIFE_PHASE;
    r->State = FREE;
    return MOCHA_LIFE_OK;
}

int MochaGpuCompleted(struct mocha_gpu_book *b, const struct mocha_gpu_ticket *t,
    const DXGKARGCB_NOTIFY_INTERRUPT_DATA *n)
{
    struct mocha_gpu_ref *r;
    if (!b || !t || !n) return MOCHA_LIFE_ARG;
    r = resolve(b, t);
    if (!r) return MOCHA_LIFE_STALE;
    if (r->State != EXPOSED) return MOCHA_LIFE_PHASE;
    if (n->InterruptType != DXGK_INTERRUPT_DMA_COMPLETED || n->DmaCompleted.SubmissionFenceId != r->Fence ||
        n->DmaCompleted.NodeOrdinal != b->Binding.Node || n->DmaCompleted.EngineOrdinal != b->Binding.Engine)
        return MOCHA_LIFE_EVIDENCE;
    r->State = FREE;
    return MOCHA_LIFE_OK;
}

int MochaGpuBeginClose(struct mocha_gpu_book *b, const struct mocha_gpu_key *k)
{
    if (!b || !k) return MOCHA_LIFE_ARG;
    if (b->Phase == CLOSED) return MOCHA_LIFE_PHASE;
    if (!same_key(b, k)) return MOCHA_LIFE_STALE;
    b->Phase = CLOSING;
    return MOCHA_LIFE_OK;
}

int MochaGpuFinishClose(struct mocha_gpu_book *b, const struct mocha_gpu_key *k, UINT facts, UINT *abandoned)
{
    UINT i, held = 0;
    if (!b || !k || !abandoned) return MOCHA_LIFE_ARG;
    if (b->Phase != CLOSING) return MOCHA_LIFE_PHASE;
    if (!same_key(b, k)) return MOCHA_LIFE_STALE;
    if (facts && facts != (MOCHA_DEVICE_QUIET | MOCHA_HOST_DRAINED)) return MOCHA_LIFE_EVIDENCE;
    for (i = 0; i < MOCHA_GPU_REFS; ++i) held += b->Refs[i].State != FREE;
    if (held && !facts) return MOCHA_LIFE_BUSY;
    if (held) {
        for (i = 0; i < MOCHA_GPU_REFS; ++i) b->Refs[i].State = FREE;
    }
    /* Retain the lease floor and serial high-water mark across every close. */
    b->Binding.Map.Owner.Adapter = NULL;
    b->Binding.Map.Owner.Context = NULL;
    b->Phase = CLOSED;
    *abandoned = held;
    return MOCHA_LIFE_OK;
}

#include "sequence.h"

enum { IDLE, PRIVATE, DRAINING };

static int span(const void *p, uint32_t size, uint32_t alignment)
{
    uintptr_t a = (uintptr_t)p;
    return a && size && !(a & (alignment - 1u)) && size - 1u <= UINTPTR_MAX - a;
}

static int overlap(const void *p, uint32_t n, const void *q, uint32_t m)
{
    uintptr_t a = (uintptr_t)p, b = (uintptr_t)q;
    return a <= b ? b - a < n : a - b < m;
}

static int owner_ok(const struct mocha_stop_pool *p)
{
    return span(p, sizeof(*p), 4) && p->phase <= DRAINING &&
           p->next_id <= MOCHA_STOP_IDS && p->next_id <= p->ticket &&
           (p->phase != PRIVATE || (p->next_id < MOCHA_STOP_IDS && p->ticket > p->next_id)) &&
           (p->phase != DRAINING || p->ticket != 0);
}

int mocha_stop_stage(struct mocha_stop_pool *p, uint8_t *shadow,
    const struct mocha_pmu_sample *lpq, const struct mocha_pmu_layout *layout,
    struct mocha_stop_proposal *out)
{
    uint32_t head;
    if (!owner_ok(p) || !span(lpq, sizeof(*lpq), 4) || !span(layout, sizeof(*layout), 4) ||
        !span(out, sizeof(*out), 4) || overlap(p, sizeof(*p), out, sizeof(*out)) ||
        overlap(p, sizeof(*p), lpq, sizeof(*lpq)) || overlap(p, sizeof(*p), layout, sizeof(*layout)) ||
        overlap(out, sizeof(*out), lpq, sizeof(*lpq)) || overlap(out, sizeof(*out), layout, sizeof(*layout)))
        return MOCHA_PMU_BAD_ARGUMENT;
    if (p->phase != IDLE) return MOCHA_STOP_BUSY;
    /* Keep a final unique ticket in reserve for a drain. Never wrap. */
    if (p->next_id == MOCHA_STOP_IDS || p->ticket >= UINT32_MAX - 1u) return MOCHA_STOP_LIMIT;
    if (lpq->bytes && (!span(shadow, lpq->bytes, 1) || overlap(shadow, lpq->bytes, p, sizeof(*p)) ||
                       overlap(shadow, lpq->bytes, out, sizeof(*out)))) return MOCHA_PMU_BAD_ARGUMENT;

    int rc = mocha_pmu_stage_perfmon_stop(shadow, lpq, layout, p->next_id, &head);
    if (rc != MOCHA_PMU_OK) return rc;
    p->phase = PRIVATE;
    out->ticket = ++p->ticket;
    out->wire_id = p->next_id;
    out->next_head = head;
    return MOCHA_PMU_OK;
}

int mocha_stop_resolve_private(struct mocha_stop_pool *p, uint32_t ticket,
    enum mocha_stop_disposition action)
{
    if (!owner_ok(p) || (action != MOCHA_STOP_DISCARD_PRIVATE && action != MOCHA_STOP_QUARANTINE))
        return MOCHA_PMU_BAD_ARGUMENT;
    if (p->phase != PRIVATE || p->ticket != ticket) return MOCHA_STOP_STALE;
    /* [0, next_id) can have reached the Falcon. No receive path frees it. */
    if (action == MOCHA_STOP_QUARANTINE) ++p->next_id;
    p->phase = IDLE;
    return MOCHA_PMU_OK;
}

int mocha_stop_begin_drain(struct mocha_stop_pool *p, uint32_t *drain_ticket)
{
    if (!owner_ok(p) || !span(drain_ticket, sizeof(*drain_ticket), 4) ||
        overlap(p, sizeof(*p), drain_ticket, sizeof(*drain_ticket))) return MOCHA_PMU_BAD_ARGUMENT;
    if (p->phase == DRAINING) return MOCHA_STOP_BUSY;
    if (p->ticket == UINT32_MAX) return MOCHA_STOP_LIMIT;
    if (p->phase == PRIVATE) ++p->next_id;
    p->phase = DRAINING;
    *drain_ticket = ++p->ticket;
    return MOCHA_PMU_OK;
}

int mocha_stop_release_quiesced(struct mocha_stop_pool *p, uint32_t drain_ticket, uint32_t quiescence)
{
    const uint32_t both = MOCHA_STOP_TX_STOPPED | MOCHA_STOP_RX_DRAINED;
    if (!owner_ok(p) || (quiescence & ~both)) return MOCHA_PMU_BAD_ARGUMENT;
    if (p->phase != DRAINING || p->ticket != drain_ticket) return MOCHA_STOP_STALE;
    if (quiescence != both) return MOCHA_STOP_NOT_QUIESCENT;
    p->next_id = 0;
    p->phase = IDLE;
    return MOCHA_PMU_OK;
}

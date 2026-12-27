#include "pmu_transport.h"

/* Wire facts: MiPadLinux 8e2ed51f, drivers/gpu/nvgpu/gk20a/pmu_gk20a.{c,h}.
 * Hardware-facing operations are deliberately outside this translation unit. */
enum { HPQ = 0, LPQ = 1, MSG = 4, HEADER = 4, INIT = 7, PERFMON = 0x12,
       FIRST_INVALID_UNIT = 0x23, V1_FIELD_BYTES = 42, DMEM_LIMIT = 65536 };
_Static_assert(sizeof(struct mocha_pmu_sample) == 12, "cursor ABI");
_Static_assert(sizeof(struct mocha_pmu_layout) == 84, "layout ABI");
_Static_assert(sizeof(struct mocha_pmu_message) == 52, "frame ABI");

static int storage(const void *p, uint32_t n, uint32_t alignment)
{
    uintptr_t a = (uintptr_t)p;
    return a && n && !(a & (alignment - 1u)) && n - 1u <= UINTPTR_MAX - a;
}
static int overlaps(const void *p, uint32_t n, const void *q, uint32_t m)
{
    uintptr_t a = (uintptr_t)p, b = (uintptr_t)q;
    return a <= b ? b - a < n : a - b < m;
}
static uint32_t le16(const uint8_t *p) { return p[0] | ((uint32_t)p[1] << 8); }
static uint32_t align4(uint32_t n) { return (n + 3u) & ~3u; }
static int fits(uint32_t limit, uint32_t offset, uint32_t bytes)
{
    return offset <= limit && bytes <= limit - offset;
}
static int intersect(uint32_t a, uint32_t n, uint32_t b, uint32_t m)
{
    return n && m && (a <= b ? b - a < n : a - b < m);
}
static int sample_ok(const struct mocha_pmu_sample *s)
{
    return s->bytes >= HEADER && s->bytes <= DMEM_LIMIT &&
           !((s->bytes | s->head | s->tail) & 3u) &&
           fits(s->bytes, s->head, HEADER) && fits(s->bytes, s->tail, HEADER);
}
static int capture_in_queue(const struct mocha_pmu_sample *s, const struct mocha_pmu_queue *q)
{
    return s->head >= q->offset && s->tail >= q->offset &&
           fits(q->bytes, s->head - q->offset, HEADER) &&
           fits(q->bytes, s->tail - q->offset, HEADER);
}
/* A deliberately narrow capture policy, not a claim about every gPMU.
 * Empty BIOS/SMI descriptors are metadata only. Physical queue indices are
 * never used to pick a register; the message queue has a separate cursor. */
static int map_ok(const struct mocha_pmu_layout *l, uint32_t bytes)
{
    if (l->version != MOCHA_PMU_V1 || l->dmem_bytes != bytes ||
        (l->heap_bytes && !fits(bytes, l->heap_offset, l->heap_bytes))) return 0;
    for (uint32_t i = 0; i < MOCHA_PMU_QUEUES; ++i) {
        const struct mocha_pmu_queue *q = l->queue + i;
        if (!q->bytes && (i == 2 || i == 3)) continue;
        if ((q->offset | q->bytes) & 3u || q->bytes < 2u * HEADER ||
            !fits(bytes, q->offset, q->bytes) || q->index > 255u ||
            intersect(q->offset, q->bytes, l->heap_offset, l->heap_bytes)) return 0;
        for (uint32_t j = 0; j < i; ++j) {
            const struct mocha_pmu_queue *p = l->queue + j;
            if (intersect(q->offset, q->bytes, p->offset, p->bytes) ||
                (p->bytes && i < MSG && p->index == q->index)) return 0;
        }
    }
    return 1;
}

/* Regular frames do not straddle the end. Four bytes must remain there
 * for an explicit REWIND record, even if the next cursor is not published. */
static int published(const struct mocha_pmu_queue *q, uint32_t head, uint32_t at, uint32_t n)
{
    uint32_t end = q->offset + q->bytes, stop = head >= at ? head : end;
    return n <= stop - at && n <= (end - HEADER) - at;
}

enum mocha_pmu_status mocha_pmu_layout_v1(const uint8_t *dmem,
    const struct mocha_pmu_sample *s, uint32_t app_version, struct mocha_pmu_layout *out)
{
    struct mocha_pmu_layout l;
    if (!storage(s, sizeof(*s), 4) || !storage(out, sizeof(*out), 4) ||
        overlaps(s, sizeof(*s), out, sizeof(*out))) return MOCHA_PMU_BAD_ARGUMENT;
    if (app_version != MOCHA_PMU_V1) return MOCHA_PMU_UNSUPPORTED;
    if (!sample_ok(s)) return MOCHA_PMU_BAD_CAPTURE;
    if (!storage(dmem, s->bytes, 1) || overlaps(dmem, s->bytes, out, sizeof(*out)))
        return MOCHA_PMU_BAD_ARGUMENT;
    if (s->head == s->tail) return MOCHA_PMU_EMPTY;
    const uint8_t *f = dmem + s->tail;
    uint32_t n = f[1];
    if (f[0] != INIT || (n != V1_FIELD_BYTES && n != align4(V1_FIELD_BYTES)) ||
        !fits(s->bytes, s->tail, align4(n)) ||
        (s->head > s->tail && align4(n) > s->head - s->tail) || f[4] != 0)
        return MOCHA_PMU_BAD_FRAME;
    l.version = app_version; l.dmem_bytes = s->bytes;
    l.init_next_tail = s->tail + align4(n); l.os_debug_entry = le16(f + 6);
    for (uint32_t i = 0; i < MOCHA_PMU_QUEUES; ++i) {
        const uint8_t *row = f + 8 + 6*i;
        l.queue[i].bytes = le16(row); l.queue[i].offset = le16(row + 2);
        l.queue[i].index = row[4];
    }
    l.heap_offset = le16(f + 38); l.heap_bytes = le16(f + 40);
    if (!map_ok(&l, s->bytes) || !capture_in_queue(s, l.queue + MSG) ||
        !published(l.queue + MSG, s->head, s->tail, align4(n))) return MOCHA_PMU_BAD_CAPTURE;
#if defined(__clang__)
    /* Keep the freestanding ARMNT object independent of a CRT. */
    __builtin_memcpy_inline(out, &l, sizeof(l));
#else
    *out = l;
#endif
    return MOCHA_PMU_OK;
}

enum mocha_pmu_status mocha_pmu_receive(const uint8_t *dmem,
    const struct mocha_pmu_sample *s, const struct mocha_pmu_layout *l, struct mocha_pmu_message *out)
{
    if (!storage(s, sizeof(*s), 4) || !storage(l, sizeof(*l), 4) ||
        !storage(out, sizeof(*out), 4) || overlaps(out, sizeof(*out), s, sizeof(*s)) ||
        overlaps(out, sizeof(*out), l, sizeof(*l))) return MOCHA_PMU_BAD_ARGUMENT;
    if (!sample_ok(s) || !map_ok(l, s->bytes) || !capture_in_queue(s, l->queue + MSG))
        return MOCHA_PMU_BAD_CAPTURE;
    if (!storage(dmem, s->bytes, 1) || overlaps(dmem, s->bytes, out, sizeof(*out)))
        return MOCHA_PMU_BAD_ARGUMENT;
    if (s->head == s->tail) return MOCHA_PMU_EMPTY;
    const struct mocha_pmu_queue *q = l->queue + MSG;
    uint32_t at = s->tail;
    if (dmem[at] == 0) {
        /* The downstream writer initializes only unit and size on REWIND. */
        if (dmem[at + 1] != HEADER || s->head >= at || s->head == q->offset)
            return MOCHA_PMU_BAD_FRAME;
        at = q->offset;
    }
    uint32_t n = dmem[at + 1];
    if (!dmem[at] || dmem[at] >= FIRST_INVALID_UNIT || n < HEADER || n > MOCHA_PMU_MSG_CAP ||
        !published(q, s->head, at, align4(n))) return MOCHA_PMU_BAD_FRAME;
    for (uint32_t i = 0; i < MOCHA_PMU_MSG_CAP; ++i) out->frame[i] = i < n ? dmem[at+i] : 0;
    out->next_tail = at + align4(n); out->frame_bytes = n;
    return MOCHA_PMU_OK;
}

enum mocha_pmu_status mocha_pmu_stage_perfmon_stop(uint8_t *shadow,
    const struct mocha_pmu_sample *s, const struct mocha_pmu_layout *l,
    uint32_t seq, uint32_t *next_head)
{
    if (!storage(s, sizeof(*s), 4) || !storage(l, sizeof(*l), 4) ||
        !storage(next_head, sizeof(*next_head), 4) || seq > 255u ||
        overlaps(next_head, sizeof(*next_head), s, sizeof(*s)) ||
        overlaps(next_head, sizeof(*next_head), l, sizeof(*l))) return MOCHA_PMU_BAD_ARGUMENT;
    if (!sample_ok(s) || !map_ok(l, s->bytes) || !capture_in_queue(s, l->queue + LPQ))
        return MOCHA_PMU_BAD_CAPTURE;
    if (!storage(shadow, s->bytes, 1) || overlaps(shadow, s->bytes, next_head, sizeof(*next_head)) ||
        overlaps(shadow, s->bytes, s, sizeof(*s)) || overlaps(shadow, s->bytes, l, sizeof(*l)))
        return MOCHA_PMU_BAD_ARGUMENT;
    const struct mocha_pmu_queue *q = l->queue + LPQ;
    uint32_t at = s->head, end = q->offset + q->bytes;
    const uint32_t wire = 5, rounded = 8;
    if (wire > q->bytes/2) return MOCHA_PMU_NO_SPACE;
    if (at < s->tail) {
        if (rounded >= s->tail - at) return MOCHA_PMU_NO_SPACE;
    } else if (rounded > end - HEADER - at) {
        if (rounded >= s->tail - q->offset) return MOCHA_PMU_NO_SPACE;
        shadow[at] = 0; shadow[at+1] = HEADER; shadow[at+2] = 0; shadow[at+3] = 0;
        at = q->offset;
    }
    /* Downstream PERFMON STOP, STATUS|INTR, no payload allocation. Its DMEM
     * word-write routine zero-pads the last word, not the whole free region. */
    shadow[at] = PERFMON; shadow[at+1] = (uint8_t)wire; shadow[at+2] = 3;
    shadow[at+3] = (uint8_t)seq; shadow[at+4] = 1;
    shadow[at+5] = 0; shadow[at+6] = 0; shadow[at+7] = 0;
    *next_head = at + rounded;
    return MOCHA_PMU_OK;
}

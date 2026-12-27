#include "gpfifo.h"

/* Mocha Linux's private queue uses the low small-page VA allocator and
 * stores the word count in a u16. The wire format alone is wider. */
static int fits(const struct mocha_gp_span *s)
{
    uint32_t tail;
    if (s->va_hi >= 4u || (s->va_hi == 0 && s->va_lo < 0x08000000u) ||
        (s->va_lo & 3u) != 0 || s->words == 0 || s->words > UINT16_MAX)
        return 0;
    tail = (s->words - 1u) * 4u;
    return s->va_hi != 3u || s->va_lo <= UINT32_MAX - tail;
}

static void le32(uint8_t *d, uint32_t v)
{
    d[0] = (uint8_t)v;
    d[1] = (uint8_t)(v >> 8);
    d[2] = (uint8_t)(v >> 16);
    d[3] = (uint8_t)(v >> 24);
}

static int valid_ring(const struct mocha_gp_ring *r)
{
    return r->slots >= 2u && r->slots <= UINT32_MAX / 8u &&
           !(r->slots & (r->slots - 1u)) && r->get < r->slots && r->put < r->slots;
}

static uint32_t free_slots(const struct mocha_gp_ring *r)
{
    return (r->get - r->put - 1u) & (r->slots - 1u);
}

int mocha_gp_admit(const struct mocha_gp_ring *ring, uint32_t user_entries)
{
    uint32_t room;
    if (!ring || !user_entries)
        return MOCHA_GP_ARGUMENT;
    if (!valid_ring(ring))
        return MOCHA_GP_LAYOUT;
    room = free_slots(ring);
    return room >= 2u && user_entries <= room - 2u ? MOCHA_GP_OK : MOCHA_GP_SPACE;
}

int mocha_gp_stage(uint8_t *shadow, uint32_t bytes,
    const struct mocha_gp_ring *ring, const struct mocha_gp_span *batch,
    uint32_t count, struct mocha_gp_plan *plan)
{
    uint32_t mask, put, room, i;
    if (!shadow || !ring || !batch || !plan || !count)
        return MOCHA_GP_ARGUMENT;
    if (!valid_ring(ring) || ring->slots > bytes / 8u)
        return MOCHA_GP_LAYOUT;
    mask = ring->slots - 1u;
    put = ring->put;
    room = free_slots(ring);
    if (count > room)
        return MOCHA_GP_SPACE;
    for (i = 0; i < count; ++i)
        if (!fits(&batch[i]))
            return MOCHA_GP_RANGE;
    for (i = 0; i < count; ++i) {
        uint8_t *slot = shadow + 8u * put;
        le32(slot, batch[i].va_lo);
        le32(slot + 4, batch[i].va_hi | (batch[i].words << 10));
        put = (put + 1u) & mask;
    }
    plan->next_put = put;
    plan->free_after = room - count;
    return MOCHA_GP_OK;
}

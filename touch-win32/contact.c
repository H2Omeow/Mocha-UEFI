#include "contact.h"

static uint16_t le16(const uint8_t *p) {
    return (uint16_t)(p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t le32(const uint8_t *p) {
    return (uint32_t)le16(p) | ((uint32_t)le16(p + 2) << 16);
}

MtDecode mt_decode(const uint8_t *p, uint32_t size, int allow_fixture, MtSample *out) {
    if (size != MT_SIZE || !p) return MT_BAD_SIZE;
    if (p[0] != 'M' || p[1] != 'T' || p[2] != 'C' || p[3] != 'H' ||
        p[4] != 1 || p[5] != MT_SIZE) return MT_BAD_HEADER;
    if (p[6] == MT_FIXTURE && !allow_fixture) return MT_FIXTURE_DISABLED;
    if (p[6] != MT_RMI4 && p[6] != MT_MAXTOUCH && p[6] != MT_FIXTURE) return MT_BAD_SOURCE;
    if ((p[7] & ~3u) != 0) return MT_BAD_FLAGS;
    if (le32(p + 20) != 0) return MT_BAD_RESERVED;
    if (!(p[7] & 1)) return MT_NOT_READY;
    MtSample sample;
    sample.source = p[6];
    sample.down = (p[7] >> 1) & 1;
    sample.sequence = le32(p + 8);
    sample.x = le16(p + 12);
    sample.y = le16(p + 14);
    sample.max_x = le16(p + 16);
    sample.max_y = le16(p + 18);
    if (!sample.max_x || !sample.max_y || sample.x > sample.max_x || sample.y > sample.max_y)
        return MT_BAD_BOUNDS;
    *out = sample;
    return MT_VALID;
}

int mt_screen_valid(MtScreen s) {
    /* Windows documents the virtual-screen rectangle in signed 16-bit coordinates. */
    return s.left >= -32768 && s.left < 32767 && s.top >= -32768 && s.top < 32767 &&
           s.width > 0 && s.width <= 32767 - s.left &&
           s.height > 0 && s.height <= 32767 - s.top;
}

static uint32_t scale(uint16_t raw, uint16_t max, int32_t extent) {
    /* All products, including the rounding term, fit a uint32_t. */
    return ((uint32_t)raw * (uint32_t)(extent - 1) + max / 2u) / max;
}

MtPoint mt_map(const MtSample *sample, MtScreen screen) {
    MtPoint p;
    p.x = screen.left + (int32_t)scale(sample->x, sample->max_x, screen.width);
    p.y = screen.top + (int32_t)scale(sample->y, sample->max_y, screen.height);
    return p;
}

uint32_t mt_absolute(int32_t pixel, int32_t origin, int32_t extent) {
    /* SendInput uses 16-bit normalized coordinates over the whole virtual desktop.
       Aim at the middle of the pixel's quantization bin, preserving both endpoints. */
    uint32_t i = (uint32_t)(pixel - origin), n = (uint32_t)extent;
    if (!i || n <= 1) return 0;
    if (i == n - 1) return 65535;
    uint32_t first = (i * 65536u + n - 1) / n;
    uint32_t after = ((i + 1) * 65536u + n - 1) / n;
    return (first + after - 1) / 2;
}

static int same_state(const MtSample *a, const MtSample *b) {
    return a->down == b->down && a->x == b->x && a->y == b->y &&
           a->max_x == b->max_x && a->max_y == b->max_y;
}

static int same_screen(MtScreen a, MtScreen b) {
    return a.left == b.left && a.top == b.top && a.width == b.width && a.height == b.height;
}

static MtResult release(MtContact *c, MtAction action, MtEmit emit, void *ctx) {
    if (!c->active) return MT_OK;
    c->release_action = action;
    c->release_pending = 1;
    int delivery = emit(ctx, action, c->injected, c->contact_screen);
    if (delivery == MT_EMIT_FAILED) return MT_OUTPUT_FAILED;
    if (delivery == MT_EMIT_RELEASE_UNCONFIRMED) c->wait_for_lift = 1;
    c->active = c->release_pending = 0;
    return MT_OK;
}

MtResult mt_interrupt(MtContact *c, MtEmit emit, void *ctx) {
    if (c->active || (c->have_sample && c->last_sample.down)) c->wait_for_lift = 1;
    return release(c, MT_CANCEL, emit, ctx);
}

MtResult mt_display_change(MtContact *c, int os_cancelled_touch, MtEmit emit, void *ctx) {
    /* Windows automatically cancels injected touch contacts on WM_DISPLAYCHANGE. */
    if (os_cancelled_touch && c->active) {
        c->wait_for_lift = 1;
        c->active = c->release_pending = 0;
    }
    return mt_interrupt(c, emit, ctx);
}

MtResult mt_observe(MtContact *c, const MtSample *s, MtScreen screen,
                    uint32_t now, int touch_keepalive, MtEmit emit, void *ctx) {
    if (c->release_pending && release(c, c->release_action, emit, ctx) != MT_OK)
        return MT_OUTPUT_FAILED;
    if (!s || !mt_screen_valid(screen)) return mt_interrupt(c, emit, ctx);

    int duplicate = 0;
    if (c->have_sample && s->source == c->last_sample.source) {
        /* Serial-number arithmetic accepts wrap and skips dropped samples. */
        uint32_t delta = s->sequence - c->last_sample.sequence;
        duplicate = delta == 0;
        if (delta >= 0x80000000u || (duplicate && !same_state(s, &c->last_sample))) {
            if (mt_interrupt(c, emit, ctx) != MT_OK) return MT_OUTPUT_FAILED;
            return duplicate ? MT_CONFLICT : MT_STALE;
        }
    }
    if (c->active && (s->source != c->last_sample.source ||
        s->max_x != c->last_sample.max_x || s->max_y != c->last_sample.max_y ||
        !same_screen(c->contact_screen, screen))) {
        if (mt_interrupt(c, emit, ctx) != MT_OK) return MT_OUTPUT_FAILED;
    }
    if (!duplicate) {
        c->last_sample = *s;
        c->have_sample = 1;
    }
    if (!s->down) {
        c->wait_for_lift = 0;
        /* Some controllers don't report useful lift coordinates. Windows requires the
           UP to use exactly the last successfully injected contact location. */
        return release(c, MT_UP, emit, ctx);
    }
    if (c->wait_for_lift) return MT_OK;

    MtPoint p = mt_map(s, screen);
    MtAction action = c->active ? MT_UPDATE : MT_DOWN;
    if (!c->active && duplicate) return MT_OK;
    if (c->active && p.x == c->injected.x && p.y == c->injected.y &&
        (!touch_keepalive || now - c->last_sent_ms < MT_HOLD_MS)) return MT_OK;
    if (!emit(ctx, action, p, screen)) {
        /* Keep the original delivery error available to the caller. At the next
           poll, finish cancelling the last confirmed position before any DOWN. */
        c->wait_for_lift = 1;
        if (c->active) {
            c->release_action = MT_CANCEL;
            c->release_pending = 1;
        }
        return MT_OUTPUT_FAILED;
    }
    c->active = 1;
    c->injected = p;
    c->contact_screen = screen;
    c->last_sent_ms = now;
    return MT_OK;
}

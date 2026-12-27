/* The hardware around the keys: clock and reset, the GPIO lines, I2C4 with the touch chip, I2C1 with the backlight chip, PWM. The firmware's own
 * touch code (firmware.c) and the driver (arm_driver.py) use the same instance. Strict: an access that the real parts would not take, or that
 * nobody should make, is kept as a fault, and the test fails. */
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "model.h"

static char fault[240];
static uint64_t now;                /* microseconds */
static int driver;                  /* the driver is running, not the firmware */
static unsigned noise, dice = 1;    /* noise: so many answers of the touch chip in a thousand have a wrong byte */
static int broken;                  /* the registers of the touch chip make no sense: then an odd access is no fault, the chip is silent */

static void bad(const char *format, ...)
{
    va_list args;
    if (fault[0]) return;
    va_start(args, format);
    vsnprintf(fault, sizeof(fault), format, args);
    va_end(args);
}
const char *model_fault(void) { return fault; }
uint64_t model_now(void) { return now; }
void model_advance(unsigned us) { now += us; }
void model_driver(int runs) { driver = runs; }

static unsigned roll(unsigned n) { dice ^= dice << 13; dice ^= dice >> 17; dice ^= dice << 5; return dice % n; }
static void odd(const char *format, unsigned a) { if (!broken) bad(format, a); }

/* ---- touch chips ---- */
static int chip;
static struct { uint16_t x, y; uint8_t down; } fingers[10];
static uint8_t syn[0xa00], page;
static uint8_t mxt[0x400], queue[128][8], hid_reply[64];
static unsigned head, tail, hid_waiting, hid_busy;
static unsigned t15, t100, key_id, finger_id;
static unsigned key_bits, chip_reads, chip_writes;

enum { F01_DATA = 0x30, F12_DATA = 0x60, F12_DATA15 = 0x61, F1A_DATA = 0x202 };
enum { MXT_T44 = 0xff, MXT_T5 = 0x100 };
static int is_mxt(void) { return chip >= MXT_1664T; }
static int is_hid(void) { return chip == MXT_1066T_HID; }

static unsigned crc24(const uint8_t *p, unsigned n)
{
    unsigned crc = 0, i;
    for (i = 0; i < n; i += 2) {
        crc = (crc << 1) ^ (p[i] | (i + 1 < n ? p[i + 1] << 8 : 0));
        if (crc & 0x1000000) crc ^= 0x80001b;
    }
    return crc & 0xffffff;
}

static void setup_chip(int which)
{
    static const uint8_t f01[] = { 0x10, 0x18, 0x20, F01_DATA, 1, 1 }, f12[] = { 0x40, 0x48, 0x50, F12_DATA, 1, 0x12 };
    static const uint8_t f54[] = { 0x10, 0x18, 0x20, 0x30, 1, 0x54 }, f1a[] = { 0x08, 0, 0x04, F1A_DATA & 0xff, 1, 0x1a };
    unsigned n = 0, at = 7, i, crc;

    chip = which;
    memset(fingers, 0, sizeof(fingers)); memset(syn, 0, sizeof(syn)); memset(mxt, 0, sizeof(mxt)); memset(queue, 0, sizeof(queue));
    page = 0; head = tail = hid_waiting = hid_busy = key_bits = chip_reads = chip_writes = key_id = finger_id = 0;
    memcpy(syn + 0xe9, f01, 6); memcpy(syn + 0xe3, f12, 6); memcpy(syn + 0x1e9, f54, 6);
    if (which != S7040_NO_KEYS) memcpy(syn + 0x2e9, f1a, 6);
    syn[0x10] = 1; syn[0x20] = 0x80; syn[0x21] = 0x0f; syn[0x53] = 0xff;

    mxt[0] = 0xa4; mxt[1] = which == MXT_1664T || which == MXT_1664T_KEYS_OFF || which == MXT_1664T_NO_KEYS ? 0x04 : 0x0b; mxt[2] = 0x10; mxt[3] = 0xaa; mxt[4] = 32; mxt[5] = 52;
#define OBJECT(type, address, size, instances, ids) do { uint8_t o[] = { type, (address) & 0xff, (address) >> 8, (size) - 1, (instances) - 1, ids }; memcpy(mxt + at, o, 6); at += 6; ++mxt[6]; n += (instances) * (ids); } while (0)
    OBJECT(44, MXT_T44, 1, 1, 0);
    OBJECT(5, MXT_T5, 9, 1, 0);
    OBJECT(6, 0x110, 6, 1, 1);
    OBJECT(7, 0x180, 5, 1, 0);
    if (which != MXT_1664T_NO_KEYS) {
        OBJECT(15, 0x190, 11, 2, 1);
        key_id = n - 1;
    }
    OBJECT(100, 0x200, 60, 1, 12);
    finger_id = n - 9;                  /* the first two ids are for the whole screen */
    t15 = 0x190; t100 = 0x200;
    crc = crc24(mxt, at);
    for (i = 0; i < 3; ++i) mxt[at + i] = crc >> (8 * i);
    mxt[0x180] = 0x20; mxt[0x181] = 9; mxt[0x182] = 0x19;
    mxt[t15] = which == MXT_1664T_KEYS_OFF ? 0 : 3;
    mxt[t100] = 0x8f;
    if (mxt[1] == 0x0b) { mxt[t100 + 1] = 0x20; mxt[t100 + 13] = 0xff; mxt[t100 + 14] = 5; mxt[t100 + 24] = 0xff; mxt[t100 + 25] = 7; }
    else { mxt[t100 + 13] = 0xff; mxt[t100 + 14] = 7; mxt[t100 + 24] = 0xff; mxt[t100 + 25] = 5; }
}

static void message(const uint8_t *m)
{
    if (tail - head >= 128) { bad("model: mXT queue is full"); return; }
    memcpy(queue[tail++ % 128], m, 8);
}

/* x along the short edge, y along the long one, in screen pixels: 1536 x 2048 */
void model_finger(unsigned slot, int down, unsigned x, unsigned y)
{
    int was = fingers[slot].down;
    fingers[slot].down = down; fingers[slot].x = x; fingers[slot].y = y;
    if (is_mxt()) {
        /* These controllers count the short edge to 2047 and the long one to 1535. */
        unsigned wx = (x * 2047 + 1534) / 1535, wy = (y * 1535 + 2046) / 2047;
        uint8_t m[8] = { finger_id + slot, down ? (was ? 0x91 : 0x94) : 0x15, wx, wx >> 8, wy, wy >> 8 };
        message(m);
    } else {
        syn[F01_DATA + 1] |= 2;     /* touch_chip() makes the data from fingers[] */
    }
}

/* The keys as the chip numbers them. */
void model_touch_keys(unsigned bits)
{
    if (bits == key_bits) return;
    key_bits = bits;
    if (is_mxt()) {
        uint8_t m[8] = { key_id, bits ? 0x80 : 0, bits };
        if (key_id && (mxt[t15] & 3) == 3) message(m);
    } else if (chip != S7040_NO_KEYS) {
        syn[F1A_DATA] = bits;
        syn[F01_DATA + 1] |= 8;
    }
}
/* Wrong bytes in the table of functions or objects (count of them), with a fitting checksum, and noise on the bus. */
void model_spoil(unsigned seed, unsigned count, unsigned per_thousand)
{
    unsigned i, at = 7 + 6 * mxt[6], crc;

    dice = seed | 1; noise = per_thousand; broken = 1;
    while (count--) {
        if (is_mxt()) mxt[roll(4) ? 7 + roll(at - 7) : 4 + roll(3)] = roll(3) ? roll(256) : roll(8);
        else syn[roll(10) << 8 | (0xf0 - roll(40))] = roll(3) ? roll(256) : roll(16);
    }
    if (is_mxt() && (at = 7 + 6 * mxt[6]) + 3 <= sizeof(mxt)) for (crc = crc24(mxt, at), i = 0; i < 3; ++i) mxt[at + i] = crc >> (8 * i);
}
void model_chip_status(unsigned value) { syn[F01_DATA] = value; syn[F01_DATA + 1] |= 1; }

static int attention(void)
{
    if (is_mxt()) return head != tail;
    return (syn[F01_DATA + 1] & syn[0x21]) != 0;
}

/* 0: the chip has answered, 1: nobody there */
static int touch_chip(unsigned address, const uint8_t *w, unsigned nw, uint8_t *r, unsigned nr)
{
    unsigned reg, i;

    if (address == 0x20) {
        if (chip == NO_CHIP || is_mxt()) return 1;
        if (nw == 2 && !nr && w[0] == 0xff) { page = w[1]; return 0; }
        if (nw == 2 && !nr) {
            reg = page << 8 | w[0];
            if (driver) bad("the driver writes %#x to register %#x of the touch chip", w[1], reg);
            if (reg >= sizeof(syn)) return 1;
            syn[reg] = w[1]; ++chip_writes;
            if (reg == 0x20 && (w[1] & 0x83) == 0x80) syn[F01_DATA] &= ~0x80;
            return 0;
        }
        if (nw != 1 || !nr) { bad("S7040: a transfer of %u and %u bytes", nw, nr); return 1; }
        reg = page << 8 | w[0]; ++chip_reads;
        if (reg + nr > sizeof(syn)) { odd("S7040: read at %#x", reg); return 1; }
        memcpy(r, syn + reg, nr);
        if (reg == F01_DATA) {
            if (driver) odd("the driver reads the interrupt status, which clears it for the firmware (%u bytes)", nr);
            if (nr > 1) memset(syn + F01_DATA + 1, 0, nr - 1);
        }
        /* registers with an inner structure */
        if (reg == 0x45) { static const uint8_t q[] = { 0, 1, 1, 0x80, 0x10 }; memcpy(r, q, nr < 5 ? nr : 5); }
        if (reg == 0x47) r[0] = 3;
        if (reg == 0x48) { static const uint8_t q[] = { 0, 2, 0x80 }; memcpy(r, q, nr < 3 ? nr : 3); }
        if (reg == 0x51) { static const uint8_t q[] = { 0xff, 5, 0xff, 7 }; memcpy(r, q, nr < 4 ? nr : 4); }
        if (reg == 0x52) { r[0] = 1; if (nr > 1) r[1] = 10; }
        if (reg == F12_DATA15 && nr == 2) for (r[0] = r[1] = 0, i = 0; i < 10; ++i) if (fingers[i].down) r[i / 8] |= 1u << i % 8;
        if (reg == F12_DATA && nr >= 8) {
            memset(r, 0, nr);
            for (i = 0; i < nr / 8; ++i) if (fingers[i].down) {
                uint8_t d[8] = { 1, fingers[i].x, fingers[i].x >> 8, fingers[i].y, fingers[i].y >> 8, 32, 5, 4 };
                memcpy(r + 8 * i, d, 8);
            }
        }
        return 0;
    }
    if (address != 0x4a || !is_mxt()) return 1;
    ++chip_reads;
    if (is_hid()) {
        if (nw == 2 && nr == 30 && !w[0] && !w[1]) {
            memset(r, 0, nr); r[10] = 64; r[12] = 0x22; r[20] = 0xeb; r[21] = 3; r[22] = 0x4f; r[23] = 0x21;
            return 0;
        }
        if (nw == 10 && !nr && w[0] == 0x22 && !w[1] && w[4] == 6) {
            memset(hid_reply, 0, sizeof(hid_reply));
            hid_reply[2] = 6; hid_waiting = 1;
            if (w[5] == 0x51 && w[6] == 2) {
                reg = w[8] | w[9] << 8;
                if (reg + w[7] > sizeof(mxt)) { odd("mXT: read at %#x", reg); return 1; }
                hid_reply[4] = w[7];
                memcpy(hid_reply + 5, mxt + reg, w[7]);
            } else if (w[5] == 0x88) {
                if (driver) bad("the driver configures the touch chip");
                hid_reply[3] = 0x88; ++chip_writes;
            } else bad("mXT: unknown HID command %#x", w[5]);
            return 0;
        }
        if (!nw && nr == 64) {
            memset(r, 0, nr);
            if (head != tail && !(hid_waiting && hid_busy++ >= 2)) {    /* reports of fingers and keys come in between */
                r[3] = 0xfa;
                memcpy(r + 5, queue[head++ % 128], 8);
            } else if (hid_waiting) {
                memcpy(r, hid_reply, 64);
                hid_waiting = hid_busy = 0;
            }
            return 0;
        }
        if (!broken) bad("mXT in HID mode: a transfer of %u and %u bytes", nw, nr);
        return 1;
    }
    if (nw != 2 || !nr) { if (driver || nw != 3) bad("mXT: a transfer of %u and %u bytes", nw, nr); ++chip_writes; return 0; }
    reg = w[0] | w[1] << 8;
    if (reg == MXT_T44 || reg == MXT_T5) {
        i = 0;
        memset(r, 0, nr);
        if (reg == MXT_T44) r[i++] = tail - head;
        if (nr != i + 8) odd("mXT: a message of %u bytes", nr - i);
        else if (head != tail) memcpy(r + i, queue[head++ % 128], 8);
        else r[i] = 0xff;
        return 0;
    }
    if (reg + nr > sizeof(mxt)) { odd("mXT: read at %#x", reg); return 1; }
    memcpy(r, mxt + reg, nr);
    return 0;
}

/* ---- backlight chip ---- */
static uint8_t light[256];
static unsigned light_writes;
static uint64_t light_set;
unsigned model_light(void) { return light[1] & 1 ? light[0] : 0; }
unsigned model_light_control(void) { return light[1]; }
void model_light_chip(unsigned control) { light[1] = (uint8_t)control; }
unsigned model_light_writes(void) { return light_writes; }

static int light_chip(unsigned address, const uint8_t *w, unsigned nw, uint8_t *r, unsigned nr)
{
    unsigned i;
    if (address != 0x2c) { bad("I2C1: address %#x", address); return 1; }
    if (nw == 2 && !nr) {
        if (w[0] > 1) bad("backlight: register %#x is written", w[0]);
        if (w[0] == 1) {        /* the order of the stock kernel: brightness 0 and then the bit off, the brightness and then the bit on */
            if (((w[1] ^ light[1]) & ~1u) || !(w[1] & 1) != !light[0]) bad("backlight: control %#x becomes %#x at brightness %#x", light[1], w[1], light[0]);
            if (!(w[1] & 0x81)) bad("backlight: switched off, and the chip forgets its settings");
            if (now - light_set < 1000) bad("backlight: no pause");
        } else light_set = now;
        light[w[0]] = w[1]; ++light_writes;
        return 0;
    }
    if (nw != 1 || nr != 1) { bad("backlight: a transfer of %u and %u bytes", nw, nr); return 1; }
    for (i = 0; i < nr; ++i) r[i] = light[w[0] + i];
    return 0;
}

/* ---- I2C controllers in packet mode ---- */
struct bus {
    uint32_t base, config, divider, mask, slave, sl1, sl2, irq, will;
    uint32_t tx[8], header;
    uint8_t rx[256];
    unsigned ntx, nrx, rxpos, running, stopped, loading, flushing;
    uint64_t done;
    unsigned skip, fail, kind, transfers;       /* failures to come: after skip transfers, fail times */
    uint32_t last_id;
};
static struct bus bus1, bus4;
static uint32_t enb_l, rst_l, enb_v, rst_v, src1, src4;

static int bus_alive(const struct bus *b) { return b == &bus4 ? (enb_v & ~rst_v) >> 7 & 1 : (enb_l & ~rst_l) >> 12 & 1; }
static void bus_reset(struct bus *b)
{
    b->config = b->divider = b->mask = b->slave = b->sl1 = b->sl2 = b->irq = b->will = 0;
    b->ntx = b->nrx = b->rxpos = b->running = b->stopped = b->loading = b->flushing = 0;
}
void model_fail(int bus, unsigned skip, unsigned count, unsigned kind)
{
    struct bus *b = bus == 1 ? &bus1 : &bus4;
    b->skip = skip; b->fail = count; b->kind = kind;
}

static void bus_run(struct bus *b)
{
    unsigned n, words, need, at, address, nr = 0, nw = 0, nak, spoil = 0;
    uint8_t w[64] = { 0 };

    if (b->running && now >= b->done) { b->irq |= b->will; b->running = 0; }
    if (b->running || b->stopped || b->ntx < 3) return;
    if ((b->tx[0] & 0xff00ffffu) != b->header) { bad("I2C header %#x", b->tx[0]); return; }
    n = b->tx[1] + 1; address = b->tx[2] >> 1 & 0x7f; b->last_id = b->tx[0] >> 16 & 0xff;
    if (n > 80 || (b->tx[2] & 1)) { bad("I2C packet of %u bytes, %#x", n, b->tx[2]); return; }
    if (b->tx[2] & 1u << 19) {
        if (!(b->tx[2] & 1u << 17)) bad("I2C: nobody asks for the end of this read");
        nr = n; need = 3;
    } else {
        words = (n + 3) / 4; need = 3 + words;
        if (b->ntx < need) return;
        for (nw = 0; nw < n && nw < sizeof(w); ++nw) w[nw] = b->tx[3 + nw / 4] >> 8 * (nw % 4);
        if (b->tx[2] & 1u << 16) {
            at = need; need += 3;
            if (b->ntx < need) return;
            if ((b->tx[at] & 0xff00ffffu) != b->header || (b->tx[at + 2] & 0xffff) != (b->tx[2] & 0xffff) || !(b->tx[at + 2] & 1u << 19) || !(b->tx[at + 2] & 1u << 17)) bad("I2C: read packet %#x", b->tx[at + 2]);
            nr = b->tx[at + 1] + 1; b->last_id = b->tx[at] >> 16 & 0xff;
        } else if (!(b->tx[2] & 1u << 17)) bad("I2C: nobody asks for the end of this write");
    }
    if (b->ntx != need || nr > sizeof(b->rx)) { bad("I2C: %u words for a packet of %u", b->ntx, need); return; }
    ++b->transfers;
    b->nrx = b->rxpos = 0;
    nak = 0;
    if (b->kind & FAIL_DRIVER_ONLY && !driver) ;
    else if (b->skip) --b->skip;
    else if (b->fail) {
        --b->fail; nak = b->kind & 3;
        if (b->kind & FAIL_LOST && b == &bus4) (void)touch_chip(address, w, nw, b->rx, nr);
    }
    if (!nak && b == &bus4 && noise && nr && roll(1000) < noise) spoil = 1;
    if (nak == FAIL_SILENT) { b->running = 1; b->will = 0; b->done = ~0ull; b->ntx = 0; return; }
    if (!nak) nak = (b == &bus4 ? touch_chip : light_chip)(address, w, nw, b->rx, nr);
    if (nak) {      /* the rest of the message stays in the FIFO */
        b->ntx = need - 3; b->stopped = 1; b->running = 1; b->will = 1u << 3; b->done = now + 30;
        return;
    }
    if (spoil) b->rx[roll(nr)] = roll(256);
    b->ntx = 0; b->nrx = nr; b->running = 1; b->will = 0xc0;
    b->done = now + 23 * (nw + nr + 1 + !!nr);
}

static unsigned bus_read(struct bus *b, unsigned reg)
{
    unsigned i, v = 0;
    if (!bus_alive(b)) { bad("I2C register %#x is read without a clock", b->base + reg); return 0; }
    bus_run(b);
    switch (reg) {
    case 0x00: return b->config;
    case 0x1c: return b->config & 1u << 10 ? 0x100 : 0;     /* on the board always set once the controller is configured (2026-12-22-audio-xfer-field.json) */
    case 0x20: return b->slave;
    case 0x54:
        if (b->running || b->rxpos >= b->nrx) { bad("I2C: the empty FIFO is read"); return 0; }
        for (i = 0; i < 4 && b->rxpos < b->nrx; ++i) v |= (unsigned)b->rx[b->rxpos++] << 8 * i;
        return v;
    case 0x58: return b->last_id << 16 | (!b->running && b->irq ? 1u << 24 : 0) | 1;
    case 0x5c: if (b->flushing) return --b->flushing ? 3 : 0; return 0;
    case 0x60: v = b->running ? 0 : (b->nrx - b->rxpos + 3) / 4; return (8 - b->ntx) << 4 | (v > 8 ? 8 : v);
    case 0x64: return b->mask;
    case 0x68: return b->irq;
    case 0x6c: return b->divider;
    case 0x8c: if (b->loading) return --b->loading ? 1 : 0; return 0;
    }
    bad("I2C register %#x is read", b->base + reg);
    return 0;
}

static void bus_write(struct bus *b, unsigned reg, unsigned v)
{
    const int four = b == &bus4;
    if (!bus_alive(b)) { bad("I2C register %#x is written without a clock", b->base + reg); return; }
    bus_run(b);
    switch (reg) {
    case 0x00: if (v != (four ? 0x2c00u : 0xc00u)) bad("I2C configuration %#x", v); b->config = v; return;
    case 0x20: b->slave = v; return;
    case 0x2c: b->sl1 = v; return;
    case 0x30: b->sl2 = v; return;
    case 0x50:
        if (b->ntx >= 8) { bad("I2C: too much for the FIFO"); return; }
        if (b->config != (four ? 0x2c00u : 0xc00u) || b->divider != (four ? 0x00190002u : 0x00190001u) || b->loading) bad("I2C is used before it is set up");
        b->tx[b->ntx++] = v; bus_run(b);
        return;
    case 0x5c: if (v & 3) { b->ntx = b->nrx = b->rxpos = 0; b->flushing = 3; } return;
    case 0x64: if (v) bad("I2C interrupts are switched on"); b->mask = v; return;
    case 0x68: b->irq &= ~v; return;
    case 0x6c: if (v != (four ? 0x00190002u : 0x00190001u)) bad("I2C divider %#x", v); b->divider = v; return;
    case 0x8c: b->loading = 3; return;
    }
    bad("I2C register %#x is written", b->base + reg);
}
/* What the firmware asks for before every transfer. If it is not so, it never touches the bus again. */
int model_bus4_ready(void)
{
    return bus_alive(&bus4) && src4 == SOURCE4 && bus4.config == 0x2c00 && bus4.divider == 0x00190002 && !bus4.mask && !bus4.ntx && bus4.rxpos == bus4.nrx && !bus4.running && !bus4.stopped;
}
void model_bus4_clean(void) { bus_reset(&bus4); bus4.config = 0x2c00; bus4.divider = 0x00190002; }
void model_bus4_clock(int on) { enb_v = on ? enb_v | 0x80 : enb_v & ~0x80u; }
unsigned model_transfers(int bus) { return (bus == 1 ? &bus1 : &bus4)->transfers; }

/* ---- the PWM controller: channel 1 lights the touch keys, channel 2 may belong to the screen ---- */
static uint32_t pwm[4], src_pwm, pin_glow, h_mode;
static int pwm_alive(void) { return (enb_l & ~rst_l) >> 17 & 1; }
static int pwm_others(void) { return (pwm[0] | pwm[2] | pwm[3]) >> 31; }
unsigned model_pwm_source(void) { return src_pwm; }
unsigned model_pwm_channel(unsigned n) { return pwm[n]; }
unsigned model_glow(void)
{
    if (!pwm_alive() || !(pwm[1] >> 31) || pin_glow & 0x13 || h_mode & 2) return 0;
    return pwm[1] >> 24 & 1 ? 256 : pwm[1] >> 16 & 0xff;
}
void model_pwm(int clock, int reset, unsigned source, unsigned channel2, unsigned pin, unsigned mode)
{
    enb_l = (enb_l & ~(1u << 17)) | (unsigned)clock << 17;
    rst_l = (rst_l & ~(1u << 17)) | (unsigned)reset << 17;
    src_pwm = source; pin_glow = pin; h_mode = mode;
    memset(pwm, 0, sizeof(pwm)); pwm[2] = channel2;
}
static unsigned pwm_read(unsigned reg)
{
    if (!pwm_alive()) { bad("PWM register %#x is read without a clock", reg); return 0; }
    if (reg & 0xf || reg > 0x30) { bad("PWM register %#x is read", reg); return 0; }
    return pwm[reg >> 4];
}
static void pwm_write(unsigned reg, unsigned v)
{
    static const unsigned parents[8] = { 408000000, 600000000, 600000000, 600000000, 32768, 0, 12000000, 0 };
    unsigned hz = (unsigned)((uint64_t)parents[src_pwm >> 29] * 2 / ((src_pwm & 0xff) + 2)) / 256 / ((v & 0x1fff) + 1);

    if (!pwm_alive()) { bad("PWM register %#x is written without a clock", reg); return; }
    if (reg != 0x10) { bad("PWM: register %#x is not that of the keys", reg); return; }
    if (v >> 31 != 1 || v & 0x6000 || (v >> 16 & 0x7fff) > 128) bad("PWM: the lights of the keys get %#x", v);
    if (hz < 2000 || hz > 200000) bad("PWM: %u Hz", hz);
    pwm[1] = v;
}

static uint32_t q_mode, q_out, c_mode, buttons, pin_bus[2];
void model_bus1_off(void) { bus_reset(&bus1); enb_l &= ~(1u << 12); rst_l |= 1u << 12; src1 = 0xc0000019; c_mode = 0x30; pin_bus[0] = pin_bus[1] = 0x10; }

/* ---- the lines and everything together ---- */
void model_buttons(unsigned held) { buttons = held; }   /* bit 0 power, 1 volume up, 2 volume down */
unsigned model_lines(void) { return q_mode | q_out << 8; }

unsigned model_read(unsigned address)
{
    unsigned v;
    now += 1;
    switch (address) {
    case 0x60006004: return rst_l;
    case 0x60006010: return enb_l;
    case 0x60006110: return src_pwm;
    case 0x60006124: return src1;
    case 0x60006358: return rst_v;
    case 0x60006360: return enb_v;
    case 0x600063c4: return src4;
    case 0x6000d10c: return h_mode;
    case 0x6000d11c: return 0x09;
    case 0x6000d12c: return 0x08;
    case 0x6000d400: return q_mode;
    case 0x6000d410: return q_out;
    case 0x6000d430:
        v = 0xff & ~((buttons & 1) | (buttons >> 1 & 1) << 6 | (buttons >> 2 & 1) << 7);
        return v & (q_mode | 0x3e);     /* a line that is not in GPIO mode reads as zero here, like a pressed key */
    case 0x6000d434: return 0x7f | (attention() ? 0 : 0x80);
    case 0x700031a0: return pin_bus[0];
    case 0x700031a4: return pin_bus[1];
    case 0x70003214: return pin_glow;
    case 0x700032fc: case 0x70003314: case 0x70003318: return 0x28;
    }
    if (address >= 0x7000c700 && address < 0x7000c790) return bus_read(&bus4, address - 0x7000c700);
    if (address >= 0x7000c000 && address < 0x7000c090) return bus_read(&bus1, address - 0x7000c000);
    if (address >= 0x7000a000 && address < 0x7000a100) return pwm_read(address - 0x7000a000);
    bad("%#x is read", address);
    return 0;
}

void model_write(unsigned address, unsigned v)
{
    now += 1;
    switch (address) {
    case 0x60006110: if (v != 15 || pwm_others()) bad("PWM clock source %#x", v); src_pwm = v; return;
    case 0x60006124: src1 = v; return;
    case 0x60006300: if (v != 1u << 12) bad("reset of %#x", v); rst_l |= v; bus_reset(&bus1); return;
    case 0x60006304: if (v != 1u << 12 && v != 1u << 17) bad("reset off for %#x", v); rst_l &= ~v; return;
    case 0x60006320: if (v != 1u << 12 && v != 1u << 17) bad("clock for %#x", v); enb_l |= v; return;
    case 0x60006430: if (v != 1u << 7) bad("reset of %#x", v); rst_v |= v; bus_reset(&bus4); return;
    case 0x60006434: if (v != 1u << 7) bad("reset off for %#x", v); rst_v &= ~v; return;
    case 0x6000d088: if (v != 0x3000) bad("port C %#x", v); c_mode &= ~(v >> 8); return;
    case 0x6000d18c: if (v != 2u << 8) bad("port H mode %#x", v); h_mode &= ~(v >> 8); return;
    case 0x6000d480: if ((v >> 8 & ~0xc1u) || q_out & 0xc1) bad("port Q mode %#x", v); q_mode = (q_mode & ~(v >> 8)) | (v & 0xff); return;
    case 0x6000d490: if (v >> 8 & ~0xc1u || v & 0xff) bad("port Q direction %#x", v); q_out = (q_out & ~(v >> 8)) | (v & 0xff); return;
    case 0x700031a0: pin_bus[0] = v; return;
    case 0x700031a4: pin_bus[1] = v; return;
    case 0x70003214: if ((v ^ pin_glow) & ~0x3fu) bad("pin of the lights %#x", v); pin_glow = v; return;
    }
    if (address >= 0x7000c700 && address < 0x7000c790) { bus_write(&bus4, address - 0x7000c700, v); return; }
    if (address >= 0x7000c000 && address < 0x7000c090) { bus_write(&bus1, address - 0x7000c000, v); return; }
    if (address >= 0x7000a000 && address < 0x7000a100) { pwm_write(address - 0x7000a000, v); return; }
    bad("%#x is written", address);
}

void model_start(int which)
{
    fault[0] = 0; now = 5000000; driver = 0; noise = 0; broken = 0;
    memset(&bus1, 0, sizeof(bus1)); memset(&bus4, 0, sizeof(bus4));
    bus1.base = 0x7000c000; bus1.header = 0x10; bus4.base = 0x7000c700; bus4.header = 0x3010;
    enb_l = 0x98409131; rst_l = 0; src1 = 3; enb_v = 0x80; rst_v = 0; src4 = SOURCE4;
    /* I2C1 as the firmware left it on the board, 2026-12-22-audio-diag-2-field.json. The clock of the PWM controller was off there. */
    bus1.config = 0xc00; bus1.divider = 0x00190001; bus1.slave = 4; bus1.irq = 0xc2;
    model_bus4_clean();
    model_pwm(0, 0, 0xc0000000, 0, 0x3a, 0x0a);
    q_mode = 0x02; q_out = 0xc1 & 0x40; c_mode = 0; buttons = 0; pin_bus[0] = pin_bus[1] = 0x20;
    memset(light, 0, sizeof(light)); light[0] = 0x1f; light[1] = 0x83; light_writes = 0;
    setup_chip(which);
}

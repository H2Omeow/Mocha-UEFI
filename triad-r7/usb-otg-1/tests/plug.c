/* The plug of the tablet and what is behind it: the charger bq24192 as in its data sheet, the power chip on I2C5 with its lock, the USB controller. Goes
 * with ../../battery-1/tests/bus2.c, into which arm_usb.py puts three calls to here. As strict as that one: what the parts would not take, or what
 * nobody should do, is kept as a fault. */
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "model.h"

enum { NONE, COMPUTER, WALL, ADAPTER, DIVIDER };        /* what gives power */
enum { OPEN, GROUND, OTHER };
static const unsigned MA[8] = { 100, 150, 500, 900, 1200, 1500, 2000, 3000 };

static char fault[240];
static void bad(const char *format, ...)
{
    va_list args;
    if (fault[0]) return;
    va_start(args, format);
    vsnprintf(fault, sizeof(fault), format, args);
    va_end(args);
}
const char *plug_fault(void) { return fault; }

static struct {
    uint8_t r[11], start[11];
    int host, kicks, dead, charge;
    unsigned latched, load;
    uint64_t bites, feeds_since, on_since, wrong_since;
    int source, next, surprise;
    unsigned source_ma;
    uint64_t source_since, next_at;
    int id;
    unsigned writes, bitten, broke, collapses, faults_read, boosts;
    uint64_t fed_us, at;
} c;

static struct {
    uint8_t main[256], more[256];
    uint64_t senses;
    uint32_t config, left, irq, tx[8];
    unsigned ntx, have, word, step, kind, flush;
    uint64_t done;
    int locked, clock;
    unsigned messages, writes;
    struct { unsigned skip, count, kind; } trouble;
} p;

static struct { uint32_t r[0x400]; int clock, reset, phy; uint64_t detects; unsigned looks; } u;

static int pin(void) { return p.more[0x81] & p.more[0x82] & 0x80; }
static int present(uint64_t now) { return c.source && now >= c.source_since; }          /* 0.6 s after the plug the chip has looked at it */
static int wants(void) { return c.r[1] & 0x20; }
static int feeds(uint64_t now) { return wants() && pin() && !c.source && !c.dead && c.feeds_since && now >= c.feeds_since + 220000; }

static void defaults(uint64_t now)
{
    static const uint8_t first[8] = { 0x30, 0x1b, 0x60, 0x11, 0xb2, 0x9a, 0x03, 0x4b };
    memcpy(c.r, first, 8);
    c.r[0] |= present(now) ? (c.source == ADAPTER ? 7 : pin() ? 2 : 0) : 0;
}

/* Everything that the time has done since the last look. */
static void run(void)
{
    const uint64_t now = model_now();
    const int was = c.on_since != 0;

    if (c.next && now >= c.next_at) { c.source = c.next; c.next = 0; c.source_since = now + 600000; c.r[0] &= 0xf8; c.r[0] |= c.source == ADAPTER ? 7 : pin() ? 2 : 0; }
    if (c.host && (c.r[5] & 0x30) && now >= c.bites) { c.host = 0; ++c.bitten; c.latched |= 0x80; defaults(now); }
    if (!wants() || !pin() || c.source) { c.feeds_since = 0; if (!wants()) c.dead = 0; }
    else if (!c.feeds_since) { c.feeds_since = now; ++c.boosts; }
    if (feeds(now)) {
        if (!c.on_since) c.on_since = now;
        if (c.load > (c.r[1] & 1 ? 1300 : 500)) { c.dead = 1; c.latched |= 0x40; }
    } else c.on_since = 0;
    if (was) c.fed_us += now - c.at;
    if (c.on_since && c.id != GROUND) {
        if (!c.wrong_since) c.wrong_since = now;
        if (now - c.wrong_since > 41000000) bad("5 V for %u ms without an adapter", (unsigned)((now - c.wrong_since) / 1000));
    } else c.wrong_since = 0;
    if (c.source == WALL && present(now) && MA[c.r[0] & 7] > c.source_ma && !(c.r[0] & 0x80)) { ++c.collapses; c.next = WALL; c.next_at = now + 700000; c.source = 0; }
    c.at = now;
}

unsigned plug_charger_read(unsigned reg)
{
    const uint64_t now = model_now();
    unsigned v;

    run();
    if (reg == 8) return feeds(now) ? 0xc0 : present(now) ? (c.source == ADAPTER ? 0x84 : 0x44) | (unsigned)c.charge << 4 : 0;
    if (reg == 9) { ++c.faults_read; v = c.latched; c.latched = c.dead ? 0x40 : 0; return v; }
    if (reg == 10) return 0x2b;
    if (reg > 10) { bad("register %#x of the charger", reg); return 0; }
    return c.r[reg];
}

void plug_charger_write(unsigned reg, unsigned v)
{
    const uint64_t now = model_now();

    run(); ++c.writes;
    if (reg == 0) {
        if ((v ^ c.r[0]) & 0x78) bad("register 0 becomes %#x: the lowest voltage of the plug is changed", v);
        if (c.source && c.source != WALL && (v & 7) > (c.r[0] & 7)) bad("%u mA from something that is no charger", MA[v & 7]);
        if ((v & 7) > 5) bad("%u mA", MA[v & 7]);
    } else if (reg == 1) {
        if (v & 0x80) bad("all registers are reset");
        if ((v ^ c.r[1]) & 0x0e) bad("register 1 becomes %#x: the voltage of the tablet is changed", v);
        if (v & 0x20) {
            if (v & 0x11) bad("register 1 becomes %#x: 1.3 A, or the wrong mode", v);
            if (c.id != GROUND) bad("5 V are switched on without an adapter");
            if (!wants() && present(now)) bad("5 V are switched on against the power of the plug");
        }
        if (!(v & 0x30)) bad("charging is switched off");
        if (v & 0x40) ++c.kicks;
        v &= 0x3f;
    } else if (reg == 5) {
        if ((v ^ c.r[5]) & 0xce || v & 1) bad("register 5 becomes %#x", v);
    } else bad("register %u of the charger is written", reg);
    c.r[reg % 11] = (uint8_t)v;
    if (!c.host || c.kicks >= 2 || reg == 5) { c.host = 1; c.kicks = 0; c.bites = now + 40000000ull * (1u << ((c.r[5] >> 4 & 3) + 3) >> 4); }
    run();
}

/* ---- the power chip ---- */
static unsigned chip_read(unsigned page, unsigned reg)
{
    const uint64_t now = model_now();
    static const uint8_t answers[3] = { 0x10, 0x01, 0x02 };

    run();
    if (page == 0x58) { if (reg != 0x64 && reg != 0x65) bad("register %#x of the first page", reg); return p.main[reg]; }
    if (reg == 0x5f) return (p.more[0x56] & 0x14) != 0x14 || now < p.senses + 250000 ? 1 : answers[c.id];      /* too early it says: ground */
    if (reg == 0x1c) return c.source || feeds(now) ? 0x80 : 0;
    if (reg == 0x58) return c.source || feeds(now) ? 8 : 1;
    if (reg == 0x80) return p.more[0x82] & p.more[0x81];
    if (reg != 0x54 && reg != 0x56 && reg != 0x81 && reg != 0x82) bad("register %#x of the second page", reg);
    return p.more[reg];
}

static void chip_write(unsigned page, unsigned reg, unsigned v)
{
    run(); ++p.writes;
    if (page != 0x59) { bad("%#x into register %#x of the first page", v, reg); return; }
    switch (reg) {
    case 0x56: if (v & ~0x1cu) bad("ID control %#x", v); p.more[0x56] |= v; p.senses = model_now(); break;
    case 0x57: if (v & ~0x1cu) bad("ID control %#x off", v); p.more[0x56] &= ~v; break;
    case 0x81: if ((v ^ p.more[0x81]) & 0x7f) bad("direction of other pins: %#x", v); p.more[0x81] = (uint8_t)v; break;
    case 0x84: if (v != 0x80) bad("other pins: %#x", v); p.more[0x82] &= ~v; break;
    case 0x85:
        if (v != 0x80) bad("other pins: %#x", v);
        p.more[0x82] |= v;
        if (c.surprise) { c.source = c.surprise; c.surprise = 0; c.source_since = model_now(); }
        break;
    default: bad("%#x into register %#x of the second page", v, reg);
    }
    run();
}

enum { NOBODY = 1, LOST = 2, ONES = 3, WRONG = 4, HANG = 6 };
static void i2c5(void)
{
    const uint64_t now = model_now();
    unsigned page, need;

    if (!p.step && p.ntx >= 2) {
        need = p.tx[1] == 1 ? 4 : 7;
        if (p.ntx < need) return;
        if (p.ntx != need || (p.tx[0] & 0xff000fff) != 0x10 || (need == 7 && ((p.tx[4] & 0xff000fff) != 0x10 || p.tx[5] || p.tx[1]))) bad("packets of I2C5");
        page = p.tx[2] >> 1 & 0x7f;
        if (page != 0x58 && page != 0x59) bad("chip %#x on I2C5", page);
        if (need == 7 ? (p.tx[2] != (page << 1 | 1u << 16) || p.tx[6] != (page << 1 | 1u << 19 | 1u << 17)) : p.tx[2] != (page << 1 | 1u << 17)) bad("flags of a packet on I2C5");
        ++p.messages; p.kind = 0;
        if (p.trouble.skip) --p.trouble.skip; else if (p.trouble.count) { --p.trouble.count; p.kind = p.trouble.kind; }
        p.step = 1; p.done = p.kind == HANG ? ~0ull : now + (p.kind == NOBODY || p.kind == LOST ? 30 : need == 7 ? 100 : 75);
    }
    if (p.step == 1 && now >= p.done) {
        if (p.kind == NOBODY || p.kind == LOST) { p.irq |= p.kind == NOBODY ? 8 : 4; p.step = 3; return; }
        page = p.tx[2] >> 1 & 0x7f;
        if (p.tx[1]) chip_write(page, p.tx[3] & 0xff, p.tx[3] >> 8 & 0xff);
        else { p.word = chip_read(page, p.tx[3] & 0xff); if (p.kind == ONES) p.word = 0xff; if (p.kind == WRONG) p.word ^= 1u << (p.messages % 8); p.have = 1; }
        p.irq |= 0xc0; p.ntx = 0; p.step = 2;
    }
}

static unsigned i2c5_read(unsigned reg)
{
    if (!p.locked) bad("I2C5 is used without the lock");
    if (!p.clock) { bad("I2C5 is read without a clock"); return 0; }
    i2c5();
    switch (reg) {
    case 0x00: return p.config;
    case 0x54: if (p.have != 1) bad("the empty FIFO of I2C5 is read"); p.have = 0; return p.word;
    case 0x5c: if (p.flush) return --p.flush ? 3 : 0; return 0;
    case 0x60: return (8 - p.ntx) << 4 | p.have;
    case 0x68: return p.irq;
    }
    bad("register %#x of I2C5 is read", reg);
    return 0;
}

static void i2c5_write(unsigned reg, unsigned v)
{
    if (!p.locked) bad("I2C5 is used without the lock");
    if (!p.clock) { bad("I2C5 is written without a clock"); return; }
    i2c5();
    switch (reg) {
    case 0x50:
        if (p.step >= 2) { if (p.step == 3 || p.have) bad("a new message, and the last one is still there"); p.step = 0; }
        if (p.ntx >= 8) { bad("too much for the FIFO of I2C5"); return; }
        p.tx[p.ntx++] = v; i2c5(); return;
    case 0x5c: if (v != 3) bad("FIFO control %#x", v); p.ntx = p.have = 0; p.step = 0; p.flush = 3; return;
    case 0x68: p.irq &= ~v; return;
    }
    bad("%#x into register %#x of I2C5", v, reg);
}

/* The lock is taken or given back. The one who gives it back has to leave the controller as it was. */
void plug_lock(int taken)
{
    if (!taken && p.clock) { i2c5(); if (p.ntx || p.have || p.step == 1) bad("something is left in I2C5"); if (p.config != p.left) bad("I2C5 is set up in another way"); }
    p.locked = taken;
}

/* ---- the USB controller ---- */
static int awake(void) { return u.clock && !u.reset && u.phy; }
static unsigned usb_read(unsigned reg)
{
    unsigned v;
    if (!u.clock || u.reset || (!u.phy && reg != 0x400)) { bad("register %#x of a USB controller without a clock: the tablet stands still", reg); return 0; }
    run(); v = u.r[reg / 4];
    if (reg == 0x400) return u.phy ? 0x10c0 : 0x1000;
    if (reg == 0x174) return v | (c.source == DIVIDER ? 0xc00 : 0);
    if (reg == 0x408) return v | ((u.r[0x830 / 4] & 0x0d) == 0x0c && model_now() >= u.detects + 90000 && c.source == WALL ? 1u << 18 : 0);
    return v;
}
static void usb_write(unsigned reg, unsigned v)
{
    if (!awake()) { bad("register %#x of a USB controller without a clock is written", reg); return; }
    if (reg != 0x830 || (v ^ u.r[0x830 / 4]) & ~0x3fu) { bad("%#x into register %#x of the USB controller", v, reg); return; }
    if ((v & 0x0c) == 0x0c && !(v & 1)) { ++u.looks; u.detects = model_now(); if (c.id == GROUND) bad("a look at the data lines of a device"); }
    u.r[reg / 4] = v;
}

unsigned plug_high(int resets) { return resets ? 0 : p.clock ? 1u << 15 : 0; }
int plug_takes(unsigned a) { return (a >= 0x7000d000 && a < 0x7000d100) || (a >= 0x7d000000 && a < 0x7d001000) || a == 0x60006004 || a == 0x60006010 || a == 0x600060c0 || (a >= 0x60006480 && a < 0x6000648c) || a == 0x6000652c; }
unsigned plug_read(unsigned a)
{
    switch (a) {
    case 0x60006004: return u.reset ? 1u << 22 : 0x100;
    case 0x60006010: return u.clock ? 0x80400010u : 0x80000010u;
    case 0x600060c0: return 0x4823c00c;
    case 0x60006480: case 0x60006484: case 0x60006488: case 0x6000652c: return a & 0xfff;
    }
    return a >= 0x7d000000 ? usb_read(a - 0x7d000000) : i2c5_read(a - 0x7000d000);
}
void plug_write(unsigned a, unsigned v)
{
    if (a >= 0x7d000000) usb_write(a - 0x7d000000, v);
    else if (a >= 0x7000d000) i2c5_write(a - 0x7000d000, v);
    else bad("%#x into %#x", v, a);
}

/* ---- what a test does ---- */
void plug_start(void)
{
    static const uint8_t first[8] = { 0x30, 0x1b, 0x60, 0x11, 0xb2, 0x8a, 0x03, 0x4b };        /* the boot loader has switched the watch off */
    memset(&c, 0, sizeof(c)); memset(&p, 0, sizeof(p)); memset(&u, 0, sizeof(u)); fault[0] = 0;
    memcpy(c.r, first, 8); c.charge = 2;
    p.config = p.left = 0xc00; p.clock = 1; p.main[0x64] = 0x11; p.main[0x65] = 49; p.more[0x81] = 0x82; p.more[0x82] = 0x02;
    u.clock = u.phy = 1; u.r[0x1f8 / 4] = 3; u.r[0x174 / 4] = 0x1000; u.r[0x830 / 4] = 1;
}
/* A cable is in the plug from now on. For another one it was empty for a second and a half. */
void plug_power(int source, unsigned ma)
{
    run();
    if (c.source && source) { c.next = source; c.next_at = model_now() + 1500000; c.source = 0; }
    else { c.source = 0; c.next = source; c.next_at = model_now(); }
    c.source_ma = ma; run();
}
/* The same, and it comes in the moment in which the driver switches the pin on. */
void plug_surprise(int source, unsigned ma) { c.surprise = source; c.source_ma = ma; }
void plug_id(int id) { run(); c.id = id; }
void plug_load(unsigned ma) { run(); c.load = ma; }
void plug_charge(int charge) { c.charge = charge; }
void plug_register(unsigned reg, unsigned v) { c.r[reg] = (uint8_t)v; }
void plug_chip(unsigned reg, unsigned v) { p.more[reg] = (uint8_t)v; }
void plug_trouble(unsigned skip, unsigned count, unsigned kind) { p.trouble.skip = skip; p.trouble.count = count; p.trouble.kind = kind; }
void plug_bus(int clock, unsigned config) { p.clock = clock; p.config = p.left = config; }
void plug_port(int clock, int reset, int phy, unsigned mode) { u.clock = clock; u.reset = reset; u.phy = phy; u.r[0x1f8 / 4] = mode; }
/* What is the case: 5 V out; mode that the chip was told; pin; and counters. */
unsigned plug_now(int what)
{
    run();
    switch (what) {
    case 0: return feeds(model_now());
    case 1: return c.r[1];
    case 2: return c.r[0];
    case 3: return c.r[5];
    case 4: return p.more[0x81] << 8 | p.more[0x82];
    case 5: return p.more[0x56];
    case 6: return c.writes;
    case 7: return p.messages;
    case 8: return p.writes;
    case 9: return u.looks;
    case 10: return c.bitten;
    case 11: return c.collapses;
    case 12: return c.boosts;
    case 13: return (unsigned)(c.fed_us / 1000);
    case 14: return present(model_now());
    case 15: return u.r[0x830 / 4];
    case 16: return c.host;
    }
    return 0;
}

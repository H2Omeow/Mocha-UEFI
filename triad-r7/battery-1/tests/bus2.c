/* I2C2 with the gauge and the charger, and the few registers around it. The driver has mappings of its own for these; arm_battery.py sends their
 * accesses here, and those of the keys to ../../keys-2/tests/model.c, whose clock is used here too. Strict like that one: what the real parts would
 * not take, or what nobody should do, is kept as a fault. */
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "model.h"

enum { NOBODY = 1, LOST = 2, ONES = 3, WRONG = 4, HOLD = 5, HANG = 6, KINDS = 6 };  /* what can go wrong with a message, see run() */
#define I2C2 (1u << 22)

static char fault[240];
static void bad(const char *format, ...)
{
    va_list args;
    if (fault[0]) return;
    va_start(args, format);
    vsnprintf(fault, sizeof(fault), format, args);
    va_end(args);
}
const char *bus2_fault(void) { return fault; }

static unsigned dice = 1, noise, noise_kinds;
static unsigned roll(unsigned n) { dice ^= dice << 13; dice ^= dice >> 17; dice ^= dice << 5; return dice % n; }

/* ---- the chips ---- */
static uint16_t gauge[64];              /* by register / 2 */
static uint8_t charger[11];
static uint64_t asked[64][2];           /* when each register of the gauge was read the last two times */
static unsigned messages[2], answers[2];
static struct { unsigned skip, count, kind; } trouble[2];
static unsigned stretch;                /* us, how long the gauge holds the clock in every message */
static uint64_t free_at, stuck_until;   /* the bus is free since; the gauge pulls the data line until */

void bus2_gauge(unsigned reg, unsigned value) { gauge[reg / 2] = (uint16_t)value; }
void bus2_charger(unsigned reg, unsigned value) { charger[reg] = (uint8_t)value; }
void bus2_stretch(unsigned us) { stretch = us; }
/* The next messages to a chip, after skip good ones. */
void bus2_trouble(int chip, unsigned skip, unsigned count, unsigned kind) { trouble[chip].skip = skip; trouble[chip].count = count; trouble[chip].kind = kind; }
/* So many messages in a thousand fail, in one of the ways whose bit is set in kinds. */
void bus2_noise(unsigned seed, unsigned per_thousand, unsigned kinds) { dice = seed | 1; noise = per_thousand; noise_kinds = kinds; }
unsigned bus2_messages(int chip) { return messages[chip]; }
unsigned bus2_answers(int chip) { return answers[chip]; }

/* ---- the controller and what is around it ---- */
static uint32_t enb, rst, source, pin[2], t_mode;
static struct {
    uint32_t config, divider, slave, irq, tx[8], word;
    unsigned ntx, loading, flushing;
    unsigned step;                      /* 0 idle, 1 the first packet is on the wire, 2 it is done, 3 the second is on the wire, 4 all done, 5 stopped after an error */
    unsigned kind, have;                /* have: the answer is in the FIFO */
    uint64_t words;                     /* when the second packet was complete in the FIFO */
    uint64_t at[3];                     /* step 1 ends; the answer is there; the stop condition is out */
    int chip;
} bus;

static int alive(void) { return (enb & I2C2) && !(rst & I2C2); }
static int connected(void) { return (pin[0] & 0x3f) == 0x20 && (pin[1] & 0x3f) == 0x20 && !(t_mode & 0x60); }
static unsigned hertz(void) { return 408000000 / ((source & 0xffff) + 1) / 8 / ((bus.divider >> 16) + 1); }

static void reset(void)
{
    /* A gauge whose message is cut off in the middle keeps the data line until its own watch runs out. */
    if ((bus.step == 1 || bus.step == 3) && !bus.chip) stuck_until = model_now() + 2000000;
    memset(&bus, 0, sizeof(bus));
}

static unsigned pick(int chip)
{
    unsigned kind;
    if (trouble[chip].skip) --trouble[chip].skip;
    else if (trouble[chip].count) { --trouble[chip].count; return trouble[chip].kind; }
    if (!noise || roll(1000) >= noise || !noise_kinds) return 0;
    do kind = 1 + roll(KINDS); while (!(noise_kinds >> kind & 1));
    return kind;
}

/* Lets the message go on as far as the clock and the words in the FIFO allow. */
static void run(void)
{
    const uint64_t now = model_now();
    unsigned address, n, reg, byte;

    if (!bus.step && bus.ntx >= 4) {
        address = bus.tx[2] >> 1 & 0x7f;
        if ((bus.tx[0] & 0xff00ffff) != 0x1010 || (bus.tx[4] && bus.ntx > 4 && (bus.tx[4] & 0xff00ffff) != 0x1010)) bad("packet header %#x", bus.tx[0]);
        if (address != 0x55 && address != 0x6b) bad("chip %#x", address);
        if (bus.tx[1] != 0 || (bus.tx[2] & ~0xffu) != 1u << 16 || (bus.tx[2] & 1)) bad("the first packet is %#x with %u bytes: this is not the choice of a register", bus.tx[2], bus.tx[1] + 1);
        if (bus.config != 0x2c00 || bus.loading) bad("used before it is set up");
        if (source >> 29 || hertz() > 100000 || hertz() < 50000) bad("the clock is %u Hz", hertz());
        if (now < free_at + 66) bad("a message only %u us after the last", (unsigned)(now - free_at));
        bus.chip = address == 0x6b; ++messages[bus.chip];
        bus.kind = connected() ? pick(bus.chip) : NOBODY;
        if (now < stuck_until) bus.kind = LOST;
        bus.step = 1; bus.at[0] = now + (bus.kind == NOBODY ? 95 : bus.kind == LOST ? 10 : 190);
    }
    if (bus.step == 1 && now >= bus.at[0]) {
        if (bus.kind == NOBODY || bus.kind == LOST) { bus.irq |= bus.kind == NOBODY ? 8 : 4; bus.step = 5; free_at = bus.at[0]; return; }      /* the rest stays in the FIFO */
        bus.irq |= 0x80; bus.step = 2;
    }
    if (bus.step == 2 && bus.ntx >= 7) {
        address = bus.tx[2] >> 1 & 0x7f; n = bus.tx[5] + 1; reg = bus.tx[3];
        if (bus.ntx != 7 || (bus.tx[4] & 0xff00ffff) != 0x1010 || bus.tx[6] != (address << 1 | 1u << 19 | 1u << 17)) bad("the second packet is %#x", bus.tx[6]);
        if (bus.chip ? n != 1 : n != 2) bad("%u bytes from chip %#x", n, address);
        if (bus.chip) {
            if (reg != 8 && reg != 10) bad(reg == 9 ? "register 9 of the charger: its faults are lost" : "register %#x of the charger", reg);
            bus.word = charger[reg % sizeof(charger)];
        } else {
            if (reg & 1 || reg / 2 >= 64) { bad("register %#x of the gauge", reg); reg = 0; }
            if (asked[reg / 2][0] && bus.words - asked[reg / 2][0] < 1000000) bad("register %#x of the gauge is read more than twice in a second", reg);
            asked[reg / 2][0] = asked[reg / 2][1]; asked[reg / 2][1] = bus.words;
            bus.word = gauge[reg / 2];
        }
        if (bus.kind == ONES) bus.word = bus.chip ? 0xff : 0xffff;
        if (bus.kind == WRONG) { byte = bus.chip ? 0 : 8 * roll(2); bus.word = (bus.word & ~(0xffu << byte)) | roll(256) << byte; }
        bus.at[1] = (bus.words > bus.at[0] ? bus.words : bus.at[0]) + 95 * (1 + n) + (bus.chip ? 0 : stretch) + (bus.kind == HOLD ? 144000 : 0);
        if (bus.kind == HANG) bus.at[1] = ~0ull - 100;
        bus.at[2] = bus.at[1] + 15;
        bus.ntx = 0; bus.step = 3;
        if (bus.kind != HANG) ++answers[bus.chip];
    }
    if (bus.step == 3 && now >= bus.at[1] && !bus.have) bus.have = 1;
    if (bus.step == 3 && now >= bus.at[2]) { bus.irq |= 0xc0; bus.step = 4; free_at = bus.at[2]; }
}

static unsigned bus_read(unsigned reg)
{
    if (!alive()) { bad("register %#x of I2C2 is read without a clock", reg); return 0; }
    run();
    switch (reg) {
    case 0x00: return bus.config;
    case 0x20: return bus.slave;
    case 0x54: if (bus.have != 1) bad("the empty FIFO is read"); bus.have = 2; return bus.word;
    case 0x5c: if (bus.flushing) return --bus.flushing ? 3 : 0; return 0;
    case 0x60: return (8 - bus.ntx) << 4 | (bus.have == 1);
    case 0x68: return bus.irq;
    case 0x8c: if (bus.loading) return --bus.loading ? 1 : 0; return 0;
    }
    bad("register %#x of I2C2 is read", reg);
    return 0;
}

static void bus_write(unsigned reg, unsigned v)
{
    if (!alive()) { bad("register %#x of I2C2 is written without a clock", reg); return; }
    run();
    switch (reg) {
    case 0x00: if (v != 0x2c00) bad("configuration %#x", v); bus.config = v; return;
    case 0x20: if (v != 4) bad("the other direction gets %#x", v); bus.slave = v; return;
    case 0x50:
        if (bus.ntx >= 8) { bad("too much for the FIFO"); return; }
        if (bus.step >= 3) {        /* a new message */
            if (bus.step != 4 || bus.have != 2) bad("a new message in step %u of the last", bus.step);
            bus.step = bus.have = 0;
        }
        bus.tx[bus.ntx++] = v; bus.words = model_now(); run(); return;
    case 0x5c: if (v != 3) bad("FIFO control %#x", v); bus.flushing = 3; return;
    case 0x64: if (v) bad("interrupts are switched on"); return;
    case 0x68: bus.irq &= ~v; return;
    case 0x6c: if ((v & 0xffff) != 1) bad("divider %#x", v); bus.divider = v; return;
    case 0x8c: if (v != 1) bad("load %#x", v); bus.loading = 3; return;
    }
    bad("register %#x of I2C2 is written", reg);
}

unsigned bus2_read(unsigned address)
{
    model_advance(1);
    switch (address) {
    case 0x60006008: return rst;
    case 0x60006014: return enb;
    case 0x60006198: return source;
    case 0x6000d40c: return t_mode;
    case 0x70003250: return pin[0];
    case 0x70003254: return pin[1];
    }
    if (address >= 0x7000c400 && address < 0x7000c4a0) return bus_read(address - 0x7000c400);
    bad("the battery reads %#x", address);
    return 0;
}

void bus2_write(unsigned address, unsigned v)
{
    uint32_t *p = &pin[address == 0x70003254];
    model_advance(1);
    switch (address) {
    case 0x60006198: if (!(rst & I2C2)) bad("the clock is changed while the controller works"); source = v; return;
    case 0x60006308: if (v != I2C2) bad("reset of %#x", v); reset(); rst |= v; return;
    case 0x6000630c: if (v != I2C2 || !(enb & I2C2)) bad("reset off for %#x", v); rst &= ~v; return;
    case 0x60006328: if (v != I2C2) bad("clock for %#x", v); enb |= v; return;
    case 0x6000d48c: if (v != 0x6000) bad("port T %#x", v); t_mode &= ~(v >> 8); return;
    case 0x70003250: case 0x70003254: if ((v ^ *p) & ~0x3fu || !((v ^ *p) & 0x3f)) bad("pin %#x becomes %#x", *p, v); *p = v; return;
    }
    if (address >= 0x7000c400 && address < 0x7000c4a0) { bus_write(address - 0x7000c400, v); return; }
    bad("the battery writes %#x to %#x", v, address);
}

/* How the firmware may have left it. */
void bus2_left(int clock, int in_reset, unsigned src, unsigned pin_clock, unsigned pin_data, unsigned mode)
{
    enb = 0x02000000 | (clock ? I2C2 : 0); rst = 0x00001000 | (in_reset ? I2C2 : 0); source = src; pin[0] = pin_clock; pin[1] = pin_data; t_mode = mode;
}
int bus2_connected(void) { return connected() && alive(); }

void bus2_start(void)
{
    fault[0] = 0; noise = stretch = 0; free_at = stuck_until = 0;
    memset(trouble, 0, sizeof(trouble)); memset(asked, 0, sizeof(asked)); memset(messages, 0, sizeof(messages)); memset(answers, 0, sizeof(answers));
    memset(&bus, 0, sizeof(bus)); memset(gauge, 0, sizeof(gauge)); memset(charger, 0, sizeof(charger));
    bus2_left(0, 1, 0xc0000000, 0x20, 0x20, 0x81);
    charger[10] = 0x23;
}

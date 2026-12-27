/* keys.c, chip.c and the patched touch sources, compiled for this computer with the checks for memory errors and undefined behaviour.
 * What the driver does as a whole is tested on the ARM file (scenarios.py). Here: random keys, chips with senseless registers, a noisy bus. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "test_io.h"
#include "mocha_touch_platform.h"
#include "mocha_touch_hw.h"
#include "keys.h"
#include "chip.h"
#include "model.h"

unsigned mt_ticks(void) { model_advance(1); return (unsigned)model_now(); }
unsigned mt_read(void *base, unsigned offset) { return model_read((unsigned)(uintptr_t)base + offset); }
void mt_write(void *base, unsigned offset, unsigned value) { model_write((unsigned)(uintptr_t)base + offset, value); }

#define need(x) do { if (!(x)) { printf("test_host.c:%d: %s (%s)\n", __LINE__, #x, model_fault()); exit(1); } } while (0)
static unsigned dice = 2463534242u;
static unsigned roll(unsigned n) { dice ^= dice << 13; dice ^= dice >> 17; dice ^= dice << 5; return dice % n; }

static unsigned long_presses, came_back;                                            /* in all rounds: that these cases do occur */

/* Random hands on all keys, against what the keys have to do, written down in another way: from the raw readings of the past. */
static void random_keys(unsigned seed)
{
    MochaKeys k;
    unsigned display = DISPLAY_UNKNOWN, asleep = 2, will = 0, follows = 0, raw = 0, now = 0xffffffffu - 30000, i, step, presses[6] = { 0 }, taps = 0, tabs = 0, offs = 0, holds = 0, since = 0, reported = 0, counted = 0, glow = 0, outs = 0;
    unsigned char last[3] = { 0 };
    enum { NOBODY, OWNER, WINDOWS } dark = NOBODY;                                  /* who has switched the light off */

    dice = seed * 2654435761u | 1;
    mocha_keys_init(&k);
    for (step = 0; step < 20000; ++step, now += 20) {
        int finger = roll(4) == 0;
        unsigned char *r = k.report;

        if (roll(step % 2000 < 1000 ? 3 : 150) == 0) raw ^= 1u << roll(6);
        if (step % 2000 > 1700) { raw = 0; finger = 0; }                            /* now and then all is at rest, for six seconds */
        if (roll(100) == 0) display = roll(4);
        mocha_keys_step(&k, raw, finger, display, now);

        /* first the display of Windows (asleep 2: it has never been on), then the keys */
        if (display == DISPLAY_ON || display == DISPLAY_DIM) { if (dark == WINDOWS) { dark = NOBODY; ++follows; } asleep = 0; }
        else if (display == DISPLAY_OFF && !asleep) { if (!dark) dark = WINDOWS; asleep = 1; }

        if (finger || k.down || !step) glow = KEYS_GLOW_MS / 20;                    /* the lights of the touch keys, counted in steps */
        else if (glow && !--glow) ++outs;
        need(!(r[0] & ~7) && !(r[1] & ~7) && !(r[2] & ~1) && k.light <= 1);
        need(!(k.down & ~(k.stable | raw)) && !(k.down & k.ignore));
        need(!!(r[1] & HID_LOUDER) == !!(k.down & KEY_LOUDER) && !!(r[1] & HID_QUIETER) == !!(k.down & KEY_QUIETER) && !!(r[1] & HID_GO_BACK) == !!(k.down & KEY_BACK));
        need(!(k.down & KEY_HOME) || (r[0] & HID_WIN));
        for (i = 0; i < 6; ++i) if (k.down & ~counted & 1u << i) ++presses[i];
        if ((k.down & ~counted & KEY_TOUCH)) need(!finger && !dark);                 /* never out of the dark or under a hand */
        if (k.down & ~counted & KEY_MENU) ++taps;
        if ((r[0] & HID_TAB) && !(last[0] & HID_TAB)) ++tabs;
        need(!(r[0] & HID_TAB) || !(last[0] & HID_TAB));                             /* a tap, never held */
        if (k.down & ~counted & KEY_POWER) { since = now; will = !dark && asleep != 1; if (!will) dark = NOBODY; }    /* it wakes, or its release switches off */
        if ((k.down & KEY_POWER) && now - since == KEYS_HOLD_MS) ++holds;
        if (r[2]) { ++offs; need(!last[2] && now - since >= KEYS_HOLD_MS); dark = NOBODY; will = 0; }
        if ((counted & ~k.down & KEY_POWER) && will) dark = OWNER;
        need(k.light == !dark && k.glow == (!dark && glow));
        if (step % 2000 == 1999) need(!r[0] && !r[1] && !r[2] && !k.down && !k.ignore);
        counted = k.down; memcpy(last, r, 3); reported |= r[0] | r[1] << 8 | r[2] << 16;
    }
    need(outs == 10 && offs == holds && tabs <= taps && tabs > taps / 2 && reported == 0x10707);
    for (i = 0; i < 6; ++i) need(presses[i] > 20);
    long_presses += offs; came_back += follows;
}

static void snapshot(unsigned char *s, int chip)
{
    static const unsigned char head[] = { 'M', 'T', 'S', 'N', 1, 64, 3 };
    memset(s, 0, CHIP_SNAPSHOT_SIZE);
    memcpy(s, head, sizeof(head));
    s[16] = s[17] = chip >= MXT_1664T ? 0x4a : 0x20;
    s[18] = chip == MXT_1066T_HID ? 4 : chip >= MXT_1664T ? 3 : 2;
}

static unsigned tables[3], usable[3], gave_up, polls;
/* A chip whose tables are nonsense in count places, on a bus with noise. Nothing may be written, nothing may take long, and the bus has
 * to be fit for the firmware after every call. */
static void random_chip(unsigned seed, unsigned count, unsigned per_thousand)
{
    static const int chips[] = { S7040, S7040_NO_KEYS, MXT_1664T, MXT_1066T, MXT_1066T_HID, MXT_1664T_NO_KEYS };
    /* exactly as long as the driver gives them, so that a byte too many is noticed */
    unsigned char *s = malloc(CHIP_SNAPSHOT_SIZE), *record = malloc(CHIP_RECORD_SIZE);
    MochaChip *c = calloc(1, sizeof(*c));
    uint64_t begin;
    unsigned i;
    int chip;

    dice = seed * 2654435761u | 1;
    chip = chips[roll(6)];
    model_start(chip);
    snapshot(s, chip);
    if (roll(20) == 0) s[roll(CHIP_SNAPSHOT_SIZE)] = roll(256);
    if (count || per_thousand) model_spoil(seed * 40503u + 7, count, per_thousand);
    mocha_chip_hardware((void *)0x7000c700, (void *)0x60006000, (void *)0x6000d434, 10000);
    model_driver(1);
    begin = model_now();
    mocha_chip_attach(c, s, roll(50) ? CHIP_SNAPSHOT_SIZE : roll(CHIP_SNAPSHOT_SIZE));
    need(model_now() - begin < 1500000 && model_bus4_ready() && !model_fault()[0]);
    ++tables[c->kind];
    for (i = 0; i < 40; ++i) {
        unsigned keys;
        if (roll(4) == 0) model_finger(roll(10), roll(2), roll(1536), roll(2048));
        if (roll(4) == 0) model_touch_keys(roll(8));
        if (per_thousand && roll(20) == 0) model_fail(4, roll(3), roll(4), (1 + roll(2)) | (roll(2) ? FAIL_LOST : 0));
        model_advance(20000);
        begin = model_now();
        if (c->kind == CHIP_MXT) {
            unsigned status = mocha_chip_touch(c, record);
            need(status == 0 || status == CHIP_NOT_READY || status == CHIP_IO_ERROR);
            if (!status) { need(!memcmp(record, "MTCH\1\30", 6) && record[7] & 1 && record[7] < 4); ++usable[CHIP_MXT]; }
        }
        keys = mocha_chip_keys(c);
        need(!(keys & ~KEY_TOUCH));
        if (keys && c->kind) ++usable[c->kind];
        need(model_now() - begin < 300000 && !model_fault()[0]);
        model_fail(4, 0, 0, 0);
        if (c->kind == CHIP_FIRMWARE) { need(model_bus4_ready() && !mocha_chip_keys(c)); gave_up += i != 0; break; }
        need(model_bus4_ready());
        ++polls;
    }
    model_driver(0);
    free(s); free(record); free(c);
}

int main(int argc, char **argv)
{
    unsigned part = argc > 1 ? atoi(argv[1]) : 0, chips = argc > 2 ? atoi(argv[2]) : 6000, i;

    for (i = 1; i <= 12; ++i) random_keys(part * 1000 + i);
    need(long_presses > 50 && came_back > 50);
    for (i = 1; i <= 200; ++i) random_chip(part * 100000 + i, 0, 0);
    need(tables[CHIP_RMI] > 15 && tables[CHIP_MXT] > 50 && usable[CHIP_RMI] > 200 && usable[CHIP_MXT] > 1500 && !gave_up);
    for (i = 1; i <= chips; ++i) random_chip(part * 100000 + 1000 + i, roll(4), roll(3) ? 0 : roll(200));
    printf("%u chips left to the firmware, %u S7040 and %u mXT read by the driver, %u of them given up later, %u polls\n", tables[0], tables[1], tables[2], gave_up, polls);
    return 0;
}

#include "test_io.h"
#include "mocha_touch.h"
#include "mocha_touch_platform.h"
#include "mocha_touch_hw.h"
#include "chip.h"
#include "keys.h"

/* RST_DEV_V_SET (0x60006430) and _CLR (0x60006434), seen from RST_DEVICES_V. Only the written bit changes. */
#define RESET_ON 0xd8
#define RESET_OFF 0xdc
#define GIVE_UP_AFTER 60u
#define MXT_GIVE_UP_AFTER 10u

void mocha_chip_hardware(void *i2c, void *car, void *gpio, unsigned int ticks)
{
    struct mt_runtime fresh = { 0 };

    fresh.i2c = i2c;
    fresh.car = (unsigned char *)car + (MT_CAR_PHYS - 0x60006000UL);
    fresh.gpio = gpio;
    fresh.timeout_ticks = ticks;
    fresh.source = mt_read(fresh.car, MT_CAR_SOURCE) & MT_CLK_SOURCE_MASK;
    mocha_touch_hw = fresh;
}

static void settle(void)
{
    unsigned int begin = mt_ticks(), n = mocha_touch_hw.timeout_ticks / 1000 + 2; /* 10 us */

    while (mt_ticks() - begin < n) ;
}

static int cleared(unsigned int reg, unsigned int mask)
{
    unsigned int i;

    for (i = 0; i < 500; ++i) {
        if (!(mt_read(mocha_touch_hw.i2c, reg) & mask)) return 1;
        settle();
    }
    return 0;
}

/* A failed transfer leaves words in the FIFO, and the firmware never touches the bus again when it finds it like that. These are the
 * steps of reset_controller() in touch-platform/mocha_touch_platform.c. They end in the state that the firmware expects. */
static int reset_bus(void)
{
    struct mt_runtime *hw = &mocha_touch_hw;
    unsigned int i;

    mt_write(hw->car, RESET_ON, MT_CAR_BIT);
    settle();
    mt_write(hw->car, RESET_OFF, MT_CAR_BIT);
    settle();
    if (!mt_clock_live()) return -ENODEV;
    mt_write(hw->i2c, MT_CONFIG, MT_PACKET_CONFIG);
    mt_write(hw->i2c, MT_INT_MASK, 0);
    mt_write(hw->i2c, MT_CLK_DIV, MT_FAST_DIV);
    mt_write(hw->i2c, MT_SLAVE_CONFIG, mt_read(hw->i2c, MT_SLAVE_CONFIG) | 6);
    mt_write(hw->i2c, MT_SLAVE_ADDR1, 0xfc);
    mt_write(hw->i2c, MT_SLAVE_ADDR2, 0);
    mt_write(hw->i2c, MT_FIFO_CTRL, (7U << 5) | 3U);
    if (!cleared(MT_FIFO_CTRL, 3)) return -ETIMEDOUT;
    mt_write(hw->i2c, MT_INT_STATUS, MT_INT_CLEAR);
    mt_write(hw->i2c, MT_CONFIG_LOAD, 1);
    if (!cleared(MT_CONFIG_LOAD, 1)) return -ETIMEDOUT;
    for (i = 0; i < 500 && mt_idle() == -EBUSY; ++i) settle();
    return mt_idle();
}

static void failed(MochaChip *c)
{
    ++c->failures;
    ++c->streak;
    (void)reset_bus();
    mocha_touch_hw.offline = 0;
}

/* The decoder's way to the bus while it looks at the chip. It may select a page and ask for registers, and nothing else. */
int mocha_touch_boot_xfer(void *ctx, unsigned char addr, const unsigned char *w, unsigned nw, unsigned char *r, unsigned nr)
{
    int page = addr == MT_ADDR_RMI && nw == 2 && w && w[0] == 0xff;
    int ask = addr == MT_ADDR_MXT && nw == 10 && w && w[2] == 8 && w[5] == 0x51 && w[6] == 2;
    int ret;

    if (ctx || (!nr && !page && !ask)) return -EINVAL;
    ret = mt_transfer(addr, w, nw, r, nr, 1);
    if (ret && ret != -EINVAL) (void)reset_bus();
    return ret;
}

static int result(MochaChip *c, int why)
{
    c->result = (unsigned char)why;
    return why;
}

int mocha_chip_attach(MochaChip *c, const unsigned char *s, unsigned int length)
{
    static const unsigned char head[] = { 'M', 'T', 'S', 'N', 1, CHIP_SNAPSHOT_SIZE };
    struct mocha_touch_keys_info info = { 0 };
    MochaChip fresh = { 0 };
    unsigned int i;
    int found;

    fresh.failures = c->failures;
    *c = fresh;
    mocha_touch_hw.sealed_addr = mocha_touch_hw.offline = 0;
    if (length != CHIP_SNAPSHOT_SIZE) return result(c, CHIP_NO_SNAPSHOT);
    for (i = 0; i < sizeof(head); ++i)
        if (s[i] != head[i]) return result(c, CHIP_NO_SNAPSHOT);
    c->address = s[16];
    c->mode = s[18];
    if (s[6] != 3 || !((c->address == MT_ADDR_RMI && (c->mode == 1 || c->mode == 2)) ||
                       (c->address == MT_ADDR_MXT && (c->mode == 3 || c->mode == 4)))) return result(c, CHIP_NOT_FOUND);
    if (mt_idle()) return result(c, CHIP_BUS);

    if (c->address == MT_ADDR_RMI) found = mocha_touch_find_rmi_keys(&c->where);
    else {
        found = mocha_touch_attach_mxt(c->mode, &info);
        c->variant = info.variant;
        c->where = info.report_id;
        c->control = info.control;
    }
    if (found) {
        if (found < 0) ++c->failures;
        return result(c, found < 0 ? CHIP_NO_ANSWER : CHIP_NO_KEYS);
    }
    if (c->address == MT_ADDR_MXT && (c->control & 3) != 3) return result(c, CHIP_KEYS_OFF);
    mocha_touch_hw.sealed_addr = c->address;
    c->kind = c->address == MT_ADDR_RMI ? CHIP_RMI : CHIP_MXT;
    return result(c, CHIP_OK);
}

/* The order of the keys is the one in the stock device tree of each chip. */
static unsigned int meaning(const MochaChip *c)
{
    static const unsigned char usual[] = { KEY_MENU, KEY_HOME, KEY_BACK }, reversed[] = { KEY_BACK, KEY_HOME, KEY_MENU };
    const unsigned char *order = c->kind == CHIP_MXT && c->variant == 0x04 ? reversed : usual;
    unsigned int i, keys = 0;

    for (i = 0; i < 3; ++i)
        if (c->bits & (1u << i)) keys |= order[i];
    return keys;
}

unsigned int mocha_chip_keys(MochaChip *c)
{
    unsigned char bits;

    if (c->kind == CHIP_RMI) {
        if (c->rest) {
            --c->rest;
            return 0;
        }
        if (mocha_touch_read_rmi_keys(c->where, &bits)) {
            c->bits = 0;
            failed(c);
            c->rest = c->streak < 10 ? c->streak : 50;  /* 50 calls are a second */
            if (c->streak >= GIVE_UP_AFTER) {
                c->kind = CHIP_FIRMWARE;
                (void)result(c, CHIP_GAVE_UP);
            }
            return 0;
        }
        c->streak = 0;
        c->bits = bits;
    } else if (c->kind == CHIP_MXT) {
        c->bits = mocha_touch_mxt_keys();
    } else {
        return 0;
    }
    return meaning(c);
}

static void put16(unsigned char *p, unsigned int v)
{
    p[0] = (unsigned char)v;
    p[1] = (unsigned char)(v >> 8);
}

unsigned int mocha_chip_touch(MochaChip *c, unsigned char *p)
{
    struct mocha_touch_sample s;
    unsigned int i;
    int r;

    mocha_touch_hw.wire_queued = 0;
    r = mocha_touch_poll(&s);
    if (r < 0) {
        c->trusted = 0;
        if (mocha_touch_hw.offline) {           /* a transfer failed, or the clock is off */
            failed(c);
            mocha_touch_forget();
            if (c->streak >= MXT_GIVE_UP_AFTER) {
                c->kind = CHIP_FIRMWARE;        /* the firmware may still get along with the chip */
                c->bits = 0;
                (void)result(c, CHIP_GAVE_UP);
            }
        }
        return CHIP_IO_ERROR;
    }
    if (mocha_touch_hw.wire_queued) c->streak = 0;
    if (r == 1) {
        c->source = s.source;
        c->down = s.down;
        c->x = s.x;
        c->y = s.y;
        c->max_x = s.max_x;
        c->max_y = s.max_y;
        ++c->sequence;
        c->trusted = 1;
    }
    if (!c->trusted) return CHIP_NOT_READY;
    /* The 24 bytes of read_state() in touch-efi/overlay/mocha_touch.c */
    for (i = 0; i < CHIP_RECORD_SIZE; ++i) p[i] = 0;
    p[0] = 'M'; p[1] = 'T'; p[2] = 'C'; p[3] = 'H';
    p[4] = 1;
    p[5] = CHIP_RECORD_SIZE;
    p[6] = c->source;
    p[7] = (unsigned char)(1 | (c->down << 1));
    put16(p + 8, c->sequence);
    put16(p + 10, c->sequence >> 16);
    put16(p + 12, c->x);
    put16(p + 14, c->y);
    put16(p + 16, c->max_x);
    put16(p + 18, c->max_y);
    return 0;
}

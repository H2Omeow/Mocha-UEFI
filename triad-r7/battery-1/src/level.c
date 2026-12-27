#include "level.h"

void mocha_level_init(MochaLevel *l)
{
    MochaLevel fresh = { 0 };
    *l = fresh;
}

static unsigned int apart(unsigned int a, unsigned int b)
{
    return a > b ? a - b : b - a;
}

int mocha_level_sense(const MochaReading *r)
{
    return (r->flags & 8) && r->flags != 0xffff && r->percent <= 100 && r->mv >= 2500 && r->mv <= 4600;     /* flag 3: a battery is in */
}

int mocha_level_doubt(const MochaLevel *l)
{
    return l->agree || (l->misses && l->misses < LEVEL_MISSES);
}

int mocha_level_rate(const MochaLevel *l)
{
    int rate = (int)l->ma * l->mv / 1000;

    /* The gauge measures an average, the charger answers at once. Shortly after the plug was moved the two do not fit. */
    if ((l->state & LEVEL_DISCHARGING) ? rate > 0 : (l->state & LEVEL_CHARGING) ? rate < 0 : 0) return (int)0x80000000;
    return rate;
}

static void charger(MochaLevel *l, const MochaReading *r)
{
    unsigned char input = 0, charge = r->status >> 4 & 3;

    if (!r->charger) {
        if (l->charger_misses < LEVEL_CHARGER_MISSES) ++l->charger_misses;
        else if (l->ma >= LEVEL_CLEAR_MA) l->input = l->input_seen = LEVEL_ON_LINE | LEVEL_CHARGING;
        else if (l->ma <= -LEVEL_CLEAR_MA) l->input = l->input_seen = 0;
        return;
    }
    l->charger_misses = 0;
    /* Bit 2: the input has power. Kind 3 is the other direction, the tablet feeds a device. */
    if ((r->status & 4) && r->status >> 6 != 3) input = LEVEL_ON_LINE | (charge == 1 || charge == 2 ? LEVEL_CHARGING : 0);
    /* A plug makes contact several times. */
    if (input == l->input_seen) l->input = input;
    l->input_seen = input;
}

static void gauge(MochaLevel *l, const MochaReading *r)
{
    unsigned int percent = r->percent, needed = LEVEL_READINGS;

    if (!r->gauge || !mocha_level_sense(r)) {
        if (r->gauge) l->agree = 0;
        if (l->misses < LEVEL_MISSES && ++l->misses == LEVEL_MISSES) l->present = l->agree = 0;
        return;
    }
    l->misses = 0;
    l->mv = r->mv;
    l->ma = r->ma;
    l->kelvin10 = r->kelvin10;
    if (r->ma > -LEVEL_CLEAR_MA) l->drain = 0;
    else if (l->drain < LEVEL_READINGS) ++l->drain;

    if (percent < LEVEL_LOW && r->mv >= LEVEL_LOW_MV) percent = LEVEL_LOW;
    if (l->present && (percent == l->percent || (percent >= LEVEL_LOW && apart(percent, l->percent) <= LEVEL_STEP))) {
        l->percent = (unsigned char)percent;
        l->agree = 0;
        return;
    }
    l->agree = (unsigned char)(l->agree && apart(percent, l->next) <= 1 ? l->agree + 1 : 1);
    l->next = (unsigned char)percent;
    if (percent < LEVEL_LOW && (!l->present || apart(percent, l->percent) > LEVEL_STEP)) needed = LEVEL_LOW_READINGS;
    if (l->agree < needed) return;
    /* The full charge of this cell, as the gauge has learned it, only when the battery appears: Windows takes it for a constant. */
    if (!l->present) l->unit = (unsigned short)(r->full >= 1000 && r->full <= 10000 ? (r->full * 38u + 500) / 1000 : LEVEL_DESIGN);
    l->percent = (unsigned char)percent;
    l->present = 1;
    l->agree = 0;
}

int mocha_level_step(MochaLevel *l, const MochaReading *r)
{
    MochaLevel was = *l;

    if (r->asked) gauge(l, r);
    charger(l, r);
    if (!(l->input & LEVEL_ON_LINE)) l->drain = 0, l->state = LEVEL_DISCHARGING;
    else if (l->drain == LEVEL_READINGS) l->state = LEVEL_ON_LINE | LEVEL_DISCHARGING;      /* a weak supply, or a hungry tablet */
    else l->state = l->input;
    return was.present != l->present || (l->present && (was.state != l->state || was.percent != l->percent));
}

#include "supply.h"

static unsigned past(unsigned now, unsigned then) { return now - then; }
static int source(const SupplyLook *l) { return l->status & BQ_SOURCE; }
static int feeds(const SupplyLook *l) { return source(l) == BQ_FEEDS; }
static int power(const SupplyLook *l) { return !feeds(l) && (l->status & (BQ_SOURCE | BQ_GOOD)); }
/* In both of its last modes the chip tries to feed: 10 and 11. */
static int told_to(const SupplyLook *l) { return (l->config & BQ_BOOST) != 0; }

void mocha_supply_init(SupplyState *s)
{
    static const SupplyState empty = { SUPPLY_OFF };

    *s = empty;
    s->ceiling = LIMIT_LAST;
}

/* WHY_NOT_YET: nothing speaks against it. */
static unsigned char reason(SupplyState *s, const SupplyLook *l)
{
    if (l->id != ID_GROUND && (l->id != ID_UNKNOWN || s->id_lost >= SUPPLY_LOST || s->phase == SUPPLY_OFF)) return WHY_NO_ADAPTER;
    if (!l->pin && s->phase == SUPPLY_OFF) return WHY_NO_PIN;
    if (l->bus && power(l)) return WHY_POWER;
    if (!l->battery || l->percent < (s->phase == SUPPLY_OFF ? SUPPLY_START_PERCENT : SUPPLY_STOP_PERCENT)) return WHY_BATTERY;
    return WHY_NOT_YET;
}

static SupplyAct cut(SupplyState *s, unsigned char why)
{
    s->phase = SUPPLY_ENDS;
    s->why = why;
    return ACT_CUT;
}

/* The chip has not begun, or has given up. */
static SupplyAct failed(SupplyState *s, const SupplyLook *l, unsigned char why)
{
    s->paused = 1;
    s->pause = l->now;
    if (++s->tries >= SUPPLY_TRIES) s->blocked = 1;
    return cut(s, why);
}

static SupplyAct charge(SupplyState *s, const SupplyLook *l)
{
    unsigned char now = l->input & BQ_LIMIT, want;
    int gap = past(l->now, s->seen) > LIMIT_GAP_MS;

    s->seen = l->now;

    if (!power(l)) {
        if (s->powered) {
            if (s->own && past(l->now, s->raised) < LIMIT_FELL_MS && s->ceiling > LIMIT_FIRST - 1 && s->limit <= s->ceiling) s->ceiling = s->limit - 1;
            s->power_gone = l->now;
        } else if (s->ceiling != LIMIT_LAST && past(l->now, s->power_gone) >= LIMIT_NEW_MS) {
            s->ceiling = LIMIT_LAST;
        }
        s->powered = s->looked = s->given_up = s->misses = 0;
        if (!s->own) return ACT_NOTHING;
        /* The chip chooses again when the next plug comes. Until then the register is as it was. */
        if (now == s->before || ++s->own > LIMIT_TRIES) {
            s->own = 0;
            return ACT_NOTHING;
        }
        s->limit = s->before;
        return ACT_LIMIT;
    }
    if (!s->powered) {
        if (past(l->now, s->power_gone) >= LIMIT_NEW_MS) s->ceiling = LIMIT_LAST;
        s->powered = 1;
        s->power_since = l->now;
    } else if (gap) {
        /* It may be another plug by now. */
        s->looked = 0;
        s->power_since = l->now;
    }
    if (past(l->now, s->power_since) < LIMIT_SETTLE_MS || l->id == ID_GROUND) return ACT_NOTHING;
    if (!s->looked) {
        s->looked = 1;
        return ACT_LOOK;
    }
    if (l->port != PORT_CHARGER || source(l) != BQ_USB || !(l->status & BQ_GOOD) || s->given_up) {
        if (l->port == PORT_COMPUTER) s->ceiling = LIMIT_LAST;          /* so the next charger is another one */
        if (!s->own) return ACT_NOTHING;
        s->own = 0;
        s->limit = s->before;
        return now > s->before ? ACT_LIMIT : ACT_NOTHING;
    }
    if (s->own && now != s->limit) {
        /* Our step is not there. The chip has chosen again: that is a plug that was changed between two looks, maybe to a computer. Or the write was
         * lost. Both begin again with a look at the data lines. */
        s->own = s->looked = 0;
        s->power_since = l->now;
        if (++s->misses >= LIMIT_TRIES) s->given_up = 1;
        return ACT_NOTHING;
    }
    if (!s->own) s->before = now;
    want = s->ceiling;
    if (!l->battery || l->kelvin10 < LIMIT_COLD || l->kelvin10 > LIMIT_WARM || want < s->before) want = s->before;
    if (want == now) return ACT_NOTHING;
    if (want > now) {
        if (s->own && past(l->now, s->raised) < LIMIT_STEP_MS) return ACT_NOTHING;
        want = now + 1 < LIMIT_FIRST ? LIMIT_FIRST : now + 1;
        if (want > s->ceiling) return ACT_NOTHING;
    }
    s->own = 1;
    s->limit = want;
    s->raised = l->now;
    return ACT_LIMIT;
}

SupplyAct mocha_supply_step(SupplyState *s, const SupplyLook *l)
{
    unsigned char why;

    s->lost = l->bus ? 0 : s->lost < 255 ? s->lost + 1 : 255;
    s->id_lost = l->id != ID_UNKNOWN ? 0 : s->id_lost < 255 ? s->id_lost + 1 : 255;
    s->ground = l->id != ID_GROUND ? 0 : s->ground < 255 ? s->ground + 1 : 255;
    if (l->id != ID_GROUND && l->id != ID_UNKNOWN) s->blocked = s->tries = 0;
    if (s->paused && past(l->now, s->pause) >= SUPPLY_PAUSE_MS) s->paused = 0;
    why = reason(s, l);

    switch (s->phase) {
    case SUPPLY_OFF:
        if (!l->bus) return ACT_NOTHING;
        if (told_to(l) || feeds(l)) return cut(s, WHY_LEFT_ON);         /* nobody here has asked for it */
        if (why != WHY_NOT_YET) {
            /* The reason of the last end stays, as long as the adapter does. */
            if (!s->blocked && !s->paused) s->why = why;
            return charge(s, l);
        }
        if (s->own) return charge(s, l);
        if (s->blocked || s->paused || s->ground < SUPPLY_GROUND) return ACT_NOTHING;
        s->phase = SUPPLY_BEGINS;
        s->why = WHY_NOT_YET;
        s->powered = s->looked = 0;
        s->since = s->kicked = l->now;
        return ACT_FEED;

    case SUPPLY_BEGINS:
        if (why != WHY_NOT_YET) return cut(s, why);
        if (s->lost >= SUPPLY_LOST) return failed(s, l, WHY_SILENT);
        if (l->bus && feeds(l) && told_to(l)) {
            s->phase = SUPPLY_ON;
            s->since = l->now;
            s->odd = 0;
            return ACT_NOTHING;
        }
        return past(l->now, s->since) >= SUPPLY_BEGIN_MS ? failed(s, l, WHY_NOT_STARTED) : ACT_NOTHING;

    case SUPPLY_ON:
        if (why != WHY_NOT_YET) return cut(s, why);
        if (s->lost >= SUPPLY_LOST) return failed(s, l, WHY_SILENT);
        if (l->bus) s->odd = feeds(l) && told_to(l) ? 0 : s->odd + 1;
        if (s->odd >= SUPPLY_ODD) return failed(s, l, WHY_CHIP);
        if (s->tries && past(l->now, s->since) >= SUPPLY_FINE_MS) s->tries = 0;
        return ACT_NOTHING;

    default:
        if (!l->bus || told_to(l) || feeds(l)) return ACT_CUT;
        s->phase = SUPPLY_OFF;
        return ACT_RESTORE;
    }
}

int mocha_supply_kick(SupplyState *s, const SupplyLook *l)
{
    if (!l->bus || !(l->timer & BQ_WATCH) || (s->phase != SUPPLY_ON && !(s->phase == SUPPLY_OFF && s->own))) return 0;
    if (past(l->now, s->kicked) < SUPPLY_KICK_MS) return 0;
    s->kicked = l->now;
    return 1;
}

SupplyAct mocha_supply_end(SupplyState *s, const SupplyLook *l)
{
    if (s->phase == SUPPLY_BEGINS || s->phase == SUPPLY_ON) return cut(s, WHY_STOPPED);
    if (s->phase == SUPPLY_ENDS) {
        if (!l->bus || told_to(l) || feeds(l)) return ACT_CUT;
        s->phase = SUPPLY_OFF;
        return ACT_RESTORE;
    }
    if (!s->own || (l->bus && (l->input & BQ_LIMIT) == s->before) || ++s->own > LIMIT_TRIES + 1) {
        s->own = 0;
        return ACT_NOTHING;
    }
    s->limit = s->before;
    return ACT_LIMIT;
}

/* What to do with the plug of the tablet: feed 5 V to a device, or take more from a charger. No Windows and no hardware access here, so the tests
 * compile this file too. One step after every look at the chips, which gives at most one act. The act may fail: the next look shows it.
 *
 * Feeding:
 *   - only with an adapter that has the ID contact on ground, seen twice, with no power on the plug, and with a battery that is known and not low
 *   - never more than 0.5 A
 *   - it ends at once when the adapter is gone or the battery is low, and when the chips are silent for LOST rounds
 *   - if the chip gives up (overload), three tries, then only after the adapter was out
 *   - an end is only an end when the chip says so. Until then every round tries again
 *
 * Charging: only the limit for the current out of the plug changes, step by step, up to 1.5 A, and only if the plug says that it is a charger. That
 * is what the USB standard allows for every one of them. A computer stays at what the chip has chosen. Voltage and current of the battery are never
 * touched. */
#ifndef MOCHA_SUPPLY_H
#define MOCHA_SUPPLY_H

enum { ID_UNKNOWN, ID_OPEN, ID_GROUND, ID_OTHER };
enum { PORT_UNKNOWN, PORT_COMPUTER, PORT_CHARGER, PORT_DIVIDER };       /* the last: a charger with a sign of its own on the data lines */

/* Registers of the charger bq24192. */
enum {
    BQ_LIMIT = 7, BQ_ASLEEP = 0x80,                                     /* register 0 */
    BQ_RESETS = 0xc0, BQ_KICK = 0x40, BQ_MODE = 0x30, BQ_BOOST = 0x20, BQ_CHARGE = 0x10, BQ_MORE = 1,   /* register 1 */
    BQ_WATCH = 0x30, BQ_WATCH_40 = 0x10, BQ_RESERVED = 1,               /* register 5 */
    BQ_SOURCE = 0xc0, BQ_FEEDS = 0xc0, BQ_USB = 0x40, BQ_ADAPTER = 0x80, BQ_GOOD = 4        /* register 8 */
};

enum {
    SUPPLY_START_PERCENT = 20, SUPPLY_STOP_PERCENT = 15,
    SUPPLY_GROUND = 2,          /* looks that have to see the adapter */
    SUPPLY_LOST = 3,            /* looks without an answer that end it */
    SUPPLY_ODD = 2,             /* looks in a row in which the chip does not feed: one of them may be a wrong byte */
    SUPPLY_BEGIN_MS = 1500,     /* the chip needs 220 ms */
    SUPPLY_PAUSE_MS = 5000,     /* after a failure */
    SUPPLY_TRIES = 3,
    SUPPLY_FINE_MS = 60000,     /* after that the earlier failures are forgotten */
    SUPPLY_KICK_MS = 8000,      /* the watch of the chip runs for 40 s: if Windows dies, the 5 V end */
    LIMIT_SETTLE_MS = 1500, LIMIT_STEP_MS = 3000,
    LIMIT_FIRST = 3, LIMIT_LAST = 5,            /* 0.9 A, 1.2 A, 1.5 A */
    LIMIT_FELL_MS = 6000,       /* the power went so soon after a step: the step was too much */
    LIMIT_NEW_MS = 10000,       /* the plug was empty for so long: another charger */
    LIMIT_TRIES = 3,
    LIMIT_GAP_MS = 1250,        /* nobody has looked for so long: long enough to change the plug */
    LIMIT_COLD = 2782, LIMIT_WARM = 3182        /* 0.1 K: 5 to 45 degrees */
};

typedef struct {
    unsigned now;                                   /* ms, may wrap */
    unsigned char bus;                              /* the charger has answered every question */
    unsigned char input, config, timer, status;     /* its registers 0, 1, 5 and 8 */
    unsigned char id;                               /* ID_* */
    unsigned char pin;                              /* the pin that allows the 5 V can be driven */
    unsigned char port;                             /* PORT_*: what the last look at the data lines has found */
    unsigned char battery, percent;                 /* the battery is known */
    unsigned short kelvin10;
} SupplyLook;

typedef enum {
    ACT_NOTHING,
    ACT_FEED,           /* the pin, the watch, then register 1: feed, 0.5 A */
    ACT_CUT,            /* register 1 as it was before, or: charge. The pin off */
    ACT_RESTORE,        /* it is off: watch and pin as they were */
    ACT_LOOK,           /* at the data lines */
    ACT_LIMIT           /* register 0: the limit in SupplyState.limit */
} SupplyAct;

typedef enum { SUPPLY_OFF, SUPPLY_BEGINS, SUPPLY_ON, SUPPLY_ENDS } SupplyPhase;

/* Why it does not feed, or no more. For the notes. */
enum {
    WHY_NOT_YET, WHY_NO_ADAPTER, WHY_POWER, WHY_BATTERY, WHY_NO_PIN, WHY_SILENT, WHY_CHIP, WHY_NOT_STARTED, WHY_STOPPED, WHY_LEFT_ON, WHY_KINDS
};

typedef struct {
    SupplyPhase phase;
    unsigned char ground, lost, id_lost, odd, tries, why;
    unsigned char blocked;          /* until the adapter is out */
    unsigned char paused;           /* until pause */
    unsigned since, pause, kicked;
    /* charging */
    unsigned char powered, looked, limit, before, own, ceiling, misses, given_up;
    unsigned power_since, power_gone, raised, seen;
} SupplyState;

void mocha_supply_init(SupplyState *s);
SupplyAct mocha_supply_step(SupplyState *s, const SupplyLook *l);
/* Something of ours is in the chip: the driver has to write the bit that keeps its watch from biting. */
int mocha_supply_kick(SupplyState *s, const SupplyLook *l);
/* The driver stops: from now on it only ends what there is. */
SupplyAct mocha_supply_end(SupplyState *s, const SupplyLook *l);

#endif

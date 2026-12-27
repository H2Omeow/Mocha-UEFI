/* From what the gauge and the charger say to what Windows gets to know. No Windows and no hardware access here, so the tests compile this file too.
 *
 * Windows shuts down at the first reading below the critical level (5 %), so a wrong low reading must never get through:
 *   - a level that jumps, or one below 10 %, needs three readings that agree
 *   - one below 10 % that comes with a jump, or is the first of all, needs ten: a gauge that starts again says 0 for a few seconds
 *   - below 10 % the voltage has to fit too, otherwise it is 10 % */
#ifndef MOCHA_LEVEL_H
#define MOCHA_LEVEL_H

enum { LEVEL_ON_LINE = 1, LEVEL_DISCHARGING = 2, LEVEL_CHARGING = 4 };      /* as PowerState in BATTERY_STATUS */

enum {
    LEVEL_READINGS = 3,         /* so many have to agree */
    LEVEL_LOW_READINGS = 10,    /* the same below LEVEL_LOW, if the level before was not near */
    LEVEL_STEP = 3,             /* percent: a larger step is a jump */
    LEVEL_LOW = 10,             /* percent */
    LEVEL_LOW_MV = 3800,        /* a cell with less than LEVEL_LOW in it has less than this, unless it is being charged */
    LEVEL_MISSES = 6,           /* rounds without the gauge in a row, then there is no battery any more */
    LEVEL_CHARGER_MISSES = 3,   /* rounds without the charger in a row, then the current decides */
    LEVEL_CLEAR_MA = 50,        /* a current of this size is certainly in or out */
    LEVEL_DESIGN = 248          /* mWh in one percent: 6520 mAh * 3.8 V / 100 */
};

/* One round of questions. */
typedef struct {
    unsigned char asked;            /* the gauge was asked too. The charger always is */
    unsigned char gauge, charger;   /* it has answered every question */
    unsigned char status;           /* charger, register 8 */
    unsigned short flags, percent, mv, kelvin10;    /* kelvin10: temperature, in 0.1 K */
    short ma;                       /* into the battery is positive */
    unsigned short full;            /* mAh, 0 if nobody asked */
} MochaReading;

typedef struct {
    /* for Windows, once there is a battery */
    unsigned char present;
    unsigned char state;            /* LEVEL_* */
    unsigned char percent;
    unsigned short mv, kelvin10, unit;      /* unit: mWh in one percent */
    short ma;
    /* on the way there */
    unsigned char next, agree;      /* a level that needs more readings, and how many have said so */
    unsigned char misses, charger_misses;
    unsigned char input, input_seen;        /* LEVEL_ON_LINE | LEVEL_CHARGING of the charger: in force, and of the last answer */
    unsigned char drain;            /* readings in a row with a current out of the battery although there is power */
} MochaLevel;

void mocha_level_init(MochaLevel *l);
/* 0: Windows has nothing new to learn. */
int mocha_level_step(MochaLevel *l, const MochaReading *r);
/* Whether the readings of the gauge make sense at all. */
int mocha_level_sense(const MochaReading *r);
/* The gauge has to be asked again soon, not only at its usual time. */
int mocha_level_doubt(const MochaLevel *l);
/* mW, negative out of the battery, or 0x80000000: not known. */
int mocha_level_rate(const MochaLevel *l);

#endif

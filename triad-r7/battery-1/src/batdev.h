/* The battery for Windows, on the devnode of the touch screen, by way of battc.sys. If any of it fails, touch screen and keys go on as before, and
 * Windows sees no battery, as with the earlier drivers. */
#ifndef MOCHA_BATDEV_H
#define MOCHA_BATDEV_H
#include <ntddk.h>
#include <wdf.h>
#include <batclass.h>
#include "bus2.h"
#include "level.h"

enum {
    BATTERY_ROUND_MS = 2000,        /* the charger is asked: a plug that is moved shows soon */
    BATTERY_GAUGE_ROUNDS = 5,       /* the gauge only every 10 s, unless something is in doubt */
    BATTERY_FIRST_MS = 500,
    BATTERY_WRITE_AGAIN_MS = 10000,
    BATTERY_SAMPLE_S = 600          /* a line in the diary at least so often */
};

enum { DIARY = 40, DIARY_FIRST = 8 };   /* the first lines stay, of the others the last ones */
enum { WHY_NEWS = 1, WHY_GAUGE = 2, WHY_NONSENSE = 4, WHY_CHARGER = 8, WHY_WAIT = 16, WHY_SAMPLE = 32 };
enum { ASKED_TAG, ASKED_INFORMATION, ASKED_STATUS, ASKED_NOTIFY, ASKED_KINDS };

typedef struct _MOCHA_BATTERY_LINE {
    ULONG when;                     /* seconds since the start of the device, WHY_* in the highest byte */
    USHORT flags;
    UCHAR percent, shown;           /* of the gauge, and what Windows has been told (0xff: no battery) */
    USHORT mv, ma;
    USHORT kelvin10;
    UCHAR charger;                  /* its register 8 */
    UCHAR state;                    /* LEVEL_*, and in the upper half how many readings agree */
} MOCHA_BATTERY_LINE;

/* Kept in the registry of the device ("Device Parameters", value MochaBattery), so that the card tells what happened. notes.py reads it. */
typedef struct _MOCHA_BATTERY_NOTES {
    ULONG version, size;
    ULONG open_status, class_status;        /* the registers; battc.sys */
    ULONG found[BUS2_WORDS];
    ULONG gauge_status, charger_status;     /* of the last question without an answer */
    ULONG charger_id;                       /* its register 10, and 0x100: it was read */
    USHORT remaining, full, design, unit;   /* mAh, mAh, mAh of the gauge when the battery appeared; mWh in one percent */
    ULONG batteries;                        /* how often one has appeared */
    ULONG lines;                            /* of the diary, all that there were */
    MOCHA_BATTERY_LINE diary[DIARY];
    /* A change of these alone is not written. */
    ULONG asked[ASKED_KINDS];               /* by Windows */
    ULONG gauge_failures, charger_failures; /* rounds with a question that got no answer */
    ULONG nonsense;                         /* rounds in which the gauge has answered with something that no battery can be */
    ULONG rounds;
} MOCHA_BATTERY_NOTES;

typedef struct _MOCHA_BATDEV {
    WDFDEVICE device;
    WDFTIMER timer;                 /* NULL: there is no battery, because Windows has refused one of these objects */
    WDFWAITLOCK round_lock;         /* one round at a time, and none once the device stops */
    WDFWAITLOCK class_lock;         /* for battery */
    WDFSPINLOCK shown_lock;         /* for shown and tag */
    PVOID battery;                  /* what battc.sys calls it */
    BOOLEAN polling;
    MOCHA_BUS2 bus;
    MochaLevel level;               /* belongs to the round */
    MochaLevel shown;               /* its copy for the questions of Windows */
    ULONG tag;                      /* counts the batteries, 0 before the first */
    ULONG until_gauge;              /* rounds */
    ULONG started, sampled, written;
    volatile LONG asked[ASKED_KINDS];
    MOCHA_BATTERY_NOTES notes, old;
} MOCHA_BATDEV, *PMOCHA_BATDEV;

NTSTATUS mocha_batdev_create(PMOCHA_BATDEV b, WDFDEVICE device, PFN_WDF_TIMER round);     /* DeviceAdd */
VOID mocha_batdev_open(PMOCHA_BATDEV b);        /* PrepareHardware */
VOID mocha_batdev_close(PMOCHA_BATDEV b);       /* ReleaseHardware */
VOID mocha_batdev_start(PMOCHA_BATDEV b);       /* D0Entry */
VOID mocha_batdev_stop(PMOCHA_BATDEV b);        /* D0Exit */
VOID mocha_batdev_attach(PMOCHA_BATDEV b);      /* SelfManagedIoInit, once */
VOID mocha_batdev_detach(PMOCHA_BATDEV b);      /* SelfManagedIoCleanup, once */
VOID mocha_batdev_round(PMOCHA_BATDEV b);       /* the timer */
/* TRUE: this was a request for the battery, and status is what the dispatch routine has to return. */
BOOLEAN mocha_batdev_control(PMOCHA_BATDEV b, PIRP irp, PNTSTATUS status);

#endif

/* The plug of the tablet, next to the battery on the devnode of the touch screen: 5 V for a device at an adapter, more current from a charger. What
 * to do when is in supply.h. Shares the bus and the lock of the battery (batdev.h). If any of it fails, everything else goes on as before. */
#ifndef MOCHA_USBDEV_H
#define MOCHA_USBDEV_H
#include "batdev.h"
#include "supply.h"
#include "pmic.h"
#include "port.h"

enum { USB_FIRST_MS = 1500, USB_ROUND_MS = 1000, USB_BUSY_ROUND_MS = 500, USB_WRITE_AGAIN_MS = 10000, USB_SAMPLE_S = 60, USB_SAMPLES = 5, USB_LATER_S = 600,
       USB_END_TRIES = 12, USB_END_MS = 25 };
enum { USB_LINES = 48, USB_FIRST_LINES = 16, CHARGER_WORDS = 8 };
enum { USB_CHANGED = 1, USB_SAMPLE = 2, USB_LAST = 4 };

typedef struct _MOCHA_USB_LINE {
    ULONG when;                     /* seconds since the start of the device, USB_* in the highest byte */
    UCHAR phase, why, act, id;      /* id: what the power chip has said, 0xff: nothing */
    UCHAR status, input, config, port;      /* registers 8, 0 and 1 of the charger */
    USHORT mv, ma;                  /* of the battery, positive: into it */
    UCHAR percent, tries;
    USHORT fault;                   /* register 9 of the charger, read twice, after a failure */
} MOCHA_USB_LINE;

/* Kept in the registry of the device, value MochaUsb. ../notes.py reads it. */
typedef struct _MOCHA_USB_NOTES {
    ULONG version, size;
    ULONG open_status;
    ULONG lock_status;              /* of the last use of the power chip */
    ULONG charger_status;           /* of the last question or order without an answer */
    ULONG feeds, cuts, limits, looks;       /* orders */
    ULONG fed_s;                    /* seconds with 5 V */
    ULONG port[PORT_WORDS], port_now[PORT_WORDS];   /* at the start, and at the last line */
    UCHAR charger[CHARGER_WORDS];   /* its registers 0 to 7 at the start */
    UCHAR pmic[PMIC_FOUND];
    UCHAR charger_seen, pmic_seen;
    ULONG lines;                    /* all that there were */
    MOCHA_USB_LINE diary[USB_LINES];
    /* A change of these alone is not written. */
    ULONG rounds, failures, pmic_failures, kicks;
} MOCHA_USB_NOTES;

typedef struct _MOCHA_USBDEV {
    PMOCHA_BATDEV battery;
    WDFTIMER timer;                 /* NULL: Windows has refused it */
    BOOLEAN polling, watch_ours, config_known;
    UCHAR watch_before, config_before, port_kind;
    SupplyState state;
    MOCHA_PMIC pmic;
    MOCHA_PORT port;
    MOCHA_USB_LINE last;
    USHORT fault;
    ULONG started, sampled, samples, written, fed_since;
    MOCHA_USB_NOTES notes, old;
} MOCHA_USBDEV, *PMOCHA_USBDEV;

NTSTATUS mocha_usbdev_create(PMOCHA_USBDEV u, PMOCHA_BATDEV battery, WDFDEVICE device, PFN_WDF_TIMER round);     /* DeviceAdd, after the battery */
VOID mocha_usbdev_open(PMOCHA_USBDEV u);        /* PrepareHardware, after the battery */
VOID mocha_usbdev_close(PMOCHA_USBDEV u);       /* ReleaseHardware, before the battery */
VOID mocha_usbdev_start(PMOCHA_USBDEV u);       /* D0Entry */
VOID mocha_usbdev_stop(PMOCHA_USBDEV u);        /* D0Exit, before the battery */
VOID mocha_usbdev_round(PMOCHA_USBDEV u);       /* the timer */

#endif

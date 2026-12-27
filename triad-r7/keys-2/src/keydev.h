/* The keys as a second HID device next to the touch screen, on the same devnode. If any of it fails, the touch screen goes on as before. */
#ifndef MOCHA_KEYDEV_H
#define MOCHA_KEYDEV_H
#include <ntddk.h>
#include <wdf.h>
#include <vhf.h>
#include "keys.h"
#include "chip.h"
#include "board.h"

/* Kept in the registry of the device ("Device Parameters", value MochaKeys), so that the card tells what happened. notes.py reads it. */
typedef struct _MOCHA_KEY_NOTES {
    ULONG version, size;
    ULONG create_status, board_status;
    ULONG lines[6];             /* after the setup: port Q mode, direction, levels; pins of power, volume up, volume down */
    ULONG chip;                 /* kind, result, mode, address: one byte each, from the lowest */
    ULONG chip_details;         /* variant, control, 16 bits where */
    ULONG chip_evidence;        /* how far the look at an mXT came (enum mxt_probe_flag in the decoder) */
    ULONG chip_failures;
    ULONG seen;                 /* KEY_* */
    ULONG light;                /* brightness that comes back; 0 dark, 1 lit, 2 not known; control byte of the chip; DISPLAY_*. One byte each */
    ULONG light_status, light_failures;
    ULONG submit_status, submit_failures;
    ULONG glow_found[GLOW_WORDS];   /* the lights of the touch keys: as the firmware has left them */
    ULONG glow_lit[GLOW_WORDS];     /* and when they were switched on for the first time */
    /* A change of these alone is not written. */
    ULONG reports, lights, glows, ticks, displays;
} MOCHA_KEY_NOTES;

typedef struct _MOCHA_KEYDEV {
    WDFDEVICE device;
    VHFHANDLE vhf;
    MOCHA_BOARD board;
    MochaKeys keys;
    MochaChip chip;
    BOOLEAN running;                /* both the HID device and the registers are there */
    UCHAR sent[KEYS_REPORTS];       /* what Windows has taken */
    UCHAR lit;                      /* the light as it is, keys.light is as it has to be */
    UCHAR glowing;                  /* the same for the lights of the touch keys and keys.glow */
    ULONG tries, next_try;          /* looks at the touch chip */
    ULONG dark_streak;              /* failed attempts in a row to switch the light on */
    ULONG waits;                    /* attempts in a row to switch it off that found the bus in use */
    ULONG written;                  /* time of the last write of the notes */
    PVOID display_handle;
    volatile LONG display;          /* DISPLAY_*, written by the power manager */
    volatile LONG displays;         /* and how often */
    MOCHA_KEY_NOTES notes, old;
} MOCHA_KEYDEV, *PMOCHA_KEYDEV;

NTSTATUS mocha_keydev_create(PMOCHA_KEYDEV k, WDFDEVICE device);    /* PrepareHardware */
VOID mocha_keydev_destroy(PMOCHA_KEYDEV k);                         /* ReleaseHardware */
VOID mocha_keydev_start(PMOCHA_KEYDEV k);                           /* D0Entry */
VOID mocha_keydev_stop(PMOCHA_KEYDEV k);                            /* D0Exit */
/* Once for each tick of the timer, before the touch screen is read. TRUE: from now on the driver reads the touch chip itself. */
BOOLEAN mocha_keydev_look(PMOCHA_KEYDEV k, ULONG now);
/* Only then: the record that the firmware variable would give, and the status of reading it. */
NTSTATUS mocha_keydev_touch(PMOCHA_KEYDEV k, UCHAR record[CHIP_RECORD_SIZE]);
/* Once for each tick, after the touch screen. finger: something touches it. */
VOID mocha_keydev_tick(PMOCHA_KEYDEV k, ULONG now, BOOLEAN finger);

#endif

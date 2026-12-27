/* What the parts of SdhciEmmc.sys share. */
#ifndef EMMC_H
#define EMMC_H

#include <ntifs.h>
#include <sdport.h>
#include "core.h"
#include "regs.h"

/* ---- the record ---- */

/* How far the start came. */
enum { STEP_RESOURCES = 1, STEP_SETTINGS, STEP_CLOCK, STEP_REGISTERS, STEP_CONTROLLER, STEP_READY };

enum { NOTE_FIRST = 48, NOTE_LAST = 16 };
typedef struct {
    u8 index, gate;             /* gate: GATE_*, + 0x80 if it came with data */
    u16 blocks;
    u32 argument, answer, status, ms;   /* answer: only a status or the voltages, never the name or the number of the chip */
} EmmcNoteCommand;

/* One value in the registry key of the device, read by ../notes.py. Only 32 bit numbers up to the commands. */
typedef struct {
    u32 version, bytes, step, status, ms;
    u32 settings_status, settings_error, clock_status, base_hz;
    u32 chip, width, max_khz, table, tap, trim;
    u32 capabilities, capabilities2, host_version, host, host2, state, clock, tegra_clock, tegra_misc;   /* as found, before anything is written */
    u32 sectors, revision, types, boot;
    u32 look, look_sector, look_status, found, shown, left_out, shortened;
    u32 khz, chip_width, slower;
    u32 commands, blocks, replaced, writes_refused, refused, silent, errors, crc_errors, resets, line_resets, stops, repeats, sent_again, last_error;
    EmmcNoteCommand first[NOTE_FIRST], last[NOTE_LAST];
} EmmcNotes;

/* What looking for the partition table gave. */
enum { LOOK_NOT_YET, LOOK_USUAL, LOOK_VIEW, LOOK_NONE, LOOK_UNREADABLE, LOOK_UNFIT };

/* ---- one controller with its chip ---- */

typedef struct EmmcSlot {
    PDEVICE_OBJECT device;      /* the controller, as the port made it */
    struct EmmcSlot *next;      /* all that were started */
    PDEVICE_OBJECT board;       /* the device as ACPI has it */
    PUCHAR base;                /* registers */
    volatile LONG ready;        /* 0: nothing here may touch a register */
    EmmcSettings settings;
    ULONG base_hz, can;         /* can: the capabilities register */
    BOOLEAN wide;               /* the clock divider of version 3 */

    /* Only the callbacks at passive level, and the port calls one after the other. */
    ULONG wanted_khz;
    BOOLEAN fast;               /* high speed timing */
    BOOLEAN looked;

    /* Under the lock. */
    KSPIN_LOCK lock;
    PSDPORT_REQUEST active;     /* the phase that is on its way */
    ULONGLONG began;            /* since when */
    PSDPORT_REQUEST transfer;   /* the same request over all phases of a transfer */
    NTSTATUS trouble;           /* an error that came between two phases */
    ULONG early;                /* the end of the transfer, seen before anyone waited for it */
    ULONG sector;               /* of the next block */
    ULONG argument, command, events;    /* what was sent last, and what has to come for it */
    ULONG repeats;
    USHORT left;                /* blocks */
    BOOLEAN stand_in;           /* the chip was asked for its status instead */
    BOOLEAN open;               /* a read of many blocks has begun, and has not come to its end */
    BOOLEAN resetting;
    volatile BOOLEAN polling;   /* the interrupt must leave the events alone */
    ULONG address;              /* of the chip, as in the arguments */
    ULONG chip_width;           /* what the chip is set to */
    EmmcSize size;
    EmmcNoteCommand *line;

    EmmcView view;              /* made before Windows reads the first sector, never changed later */

    EmmcNotes notes, copy;
    ULONGLONG since;
    KEVENT stop;
    HANDLE thread;
} EmmcSlot;

/* board.c */
NTSTATUS emmc_board_settings(EmmcSlot *s);
NTSTATUS emmc_board_clock(EmmcSlot *s, PULONG hz);

/* notes.c. The first one is called by Initialize until the thread runs, and then only by the thread. */
VOID emmc_notes_write(EmmcSlot *s, BOOLEAN flush);
VOID emmc_notes_start(EmmcSlot *s);
VOID emmc_notes_stop(EmmcSlot *s);

#endif

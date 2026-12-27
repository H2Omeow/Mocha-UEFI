/* Registers of the Tegra K1 that the keys need: the three GPIO lines, and the backlight chip on I2C1. */
#ifndef MOCHA_BOARD_H
#define MOCHA_BOARD_H
#include <ntddk.h>

typedef struct _MOCHA_BOARD {
    PUCHAR car, gpio, pins, i2c;    /* 0x60006000, 0x6000d000, 0x70003000, 0x7000c000 */
    PKEVENT bus;                    /* whoever uses I2C1 holds this event: the audio driver does the same */
    HANDLE bus_handle;
    UCHAR brightness;               /* as the firmware has set it, read when the light goes off for the first time */
    UCHAR packet;
} MOCHA_BOARD, *PMOCHA_BOARD;

NTSTATUS mocha_board_open(PMOCHA_BOARD b);
VOID mocha_board_close(PMOCHA_BOARD b);
ULONG mocha_board_buttons(PMOCHA_BOARD b);                  /* KEY_POWER | KEY_LOUDER | KEY_QUIETER */
VOID mocha_board_lines(PMOCHA_BOARD b, ULONG lines[6]);     /* for the notes: port Q (mode, direction, levels), pin settings */
NTSTATUS mocha_board_light(PMOCHA_BOARD b, BOOLEAN on);

#endif

/* Registers of the Tegra K1 that the keys need: the three GPIO lines, the backlight chip on I2C1, and the PWM channel that lights the touch
 * keys. */
#ifndef MOCHA_BOARD_H
#define MOCHA_BOARD_H
#include <ntddk.h>

/* The lights of the touch keys, for the notes: clock (1 it runs, 2 in reset, always 4), clock source, the four channels, pin, port H (mode,
 * direction, output, one byte each). All zero: the registers could not be mapped. */
enum { GLOW_WORDS = 8 };

typedef struct _MOCHA_BOARD {
    PUCHAR car, gpio, pins, i2c;    /* 0x60006000, 0x6000d000, 0x70003000, 0x7000c000 */
    PUCHAR pwm;                     /* 0x7000a000, or NULL: then the keys work without their lights */
    ULONG pwm_scale;
    ULONG glow_found[GLOW_WORDS];   /* as the firmware has left it */
    PKEVENT bus;                    /* whoever uses I2C1 holds this event: the audio driver does the same */
    HANDLE bus_handle;
    UCHAR brightness, control;      /* of the backlight chip, as they were when the light went off */
    UCHAR packet;
} MOCHA_BOARD, *PMOCHA_BOARD;

NTSTATUS mocha_board_open(PMOCHA_BOARD b);
VOID mocha_board_close(PMOCHA_BOARD b);
ULONG mocha_board_buttons(PMOCHA_BOARD b);                  /* KEY_POWER | KEY_LOUDER | KEY_QUIETER */
VOID mocha_board_lines(PMOCHA_BOARD b, ULONG lines[6]);     /* for the notes: port Q (mode, direction, levels), pin settings */
NTSTATUS mocha_board_light(PMOCHA_BOARD b, BOOLEAN on);    /* STATUS_DEVICE_BUSY: another driver has the bus, nothing was written */
VOID mocha_board_glow(PMOCHA_BOARD b, BOOLEAN on);
VOID mocha_board_glow_state(PMOCHA_BOARD b, ULONG state[GLOW_WORDS]);

#endif

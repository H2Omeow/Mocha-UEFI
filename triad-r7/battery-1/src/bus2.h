/* I2C2 of the Tegra K1 and the two chips on it that know about the battery: the gauge bq27520 and the charger bq24192. Nothing here writes a
 * register of either chip. Nobody else uses this bus, neither the firmware nor another driver. */
#ifndef MOCHA_BUS2_H
#define MOCHA_BUS2_H
#include <ntddk.h>

enum { CHIP_GAUGE = 0x55, CHIP_CHARGER = 0x6b };

/* The bus as the firmware has left it, for the notes: the pins of clock and data, port T (mode), clock (1 it runs, 2 in reset, always 4) and its
 * source, configuration of the controller (0 if it has no clock). All zero: the registers could not be mapped. */
enum { BUS2_WORDS = 6 };

typedef struct _MOCHA_BUS2 {
    PUCHAR car, gpio, pins, i2c;    /* 0x60006000, 0x6000d000, 0x70003000, 0x7000c000 */
    BOOLEAN ready;                  /* set up, and nothing is left of an earlier message */
    UCHAR packet;
    ULONG found[BUS2_WORDS];
} MOCHA_BUS2, *PMOCHA_BUS2;

NTSTATUS mocha_bus2_open(PMOCHA_BUS2 b);
VOID mocha_bus2_close(PMOCHA_BUS2 b);
/* Reads one or two registers, the lower one into the low byte. Passive level: the gauge may hold the clock for a while. STATUS_IO_TIMEOUT: the bus
 * was silent for all of LIMIT_MS, and further questions would be too. */
NTSTATUS mocha_bus2_read(PMOCHA_BUS2 b, UCHAR chip, UCHAR reg, ULONG bytes, USHORT *value);

#endif

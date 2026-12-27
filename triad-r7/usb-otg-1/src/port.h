/* The first USB controller of the Tegra K1. It belongs to the EHCI driver of Windows; the ACPI table (../USB1.asl) has made it a host. This driver
 * reads what became of it, for the notes, and uses the part of the transceiver that tells a charger from a computer. The EHCI driver does not know
 * that part. */
#ifndef MOCHA_PORT_H
#define MOCHA_PORT_H
#include <ntddk.h>

/* Clock and reset (bit 0 clock on, 1 in reset, always 2), PLLU control, the three registers of the transceivers' clock, their power switch; of the
 * controller, 0 if its clock or that of the transceiver is off: wrapper, mode, port, host control, command and status, charger detection. */
enum { PORT_WORDS = 13 };

typedef struct _MOCHA_PORT {
    PUCHAR car;                     /* borrowed */
    PUCHAR usb;                     /* 0x7d000000 */
} MOCHA_PORT, *PMOCHA_PORT;

NTSTATUS mocha_port_open(PMOCHA_PORT p, PUCHAR car);
VOID mocha_port_close(PMOCHA_PORT p);
VOID mocha_port_words(PMOCHA_PORT p, ULONG words[PORT_WORDS]);
/* One of PORT_* in supply.h. Takes a tenth of a second. Only with power on the plug, and nothing may be connected as a device. */
UCHAR mocha_port_look(PMOCHA_PORT p);

#endif

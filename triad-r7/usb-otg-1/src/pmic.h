/* The power chip TPS65913 on I2C5: which adapter is in the plug, and the pin that allows the charger to feed 5 V (gpio7, most likely wired to its pin
 * OTG). The graphics driver switches the GPU's power on the same bus, so nothing goes out without the lock that both share, and there is no bus for
 * this driver if the lock does not exist: then the graphics driver is an older one that would talk in between. The controller is used as U-Boot has
 * left it, and is left like that, because the firmware switches the tablet off with it. */
#ifndef MOCHA_PMIC_H
#define MOCHA_PMIC_H
#include <ntddk.h>

enum { PMIC_ID_GROUND = 1, PMIC_ID_OPEN = 0x10 };
/* For the notes, as found: ID control and answer, line state, VBUS control and answer, direction, output and input of the pins, control and voltage of
 * the supply of the USB transceiver. */
enum { PMIC_FOUND = 10 };

typedef struct _MOCHA_PMIC {
    PUCHAR car;                     /* borrowed: the registers of clock and reset, 0x60006000 */
    PUCHAR i2c;                     /* 0x7000d000 */
    PKEVENT lock;
    HANDLE lock_handle;
    UCHAR packet;
    UCHAR failures;                 /* in a row. PMIC_GIVE_UP of them: this driver does not touch the bus any more */
    BOOLEAN seen;                   /* found is filled in */
    BOOLEAN senses;                 /* the ID contact is being looked at, and it was as in id_before */
    BOOLEAN pin_ours;               /* the pin was as in pin_dir and pin_out */
    UCHAR id_before, id_last, pin_dir, pin_out;
    ULONG senses_since;             /* ms */
    UCHAR found[PMIC_FOUND];
} MOCHA_PMIC, *PMOCHA_PMIC;

NTSTATUS mocha_pmic_open(PMOCHA_PMIC p, PUCHAR car);
VOID mocha_pmic_close(PMOCHA_PMIC p);
/* The answer about the ID contact, as the chip gives it. STATUS_PENDING: it needs a moment longer. STATUS_OBJECT_NAME_NOT_FOUND: there is no lock.
 * now: ms. */
NTSTATUS mocha_pmic_id(PMOCHA_PMIC p, ULONG now, PUCHAR id);
/* Drives the pin, and looks whether it does. */
NTSTATUS mocha_pmic_pin(PMOCHA_PMIC p, BOOLEAN high);
/* Pin and ID contact as they were. */
NTSTATUS mocha_pmic_pin_back(PMOCHA_PMIC p);
NTSTATUS mocha_pmic_id_back(PMOCHA_PMIC p);

#endif

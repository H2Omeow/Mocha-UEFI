/* The touch controller, for the three keys below the screen. The firmware has found the chip, woken it and set it up.
 *
 * Synaptics (RMI4): the firmware goes on reading the touch screen. The keys stand in a register of their own that the driver
 * reads in between.
 * Atmel (mXT): fingers and keys come through one queue, and reading an entry removes it. The firmware throws key messages away, so
 * the driver has to read the queue itself, with the same decoder.
 * Nothing here writes to a register of either chip. */
#ifndef MOCHA_CHIP_H
#define MOCHA_CHIP_H

enum { CHIP_FIRMWARE, CHIP_RMI, CHIP_MXT };     /* who reads what: see above. CHIP_FIRMWARE: no touch keys */
enum {
    CHIP_OK,
    CHIP_NO_SNAPSHOT,   /* the firmware does not say which chip it found */
    CHIP_NOT_FOUND,     /* the firmware found none, or one that is not known here */
    CHIP_BUS,           /* the I2C controller is not in the state in which the firmware leaves it */
    CHIP_NO_ANSWER,     /* the chip did not answer as expected */
    CHIP_NO_KEYS,       /* it has no keys */
    CHIP_KEYS_OFF,      /* mXT: the key array is switched off */
    CHIP_GAVE_UP        /* worked at first, then failed too often in a row */
};
enum { CHIP_SNAPSHOT_SIZE = 64, CHIP_RECORD_SIZE = 24 };
/* NT status values, as the firmware variable gives them (poll.h). */
#define CHIP_NOT_READY 0xc00000a3u
#define CHIP_IO_ERROR 0xc0000185u

typedef struct {
    unsigned char kind, result;
    unsigned char mode, address, variant;   /* mode: 1 F11, 2 F12, 3 mXT, 4 mXT in HID mode; variant: 0x04 1664T, 0x0b 1066T */
    unsigned char control;                  /* mXT: control byte of the key array, bit 0 on, bit 1 reports */
    unsigned char bits;                     /* the keys as the chip numbers them */
    unsigned char trusted;
    unsigned short where;                   /* RMI: address of the key register, mXT: report id of the key array */
    unsigned int failures, streak, rest;    /* all failed transfers, those in a row, calls to skip after one */
    unsigned int sequence;
    unsigned char source, down;             /* mXT: last sample */
    unsigned short x, y, max_x, max_y;
} MochaChip;

void mocha_chip_hardware(void *i2c, void *car, void *gpio, unsigned int ticks_in_10_ms);
/* snapshot: content of the firmware variable MochaTouchSnapshot. Returns the result (CHIP_OK...). */
int mocha_chip_attach(MochaChip *c, const unsigned char *snapshot, unsigned int length);
/* KEY_MENU | KEY_HOME | KEY_BACK, as they are held now. */
unsigned int mocha_chip_keys(MochaChip *c);
/* Only with CHIP_MXT: the record that the variable MochaTouchState would give, and the status of reading it. */
unsigned int mocha_chip_touch(MochaChip *c, unsigned char *record);

#endif

/* The registers of the SD Host Controller standard that this driver uses, and the ones of the Tegra behind them. */
#ifndef EMMC_REGS_H
#define EMMC_REGS_H

enum {
    R_BLOCKS = 0x04,        /* size, and how many above it */
    R_ARGUMENT = 0x08,
    R_COMMAND = 0x0c,       /* transfer mode below, command above: always written together */
    R_RESPONSE = 0x10,
    R_DATA = 0x20,
    R_STATE = 0x24,
    R_HOST = 0x28,          /* 8 bits */
    R_POWER = 0x29,         /* 8 bits */
    R_CLOCK = 0x2c,         /* 16 bits */
    R_TIMEOUT = 0x2e,       /* 8 bits */
    R_RESET = 0x2f,         /* 8 bits */
    R_EVENTS = 0x30, R_EVENTS_ON = 0x34, R_SIGNALS_ON = 0x38,
    R_HOST2 = 0x3e,         /* 16 bits */
    R_CAPABILITIES = 0x40, R_CAPABILITIES2 = 0x44,
    R_VERSION = 0xfe,       /* 16 bits */
    R_TEGRA_CLOCK = 0x100, R_TEGRA_MISC = 0x120
};

enum { MODE_COUNT = 0x02, MODE_STOP = 0x04, MODE_READ = 0x10, MODE_MANY = 0x20 };       /* MODE_STOP: the controller sends CMD12 by itself */
enum { STATE_COMMAND = 0x01, STATE_LINES = 0x02, STATE_READ_READY = 0x800 };            /* the first two: in use, wait */
enum { HOST_4 = 0x02, HOST_HIGH_SPEED = 0x04, HOST_DMA = 0x18, HOST_8 = 0x20 };
enum { POWER_ON = 0x01, POWER_18 = 0x0a, POWER_30 = 0x0c, POWER_33 = 0x0e };
enum { CLOCK_RUN = 0x01, CLOCK_STABLE = 0x02, CLOCK_OUT = 0x04 };
enum { RESET_ALL = 0x01, RESET_COMMAND = 0x02, RESET_LINES = 0x04 };

/* sdport.sys uses the same numbers for its events. */
enum { EVENT_ANSWERED = 0x01, EVENT_DONE = 0x02, EVENT_READ_READY = 0x20, EVENT_ERROR = 0x8000 };
#define EVENTS_USED ((ULONG)(EVENT_ANSWERED | EVENT_DONE | EVENT_READ_READY | EVENT_ERROR))
#define ERRORS_USED 0x03ffUL    /* the ten of the standard, 16 bits higher in the register */

/* In the answer R1 of the chip: its state. In the second one it waits for a command that reads. */
enum { R1_STATE = 15 << 9, R1_WAITS = 4 << 9 };

enum { CAN_33 = 1 << 24, CAN_30 = 1 << 25, CAN_18 = 1 << 26, CAN_8 = 1 << 18 };

#endif

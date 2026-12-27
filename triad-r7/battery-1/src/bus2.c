#include "bus2.h"

/* The same way of working as in ../../keys-2/src/board.c, which drives I2C1 on the board. Only the numbers are those of the second controller. */
#define I2C2 (1u << 22)             /* in the H registers of clock and reset */
#define SOURCE 0x198                /* CLK_SOURCE_I2C2 */
#define SOURCE_MASK 0xe000ffffu
#define SOURCE_20_MHZ 19            /* PLLP, 408 MHz / 20. With the divider below 98 kHz. Linux uses 400 kHz here, nobody is in a hurry */
#define DIVIDER 0x00190001
#define CONFIG 0x2c00               /* packets, new state machine, filter against short pulses: tegra_i2c_init() */
#define CONTROLLER (1u << 12 | 0x10)
#define BUS 0x400                   /* the controller in its page */

#define PIN_CLOCK 0x250             /* GEN2_I2C_SCL, PT5 */
#define PIN_DATA 0x254              /* GEN2_I2C_SDA, PT6 */
#define PIN_MASK 0x3f
#define PIN_RIGHT 0x20              /* I2C2, no pull, driven, input on: the device tree of the firmware sets the same */
#define T_MODE 0x40c
#define T_MODE_MASKED 0x48c
#define T_LINES 0x60

#define LIMIT_MS 200                /* the gauge holds the clock for up to 144 ms while it writes its flash */
#define PAUSE_US 50

static const struct { ULONG base, bytes; } windows[4] = {
    { 0x60006000, 0x500 }, { 0x6000d000, 0x800 }, { 0x70003000, 0x400 }, { 0x7000c000, 0x800 }
};

static ULONG get(PUCHAR base, ULONG offset)
{
    return READ_REGISTER_ULONG((PULONG)(base + offset));
}
static VOID put(PUCHAR base, ULONG offset, ULONG value)
{
    WRITE_REGISTER_ULONG((PULONG)(base + offset), value);
}
static VOID bits(PUCHAR base, ULONG offset, ULONG mask, ULONG value)
{
    put(base, offset, (get(base, offset) & ~mask) | value);
}

NTSTATUS mocha_bus2_open(PMOCHA_BUS2 b)
{
    PUCHAR *slot[4];
    PHYSICAL_ADDRESS address;
    ULONG i;

    RtlZeroMemory(b, sizeof(*b));
    slot[0] = &b->car;
    slot[1] = &b->gpio;
    slot[2] = &b->pins;
    slot[3] = &b->i2c;
    for (i = 0; i < 4; ++i) {
        address.QuadPart = windows[i].base;
        *slot[i] = (PUCHAR)MmMapIoSpace(address, windows[i].bytes, MmNonCached);
        if (!*slot[i]) {
            mocha_bus2_close(b);
            return STATUS_INSUFFICIENT_RESOURCES;
        }
    }
    b->found[0] = get(b->pins, PIN_CLOCK);
    b->found[1] = get(b->pins, PIN_DATA);
    b->found[2] = get(b->gpio, T_MODE);
    b->found[3] = ((get(b->car, 0x014) & I2C2) ? 1 : 0) | ((get(b->car, 0x008) & I2C2) ? 2 : 0) | 4;
    b->found[4] = get(b->car, SOURCE);
    b->found[5] = b->found[3] == 5 ? get(b->i2c, BUS) : 0;      /* without a clock the processor would hang */
    return STATUS_SUCCESS;
}

VOID mocha_bus2_close(PMOCHA_BUS2 b)
{
    if (b->car) MmUnmapIoSpace(b->car, windows[0].bytes);
    if (b->gpio) MmUnmapIoSpace(b->gpio, windows[1].bytes);
    if (b->pins) MmUnmapIoSpace(b->pins, windows[2].bytes);
    if (b->i2c) MmUnmapIoSpace(b->i2c, windows[3].bytes);
    b->car = b->gpio = b->pins = b->i2c = NULL;
    b->ready = FALSE;
}

static BOOLEAN cleared(PUCHAR bus, ULONG offset, ULONG mask)
{
    ULONG i;

    for (i = 0; i < 1000; ++i) {
        if (!(get(bus, offset) & mask)) return TRUE;
        KeStallExecutionProcessor(2);
    }
    return FALSE;
}

static NTSTATUS setup(PMOCHA_BUS2 b)
{
    PUCHAR bus = b->i2c + BUS;

    if ((get(b->pins, PIN_CLOCK) & PIN_MASK) != PIN_RIGHT) bits(b->pins, PIN_CLOCK, PIN_MASK, PIN_RIGHT);
    if ((get(b->pins, PIN_DATA) & PIN_MASK) != PIN_RIGHT) bits(b->pins, PIN_DATA, PIN_MASK, PIN_RIGHT);
    put(b->gpio, T_MODE_MASKED, T_LINES << 8);      /* not GPIOs */
    put(b->car, 0x328, I2C2);
    KeStallExecutionProcessor(2);
    put(b->car, 0x308, I2C2);
    KeStallExecutionProcessor(2);
    bits(b->car, SOURCE, SOURCE_MASK, SOURCE_20_MHZ);
    KeStallExecutionProcessor(2);
    put(b->car, 0x30c, I2C2);
    KeStallExecutionProcessor(2);
    put(bus, 0x64, 0);
    put(bus, 0x6c, DIVIDER);
    put(bus, 0x00, CONFIG);
    bits(bus, 0x20, 4, 4);
    put(bus, 0x8c, 1);
    if (!cleared(bus, 0x8c, 1)) return STATUS_IO_DEVICE_ERROR;
    bits(bus, 0x5c, 3, 3);
    return cleared(bus, 0x5c, 3) ? STATUS_SUCCESS : STATUS_IO_DEVICE_ERROR;
}

static VOID header(PMOCHA_BUS2 b, ULONG length, ULONG flags)
{
    PUCHAR bus = b->i2c + BUS;

    put(bus, 0x50, ((ULONG)++b->packet << 16) | CONTROLLER);
    put(bus, 0x50, length - 1);
    put(bus, 0x50, flags);
}

NTSTATUS mocha_bus2_read(PMOCHA_BUS2 b, UCHAR chip, UCHAR reg, ULONG bytes, USHORT *value)
{
    const ULONG wire = (ULONG)chip << 1, last = 1u << 17, again = 1u << 16, from = 1u << 19;
    NTSTATUS status;
    PUCHAR bus;
    LARGE_INTEGER wait;
    ULONGLONG begin;
    BOOLEAN have = FALSE, late;
    ULONG i, irq, fifo, word = 0;

    if (!b->i2c) return STATUS_DEVICE_NOT_READY;
    bus = b->i2c + BUS;
    if (!b->ready) {
        status = setup(b);
        if (!NT_SUCCESS(status)) return status;
        b->ready = TRUE;
    }
    KeStallExecutionProcessor(PAUSE_US);            /* the gauge wants 66 us of silence between two messages */
    KeStallExecutionProcessor(PAUSE_US);
    status = STATUS_IO_TIMEOUT;
    put(bus, 0x68, 0xff);
    header(b, 1, wire | again);
    put(bus, 0x50, reg);
    header(b, bytes, wire | from | last);
    begin = KeQueryInterruptTime();
    for (i = 0;; ++i) {
        /* The clock before the registers: whatever the controller has done while this thread had to wait still counts. */
        late = KeQueryInterruptTime() - begin >= LIMIT_MS * 10000ull;
        irq = get(bus, 0x68);
        if (irq & 0x3c) {
            status = (irq & 8) ? STATUS_NO_SUCH_DEVICE : STATUS_IO_DEVICE_ERROR;
            break;
        }
        fifo = get(bus, 0x60);
        if (!have && (fifo & 15)) {
            word = get(bus, 0x54);
            have = TRUE;
            continue;
        }
        if (have && (irq & 0x80) && (fifo & 0xff) == 0x80) {
            status = STATUS_SUCCESS;
            break;
        }
        if (late) break;
        if (i < 50) {
            KeStallExecutionProcessor(20);          /* a message takes half a millisecond */
        } else {
            wait.QuadPart = -10000;                 /* 1 ms: the gauge holds the clock */
            (void)KeDelayExecutionThread(KernelMode, FALSE, &wait);
        }
    }
    put(bus, 0x68, 0xff);
    if (!NT_SUCCESS(status)) {
        b->ready = FALSE;                           /* the next question resets the controller, with whatever is left in it */
        return status;
    }
    *value = (USHORT)(bytes == 1 ? word & 0xff : word);
    return STATUS_SUCCESS;
}

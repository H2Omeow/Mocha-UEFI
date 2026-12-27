#include "board.h"
#include "keys.h"
#include "test_io.h"

/* Port Q: power is line 0, volume up 6, volume down 7. A pressed key pulls its line to ground. The masked registers change only the lines
 * named in their upper byte, so the other owners of the port are safe. */
#define LINE_POWER 0x01u
#define LINE_LOUDER 0x40u
#define LINE_QUIETER 0x80u
#define LINES (LINE_POWER | LINE_LOUDER | LINE_QUIETER)
#define Q_MODE 0x400
#define Q_DIRECTION 0x410
#define Q_LEVELS 0x430
#define MASKED 0x80
#define PIN_POWER 0x2fc
#define PIN_LOUDER 0x314
#define PIN_QUIETER 0x318

/* LP8556, off and on in the same two steps as in the stock kernel (drivers/video/backlight/lp855x_bl.c, lp855x_bl_update_status): the
 * brightness, a pause, and the bit that switches the chip. */
#define LIGHT_ADDRESS 0x2c
#define LIGHT_BRIGHTNESS 0
#define LIGHT_DEFAULT 0x1f      /* what the firmware writes */
#define LIGHT_CONTROL 1
#define LIGHT_ON 0x01
#define LIGHT_KEEPS 0x80        /* the chip keeps its settings while it is off. The firmware sets this bit */
#define I2C1 (1u << 12)

/* The lights of the three touch keys hang on channel 1 of the PWM controller, pin PH1. The other channels are not ours: the backlight chip
 * multiplies its register with a PWM input, and the screen may get that from channel 2. All four share one clock. So the controller is never
 * reset, and its clock is set only if no other channel runs. */
#define PWM (1u << 17)
#define PWM_SOURCE 0x110
#define PWM_48_MHZ 15           /* PLLP, 408 MHz / 8.5, as in the stock kernel */
#define PWM_CHANNEL(n) (0x10 * (n))
#define PWM_RUNS (1u << 31)
#define PWM_HALF (128u << 16)   /* of 256. The stock device tree says max-duty 50 */
#define PIN_GLOW 0x214
#define H_MODE 0x10c
#define LINE_GLOW 2u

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

/* For touch-platform/mocha_touch_packet.c and chip.c */
unsigned mt_ticks(void)
{
    return KeQueryPerformanceCounter(NULL).LowPart;
}
unsigned mt_read(void *base, unsigned offset)
{
    return get((PUCHAR)base, offset);
}
void mt_write(void *base, unsigned offset, unsigned value)
{
    put((PUCHAR)base, offset, value);
}

static ULONG pwm_clock(PMOCHA_BOARD b)
{
    return ((get(b->car, 0x010) & PWM) ? 1 : 0) | ((get(b->car, 0x004) & PWM) ? 2 : 0) | 4;
}

VOID mocha_board_glow_state(PMOCHA_BOARD b, ULONG state[GLOW_WORDS])
{
    ULONG i;

    if (!b->pwm) return;
    state[0] = pwm_clock(b);
    state[1] = get(b->car, PWM_SOURCE);
    for (i = 0; i < 4; ++i) state[2 + i] = state[0] == 5 ? get(b->pwm, PWM_CHANNEL(i)) : 0;     /* without a clock the processor would hang */
    state[6] = get(b->pins, PIN_GLOW);
    state[7] = (get(b->gpio, H_MODE) & 0xff) | (get(b->gpio, H_MODE + 0x10) & 0xff) << 8 | (get(b->gpio, H_MODE + 0x20) & 0xff) << 16;
}

VOID mocha_board_glow(PMOCHA_BOARD b, BOOLEAN on)
{
    if (b->pwm) put(b->pwm, PWM_CHANNEL(1), PWM_RUNS | (on ? PWM_HALF : 0) | b->pwm_scale);     /* a pulse of 0 is a line that stays low */
}

static VOID glow_open(PMOCHA_BOARD b)
{
    PHYSICAL_ADDRESS address;
    ULONG clock, others;

    address.QuadPart = 0x7000a000;
    b->pwm = (PUCHAR)MmMapIoSpace(address, 0x100, MmNonCached);
    if (!b->pwm) return;
    clock = pwm_clock(b);
    put(b->car, 0x320, PWM);
    KeStallExecutionProcessor(2);
    put(b->car, 0x304, PWM);
    KeStallExecutionProcessor(2);
    mocha_board_glow_state(b, b->glow_found);
    b->glow_found[0] = clock;
    others = (b->glow_found[2] | b->glow_found[4] | b->glow_found[5]) & PWM_RUNS;
    if (!others) {
        put(b->car, PWM_SOURCE, PWM_48_MHZ);
        KeStallExecutionProcessor(2);
    }
    b->pwm_scale = others ? 15 : 1;     /* 94 kHz with our clock. Any other clock, from 12 to 408 MHz, gives 3 to 100 kHz */
    mocha_board_glow(b, FALSE);
    bits(b->pins, PIN_GLOW, 0x3f, 0);                   /* PWM, no pull, driven, no input */
    put(b->gpio, H_MODE + MASKED, LINE_GLOW << 8);      /* not a GPIO */
}

NTSTATUS mocha_board_open(PMOCHA_BOARD b)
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
            mocha_board_close(b);
            return STATUS_INSUFFICIENT_RESOURCES;
        }
    }
    put(b->gpio, Q_DIRECTION + MASKED, LINES << 8);             /* inputs, first of all */
    put(b->gpio, Q_MODE + MASKED, (LINES << 8) | LINES);
    if ((get(b->gpio, Q_MODE) & LINES) != LINES || (get(b->gpio, Q_DIRECTION) & LINES)) {
        mocha_board_close(b);
        return STATUS_DEVICE_CONFIGURATION_ERROR;
    }
    glow_open(b);
    return STATUS_SUCCESS;
}

VOID mocha_board_close(PMOCHA_BOARD b)
{
    if (b->bus_handle) ZwClose(b->bus_handle);
    if (b->car) MmUnmapIoSpace(b->car, windows[0].bytes);
    if (b->gpio) MmUnmapIoSpace(b->gpio, windows[1].bytes);
    if (b->pins) MmUnmapIoSpace(b->pins, windows[2].bytes);
    if (b->i2c) MmUnmapIoSpace(b->i2c, windows[3].bytes);
    if (b->pwm) MmUnmapIoSpace(b->pwm, 0x100);
    RtlZeroMemory(b, sizeof(*b));
}

ULONG mocha_board_buttons(PMOCHA_BOARD b)
{
    ULONG low = ~get(b->gpio, Q_LEVELS);

    return ((low & LINE_POWER) ? KEY_POWER : 0) | ((low & LINE_LOUDER) ? KEY_LOUDER : 0) | ((low & LINE_QUIETER) ? KEY_QUIETER : 0);
}

VOID mocha_board_lines(PMOCHA_BOARD b, ULONG lines[6])
{
    lines[0] = get(b->gpio, Q_MODE);
    lines[1] = get(b->gpio, Q_DIRECTION);
    lines[2] = get(b->gpio, Q_LEVELS);
    lines[3] = get(b->pins, PIN_POWER);
    lines[4] = get(b->pins, PIN_LOUDER);
    lines[5] = get(b->pins, PIN_QUIETER);
}

/* I2C1: setup and transfer as in the audio driver that runs on the board: audio-speaker/tegra.c with the patches audio-bus-reset and
 * audio-xfer. Bit 8 of register 0x1c, the busy sign, says nothing here: the firmware leaves it set, a reset clears it, and it is set again
 * as soon as the controller is configured. All 407 messages of the record 2026-12-22-audio-xfer-field.json went well with it. */
static BOOLEAN cleared(PUCHAR bus, ULONG offset, ULONG mask)
{
    ULONG i;

    for (i = 0; i < 1000; ++i) {
        if (!(get(bus, offset) & mask)) return TRUE;
        KeStallExecutionProcessor(2);
    }
    return FALSE;
}

static NTSTATUS bus_setup(PMOCHA_BOARD b)
{
    bits(b->pins, 0x1a0, 0x7f, 0x20);
    bits(b->pins, 0x1a4, 0x7f, 0x20);
    put(b->gpio, 0x088, 0x3000);
    put(b->car, 0x320, I2C1);
    KeStallExecutionProcessor(2);
    put(b->car, 0x300, I2C1);
    KeStallExecutionProcessor(2);
    put(b->car, 0x304, I2C1);
    KeStallExecutionProcessor(2);
    bits(b->car, 0x124, 0xe000ffff, 4);
    put(b->i2c, 0x64, 0);
    put(b->i2c, 0x6c, 0x00190001);
    put(b->i2c, 0x00, 0xc00);
    bits(b->i2c, 0x20, 4, 4);
    put(b->i2c, 0x8c, 1);
    if (!cleared(b->i2c, 0x8c, 1)) return STATUS_IO_TIMEOUT;
    bits(b->i2c, 0x5c, 3, 3);
    return cleared(b->i2c, 0x5c, 3) ? STATUS_SUCCESS : STATUS_IO_TIMEOUT;
}

static VOID header(PMOCHA_BOARD b, ULONG length, ULONG flags)
{
    put(b->i2c, 0x50, ((ULONG)++b->packet << 16) | 0x10);
    put(b->i2c, 0x50, length - 1);
    put(b->i2c, 0x50, flags);
}

/* One register of the backlight chip. */
static NTSTATUS transfer(PMOCHA_BOARD b, UCHAR reg, UCHAR *value, BOOLEAN read)
{
    const ULONG wire = LIGHT_ADDRESS << 1, last = 1u << 17, again = 1u << 16, from = 1u << 19;
    NTSTATUS status = STATUS_IO_TIMEOUT;
    BOOLEAN have = !read;
    ULONG i, irq, fifo;

    if ((get(b->i2c, 0x60) & 0xff) != 0x80) return STATUS_DEVICE_NOT_READY;
    put(b->i2c, 0x68, 0xff);
    if (read) {
        header(b, 1, wire | again);
        put(b->i2c, 0x50, reg);
        header(b, 1, wire | from | last);
    } else {
        header(b, 2, wire | last);
        put(b->i2c, 0x50, reg | ((ULONG)*value << 8));
    }
    for (i = 0; i < 24000; ++i) {
        irq = get(b->i2c, 0x68);
        if (irq & 0x3c) {
            status = (irq & 8) ? STATUS_NO_SUCH_DEVICE : STATUS_IO_DEVICE_ERROR;
            break;
        }
        fifo = get(b->i2c, 0x60);
        if (!have && (fifo & 15)) {
            *value = (UCHAR)get(b->i2c, 0x54);
            have = TRUE;
            continue;
        }
        if (have && (irq & 0x80) && (fifo & 0xff) == 0x80) {
            status = STATUS_SUCCESS;
            break;
        }
        KeStallExecutionProcessor(2);
    }
    put(b->i2c, 0x68, 0xff);
    if (!NT_SUCCESS(status)) (void)bus_setup(b);        /* drops what is left of the message, while the bus is still ours */
    return status;
}

static NTSTATUS set_and_check(PMOCHA_BOARD b, UCHAR reg, UCHAR value)
{
    UCHAR now = 0;
    NTSTATUS status = transfer(b, reg, &value, FALSE);

    if (NT_SUCCESS(status)) status = transfer(b, reg, &now, TRUE);
    return NT_SUCCESS(status) && now != value ? STATUS_DEVICE_DATA_ERROR : status;
}

NTSTATUS mocha_board_light(PMOCHA_BOARD b, BOOLEAN on)
{
    UNICODE_STRING name;
    LARGE_INTEGER wait;
    NTSTATUS status;
    UCHAR value = 0, control = 0;

    if (!b->bus) {      /* not in mocha_board_open(): this directory of names does not exist yet when the first drivers start */
        RtlInitUnicodeString(&name, L"\\BaseNamedObjects\\MochaI2C1BusV1");
        b->bus = IoCreateSynchronizationEvent(&name, &b->bus_handle);
        if (!b->bus) return STATUS_OBJECT_PATH_NOT_FOUND;
    }
    wait.QuadPart = -1000000;       /* 100 ms */
    if (KeWaitForSingleObject(b->bus, Executive, KernelMode, FALSE, &wait) != STATUS_SUCCESS) return STATUS_DEVICE_BUSY;
    status = bus_setup(b);
    if (NT_SUCCESS(status)) status = transfer(b, LIGHT_CONTROL, &control, TRUE);
    if (NT_SUCCESS(status) && !on) {
        b->control = control;
        status = transfer(b, LIGHT_BRIGHTNESS, &value, TRUE);
        if (NT_SUCCESS(status) && value) b->brightness = value;
    }
    if (NT_SUCCESS(status)) status = set_and_check(b, LIGHT_BRIGHTNESS, !on ? 0 : b->brightness ? b->brightness : LIGHT_DEFAULT);
    if (NT_SUCCESS(status) && (on || (control & LIGHT_KEEPS))) {
        wait.QuadPart = -10000;     /* 1 ms */
        KeDelayExecutionThread(KernelMode, FALSE, &wait);
        status = set_and_check(b, LIGHT_CONTROL, (UCHAR)(on ? control | LIGHT_ON : control & ~LIGHT_ON));
    }
    KeSetEvent(b->bus, IO_NO_INCREMENT, FALSE);
    return status;
}

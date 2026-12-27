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

/* LP8556. Register 0 is the brightness. Zero switches the LEDs off, all other settings stay. */
#define LIGHT_ADDRESS 0x2c
#define LIGHT_BRIGHTNESS 0
#define LIGHT_DEFAULT 0x1f      /* what the firmware writes */
#define I2C1 (1u << 12)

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
    return STATUS_SUCCESS;
}

VOID mocha_board_close(PMOCHA_BOARD b)
{
    if (b->bus_handle) ZwClose(b->bus_handle);
    if (b->car) MmUnmapIoSpace(b->car, windows[0].bytes);
    if (b->gpio) MmUnmapIoSpace(b->gpio, windows[1].bytes);
    if (b->pins) MmUnmapIoSpace(b->pins, windows[2].bytes);
    if (b->i2c) MmUnmapIoSpace(b->i2c, windows[3].bytes);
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

/* I2C1: setup and transfer as in audio-speaker/tegra.c (BusSetup, Transfer), which run on the board. */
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
    put(b->car, 0x304, I2C1);
    KeStallExecutionProcessor(2);
    if (get(b->i2c, 0x1c) & (1u << 8)) return STATUS_DEVICE_BUSY;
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

    if (get(b->i2c, 0x1c) & (1u << 8)) return STATUS_DEVICE_BUSY;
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
        if (have && (irq & 0x80) && !(get(b->i2c, 0x1c) & 0x100) && (fifo & 0xff) == 0x80) {
            status = STATUS_SUCCESS;
            break;
        }
        KeStallExecutionProcessor(2);
    }
    put(b->i2c, 0x68, 0xff);
    if (!NT_SUCCESS(status)) {      /* drop what is left of the message, while the bus is still ours */
        put(b->car, 0x300, I2C1);
        KeStallExecutionProcessor(2);
        (void)bus_setup(b);
    }
    return status;
}

NTSTATUS mocha_board_light(PMOCHA_BOARD b, BOOLEAN on)
{
    UNICODE_STRING name;
    LARGE_INTEGER wait;
    NTSTATUS status;
    UCHAR value = 0, now = 0;

    if (!b->bus) {      /* not in mocha_board_open(): this directory of names does not exist yet when the first drivers start */
        RtlInitUnicodeString(&name, L"\\BaseNamedObjects\\MochaI2C1BusV1");
        b->bus = IoCreateSynchronizationEvent(&name, &b->bus_handle);
        if (!b->bus) return STATUS_OBJECT_PATH_NOT_FOUND;
    }
    wait.QuadPart = -1000000;       /* 100 ms */
    if (KeWaitForSingleObject(b->bus, Executive, KernelMode, FALSE, &wait) != STATUS_SUCCESS) return STATUS_DEVICE_BUSY;
    status = bus_setup(b);
    if (NT_SUCCESS(status) && !on) {
        status = transfer(b, LIGHT_BRIGHTNESS, &value, TRUE);
        if (NT_SUCCESS(status) && value) b->brightness = value;
    }
    if (NT_SUCCESS(status)) {
        value = !on ? 0 : b->brightness ? b->brightness : LIGHT_DEFAULT;
        status = transfer(b, LIGHT_BRIGHTNESS, &value, FALSE);
    }
    if (NT_SUCCESS(status)) status = transfer(b, LIGHT_BRIGHTNESS, &now, TRUE);
    if (NT_SUCCESS(status) && now != value) status = STATUS_DEVICE_DATA_ERROR;
    KeSetEvent(b->bus, IO_NO_INCREMENT, FALSE);
    return status;
}

#include "pmic.h"

#define BUS_BYTES 0x100
#define I2C5 (1u << 15)             /* in the H registers of clock and reset */
#define MODE 0xc00                  /* new state machine, packets */
#define SEND 0x200                  /* a transfer without packets is under way */
#define EMPTY 0x80                  /* room for 8 words to send, none received */
#define BUS_US 10000
#define LOCK_MS 100
#define PMIC_GIVE_UP 10

#define MAIN 0x58                   /* the two pages are two addresses on the bus */
#define MORE 0x59
#define LDOUSB 0x64
#define LINES 0x1c
#define VBUS_CONTROL 0x54
#define VBUS_ANSWER 0x58
#define ID_SET 0x56
#define ID_CLEAR 0x57
#define ID_ANSWER 0x5f
#define ID_SENSE 0x14               /* the comparators and the source of 16 uA */
#define ID_WEAK 0x08                /* the source of 5 uA */
#define ID_SETTLE_MS 300            /* as the stock driver waits after a cold start */
#define PIN_IN 0x80
#define PIN_DIR 0x81
#define PIN_OUT 0x82
#define PIN_CLEAR 0x84
#define PIN_SET 0x85
#define PIN 0x80                    /* gpio7 */

static ULONG get(PUCHAR base, ULONG offset)
{
    return READ_REGISTER_ULONG((PULONG)(base + offset));
}
static VOID put(PUCHAR base, ULONG offset, ULONG value)
{
    WRITE_REGISTER_ULONG((PULONG)(base + offset), value);
}

NTSTATUS mocha_pmic_open(PMOCHA_PMIC p, PUCHAR car)
{
    PHYSICAL_ADDRESS address;

    RtlZeroMemory(p, sizeof(*p));
    address.QuadPart = 0x7000d000;
    p->i2c = (PUCHAR)MmMapIoSpace(address, BUS_BYTES, MmNonCached);
    p->car = car;
    return p->i2c ? STATUS_SUCCESS : STATUS_INSUFFICIENT_RESOURCES;
}

VOID mocha_pmic_close(PMOCHA_PMIC p)
{
    if (p->i2c) MmUnmapIoSpace(p->i2c, BUS_BYTES);
    if (p->lock) ObDereferenceObject(p->lock);
    if (p->lock_handle) (void)ZwClose(p->lock_handle);
    p->i2c = NULL;
    p->lock = NULL;
    p->lock_handle = NULL;
}

/* Only opens it. Whoever makes it, promises to use it. */
static NTSTATUS find_lock(PMOCHA_PMIC p)
{
    static UNICODE_STRING name = RTL_CONSTANT_STRING(L"\\BaseNamedObjects\\MochaI2C5BusV1");
    OBJECT_ATTRIBUTES attributes;
    NTSTATUS status;

    if (p->lock) return STATUS_SUCCESS;
    InitializeObjectAttributes(&attributes, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
    status = ZwOpenEvent(&p->lock_handle, EVENT_ALL_ACCESS, &attributes);
    if (!NT_SUCCESS(status)) {
        p->lock_handle = NULL;
        return status;
    }
    status = ObReferenceObjectByHandle(p->lock_handle, EVENT_ALL_ACCESS, *ExEventObjectType, KernelMode, (PVOID *)&p->lock, NULL);
    if (!NT_SUCCESS(status)) {
        (void)ZwClose(p->lock_handle);
        p->lock_handle = NULL;
        p->lock = NULL;
    }
    return status;
}

static BOOLEAN bus_free(PMOCHA_PMIC p)
{
    if (!(get(p->car, 0x014) & I2C5) || (get(p->car, 0x008) & I2C5)) return FALSE;      /* without a clock the processor would hang */
    return (get(p->i2c, 0x00) & (MODE | SEND)) == MODE && (get(p->i2c, 0x60) & 0xff) == EMPTY;
}

static NTSTATUS take(PMOCHA_PMIC p)
{
    LARGE_INTEGER wait;
    NTSTATUS status;

    if (!p->i2c) return STATUS_INSUFFICIENT_RESOURCES;
    if (p->failures >= PMIC_GIVE_UP) return STATUS_IO_DEVICE_ERROR;
    status = find_lock(p);
    if (!NT_SUCCESS(status)) return status;
    wait.QuadPart = -10000ll * LOCK_MS;
    if (KeWaitForSingleObject(p->lock, Executive, KernelMode, FALSE, &wait) != STATUS_SUCCESS) return STATUS_DEVICE_BUSY;
    if (bus_free(p)) return STATUS_SUCCESS;
    ++p->failures;
    KeSetEvent(p->lock, IO_NO_INCREMENT, FALSE);
    return STATUS_DEVICE_NOT_READY;
}

static NTSTATUS give(PMOCHA_PMIC p, NTSTATUS status)
{
    KeSetEvent(p->lock, IO_NO_INCREMENT, FALSE);
    if (NT_SUCCESS(status)) p->failures = 0;
    else ++p->failures;
    return status;
}

/* One register, one byte. Within the lock. */
static NTSTATUS transfer(PMOCHA_PMIC p, UCHAR page, UCHAR reg, PUCHAR value, BOOLEAN read)
{
    const ULONG wire = (ULONG)page << 1, last = 1u << 17, again = 1u << 16, from = 1u << 19;
    NTSTATUS status = STATUS_IO_TIMEOUT;
    BOOLEAN have = !read;
    ULONG i, irq, fifo;

    if ((get(p->i2c, 0x60) & 0xff) != EMPTY) return STATUS_DEVICE_NOT_READY;
    put(p->i2c, 0x68, 0xff);
    put(p->i2c, 0x50, (ULONG)++p->packet << 16 | 4u << 12 | 0x10);
    put(p->i2c, 0x50, read ? 0 : 1);
    put(p->i2c, 0x50, read ? wire | again : wire | last);
    put(p->i2c, 0x50, read ? reg : reg | (ULONG)*value << 8);
    if (read) {
        put(p->i2c, 0x50, (ULONG)++p->packet << 16 | 4u << 12 | 0x10);
        put(p->i2c, 0x50, 0);
        put(p->i2c, 0x50, wire | from | last);
    }
    for (i = 0; i < BUS_US / 5; ++i) {
        irq = get(p->i2c, 0x68);
        if (irq & 0x3c) {
            status = (irq & 8) ? STATUS_NO_SUCH_DEVICE : STATUS_IO_DEVICE_ERROR;
            break;
        }
        fifo = get(p->i2c, 0x60);
        if (!have && (fifo & 15)) {
            *value = (UCHAR)get(p->i2c, 0x54);
            have = TRUE;
            continue;
        }
        if (have && (irq & 0x80) && (fifo & 0xff) == EMPTY) {
            status = STATUS_SUCCESS;
            break;
        }
        KeStallExecutionProcessor(5);
    }
    put(p->i2c, 0x68, 0xff);
    if (!NT_SUCCESS(status)) {
        /* Empty queues for whoever comes next. */
        put(p->i2c, 0x5c, get(p->i2c, 0x5c) | 3);
        for (i = 0; i < 1000 && (get(p->i2c, 0x5c) & 3); ++i) KeStallExecutionProcessor(2);
    }
    return status;
}

static NTSTATUS in(PMOCHA_PMIC p, UCHAR page, UCHAR reg, PUCHAR value)
{
    return transfer(p, page, reg, value, TRUE);
}
static NTSTATUS out(PMOCHA_PMIC p, UCHAR page, UCHAR reg, UCHAR value)
{
    return transfer(p, page, reg, &value, FALSE);
}

/* For what is written back later, with other bits changed: only two equal answers count, because the bus itself has no check. */
static NTSTATUS in_sure(PMOCHA_PMIC p, UCHAR page, UCHAR reg, PUCHAR value)
{
    UCHAR first = 0, second = 0;
    NTSTATUS status = in(p, page, reg, &first);
    ULONG i;

    for (i = 0; i < 3 && NT_SUCCESS(status); ++i) {
        status = in(p, page, reg, &second);
        if (NT_SUCCESS(status) && first == second) {
            *value = first;
            return STATUS_SUCCESS;
        }
        first = second;
    }
    return NT_SUCCESS(status) ? STATUS_DEVICE_DATA_ERROR : status;
}

static NTSTATUS look_around(PMOCHA_PMIC p)
{
    static const UCHAR registers[PMIC_FOUND] = { ID_SET, ID_ANSWER, LINES, VBUS_CONTROL, VBUS_ANSWER, PIN_DIR, PIN_OUT, PIN_IN, LDOUSB, LDOUSB + 1 };
    NTSTATUS status = STATUS_SUCCESS;
    ULONG i;

    for (i = 0; i < PMIC_FOUND && NT_SUCCESS(status); ++i) status = in(p, registers[i] < LDOUSB || registers[i] > LDOUSB + 1 ? MORE : MAIN, registers[i], &p->found[i]);
    p->seen = NT_SUCCESS(status);
    return status;
}

/* The bits of the ID control that are different, by way of the two registers that set and clear. */
static NTSTATUS id_control(PMOCHA_PMIC p, UCHAR want)
{
    UCHAR now = 0;
    NTSTATUS status = in_sure(p, MORE, ID_SET, &now);

    if (NT_SUCCESS(status) && (now & ~want)) status = out(p, MORE, ID_CLEAR, (UCHAR)(now & ~want));
    if (NT_SUCCESS(status) && (want & ~now)) status = out(p, MORE, ID_SET, (UCHAR)(want & ~now));
    if (NT_SUCCESS(status)) status = in(p, MORE, ID_SET, &now);
    return NT_SUCCESS(status) && now != want ? STATUS_DEVICE_DATA_ERROR : status;
}

NTSTATUS mocha_pmic_id(PMOCHA_PMIC p, ULONG now, PUCHAR id)
{
    UCHAR control = 0;
    NTSTATUS status = take(p);

    if (!NT_SUCCESS(status)) return status;
    if (!p->seen) status = look_around(p);
    if (NT_SUCCESS(status)) status = in(p, MORE, ID_SET, &control);
    if (NT_SUCCESS(status) && control != ID_SENSE) status = in_sure(p, MORE, ID_SET, &control);
    if (NT_SUCCESS(status) && control != ID_SENSE) {
        if (!p->senses) p->id_before = control;
        /* Something else than the two sources and the comparators is on: somebody uses the contact for another purpose. */
        if (control & ~(ID_SENSE | ID_WEAK)) {
            status = STATUS_DEVICE_BUSY;
        } else {
            p->senses = TRUE;
            p->senses_since = now;
            status = id_control(p, ID_SENSE);
        }
    }
    if (NT_SUCCESS(status) && p->senses && now - p->senses_since < ID_SETTLE_MS) return give(p, STATUS_PENDING);
    if (NT_SUCCESS(status)) status = in(p, MORE, ID_ANSWER, id);
    /* News is asked for again: one wrong byte must not end the 5 V. */
    if (NT_SUCCESS(status) && *id != p->id_last) status = in_sure(p, MORE, ID_ANSWER, id);
    if (NT_SUCCESS(status)) p->id_last = *id;
    return give(p, status);
}

NTSTATUS mocha_pmic_id_back(PMOCHA_PMIC p)
{
    NTSTATUS status;

    if (!p->senses) return STATUS_SUCCESS;
    status = take(p);
    if (!NT_SUCCESS(status)) return status;
    status = id_control(p, p->id_before);
    if (NT_SUCCESS(status)) p->senses = FALSE;
    return give(p, status);
}

static NTSTATUS drive(PMOCHA_PMIC p, UCHAR level, UCHAR direction)
{
    UCHAR dir = 0, level_now = 0;
    NTSTATUS status = out(p, MORE, level ? PIN_SET : PIN_CLEAR, PIN);

    if (NT_SUCCESS(status)) status = in_sure(p, MORE, PIN_DIR, &dir);
    if (NT_SUCCESS(status) && ((dir ^ direction) & PIN)) status = out(p, MORE, PIN_DIR, (UCHAR)((dir & ~PIN) | (direction & PIN)));
    if (NT_SUCCESS(status)) status = in(p, MORE, PIN_DIR, &dir);
    if (NT_SUCCESS(status)) status = in(p, MORE, PIN_OUT, &level_now);
    if (NT_SUCCESS(status) && (((dir ^ direction) & PIN) || ((level_now ^ level) & PIN))) status = STATUS_DEVICE_DATA_ERROR;
    return status;
}

NTSTATUS mocha_pmic_pin(PMOCHA_PMIC p, BOOLEAN high)
{
    NTSTATUS status = take(p);

    if (!NT_SUCCESS(status)) return status;
    if (!p->pin_ours) {
        status = in_sure(p, MORE, PIN_DIR, &p->pin_dir);
        if (NT_SUCCESS(status)) status = in_sure(p, MORE, PIN_OUT, &p->pin_out);
        if (NT_SUCCESS(status)) p->pin_ours = TRUE;
    }
    if (NT_SUCCESS(status)) status = drive(p, high ? PIN : 0, PIN);
    return give(p, status);
}

NTSTATUS mocha_pmic_pin_back(PMOCHA_PMIC p)
{
    NTSTATUS status;

    if (!p->pin_ours) return STATUS_SUCCESS;
    status = take(p);
    if (!NT_SUCCESS(status)) return status;
    status = drive(p, (UCHAR)(p->pin_out & PIN), (UCHAR)(p->pin_dir & PIN));
    if (NT_SUCCESS(status)) p->pin_ours = FALSE;
    return give(p, status);
}

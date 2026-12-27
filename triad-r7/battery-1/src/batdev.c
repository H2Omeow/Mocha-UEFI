#include "batdev.h"

/* Gauge: 16 bits, the lower byte first (drivers/power/bq27520_battery.c of the stock kernel). Charger: 8 bits. Its register 9 is never read, the
 * chip forgets its faults with that. */
enum {
    GAUGE_KELVIN10 = 0x06, GAUGE_MV = 0x08, GAUGE_FLAGS = 0x0a, GAUGE_REMAINING = 0x10, GAUGE_FULL = 0x12, GAUGE_MA = 0x14, GAUGE_PERCENT = 0x20,
    GAUGE_DESIGN = 0x2e, CHARGER_STATUS = 0x08, CHARGER_ID = 0x0a
};

static UNICODE_STRING notes_name = RTL_CONSTANT_STRING(L"MochaBattery");

static ULONG milliseconds(VOID)
{
    LARGE_INTEGER time;

    time.QuadPart = KeQueryInterruptTime();
    return RtlExtendedLargeIntegerDivide(time, 10000, NULL).LowPart;
}

static VOID write_notes(PMOCHA_BATDEV b, BOOLEAN last)
{
    MOCHA_BATTERY_NOTES *n = &b->notes;
    ULONG now = milliseconds(), i;
    WDFKEY key;

    n->version = 1;
    n->size = sizeof(*n);
    for (i = 0; i < ASKED_KINDS; ++i) n->asked[i] = (ULONG)b->asked[i];
    if (!last && b->old.version && (now - b->written < BATTERY_WRITE_AGAIN_MS || RtlEqualMemory(n, &b->old, FIELD_OFFSET(MOCHA_BATTERY_NOTES, asked)))) return;
    b->old = *n;
    b->written = now;
    if (!NT_SUCCESS(WdfDeviceOpenRegistryKey(b->device, PLUGPLAY_REGKEY_DEVICE, KEY_SET_VALUE, WDF_NO_OBJECT_ATTRIBUTES, &key))) return;
    (void)WdfRegistryAssignValue(key, &notes_name, REG_BINARY, sizeof(*n), n);
    WdfRegistryClose(key);
}

/* ---- the questions of Windows, by way of battc.sys. They are answered from the last round, at any time ---- */

/* FALSE: this battery is not there, or not any more. */
static BOOLEAN shown(PMOCHA_BATDEV b, ULONG tag, MochaLevel *l)
{
    BOOLEAN there;

    WdfSpinLockAcquire(b->shown_lock);
    *l = b->shown;
    there = l->present && tag == b->tag;
    WdfSpinLockRelease(b->shown_lock);
    return there;
}

static BCLASS_QUERY_TAG_CALLBACK query_tag;
static NTSTATUS query_tag(PVOID context, PULONG tag)
{
    PMOCHA_BATDEV b = (PMOCHA_BATDEV)context;

    InterlockedIncrement(&b->asked[ASKED_TAG]);
    WdfSpinLockAcquire(b->shown_lock);
    *tag = b->shown.present ? b->tag : BATTERY_TAG_INVALID;
    WdfSpinLockRelease(b->shown_lock);
    return *tag == BATTERY_TAG_INVALID ? STATUS_NO_SUCH_DEVICE : STATUS_SUCCESS;
}

static BCLASS_QUERY_INFORMATION_CALLBACK query_information;
static NTSTATUS query_information(PVOID context, ULONG tag, BATTERY_QUERY_INFORMATION_LEVEL level, LONG rate, PVOID buffer, ULONG length, PULONG returned)
{
    static const WCHAR name[] = L"Mi Pad";
    union { BATTERY_INFORMATION information; BATTERY_REPORTING_SCALE scale; ULONG number; } answer;
    PMOCHA_BATDEV b = (PMOCHA_BATDEV)context;
    const VOID *from = &answer;
    ULONG size = sizeof(answer.number);
    MochaLevel l;

    UNREFERENCED_PARAMETER(rate);
    InterlockedIncrement(&b->asked[ASKED_INFORMATION]);
    *returned = 0;
    if (!shown(b, tag, &l)) return STATUS_NO_SUCH_DEVICE;
    RtlZeroMemory(&answer, sizeof(answer));
    switch (level) {
    case BatteryInformation:
        size = sizeof(answer.information);
        answer.information.Capabilities = BATTERY_SYSTEM_BATTERY;
        answer.information.Technology = 1;                              /* it can be charged */
        RtlCopyMemory(answer.information.Chemistry, "LION", 4);
        answer.information.DesignedCapacity = 100 * LEVEL_DESIGN;
        answer.information.FullChargedCapacity = 100 * l.unit;
        answer.information.DefaultAlert1 = 5 * l.unit;
        answer.information.DefaultAlert2 = 10 * l.unit;
        break;
    case BatteryGranularityInformation:
        size = sizeof(answer.scale);
        answer.scale.Granularity = l.unit;
        answer.scale.Capacity = 100 * l.unit;
        break;
    case BatteryTemperature:
        answer.number = l.kelvin10;
        break;
    case BatteryEstimatedTime:
        answer.number = BATTERY_UNKNOWN_TIME;                           /* and success: the taskbar shows nothing if one of its questions fails */
        break;
    case BatteryDeviceName:
        size = sizeof(name);
        from = name;
        break;
    default:
        return STATUS_INVALID_DEVICE_REQUEST;
    }
    *returned = size;
    if (length < size) return STATUS_BUFFER_TOO_SMALL;
    RtlCopyMemory(buffer, from, size);
    return STATUS_SUCCESS;
}

static BCLASS_QUERY_STATUS_CALLBACK query_status;
static NTSTATUS query_status(PVOID context, ULONG tag, PBATTERY_STATUS status)
{
    PMOCHA_BATDEV b = (PMOCHA_BATDEV)context;
    MochaLevel l;

    InterlockedIncrement(&b->asked[ASKED_STATUS]);
    if (!shown(b, tag, &l)) return STATUS_NO_SUCH_DEVICE;
    status->PowerState = l.state;
    status->Capacity = (ULONG)l.percent * l.unit;
    status->Voltage = l.mv;
    status->Rate = mocha_level_rate(&l);
    return STATUS_SUCCESS;
}

/* The gauge cannot call by itself. battc.sys then asks again from time to time, and mocha_batdev_round() tells it about every change. */
static BCLASS_SET_STATUS_NOTIFY_CALLBACK set_status_notify;
static NTSTATUS set_status_notify(PVOID context, ULONG tag, PBATTERY_NOTIFY notify)
{
    UNREFERENCED_PARAMETER(tag);
    UNREFERENCED_PARAMETER(notify);
    InterlockedIncrement(&((PMOCHA_BATDEV)context)->asked[ASKED_NOTIFY]);
    return STATUS_NOT_SUPPORTED;
}

static BCLASS_DISABLE_STATUS_NOTIFY_CALLBACK disable_status_notify;
static NTSTATUS disable_status_notify(PVOID context)
{
    UNREFERENCED_PARAMETER(context);
    return STATUS_NOT_SUPPORTED;
}

VOID mocha_batdev_attach(PMOCHA_BATDEV b)
{
    BATTERY_MINIPORT_INFO_V1_1 m;
    NTSTATUS status;

    if (!b->timer) return;
    RtlZeroMemory(&m, sizeof(m));
    m.MajorVersion = BATTERY_CLASS_MAJOR_VERSION;
    m.MinorVersion = BATTERY_CLASS_MINOR_VERSION_1;
    m.Context = b;
    m.QueryTag = query_tag;
    m.QueryInformation = query_information;
    m.QueryStatus = query_status;
    m.SetStatusNotify = set_status_notify;
    m.DisableStatusNotify = disable_status_notify;
    m.Pdo = WdfDeviceWdmGetPhysicalDevice(b->device);
    m.Fdo = WdfDeviceWdmGetDeviceObject(b->device);
    (void)WdfWaitLockAcquire(b->class_lock, NULL);
    status = BatteryClassInitializeDevice((PBATTERY_MINIPORT_INFO)&m, &b->battery);
    if (!NT_SUCCESS(status)) b->battery = NULL;
    WdfWaitLockRelease(b->class_lock);
    b->notes.class_status = (ULONG)status;
    if (!b->bus.i2c) write_notes(b, TRUE);              /* there will be no round that does it */
}

VOID mocha_batdev_detach(PMOCHA_BATDEV b)
{
    PVOID battery;

    if (!b->timer) return;
    (void)WdfWaitLockAcquire(b->class_lock, NULL);
    battery = b->battery;
    b->battery = NULL;
    WdfWaitLockRelease(b->class_lock);
    if (battery) (void)BatteryClassUnload(battery);     /* waits until nobody is in the functions above */
}

BOOLEAN mocha_batdev_control(PMOCHA_BATDEV b, PIRP irp, PNTSTATUS status)
{
    ULONG kind = IoGetCurrentIrpStackLocation(irp)->Parameters.DeviceIoControl.IoControlCode >> 16;

    /* battc.sys has put two interfaces on this device, battery and power meter. Nothing else is for it. */
    if (!b->timer || (kind != FILE_DEVICE_BATTERY && kind != FILE_DEVICE_PMI)) return FALSE;
    *status = STATUS_NOT_SUPPORTED;
    (void)WdfWaitLockAcquire(b->class_lock, NULL);
    if (b->battery) *status = BatteryClassIoctl(b->battery, irp);
    WdfWaitLockRelease(b->class_lock);
    return *status != STATUS_NOT_SUPPORTED;             /* that alone means: battc.sys has not touched the request */
}

/* ---- the rounds ---- */

/* FALSE: the whole bus is silent, the gauge need not be asked. */
static BOOLEAN ask_charger(PMOCHA_BATDEV b, MochaReading *r)
{
    MOCHA_BATTERY_NOTES *n = &b->notes;
    USHORT value;
    NTSTATUS status = mocha_bus2_read(&b->bus, CHIP_CHARGER, CHARGER_STATUS, 1, &value);

    if (!NT_SUCCESS(status)) {
        n->charger_status = (ULONG)status;
        ++n->charger_failures;
        return status != STATUS_IO_TIMEOUT;
    }
    r->charger = 1;
    r->status = (UCHAR)value;
    if (!n->charger_id && NT_SUCCESS(mocha_bus2_read(&b->bus, CHIP_CHARGER, CHARGER_ID, 1, &value))) n->charger_id = 0x100 | value;
    return TRUE;
}

static BOOLEAN word(PMOCHA_BATDEV b, UCHAR reg, PUSHORT value)
{
    NTSTATUS status = mocha_bus2_read(&b->bus, CHIP_GAUGE, reg, 2, value);

    if (!NT_SUCCESS(status)) b->notes.gauge_status = (ULONG)status;
    return NT_SUCCESS(status);
}

static VOID ask_gauge(PMOCHA_BATDEV b, MochaReading *r)
{
    MOCHA_BATTERY_NOTES *n = &b->notes;
    USHORT current;

    if (!word(b, GAUGE_FLAGS, &r->flags) || !word(b, GAUGE_PERCENT, &r->percent) || !word(b, GAUGE_MV, &r->mv) || !word(b, GAUGE_MA, &current) ||
        !word(b, GAUGE_KELVIN10, &r->kelvin10)) {
        ++n->gauge_failures;
        return;
    }
    r->ma = (SHORT)current;
    r->gauge = 1;
    if (!mocha_level_sense(r)) ++n->nonsense;
    if (b->level.present || !word(b, GAUGE_FULL, &r->full)) return;
    n->full = r->full;
    if (word(b, GAUGE_REMAINING, &n->remaining)) (void)word(b, GAUGE_DESIGN, &n->design);
}

static VOID diary(PMOCHA_BATDEV b, const MochaReading *r, BOOLEAN news)
{
    MOCHA_BATTERY_NOTES *n = &b->notes;
    const MochaLevel *l = &b->level;
    ULONG second = (milliseconds() - b->started) / 1000, why = 0;
    MOCHA_BATTERY_LINE *line;

    if (news) why |= WHY_NEWS;
    if (r->asked && l->misses && l->misses < LEVEL_MISSES) why |= r->gauge ? WHY_NONSENSE : WHY_GAUGE;     /* then it is known */
    if (!r->charger && l->charger_misses < LEVEL_CHARGER_MISSES) why |= WHY_CHARGER;
    if (l->agree) why |= WHY_WAIT;
    if (!why && (!n->lines || second - b->sampled >= BATTERY_SAMPLE_S)) why = WHY_SAMPLE;
    if (!why) return;
    b->sampled = second;
    line = &n->diary[n->lines < DIARY_FIRST ? n->lines : DIARY_FIRST + (n->lines - DIARY_FIRST) % (DIARY - DIARY_FIRST)];
    ++n->lines;
    line->when = (second & 0xffffff) | why << 24;
    line->flags = r->flags;
    line->percent = r->gauge ? (UCHAR)r->percent : 0xff;
    line->shown = l->present ? l->percent : 0xff;
    line->mv = r->gauge ? r->mv : l->mv;
    line->ma = (USHORT)(r->gauge ? r->ma : l->ma);
    line->kelvin10 = r->gauge ? r->kelvin10 : l->kelvin10;
    line->charger = r->status;
    line->state = (UCHAR)(l->state | l->agree << 4);
}

VOID mocha_batdev_round(PMOCHA_BATDEV b)
{
    MochaReading r;
    BOOLEAN news = FALSE;

    (void)WdfWaitLockAcquire(b->round_lock, NULL);
    if (b->polling) {
        ++b->notes.rounds;
        RtlZeroMemory(&r, sizeof(r));
        r.asked = !b->until_gauge || mocha_level_doubt(&b->level);
        b->until_gauge = b->until_gauge ? b->until_gauge - 1 : BATTERY_GAUGE_ROUNDS - 1;
        if (ask_charger(b, &r) && r.asked) ask_gauge(b, &r);
        news = (BOOLEAN)(mocha_level_step(&b->level, &r) != 0);

        WdfSpinLockAcquire(b->shown_lock);
        if (b->level.present && !b->shown.present) {
            ++b->tag;
            ++b->notes.batteries;
            b->notes.unit = b->level.unit;
        }
        b->shown = b->level;
        WdfSpinLockRelease(b->shown_lock);

        diary(b, &r, news);
        write_notes(b, FALSE);
        WdfTimerStart(b->timer, WDF_REL_TIMEOUT_IN_MS(BATTERY_ROUND_MS));
    }
    WdfWaitLockRelease(b->round_lock);
    if (!news) return;
    (void)WdfWaitLockAcquire(b->class_lock, NULL);
    if (b->battery) (void)BatteryClassStatusNotify(b->battery);
    WdfWaitLockRelease(b->class_lock);
}

VOID mocha_batdev_start(PMOCHA_BATDEV b)
{
    if (!b->timer || !b->bus.i2c) return;
    b->started = milliseconds();
    (void)WdfWaitLockAcquire(b->round_lock, NULL);
    mocha_level_init(&b->level);
    b->until_gauge = b->sampled = 0;
    b->polling = TRUE;
    WdfTimerStart(b->timer, WDF_REL_TIMEOUT_IN_MS(BATTERY_FIRST_MS));
    WdfWaitLockRelease(b->round_lock);
}

VOID mocha_batdev_stop(PMOCHA_BATDEV b)
{
    if (!b->timer || !b->polling) return;
    (void)WdfWaitLockAcquire(b->round_lock, NULL);
    b->polling = FALSE;
    WdfWaitLockRelease(b->round_lock);
    WdfTimerStop(b->timer, TRUE);
    write_notes(b, TRUE);
}

VOID mocha_batdev_open(PMOCHA_BATDEV b)
{
    if (!b->timer) return;
    b->notes.open_status = (ULONG)mocha_bus2_open(&b->bus);
    RtlCopyMemory(b->notes.found, b->bus.found, sizeof(b->notes.found));
}

VOID mocha_batdev_close(PMOCHA_BATDEV b)
{
    if (b->timer) mocha_bus2_close(&b->bus);
}

NTSTATUS mocha_batdev_create(PMOCHA_BATDEV b, WDFDEVICE device, PFN_WDF_TIMER round)
{
    WDF_OBJECT_ATTRIBUTES attributes;
    WDF_TIMER_CONFIG config;
    WDFTIMER timer;
    NTSTATUS status;

    b->device = device;
    b->notes.class_status = (ULONG)STATUS_PENDING;
    WDF_OBJECT_ATTRIBUTES_INIT(&attributes);
    attributes.ParentObject = device;
    status = WdfSpinLockCreate(&attributes, &b->shown_lock);
    if (NT_SUCCESS(status)) status = WdfWaitLockCreate(&attributes, &b->round_lock);
    if (NT_SUCCESS(status)) status = WdfWaitLockCreate(&attributes, &b->class_lock);
    if (!NT_SUCCESS(status)) return status;
    WDF_TIMER_CONFIG_INIT(&config, round);
    config.AutomaticSerialization = FALSE;
    attributes.ExecutionLevel = WdfExecutionLevelPassive;
    status = WdfTimerCreate(&config, &attributes, &timer);
    if (NT_SUCCESS(status)) b->timer = timer;
    return status;
}

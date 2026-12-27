#include "usbdev.h"

#define PART 0x38                   /* in the charger's register 10 */
#define PART_BQ24192 0x28

static UNICODE_STRING notes_name = RTL_CONSTANT_STRING(L"MochaUsb");

static ULONG milliseconds(VOID)
{
    LARGE_INTEGER time;

    time.QuadPart = KeQueryInterruptTime();
    return RtlExtendedLargeIntegerDivide(time, 10000, NULL).LowPart;
}

static VOID write_notes(PMOCHA_USBDEV u, BOOLEAN last)
{
    MOCHA_USB_NOTES *n = &u->notes;
    ULONG now = milliseconds();
    WDFKEY key;

    n->version = 1;
    n->size = sizeof(*n);
    if (!last && u->old.version && (now - u->written < USB_WRITE_AGAIN_MS || RtlEqualMemory(n, &u->old, FIELD_OFFSET(MOCHA_USB_NOTES, rounds)))) return;
    u->old = *n;
    u->written = now;
    if (!NT_SUCCESS(WdfDeviceOpenRegistryKey(u->battery->device, PLUGPLAY_REGKEY_DEVICE, KEY_SET_VALUE, WDF_NO_OBJECT_ATTRIBUTES, &key))) return;
    (void)WdfRegistryAssignValue(key, &notes_name, REG_BINARY, sizeof(*n), n);
    WdfRegistryClose(key);
}

/* ---- the charger. Within the lock of the battery's round ---- */
static BOOLEAN ask(PMOCHA_USBDEV u, UCHAR reg, PUCHAR value)
{
    USHORT word = 0;
    NTSTATUS status = mocha_bus2_read(&u->battery->bus, CHIP_CHARGER, reg, 1, &word);

    *value = (UCHAR)word;
    if (NT_SUCCESS(status)) return TRUE;
    u->notes.charger_status = (ULONG)status;
    ++u->notes.failures;
    return FALSE;
}

/* Above all for the registers that are written back with some bits changed. A wrong bit could be one of a voltage, and the bus itself has no check: only two
 * equal answers count, and never all ones, which is what a silent bus looks like. */
static BOOLEAN ask_sure(PMOCHA_USBDEV u, UCHAR reg, PUCHAR value)
{
    UCHAR first, second;
    ULONG i;

    if (!ask(u, reg, &first)) return FALSE;
    for (i = 0; i < 3; ++i) {
        if (!ask(u, reg, &second)) return FALSE;
        if (first == second && first != 0xff) {
            *value = first;
            return TRUE;
        }
        first = second;
    }
    ++u->notes.failures;
    return FALSE;
}

static BOOLEAN tell(PMOCHA_USBDEV u, UCHAR reg, UCHAR value)
{
    NTSTATUS status = mocha_bus2_write(&u->battery->bus, CHIP_CHARGER, reg, value);

    if (NT_SUCCESS(status)) return TRUE;
    u->notes.charger_status = (ULONG)status;
    ++u->notes.failures;
    return FALSE;
}

/* ---- one look ---- */
static VOID look(PMOCHA_USBDEV u, SupplyLook *l, PUCHAR id)
{
    const MochaLevel *level = &u->battery->level;
    MOCHA_USB_NOTES *n = &u->notes;
    NTSTATUS status;
    UCHAR i;

    RtlZeroMemory(l, sizeof(*l));
    l->now = milliseconds();
    *id = 0xff;
    status = mocha_pmic_id(&u->pmic, l->now, id);
    n->lock_status = (ULONG)status;
    if (NT_SUCCESS(status)) l->id = *id == PMIC_ID_GROUND ? ID_GROUND : *id == PMIC_ID_OPEN ? ID_OPEN : ID_OTHER;
    else if (status != STATUS_PENDING && status != STATUS_OBJECT_NAME_NOT_FOUND) ++n->pmic_failures;
    if (u->pmic.seen && !n->pmic_seen) {
        RtlCopyMemory(n->pmic, u->pmic.found, sizeof(n->pmic));
        n->pmic_seen = 1;
    }
    if (!n->charger_seen) {
        for (i = 0; i < CHARGER_WORDS && ask(u, i, &n->charger[i]); ++i) ;
        n->charger_seen = i == CHARGER_WORDS;
    }
    l->config = BQ_CHARGE;
    l->bus = u->state.phase == SUPPLY_OFF ? ask(u, 8, &l->status) : ask_sure(u, 8, &l->status);     /* one wrong byte must not end the 5 V */
    /* Most of the time nothing is in the plug, and that one register is enough. */
    if (l->bus && (u->state.phase != SUPPLY_OFF || u->state.own || l->id == ID_GROUND || !n->rounds || (l->status & (BQ_SOURCE | BQ_GOOD))))
        l->bus = ask_sure(u, 0, &l->input) && ask_sure(u, 1, &l->config) && ask_sure(u, 5, &l->timer);
    l->pin = NT_SUCCESS(status) && (u->battery->notes.charger_id & (0x100 | PART)) == (0x100 | PART_BQ24192);
    l->port = u->port_kind;
    l->battery = level->present;
    l->percent = level->percent;
    l->kelvin10 = level->kelvin10;
}

/* ---- the acts ---- */
static VOID feed(PMOCHA_USBDEV u, const SupplyLook *l)
{
    UCHAR status;

    ++u->notes.feeds;
    u->config_before = l->config;
    u->config_known = TRUE;
    if (!(l->timer & BQ_WATCH)) {
        /* With its watch the chip ends the 5 V by itself, 40 s after the last sign of life from here. */
        u->watch_before = l->timer;
        u->watch_ours = TRUE;
        if (!tell(u, 5, (UCHAR)((l->timer & ~(BQ_WATCH | BQ_RESERVED)) | BQ_WATCH_40))) return;
    }
    if ((l->input & BQ_ASLEEP) && !tell(u, 0, (UCHAR)(l->input & ~BQ_ASLEEP))) return;
    if (!NT_SUCCESS(mocha_pmic_pin(&u->pmic, TRUE))) return;
    /* The last moment to see that somebody has plugged in a charger. */
    if (!ask(u, 8, &status) || (status & (BQ_SOURCE | BQ_GOOD))) return;
    (void)tell(u, 1, (UCHAR)((l->config & ~(BQ_RESETS | BQ_MODE | BQ_MORE)) | BQ_BOOST | BQ_KICK));
}

/* Two ways, each of them is enough. */
static VOID cut(PMOCHA_USBDEV u, const SupplyLook *l)
{
    UCHAR before = u->config_known && !(u->config_before & BQ_BOOST) ? u->config_before : BQ_CHARGE | BQ_MORE, now = l->config;

    ++u->notes.cuts;
    if (!l->bus && !ask_sure(u, 1, &now)) now = u->config_known ? u->config_before : 0x1b;     /* what the chip starts with */
    (void)tell(u, 1, (UCHAR)((now & ~(BQ_RESETS | BQ_MODE | BQ_MORE)) | (before & (BQ_MODE | BQ_MORE))));
    if (u->pmic.pin_ours) (void)mocha_pmic_pin(&u->pmic, FALSE);
}

static VOID restore(PMOCHA_USBDEV u, const SupplyLook *l)
{
    UCHAR i;

    if (u->watch_ours) {
        for (i = 0; i < 3 && !tell(u, 5, (UCHAR)((l->timer & ~(BQ_WATCH | BQ_RESERVED)) | (u->watch_before & BQ_WATCH))); ++i) ;
        u->watch_ours = FALSE;
    }
    for (i = 0; i < 3 && !NT_SUCCESS(mocha_pmic_pin_back(&u->pmic)); ++i) ;
}

static VOID act_on(PMOCHA_USBDEV u, SupplyAct act, const SupplyLook *l)
{
    UCHAR first = 0, second = 0;

    switch (act) {
    case ACT_FEED:
        feed(u, l);
        break;
    case ACT_CUT:
        if ((u->state.why == WHY_CHIP || u->state.why == WHY_NOT_STARTED) && !u->fault && ask(u, 9, &first) && ask(u, 9, &second)) u->fault = (USHORT)(first << 8 | second);
        cut(u, l);
        break;
    case ACT_RESTORE:
        restore(u, l);
        break;
    case ACT_LOOK:
        ++u->notes.looks;
        u->port_kind = mocha_port_look(&u->port);
        break;
    case ACT_LIMIT:
        ++u->notes.limits;
        (void)tell(u, 0, (UCHAR)((l->input & ~(BQ_ASLEEP | BQ_LIMIT)) | u->state.limit));
        break;
    default:
        break;
    }
}

/* ---- the notes ---- */
static VOID diary(PMOCHA_USBDEV u, SupplyAct act, const SupplyLook *l, UCHAR id, ULONG why)
{
    MOCHA_USB_NOTES *n = &u->notes;
    const MochaLevel *level = &u->battery->level;
    ULONG second = (milliseconds() - u->started) / 1000;
    MOCHA_USB_LINE line;

    RtlZeroMemory(&line, sizeof(line));
    line.phase = (UCHAR)u->state.phase;
    line.why = u->state.why;
    line.act = (UCHAR)act;
    line.id = id;
    line.status = l->bus ? l->status : 0xff;
    line.input = l->input;
    line.config = l->config & ~BQ_RESETS;
    line.port = u->port_kind;
    line.tries = u->state.tries;
    line.fault = u->fault;
    if (!n->lines || !RtlEqualMemory(&line.phase, &u->last.phase, 2) || line.id != u->last.id || ((line.status ^ u->last.status) & (BQ_SOURCE | BQ_GOOD)) ||
        (line.input & BQ_LIMIT) != (u->last.input & BQ_LIMIT) || line.port != u->last.port || line.fault != u->last.fault) why |= USB_CHANGED;
    if (why & USB_CHANGED) {
        u->samples = 0;
    } else if ((l->status & (BQ_SOURCE | BQ_GOOD)) && second - u->sampled >= (ULONG)(u->samples < USB_SAMPLES ? USB_SAMPLE_S : USB_LATER_S)) {
        ++u->samples;
        why |= USB_SAMPLE;
    }
    if (!why) return;
    u->last = line;
    u->sampled = second;
    line.when = (second & 0xffffff) | why << 24;
    line.mv = level->mv;
    line.ma = (USHORT)level->ma;
    line.percent = level->present ? level->percent : 0xff;
    n->diary[n->lines < USB_FIRST_LINES ? n->lines : USB_FIRST_LINES + (n->lines - USB_FIRST_LINES) % (USB_LINES - USB_FIRST_LINES)] = line;
    ++n->lines;
    mocha_port_words(&u->port, n->port_now);
}

static VOID count_seconds(PMOCHA_USBDEV u)
{
    ULONG now = milliseconds();

    if (u->state.phase == SUPPLY_ON) {
        if (!u->fed_since) u->fed_since = now | 1;
    } else if (u->fed_since) {
        u->notes.fed_s += (now - u->fed_since) / 1000;
        u->fed_since = 0;
    }
}

VOID mocha_usbdev_round(PMOCHA_USBDEV u)
{
    SupplyLook l;
    SupplyAct act;
    UCHAR id;

    (void)WdfWaitLockAcquire(u->battery->round_lock, NULL);
    if (u->polling) {
        look(u, &l, &id);
        ++u->notes.rounds;
        act = mocha_supply_step(&u->state, &l);
        if (act == ACT_FEED) u->fault = 0;
        if (!u->state.powered) u->port_kind = PORT_UNKNOWN;
        act_on(u, act, &l);
        if (act == ACT_NOTHING && mocha_supply_kick(&u->state, &l)) {
            /* The chip wants to see it twice. */
            ++u->notes.kicks;
            if (tell(u, 1, (UCHAR)((l.config & ~BQ_RESETS) | BQ_KICK))) (void)tell(u, 1, (UCHAR)((l.config & ~BQ_RESETS) | BQ_KICK));
        }
        count_seconds(u);
        diary(u, act, &l, id, 0);
        write_notes(u, FALSE);
        WdfTimerStart(u->timer, WDF_REL_TIMEOUT_IN_MS(u->state.phase != SUPPLY_OFF || l.id == ID_GROUND ? USB_BUSY_ROUND_MS : USB_ROUND_MS));
    }
    WdfWaitLockRelease(u->battery->round_lock);
}

/* ---- the life of the device ---- */
VOID mocha_usbdev_start(PMOCHA_USBDEV u)
{
    if (!u->timer || !u->battery->bus.i2c) return;
    u->started = milliseconds();
    (void)WdfWaitLockAcquire(u->battery->round_lock, NULL);
    mocha_supply_init(&u->state);
    u->port_kind = PORT_UNKNOWN;
    u->sampled = u->samples = 0;
    u->polling = TRUE;
    WdfTimerStart(u->timer, WDF_REL_TIMEOUT_IN_MS(USB_FIRST_MS));
    WdfWaitLockRelease(u->battery->round_lock);
}

VOID mocha_usbdev_stop(PMOCHA_USBDEV u)
{
    LARGE_INTEGER wait;
    SupplyLook l;
    SupplyAct act = ACT_NOTHING;
    UCHAR id = 0xff;
    ULONG i;

    if (!u->timer || !u->polling) return;
    (void)WdfWaitLockAcquire(u->battery->round_lock, NULL);
    u->polling = FALSE;
    WdfWaitLockRelease(u->battery->round_lock);
    WdfTimerStop(u->timer, TRUE);
    /* The tablet goes off or the driver is replaced: no 5 V, and the chips as they were. */
    (void)WdfWaitLockAcquire(u->battery->round_lock, NULL);
    for (i = 0; i < USB_END_TRIES; ++i) {
        look(u, &l, &id);
        act = mocha_supply_end(&u->state, &l);
        if (act == ACT_NOTHING) break;
        act_on(u, act, &l);
        wait.QuadPart = -10000ll * USB_END_MS;
        (void)KeDelayExecutionThread(KernelMode, FALSE, &wait);
    }
    for (i = 0; i < 3 && !(NT_SUCCESS(mocha_pmic_pin_back(&u->pmic)) && NT_SUCCESS(mocha_pmic_id_back(&u->pmic))); ++i) ;
    count_seconds(u);
    diary(u, act, &l, id, USB_LAST);
    WdfWaitLockRelease(u->battery->round_lock);
    write_notes(u, TRUE);
}

VOID mocha_usbdev_open(PMOCHA_USBDEV u)
{
    MOCHA_USB_NOTES *n = &u->notes;

    if (!u->timer || !u->battery->bus.i2c) return;
    n->lock_status = (ULONG)STATUS_PENDING;
    n->open_status = (ULONG)mocha_pmic_open(&u->pmic, u->battery->bus.car);
    if (NT_SUCCESS(n->open_status)) n->open_status = (ULONG)mocha_port_open(&u->port, u->battery->bus.car);
    mocha_port_words(&u->port, n->port);
}

VOID mocha_usbdev_close(PMOCHA_USBDEV u)
{
    mocha_pmic_close(&u->pmic);
    mocha_port_close(&u->port);
}

NTSTATUS mocha_usbdev_create(PMOCHA_USBDEV u, PMOCHA_BATDEV battery, WDFDEVICE device, PFN_WDF_TIMER round)
{
    WDF_OBJECT_ATTRIBUTES attributes;
    WDF_TIMER_CONFIG config;
    WDFTIMER timer;
    NTSTATUS status;

    u->battery = battery;
    if (!battery->timer) return STATUS_DEVICE_NOT_READY;
    WDF_OBJECT_ATTRIBUTES_INIT(&attributes);
    attributes.ParentObject = device;
    attributes.ExecutionLevel = WdfExecutionLevelPassive;
    WDF_TIMER_CONFIG_INIT(&config, round);
    config.AutomaticSerialization = FALSE;
    status = WdfTimerCreate(&config, &attributes, &timer);
    if (NT_SUCCESS(status)) u->timer = timer;
    return status;
}

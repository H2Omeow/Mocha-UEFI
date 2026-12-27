#include "keydev.h"
#include "mocha_touch.h"

static GUID mocha_guid = { 0x885735a1, 0xb302, 0x48d0, { 0x89, 0x20, 0x4d, 0x4f, 0x43, 0x48, 0x54, 0x50 } };
static UNICODE_STRING snapshot_name = RTL_CONSTANT_STRING(L"MochaTouchSnapshot");
static const GUID display_state = { 0x6fe69556, 0x704a, 0x47a0, { 0x8f, 0x24, 0xc2, 0x8d, 0x93, 0x6f, 0xda, 0x47 } };   /* GUID_CONSOLE_DISPLAY_STATE */
static UNICODE_STRING notes_name = RTL_CONSTANT_STRING(L"MochaKeys");

enum { LOOKS = 5, LOOK_AGAIN_MS = 1000, WRITE_AGAIN_MS = 2000, WAITS = 10 };
enum { DARK, LIT, UNKNOWN };    /* k->lit */

static VOID write_notes(PMOCHA_KEYDEV k, ULONG now)
{
    MOCHA_KEY_NOTES *n = &k->notes;
    struct mocha_touch_probe probe;
    WDFKEY key;

    mocha_touch_decoder_evidence(&probe);
    n->version = 2;
    n->size = sizeof(*n);
    n->chip = k->chip.kind | (k->chip.result << 8) | (k->chip.mode << 16) | ((ULONG)k->chip.address << 24);
    n->chip_details = k->chip.variant | (k->chip.control << 8) | ((ULONG)k->chip.where << 16);
    n->chip_evidence = probe.mxt_evidence;
    n->chip_failures = k->chip.failures;
    n->seen = k->keys.seen;
    n->light = k->board.brightness | (k->lit << 8) | ((ULONG)k->board.control << 16) | ((ULONG)k->display << 24);
    n->displays = k->displays;
    if (k->old.version && (now - k->written < WRITE_AGAIN_MS || RtlEqualMemory(n, &k->old, FIELD_OFFSET(MOCHA_KEY_NOTES, reports)))) return;
    k->old = *n;
    k->written = now;
    if (!NT_SUCCESS(WdfDeviceOpenRegistryKey(k->device, PLUGPLAY_REGKEY_DEVICE, KEY_SET_VALUE, WDF_NO_OBJECT_ATTRIBUTES, &key))) return;
    (void)WdfRegistryAssignValue(key, &notes_name, REG_BINARY, sizeof(*n), n);
    WdfRegistryClose(key);
}

/* The power manager calls this on a thread of its own, the first time perhaps while the driver still registers. */
static POWER_SETTING_CALLBACK display_changed;
static NTSTATUS display_changed(LPCGUID setting, PVOID value, ULONG length, PVOID context)
{
    PMOCHA_KEYDEV k = (PMOCHA_KEYDEV)context;

    UNREFERENCED_PARAMETER(setting);
    if (length == sizeof(ULONG)) {
        InterlockedExchange(&k->display, (LONG)(*(ULONG UNALIGNED *)value & 0xff));
        InterlockedIncrement(&k->displays);
    }
    return STATUS_SUCCESS;
}

NTSTATUS mocha_keydev_create(PMOCHA_KEYDEV k, WDFDEVICE device)
{
    LARGE_INTEGER frequency;
    VHF_CONFIG config;
    NTSTATUS status;

    RtlZeroMemory(k, sizeof(*k));
    k->device = device;
    k->lit = LIT;
    k->display = DISPLAY_UNKNOWN;
    mocha_keys_init(&k->keys);
    status = mocha_board_open(&k->board);
    k->notes.board_status = (ULONG)status;
    if (!NT_SUCCESS(status)) return status;
    mocha_board_lines(&k->board, k->notes.lines);
    RtlCopyMemory(k->notes.glow_found, k->board.glow_found, sizeof(k->notes.glow_found));
    (void)KeQueryPerformanceCounter(&frequency);
    mocha_chip_hardware(k->board.i2c + 0x700, k->board.car, k->board.gpio + 0x434, frequency.LowPart / 100);

    VHF_CONFIG_INIT(&config, WdfDeviceWdmGetDeviceObject(device), (USHORT)mocha_keys_descriptor_size, (PUCHAR)mocha_keys_descriptor);
    status = VhfCreate(&config, &k->vhf);
    if (NT_SUCCESS(status)) {
        status = VhfStart(k->vhf);
        if (!NT_SUCCESS(status)) VhfDelete(k->vhf, TRUE);
    }
    k->notes.create_status = (ULONG)status;
    if (!NT_SUCCESS(status)) {
        k->vhf = NULL;
        mocha_board_close(&k->board);
        return status;
    }
    k->running = TRUE;
    /* Without it the light follows the power key alone. */
    if (!NT_SUCCESS(PoRegisterPowerSettingCallback(WdfDeviceWdmGetDeviceObject(device), &display_state, display_changed, k, &k->display_handle))) k->display_handle = NULL;
    return status;
}

VOID mocha_keydev_destroy(PMOCHA_KEYDEV k)
{
    if (!k->running) return;
    k->running = FALSE;
    if (k->display_handle) (void)PoUnregisterPowerSettingCallback(k->display_handle);
    k->display_handle = NULL;
    VhfDelete(k->vhf, TRUE);
    k->vhf = NULL;
    mocha_board_close(&k->board);
}

/* TRUE once Windows has taken everything. */
static BOOLEAN submit(PMOCHA_KEYDEV k)
{
    HID_XFER_PACKET packet;
    UCHAR bytes[KEYS_REPORT_SIZE];
    NTSTATUS status;
    ULONG i;

    for (i = 0; i < KEYS_REPORTS; ++i) {
        if (k->keys.report[i] == k->sent[i]) continue;
        bytes[0] = (UCHAR)(i + 1);
        bytes[1] = k->keys.report[i];
        packet.reportBuffer = bytes;
        packet.reportBufferLen = sizeof(bytes);
        packet.reportId = bytes[0];
        status = VhfReadReportSubmit(k->vhf, &packet);
        k->notes.submit_status = (ULONG)status;
        if (!NT_SUCCESS(status)) {
            ++k->notes.submit_failures;
            return FALSE;
        }
        k->sent[i] = bytes[1];
        ++k->notes.reports;
    }
    return TRUE;
}

static VOID follow_light(PMOCHA_KEYDEV k)
{
    NTSTATUS status;

    if (k->keys.light == k->lit) {
        k->dark_streak = 0;
        return;
    }
    if (!k->keys.light) k->dark_streak = 0;                     /* the owner has just pressed the key: at once */
    if (k->dark_streak > 50 && ++k->dark_streak % 50) return;   /* no more than once a second after the first second */
    status = mocha_board_light(&k->board, k->keys.light);
    k->notes.light_status = (ULONG)status;
    if (NT_SUCCESS(status)) {
        k->lit = k->keys.light;
        k->dark_streak = k->waits = 0;
        ++k->notes.lights;
        return;
    }
    ++k->notes.light_failures;
    if (!k->keys.light) {
        /* The audio driver needs the bus for a moment when a sound begins. Each attempt waits for 100 ms. */
        if (status == STATUS_DEVICE_BUSY && ++k->waits < WAITS) return;
        k->waits = 0;
        /* Perhaps the light is off all the same. Switch it on again until that has worked. */
        k->keys.light = 1;
        k->lit = UNKNOWN;
    } else {
        ++k->dark_streak;
    }
}

static VOID follow_glow(PMOCHA_KEYDEV k)
{
    if (k->keys.glow == k->glowing) return;
    k->glowing = k->keys.glow;
    mocha_board_glow(&k->board, k->glowing);
    if (k->glowing && !k->notes.glows++) mocha_board_glow_state(&k->board, k->notes.glow_lit);
}

VOID mocha_keydev_start(PMOCHA_KEYDEV k)
{
    k->tries = 0;
    k->chip.kind = CHIP_FIRMWARE;
}

VOID mocha_keydev_stop(PMOCHA_KEYDEV k)
{
    LARGE_INTEGER wait;
    ULONG i;

    if (!k->running) return;
    mocha_keys_stop(&k->keys);
    follow_glow(k);
    (void)submit(k);
    wait.QuadPart = -200000;    /* 20 ms */
    for (i = 0; i < 10; ++i) {
        k->dark_streak = 0;
        follow_light(k);
        if (k->lit == LIT) break;
        KeDelayExecutionThread(KernelMode, FALSE, &wait);
    }
}

BOOLEAN mocha_keydev_look(PMOCHA_KEYDEV k, ULONG now)
{
    UCHAR snapshot[CHIP_SNAPSHOT_SIZE];
    ULONG length = sizeof(snapshot), attributes = 0;

    if (!k->running) return FALSE;
    if (k->tries >= LOOKS || (k->tries && (LONG)(now - k->next_try) < 0)) return k->chip.kind == CHIP_MXT;
    ++k->tries;
    k->next_try = now + LOOK_AGAIN_MS;
    if (!NT_SUCCESS(ExGetFirmwareEnvironmentVariable(&snapshot_name, &mocha_guid, snapshot, &length, &attributes))) length = 0;
    /* Only silence of the bus or of the chip can be different the next time. */
    switch (mocha_chip_attach(&k->chip, snapshot, length)) {
    case CHIP_BUS:
    case CHIP_NO_ANSWER:
        break;
    default:
        k->tries = LOOKS;
    }
    return k->chip.kind == CHIP_MXT;
}

NTSTATUS mocha_keydev_touch(PMOCHA_KEYDEV k, UCHAR record[CHIP_RECORD_SIZE])
{
    return (NTSTATUS)mocha_chip_touch(&k->chip, record);
}

VOID mocha_keydev_tick(PMOCHA_KEYDEV k, ULONG now, BOOLEAN finger)
{
    ULONG held;

    if (k->running) {
        ++k->notes.ticks;
        held = mocha_board_buttons(&k->board) | mocha_chip_keys(&k->chip);
        if (submit(k)) {
            mocha_keys_step(&k->keys, held, finger, (ULONG)k->display, now);
            (void)submit(k);
        }
        follow_light(k);
        follow_glow(k);
    }
    write_notes(k, now);
}

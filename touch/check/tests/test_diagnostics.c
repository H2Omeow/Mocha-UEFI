/* Exercise production Win32 call sites. The ARM build checks the native layouts. */
#include <assert.h>
#include <stdio.h>
#include "../firmware.c"
#include "../windows.c"
#include "../raw.c"
#include "../events.h"

static const WCHAR acpi[] = L"ACPI\\MCHA0001\\0", root[] = L"ROOT\\MCHA0001\\0000";
static const WCHAR mocha[] = L"HID\\MOCHA\\0", other[] = L"HID\\OTHER\\0";
static const WCHAR path[] = L"\\\\?\\HID#MOCHA#0#{guid}", diag[] = L"\\\\?\\ACPI#MCHA0001#0#{guid}";
static DWORD last_error, mode, restored, reads, legacy_reads, granted = 1, size_mode, stats_mode;
static DWORD mtdg_status, mtdg_rc, mtsn_new, mtsn_error, fw_error;
static DWORD trace_reads, trace_error, trace_flags, trace_after_irq;
static LPCWSTR raw_path;
static DWORD raw_mode;
static unsigned int calls, ioctls;

static BOOL eq(LPCWSTR a, LPCWSTR b)
{
    while (*a && *a == *b) { ++a; ++b; }
    return *a == *b;
}
SIZE_T wlen(LPCWSTR a) { UINT n = 0; while (*a++) ++n; return n; }
BOOL wcopy(LPWSTR dst, UINT size, LPCWSTR src)
{
    if (wlen(src) >= size) return FALSE;
    while ((*dst++ = *src++) != 0) {}
    return TRUE;
}
void SetLastError(DWORD error) { last_error = error; }
DWORD GetLastError(void) { return last_error; }
INT wsprintfW(LPWSTR dst, LPCWSTR fmt, ...) { assert(wcopy(dst, 144, fmt)); return (INT)wlen(fmt); }
LPCWSTR source_name(DWORD n) { (void)n; return L"source"; }
void check_log(LPCWSTR label, DWORD value)
{
    if (eq(label, L"MTDG_STATUS")) mtdg_status = value;
    if (eq(label, L"MTDG_RESULT")) mtdg_rc = value;
    if (eq(label, L"MTSN_SAMPLES")) mtsn_new = value;
    if (eq(label, L"MTSN_WIN32_ERROR")) mtsn_error = value;
    if (eq(label, L"MTDG_WIN32_ERROR")) fw_error = value;
    if (eq(label, L"MTIB_WIN32_ERROR")) trace_error = value;
    if (eq(label, L"MTIB_FLAGS")) trace_flags = value;
    if (eq(label, L"MTIB_AFTER_IRQ")) trace_after_irq = value;
}
HANDLE GetCurrentProcess(void) { return (HANDLE)1; }
BOOL OpenProcessToken(HANDLE process, DWORD access, HANDLE *out)
{
    assert(process == (HANDLE)1 && access == 0x28); *out = (HANDLE)2; return TRUE;
}
BOOL LookupPrivilegeValueW(LPCWSTR system, LPCWSTR name, Luid *id)
{
    assert(!system && eq(name, L"SeSystemEnvironmentPrivilege")); id->low = 9; return TRUE;
}
BOOL AdjustTokenPrivileges(HANDLE token, BOOL all, TokenPrivileges *req, DWORD n, TokenPrivileges *old, DWORD *used)
{
    assert(token == (HANDLE)2 && !all && req->count == 1 && req->luid.low == 9);
    if (n) {
        assert(n == sizeof(*old) && req->attributes == 2);
        if (!granted) { last_error = 1300; return TRUE; }
        *old = *req; old->attributes = 0; *used = n;
    } else {
        assert(!old && !used && !req->attributes); ++restored;
    }
    return TRUE;
}
BOOL CloseHandle(HANDLE handle) { assert(handle == (HANDLE)2 || handle == (HANDLE)3); return TRUE; }
DWORD GetFirmwareEnvironmentVariableW(LPCWSTR name, LPCWSTR guid, LPVOID buffer, DWORD capacity)
{
    BYTE *b = buffer;
    assert(eq(guid, FW_GUID));
    if (eq(name, L"MochaTouchI2cBoot")) {
        ++trace_reads;
        assert(capacity == 56);
        if (mode == 1 || mode == 3) { last_error = 203; return 0; }
        for (DWORD i = 0; i < capacity; ++i) b[i] = 0;
        b[0] = 'M'; b[1] = 'T'; b[2] = 'I'; b[3] = 'B'; b[4] = 1; b[5] = 56;
        b[6] = 2; b[7] = 15; b[12] = 0xf; b[16] = 0x20; b[52] = 0x90; b[55] = 0xab;
        return mode == 2 ? 55 : 56;
    }
    assert(capacity == 64);
    for (DWORD i = 0; i < capacity; ++i) b[i] = 0;
    b[0] = 'M'; b[1] = 'T'; b[4] = 1; b[6] = 3; b[7] = 11;
    b[8] = 0xed; b[9] = 0xff; b[10] = 0xff; b[11] = 0xff;
    if (eq(name, L"MochaTouchSnapshot")) {
        ++reads;
        if (mode == 1 || mode == 3) { last_error = 203; return 0; }
        b[2] = 'S'; b[3] = 'N'; b[5] = 64;
        b[12] = 7; b[13] = 15; b[14] = 15; b[15] = 2; b[24] = 71;
        return mode == 2 ? 12 : 64;
    }
    /* A full MTCH read consumes hardware queue state. */
    assert(eq(name, L"MochaTouchDiag")); ++legacy_reads;
    if (mode == 3) { last_error = 203; return 0; }
    b[2] = 'D'; b[3] = 'G'; b[5] = 16; return 16;
}

static void test_firmware(void)
{
    HealthLines text = {0};
    firmware_status(&text, TRUE);
    assert(reads == 1 && !legacy_reads && restored == 1 && mtdg_status == 3 && mtdg_rc == (DWORD)-19);
    assert(mtsn_new == 71 && !mtsn_error && text.runtime[0]);
    assert(trace_reads == 1 && !trace_error && trace_flags == 15 && trace_after_irq == 0xab000090 && text.after[0]);
    mode = 1; firmware_status(&text, TRUE);
    assert(reads == 2 && legacy_reads == 1 && restored == 2 && mtsn_error == 203 && !text.runtime[0]);
    assert(trace_reads == 2 && trace_error == 203 && text.bus[0] && !text.before[0] && !text.after[0]);
    mode = 2; firmware_status(&text, TRUE);
    assert(reads == 3 && legacy_reads == 2 && restored == 3 && mtsn_error == 11 && trace_error == 11);
    mode = 3; firmware_status(&text, TRUE);
    assert(reads == 4 && legacy_reads == 3 && fw_error == 203 && !text.probe[0]);
    granted = 0; firmware_status(&text, TRUE);
    assert(reads == 4 && legacy_reads == 3 && restored == 4 && fw_error == 1300);
    assert(trace_reads == 4 && !text.bus[0] && !text.before[0] && !text.after[0]);
}

DWORD CM_Get_Device_ID_List_SizeW(DWORD *n, LPCWSTR filter, DWORD flags)
{
    assert(!filter && flags == 0x100); *n = 128; return 0;
}
DWORD CM_Get_Device_ID_ListW(LPCWSTR filter, LPWSTR dst, DWORD n, DWORD flags)
{
    assert(!filter && flags == 0x100 && n == 128);
    LPCWSTR all[] = {root, other, acpi, mocha};
    for (UINT i = 0; i < COUNT(all); ++i) {
        UINT chars = wlen(all[i]) + 1; assert(wcopy(dst, n, all[i])); dst += chars; n -= chars;
    }
    *dst = 0; return 0;
}
DWORD CM_Locate_DevNodeW(DWORD *node, LPWSTR id, DWORD flags)
{
    assert(!flags); *node = eq(id, root) ? 1 : eq(id, acpi) ? 2 : eq(id, mocha) ? 4 : 5; return 0;
}
DWORD CM_Get_Parent(DWORD *parent, DWORD child, DWORD flags)
{
    assert(!flags);
    if (child == 4) *parent = 3;
    else if (child == 3) *parent = 2;
    else if (child == 5) *parent = 1;
    else return 13;
    return 0;
}
DWORD CM_Get_DevNode_Status(DWORD *status, DWORD *problem, DWORD node, DWORD flags)
{
    assert(!flags && (node == 2 || node == 4)); *status = 8; *problem = 0; return 0;
}
DWORD CM_Get_Device_Interface_ListW(const Guid *guid, LPCWSTR id, LPWSTR dst, DWORD n, DWORD flags)
{
    LPCWSTR s;
    assert(!flags);
    if (guid->a == hid_guid.a) { assert(eq(id, mocha)); s = path; }
    else { assert(guid->a == diag_guid.a && eq(id, acpi)); s = diag; }
    assert(wcopy(dst, n - 1, s)); dst[wlen(s) + 1] = 0; return 0;
}
HANDLE CreateFileW(LPCWSTR name, DWORD access, DWORD shared, LPVOID sa, DWORD disposition, DWORD flags, HANDLE template)
{
    assert(eq(name, diag) && access == GENERIC_READ && shared == 3 && !sa);
    assert(disposition == OPEN_EXISTING && flags == FILE_ATTRIBUTE_NORMAL && !template); return (HANDLE)3;
}
BOOL DeviceIoControl(HANDLE handle, DWORD code, void *input, DWORD in_len, void *out, DWORD n, DWORD *bytes, void *overlapped)
{
    assert(handle == (HANDLE)3 && code == IOCTL_MOCHA_GET_STATS && !input && !in_len && !overlapped);
    assert(n == sizeof(MochaVhfStats)); ++ioctls;
    MochaVhfStats s = {0};
    s.magic = MOCHA_STATS_MAGIC; s.version = stats_mode ? 0 : MOCHA_STATS_VERSION; s.size = n;
    *(MochaVhfStats *)out = s; *bytes = n; return TRUE;
}
UINT GetRawInputDeviceInfoW(HANDLE handle, UINT cmd, void *buffer, UINT *capacity)
{
    ++calls; assert(handle == (HANDLE)4 && cmd == 0x20000007 && *capacity == 384);
    if (size_mode == 1) return (UINT)-1;
    if (size_mode == 2) return 0;
    assert(wcopy(buffer, *capacity, raw_path));
    /* 15035 win32kfull!NtUserGetRawInputDeviceInfo leaves capacity intact on success. */
    return wlen(raw_path) + 1;
}
BOOL RegisterRawInputDevices(const RawDevice *d, UINT count, UINT bytes)
{
    assert(count == 1 && bytes == sizeof(*d) && d->page == 13 && d->usage == 4 && d->flags == 0x100);
    return d->target == (HWND)6;
}
UINT GetRawInputData(HANDLE h, UINT cmd, void *out, UINT *size, UINT header)
{
    RawHid *raw = out;
    assert(h == (HANDLE)7 && cmd == 0x10000003 && *size == sizeof(*raw) && header == 16);
    raw->device = (HANDLE)4; raw->type = 2; raw->stride = 10; raw->count = raw_mode ? 300 : 2;
    raw->size = 44;
    for (UINT i = 0; i < 20; ++i) raw->data[i] = 0;
    raw->data[0] = raw->data[1] = raw->data[9] = raw->data[10] = raw->data[19] = 1;
    return raw->size;
}

static void test_windows(void)
{
    assert(!enumerate_source() && eq(source_id, acpi) && hid_started == 1 && hid_count == 1);
    assert(working_paths.count == 1 && !window_paths.count); publish_hid_paths();
    raw_path = L"\\\\?\\hid#mocha#0#{GUID}";
    assert(!mocha_hid_handle(NULL) && !calls);
    assert(mocha_hid_handle((HANDLE)4) && calls == 1);
    size_mode = 1; assert(!mocha_hid_handle((HANDLE)4));
    size_mode = 2; assert(!mocha_hid_handle((HANDLE)4));
    size_mode = 0;
    start_raw((HWND)6); observe_raw((HANDLE)7);
    assert(!raw_error && raw_reports == 2 && raw_tip == 1 && raw_lift == 1);
    raw_path = L"\\\\?\\hid#other#0#{GUID}";
    observe_raw((HANDLE)7); assert(raw_unmatched == 1 && raw_reports == 2);
    raw_path = path; raw_mode = 1;
    observe_raw((HANDLE)7); assert(raw_unmatched == 2 && raw_reports == 2);
    MochaVhfStats s;
    assert(!stats_read(&s) && ioctls == 1);
    stats_mode = 1; assert(stats_read(&s) == 11 && ioctls == 2);
}

int main(void)
{
    test_firmware(); test_windows();
    assert(pointer_origin(1, 2, 1, 4, 1, 1) == MOCHA_POINTER_HARDWARE);
    assert(pointer_origin(1, 2, 1, 4, 2, 1) == MOCHA_POINTER_INJECTED);
    assert(pointer_origin(0, 2, 1, 4, 1, 1) == MOCHA_POINTER_UNKNOWN);
    assert(pointer_origin(1, 2, 0, 4, 1, 1) == MOCHA_POINTER_UNKNOWN);
    assert(pointer_origin(1, 2, 1, 4, 0, 1) == MOCHA_POINTER_UNKNOWN);
    assert(pointer_origin(1, 2, 1, 1, 1, 1) == MOCHA_POINTER_UNKNOWN);
    assert(pointer_origin(1, 2, 1, 4, 1, 0) == MOCHA_POINTER_OTHER);
    assert(pointer_origin(1, 4, 1, 4, 1, 1) == MOCHA_POINTER_OTHER);
    puts("Checker MTIB/MTSN/MTDG, privilege, matched PnP/HID, raw packet and pointer-origin tests passed");
    return 0;
}

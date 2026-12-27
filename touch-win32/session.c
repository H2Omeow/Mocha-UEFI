#include "win_input.h"

API HANDLE __stdcall CreateMutexW(LPVOID, BOOL, LPCWSTR);
API LPWSTR __stdcall GetCommandLineW(void);
API DWORD __stdcall GetTickCount(void);
API HMODULE __stdcall LoadLibraryExW(LPCWSTR, HANDLE, DWORD);
API BOOL __stdcall FreeLibrary(HMODULE);
API void __stdcall OutputDebugStringA(LPCSTR);

enum { LOAD_FROM_SYSTEM32 = 0x800, WM_ENDSESSION_ = 0x16, TOKEN_ADJUST_AND_QUERY = 0x28 };

typedef struct { DWORD low; LONG high; } Luid;
typedef struct { DWORD count; Luid luid; DWORD attributes; } Privileges;
typedef BOOL (__stdcall *OpenToken)(HANDLE, DWORD, HANDLE *);
typedef BOOL (__stdcall *LookupPrivilege)(LPCWSTR, LPCWSTR, Luid *);
typedef BOOL (__stdcall *AdjustPrivileges)(HANDLE, BOOL, Privileges *, DWORD, Privileges *, DWORD *);
typedef struct {
    HMODULE module;
    HANDLE token;
    AdjustPrivileges adjust;
    Privileges previous;
} TokenGrant;

static HANDLE log_file;
static DWORD log_bytes;
static MtContact contact;
static MtOutput output;
static TokenGrant grant;
static DWORD poll_interval, last_read_ms;
static UINT session_result;
static int have_read, allow_fixture;

enum Issue { HEALTHY, READ_ERROR, BAD_REPORT, BAD_SCREEN, BAD_SEQUENCE, INJECT_ERROR };
static enum Issue issue;
static DWORD issue_detail;

static void open_log(void) {
    WCHAR path[300];
    DWORD length = GetTempPathW(260, path);
    /* The WinPE integration uses X: as its RAM disk. On other volumes the
       same events are still available via OutputDebugString. */
    if (!length || length >= 260 || (path[0] != 'X' && path[0] != 'x') ||
        path[1] != ':' || path[2] != '\\' || !wappend(path, 300, L"mocha-touch.log")) return;
    HANDLE h = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS,
                           FILE_ATTRIBUTE_NORMAL, NULL);
    if (h != INVALID_HANDLE_VALUE) log_file = h;
}

void mt_log(const char *event, DWORD value) {
    static const char hex[] = "0123456789abcdef";
    char line[96];
    DWORD n = 0, written;
    while (*event && n < sizeof(line) - 16) line[n++] = *event++;
    line[n++] = ' '; line[n++] = '0'; line[n++] = 'x';
    for (int shift = 28; shift >= 0; shift -= 4) line[n++] = hex[(value >> shift) & 15];
    line[n++] = '\r'; line[n++] = '\n'; line[n] = 0;
    OutputDebugStringA(line);
    if (log_file && log_bytes + n <= 65536 && WriteFile(log_file, line, n, &written, NULL))
        log_bytes += written;
}

static UINT fail(const char *event, UINT status) {
    mt_log(event, GetLastError());
    return status;
}

static int white(WCHAR c) { return c == ' ' || c == '\t'; }

int mt_options(LPCWSTR command) {
    while (white(*command)) ++command;
    int quoted = 0;
    while (*command && (quoted || !white(*command))) {
        if (*command++ == '"') quoted = !quoted;
    }
    if (quoted) return -1;
    while (white(*command)) ++command;
    if (!*command) return 0;
    quoted = *command == '"';
    if (quoted) ++command;
    LPCWSTR option = L"--allow-qemu-fixture";
    while (*option && *option == *command) { ++command; ++option; }
    if (*option || (quoted && *command++ != '"')) return -1;
    while (white(*command)) ++command;
    return *command ? -1 : 1;
}

static BOOL enable_privilege(void) {
    grant.module = LoadLibraryExW(L"advapi32.dll", NULL, LOAD_FROM_SYSTEM32);
    if (!grant.module) { mt_log("PRIVILEGE_DLL_ERROR", GetLastError()); return FALSE; }
    OpenToken open = (OpenToken)GetProcAddress(grant.module, "OpenProcessToken");
    LookupPrivilege lookup = (LookupPrivilege)GetProcAddress(grant.module, "LookupPrivilegeValueW");
    grant.adjust = (AdjustPrivileges)GetProcAddress(grant.module, "AdjustTokenPrivileges");
    if (!open || !lookup || !grant.adjust) {
        mt_log("PRIVILEGE_API_MISSING", MT_ERROR_PROC_NOT_FOUND);
        return FALSE;
    }
    if (!open(GetCurrentProcess(), TOKEN_ADJUST_AND_QUERY, &grant.token)) {
        mt_log("TOKEN_OPEN_ERROR", GetLastError());
        return FALSE;
    }
    Privileges request = {1, {0, 0}, 2}; /* SE_PRIVILEGE_ENABLED */
    if (!lookup(NULL, L"SeSystemEnvironmentPrivilege", &request.luid)) {
        mt_log("PRIVILEGE_LOOKUP_ERROR", GetLastError());
        return FALSE;
    }
    DWORD size = 0;
    SetLastError(0);
    BOOL adjusted = grant.adjust(grant.token, FALSE, &request, sizeof(grant.previous), &grant.previous, &size);
    DWORD error = GetLastError(); /* TRUE + ERROR_NOT_ALL_ASSIGNED means it was absent. */
    if (!adjusted || error != 0) { mt_log("PRIVILEGE_UNAVAILABLE", error); return FALSE; }
    mt_log("SYSTEM_ENV_PRIVILEGE_ENABLED", 1);
    return TRUE;
}

static void close_privilege(void) {
    if (grant.token) {
        if (grant.adjust && grant.previous.count &&
            !grant.adjust(grant.token, FALSE, &grant.previous, 0, NULL, NULL))
            mt_log("PRIVILEGE_RESTORE_ERROR", GetLastError());
        CloseHandle(grant.token);
    }
    if (grant.module) FreeLibrary(grant.module);
}

typedef BOOL (__stdcall *SetProcessContext)(HANDLE);
typedef HANDLE (__stdcall *SetThreadContext)(HANDLE);
typedef LONG (__stdcall *SetProcessAwareness)(INT);
typedef LONG (__stdcall *GetProcessAwareness)(HANDLE, INT *);
typedef BOOL (__stdcall *LegacyDpi)(void);

static BOOL set_dpi(HMODULE user) {
    SetProcessContext process = (SetProcessContext)GetProcAddress(user, "SetProcessDpiAwarenessContext");
    SetThreadContext thread = (SetThreadContext)GetProcAddress(user, "SetThreadDpiAwarenessContext");
    for (LONG context = -4; context <= -3; ++context) { /* PerMonitorV2, then PerMonitor. */
        if ((process && process((HANDLE)(LONG_PTR)context)) || (thread && thread((HANDLE)(LONG_PTR)context))) {
            mt_log("DPI_PER_MONITOR_CONTEXT", (DWORD)context);
            return TRUE;
        }
    }
    HMODULE shcore = LoadLibraryExW(L"shcore.dll", NULL, LOAD_FROM_SYSTEM32);
    if (shcore) {
        SetProcessAwareness set = (SetProcessAwareness)GetProcAddress(shcore, "SetProcessDpiAwareness");
        GetProcessAwareness get = (GetProcessAwareness)GetProcAddress(shcore, "GetProcessDpiAwareness");
        INT current = -1;
        BOOL per_monitor = (set && set(2) == 0) || (get && get(NULL, &current) == 0 && current == 2);
        FreeLibrary(shcore);
        if (per_monitor) { mt_log("DPI_PER_MONITOR", 2); return TRUE; }
        if (set || get) return FALSE;
    }
    if (process || thread) return FALSE;
    LegacyDpi set = (LegacyDpi)GetProcAddress(user, "SetProcessDPIAware");
    LegacyDpi get = (LegacyDpi)GetProcAddress(user, "IsProcessDPIAware");
    if ((set && set()) || (get && get())) { mt_log("DPI_SYSTEM_AWARE", 1); return TRUE; }
    return FALSE;
}

static void diagnose(enum Issue kind, const char *event, DWORD detail) {
    if (issue != kind || detail != issue_detail) mt_log(event, detail);
    issue = kind;
    issue_detail = detail;
}

static void set_poll(HWND window, DWORD interval) {
    if (interval == poll_interval) return;
    if (SetTimer(window, 1, interval, NULL)) poll_interval = interval;
    else { session_result = fail("POLL_TIMER_ERROR", 6); PostQuitMessage(0); }
}

static DWORD acquisition_interval(enum Issue kind, DWORD detail) {
    if (kind == BAD_REPORT) return detail == MT_NOT_READY ? MT_POLL_MS : MT_IDLE_MS;
    if (kind != READ_ERROR) return MT_IDLE_MS;
    /* An identified RMI controller can have no trusted sample until the first finger.
       EFI_NOT_READY and ambiguous firmware errors must keep acquisition at 50 Hz. */
    switch (detail) {
    case MT_ERROR_FILE_NOT_FOUND:
    case MT_ERROR_ENVVAR_NOT_FOUND:
    case MT_ERROR_INVALID_FUNCTION:
    case MT_ERROR_NOT_SUPPORTED:
    case MT_ERROR_CALL_NOT_IMPLEMENTED:
    case MT_ERROR_ACCESS_DENIED:
    case MT_ERROR_PRIVILEGE_NOT_HELD:
        return MT_IDLE_MS;
    default:
        return MT_POLL_MS;
    }
}

static void read_failed(HWND window, enum Issue kind, const char *event, DWORD detail) {
    diagnose(kind, event, detail);
    DWORD interval = acquisition_interval(kind, detail);
    if (mt_interrupt(&contact, mt_win_emit, &output) == MT_OUTPUT_FAILED) {
        mt_log("INPUT_RELEASE_ERROR", output.error);
        interval = MT_POLL_MS;
    }
    set_poll(window, interval);
}

static void poll(HWND window) {
    DWORD now = GetTickCount();
    if (have_read && now - last_read_ms < poll_interval) return;
    have_read = 1;
    last_read_ms = now;
    uint8_t raw[MT_SIZE];
    SetLastError(0);
    DWORD bytes = GetFirmwareEnvironmentVariableW(L"MochaTouchState",
                        L"{885735A1-B302-48D0-8920-4D4F43485450}", raw, sizeof(raw));
    if (!bytes) { read_failed(window, READ_ERROR, "FIRMWARE_READ_ERROR", GetLastError()); return; }
    MtSample sample;
    MtDecode decoded = mt_decode(raw, bytes, allow_fixture, &sample);
    if (decoded != MT_VALID) { read_failed(window, BAD_REPORT, "REPORT_REJECTED", decoded); return; }
    MtScreen screen = {GetSystemMetrics(76), GetSystemMetrics(77),    /* SM_X/YVIRTUALSCREEN */
                       GetSystemMetrics(78), GetSystemMetrics(79)};   /* SM_CX/CYVIRTUALSCREEN */
    if (!mt_screen_valid(screen)) { read_failed(window, BAD_SCREEN, "VIRTUAL_SCREEN_INVALID", 0); return; }
    int new_source = !contact.have_sample || contact.last_sample.source != sample.source;
    if (new_source || issue == READ_ERROR || issue == BAD_REPORT) {
        const char *source = "SOURCE_QEMU_FIXTURE";
        if (sample.source == MT_RMI4) source = "SOURCE_RMI4";
        else if (sample.source == MT_MAXTOUCH) source = "SOURCE_MAXTOUCH";
        mt_log(source, sample.sequence);
    }
    MtResult result = mt_observe(&contact, &sample, screen, now, output.inject != NULL, mt_win_emit, &output);
    if (result == MT_OK) issue = HEALTHY;
    else if (result == MT_OUTPUT_FAILED) diagnose(INJECT_ERROR, "INPUT_DELIVERY_ERROR", output.error);
    else diagnose(BAD_SEQUENCE, "SOURCE_SEQUENCE_REJECTED", result);
    set_poll(window, (result == MT_STALE || result == MT_CONFLICT) ? MT_IDLE_MS : MT_POLL_MS);
}

static LRESULT __stdcall session_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_TIMER:
        if (wp == 1) poll(hwnd);
        return 0;
    case WM_DISPLAYCHANGE:
        mt_log("DISPLAY_CHANGED", wp);
        (void)mt_display_change(&contact, output.inject != NULL, mt_win_emit, &output);
        output.need_update_before_up = 0;
        output.cancel_attempt = 0;
        output.retried_up = 0;
        return 0;
    case WM_ENDSESSION_:
        if (wp) DestroyWindow(hwnd);
        return 0;
    case WM_DESTROY:
        KillTimer(hwnd, 1);
        if (mt_interrupt(&contact, mt_win_emit, &output) != MT_OK)
            mt_log("WINDOW_RELEASE_ERROR", output.error);
        PostQuitMessage(0);
        return 0;
    default:
        return DefWindowProcW(hwnd, msg, wp, lp);
    }
}

static UINT run_session(void) {
    allow_fixture = mt_options(GetCommandLineW());
    if (allow_fixture < 0) { mt_log("UNKNOWN_OPTION", 2); return 2; }
    mt_log("ALLOW_QEMU_FIXTURE", (DWORD)allow_fixture);
    if (!enable_privilege()) return 3;
    HMODULE user = GetModuleHandleW(L"user32.dll");
    if (!user) return fail("USER32_MODULE_ERROR", 4);
    if (!set_dpi(user)) return fail("DPI_SETUP_ERROR", 4);
    MtInitializeTouch init = (MtInitializeTouch)GetProcAddress(user, "InitializeTouchInjection");
    MtInjectTouch inject = (MtInjectTouch)GetProcAddress(user, "InjectTouchInput");
    if (!mt_start_output(&output, init, inject)) return 5;

    WNDCLASSW wc = {0};
    wc.lpfnWndProc = session_proc;
    wc.hInstance = GetModuleHandleW(NULL);
    wc.lpszClassName = L"MochaTouchSessionWindow";
    if (!RegisterClassW(&wc)) return fail("SESSION_CLASS_ERROR", 6);
    /* Hidden top-level window receives WM_DISPLAYCHANGE and session shutdown broadcasts. */
    HWND window = CreateWindowExW(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, wc.lpszClassName,
                     L"MochaTouch", WS_POPUP, 0, 0, 0, 0, NULL, NULL, wc.hInstance, NULL);
    if (!window) return fail("SESSION_WINDOW_ERROR", 6);
    set_poll(window, MT_POLL_MS);
    MSG message;
    INT rc;
    while ((rc = GetMessageW(&message, NULL, 0, 0)) > 0) DispatchMessageW(&message);
    if (rc < 0) session_result = fail("SESSION_MESSAGE_ERROR", 6);
    if (IsWindow(window)) DestroyWindow(window);
    for (int i = 0; i < 3 && contact.active; ++i) {
        if (i) Sleep(MT_POLL_MS);
        if (mt_interrupt(&contact, mt_win_emit, &output) != MT_OK) mt_log("EXIT_RELEASE_ERROR", output.error);
    }
    return session_result;
}

void mainCRTStartup(void) {
    SetLastError(0);
    HANDLE singleton = CreateMutexW(NULL, FALSE, L"Local\\MochaTouchSession-v1");
    DWORD error = GetLastError();
    if (!singleton || error == MT_ERROR_ALREADY_EXISTS) {
        mt_log("SESSION_MUTEX_ERROR_OR_ALREADY_RUNNING", error);
        if (singleton) CloseHandle(singleton);
        ExitProcess(error == MT_ERROR_ALREADY_EXISTS ? 0 : 6);
        return;
    }
    open_log();
    mt_log("ARMNT_TOUCH_SESSION_START", 1);
    UINT result = run_session();
    close_privilege();
    mt_log("SESSION_EXIT", result);
    if (log_file) CloseHandle(log_file);
    CloseHandle(singleton);
    ExitProcess(result);
}

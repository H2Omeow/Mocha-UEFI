#include "check.h"
#include <shellapi.h>
#include <stdarg.h>
#include <stdio.h>
#include <winternl.h>
NTSYSAPI NTSTATUS NTAPI RtlGetVersion(PRTL_OSVERSIONINFOW);

static BOOL output_failed;

void line(const char *format, ...) {
    char buffer[1400];
    va_list args;
    va_start(args, format);
    int length = _vsnprintf(buffer, sizeof(buffer)-2, format, args);
    va_end(args);
    if (length < 0 || (size_t)length >= sizeof(buffer)-2) { output_failed = TRUE; return; }
    buffer[length++] = '\r'; buffer[length++] = '\n';
    DWORD written;
    if (!WriteFile(GetStdHandle(STD_OUTPUT_HANDLE), buffer, length, &written, NULL) || written != (DWORD)length)
        output_failed = TRUE;
}

void wide_field(const char *key, const WCHAR *value) {
    char utf8[1100];
    if (WideCharToMultiByte(CP_UTF8, 0, value, -1, utf8, sizeof(utf8), NULL, NULL)) line("%s=%s", key, utf8);
    else line("%s.conversion_error=%lu", key, GetLastError());
}

int native_error(const char *operation, DWORD error) {
    line("%s.error=0x%08lx", operation, error);
    return error == ERROR_SERVICE_NOT_ACTIVE || error == ERROR_SERVICE_DISABLED || error == RPC_S_SERVER_UNAVAILABLE ||
           error == ERROR_MOD_NOT_FOUND || error == ERROR_PROC_NOT_FOUND ? CHECK_UNAVAILABLE : CHECK_FAILED;
}

BOOL index_arg(const WCHAR *s, DWORD *value) {
    DWORD n=0;
    if (!*s) return FALSE;
    while (*s) {
        if (*s < '0' || *s > '9' || n > (MAXDWORD-(DWORD)(*s-'0'))/10) return FALSE;
        n = n*10+(*s++-'0');
    }
    *value=n;
    return TRUE;
}

void mainCRTStartup(void) {
    int argc, result=CHECK_USAGE;
    WCHAR **argv=CommandLineToArgvW(GetCommandLineW(), &argc);
    DWORD index=0;
    RTL_OSVERSIONINFOW version={0}; version.dwOSVersionInfoSize=sizeof(version);
    if (RtlGetVersion(&version)==0) line("windows=%lu.%lu.%lu machine=ARMNT", version.dwMajorVersion, version.dwMinorVersion, version.dwBuildNumber);
    if (argv && argc==3 && !lstrcmpW(argv[1], L"render") && index_arg(argv[2], &index)) result=render(index,CHECK_BOTH);
    else if (argv && argc==3 && !lstrcmpW(argv[1], L"audio") && !lstrcmpW(argv[2], L"list")) result=audio_list();
    else if (argv && argc==4 && !lstrcmpW(argv[1], L"audio") && index_arg(argv[3], &index)) {
        if (!lstrcmpW(argv[2], L"left")) result=render(index,CHECK_LEFT);
        else if (!lstrcmpW(argv[2], L"right")) result=render(index,CHECK_RIGHT);
    }
    else if (argv && argc>=2 && !lstrcmpW(argv[1], L"wlan")) result=wifi(argc-2, argv+2);
    if (result==CHECK_USAGE) line("Usage: AvCheck audio list | audio left|right endpoint-index | render endpoint-index | wlan enum | wlan scan [interface-index] | wlan join SSID BSSID [interface-index]");
    if (argv) LocalFree(argv);
    line("probe.exit=%d", result);
    ExitProcess(output_failed ? CHECK_FAILED : result);
}

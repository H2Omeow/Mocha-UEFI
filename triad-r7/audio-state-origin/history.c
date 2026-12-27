/* Query only a regular boot's existing RAM event log. All event handles are local. */
#define WIN32_LEAN_AND_MEAN
#include <stdint.h>
#include <string.h>
#include "history.h"
#include <winevt.h>

extern void note(const char *, ...);
static const WCHAR log_path[] = L"X:\\Windows\\System32\\winevt\\Logs\\Microsoft-Windows-Audio%4Operational.evtx";
static const WCHAR channel[] = L"Microsoft-Windows-Audio/Operational";
static const WCHAR provider[] = L"Microsoft-Windows-Audio";
static const WCHAR query[] = L"*[System[Provider[@Name='Microsoft-Windows-Audio'] and EventID=65 and Version=0]]";
static const GUID provider_guid = {0xae4bd3be,0xf36f,0x45b6,{0x8d,0x21,0xbd,0xd6,0xfb,0x83,0x28,0x53}};
#define SCAN_LIMIT 128u
#define DISPLAY_LIMIT 16u
#define BUFFER_SIZE 16384u

/* EvtRender packs variants and their pointed-to values into the same buffer. */
static union { EVT_VARIANT v[BUFFER_SIZE / sizeof(EVT_VARIANT)]; BYTE bytes[BUFFER_SIZE]; } buffer;
_Static_assert(sizeof(EVT_VARIANT) == 16, "ARM event variant ABI");

static int in_buffer(const void *p, unsigned size, unsigned used) {
    uintptr_t start = (uintptr_t)buffer.bytes, at = (uintptr_t)p;
    return at >= start && at - start <= used && size <= used - (at - start);
}

static int string_equal(const EVT_VARIANT *v, const WCHAR *s, unsigned used) {
    if (v->Type != EvtVarTypeString || !v->StringVal || ((uintptr_t)v->StringVal & 1)) return -1;
    const WCHAR *text = v->StringVal;
    if (!in_buffer(text, sizeof(*text), used)) return -1;
    unsigned limit = (used - ((uintptr_t)text - (uintptr_t)buffer.bytes)) / sizeof(*text);
    int same = 1;
    for (unsigned i = 0; i < limit; ++i) {
        if (same && text[i] != s[i]) same = 0;
        if (!text[i]) return same;
    }
    return -1;
}

static enum ae_history_result render(EVT_HANDLE context, EVT_HANDLE event, unsigned need, DWORD *used) {
    DWORD count = 0;
    *used = 0;
    if (!EvtRender(context, event, EvtRenderEventValues, BUFFER_SIZE, buffer.bytes, used, &count)) {
        note("EvtRender error=%lu bytes=%lu", GetLastError(), *used);
        return AE_RENDER_FAILED;
    }
    if (count != need || *used < count * sizeof(EVT_VARIANT) || *used > BUFFER_SIZE) return AE_INVALID_RECORD;
    return AE_COMPLETE;
}

static enum ae_history_result record(EVT_HANDLE event, EVT_HANDLE user, EVT_HANDLE system,
                                     const WCHAR *id, struct ae_counts *counts) {
    DWORD used = 0;
    enum ae_history_result status = render(user, event, 4, &used);
    if (status != AE_COMPLETE) return status;
    EVT_VARIANT *v = buffer.v;
    if (v[0].Type != EvtVarTypeString || v[2].Type != EvtVarTypeUInt32 || v[3].Type != EvtVarTypeUInt32)
        return AE_INVALID_RECORD;
    int equal = string_equal(&v[1], id, used);
    if (equal < 0) return AE_INVALID_RECORD;
    if (!equal || v[2].UInt32Val != 0) return AE_COMPLETE;
    DWORD state = v[3].UInt32Val;
    status = render(system, event, EvtSystemPropertyIdEND, &used);
    if (status != AE_COMPLETE) return status;
    const EVT_VARIANT *guid = &v[EvtSystemProviderGuid];
    if (string_equal(&v[EvtSystemChannel], channel, used) != 1 ||
        string_equal(&v[EvtSystemProviderName], provider, used) != 1 || guid->Type != EvtVarTypeGuid ||
        !in_buffer(guid->GuidVal, sizeof(GUID), used) || memcmp(guid->GuidVal, &provider_guid, sizeof(GUID)) ||
        v[EvtSystemEventID].Type != EvtVarTypeUInt16 || v[EvtSystemEventID].UInt16Val != 65 ||
        v[EvtSystemVersion].Type != EvtVarTypeByte || v[EvtSystemVersion].ByteVal != 0 ||
        v[EvtSystemEventRecordId].Type != EvtVarTypeUInt64 || v[EvtSystemTimeCreated].Type != EvtVarTypeFileTime)
        return AE_INVALID_RECORD;
    ULONGLONG number = v[EvtSystemEventRecordId].UInt64Val, time = v[EvtSystemTimeCreated].FileTimeVal;
    ++counts->matched;
    if (counts->shown < DISPLAY_LIMIT) {
        ++counts->shown;
        note("record=0x%08lx%08lx UTC_FILETIME=0x%08lx%08lx NewState=0x%08lx",
             (DWORD)(number >> 32), (DWORD)number, (DWORD)(time >> 32), (DWORD)time, state);
    }
    return AE_COMPLETE;
}

static int eventlog_running(void) {
    SC_HANDLE scm = OpenSCManagerW(NULL, NULL, SC_MANAGER_CONNECT);
    if (!scm) { note("EventLog SCM query error=%lu", GetLastError()); return 0; }
    SC_HANDLE svc = OpenServiceW(scm, L"EventLog", SERVICE_QUERY_STATUS);
    SERVICE_STATUS status = {0};
    int running = 0;
    if (!svc || !QueryServiceStatus(svc, &status)) note("EventLog status query error=%lu", GetLastError());
    else {
        running = status.dwCurrentState == SERVICE_RUNNING;
        if (!running) note("EventLog service state=%lu", status.dwCurrentState);
    }
    if (svc) CloseServiceHandle(svc);
    CloseServiceHandle(scm);
    return running;
}

enum ae_history_result ae_history(const WCHAR *id, struct ae_counts *counts) {
    EVT_HANDLE log = NULL, user = NULL, system = NULL, event = NULL;
    enum ae_history_result status = AE_QUERY_FAILED;
    *counts = (struct ae_counts){0};
    DWORD attributes = GetFileAttributesW(log_path);
    if (attributes == INVALID_FILE_ATTRIBUTES) {
        note("RAM EVTX attributes error=%lu", GetLastError()); return AE_FILE_UNAVAILABLE;
    }
    if (attributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DEVICE)) {
        note("RAM EVTX attributes=0x%08lx", attributes); return AE_FILE_UNAVAILABLE;
    }
    if (!eventlog_running()) return AE_SERVICE_UNAVAILABLE;
    log = EvtQuery(NULL, log_path, query, EvtQueryFilePath | EvtQueryReverseDirection);
    if (!log) { note("EvtQuery RAM EVTX error=%lu", GetLastError()); goto done; }
    user = EvtCreateRenderContext(0, NULL, EvtRenderContextUser);
    if (!user) { note("EvtCreateRenderContext user error=%lu", GetLastError()); goto done; }
    system = EvtCreateRenderContext(0, NULL, EvtRenderContextSystem);
    if (!system) { note("EvtCreateRenderContext system error=%lu", GetLastError()); goto done; }
    for (;;) {
        DWORD got = 0;
        if (!EvtNext(log, 1, &event, 1000, 0, &got)) {
            DWORD error = GetLastError();
            status = error == ERROR_NO_MORE_ITEMS ? AE_COMPLETE : AE_NEXT_FAILED;
            if (status != AE_COMPLETE) note("EvtNext error=%lu", error);
            break;
        }
        if (got != 1 || !event) { status = AE_INVALID_RECORD; break; }
        if (counts->scanned == SCAN_LIMIT) { status = AE_LIMIT; break; }
        ++counts->scanned;
        status = record(event, user, system, id, counts);
        EvtClose(event); event = NULL;
        if (status != AE_COMPLETE) break;
    }
done:
    if (event) EvtClose(event);
    if (system) EvtClose(system);
    if (user) EvtClose(user);
    if (log) EvtClose(log);
    return status;
}

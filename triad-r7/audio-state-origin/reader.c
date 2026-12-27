/* Read existing endpoint-state history for one verified render endpoint in RAM WinPE. */
#define mainCRTStartup ae_unused_owner_entry
#include "../endpoint-owner/win_reader.c"
#undef mainCRTStartup
#include "../audio-presence/presence.h"
#include "history.h"

struct snapshot {
    struct reader reader;
    eo_id id;
    uint32_t public_state;
    ap_result registry;
};

static struct eo_status single_render(void *ctx, uint32_t mask, unsigned *count) {
    struct eo_status s = begin_render(ctx, mask, count);
    if (!s.step && *count != 1) return EO_ERROR("SINGLE_RENDER", "COUNT", *count);
    return s;
}

static void capture_row(void *opaque, const struct eo_row *row) {
    struct snapshot *s = opaque;
    if (row->owner != EO_BOARD || row->topology.status.step || row->state_read.step || !s->reader.ep) {
        note("Render ownership=%s basis=%s", eo_owner_names[row->owner], row->basis);
        if (row->topology.status.step) print_status("topology", row->topology.status);
        if (row->state_read.step) print_status("public state", row->state_read);
        return;
    }
    WCHAR *id = NULL;
    HRESULT hr = IMMDevice_GetId(s->reader.ep, &id);
    if (hr != S_OK || !eo_copy_id(s->id, id)) note("Board render ID unavailable HR=0x%08lx", (DWORD)hr);
    CoTaskMemFree(id);
    if (!s->id[0]) return;
    s->public_state = row->raw_state;
    ap_read_render_state(s->id, &s->registry);
    if (s->registry.status == AP_BAD_ID) { s->id[0] = 0; note("Unexpected local render ID syntax."); }
}

static DWORD snapshot(struct snapshot *s) {
    struct eo_api ops = api;
    struct eo_summary sum;
    WCHAR board[EO_CAP] = {0};
    int guard = board_id(board);
    ops.begin_render = single_render;
    ops.row = capture_row;
    int rc = eo_scan(&ops, &s->reader, guard, board, &sum);
    if (s->reader.list) IMMDeviceCollection_Release(s->reader.list);
    if (s->reader.en) IMMDeviceEnumerator_Release(s->reader.en);
    if (s->reader.co) CoUninitialize();
    if (sum.stop.step) print_status("collection", sum.stop);
    if (rc != EO_SNAPSHOT) return (DWORD)rc;
    return s->id[0] ? EO_SNAPSHOT : EO_REFUSED;
}

static int same_snapshot(const struct snapshot *before, const struct snapshot *after) {
    const ap_result *a = &before->registry, *b = &after->registry;
    return !lstrcmpW(before->id, after->id) && before->public_state == after->public_state &&
           a->status == b->status && a->win32 == b->win32 && a->type == b->type && a->bytes == b->bytes &&
           (a->status != AP_OK || a->raw == b->raw);
}

static DWORD WINAPI collect_history(void *unused) {
    (void)unused;
    struct snapshot before = {0}, after = {0};
    struct ae_counts counts;
    if (!ram_pe()) { note("Expected X: RAM WinPE ARM32 15035."); return EO_REFUSED; }
    DWORD rc = snapshot(&before);
    if (rc != EO_SNAPSHOT) return rc;
    print_id("board_render_id", before.id);
    note("public_GetState=0x%08lx", (DWORD)before.public_state);
    const ap_result *raw = &before.registry;
    if (raw->status == AP_OK) note("registry_DeviceState=0x%08lx", (DWORD)raw->raw);
    else note("registry_DeviceState=%s win32=%lu type=%lu bytes=%lu", ap_status_name(raw->status),
              (DWORD)raw->win32, (DWORD)raw->type, (DWORD)raw->bytes);
    enum ae_history_result result = ae_history(before.id, &counts);
    if (snapshot(&after) != EO_SNAPSHOT || !same_snapshot(&before, &after)) {
        used = 0; clipped = 0;
        note("Board endpoint or state changed or could not be rechecked. History discarded.");
        return EO_REFUSED;
    }
    static const char *const names[] = {"SCANNED", "QUERY_FAILED", "RENDER_FAILED", "NEXT_FAILED",
        "INVALID_RECORD", "SCAN_LIMIT", "FILE_UNAVAILABLE", "EVENTLOG_UNAVAILABLE"};
    note("event65=%s scanned=%u matched=%u shown=%u (newest first)",
         names[result], counts.scanned, counts.matched, counts.shown);
    return result == AE_COMPLETE && !clipped ? EO_SNAPSHOT : EO_INCOMPLETE;
}

void mainCRTStartup(void) {
    DWORD rc = EO_INCOMPLETE;
    const char *body = "Worker unavailable; no history.\r\n";
    HANDLE worker = CreateThread(NULL, 0, collect_history, NULL, 0, NULL);
    if (worker) {
        DWORD wait = WaitForSingleObject(worker, 20000);
        if (wait == WAIT_OBJECT_0 && GetExitCodeThread(worker, &rc)) body = report;
        else if (wait == WAIT_TIMEOUT) { rc = EO_TIMEOUT; body = "20 s timeout; history discarded.\r\n"; }
        CloseHandle(worker);
    }
    if (!emit(body) && rc == EO_SNAPSHOT) rc = EO_INCOMPLETE;
    const char *line = rc == EO_SNAPSHOT ? "AUSTATE SNAPSHOT_ONLY rc=20\r\n" :
        rc == EO_REFUSED ? "AUSTATE REFUSED rc=22\r\n" : rc == EO_TIMEOUT ? "AUSTATE TIMEOUT rc=23\r\n" :
        "AUSTATE INCOMPLETE rc=21\r\n";
    if (!emit(line) && rc == EO_SNAPSHOT) rc = EO_INCOMPLETE;
    TerminateProcess(GetCurrentProcess(), rc); ExitProcess(rc);
}

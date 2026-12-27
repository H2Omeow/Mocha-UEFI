/* Host only: real refresh_audio_services(), scripted local SCM and virtual time. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

typedef uint32_t DWORD;
typedef int BOOL;
typedef void *HANDLE;
typedef const wchar_t *LPCWSTR;
#define API static
#define __stdcall
static BOOL safe_pe(void);
static void both(const char *), status(const char *, const char *, DWORD);
static DWORD GetLastError(void);
#include "scm.h"

#define CHECK(e) do { if (!(e)) { fprintf(stderr, "line %d: %s (actions %s)\n%s", __LINE__, #e, g.trace, g.log); exit(1); } } while (0)
enum { AUD = 0, EP = 1, MGR = 2 };
typedef struct {
    DWORD error, pending, final, latency;
    unsigned pending_reads;
} Rule;
static struct {
    int token[3], opened[3], closed[3], fail_open, fail_close, foreign;
    DWORD state[2], controls[2], next_state[2], win32, clock;
    unsigned remaining[2], queries[2], guard_calls, guard_deny, sleeps, actions;
    int guard_armed, guard_stays_denied, fault_service, fault_query, freeze_clock;
    DWORD fault_state;  /* Zero means a query API failure. */
    Rule step[8];       /* One-based, in dispatch order (including denied requests). */
    char trace[9], log[8192];
} g;
static unsigned cases;
static void reset(void) {
    memset(&g, 0, sizeof g);
    g.foreign = g.fail_open = g.fail_close = g.fault_service = -1;
    g.state[AUD] = g.state[EP] = AR_RUNNING;
    g.controls[AUD] = g.controls[EP] = AR_ACCEPT_STOP;
}
static void both(const char *text) {
    CHECK(strlen(text) + strlen(g.log) < sizeof g.log);
    strcat(g.log, text); g.win32 = 9999;  /* I/O is allowed to clobber GetLastError. */
}
static void status(const char *tag, const char *field, DWORD n) {
    char line[160]; int len = snprintf(line, sizeof line, "%s: %s=%u\r\n", tag, field, (unsigned)n);
    CHECK(len > 0 && (unsigned)len < sizeof line); both(line);
}
static BOOL safe_pe(void) {
    ++g.guard_calls;
    return (g.guard_armed = !(g.guard_calls == g.guard_deny ||
                              (g.guard_stays_denied && g.guard_calls > g.guard_deny)));
}
static DWORD GetLastError(void) { return g.win32; }
static DWORD GetTickCount(void) { return g.clock; }
static void Sleep(DWORD ms) {
    CHECK(ms > 0 && ms <= AR_POLL_MS && ++g.sleeps <= 800);
    if (!g.freeze_clock) g.clock += ms;
}
static int id(HANDLE h) {
    for (int i = 0; i < 3; ++i) if (h == &g.token[i]) { CHECK(g.opened[i] && !g.closed[i]); return i; }
    CHECK(0); return -1;
}
static HANDLE handle(int i) {
    CHECK(!g.opened[i]); g.guard_armed = 0;
    if (i == g.fail_open) { g.win32 = 5; return NULL; }
    g.opened[i] = 1; return &g.token[i];
}
static HANDLE OpenSCManagerW(LPCWSTR machine, LPCWSTR db, DWORD rights) {
    CHECK(!machine && !db && rights == 1 && g.guard_armed); return handle(MGR);
}
static HANDLE OpenServiceW(HANDLE mgr, LPCWSTR name, DWORD rights) {
    CHECK(id(mgr) == MGR && rights == 0x34);
    if (!wcscmp(name, L"Audiosrv")) return handle(AUD);
    CHECK(!wcscmp(name, L"AudioEndpointBuilder")); return handle(EP);
}
static BOOL CloseServiceHandle(HANDLE h) {
    int i = id(h); ++g.closed[i];
    if (i == g.fail_close) { g.win32 = 6; return 0; }
    return 1;
}
static BOOL QueryServiceStatus(HANDLE h, ArScmStatus *st) {
    int i = id(h); CHECK(i != MGR && st); g.guard_armed = 0;
    if (++g.queries[i] == (unsigned)g.fault_query && i == g.fault_service) {
        if (!g.fault_state) { g.win32 = 5; return 0; }
        g.state[i] = g.fault_state;
    }
    *st = (ArScmStatus){.state = g.state[i], .controls = g.controls[i]};
    if (g.remaining[i] && !--g.remaining[i]) g.state[i] = g.next_state[i];
    return 1;
}
static BOOL command(int i, int start) {
    CHECK(i != MGR && g.guard_armed && g.opened[AUD] && g.opened[EP]); g.guard_armed = 0;
    CHECK(++g.actions < sizeof(g.step)/sizeof(g.step[0]));
    g.trace[g.actions-1] = start ? "AB"[i] : "ab"[i];
    Rule r = g.step[g.actions]; g.clock += r.latency;
    /* SCM rejects dependents without stopping them. EndpointBuilder is also
     * the dependency of Audiosrv. Each request must address a fixed handle. */
    if (!start && (g.foreign == i || (i == EP && g.state[AUD] != AR_STOPPED))) r.error = 1051;
    if (start && i == AUD && g.state[EP] != AR_RUNNING) r.error = 1068;
    if (!r.error || r.final) {
        g.remaining[i] = r.pending_reads;
        g.next_state[i] = r.final ? r.final : (start ? AR_RUNNING : AR_STOPPED);
        g.state[i] = r.pending_reads ? (r.pending ? r.pending : (start ? AR_START_PENDING : AR_STOP_PENDING)) : g.next_state[i];
    }
    if (r.error) { g.win32 = r.error; return 0; }
    return 1;
}
static BOOL ControlService(HANDLE h, DWORD code, ArScmStatus *out) {
    CHECK(code == 1 && out); *out = (ArScmStatus){0}; return command(id(h), 0);
}
static BOOL StartServiceW(HANDLE h, DWORD count, LPCWSTR *args) {
    CHECK(!count && !args); return command(id(h), 1);
}
static void run(int result, const char *actions, const char *note) {
    CHECK(refresh_audio_services() == result && !strcmp(g.trace, actions));
    for (int i = 0; i < 3; ++i) CHECK(g.closed[i] == g.opened[i]);
    CHECK(strstr(g.log, note));
    CHECK((strstr(g.log, "ordered stops and starts verified") != NULL) == result);
    ++cases;
}
static void restored(void) { CHECK(g.state[AUD] == AR_RUNNING && g.state[EP] == AR_RUNNING); }
static void fault(int service, int query, DWORD state) {
    g.fault_service = service; g.fault_query = query; g.fault_state = state;
}
int main(void) {
    reset(); run(1, "abBA", "SCM final Audiosrv: state=4"); restored(); CHECK(g.guard_calls == 5);
    reset(); g.clock = UINT32_MAX - 150;
    for (int i = 1; i <= 4; ++i) g.step[i].pending_reads = 2;
    run(1, "abBA", "SCM start AudioEndpointBuilder: state=2"); restored(); CHECK(g.sleeps == 8);
    reset(); g.step[1] = (Rule){.pending = AR_RUNNING, .pending_reads = 2};
    run(1, "abBA", "SCM stop Audiosrv: state=1");
    for (int i = AUD; i <= EP; ++i) {
        for (DWORD st = 1; st <= 7; ++st) if (st != AR_RUNNING) {
            reset(); g.state[i] = st; run(0, "", "required_state=4");
        }
        reset(); g.controls[i] = 0; run(0, "", "stop_not_accepted_controls=0");
        reset(); fault(i, 1, 0); run(0, "", "QueryServiceStatus_win32=5");
        reset(); fault(i, 2, AR_STOP_PENDING); run(0, "", "SCM before first stop");
    }
    for (int i = 0; i < 3; ++i) { reset(); g.fail_open = i; run(0, "", "_win32=5"); }
    reset(); g.guard_deny = 1; run(0, "", "safe_pe failed"); CHECK(!g.opened[MGR]);
    reset(); g.guard_deny = 2; run(0, "", "SCM stop Audiosrv: safe_pe_refused=1");
    reset(); g.guard_deny = 3; run(0, "aA", "SCM stop AudioEndpointBuilder: safe_pe_refused=1"); restored();
    reset(); g.guard_deny = 3; g.guard_stays_denied = 1; run(0, "a", "SCM ROLLBACK INCOMPLETE");
    CHECK(strstr(g.log, "SCM ROLLBACK start Audiosrv: safe_pe_refused=1"));

    reset(); g.foreign = AUD; run(0, "a", "SCM stop Audiosrv: ControlService_STOP_win32=1051"); restored();
    reset(); g.foreign = EP; run(0, "abA", "active dependent"); restored();
    reset(); g.step[1] = (Rule){.error = 1053, .final = AR_STOPPED, .pending_reads = 2};
    run(0, "aA", "SCM stop Audiosrv: ControlService_STOP_win32=1053"); restored();
    reset(); g.step[1] = (Rule){.error = 1053, .pending = AR_RUNNING, .final = AR_STOPPED, .pending_reads = 3};
    run(0, "aA", "SCM ROLLBACK inspect Audiosrv: state=1"); restored(); CHECK(g.sleeps == 3);
    reset(); g.step[1].error = 1053; run(0, "a", "SCM ROLLBACK inspect Audiosrv: late_STOP_not_excluded=1");
    reset(); g.step[1] = (Rule){.pending_reads = 1, .final = AR_RUNNING};
    run(0, "a", "SCM stop Audiosrv: unexpected_state=4");
    reset(); g.step[3].pending_reads = AR_WAIT_MS/AR_POLL_MS + 3;
    run(0, "abBA", "SCM start AudioEndpointBuilder: timeout_ms=10000"); restored();
    reset(); g.guard_deny = 4; run(0, "abBA", "SCM start AudioEndpointBuilder: safe_pe_refused=1"); restored();
    reset(); g.guard_deny = 5; run(0, "abBA", "SCM start Audiosrv: safe_pe_refused=1"); restored();
    reset(); fault(AUD, 3, 0); run(0, "aA", "SCM stop Audiosrv: QueryServiceStatus_win32=5"); restored();
    reset(); g.step[3].error = 5; run(0, "abBBA", "SCM start AudioEndpointBuilder: StartServiceW_win32=5"); restored();
    reset(); g.step[3].final = AR_STOPPED; run(0, "abBBA", "unexpected_state=1"); restored();
    reset(); g.step[4].error = 5; run(0, "abBAA", "SCM start Audiosrv: StartServiceW_win32=5"); restored();
    reset(); g.step[3].error = 5; g.step[4].error = 5; run(0, "abBBA", "SCM ROLLBACK INCOMPLETE");
    CHECK(strstr(g.log, "SCM ROLLBACK start AudioEndpointBuilder: StartServiceW_win32=5"));
    CHECK(strstr(g.log, "SCM ROLLBACK start Audiosrv: StartServiceW_win32=1068"));
    reset(); g.step[1].pending_reads = AR_WAIT_MS/AR_POLL_MS + 3;
    run(0, "aA", "SCM stop Audiosrv: timeout_ms=10000"); restored();
    reset(); g.step[1].pending_reads = 1000; run(0, "a", "SCM ROLLBACK INCOMPLETE");
    CHECK(g.sleeps == 2*(AR_WAIT_MS/AR_POLL_MS));
    reset(); g.step[1].pending_reads = 1000; g.freeze_clock = 1;
    run(0, "a", "SCM ROLLBACK INCOMPLETE"); CHECK(g.sleeps == 2*(AR_WAIT_MS/AR_POLL_MS));
    reset(); g.step[1].latency = AR_WAIT_MS + 1; run(0, "aA", "timeout_ms=10001"); restored();
    reset(); fault(EP, 8, AR_STOPPED); run(0, "abBAB", "SCM final AudioEndpointBuilder: required_state=4"); restored();
    reset(); g.fail_close = EP; run(0, "abBA", "SCM cleanup AudioEndpointBuilder: CloseServiceHandle_win32=6"); restored();
    printf("PASS: %u SCM host scenarios (a/b=STOP Audiosrv/Builder; B/A=START Builder/Audiosrv)\n", cases);
    return 0;
}

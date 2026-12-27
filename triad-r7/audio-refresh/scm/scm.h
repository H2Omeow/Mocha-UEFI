#ifndef MOCHA_AUDIO_REFRESH_SCM_H
#define MOCHA_AUDIO_REFRESH_SCM_H

/* Include after desktop/win32.h, safe_pe(), both() and status(). Freestanding:
 * the only additional ABI record is the public seven-DWORD SERVICE_STATUS. */
typedef struct {
    DWORD type, state, controls, win32_exit, service_exit, checkpoint, wait_hint;
} ArScmStatus;
_Static_assert(sizeof(ArScmStatus) == 28, "SERVICE_STATUS ABI");
API HANDLE __stdcall OpenSCManagerW(LPCWSTR, LPCWSTR, DWORD);
API HANDLE __stdcall OpenServiceW(HANDLE, LPCWSTR, DWORD);
API BOOL __stdcall QueryServiceStatus(HANDLE, ArScmStatus *);
API BOOL __stdcall ControlService(HANDLE, DWORD, ArScmStatus *);
API BOOL __stdcall StartServiceW(HANDLE, DWORD, LPCWSTR *);
API BOOL __stdcall CloseServiceHandle(HANDLE);
API DWORD __stdcall GetTickCount(void);
API void __stdcall Sleep(DWORD);

enum {
    AR_CONNECT = 0x01, AR_SERVICE_RIGHTS = 0x04 | 0x10 | 0x20, /* query, start, stop */
    AR_CONTROL_STOP = 1, AR_ACCEPT_STOP = 1, AR_HAS_DEPENDENTS = 1051,
    AR_STABLE = 0, AR_STOPPED = 1, AR_START_PENDING = 2, AR_STOP_PENDING = 3, AR_RUNNING = 4,
    AR_DRAIN_STOP = 8, /* rollback wait mode, not a native service state */
    AR_POLL_MS = 100, AR_WAIT_MS = 10000
};
typedef struct { HANDLE h; const char *name; int stop_in_doubt; } ArScmService;

static void ar_value(const ArScmService *s, const char *phase, const char *field, DWORD n) {
    both("SCM "); both(phase); both(" "); status(s->name, field, n);
}
static int ar_read(const ArScmService *s, const char *phase, ArScmStatus *st) {
    if (QueryServiceStatus(s->h, st)) return 1;
    ar_value(s, phase, "QueryServiceStatus_win32", GetLastError());
    return 0;
}
static void ar_observed(const ArScmService *s, const char *phase, const ArScmStatus *st) {
    ar_value(s, phase, "state", st->state);
    if (st->state == AR_STOPPED && st->win32_exit) {
        ar_value(s, phase, "service_win32_exit", st->win32_exit);
        if (st->win32_exit == 1066) ar_value(s, phase, "service_specific_exit", st->service_exit);
    }
}
static int ar_expect(const ArScmService *s, const char *phase, DWORD state, int must_accept_stop) {
    ArScmStatus st;
    if (!ar_read(s, phase, &st)) return 0;
    ar_observed(s, phase, &st);
    if (st.state != state) { ar_value(s, phase, "required_state", state); return 0; }
    if (must_accept_stop && state == AR_RUNNING && !(st.controls & AR_ACCEPT_STOP)) {
        ar_value(s, phase, "stop_not_accepted_controls", st.controls); return 0;
    }
    return 1;
}
/* The final pair is read in startup order. Always report each query independently. */
static int ar_pair(const ArScmService *ep, const ArScmService *aud, const char *phase,
                   DWORD ep_state, DWORD aud_state, int must_accept_stop) {
    int b = ar_expect(ep, phase, ep_state, must_accept_stop);
    int a = ar_expect(aud, phase, aud_state, must_accept_stop);
    return b && a;
}

/* Return a freshly observed stable state, or 0. Only a stop can still be
 * RUNNING just after dispatch. In recovery, either pending direction may settle.
 * Deadlines include synchronous SCM calls, but cannot preempt a blocked call. */
static DWORD ar_wait(const ArScmService *s, const char *phase, DWORD goal, DWORD since) {
    DWORD last = (DWORD)-1;
    for (unsigned i = 0; i <= AR_WAIT_MS / AR_POLL_MS; ++i) {
        ArScmStatus st;
        if (!ar_read(s, phase, &st)) return 0;
        if (st.state != last) ar_observed(s, phase, &st);
        /* A failed STOP may have been delivered. A still-RUNNING first reply
         * is not proof of recovery. Give the late STOP one window to surface. */
        if ((goal == AR_STABLE || goal == AR_DRAIN_STOP) && st.state == AR_STOPPED) return AR_STOPPED;
        if (goal == AR_STABLE && st.state == AR_RUNNING) return AR_RUNNING;
        DWORD elapsed = GetTickCount() - since; /* DWORD subtraction also works over tick wrap. */
        if (elapsed >= AR_WAIT_MS || i == AR_WAIT_MS / AR_POLL_MS) {
            if (elapsed >= AR_WAIT_MS) ar_value(s, phase, "timeout_ms", elapsed);
            else ar_value(s, phase, "poll_limit", i);
            if (goal == AR_DRAIN_STOP && st.state == AR_RUNNING) ar_value(s, phase, "late_STOP_not_excluded", 1);
            return 0;
        }
        if ((goal == AR_RUNNING || goal == AR_STOPPED) && st.state == goal) return st.state;
        int wait_more;
        if (goal == AR_STOPPED)
            wait_more = st.state == AR_STOP_PENDING || (st.state == AR_RUNNING && last != AR_STOP_PENDING);
        else if (goal == AR_RUNNING)
            wait_more = st.state == AR_START_PENDING;
        else
            wait_more = st.state == AR_START_PENDING || st.state == AR_STOP_PENDING ||
                        (goal == AR_DRAIN_STOP && st.state == AR_RUNNING);
        if (!wait_more) {
            ar_value(s, phase, "unexpected_state", st.state); return 0;
        }
        last = st.state;
        DWORD left = AR_WAIT_MS - elapsed;
        Sleep(left < AR_POLL_MS ? left : AR_POLL_MS);
    }
    return 0;
}
/* One request only. A failed synchronous call is not proof that the service
 * never saw the control; mark dispatch before the call, even on its error path. */
static int ar_change(ArScmService *s, const char *phase, DWORD goal, int *dispatched) {
    ArScmStatus reply;
    DWORD since = GetTickCount();
    if (!safe_pe()) { ar_value(s, phase, "safe_pe_refused", 1); return 0; }
    *dispatched = 1;
    BOOL ok = goal == AR_STOPPED ? ControlService(s->h, AR_CONTROL_STOP, &reply)
                                 : StartServiceW(s->h, 0, NULL);
    if (!ok) {
        DWORD e = GetLastError();
        if (goal == AR_STOPPED && e != AR_HAS_DEPENDENTS && e != 5 /* access denied */) s->stop_in_doubt = 1;
        ar_value(s, phase, goal == AR_STOPPED ? "ControlService_STOP_win32" : "StartServiceW_win32", e);
        if (goal == AR_STOPPED && e == AR_HAS_DEPENDENTS)
            both("SCM: active dependent; no dependent stop and no STOP retry.\r\n");
        return 0;
    }
    ar_value(s, phase, goal == AR_STOPPED ? "STOP_accepted" : "START_accepted", 1);
    int verified = ar_wait(s, phase, goal, since) == goal;
    if (goal == AR_STOPPED && !verified) s->stop_in_doubt = 1;
    return verified;
}
static int ar_restore(ArScmService *s, int *dispatched) {
    DWORD state = ar_wait(s, "ROLLBACK inspect", s->stop_in_doubt ? AR_DRAIN_STOP : AR_STABLE, GetTickCount());
    if (state != AR_STOPPED) return state == AR_RUNNING;
    return ar_change(s, "ROLLBACK start", AR_RUNNING, dispatched);
}
static int ar_close(const ArScmService *s) {
    if (!s->h || CloseServiceHandle(s->h)) return 1;
    ar_value(s, "cleanup", "CloseServiceHandle_win32", GetLastError()); return 0;
}

/* Caller owns consent, the once-per-boot latch and the surrounding evidence.
 * No input service names, dependency enumeration/cascading stop, or SCM writes
 * other than the explicit stop/start requests on these two local handles. */
static int refresh_audio_services(void) {
    ArScmService mgr = {NULL, "SCManager", 0}, aud = {NULL, "Audiosrv", 0}, ep = {NULL, "AudioEndpointBuilder", 0};
    int success = 0, dispatched = 0;
    if (!safe_pe()) { both("SCM REFUSED: safe_pe failed before opening SCM.\r\n"); return 0; }
    mgr.h = OpenSCManagerW(NULL, NULL, AR_CONNECT);
    if (!mgr.h) { ar_value(&mgr, "open", "OpenSCManagerW_win32", GetLastError()); goto out; }
    aud.h = OpenServiceW(mgr.h, L"Audiosrv", AR_SERVICE_RIGHTS);
    if (!aud.h) { ar_value(&aud, "open", "OpenServiceW_win32", GetLastError()); goto out; }
    ep.h = OpenServiceW(mgr.h, L"AudioEndpointBuilder", AR_SERVICE_RIGHTS);
    if (!ep.h) { ar_value(&ep, "open", "OpenServiceW_win32", GetLastError()); goto out; }

    if (!ar_pair(&ep, &aud, "initial", AR_RUNNING, AR_RUNNING, 1) ||
        !ar_pair(&ep, &aud, "before first stop", AR_RUNNING, AR_RUNNING, 1) ||
        !ar_change(&aud, "stop", AR_STOPPED, &dispatched) ||
        !ar_pair(&ep, &aud, "before second stop", AR_RUNNING, AR_STOPPED, 1) ||
        !ar_change(&ep, "stop", AR_STOPPED, &dispatched) ||
        !ar_pair(&ep, &aud, "before first start", AR_STOPPED, AR_STOPPED, 0) ||
        !ar_change(&ep, "start", AR_RUNNING, &dispatched) ||
        !ar_pair(&ep, &aud, "before second start", AR_RUNNING, AR_STOPPED, 0) ||
        !ar_change(&aud, "start", AR_RUNNING, &dispatched) ||
        !ar_pair(&ep, &aud, "final", AR_RUNNING, AR_RUNNING, 0)) {
        if (dispatched) {
            both("SCM REFRESH FAILED: attempting to restore both originally RUNNING services.\r\n");
            int b = ar_restore(&ep, &dispatched);
            int a = ar_restore(&aud, &dispatched); /* Do not skip the second service on error. */
            if (!ar_pair(&ep, &aud, "ROLLBACK final", AR_RUNNING, AR_RUNNING, 0))
                both("SCM ROLLBACK INCOMPLETE: both services could not be verified RUNNING.\r\n");
            else if (!a || !b)
                both("SCM ROLLBACK: recovery reported an error; final queries observed both RUNNING.\r\n");
            else
                both("SCM ROLLBACK: final queries observed both RUNNING; refresh still failed.\r\n");
        }
        goto out;
    }
    success = 1;
out:
    if (!dispatched) both("SCM REFUSED: no service control or start was sent.\r\n");
    if (!ar_close(&ep)) success = 0;
    if (!ar_close(&aud)) success = 0;
    if (!ar_close(&mgr)) success = 0;
    if (success) both("SCM REFRESH: ordered stops and starts verified; both services observed RUNNING.\r\n");
    return success;
}
#endif

/* Link the real Windows entry point and inject responses at its documented API boundary. */
#include "../win_input.h"
#include <assert.h>
#include <stdio.h>
#include "../session.c"

typedef struct { DWORD ms, sequence, error; BYTE source, flags; WORD x, y; } Step;
typedef struct { UINT flags; LONG x, y; } Seen;
typedef struct {
    LPCWSTR command;
    const Step *steps;
    unsigned count, next, reads, init_calls, sleeps, grants, restores, closes, accepted_downs;
    unsigned downs_before_error, cancel_calls;
    DWORD error, init_error, down_error, update_error, grant_error, immediate_retries, last_interval;
    BOOL no_touch_exports, live_touch, had_update, left_held, destroyed, no_advapi;
    BOOL mouse_blocked, release_once_fails, expire_on_timeout;
    UINT exited;
    WNDPROC wndproc;
    Seen touch[32], mouse[32];
    unsigned ntouch, nmouse, nlog;
    char logs[80][100];
    DWORD retry_flags;
    POINT retry_point;
} Mock;
static Mock m;
static int has_prefix(const char *s, const char *prefix) {
    while (*prefix && *s == *prefix) { ++s; ++prefix; }
    return *prefix == 0;
}
static unsigned logged(const char *prefix) {
    unsigned count = 0;
    for (unsigned i = 0; i < m.nlog; ++i) count += has_prefix(m.logs[i], prefix);
    return count;
}
static int eq_ascii(const char *a, const char *b) {
    while (*a && *a == *b) { ++a; ++b; }
    return *a == *b;
}
BOOL wequal(LPCWSTR a, LPCWSTR b) {
    while (*a && *a == *b) { ++a; ++b; }
    return *a == *b;
}

void SetLastError(DWORD e) { m.error=e; }
DWORD GetLastError(void) { return m.error; }
void Sleep(DWORD ticks) { assert(ticks == 1 || ticks == MT_POLL_MS); ++m.sleeps; }
LPWSTR GetCommandLineW(void) { return (LPWSTR)m.command; }
HANDLE CreateMutexW(LPVOID sa, BOOL owner, LPCWSTR name) {
    assert(!sa && !owner && wequal(name,L"Local\\MochaTouchSession-v1")); return (HANDLE)1;
}
void ExitProcess(UINT result) { m.exited=result; }
DWORD GetTempPathW(DWORD length, LPWSTR path) {
    LPCWSTR t=L"X:\\Temp\\";
    unsigned i=0;
    while (t[i]) { assert(i + 1 < length); path[i]=t[i]; ++i; }
    path[i]=0;
    return i;
}
BOOL wappend(LPWSTR p, UINT cap, LPCWSTR tail) {
    UINT i=0;
    while (i < cap && p[i]) ++i;
    while (i+1 < cap && *tail) p[i++]=*tail++;
    if (i >= cap || *tail) return FALSE;
    p[i]=0;
    return TRUE;
}
HANDLE CreateFileW(LPCWSTR p, DWORD access, DWORD sharing, LPVOID security, DWORD mode, DWORD attr, HANDLE template) {
    assert(wequal(p,L"X:\\Temp\\mocha-touch.log") && access==GENERIC_WRITE && sharing==FILE_SHARE_READ);
    assert(!security && mode==CREATE_ALWAYS && attr==FILE_ATTRIBUTE_NORMAL && !template);
    return (HANDLE)2;
}
BOOL WriteFile(HANDLE file, LPCVOID bytes, DWORD size, DWORD *written, LPVOID over) {
    assert(file==(HANDLE)2 && bytes && !over && size < 100); *written=size; return TRUE;
}
void OutputDebugStringA(LPCSTR value) {
    assert(m.nlog < 80);
    unsigned i=0;
    for (;value[i];++i) { assert(i+1 < 100); m.logs[m.nlog][i] = value[i]; }
    m.logs[m.nlog++][i]=0;
}
BOOL CloseHandle(HANDLE handle) { assert(handle); ++m.closes; return TRUE; }
HANDLE GetCurrentProcess(void) { return (HANDLE)3; }
HMODULE LoadLibraryExW(LPCWSTR name, HANDLE file, DWORD flags) {
    assert(!file && flags==0x800 && wequal(name,L"advapi32.dll"));
    if (m.no_advapi) { SetLastError(126); return NULL; }
    return (HMODULE)4;
}
BOOL FreeLibrary(HMODULE mod) { assert(mod==(HMODULE)4); return TRUE; }
HMODULE GetModuleHandleW(LPCWSTR name) {
    if (!name) return (HMODULE)6;
    assert(wequal(name,L"user32.dll")); return (HMODULE)5;
}
static BOOL open_token(HANDLE process, DWORD access, HANDLE *token) {
    assert(process==(HANDLE)3 && access==0x28); *token=(HANDLE)7; return TRUE;
}
static BOOL lookup_privilege(LPCWSTR system, LPCWSTR name, Luid *luid) {
    assert(!system && wequal(name, L"SeSystemEnvironmentPrivilege")); luid->low=123; luid->high=456; return TRUE;
}
static BOOL adjust_privilege(HANDLE token, BOOL disable, Privileges *request, DWORD bytes,
                             Privileges *previous, DWORD *returned) {
    assert(token==(HANDLE)7 && !disable && request->count==1 && request->luid.low==123 && request->luid.high==456);
    if (previous) {
        assert(request->attributes==2 && bytes==sizeof(*previous) && returned);
        ++m.grants;
        if (m.grant_error) { SetLastError(m.grant_error); return TRUE; }
        *previous=*request; previous->attributes=0;
        *returned=sizeof(*previous); return TRUE;
    }
    assert(!bytes && !returned && request->attributes==0); ++m.restores; return TRUE;
}
static BOOL set_dpi_context(HANDLE h) { assert(h==(HANDLE)(intptr_t)-4); return TRUE; }
static BOOL initialize(UINT count, DWORD feedback) {
    assert(count==1 && feedback==1); ++m.init_calls;
    if (m.init_error) { SetLastError(m.init_error); return FALSE; }
    return TRUE;
}
static BOOL inject(UINT count, const MtPointerTouchInfo *touch) {
    const MtPointerInfo *p=&touch->pointerInfo;
    assert(count==1 && p->pointerId==0 && p->pointerType==MT_PT_TOUCH);
    assert(!touch->touchFlags && touch->touchMask==7 && !p->hwndTarget && !p->dwTime && !p->performanceCount);
    assert(touch->rcContact.left<=p->ptPixelLocation.x && p->ptPixelLocation.x<touch->rcContact.right);
    assert(touch->rcContact.top<=p->ptPixelLocation.y && p->ptPixelLocation.y<touch->rcContact.bottom);
    assert(touch->rcContact.left>=-1920 && touch->rcContact.right<=1520);
    assert(touch->rcContact.top>=-280 && touch->rcContact.bottom<=1160);
    assert(touch->orientation==90 && touch->pressure==512);
    UINT f=p->pointerFlags;
    if (m.immediate_retries) {
        if (m.retry_flags) assert(f==m.retry_flags && p->ptPixelLocation.x==m.retry_point.x && p->ptPixelLocation.y==m.retry_point.y);
        m.retry_flags=f; m.retry_point=p->ptPixelLocation; --m.immediate_retries;
        SetLastError(MT_ERROR_NOT_READY); return FALSE;
    }
    if (m.retry_flags) {
        assert(f==m.retry_flags && p->ptPixelLocation.x==m.retry_point.x && p->ptPixelLocation.y==m.retry_point.y);
        m.retry_flags=0;
    }
    if (f==(MT_INRANGE|MT_INCONTACT|MT_FLAG_DOWN)) {
        if (m.down_error && m.accepted_downs >= m.downs_before_error) {
            SetLastError(m.down_error);
            return FALSE;
        }
        ++m.accepted_downs;
        assert(!m.live_touch); m.live_touch=TRUE; m.had_update=FALSE;
    } else if (f==(MT_INRANGE|MT_INCONTACT|MT_FLAG_UPDATE)) {
        if (m.update_error) {
            if (m.expire_on_timeout && m.update_error == MT_ERROR_TIMEOUT) m.live_touch=FALSE;
            SetLastError(m.update_error); m.update_error=0; return FALSE;
        }
        assert(m.live_touch); m.had_update=TRUE;
    } else {
        assert(f==MT_FLAG_UP || f==(MT_FLAG_UP|MT_CANCELED));
        if (f & MT_CANCELED) {
            ++m.cancel_calls;
            if (!m.live_touch) { SetLastError(MT_ERROR_INVALID_PARAMETER); return FALSE; }
        }
        assert(m.live_touch && (m.had_update || (f & MT_CANCELED)) && m.ntouch);
        Seen previous=m.touch[m.ntouch-1];
        assert(previous.x==p->ptPixelLocation.x && previous.y==p->ptPixelLocation.y);
        if (m.release_once_fails) { m.release_once_fails=FALSE; SetLastError(5); return FALSE; }
        m.live_touch=FALSE;
    }
    assert(m.ntouch < 32); m.touch[m.ntouch++]=(Seen){f,p->ptPixelLocation.x,p->ptPixelLocation.y};
    return TRUE;
}
UINT SendInput(UINT count, INPUT *input, INT bytes) {
    assert(count==1 && bytes==sizeof(*input) && input->type==0 && !input->u.mouse.data && !input->u.mouse.time);
    UINT f=input->u.mouse.flags;
    if (m.mouse_blocked) { SetLastError(5); return 0; }
    if (f & MT_LEFT_DOWN) { assert(!m.left_held); m.left_held=TRUE; }
    if (f & MT_LEFT_UP) { assert(m.left_held); m.left_held=FALSE; }
    if (f != MT_LEFT_UP) assert((f & (MT_MOUSE_MOVE|MT_MOUSE_ABSOLUTE|MT_VIRTUAL_DESK))==(MT_MOUSE_MOVE|MT_MOUSE_ABSOLUTE|MT_VIRTUAL_DESK));
    assert(m.nmouse < 32); m.mouse[m.nmouse++]=(Seen){f,input->u.mouse.dx,input->u.mouse.dy};
    return 1;
}
FARPROC GetProcAddress(HMODULE mod, LPCSTR name) {
    if (mod==(HMODULE)4) {
        if (eq_ascii(name,"OpenProcessToken")) return (FARPROC)open_token;
        if (eq_ascii(name,"LookupPrivilegeValueW")) return (FARPROC)lookup_privilege;
        if (eq_ascii(name,"AdjustTokenPrivileges")) return (FARPROC)adjust_privilege;
    } else {
        assert(mod==(HMODULE)5);
        if (eq_ascii(name,"SetProcessDpiAwarenessContext")) return (FARPROC)set_dpi_context;
        if (eq_ascii(name,"SetThreadDpiAwarenessContext")) return NULL;
        if (eq_ascii(name,"InitializeTouchInjection")) return m.no_touch_exports ? NULL : (FARPROC)initialize;
        if (eq_ascii(name,"InjectTouchInput")) return m.no_touch_exports ? NULL : (FARPROC)inject;
    }
    assert(!"unexpected dynamic API"); return NULL;
}
WORD RegisterClassW(const WNDCLASSW *wc) { m.wndproc=wc->lpfnWndProc; assert(wc->hInstance==(HANDLE)6); return 1; }
HWND CreateWindowExW(DWORD ex, LPCWSTR cls, LPCWSTR name, DWORD style, INT x, INT y, INT w, INT h,
                     HWND parent, HMENU menu, HINSTANCE instance, LPVOID param) {
    assert(ex==(WS_EX_TOOLWINDOW|WS_EX_NOACTIVATE) && cls && name && style==WS_POPUP);
    assert(!x && !y && !w && !h && !parent && !menu && instance==(HINSTANCE)6 && !param);
    return (HWND)8;
}
UINT_PTR SetTimer(HWND hwnd,UINT_PTR id,UINT interval,LPVOID callback) {
    assert(hwnd==(HWND)8 && id==1 && !callback);
    assert(interval==MT_POLL_MS || interval==MT_IDLE_MS); m.last_interval=interval; return 1;
}
BOOL KillTimer(HWND hwnd,UINT_PTR id) { assert(hwnd==(HWND)8 && id==1); return TRUE; }
void PostQuitMessage(INT code) { assert(!code); }
BOOL IsWindow(HWND hwnd) { return hwnd==(HWND)8 && !m.destroyed; }
BOOL DestroyWindow(HWND hwnd) { assert(hwnd==(HWND)8); m.destroyed=TRUE; m.wndproc(hwnd,WM_DESTROY,0,0); return TRUE; }
LRESULT DefWindowProcW(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) { (void)hwnd; (void)msg; (void)wp; (void)lp; return 0; }
BOOL GetMessageW(MSG *msg,HWND hwnd,UINT min,UINT max) {
    assert(!hwnd && !min && !max);
    if (m.next >= m.count) return FALSE;
    ++m.next; msg->hwnd=(HWND)8; msg->message=WM_TIMER; msg->wParam=1; msg->lParam=0; return TRUE;
}
LRESULT DispatchMessageW(const MSG *msg) { return m.wndproc(msg->hwnd,msg->message,msg->wParam,msg->lParam); }
DWORD GetTickCount(void) { assert(m.next > 0 && m.next <= m.count); return m.steps[m.next-1].ms; }
INT GetSystemMetrics(INT n) { static const INT metric[]={-1920,-280,3440,1440}; assert(n>=76 && n<=79); return metric[n-76]; }
static void put16(BYTE *p, WORD value) { p[0]=(BYTE)value; p[1]=(BYTE)(value>>8); }
DWORD GetFirmwareEnvironmentVariableW(LPCWSTR name,LPCWSTR guid,LPVOID buffer,DWORD length) {
    assert(wequal(name,L"MochaTouchState") && wequal(guid,L"{885735A1-B302-48D0-8920-4D4F43485450}") && length==24);
    assert(m.grants==1 && !m.restores && m.next > 0); ++m.reads;
    const Step *s=&m.steps[m.next-1];
    if (s->error) { SetLastError(s->error); return 0; }
    BYTE *b=buffer; b[0]='M'; b[1]='T'; b[2]='C'; b[3]='H'; b[4]=1; b[5]=24; b[6]=s->source; b[7]=s->flags;
    put16(b+8,(WORD)s->sequence); put16(b+10,(WORD)(s->sequence>>16)); put16(b+12,s->x); put16(b+14,s->y);
    put16(b+16,1535); put16(b+18,2047); put16(b+20,0); put16(b+22,0); return 24;
}

/* Fresh state per normal process startup. These doubles aren't compiled into MochaTouch. */
static void setup(const Step *steps, unsigned n) {
    m=(Mock){.command=L"\"X:\\Program Files\\MochaTouch.exe\"",.steps=steps,.count=n,.exited=65535};
    log_file=NULL; log_bytes=0; contact=(MtContact){0}; output=(MtOutput){0}; grant=(TokenGrant){0};
    poll_interval=last_read_ms=session_result=0; have_read=allow_fixture=0; issue=HEALTHY; issue_detail=0;
}
static void run(UINT code) {
    mainCRTStartup();
    assert(m.exited==code && !m.live_touch && !m.left_held);
    assert(m.restores==(!m.grant_error && m.grants));
}
#define COUNT(a) ((unsigned)(sizeof(a)/sizeof(*(a))))
#define TRACK (MT_INRANGE|MT_INCONTACT)
static const Step drag[]={
    {20,1,0,1,3,0,0}, {23,1,0,1,3,0,0}, {40,1,0,1,3,0,0}, {80,1,0,1,3,0,0},
    {100,2,0,1,3,1535,2047}, {120,3,0,1,1,0,0}, {140,3,0,1,1,0,0}
};
static const Step tap[]={ {20,1,0,2,3,100,100}, {40,2,0,2,1,300,300} };
static const Step two_taps[]={
    {20,1,0,2,3,100,100}, {40,2,0,2,1,100,100},
    {60,3,0,2,3,200,200}, {80,3,0,2,3,200,200}, {100,4,0,2,1,200,200}
};
/* The board's first 80 ms tap is over before a 500 ms backoff timer would fire. */
static const Step cold_tap[]={
    {20,0,MT_ERROR_NOT_READY,0,0,0,0}, {40,0,31,0,0,0,0}, {60,0,0,1,0,0,0},
    {80,1,0,1,3,92,70}, {100,1,0,1,3,92,70}, {120,1,0,1,3,92,70},
    {140,1,0,1,3,92,70}, {160,2,0,1,1,92,70}
};
static const Step delayed_taps[]={
    {20,1,0,1,3,92,70}, {2280,1,0,1,3,92,70}, {2300,1,0,1,3,92,70},
    {2320,1,0,1,3,92,70}, {2340,1,0,1,3,92,70}, {2360,1,0,1,3,92,70},
    {2380,2,0,1,1,92,70}, {2400,3,0,1,3,200,60}, {2420,4,0,1,1,200,60}
};
static const Step fixture[]={ {20,1,0,127,3,100,100}, {520,2,0,127,1,100,100} };
static const Step outage[]={
    {20,10,0,1,3,42,80}, {40,0,203,0,0,0,0}, {60,10,0,1,3,42,80},
    {540,10,0,1,3,42,80}, {560,11,0,1,3,42,80}, {580,12,0,1,1,0,0},
    {600,13,0,1,3,1535,2047}, {620,14,0,1,1,0,0}
};
static const Step missing[]={ {20,0,203,0,0,0,0},{40,0,203,0,0,0,0},{519,0,203,0,0,0,0},{520,0,203,0,0,0,0},{1020,0,203,0,0,0,0} };

int main(void) {
    assert(mt_options(L"X:\\MochaTouch.exe") == 0);
    assert(mt_options(L" \"X:\\Program Files\\MochaTouch.exe\"  --allow-qemu-fixture  ") == 1);
    assert(mt_options(L"X:\\MochaTouch.exe \"--allow-qemu-fixture\"") == 1);
    assert(mt_options(L"X:\\MochaTouch.exe --allow-qemu-fixture-extras") == -1);
    assert(mt_options(L"X:\\MochaTouch.exe --allow-qemu-fixture extra") == -1);
    setup(drag,COUNT(drag)); run(0);
    assert(m.reads==6 && m.init_calls==1 && m.nmouse==0 && m.ntouch==4);
    assert(m.touch[0].flags==(TRACK|MT_FLAG_DOWN) && m.touch[0].x==-1920 && m.touch[0].y==-280);
    assert(m.touch[1].flags==(TRACK|MT_FLAG_UPDATE) && m.touch[1].x==-1920);
    assert(m.touch[2].flags==(TRACK|MT_FLAG_UPDATE) && m.touch[2].x==1519 && m.touch[2].y==1159);
    assert(m.touch[3].flags==MT_FLAG_UP && logged("TOUCH_DOWN ")==1 && logged("TOUCH_UP ")==1);
    setup(tap,COUNT(tap)); m.immediate_retries=2; run(0);
    assert(m.ntouch==3 && m.sleeps==2 && logged("SOURCE_MAXTOUCH ")==1);
    setup(outage,COUNT(outage)); run(0);
    assert(m.ntouch==6 && m.reads==7 && m.touch[2].flags==(MT_FLAG_UP|MT_CANCELED));
    assert(m.touch[3].flags==(TRACK|MT_FLAG_DOWN) && m.touch[3].x==1519 && logged("FIRMWARE_READ_ERROR ")==1);
    setup(missing,COUNT(missing)); run(0);
    assert(m.reads==3 && !m.ntouch && !m.nmouse && m.last_interval==500 && logged("FIRMWARE_READ_ERROR ")==1);
    setup(cold_tap,COUNT(cold_tap)); run(0);
    assert(m.reads==COUNT(cold_tap) && m.last_interval==MT_POLL_MS && m.ntouch==3 && !m.nmouse);
    assert(logged("SOURCE_RMI4 ")==1 && logged("TOUCH_DOWN ")==1 && logged("TOUCH_UP ")==1);
    assert(acquisition_interval(READ_ERROR,MT_ERROR_PRIVILEGE_NOT_HELD)==MT_IDLE_MS);
    assert(acquisition_interval(READ_ERROR,MT_ERROR_ACCESS_DENIED)==MT_IDLE_MS);
    assert(acquisition_interval(READ_ERROR,MT_ERROR_INVALID_FUNCTION)==MT_IDLE_MS);
    assert(acquisition_interval(READ_ERROR,1117)==MT_POLL_MS); /* ERROR_IO_DEVICE */
    setup(fixture,COUNT(fixture)); run(0);
    assert(!m.ntouch && !m.nmouse && logged("REPORT_REJECTED ")==1);
    setup(fixture,COUNT(fixture)); m.command=L"X:\\MochaTouch.exe --allow-qemu-fixture"; run(0);
    assert(m.ntouch==3 && logged("SOURCE_QEMU_FIXTURE ")==1);
    setup(drag,COUNT(drag)); m.no_touch_exports=TRUE; run(0);
    assert(!m.ntouch && m.nmouse==3 && logged("BACKEND_SENDINPUT_MOUSE_FALLBACK ")==1);
    assert(m.mouse[0].x==0 && m.mouse[0].y==0 && (m.mouse[0].flags&MT_LEFT_DOWN));
    assert(m.mouse[1].x==65535 && m.mouse[1].y==65535 && (m.mouse[2].flags&MT_LEFT_UP));
    setup(outage,COUNT(outage)); m.init_error=MT_ERROR_CALL_NOT_IMPLEMENTED; run(0);
    assert(m.nmouse==4 && m.mouse[1].flags==MT_LEFT_UP && !m.ntouch && logged("MOUSE_CANCEL ")==1);
    setup(tap,COUNT(tap)); m.down_error=MT_ERROR_NOT_SUPPORTED; run(0);
    assert(!m.ntouch && m.nmouse==2 && logged("TOUCH_DOWN_UNAVAILABLE ")==1);
    setup(drag,COUNT(drag)); m.down_error=MT_ERROR_INVALID_PARAMETER; run(0);
    assert(m.ntouch==0 && m.nmouse==3 && logged("TOUCH_API_ERROR 0x00000057")==1);
    assert(logged("BACKEND_SENDINPUT_MOUSE_FALLBACK 0x00000057")==1);
    assert(logged("MOUSE_DOWN ")==1 && logged("MOUSE_UP ")==1);
    setup(drag,COUNT(drag)); m.down_error=MT_ERROR_INVALID_PARAMETER; m.mouse_blocked=TRUE; run(0);
    assert(!m.ntouch && !m.nmouse && !logged("MOUSE_DOWN ") && logged("INPUT_DELIVERY_ERROR 0x00000005")==1);
    setup(tap,COUNT(tap)); m.immediate_retries=3; run(0);
    assert(!m.ntouch && m.nmouse==2 && m.sleeps==2 && logged("TOUCH_API_ERROR 0x00000015")==1);
    setup(two_taps,COUNT(two_taps)); m.down_error=MT_ERROR_INVALID_PARAMETER; m.downs_before_error=1; run(0);
    assert(m.ntouch==3 && !m.nmouse && logged("TOUCH_DOWN ")==1 && logged("TOUCH_UP ")==1);
    assert(logged("TOUCH_API_ERROR 0x00000057")==1 && !logged("BACKEND_SENDINPUT_MOUSE_FALLBACK "));
    setup(tap,COUNT(tap)); m.init_error=5; run(5);
    assert(!m.reads && !m.nmouse && !logged("BACKEND_SENDINPUT_MOUSE_FALLBACK "));
    setup(tap,COUNT(tap)); m.down_error=5; run(0);
    assert(!m.ntouch && !m.nmouse && logged("INPUT_DELIVERY_ERROR 0x00000005")==1);
    setup(drag,COUNT(drag)); m.update_error=5; run(0);
    assert(m.ntouch==3 && m.touch[2].flags==(MT_FLAG_UP|MT_CANCELED) && !m.nmouse);
    assert(logged("INPUT_DELIVERY_ERROR 0x00000005")==1);
    setup(delayed_taps,COUNT(delayed_taps)); m.update_error=MT_ERROR_TIMEOUT; run(0);
    assert(m.cancel_calls==1 && logged("TOUCH_CANCEL ")==1 && logged("TOUCH_CANCEL_RECOVERY 0x000005b4")==1);
    assert(logged("TOUCH_DOWN ")==2 && logged("TOUCH_UP ")==1 && !m.nmouse);
    setup(delayed_taps,COUNT(delayed_taps)); m.update_error=MT_ERROR_TIMEOUT; m.expire_on_timeout=TRUE; run(0);
    assert(m.ntouch==4 && m.cancel_calls==3 && logged("TOUCH_CANCEL_UNCONFIRMED 0x00000057")==1);
    assert(logged("TOUCH_CANCEL ")==0 && logged("TOUCH_DOWN ")==2 && logged("TOUCH_UP ")==1 && !m.nmouse);
    setup(tap,COUNT(tap)); m.update_error=MT_ERROR_TIMEOUT; run(0);
    assert(m.ntouch==2 && m.cancel_calls==1 && logged("TOUCH_CANCEL ")==1 && logged("TOUCH_UP ")==0);
    setup(drag,COUNT(drag)); m.release_once_fails=TRUE; run(0);
    assert(m.ntouch==4 && logged("TOUCH_UP ")==1 && !m.nmouse);
    setup(tap,COUNT(tap)); m.grant_error=1300; run(3);
    assert(!m.reads && !m.init_calls && !m.ntouch && !m.nmouse && logged("PRIVILEGE_UNAVAILABLE 0x00000514"));
    setup(tap,COUNT(tap)); m.no_advapi=TRUE; run(3);
    assert(!m.grants && !m.reads && !m.init_calls);
    setup(tap,COUNT(tap)); m.command=L"X:\\MochaTouch.exe --bogus"; run(2);
    assert(!m.grants && !m.reads);
    setup(tap,1); run(0);
    assert(m.ntouch==3 && m.touch[2].flags==(MT_CANCELED|MT_FLAG_UP));
    puts("PASS interactive entry, fixed EFI read, cold 80 ms tap, privilege, bounded timeout recovery, fresh touch after expiry, fixture opt-in and fallback");
    return 0;
}

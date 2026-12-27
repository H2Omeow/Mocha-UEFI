#include "join.h"
#include <bcrypt.h>

enum { BTN_CONNECT=101, BTN_CLOSE=102, LINK_TIMER=1, LINK_TIMEOUT_MS=60000 };
static HINSTANCE instance;
static HWND connect_button, close_button;
static HFONT button_font;
static HBRUSH paper;
static JoinSession session;
static Ticket ticket;
static BOOL have_ticket, active, waiting;
static DWORD started;
static Result last={J_STOP,L"Ready. Turn on your hotspot, then tap Connect.",0};

static int base_size(const RECT *r) {
    int short_edge=r->right<r->bottom?r->right:r->bottom;
    return short_edge>=1200 ? 38 : short_edge>=800 ? 29 : short_edge>=550 ? 22 : 17;
}

static void layout(HWND window) {
    RECT r;
    if (!connect_button || !close_button || !GetClientRect(window,&r)) return;
    int unit=base_size(&r), gap=unit, w=(r.right-3*gap)/2, y=r.bottom*84/100, h=r.bottom-y-gap;
    MoveWindow(connect_button,gap,y,w,h,TRUE); MoveWindow(close_button,2*gap+w,y,w,h,TRUE);
    HFONT f=CreateFontW(-unit,0,0,0,FW_SEMIBOLD,FALSE,FALSE,FALSE,DEFAULT_CHARSET,
                        OUT_DEFAULT_PRECIS,CLIP_DEFAULT_PRECIS,DEFAULT_QUALITY,DEFAULT_PITCH,L"Segoe UI");
    if (f) {
        SendMessageW(connect_button,WM_SETFONT,(WPARAM)f,TRUE); SendMessageW(close_button,WM_SETFONT,(WPARAM)f,TRUE);
        if (button_font) DeleteObject(button_font);
        button_font=f;
    }
    InvalidateRect(window,NULL,TRUE);
}

static void line(HDC dc, const RECT *r, int a, int b, int height, int weight,
                 COLORREF color, LPCWSTR face, LPCWSTR text, BOOL wrap) {
    int m=base_size(r);
    RECT box={m,r->bottom*a/100,r->right-m,r->bottom*b/100};
    UINT flags=DT_NOPREFIX | (wrap ? DT_WORDBREAK : DT_SINGLELINE);
    /* Even if a fallback font is wider, the whole key must fit without ellipsis. */
    for (;;) {
        HFONT font=CreateFontW(-height,0,0,0,weight,FALSE,FALSE,FALSE,DEFAULT_CHARSET,
                OUT_DEFAULT_PRECIS,CLIP_DEFAULT_PRECIS,DEFAULT_QUALITY,DEFAULT_PITCH,face);
        HGDIOBJ old=font ? SelectObject(dc,font) : NULL;
        RECT used=box; DrawTextW(dc,text,-1,&used,flags | DT_CALCRECT);
        BOOL fits=used.right<=box.right && used.bottom<=box.bottom;
        if (fits || !font || height<=10) {
            SetTextColor(dc,color); DrawTextW(dc,text,-1,&box,flags);
            if (font) { SelectObject(dc,old); DeleteObject(font); }
            break;
        }
        SelectObject(dc,old); DeleteObject(font); height-=2;
    }
}

static void paint(HWND window) {
    PAINTSTRUCT ps; RECT r;
    HDC dc=BeginPaint(window,&ps); GetClientRect(window,&r); FillRect(dc,&ps.rcPaint,paper);
    SetBkMode(dc,TRANSPARENT);
    const COLORREF ink=RGB(27,34,38), muted=RGB(62,80,85), accent=RGB(0,91,75);
    int u=base_size(&r);
    line(dc,&r,3,11,2*u,FW_BOLD,ink,L"Segoe UI",L"Phone hotspot",FALSE);
    line(dc,&r,12,27,u,FW_NORMAL,ink,L"Segoe UI",
        L"On your phone, create a visible 2.4 GHz hotspot. Choose WPA2-Personal (AES) and enter these exact values.",TRUE);
    line(dc,&r,28,34,u,FW_SEMIBOLD,muted,L"Segoe UI",L"Network name (SSID)",FALSE);
    line(dc,&r,34,44,u*3/2,FW_SEMIBOLD,ink,L"Consolas",have_ticket && active ? ticket.ssid : L"-",FALSE);
    line(dc,&r,45,51,u,FW_SEMIBOLD,muted,L"Segoe UI",L"Password (include the dashes)",FALSE);
    line(dc,&r,51,62,u*3/2,FW_SEMIBOLD,ink,L"Consolas",have_ticket && active ? ticket.key : L"-",FALSE);
    line(dc,&r,64,70,u,FW_SEMIBOLD,muted,L"Segoe UI",L"Association status",FALSE);
    wchar_t text[224]; LPCWSTR status=last.message;
    if (last.detail && last.message) {
        /* All messages are fixed literals, at most 77 characters. No OS-provided strings. */
        wsprintfW(text,L"%s (0x%08lX)",last.message,last.detail); status=text;
    }
    line(dc,&r,70,83,u,FW_SEMIBOLD,accent,L"Segoe UI",status?status:L"",TRUE);
    EndPaint(window,&ps);
}

static void finish(HWND w, Result result) {
    last=result; waiting=FALSE; KillTimer(w,LINK_TIMER); close_session(&session);
    EnableWindow(connect_button,have_ticket && result.state!=J_LINK);
    InvalidateRect(w,NULL,FALSE);
}

static LRESULT CALLBACK window_proc(HWND w,UINT msg,WPARAM wp,LPARAM lp) {
    switch (msg) {
    case WM_CREATE: {
        connect_button=CreateWindowExW(0,L"BUTTON",L"Connect",WS_CHILD|WS_VISIBLE|WS_TABSTOP|BS_PUSHBUTTON,
            0,0,0,0,w,(HMENU)(UINT_PTR)BTN_CONNECT,instance,NULL);
        close_button=CreateWindowExW(0,L"BUTTON",L"Close",WS_CHILD|WS_VISIBLE|WS_TABSTOP|BS_PUSHBUTTON,
            0,0,0,0,w,(HMENU)(UINT_PTR)BTN_CLOSE,instance,NULL);
        if (!connect_button || !close_button) return -1;
        EnableWindow(connect_button,have_ticket); layout(w); return 0;
    }
    case WM_ACTIVATE:
        active=LOWORD(wp)!=WA_INACTIVE;
        InvalidateRect(w,NULL,TRUE); return 0;
    case WM_SIZE: layout(w); return 0;
    case WM_PAINT: paint(w); return 0;
    case WM_COMMAND:
        if (HIWORD(wp)!=BN_CLICKED) break;
        if (LOWORD(wp)==BTN_CLOSE && (HWND)lp==close_button) { DestroyWindow(w); return 0; }
        if (LOWORD(wp)!=BTN_CONNECT || (HWND)lp!=connect_button || !have_ticket || !active || waiting ||
            !IsWindowEnabled(connect_button)) break;
        EnableWindow(connect_button,FALSE);
        last=join_clicked(&session,&ticket);
        if (last.state==J_PENDING) {
            started=GetTickCount(); waiting=TRUE;
            if (!SetTimer(w,LINK_TIMER,750,NULL))
                finish(w,stop(L"Request sent; status monitoring is unavailable.",GetLastError()));
            InvalidateRect(w,NULL,FALSE);
        } else finish(w,last);
        return 0;
    case WM_TIMER:
        if (wp!=LINK_TIMER || !waiting) break;
        {
            Result result=observe_link(&session,&ticket);
            if (result.state!=J_PENDING) finish(w,result);
            else if ((DWORD)(GetTickCount()-started)>=LINK_TIMEOUT_MS)
                finish(w,stop(L"No association confirmed. Check your phone settings before retrying.",0));
        }
        return 0;
    case WM_DESTROY:
        waiting=FALSE; KillTimer(w,LINK_TIMER); close_session(&session);
        burn(&ticket,sizeof(ticket)); have_ticket=FALSE; PostQuitMessage(0); return 0;
    }
    return DefWindowProcW(w,msg,wp,lp);
}

static BOOL no_arguments(void) {
    const wchar_t *p=GetCommandLineW(); BOOL quoted=FALSE;
    if (!p || !*p || *p==L' ' || *p==L'\t') return FALSE;
    for (;*p;++p) {
        if (*p==L'"') quoted=!quoted;
        else if (!quoted && (*p==L' ' || *p==L'\t')) break;
    }
    while (*p==L' ' || *p==L'\t') ++p;
    return !quoted && !*p;
}

void mainCRTStartup(void) {
    if (!no_arguments()) { MessageBoxW(NULL,L"Open this helper without arguments.",L"Phone hotspot",MB_OK); ExitProcess(87); }
    BYTE seed[SEED_LEN];
    NTSTATUS st=BCryptGenRandom(NULL,seed,sizeof(seed),BCRYPT_USE_SYSTEM_PREFERRED_RNG);
    if (st==0) { make_ticket(&ticket,seed); have_ticket=TRUE; }
    else last=stop(L"Windows could not create random credentials. No connection is allowed.",(DWORD)st);
    burn(seed,sizeof(seed));
    SetProcessDPIAware(); instance=GetModuleHandleW(NULL);
    paper=CreateSolidBrush(RGB(249,249,245));
    WNDCLASSW wc={.lpfnWndProc=window_proc,.hInstance=instance,.hCursor=LoadCursorW(NULL,IDC_ARROW),
        .hbrBackground=paper,.lpszClassName=L"MochaPrivateHotspot15035"};
    HWND w=NULL;
    if (paper && RegisterClassW(&wc)) w=CreateWindowExW(0,wc.lpszClassName,L"Mocha phone hotspot",
        WS_POPUP|WS_CLIPCHILDREN,0,0,GetSystemMetrics(SM_CXSCREEN),GetSystemMetrics(SM_CYSCREEN),NULL,NULL,instance,NULL);
    DWORD exit_code=0;
    if (w) {
        ShowWindow(w,SW_SHOWNORMAL); SetForegroundWindow(w); UpdateWindow(w);
        MSG msg; BOOL got;
        while ((got=GetMessageW(&msg,NULL,0,0))>0) { TranslateMessage(&msg); DispatchMessageW(&msg); }
        if (got<0) exit_code=1;
    } else {
        MessageBoxW(NULL,L"The hotspot window could not be opened.",L"Phone hotspot",MB_OK); exit_code=1;
    }
    close_session(&session); burn(&ticket,sizeof(ticket));
    if (button_font) DeleteObject(button_font);
    if (paper) DeleteObject(paper);
    ExitProcess(exit_code); /* Normal close is not a link or connectivity result. */
}

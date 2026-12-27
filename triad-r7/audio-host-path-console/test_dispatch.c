/* No Windows DLLs or PE execution. Production input/dispatch functions are included
 * unchanged. The only "console" is this process's checked key queue + byte sinks. */
#include <assert.h>
#include <setjmp.h>
#include <stdio.h>
#include <string.h>
#define mainCRTStartup unused_keyboard_entry
#define emit kb_emit
#include "dispatch_keyboard.c"
#undef emit
#undef mainCRTStartup

#define H(n) ((HANDLE)(uintptr_t)(n))
#define COUNT(a) (sizeof(a)/sizeof((a)[0]))
static BOOL good_io=TRUE, hp_used;
static HANDLE session=INVALID_HANDLE_VALUE, keyboard;
static unsigned hp_committed;
#if VERSION == 2
static const char *hp_reason;
static BOOL hp_has_error;
static DWORD hp_error, hp_count;
static BYTE hp_report[100];
#endif
static unsigned captures, viewers, startup_views, checks, startups, stops, returns;
static const char *scenario;
static char routes[80], visible[12000], saved[4000];
static size_t screen_n, saved_n, screen_mark, saved_mark;
static unsigned key_writes, next_event, line_reads, end_reads;
static InputRecord events[160];
static BOOL last_nine;
static POINT touch;
static jmp_buf quit;

static void route(char choice) {
    size_t n=strlen(routes); assert(n+1<sizeof(routes)); routes[n]=choice; routes[n+1]=0;
}
static BOOL equal_wide(LPCWSTR a, LPCWSTR b) {
    while (*a && *a==*b) { ++a; ++b; } return *a==*b;
}
static unsigned occurrences(const char *text,const char *word) {
    unsigned count=0;
    for (const char *s=text; (s=strstr(s,word)); s+=strlen(word)) ++count;
    return count;
}

/* Really call the keyboard's open_console()/pointer_event(), including hit
 * testing numeric and Enter cells. Accept only the parent's shared CONIN$. */
HWND GetConsoleWindow(void) { return H(1); }
BOOL AttachConsole(DWORD pid) { (void)pid; assert(0); return FALSE; }
HANDLE CreateFileW(LPCWSTR p,DWORD access,DWORD share,LPVOID sa,DWORD how,DWORD flags,HANDLE tmpl) {
    assert(equal_wide(p,L"CONIN$") && access==(GENERIC_READ|GENERIC_WRITE));
    assert(share==(FILE_SHARE_READ|FILE_SHARE_WRITE) && !sa && how==OPEN_EXISTING && !flags && !tmpl);
    return H(2);
}
HANDLE GetStdHandle(DWORD n) {
    assert(n==(DWORD)-10 || n==STD_OUTPUT_HANDLE); return n==(DWORD)-10 ? H(2) : H(3);
}
BOOL GetPointerInfo(UINT id,MtPointerInfo *p) {
    assert(id==1); *p=(MtPointerInfo){.pointerType=PT_TOUCH,.ptPixelLocation=touch}; return TRUE;
}
BOOL ScreenToClient(HWND w,POINT *p) { assert(w==H(4) && p); return TRUE; }
BOOL GetClientRect(HWND w,RECT *r) { assert(w==H(4)); *r=(RECT){0,0,1200,600}; return TRUE; }
BOOL InvalidateRect(HWND w,const RECT *r,BOOL erase) { assert(w==H(4) && !r && !erase); return TRUE; }
UINT SendInput(UINT n,INPUT *p,INT sz) { (void)n;(void)p;(void)sz; assert(0 && "unexpected focus-dependent fallback"); return 0; }
void log_event(LPCWSTR name,DWORD error) { (void)name;(void)error; assert(0 && "unexpected keyboard error"); }
BOOL WriteConsoleInputW(HANDLE h,const InputRecord *records,DWORD count,DWORD *written) {
    assert(h==H(2) && count==2 && key_writes+count<=COUNT(events));
    const KeyEvent *down=&records[0].event.key,*up=&records[1].event.key;
    assert(records[0].type==KEY_EVENT && records[1].type==KEY_EVENT && down->down && !up->down);
    assert(down->repeat==1 && up->repeat==1 && down->ch.unicode==up->ch.unicode && down->vk==up->vk);
    assert(down->vk==(down->ch.unicode==L'\r'?VK_RETURN:0) && !down->control && !up->control);
    memcpy(events+key_writes,records,count*sizeof(*records)); key_writes+=count; *written=count;
    return TRUE;
}
static void tap(int x,int y) {
    unsigned before=key_writes; touch=(POINT){x,y};
    pointer_event(H(4),WM_POINTERDOWN,1); pointer_event(H(4),WM_POINTERUP,1);
    assert(key_writes==before+2);
}
static void type_line(const char *text) {
    for (const char *s=text; *s; ++s) {
        if (*s>='0' && *s<='9') tap(100*(*s=='0'?9:*s-'1')+50,150);
        else if (*s=='a') tap(50,350);
        else { assert(*s==' '); tap(650,550); }
        assert(events[key_writes-2].event.key.ch.unicode==(unsigned char)*s);
    }
    tap(1080,50); assert(events[key_writes-2].event.key.ch.unicode==L'\r');
}
static void start_keyboard(void) {
    assert(!keyboard); keyboard=H(7); consoleReady=open_console(); assert(consoleReady);
    if (!strcmp(scenario,"touch9")) type_line("9");
    else if (!strcmp(scenario,"details9")) { type_line("4"); type_line("9"); }
    else if (!strcmp(scenario,"malformed")) {
        const char *bad[]={"", "09", "99", "9 ", "a", "0"};
        for (unsigned i=0;i<COUNT(bad);++i) type_line(bad[i]);
    } else if (!strcmp(scenario,"legacy")) {
        const char *keys[]={"1","2","3", "4","1", "4","2", "4","3", "4","4", "4","5", "4","6", "4","0", "5","6","7","8"};
        for (unsigned i=0;i<COUNT(keys);++i) type_line(keys[i]);
    } else assert(!strcmp(scenario,"eof") || !strcmp(scenario,"read_error"));
}
/* Simulate the cooked, line-mode ReadConsoleW boundary: key-down Unicode only,
 * VK_RETURN completes a CRLF line. All tested lines fit the requested buffer. */
BOOL ReadConsoleW(HANDLE h,void *buf,DWORD cap,DWORD *got,void *reserved) {
    assert(h==H(2) && !reserved && got && cap>=4 && returns==0);
    assert(strstr(visible,"9 Host path (") && strstr(visible,"Number + Enter:"));
    if (!line_reads && !end_reads) {
#if VERSION == 2
        assert(viewers==0 && strstr(visible,"9 Host path (console v2)"));
#else
        assert(viewers==1 && startup_views==1 && strstr(visible,"9 Host path (read only)"));
#endif
    }
    *got=0;
    if (next_event==key_writes) { ++end_reads; return strcmp(scenario,"read_error")!=0; }
    WCHAR *dst=buf;
    while (next_event<key_writes) {
        const KeyEvent *k=&events[next_event].event.key;
        next_event+=2; assert(k->down && *got<cap); dst[(*got)++]=k->ch.unicode;
        if (k->vk==VK_RETURN) {
            assert(*got<cap); dst[(*got)++]=L'\n'; ++line_reads;
            last_nine=*got==3 && dst[0]==L'9'; screen_mark=screen_n; saved_mark=saved_n;
            return TRUE;
        }
    }
    assert(0 && "fixture supplied unterminated input"); return FALSE;
}
BOOL WriteFile(HANDLE h,LPCVOID data,DWORD n,DWORD *wrote,LPVOID ov) {
    assert(!ov && (h==H(3)||h==H(5))); char *buf=h==H(3)?visible:saved;
    size_t *at=h==H(3)?&screen_n:&saved_n, cap=h==H(3)?sizeof(visible):sizeof(saved);
    assert(n<cap-*at); memcpy(buf+*at,data,n); *at+=n; buf[*at]=0; *wrote=n; return TRUE;
}

/* Keep the actual staged startup/loop, key, Details, menu-9 handler and writes.
 * Surrounding I/O, legacy menu actions, and capture are observations, not real operations. */
static BOOL safe_pe(void) {
    ++checks;
    if (last_nine) {
#if VERSION == 2
        assert(strstr(visible+screen_mark,"[9] Accepted:") && saved_n==saved_mark);
#else
        assert(screen_n==screen_mark && saved_n==saved_mark);
#endif
    }
    return TRUE;
}
#if VERSION == 2
static void hp_capture(void) {
    assert(last_nine && strstr(visible+screen_mark,"[9] Accepted:") && strstr(saved+saved_mark,"[9] Accepted:"));
    ++captures; hp_reason="mocked_capture";
}
#else
static BOOL hp_capture(void) {
    assert(last_nine && screen_n==screen_mark && saved_n==saved_mark); ++captures; return FALSE;
}
#endif
static void log_ui_open(BOOL mode) {
    ++viewers; if (mode==TRUE) { assert(!line_reads); ++startup_views; }
    else { assert(mode==FALSE); route('7'); }
}
DWORD SetErrorMode(DWORD mode) { (void)mode; return 0; }
BOOL CreateDirectoryW(LPCWSTR path,void *sa) { assert(equal_wide(path,L"X:\\MochaTriad\\Logs") && !sa); return TRUE; }
BOOL SetEnvironmentVariableW(LPCWSTR name,LPCWSTR val) {
    assert((equal_wide(name,L"TEMP")||equal_wide(name,L"TMP")) && equal_wide(val,L"X:\\MochaTriad\\Logs\\")); return TRUE;
}
DWORD GetLastError(void) { return 0; }
static HANDLE logfile(LPCWSTR name) {
    if (equal_wide(name,L"X:\\MochaTriad\\Logs\\SESSION.TXT")) return H(5);
    assert(equal_wide(name,L"X:\\MochaTriad\\Logs\\NATIVE.TXT")); return H(6);
}
static BOOL group(unsigned g,unsigned count) { assert(g==12 && count==1); return TRUE; }
static void native(const char *tag,LPCWSTR exe,LPCWSTR args,DWORD timeout,HANDLE dst) {
    (void)tag;(void)exe;(void)args; assert(timeout && dst==H(6)); ++startups;
}
static void driver(const char *tag,unsigned files,unsigned leaf,LPCWSTR args,HANDLE dst) {
    (void)tag;(void)files;(void)leaf;(void)args; assert(dst==H(6)); ++startups;
}
static void cpu(void) { route('1'); }
static void gpu(void) { route('2'); }
static void speaker(void) { route('3'); }
static void inventory(void) { route('I'); }
static void spkdiag(void) { route('S'); }
static void page(LPCWSTR path) {
    if (equal_wide(path,L"X:\\MochaTriad\\Logs\\SESSION.TXT")) route('L');
    else { assert(equal_wide(path,L"X:\\MochaTriad\\Logs\\NATIVE.TXT")); route('N'); }
}
static void field_reports(void) { route('F'); }
static void ar_reports(void) { route('R'); }
static void field_run(void) { route('5'); }
static void ar_trial(void) { route('6'); }
static void ap_field_run(void) { route('8'); }
BOOL TerminateProcess(HANDLE h,UINT code) { assert(h==H(7) && !code); ++stops; return TRUE; }
BOOL CloseHandle(HANDLE h) { assert(h==H(5)||h==H(6)||h==H(7)); return TRUE; }
void ExitProcess(UINT result) { assert(result==4); ++returns; longjmp(quit,1); }
#include "dispatch_launcher.h"

int main(int argc,char **argv) {
    assert(argc==2); scenario=argv[1];
    if (!setjmp(quit)) { mainCRTStartup(); assert(0 && "launcher returned without ExitProcess"); }
    assert(returns==1 && end_reads==1 && next_event==key_writes && startups==5 && stops==1);
    unsigned expect=!strcmp(scenario,"touch9") || (VERSION==2 && !strcmp(scenario,"details9"));
    assert(captures==expect && checks==1+expect);
    assert(startup_views==(VERSION==1) && viewers==startup_views+(!strcmp(scenario,"legacy")));
    assert(!strcmp(routes,!strcmp(scenario,"legacy")?"123ISLNFR5678":""));
    if (!strcmp(scenario,"malformed")) assert(occurrences(visible,"Choose 1-9.")==6);
    if (!strcmp(scenario,"details9")) {
        assert(strstr(visible,"Details: 1 CPU"));
        assert((strstr(visible,"9 Host path  0 back")!=NULL)==(VERSION==2));
    }
    if (VERSION==2) {
        assert(occurrences(visible,"[9] Accepted:")==expect && occurrences(saved,"[9] Accepted:")==expect);
        assert(occurrences(visible,"STOP stage=mocked_capture")==expect);
        assert(strstr(visible,"Console input ended") && strstr(saved,"Console input ended"));
    } else {
        assert(occurrences(visible,"No verified host-path report")==expect);
        assert(!strstr(visible,"[9] Accepted:") && !strstr(visible,"Console input ended"));
    }
    return 0;
}

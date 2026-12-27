#include "check.h"
static BOOL out_ok=TRUE;
static void raw(const char *s) {
    DWORD n=(DWORD)strlen(s),done=0;
    if (!WriteFile(GetStdHandle(STD_OUTPUT_HANDLE),s,n,&done,NULL) || done!=n) out_ok=FALSE;
}
void line(const char *s) {raw(s);raw("\r\n");}
void detail(const char *name,DWORD v) {
    static const char hex[]="0123456789ABCDEF"; char tmp[11]="0x00000000";
    for(unsigned i=0;i<8;i++) tmp[9-i]=hex[(v>>(i*4))&15];
    raw(name);raw("=");line(tmp);
}
void mainCRTStartup(void) {
    GUID id={0}; DWORD state=0; Result b=board(&id);
    HMODULE api=LoadLibraryExW(L"wlanapi.dll",NULL,LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!api) detail("System32 wlanapi unavailable",GetLastError());
    Result s=state_of(L"WlanSvc",&state);
    if (s.code || state!=SERVICE_RUNNING) line("WlanSvc: missing, inaccessible or not running");
    Result r=b;
    if (!b.code) {
        if (!api) r=RESULT(UNTESTABLE,"Native Wi-Fi API missing from this PE");
        else if (s.code || state!=SERVICE_RUNNING) r=RESULT(UNTESTABLE,"WlanSvc unavailable on this PE");
        else r=radio(&id,api);
    }
    if (!out_ok && !r.code) r=RESULT(UNTESTABLE,"diagnostic stdout unavailable");
    raw(r.code==OK?"WIFI PASS: ":r.code==FAIL?"WIFI FAIL: ":"WIFI UNTESTABLE: ");line(r.reason);
    /* No unloading of optional API while asynchronous notification teardown is pending. */
    ExitProcess(out_ok?(UINT)r.code:UNTESTABLE);
}

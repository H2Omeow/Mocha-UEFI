/* 退出进程：先停别的线程再收尾，退出码正确，不死锁 */
#include "g.h"
typedef struct { u32 cb, r[8], x[9]; } SI; typedef struct { HANDLE p, t; u32 pid, tid; } PI;
IMP s32 STD CreateProcessA(const char *, char *, void *, void *, s32, u32, void *, const char *, SI *, PI *); IMP s32 STD GetExitCodeProcess(HANDLE, u32 *);
static void STD (*work)(void);
static u32 STD th(void *p) { for (;;) work(); }
void start(void) {
    char *cl = GetCommandLineA(), me[600];
    if (cl[slen(cl) - 1] == '!') {
        work = GetProcAddress(LoadLibraryA("dll_exit.dll"), "_work@0");
        if (!work) ExitProcess(9);
        for (u32 k = 0; k < 5; k++) CreateThread(0, 0, th, 0, 0, 0);
        Sleep(120);
        ExitProcess(5);
    }
    u32 n = GetModuleFileNameA(0, me, 500), good = 0;
    me[n] = ' '; me[n + 1] = '!'; me[n + 2] = 0;
    for (u32 k = 0; k < 12; k++) {
        SI si; PI pi; u32 code = 0; memset(&si, 0, sizeof si); si.cb = 68;
        if (!CreateProcessA(0, me, 0, 0, 1, 0, 0, 0, &si, &pi)) break;
        u32 w = WaitForSingleObject(pi.p, 15000);
        GetExitCodeProcess(pi.p, &code);
        if (!w && code == 5) good++; else { hex(w); hex(code); put("\r\n"); }
    }
    dec(good); check("12 clean exits", good == 12);
    put(nbad ? "FAILED\r\n" : "ALL OK\r\n");
    ExitProcess(nbad);
}

/* 多核电脑上：一个进程的 x86 线程（包括系统线程池里的）都在同一个核上，程序自己改不掉；不同进程分到不同的核。
   真实的核从 NtQueryInformationThread 取，x86run 没有改它的结果 */
#include "g.h"
IMP s32 STD QueueUserWorkItem(u32 (STD *)(void *), void *, u32); IMP u32 STD SetThreadAffinityMask(HANDLE, u32); IMP HANDLE STD GetCurrentThread(void);
IMP HANDLE STD GetCurrentProcess(void); IMP s32 STD GetProcessAffinityMask(HANDLE, u32 *, u32 *); IMP s32 STD SetProcessAffinityMask(HANDLE, u32); IMP u32 STD GetCurrentProcessorNumber(void);
IMP s32 STD CreateProcessA(const char *, char *, void *, void *, s32, u32, void *, const char *, void *, void *); IMP s32 STD GetExitCodeProcess(HANDLE, u32 *);
IMP void STD GetSystemInfo(void *);
static u32 real(void) {
    static u32 (STD *q)(HANDLE, u32, void *, u32, u32 *);
    u32 b[7] = { 0 };
    if (!q) q = (void *)GetProcAddress(GetModuleHandleA("ntdll.dll"), "NtQueryInformationThread");
    q(GetCurrentThread(), 0, b, sizeof b, 0);
    return b[4];
}
static volatile u32 got[40], left;
static u32 STD work(void *p) { got[(u32)p] = real(); Sleep(20); __sync_fetch_and_sub(&left, 1); return 0; }
void start(void) {
    char *cmd = GetCommandLineA(), path[300];
    u32 n = slen(cmd), mine = real();
    if (n > 5 && cmd[n - 1] == 'd' && cmd[n - 2] == 'l') { Sleep(300); ExitProcess(mine); }
    check("one core", mine && !(mine & (mine - 1)));
    u32 same = 1;
    left = 40;
    for (u32 k = 0; k < 20; k++) CloseHandle(CreateThread(0, 0, work, (void *)k, 0, 0));
    for (u32 k = 20; k < 40; k++) QueueUserWorkItem(work, (void *)k, 0);
    while (left) Sleep(10);
    for (u32 k = 0; k < 40; k++) if (got[k] != mine) { same = 0; dec(k); hex(got[k]); }
    check("threads and pool threads on the same core", same);
    u32 old = SetThreadAffinityMask(GetCurrentThread(), 1), pm = 0, sm = 0, si[9];
    SetProcessAffinityMask(GetCurrentProcess(), 1);
    check("affinity calls answer like one cpu", old == 1 && GetProcessAffinityMask(GetCurrentProcess(), &pm, &sm) && pm == 1 && sm == 1 && GetCurrentProcessorNumber() == 0);
    check("still on the same core", real() == mine);
    GetSystemInfo(si);
    check("one cpu reported", si[5] == 1);
    HANDLE h[8];
    u32 seen = 0, kinds = 0, bad = 0;
    GetModuleFileNameA(0, path, 300);
    for (u32 k = 0; k < 8; k++) {
        u32 s[17] = { sizeof s }, pi[4]; char c[320]; u32 m = 0;
        c[m++] = '"'; for (char *p = path; *p; p++) c[m++] = *p;
        memcpy(c + m, "\" child", 8);
        h[k] = CreateProcessA(0, c, 0, 0, 0, 0, 0, 0, s, pi) ? (CloseHandle((HANDLE)pi[1]), (HANDLE)pi[0]) : 0;
    }
    put("children: ");
    for (u32 k = 0; k < 8; k++) { u32 e = 0; if (!h[k] || WaitForSingleObject(h[k], 60000)) { bad++; continue; } GetExitCodeProcess(h[k], &e); hex(e); if (!e || e & (e - 1)) bad++; if (!(seen & e)) kinds++; seen |= e; }
    put("\r\n");
    check("children each on one core", !bad);
    put("different cores used: "); dec(kinds); put("\r\n");
    put(nbad ? "BAD\r\n" : "ALL OK\r\n");
    ExitProcess(nbad);
}

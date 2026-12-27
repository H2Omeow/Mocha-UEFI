/* 计时：when.exe 秒数 命令行…   启动一个程序，记下每个新窗口出现的时刻，和每一段时间里处理器忙在哪里。
 * 秒数后面带 w：第一个有标题的窗口出来就结束，只打印一行。用来在同一台虚拟机里轮流比较两个版本 */
#include "../../src/win/win.h"
static HANDLE seen[256], out;
static u32 nseen, t0, stop, brief;
static u64 q0, qn, freq;                                   /* 简短方式用精确的计时器 */
static u32 (*cls)(HANDLE, wchar *, u32), (*text)(HANDLE, wchar *, u32);
static BOOL (*visible)(HANDLE), (*rect)(HANDLE, s32 *), (*times)(u64 *, u64 *, u64 *);
static BOOL (*enumw)(BOOL (*)(HANDLE, u32), u32);
static double dbl(u64 v) { return (double)(u32)(v >> 32) * 4294967296.0 + (double)(u32)v; }
static char line[800];
static u32 n;
static void ch(char c) { if (n < sizeof line - 1) line[n++] = c; }
static void str(const char *s) { while (*s) ch(*s++); }
static void num(u32 v) { char t[12]; u32 k = 0; do t[k++] = (char)('0' + v % 10); while (v /= 10); while (k) ch(t[--k]); }
static void wide(const wchar *s) { char u[500]; int k = WideCharToMultiByte(65001, 0, s, -1, u, sizeof u, 0, 0); if (k > 1) str(u); }
/* 每行都落盘：虚拟机是直接关掉的，留在缓存里的行会丢，看起来就像后面什么也没发生 */
static BOOL (*sync)(HANDLE);
static void flush(void) { u32 w; str("\r\n"); WriteFile(out, line, n, &w, 0); sync(out); n = 0; }
static BOOL one(HANDLE w, u32 quiet) {
    wchar b[160];
    s32 r[4] = { 0 };
    if (!visible(w)) return 1;
    for (u32 k = 0; k < nseen; k++) if (seen[k] == w) return 1;
    rect(w, r);
    if (!quiet && (r[2] - r[0] < 40 || r[3] - r[1] < 40)) return 1;
    if (nseen < 256) seen[nseen++] = w;
    if (quiet) return 1;
    if (brief) { b[0] = 0; text(w, b, 160); if (b[0]) { stop = 1; QueryPerformanceCounter(&qn); } return 1; }
    num(GetTickCount() - t0); str(" ms window ");
    b[0] = 0; cls(w, b, 160); wide(b); str(" | ");
    b[0] = 0; text(w, b, 160); wide(b); str(" | "); num((u32)(r[2] - r[0])); ch('x'); num((u32)(r[3] - r[1])); flush();
    return 1;
}
void mainCRTStartup(void) {
    HANDLE u = LoadLibraryExW(L"user32.dll", 0, 0), k32 = LoadLibraryExW(L"kernel32.dll", 0, 0);
    wchar *p = GetCommandLineW();
    u32 secs = 0, code = 0;
    cls = (void *)GetProcAddress(u, "GetClassNameW"); text = (void *)GetProcAddress(u, "GetWindowTextW"); visible = (void *)GetProcAddress(u, "IsWindowVisible");
    rect = (void *)GetProcAddress(u, "GetWindowRect"); enumw = (void *)GetProcAddress(u, "EnumWindows"); times = (void *)GetProcAddress(k32, "GetSystemTimes"); sync = (void *)GetProcAddress(k32, "FlushFileBuffers");
    out = GetStdHandle((u32)-11);
    while (*p && *p != ' ') p++;
    while (*p == ' ') p++;
    while (*p >= '0' && *p <= '9') secs = secs * 10 + (*p++ - '0');
    if (*p == 'w') { brief = 1; p++; }
    while (*p == ' ') p++;
    enumw(one, 1);
    struct startup_info si;
    struct process_info pi;
    for (u32 k = 0; k < sizeof si; k++) ((volatile u8 *)&si)[k] = 0;
    si.cb = sizeof si;
    u64 a[3], b[3];
    times(&a[0], &a[1], &a[2]);
    t0 = GetTickCount();
    if (!CreateProcessW(0, p, 0, 0, 0, 4, 0, 0, &si, &pi)) { str("start failed "); num(GetLastError()); flush(); ExitProcess(1); }
    HANDLE (*job)(void *, void *) = (void *)GetProcAddress(k32, "CreateJobObjectW");
    BOOL (*set)(HANDLE, u32, void *, u32) = (void *)GetProcAddress(k32, "SetInformationJobObject"), (*put)(HANDLE, HANDLE) = (void *)GetProcAddress(k32, "AssignProcessToJobObject"), (*kill)(HANDLE, u32) = (void *)GetProcAddress(k32, "TerminateJobObject");
    static u64 lim[14];
    HANDLE j = job(0, 0);
    ((u32 *)lim)[4] = 0x2000;                              /* 结束时连同它启动的程序一起结束 */
    set(j, 9, lim, sizeof lim); put(j, pi.process);
    QueryPerformanceFrequency(&freq); QueryPerformanceCounter(&q0);
    ResumeThread(pi.thread);
    u32 last = t0, step = secs > 200 ? 20000 : 5000;
    while (GetTickCount() - t0 < secs * 1000) {
        Sleep(brief ? 10 : 100);
        enumw(one, 0);
        u32 now = GetTickCount();
        if (brief && !stop) { if (GetExitCodeProcess(pi.process, &code) && code != 259) break; continue; }
        if (brief) {
            times(&b[0], &b[1], &b[2]);
            u32 idle = (u32)(b[0] - a[0]) / 10000;
            num((u32)(dbl(qn - q0) * 1000.0 / dbl(freq))); str(" ms  user "); num((u32)(b[2] - a[2]) / 10000); str(" kernel "); num((u32)(b[1] - a[1]) / 10000 - idle); str(" idle "); num(idle); str("  "); wide(p); flush();
            break;
        }
        if (now - last >= step) {
            times(&b[0], &b[1], &b[2]);
            u32 idle = (u32)(b[0] - a[0]) / 10000, kern = (u32)(b[1] - a[1]) / 10000 - idle, user = (u32)(b[2] - a[2]) / 10000;
            num(now - t0); str(" ms busy user "); num(user); str(" kernel "); num(kern); str(" idle "); num(idle); flush();
            for (u32 k = 0; k < 3; k++) a[k] = b[k];
            last = now;
        }
        if (GetExitCodeProcess(pi.process, &code) && code != 259) { num(now - t0); str(" ms exit "); num(code); flush(); break; }
    }
    kill(j, 0);
    TerminateProcess(pi.process, 0);
    if (brief) Sleep(1500);
    ExitProcess(0);
}

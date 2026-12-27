/* 对照：系统线程池在这台虚拟机里本来怎样工作（ARM 程序直接调，不经过 x86run） */
#include "../../src/win/win.h"
static volatile u32 n;
static void out(const char *s, u32 v) { char b[64]; u32 k = 0, w; while (*s) b[k++] = *s++; for (int i = 28; i >= 0; i -= 4) b[k++] = "0123456789abcdef"[v >> i & 15]; b[k++] = '\r'; b[k++] = '\n'; WriteFile(GetStdHandle((u32)-11), b, k, &w, 0); }
static u32 f(void *p) { __sync_fetch_and_add(&n, 1); Sleep(20); return 0; }
void mainCRTStartup(void) {
    BOOL (*q)(u32 (*)(void *), void *, u32) = (void *)GetProcAddress(LoadLibraryExW(L"kernel32.dll", 0, 0), "QueueUserWorkItem");
    for (u32 r = 0; r < 2; r++) {
        if (r) SetThreadAffinityMask(CURRENT_THREAD, 1);
        n = 0;
        u32 ok = 0, t = GetTickCount();
        for (u32 k = 0; k < 20; k++) ok += q(f, 0, 0) != 0;
        while (n < 20 && GetTickCount() - t < 5000) Sleep(5);
        out("queued ", ok); out("ran ", n); out("ms ", GetTickCount() - t);
    }
    ExitProcess(0);
}

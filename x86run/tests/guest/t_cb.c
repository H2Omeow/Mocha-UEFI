/* 系统回调 x86 函数：函数地址的最低两位是 0、1、2、3 都要准确找到入口。入口前后都是非法指令，差一个字节就出错 */
#include "g.h"
typedef struct { u32 style; void *proc; s32 a, b; HANDLE inst, icon, cur, br; const char *menu, *name; } WC;
typedef struct { HANDLE w; u32 m, wp, lp, t; s32 x, y; } MSG;
IMP u16 STD RegisterClassA(const WC *); IMP HANDLE STD CreateWindowExA(u32, const char *, const char *, u32, s32, s32, s32, s32, HANDLE, HANDLE, HANDLE, void *);
IMP s32 STD DefWindowProcA(HANDLE, u32, u32, u32); IMP s32 STD SendMessageA(HANDLE, u32, u32, u32); IMP s32 STD CallWindowProcA(void *, HANDLE, u32, u32, u32);
IMP s32 STD SetWindowPos(HANDLE, HANDLE, s32, s32, s32, s32, u32); IMP s32 STD DestroyWindow(HANDLE); IMP s32 STD EnumSystemLocalesA(void *, u32); IMP u32 STD SetTimer(HANDLE, u32, u32, void *);
IMP s32 STD PeekMessageA(MSG *, HANDLE, u32, u32, u32); IMP s32 STD DispatchMessageA(const MSG *); IMP s32 STD EnumThreadWindows(u32, void *, u32); IMP u32 STD GetCurrentThreadId(void);
IMP HANDLE STD CreateTimerQueue(void); IMP s32 STD CreateTimerQueueTimer(HANDLE *, HANDLE, void *, void *, u32, u32, u32);
#define JUNK ".byte 0x0f,0x0b,0x0f,0x0b,0x0f,0x0b,0x0f,0x0b,0x0f,0x0b\n"
#define ENTRY(name, k, to) __asm__(".p2align 4, 0x0b\n" JUNK ".p2align 4, 0x0b\n .fill " #k ", 1, 0x0b\n .globl _" #name #k "\n_" #name #k ":\n jmp " to "\n" JUNK); extern void name##k(void);
#define FOUR(name, to) ENTRY(name, 0, to) ENTRY(name, 1, to) ENTRY(name, 2, to) ENTRY(name, 3, to) static void *const name[4] = { name##0, name##1, name##2, name##3 };
FOUR(wnd, "_wndproc@16") FOUR(loc, "_locproc@4") FOUR(thr, "_thrproc@4") FOUR(tim, "_timproc@16") FOUR(enw, "_enumproc@8") FOUR(tq, "_tqproc@8")
static u32 nwnd, nloc, nthr, ntim, nenum; static volatile u32 ntq;
__attribute__((used)) s32 STD wndproc(HANDLE w, u32 m, u32 wp, u32 lp) { nwnd++; if (m == 0x500) return (s32)(wp * 3 + lp); return DefWindowProcA(w, m, wp, lp); }
__attribute__((used)) s32 STD locproc(char *s) { nloc++; return nloc % 5 != 0; }
__attribute__((used)) u32 STD thrproc(void *p) { nthr++; return (u32)p + 1; }
__attribute__((used)) void STD timproc(HANDLE w, u32 m, u32 id, u32 t) { if (m == 0x113) ntim++; }
__attribute__((used)) s32 STD enumproc(HANDLE w, u32 lp) { if (lp == 77) nenum++; return 1; }
__attribute__((used)) void STD tqproc(void *p, u32 fired) { if (p == (void *)88) ntq++; }
IMP s32 STD GetExitCodeThread(HANDLE, u32 *);
void start(void) {
    static const char *const names[4] = { "c0", "c1", "c2", "c3" };
    HANDLE w[4]; u32 ok = 1;
    for (u32 k = 0; k < 4; k++) { volatile u32 at = (u32)wnd[k]; if ((at & 3) != k) ok = 0; }      /* volatile：编译器会以为函数地址都是对齐的 */
    check("test entries are at 0..3", ok);
    ok = 1;
    for (u32 k = 0; k < 4; k++) {
        WC c; memset(&c, 0, sizeof c); c.proc = wnd[k]; c.inst = GetModuleHandleA(0); c.name = names[k];
        RegisterClassA(&c);
        w[k] = CreateWindowExA(0, names[k], names[k], 0xcf0000, 10, 10, 200, 100, 0, 0, c.inst, 0);
        if (!w[k]) ok = 0;
        for (u32 j = 0; j < 40; j++) if (SendMessageA(w[k], 0x500, j, k) != (s32)(j * 3 + k)) ok = 0;
        for (u32 j = 0; j < 10; j++) if (!SetWindowPos(w[k], 0, (s32)j, 20, 200 + (s32)j, 120, 0x14)) ok = 0;
        if (CallWindowProcA(wnd[k], w[k], 0x500, 7, 1) != 22) ok = 0;
    }
    check("window procedures", ok); dec(nwnd); put("\r\n");
    for (u32 k = 0; k < 4; k++) EnumSystemLocalesA(loc[k], 1);
    check("EnumSystemLocales", nloc == 20);
    ok = 1;
    for (u32 k = 0; k < 4; k++) { u32 code = 0; HANDLE h = CreateThread(0, 0, (u32 (STD *)(void *))thr[k], (void *)(k * 10), 0, 0); if (WaitForSingleObject(h, 5000) || !GetExitCodeThread(h, &code) || code != k * 10 + 1) ok = 0; }
    check("thread entries", ok && nthr == 4);
    for (u32 k = 0; k < 4; k++) EnumThreadWindows(GetCurrentThreadId(), enw[k], 77);
    check("EnumThreadWindows", nenum >= 16);
    for (u32 k = 0; k < 4; k++) SetTimer(w[k], 5, 20, tim[k]);
    for (u32 t0 = GetTickCount(); GetTickCount() - t0 < 1500 && ntim < 24; ) { MSG m; while (PeekMessageA(&m, 0, 0, 0, 1)) DispatchMessageA(&m); Sleep(5); }
    check("timer procedures", ntim >= 8);
    HANDLE q = CreateTimerQueue(), h;
    for (u32 k = 0; k < 4; k++) CreateTimerQueueTimer(&h, q, tq[k], (void *)88, 10, 0, 0);
    for (u32 k = 0; k < 100 && ntq < 4; k++) Sleep(20);
    check("timer queue on system threads", ntq == 4);
    for (u32 k = 0; k < 4; k++) DestroyWindow(w[k]);
    put(nbad ? "FAILED\r\n" : "ALL OK\r\n");
    ExitProcess(nbad);
}

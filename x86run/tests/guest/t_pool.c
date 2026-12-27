/* 系统线程池的各种入口都要能进 x86 代码 */
#include "g.h"
IMP s32 STD QueueUserWorkItem(u32 (STD *)(void *), void *, u32); IMP s32 STD CreateTimerQueueTimer(HANDLE *, HANDLE, void *, void *, u32, u32, u32);
IMP s32 STD RegisterWaitForSingleObject(HANDLE *, HANDLE, void *, void *, u32, u32); IMP HANDLE STD CreateEventA(void *, s32, s32, const char *);
static volatile u32 n;
static u32 STD f(void *p) { __sync_fetch_and_add(&n, 1); return 0; }
static void STD tq(void *p, u8 fired) { __sync_fetch_and_add(&n, 1); }
static void STD tw(void *inst, void *p, void *w) { __sync_fetch_and_add(&n, 1); }
static int wait(u32 k) { u32 t = GetTickCount(); while (n < k && GetTickCount() - t < 3000) Sleep(5); u32 r = n; n = 0; return r == k; }
void start(void) {
    HANDLE h, k32 = GetModuleHandleA("kernel32.dll");
    void *(STD *cw)(void *, void *, void *) = GetProcAddress(k32, "CreateThreadpoolWork"); void (STD *sw)(void *) = GetProcAddress(k32, "SubmitThreadpoolWork");
    for (u32 k = 0; k < 8; k++) QueueUserWorkItem(f, 0, 0);
    check("QueueUserWorkItem", wait(8));
    for (u32 k = 0; k < 4; k++) QueueUserWorkItem(f, 0, 0x10);
    check("QueueUserWorkItem long", wait(4));
    CreateTimerQueueTimer(&h, 0, tq, 0, 10, 0, 0);
    check("CreateTimerQueueTimer", wait(1));
    RegisterWaitForSingleObject(&h, CreateEventA(0, 0, 1, 0), tq, 0, 1000, 8);
    check("RegisterWaitForSingleObject", wait(1));
    void *w = cw(tw, 0, 0);
    for (u32 k = 0; k < 8; k++) sw(w);
    check("SubmitThreadpoolWork", wait(8));
    for (u32 k = 0; k < 8; k++) QueueUserWorkItem(f, 0, 0);
    check("QueueUserWorkItem again", wait(8));
    put(nbad ? "FAILED\r\n" : "ALL OK\r\n");
    ExitProcess(nbad);
}

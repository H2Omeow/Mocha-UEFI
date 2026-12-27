/* 各类操作单次要多少纳秒。只比较版本用，不判断对错 */
#include "g.h"
#define TlsGetValue(k) ((u32)TlsGetValue(k))
IMP HANDLE STD GetProcessHeap(void); IMP void *STD HeapAlloc(HANDLE, u32, u32); IMP s32 STD HeapFree(HANDLE, u32, void *); IMP u32 STD GetCurrentThreadId(void);
IMP void STD InitializeCriticalSection(void *); IMP void STD EnterCriticalSection(void *); IMP void STD LeaveCriticalSection(void *);
IMP s32 STD CallWindowProcA(void *, HANDLE, u32, u32, u32); IMP s32 STD lstrlenA(const char *); IMP s32 STD MulDiv(s32, s32, s32);
int _fltused = 1;
static u64 freq;
static u64 now(void) { u64 t; QueryPerformanceCounter(&t); return t; }
static volatile u32 sink, cell;
static volatile u16 half = 0x1234;
static u32 cs[6], slot;
static HANDLE heap;
static s32 STD wndproc(HANDLE w, u32 m, u32 a, u32 b) { return (s32)(m + a); }
static int __attribute__((noinline)) leaf(int a) { __asm__ volatile(""); return a + 1; }
static void f_loop(u32 n) { while (n--) __asm__ volatile(""); }
static void f_call(u32 n) { u32 s = 0; while (n--) s = (u32)leaf((int)s); sink = s; }
static int (*volatile fp)(int) = leaf;
static void f_icall(u32 n) { u32 s = 0; while (n--) s = (u32)fp((int)s); sink = s; }
static void f_cas(u32 n) { while (n--) __sync_val_compare_and_swap(&cell, 0, 0); }
static void f_xadd(u32 n) { while (n--) __sync_fetch_and_add(&cell, 1); cell = 0; }
static void f_sh16(u32 n) { u32 v = 0x12345678; while (n--) __asm__ volatile("rolw $8, %w0; shrw $1, %w0" : "+q"(v)); sink = v; }
static void f_fpu(u32 n) { double d = 1.0; while (n--) __asm__ volatile("fldl %0; fadd %%st(0), %%st; fmull %0; fstpl %0" : "+m"(d)); }
static void f_err(u32 n) { while (n--) sink = GetLastError(); }
static void f_tid(u32 n) { while (n--) sink = GetCurrentThreadId(); }
static void f_tls(u32 n) { while (n--) sink = TlsGetValue(slot); }
static void f_cs(u32 n) { while (n--) { EnterCriticalSection(cs); LeaveCriticalSection(cs); } }
static void f_tick(u32 n) { while (n--) sink = GetTickCount(); }
static void f_muldiv(u32 n) { while (n--) sink = (u32)MulDiv((s32)n, 3, 7); }
static void f_strlen(u32 n) { while (n--) sink = (u32)lstrlenA("hello, world"); }
static void f_heap(u32 n) { while (n--) HeapFree(heap, 0, HeapAlloc(heap, 0, 40)); }
static void f_cb(u32 n) { while (n--) sink = (u32)CallWindowProcA(wndproc, 0, 1, 2, 3); }
static void run(const char *name, void (*f)(u32), u32 n, u32 per) {
    u32 best = ~0u; n /= 4;
    f(n / 8);
    for (u32 k = 0; k < 4; k++) { u64 t = now(); f(n); t = now() - t; u32 us = (u32)((double)t * 1e6 / (double)freq); if (us < best) best = us; }
    dec((u32)((double)best * 1000.0 / ((double)n * per))); put("ns  "); put(name); put("\r\n");
}
void start(void) {
    QueryPerformanceFrequency(&freq);
    heap = GetProcessHeap(); slot = TlsAlloc(); InitializeCriticalSection(cs);
    run("empty loop", f_loop, 4000000, 1); run("call + ret", f_call, 2000000, 1); run("indirect call + ret", f_icall, 1000000, 1);
    run("lock cmpxchg", f_cas, 400000, 1); run("lock xadd", f_xadd, 400000, 1); run("16 bit rotate/shift", f_sh16, 400000, 2); run("x87 instruction", f_fpu, 200000, 4);
    run("GetLastError", f_err, 200000, 1); run("GetCurrentThreadId", f_tid, 200000, 1); run("TlsGetValue", f_tls, 200000, 1); run("critical section enter/leave", f_cs, 100000, 1);
    run("GetTickCount", f_tick, 100000, 1); run("MulDiv", f_muldiv, 100000, 1); run("lstrlenA", f_strlen, 100000, 1); run("HeapAlloc + HeapFree", f_heap, 50000, 1); run("callback from the system", f_cb, 2000, 1);
    ExitProcess(0);
}

/* 留在 x86 一侧做的小函数：线程槽、错误码、临界区、SRW 锁。对外表现要和系统的一样，包括和系统代码混用时 */
#include "g.h"
IMP s32 STD TlsFree(u32);
#define TlsGetValue(k) ((u32)TlsGetValue(k))
#define TlsSetValue(k, v) TlsSetValue(k, (void *)(v))
IMP u32 STD GetCurrentThreadId(void); IMP u32 STD GetCurrentProcessId(void); IMP s32 STD GetExitCodeThread(HANDLE, u32 *);
IMP void STD InitializeCriticalSection(void *); IMP void STD EnterCriticalSection(void *); IMP void STD LeaveCriticalSection(void *); IMP s32 STD TryEnterCriticalSection(void *); IMP void STD DeleteCriticalSection(void *);
typedef void (STD *LOCKF)(volatile u32 *);
static LOCKF xlock, xunlock, slock, sunlock;
static u32 (STD *xtry)(volatile u32 *);
static u32 cs[6], idx, idx2, tids[8];
static volatile u32 srw, step, plain, plain2, shared_max, shared_now;
static u32 STD holder(void *p) {                           /* 在别的线程里：旧值要在槽重新分配以后变成 0 */
    TlsSetValue(idx, 0x1234); TlsSetValue(idx2, 0x5678);
    step = 1; while (step != 2) Sleep(1);
    u32 r = TlsGetValue(idx) | TlsGetValue(idx2);
    step = 3;
    return r;
}
static u32 STD fight(void *p) {
    u32 k = (u32)p, bad = 0;
    tids[k] = GetCurrentThreadId();
    for (u32 n = 0; n < 4000; n++) {
        EnterCriticalSection(cs);
        if (n % 5 == 0) { EnterCriticalSection(cs); LeaveCriticalSection(cs); }
        u32 v = plain; if (n % 97 == 0) Sleep(0); if (n % 1500 == 7) Sleep(3); plain = v + 1;
        LeaveCriticalSection(cs);
        xlock(&srw);
        v = plain2; if (n % 89 == 0) Sleep(0); if (n % 1700 == 9) Sleep(3); plain2 = v + 1;
        xunlock(&srw);
        if (n % 50 == 0) { slock(&srw); v = plain2; __sync_fetch_and_add(&shared_now, 1); if (n % 500 == 0) Sleep(1); if (plain2 != v) bad++; __sync_fetch_and_sub(&shared_now, 1); sunlock(&srw); }
        if (n % 70 == 0 && xtry(&srw)) { if (shared_now) bad++; plain2++; xunlock(&srw); __sync_fetch_and_add(&shared_max, 1); }
        SetLastError(k * 10000 + n); if (n % 300 == 0) Sleep(1); if (GetLastError() != k * 10000 + n) bad++;
    }
    return bad;
}
static u32 STD tryer(void *p) { u32 r = (u32)TryEnterCriticalSection(cs); if (r) LeaveCriticalSection(cs); u32 q = xtry(&srw); if (q) xunlock(&srw); return r | q << 1; }
static u32 ask(void) { u32 e = 99; HANDLE h = CreateThread(0, 0, tryer, 0, 0, 0); WaitForSingleObject(h, 20000); GetExitCodeThread(h, &e); CloseHandle(h); return e; }
void start(void) {
    HANDLE k32 = GetModuleHandleA("kernel32.dll"), nt = GetModuleHandleA("ntdll.dll"), h[8];
    u32 e, bad = 0, fsv;
    xlock = (void *)GetProcAddress(k32, "AcquireSRWLockExclusive"); xunlock = (void *)GetProcAddress(nt, "RtlReleaseSRWLockExclusive");
    slock = (void *)GetProcAddress(k32, "AcquireSRWLockShared"); sunlock = (void *)GetProcAddress(k32, "ReleaseSRWLockShared"); xtry = (void *)GetProcAddress(k32, "TryAcquireSRWLockExclusive");
    /* 错误码 */
    SetLastError(1234); check("SetLastError", GetLastError() == 1234);
    CloseHandle((HANDLE)0x7654); check("error set by the system", GetLastError() == 6);
    SetLastError(77); GetModuleHandleA("kernel32.dll"); check("error kept over a good call", GetLastError() == 77);
    __asm__ volatile("movl %%fs:0x34, %0" : "=r"(fsv)); check("same as in the thread block", fsv == 77);
    check("ntdll name", ((u32 (STD *)(void))GetProcAddress(nt, "RtlGetLastWin32Error"))() == 77);
    __asm__ volatile("movl %%fs:0x24, %0" : "=r"(fsv)); check("thread id", fsv == GetCurrentThreadId() && fsv);
    __asm__ volatile("movl %%fs:0x20, %0" : "=r"(fsv)); check("process id", fsv == GetCurrentProcessId() && fsv);
    /* 线程槽 */
    idx = TlsAlloc();
    u32 many[80], far = 0;
    for (u32 k = 0; k < 80; k++) { many[k] = TlsAlloc(); if (many[k] >= 64 && many[k] != ~0u) far = many[k]; if (TlsGetValue(many[k])) bad++; TlsSetValue(many[k], 0xa000 + k); }
    for (u32 k = 0; k < 80; k++) if (TlsGetValue(many[k]) != 0xa000 + k) bad++;
    check("80 more slots, some beyond the first 64", !bad && far);
    idx2 = far;
    SetLastError(5); TlsGetValue(idx); check("TlsGetValue clears the error", GetLastError() == 0);
    SetLastError(5); TlsGetValue(far); check("  also beyond 64", GetLastError() == 0);
    SetLastError(0); e = TlsGetValue(5000); check("wrong index", e == 0 && GetLastError() == 87);
    HANDLE t = CreateThread(0, 0, holder, 0, 0, 0);
    while (step != 1) Sleep(1);
    check("other thread's value not seen here", TlsGetValue(idx) == 0);
    TlsSetValue(idx, 9); TlsFree(idx); TlsFree(idx2);
    u32 again = 0, zero = 1, got[3], ngot = 0;
    for (u32 k = 0; k < 3; k++) { u32 n = TlsAlloc(); got[ngot++] = n; if (n == idx) again = 1; if (TlsGetValue(n)) zero = 0; }
    check("freed slot handed out again, empty", again && zero);
    step = 2; WaitForSingleObject(t, 20000); GetExitCodeThread(t, &e); CloseHandle(t);
    check("  empty in the other thread too", e == 0);
    for (u32 k = 0; k < ngot; k++) TlsFree(got[k]);
    /* 锁 */
    InitializeCriticalSection(cs);
    EnterCriticalSection(cs); EnterCriticalSection(cs); xlock(&srw);
    check("held: others cannot enter", ask() == 0);
    LeaveCriticalSection(cs); check("  still held after one leave", (ask() & 1) == 0);
    LeaveCriticalSection(cs); xunlock(&srw);
    check("free: others can enter", ask() == 3);
    check("lock words back to rest", cs[1] == ~0u && cs[2] == 0 && cs[3] == 0 && srw == 0);
    slock(&srw); check("shared blocks exclusive", (ask() & 2) == 0 && !xtry(&srw)); sunlock(&srw);
    bad = 0;
    for (u32 k = 0; k < 6; k++) h[k] = CreateThread(0, 0, fight, (void *)k, 0, 0);
    for (u32 k = 0; k < 6; k++) { if (WaitForSingleObject(h[k], 60000)) bad += 1000; GetExitCodeThread(h[k], &e); bad += e; CloseHandle(h[k]); }
    dec(plain); put(" "); dec(plain2 - shared_max); put(" tries "); dec(shared_max); put(" bad "); dec(bad); put("\r\n");
    check("six threads: critical section", plain == 24000);
    check("six threads: SRW lock", plain2 == 24000 + shared_max);
    check("six threads: nothing wrong seen", !bad);
    check("lock words back to rest", cs[1] == ~0u && cs[2] == 0 && srw == 0);
    for (u32 k = 1, same = 0; k < 6; k++) { if (tids[k] == tids[0]) same = 1; if (k == 5) check("thread ids differ", !same); }
    DeleteCriticalSection(cs);
    put(nbad ? "BAD\r\n" : "ALL OK\r\n");
    ExitProcess(nbad);
}

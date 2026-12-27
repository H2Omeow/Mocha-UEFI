/* 异常、线程、自改代码、模块查找 */
#include "g.h"
typedef struct { u32 code, flags; void *next; void *addr; u32 n, p[15]; } REC;
typedef struct { u32 flags, dr[6]; u8 fs[112]; u32 gs, fs_, es, ds, edi, esi, ebx, edx, ecx, eax, ebp, eip, cs, eflags, esp, ss; u8 ext[512]; } CTX;
typedef struct frame { struct frame *prev; void *handler; u32 tag; } FRAME;
IMP void *STD AddVectoredExceptionHandler(u32, void *); IMP u32 STD RemoveVectoredExceptionHandler(void *); IMP void *STD SetUnhandledExceptionFilter(void *);
IMP s32 STD InterlockedIncrement(s32 volatile *); IMP u32 STD GetCurrentThreadId(void); IMP u32 STD GetExitCodeThread(HANDLE, u32 *);
IMP HANDLE STD CreateEventA(void *, s32, s32, const char *); IMP s32 STD SetEvent(HANDLE); IMP s32 STD EnumSystemLocalesA(void *, u32);
IMP void STD InitializeCriticalSection(void *); IMP void STD EnterCriticalSection(void *); IMP void STD LeaveCriticalSection(void *);
IMP s32 STD EnumResourceTypesA(HANDLE, void *, s32); IMP u32 STD QueueUserAPC(void *, HANDLE, u32); IMP u32 STD SleepEx(u32, s32); IMP HANDLE STD GetCurrentThread(void);
IMP s32 STD wsprintfA_(void); IMP void STD lstrcpyA(char *, const char *); IMP s32 STD lstrcmpA(const char *, const char *);
IMP s32 STD InterlockedCompareExchange(s32 volatile *, s32, s32); IMP s32 STD IsBadReadPtr(const void *, u32); IMP void STD RtlMoveMemory(void *, const void *, u32);

static volatile u32 seen, faddr, unwound, vec_seen;
static inline u32 fs0(void) { u32 v; __asm__ volatile("movl %%fs:0, %0" : "=r"(v)); return v; }
static inline void setfs0(u32 v) { __asm__ volatile("movl %0, %%fs:0" :: "r"(v) : "memory"); }

/* 1. 处理函数改上下文后继续执行 */
static int h_fix(REC *r, FRAME *f, CTX *c, void *d) {
    if (r->flags & 6) { unwound++; return 1; }
    seen = r->code; faddr = r->n > 1 ? r->p[1] : 0;
    c->eip += 2; c->eax = 0x1234;                          /* 跳过 mov eax,[ecx]（2 字节） */
    return 0;
}
static u32 fault_read(void) { u32 v = 0; __asm__ volatile("xorl %%ecx,%%ecx\n movl $0x10,%%ecx\n .byte 0x8b,0x01\n" : "=a"(v) :: "ecx", "memory"); return v; }
/* 2. 类似 __except：展开后跳回来 */
static u32 jb[8];
__attribute__((naked)) static int save(u32 *b) { __asm__("mov 4(%esp),%eax\n mov %ebp,(%eax)\n lea 4(%esp),%ecx\n mov %ecx,4(%eax)\n mov (%esp),%ecx\n mov %ecx,8(%eax)\n mov %ebx,12(%eax)\n mov %esi,16(%eax)\n mov %edi,20(%eax)\n xor %eax,%eax\n ret"); }
__attribute__((naked)) static void jump(u32 *b) { __asm__("mov 4(%esp),%edx\n mov (%edx),%ebp\n mov 4(%edx),%esp\n mov 12(%edx),%ebx\n mov 16(%edx),%esi\n mov 20(%edx),%edi\n mov $1,%eax\n jmp *8(%edx)"); }
static int h_except(REC *r, FRAME *f, CTX *c, void *d) {
    if (r->flags & 6) { unwound += 100; return 1; }
    seen = r->code;
    __asm__ volatile("push %%ebx\n push %%esi\n push %%edi\n push $0\n push %1\n push $1f\n push %0\n call *__imp__RtlUnwind@16\n 1: pop %%edi\n pop %%esi\n pop %%ebx\n" :: "r"(f), "r"(r) : "eax", "ecx", "edx", "memory");
    setfs0((u32)f->prev);
    jump(jb);
    return 1;
}
static int h_inner(REC *r, FRAME *f, CTX *c, void *d) { if (r->flags & 6) unwound++; return 1; }
static int __attribute__((noinline)) try_raise(void (*fn)(void)) {
    volatile struct { FRAME i, o; } s;                     /* 里层的帧地址必须更低 */
    if (save(jb)) return 1;
    s.o.prev = (FRAME *)fs0(); s.o.handler = h_except; setfs0((u32)&s.o);
    s.i.prev = (FRAME *)&s.o; s.i.handler = h_inner; setfs0((u32)&s.i);
    fn();
    setfs0((u32)s.o.prev);
    return 0;
}
static void f_div(void) { __asm__ volatile("xorl %%edx,%%edx\n movl $5,%%eax\n xorl %%ecx,%%ecx\n divl %%ecx" ::: "eax", "ecx", "edx"); }
static void f_raise(void) { u32 a[2] = { 7, 8 }; RaiseException(0xe0001234, 0, 2, a); }
static void f_call0(void) { ((void (*)(void))0x20)(); }
static void __attribute__((noinline)) f_ud(void) { __asm__ volatile("ud2"); }
static void f_native(void) { lstrcpyA((char *)8, "abc"); RtlMoveMemory((void *)8, "abc", 4); }
static int __attribute__((noinline)) recurse(int n) { volatile char b[2000]; b[0] = (char)n; return recurse(n + 1) + b[0]; }
static void f_stack(void) { recurse(0); }
static void f_priv(void) { __asm__ volatile("cli"); }
static s32 STD vec1(struct { REC *r; CTX *c; } *p) { vec_seen = p->r->code; if (p->r->code == 0xe0000055) return -1; return 0; }

/* 线程 */
static volatile s32 counter; static u32 cs[6]; static volatile u32 plain; static HANDLE ev;
static u32 STD worker(void *p) { for (int k = 0; k < 2000; k++) { InterlockedIncrement(&counter); EnterCriticalSection(cs); plain++; LeaveCriticalSection(cs); } return (u32)p + 1; }
static u32 STD waiter(void *p) { WaitForSingleObject(ev, 5000); return 77; }
static u32 nloc; static s32 STD loc(char *s) { nloc++; return nloc < 5; }
static s32 STD loc_throw(char *s) { RaiseException(0xe0000077, 0, 0, 0); return 0; }
static void f_cbthrow(void) { EnumSystemLocalesA(loc_throw, 1); }
static u32 napc; static void STD apc(u32 v) { napc += v; }

void start(void) {
    volatile FRAME f; u32 old;
    f.prev = (FRAME *)fs0(); f.handler = h_fix; setfs0((u32)&f);
    check("fault and continue", fault_read() == 0x1234 && seen == 0xc0000005 && faddr == 0x10);
    setfs0((u32)f.prev);
    unwound = 0; check("divide by zero -> unwind", try_raise(f_div) && seen == 0xc0000094 && unwound == 1);
    unwound = 0; check("RaiseException -> unwind", try_raise(f_raise) && seen == 0xe0001234 && unwound == 1);
    check("call bad address", try_raise(f_call0) && seen == 0xc0000005);
    check("ud2", try_raise(f_ud) && seen == 0xc000001d);
    check("privileged", try_raise(f_priv) && seen == 0xc0000096);
    seen = 0; check("fault inside system code", try_raise(f_native) && seen == 0xc0000005);
    check("stack overflow", try_raise(f_stack) && seen == 0xc00000fd);
    void *v = AddVectoredExceptionHandler(1, vec1);
    RaiseException(0xe0000055, 0, 0, 0);
    check("vectored handler", vec_seen == 0xe0000055 && RemoveVectoredExceptionHandler(v));
    EnumSystemLocalesA(loc, 1); check("callback from system", nloc == 5);
    check("throw through system callback", try_raise(f_cbthrow) && seen == 0xe0000077);
    nloc = 0; EnumSystemLocalesA(loc, 1); check("callback still fine", nloc == 5);
    QueueUserAPC(apc, GetCurrentThread(), 41); SleepEx(10, 1); check("APC", napc == 41);
    HANDLE t[4]; u32 id, ok = 1, x;
    InitializeCriticalSection(cs);
    for (u32 k = 0; k < 4; k++) t[k] = CreateThread(0, 0, worker, (void *)(k * 10), 0, &id);
    for (u32 k = 0; k < 4; k++) { WaitForSingleObject(t[k], 60000); GetExitCodeThread(t[k], &x); if (x != k * 10 + 1) ok = 0; CloseHandle(t[k]); }
    check("threads", ok && counter == 8000 && plain == 8000);
    ev = CreateEventA(0, 0, 0, 0); HANDLE w = CreateThread(0, 0, waiter, 0, 0, &id); Sleep(20); SetEvent(ev);
    WaitForSingleObject(w, 5000); GetExitCodeThread(w, &x); check("event", x == 77);
    u32 k = TlsAlloc(), z; TlsSetValue(k, (void *)0x5678); __asm__ volatile("movl %%fs:0x18,%0" : "=r"(z)); check("TLS slot in TEB", *(u32 *)(z + 0xe10 + 4 * k) == 0x5678 && TlsGetValue(k) == (void *)0x5678);
    /* 自己生成的代码，改了再跑 */
    u8 *p = VirtualAlloc(0, 4096, 0x3000, 0x40); u32 good = p != 0;
    for (u32 q = 0; q < 40; q++) { p[0] = 0xb8; *(u32 *)(p + 1) = q * 3; p[5] = 0xc3; if (((u32 (*)(void))p)() != q * 3) good = 0; }
    check("generated code", good); VirtualFree(p, 0, 0x8000);
    u8 st[16] = { 0xb8, 1, 2, 3, 4, 0xc3 }; check("code on stack", ((u32 (*)(void))st)() == 0x04030201);
    u8 *self = (u8 *)f_ud; check("VirtualProtect", VirtualProtect(self, 16, 0x40, &old) && old == 0x20);
    self[0] = 0xc3; ((void (*volatile)(void))f_ud)(); check("patched own code", 1);
    HANDLE kk = LoadLibraryA("kernel32"); u32 (STD *gt)(void) = GetProcAddress(kk, "GetCurrentThreadId"); check("GetProcAddress", gt && gt() == GetCurrentThreadId());
    check("missing export", GetProcAddress(kk, "NoSuchFunction") == 0 && GetLastError() == 127);
    check("missing dll", LoadLibraryA("nosuch.dll") == 0 && GetLastError() == 126);
    put(nbad ? "SOME FAILED\r\n" : "ALL OK\r\n");
    ExitProcess(nbad);
}

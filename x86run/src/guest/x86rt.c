/* 在 x86 一侧运行的辅助库，编译成 x86 DLL 后嵌进主程序。
 * 导出的函数优先于系统同名函数：异常处理必须在 x86 栈上按 x86 规则走，可变参数也只有 x86 侧才读得对。 */
typedef unsigned char u8;
typedef unsigned short u16, wchar;
typedef unsigned int u32;
typedef int s32;
typedef unsigned long long u64;
typedef long long s64;
#define STD __attribute__((stdcall))
#define NAKED __attribute__((naked))
#define USED __attribute__((used))
#define S_(x) #x
#define S(x) S_(x)
#define HOST(id) ".byte 0x0f,0x3f\n .long " S(id) "\n"
#define HC_CONTINUE 2
#define HC_UNWOUND 3
#define HC_UNHANDLED 4
#define HC_CAPTURE 5
#define HC_LOG 6

typedef struct rec { u32 code, flags; struct rec *next; void *addr; u32 n, p[15]; } REC;
typedef struct ctx { u32 flags, dr[6], fsave[28], gs, fs, es, ds, edi, esi, ebx, edx, ecx, eax, ebp, eip, cs, eflags, esp, ss; u8 ext[512]; } CTX;
_Static_assert(sizeof(CTX) == 0x2cc && __builtin_offsetof(CTX, eip) == 0xb8 && __builtin_offsetof(CTX, esp) == 0xc4 && __builtin_offsetof(CTX, eax) == 0xb0, "CONTEXT");
typedef struct frame { struct frame *prev; void *handler; } FRAME;
typedef struct { REC *rec; CTX *ctx; } PTRS;
enum { NONCONT = 1, UNWINDING = 2, EXIT_UNWIND = 4, STACK_BAD = 8, NESTED = 16, TARGET = 32 };

static inline u32 fsr(u32 o) { u32 v; __asm__ volatile("movl %%fs:(%1), %0" : "=r"(v) : "r"(o)); return v; }
static inline void fsw(u32 o, u32 v) { __asm__ volatile("movl %0, %%fs:(%1)" :: "r"(v), "r"(o) : "memory"); }
static inline void host1(u32 a);
#define HOSTCALL(id, a, c, d) __asm__ volatile(HOST(id) :: "a"(a), "c"(c), "d"(d) : "memory")

void *memcpy(void *d, const void *s, unsigned n) { void *r = d; __asm__ volatile("rep movsb" : "+D"(d), "+S"(s), "+c"(n) :: "memory"); return r; }
void *memset(void *d, int c, unsigned n) { void *r = d; __asm__ volatile("rep stosb" : "+D"(d), "+c"(n) : "a"(c) : "memory"); return r; }

/* ---------------------------------------------------------------- 异常分发 */
/* s32 call_handler(rec, frame, ctx, disp, handler, guard)：调用时挂一个保护帧，记住正在处理哪一帧 */
__asm__(
    ".text\n.globl _call_handler\n_call_handler:\n"
    " push %ebp\n mov %esp, %ebp\n push %ebx\n push %esi\n push %edi\n"
    " push 12(%ebp)\n"                                     /* 保护帧后面放被处理的帧 */
    " push 28(%ebp)\n"
    " push %fs:0\n"
    " mov %esp, %fs:0\n"
    " push 20(%ebp)\n push 16(%ebp)\n push 12(%ebp)\n push 8(%ebp)\n"
    " mov 24(%ebp), %ecx\n call *%ecx\n"
    " mov %fs:0, %esp\n pop %fs:0\n add $8, %esp\n"
    " pop %edi\n pop %esi\n pop %ebx\n pop %ebp\n ret\n"
    /* 处理函数里又出异常 */
    ".globl _nested_guard\n_nested_guard:\n"
    " mov 4(%esp), %eax\n testl $6, 4(%eax)\n mov $1, %eax\n jnz 1f\n"
    " mov 8(%esp), %eax\n mov 8(%eax), %edx\n mov 16(%esp), %eax\n mov %edx, (%eax)\n mov $2, %eax\n1: ret\n"
    ".globl _unwind_guard\n_unwind_guard:\n"
    " mov 4(%esp), %eax\n testl $6, 4(%eax)\n mov $1, %eax\n jz 1f\n"
    " mov 8(%esp), %eax\n mov 8(%eax), %edx\n mov 16(%esp), %eax\n mov %edx, (%eax)\n mov $3, %eax\n1: ret\n");
extern s32 call_handler(REC *, FRAME *, CTX *, FRAME **, void *, void *);
extern void nested_guard(void), unwind_guard(void);

typedef s32 (STD *VEC)(PTRS *);
static struct { VEC fn; u32 id; } vec[2][64];
static u32 nvec[2], vecid = 1;
static s32 run_vectored(u32 k, REC *r, CTX *c) {
    PTRS p = { r, c };
    for (u32 j = 0; j < nvec[k]; j++) if (vec[k][j].fn(&p) == -1) return 1;
    return 0;
}
static void *vec_add(u32 k, u32 first, VEC f) {
    if (nvec[k] >= 64) return 0;
    u32 at = first ? 0 : nvec[k];
    for (u32 j = nvec[k]; j > at; j--) vec[k][j] = vec[k][j - 1];
    vec[k][at].fn = f; vec[k][at].id = ++vecid; nvec[k]++;
    return (void *)(vecid | 0x10000);
}
static u32 vec_del(u32 k, void *h) {
    for (u32 j = 0; j < nvec[k]; j++) if ((vec[k][j].id | 0x10000) == (u32)h) { for (nvec[k]--; j < nvec[k]; j++) vec[k][j] = vec[k][j + 1]; return 1; }
    return 0;
}
void *STD AddVectoredExceptionHandler(u32 first, VEC f) { return vec_add(0, first, f); }
void *STD AddVectoredContinueHandler(u32 first, VEC f) { return vec_add(1, first, f); }
u32 STD RemoveVectoredExceptionHandler(void *h) { return vec_del(0, h); }
u32 STD RemoveVectoredContinueHandler(void *h) { return vec_del(1, h); }

void STD USED raise_noncont(REC *prev, u32 code);
static s32 STD RtlDispatchException_(REC *r, CTX *c) {
    FRAME *f = (FRAME *)fsr(0), *nested = 0, *disp;
    u32 lo = fsr(8), hi = fsr(4), guard = 0;
    while (f != (FRAME *)-1) {
        if ((u32)f < lo || (u32)f + 8 > hi || (u32)f & 3 || ++guard > 100000) { r->flags |= STACK_BAD; break; }
        disp = 0;
        s32 v = call_handler(r, f, c, &disp, f->handler, (void *)nested_guard);
        if (f == nested) { r->flags &= ~NESTED; nested = 0; }
        if (v == 0) { if (r->flags & NONCONT) raise_noncont(r, 0xc0000025); return 1; }
        if (v == 2) { r->flags |= NESTED; if (disp > nested) nested = disp; }
        else if (v != 1) raise_noncont(r, 0xc0000026);
        f = f->prev;
    }
    return 0;
}

typedef s32 (STD *FILTER)(PTRS *);
static FILTER top_filter;
FILTER STD SetUnhandledExceptionFilter(FILTER f) { FILTER o = top_filter; top_filter = f; return o; }
s32 STD UnhandledExceptionFilter(PTRS *p) {
    if (top_filter) { s32 v = top_filter(p); if (v) return v; }
    HOSTCALL(4, p->rec, 0, p->ctx);
    return 1;
}
static s32 STD USED dispatch(REC *r, CTX *c) {
    if (run_vectored(0, r, c) || RtlDispatchException_(r, c)) { run_vectored(1, r, c); return 1; }
    PTRS p = { r, c };
    if (UnhandledExceptionFilter(&p) == -1) return 1;
    HOSTCALL(4, r, 0, c);
    return 0;
}
static void STD USED dispatch_go(REC *r, CTX *c) { dispatch(r, c); HOSTCALL(2, c, 0, 0); for (;;) ; }
/* 系统代码里的异常，由主程序作为回调调用 */
s32 STD DispatchNative(REC *r, CTX *c) { return dispatch(r, c); }

NAKED void KiUserExceptionDispatcher(void) { __asm__("mov 4(%esp), %ecx\n mov (%esp), %eax\n push %ecx\n push %eax\n call _dispatch_go@8\n int3"); }
/* 在栈上取当前寄存器的完整上下文，eip/esp 改成返回到调用者之后的样子；POP = 参数字节数 */
#define CAPTURE(POP) \
    " push %eax\n lea -0x2cc(%esp), %esp\n mov %esp, %eax\n" HOST(5) \
    " mov 0x2cc(%esp), %eax\n mov %eax, 0xb0(%esp)\n mov 0x2d0(%esp), %eax\n mov %eax, 0xb8(%esp)\n" \
    " lea 0x2d4+" S(POP) "(%esp), %eax\n mov %eax, 0xc4(%esp)\n"
NAKED void STD RtlRaiseException(REC *r) {
    __asm__(CAPTURE(4) " mov 0x2d4(%esp), %eax\n mov 0xb8(%esp), %ecx\n mov %ecx, 12(%eax)\n mov %esp, %ecx\n push %ecx\n push %eax\n call _dispatch_go@8\n int3");
}
NAKED void STD NtRaiseException(REC *r, CTX *c, u32 first) { __asm__("mov 4(%esp), %eax\n mov 8(%esp), %ecx\n push %ecx\n push %eax\n call _dispatch_go@8\n int3"); }
void STD RaiseException(u32 code, u32 flags, u32 n, const u32 *a) {
    REC r;
    r.code = code; r.flags = flags & NONCONT; r.next = 0; r.n = a ? n > 15 ? 15 : n : 0; r.addr = (void *)RaiseException;
    for (u32 k = 0; k < r.n; k++) r.p[k] = a[k];
    RtlRaiseException(&r);
}
void STD USED raise_noncont(REC *prev, u32 code) {
    REC r;
    memset(&r, 0, sizeof r);
    r.code = code; r.flags = NONCONT; r.next = prev;
    RtlRaiseException(&r);
}
NAKED void STD RtlCaptureContext(CTX *c) {
    __asm__(CAPTURE(4) " push %esi\n push %edi\n push %ecx\n pushf\n lea 16(%esp), %esi\n mov 0x2d4+16(%esp), %edi\n mov $0xb3, %ecx\n cld\n rep movsl\n popf\n pop %ecx\n pop %edi\n pop %esi\n"
            " lea 0x2cc(%esp), %esp\n pop %eax\n ret $4");
}
u32 STD NtContinue(CTX *c, u32 alert) { HOSTCALL(2, c, 0, 0); return 0; }

static u32 STD USED unwind(FRAME *target, REC *r, CTX *c) {
    REC own;
    if (!r) { memset(&own, 0, sizeof own); own.code = 0xc0000027; own.addr = (void *)c->eip; r = &own; }
    r->flags |= UNWINDING | (target ? 0 : EXIT_UNWIND);
    FRAME *f = (FRAME *)fsr(0), *disp;
    u32 lo = fsr(8), hi = fsr(4);
    while (f != (FRAME *)-1 && f != target) {
        if (target && f > target) raise_noncont(r, 0xc0000029);
        if ((u32)f < lo || (u32)f + 8 > hi || (u32)f & 3) raise_noncont(r, 0xc0000028);
        disp = 0;
        s32 v = call_handler(r, f, c, &disp, f->handler, (void *)unwind_guard);
        if (v == 3) f = disp; else if (v != 1) raise_noncont(r, 0xc0000026);
        fsw(0, (u32)f->prev);
        f = f->prev;
    }
    HOSTCALL(3, target ? target : (FRAME *)c->esp, 0, 0);
    return 0;
}
/* RtlUnwind(target, ip, rec, value) */
NAKED void STD RtlUnwind(FRAME *t, void *ip, REC *r, u32 v) {
    __asm__(CAPTURE(16) " mov 0x2e0(%esp), %eax\n mov %eax, 0xb0(%esp)\n mov %esp, %eax\n push %ecx\n push %edx\n push %eax\n push 0x2dc+12(%esp)\n push 0x2d4+16(%esp)\n call _unwind@12\n"
            " pop %edx\n pop %ecx\n lea 0x2d0(%esp), %esp\n mov 16(%esp), %eax\n ret $16");
}

/* ---------------------------------------------------------------- 原子操作：ARM 版 kernel32 不导出这些 */
s32 STD InterlockedIncrement(s32 volatile *p) { return __sync_add_and_fetch(p, 1); }
s32 STD InterlockedDecrement(s32 volatile *p) { return __sync_sub_and_fetch(p, 1); }
s32 STD InterlockedExchange(s32 volatile *p, s32 v) { __asm__ volatile("xchg %0, (%1)" : "+r"(v) : "r"(p) : "memory"); return v; }
s32 STD InterlockedExchangeAdd(s32 volatile *p, s32 v) { return __sync_fetch_and_add(p, v); }
s32 STD InterlockedCompareExchange(s32 volatile *p, s32 v, s32 old) { return __sync_val_compare_and_swap(p, old, v); }
NAKED s64 STD InterlockedCompareExchange64(s64 volatile *p, s64 v, s64 old) {
    __asm__("push %ebx\n push %esi\n mov 12(%esp), %esi\n mov 16(%esp), %ebx\n mov 20(%esp), %ecx\n mov 24(%esp), %eax\n mov 28(%esp), %edx\n lock cmpxchg8b (%esi)\n pop %esi\n pop %ebx\n ret $20");
}

/* ---------------------------------------------------------------- 64 位运算辅助（ntdll 导出，编译器也会用） */
static u64 USED udm(u64 n, u64 d, u64 *rem) {
    u64 q = 0, r = 0;
    for (int k = 0; k < 64; k++) { r = r << 1 | n >> 63; n <<= 1; q <<= 1; if (r >= d) { r -= d; q |= 1; } }
    if (rem) *rem = r;
    return q;
}
static u64 USED c_udiv(u64 a, u64 b) { return udm(a, b, 0); }
static u64 USED c_urem(u64 a, u64 b) { u64 r; udm(a, b, &r); return r; }
static s64 USED c_sdiv(s64 a, s64 b) { u64 q = udm(a < 0 ? -(u64)a : (u64)a, b < 0 ? -(u64)b : (u64)b, 0); return (a < 0) != (b < 0) ? -(s64)q : (s64)q; }
static s64 USED c_srem(s64 a, s64 b) { u64 r; udm(a < 0 ? -(u64)a : (u64)a, b < 0 ? -(u64)b : (u64)b, &r); return a < 0 ? -(s64)r : (s64)r; }
#define WRAP(name, impl) NAKED void name(void) { __asm__("push 16(%esp)\n push 16(%esp)\n push 16(%esp)\n push 16(%esp)\n call _" #impl "\n add $16, %esp\n ret $16"); }
WRAP(_aulldiv, c_udiv) WRAP(_aullrem, c_urem) WRAP(_alldiv, c_sdiv) WRAP(_allrem, c_srem)
NAKED void _allmul(void) { __asm__("mov 4(%esp), %eax\n mull 12(%esp)\n push %eax\n mov 8+4(%esp), %eax\n imul 12+4(%esp), %eax\n add %eax, %edx\n mov 4+4(%esp), %eax\n imul 16+4(%esp), %eax\n add %eax, %edx\n pop %eax\n ret $16"); }
NAKED void _allshl(void) { __asm__("cmp $64, %cl\n jae 2f\n cmp $32, %cl\n jae 1f\n shld %cl, %eax, %edx\n shl %cl, %eax\n ret\n1: mov %eax, %edx\n xor %eax, %eax\n and $31, %cl\n shl %cl, %edx\n ret\n2: xor %eax, %eax\n xor %edx, %edx\n ret"); }
NAKED void _aullshr(void) { __asm__("cmp $64, %cl\n jae 2f\n cmp $32, %cl\n jae 1f\n shrd %cl, %edx, %eax\n shr %cl, %edx\n ret\n1: mov %edx, %eax\n xor %edx, %edx\n and $31, %cl\n shr %cl, %eax\n ret\n2: xor %eax, %eax\n xor %edx, %edx\n ret"); }
NAKED void _allshr(void) { __asm__("cmp $64, %cl\n jae 2f\n cmp $32, %cl\n jae 1f\n shrd %cl, %edx, %eax\n sar %cl, %edx\n ret\n1: mov %edx, %eax\n sar $31, %edx\n and $31, %cl\n sar %cl, %eax\n ret\n2: sar $31, %edx\n mov %edx, %eax\n ret"); }
NAKED void _chkstk(void) { __asm__("push %ecx\n lea 8(%esp), %ecx\n1: cmp $0x1000, %eax\n jb 2f\n sub $0x1000, %ecx\n testl %eax, (%ecx)\n sub $0x1000, %eax\n jmp 1b\n2: sub %eax, %ecx\n testl %eax, (%ecx)\n mov %esp, %eax\n mov %ecx, %esp\n mov (%eax), %ecx\n mov 4(%eax), %eax\n push %eax\n ret"); }

/* ---------------------------------------------------------------- wsprintf 一族（上限 1024 个字符） */
static u32 fmt(void *out, u32 max, const void *f, const u8 *ap, int wide, int counted) {
    wchar *w = out;
    char *a = out;
    u32 n = 0, i = 0;
#define CH(k) (wide ? ((const wchar *)f)[k] : (u32)((const u8 *)f)[k])
#define PUT(c) do { if (n < max) { if (wide) w[n] = (wchar)(c); else a[n] = (char)(c); n++; } } while (0)
#define ARG(T) (ap += sizeof(T), *(const T *)(ap - sizeof(T)))
    for (;;) {
        u32 c = CH(i);
        if (!c) break;
        i++;
        if (c != '%') { PUT(c); continue; }
        u32 left = 0, alt = 0, zero = 0, width = 0, prec = ~0u, sz = 0;
        for (;; i++) { c = CH(i); if (c == '-') left = 1; else if (c == '#') alt = 1; else if (c == '0') zero = 1; else if (c != '+' && c != ' ') break; }
        if (c == '*') { width = ARG(u32); c = CH(++i); } else while ((c = CH(i)) >= '0' && c <= '9') { width = width * 10 + c - '0'; i++; }
        if (c == '.') { prec = 0; i++; if (CH(i) == '*') { prec = ARG(u32); i++; } else while ((c = CH(i)) >= '0' && c <= '9') { prec = prec * 10 + c - '0'; i++; } c = CH(i); }
        if (c == 'l') { sz = 'l'; c = CH(++i); if (c == 'l') { sz = 'L'; c = CH(++i); } } else if (c == 'h') { sz = 'h'; c = CH(++i); } else if (c == 'w') { sz = 'l'; c = CH(++i); }
        else if (c == 'I') { if (CH(i + 1) == '6' && CH(i + 2) == '4') { sz = 'L'; i += 3; } else if (CH(i + 1) == '3' && CH(i + 2) == '2') i += 3; else i++; c = CH(i); }
        if (!c) break;
        i++;
        char num[40];
        u32 len = 0, pre = 0, upper = 0, base = 0, neg = 0;
        u64 v = 0;
        const void *s = num;
        int sw = 0;
        switch (c) {
        case 'c': case 'C': { int ww = c == 'c' ? (wide ? sz != 'h' : sz == 'l') : (wide ? sz == 'l' : sz != 'h'); u32 x = ARG(u32); num[0] = (char)x; num[1] = ww ? (char)(x >> 8) : 0; sw = ww; len = 1; break; }
        case 's': case 'S':
            sw = c == 's' ? (wide ? sz != 'h' : sz == 'l') : (wide ? sz == 'l' : sz != 'h');
            s = ARG(const void *);
            if (!s) { s = "(null)"; sw = 0; }
            while (len < prec && (sw ? ((const wchar *)s)[len] : ((const u8 *)s)[len])) len++;
            zero = 0;
            break;
        case 'd': case 'i': v = sz == 'L' ? ARG(u64) : (u64)(s64)ARG(s32); if ((s64)v < 0) { neg = 1; v = -v; } base = 10; break;
        case 'u': v = sz == 'L' ? ARG(u64) : ARG(u32); base = 10; break;
        case 'p': width = 8; zero = 1; upper = 1; v = ARG(u32); base = 16; break;
        case 'X': upper = 1; /* fallthrough */
        case 'x': v = sz == 'L' ? ARG(u64) : ARG(u32); base = 16; pre = alt; break;
        default: PUT(c); continue;
        }
        if (base) {
            char t[24];
            u32 k = 0;
            do {
                u32 dg;
                if (base == 16) { dg = (u32)v & 15; v >>= 4; }
                else if (!(v >> 32)) { u32 x = (u32)v; dg = x % 10; v = x / 10; }
                else { u64 r; v = udm(v, 10, &r); dg = (u32)r; }
                t[k++] = (char)(dg < 10 ? '0' + dg : (upper ? 'A' : 'a') + dg - 10);
            } while (v);
            while (prec != ~0u && k < prec && k < 23) t[k++] = '0';
            while (k) num[len++] = t[--k];
        }
        u32 total = len + neg + 2 * pre;
        if (!left && !zero) while (width > total) { PUT(' '); width--; }
        if (neg) PUT('-');
        if (pre) { PUT('0'); PUT(upper ? 'X' : 'x'); }
        if (!left && zero) while (width > total) { PUT('0'); width--; }
        for (u32 k = 0; k < len; k++) { u32 x = sw ? ((const wchar *)s)[k] : ((const u8 *)s)[k]; PUT(x); }
        if (left) while (width > total) { PUT(' '); width--; }
    }
    if (wide) w[n < max ? n : max - 1] = 0; else a[n < max ? n : max - 1] = 0;
    return counted && n >= max ? (u32)-1 : n;
}
s32 STD wvsprintfA(char *o, const char *f, const u8 *ap) { return (s32)fmt(o, 1024, f, ap, 0, 0); }
s32 STD wvsprintfW(wchar *o, const wchar *f, const u8 *ap) { return (s32)fmt(o, 1024, f, ap, 1, 0); }
s32 wsprintfA(char *o, const char *f, ...) { return (s32)fmt(o, 1024, f, (const u8 *)(&f + 1), 0, 0); }
s32 wsprintfW(wchar *o, const wchar *f, ...) { return (s32)fmt(o, 1024, f, (const u8 *)(&f + 1), 1, 0); }
s32 STD wvnsprintfA(char *o, s32 n, const char *f, const u8 *ap) { return n > 0 ? (s32)fmt(o, (u32)n, f, ap, 0, 1) : -1; }
s32 STD wvnsprintfW(wchar *o, s32 n, const wchar *f, const u8 *ap) { return n > 0 ? (s32)fmt(o, (u32)n, f, ap, 1, 1) : -1; }
s32 wnsprintfA(char *o, s32 n, const char *f, ...) { return n > 0 ? (s32)fmt(o, (u32)n, f, (const u8 *)(&f + 1), 0, 1) : -1; }
s32 wnsprintfW(wchar *o, s32 n, const wchar *f, ...) { return n > 0 ? (s32)fmt(o, (u32)n, f, (const u8 *)(&f + 1), 1, 1) : -1; }
u32 DbgPrint(const char *f, ...) { char b[600]; fmt(b, 600, f, (const u8 *)(&f + 1), 0, 0); HOSTCALL(6, b, 0, 0); return 0; }

/* ---------------------------------------------------------------- 调用极频繁的小函数：留在 x86 一侧做，不用切换到系统代码 */
/* 线程块里的错误码、线程号、线程槽和系统的保持一致：调系统函数前后主程序会同步错误码，TlsAlloc、TlsSetValue 两边都写 */
u32 SlowPaths[8];                                          /* 载入时填好的系统函数入口，顺序见 loader.c */
#define HC_TLSGET 7
u32 STD GetLastError(void) { return fsr(0x34); }
void STD SetLastError(u32 e) { fsw(0x34, e); }
u32 STD GetCurrentThreadId(void) { return fsr(0x24); }
u32 STD GetCurrentProcessId(void) { return fsr(0x20); }
u32 STD TlsGetValue(u32 k) {
    u32 r;
    if (k < 64) { fsw(0x34, 0); return fsr(0xe10 + 4 * k); }
    __asm__ volatile(HOST(HC_TLSGET) : "=a"(r) : "a"(k) : "ecx", "edx", "memory");
    return r;
}
static inline u32 cas32(volatile u32 *p, u32 old, u32 val) { u32 r; __asm__ volatile("lock cmpxchgl %2, %1" : "=a"(r), "+m"(*p) : "r"(val), "0"(old) : "memory", "cc"); return r; }
/* 没人争用时直接改锁字，和系统自己的做法一样；其余情况原样交给系统 */
typedef struct { u32 debug; volatile u32 lock; s32 rec; u32 owner, sem, spin; } CS;
u32 STD EnterCriticalSection(CS *c) {
    u32 me = fsr(0x24);
    if (cas32(&c->lock, ~0u, ~1u) == ~0u) { c->owner = me; c->rec = 1; return 0; }
    if (c->owner == me) { c->rec++; return 0; }
    return ((u32 (STD *)(CS *))SlowPaths[0])(c);
}
u32 STD LeaveCriticalSection(CS *c) {
    if (c->rec != 1) { c->rec--; return 0; }
    u32 me = c->owner;
    c->rec = 0; c->owner = 0;
    if (cas32(&c->lock, ~1u, ~0u) == ~1u) return 0;
    c->rec = 1; c->owner = me;                             /* 有人在等：锁还是自己的，恢复原样再交给系统 */
    return ((u32 (STD *)(CS *))SlowPaths[1])(c);
}
u32 STD TryAcquireSRWLockExclusive(volatile u32 *l) {
    for (;;) { u32 v = *l; if (v & 1) return 0; if (cas32(l, v, v | 1) == v) return 1; }
}
void STD AcquireSRWLockExclusive(volatile u32 *l) { if (cas32(l, 0, 1)) ((void (STD *)(volatile u32 *))SlowPaths[2])(l); }
void STD ReleaseSRWLockExclusive(volatile u32 *l) { if (cas32(l, 1, 0) != 1) ((void (STD *)(volatile u32 *))SlowPaths[3])(l); }

/* 本机安装的 Wine 运行库会引用这几个调试函数 */
u8 __wine_dbg_get_channel_flags(void *ch) { return 0; }
s32 __wine_dbg_header(u32 cls, void *ch, const char *fn) { return -1; }
s32 __wine_dbg_output(const char *s) { HOSTCALL(6, s, 0, 0); return 0; }
const char *__wine_dbg_strdup(const char *s) { static char b[8][300]; static u32 n; char *d = b[n++ & 7]; u32 k; for (k = 0; s[k] && k < 299; k++) d[k] = s[k]; d[k] = 0; return d; }
s32 STD __wine_dbg_write(const char *s, u32 n) { return (s32)n; }

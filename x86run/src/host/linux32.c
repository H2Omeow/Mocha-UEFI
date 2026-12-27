#include "linux32.h"

void *memcpy(void *d, const void *s, size_t n) { u8 *a = d; const u8 *b = s; while (n--) { *a++ = *b++; __asm__ volatile(""); } return d; }
void *memmove(void *d, const void *s, size_t n) {
    u8 *a = d; const u8 *b = s;
    if (a <= b || a >= b + n) return memcpy(d, s, n);
    while (n--) { a[n] = b[n]; __asm__ volatile(""); }
    return d;
}
void *memset(void *d, int c, size_t n) { u8 *a = d; while (n--) { *a++ = (u8)c; __asm__ volatile(""); } return d; }
int memcmp(const void *a, const void *b, size_t n) { const u8 *x = a, *y = b; for (; n; n--, x++, y++) if (*x != *y) return *x - *y; return 0; }

/* 编译器可能用到的除法辅助（没有 compiler-rt） */
static u64 udm(u64 n, u64 d, u64 *rem) {
    u64 q = 0, r = 0;
    for (int k = 63; k >= 0; k--) { r = r << 1 | (n >> k & 1); if (r >= d) { r -= d; q |= 1ull << k; } }
    if (rem) *rem = r;
    return q;
}
#if defined(__i386__)
u64 __udivdi3(u64 a, u64 b) { return udm(a, b, 0); }
u64 __umoddi3(u64 a, u64 b) { u64 r; udm(a, b, &r); return r; }
#else
u32 __aeabi_uidiv(u32 n, u32 d) {
    u32 q = 0, r = 0;
    for (int k = 31; k >= 0; k--) { r = r << 1 | (n >> k & 1); if (r >= d) { r -= d; q |= 1u << k; } }
    return q;
}
s32 __aeabi_idiv(s32 a, s32 b) { u32 q = __aeabi_uidiv(a < 0 ? -(u32)a : (u32)a, b < 0 ? -(u32)b : (u32)b); return (a < 0) != (b < 0) ? -(s32)q : (s32)q; }
u64 __aeabi_uidivmod(u32 n, u32 d) { u32 q = __aeabi_uidiv(n, d); return q | (u64)(n - q * d) << 32; }
u64 __aeabi_idivmod(s32 n, s32 d) { s32 q = __aeabi_idiv(n, d); return (u32)q | (u64)(u32)(n - q * d) << 32; }
void __aeabi_memcpy(void *d, const void *s, size_t n) { memcpy(d, s, n); }
void __aeabi_memcpy4(void *d, const void *s, size_t n) { memcpy(d, s, n); }
void __aeabi_memcpy8(void *d, const void *s, size_t n) { memcpy(d, s, n); }
void __aeabi_memmove(void *d, const void *s, size_t n) { memmove(d, s, n); }
void __aeabi_memmove4(void *d, const void *s, size_t n) { memmove(d, s, n); }
void __aeabi_memset(void *d, size_t n, int c) { memset(d, c, n); }
void __aeabi_memset4(void *d, size_t n, int c) { memset(d, c, n); }
void __aeabi_memset8(void *d, size_t n, int c) { memset(d, c, n); }
void __aeabi_memclr(void *d, size_t n) { memset(d, 0, n); }
void __aeabi_memclr4(void *d, size_t n) { memset(d, 0, n); }
void __aeabi_memclr8(void *d, size_t n) { memset(d, 0, n); }
#endif

static char buf[4096];
static u32 len;
static void out(char c) { buf[len++] = c; if (len == sizeof buf || c == '\n') { sys_write(1, buf, len); len = 0; } }
void print(const char *f, ...) {
    __builtin_va_list ap;
    __builtin_va_start(ap, f);
    for (; *f; f++) {
        if (*f != '%') { out(*f); continue; }
        u32 w = 0, ll = 0;
        char pad = ' ';
        f++;
        if (*f == '0') { pad = '0'; f++; }
        while (*f >= '0' && *f <= '9') w = w * 10 + (u32)(*f++ - '0');
        if (*f == 'l') { ll = 1; f++; }
        if (*f == 's') { const char *s = __builtin_va_arg(ap, const char *); u32 n = 0; while (*s) { out(*s++); n++; } while (n++ < w) out(' '); continue; }
        if (*f == 'c') { out((char)__builtin_va_arg(ap, int)); continue; }
        if (*f == '%') { out('%'); continue; }
        u64 v = ll ? __builtin_va_arg(ap, u64) : __builtin_va_arg(ap, u32);
        char t[24];
        u32 n = 0, neg = 0;
        if (*f == 'd' && !ll && (s32)v < 0) { neg = 1; v = (u32)-(s32)v; }
        if (*f == 'x') do { t[n++] = "0123456789abcdef"[v & 15]; v >>= 4; } while (v);
        else do { u64 r; v = udm(v, 10, &r); t[n++] = (char)('0' + r); } while (v);
        if (neg) t[n++] = '-';
        for (u32 k = n; k < w; k++) out(pad);
        while (n) out(t[--n]);
    }
    __builtin_va_end(ap);
    if (len) { sys_write(1, buf, len); len = 0; }
}
u32 now_us(void) { s32 t[2]; sys6(NR_clock_gettime, 1, (u32)(uptr)t, 0, 0, 0, 0); return (u32)t[0] * 1000000u + (u32)t[1] / 1000u; }
void clear_cache(void *a, void *b) {
#if defined(__arm__)
    sys6(0xf0002, (u32)(uptr)a, (u32)(uptr)b, 0, 0, 0, 0);
#else
    (void)a; (void)b;
#endif
}
u64 x86_rdtsc(void) { return (u64)now_us() * 1000; }

extern int main(int argc, char **argv);
__attribute__((used, noreturn)) void start_c(u32 *sp) { sys_exit(main((int)sp[0], (char **)(sp + 1))); for (;;) ; }
#if defined(__i386__)
__asm__(".globl _start\n_start: mov %esp, %eax\n and $-16, %esp\n sub $12, %esp\n push %eax\n call start_c\n");
#else
__asm__(".syntax unified\n.thumb\n.globl _start\n.type _start,%function\n.thumb_func\n_start: mov r0, sp\n bic r1, r0, #7\n mov sp, r1\n bl start_c\n");
#endif

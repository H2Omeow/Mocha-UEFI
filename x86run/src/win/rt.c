/* 运行时辅助：没有 C 运行库，需要的东西都在这里。 */
#include "x86run.h"

HANDLE g_log;
u32 g_trace;
static void *log_lock;

void *memcpy(void *d, const void *s, size_t n) {
    u8 *a = d; const u8 *b = s;
    if (n >= 16 && !(((uptr)a ^ (uptr)b) & 3)) {
        while ((uptr)a & 3) { *a++ = *b++; n--; }
        u32 *x = (u32 *)a; const u32 *y = (const u32 *)b;
        for (; n >= 16; n -= 16, x += 4, y += 4) { u32 p = y[0], q = y[1], r = y[2], w = y[3]; x[0] = p; x[1] = q; x[2] = r; x[3] = w; }
        a = (u8 *)x; b = (const u8 *)y;
    }
    while (n--) { *a++ = *b++; __asm__ volatile(""); }
    return d;
}
void *memmove(void *d, const void *s, size_t n) {
    u8 *a = d; const u8 *b = s;
    if (a <= b || a >= b + n) return memcpy(d, s, n);
    while (n--) { a[n] = b[n]; __asm__ volatile(""); }
    return d;
}
void *memset(void *d, int c, size_t n) {
    u8 *a = d;
    u32 v = (u8)c * 0x01010101u;
    while (n && (uptr)a & 3) { *a++ = (u8)c; n--; }
    for (; n >= 4; n -= 4, a += 4) { *(volatile u32 *)a = v; }
    while (n--) { *a++ = (u8)c; __asm__ volatile(""); }
    return d;
}
int memcmp(const void *a, const void *b, size_t n) {
    const u8 *x = a, *y = b;
    for (; n; n--, x++, y++) if (*x != *y) return *x - *y;
    return 0;
}

/* 64 位除法辅助；汇编包装在 rtarm.S */
u64 rt_udivmod64(u64 n, u64 d, u64 *rem) {
    u64 q = 0, r = 0;
    if (!(n >> 32) && !(d >> 32)) { u32 a = (u32)n, b = (u32)d, x = a / b; *rem = a - x * b; return x; }
    int k = 63 - __builtin_clzll(n | 1);
    for (; k >= 0; k--) { r = r << 1 | (n >> k & 1); if (r >= d) { r -= d; q |= 1ull << k; } }
    *rem = r;
    return q;
}
s64 rt_sdivmod64(s64 n, s64 d, s64 *rem) {
    u64 r, q = rt_udivmod64(n < 0 ? -(u64)n : (u64)n, d < 0 ? -(u64)d : (u64)d, &r);
    *rem = n < 0 ? -(s64)r : (s64)r;
    return (n < 0) != (d < 0) ? -(s64)q : (s64)q;
}

void *alloc(u32 n) {
    void *p = HeapAlloc(GetProcessHeap(), 8, n);
    if (!p) die(ERROR_NOT_ENOUGH_MEMORY, "内存不够");
    return p;
}
void release(void *p) { if (p) HeapFree(GetProcessHeap(), 0, p); }

u32 wlen(const wchar *s) { u32 n = 0; while (s[n]) n++; return n; }
u32 slen(const char *s) { u32 n = 0; while (s[n]) n++; return n; }
wchar lower(wchar c) { return c >= 'A' && c <= 'Z' ? c + 32 : c; }
int wicmp(const wchar *a, const wchar *b) { while (*a && lower(*a) == lower(*b)) { a++; b++; } return lower(*a) - lower(*b); }
int scmp(const char *a, const char *b) { while (*a && *a == *b) { a++; b++; } return (u8)*a - (u8)*b; }
int sicmp(const char *a, const char *b) { while (*a && lower((u8)*a) == lower((u8)*b)) { a++; b++; } return lower((u8)*a) - lower((u8)*b); }
void wcpy(wchar *d, const wchar *s, u32 max) { u32 n = 0; for (; s[n] && n + 1 < max; n++) d[n] = s[n]; d[n] = 0; }
void wcat(wchar *d, const wchar *s, u32 max) { u32 n = wlen(d); wcpy(d + n, s, max - n); }
void widen(wchar *d, const char *s, u32 max) { if (!MultiByteToWideChar(CP_ACP, 0, s, -1, d, (int)max)) d[max - 1] = 0; }
void narrow(char *d, const wchar *s, u32 max) { if (!WideCharToMultiByte(CP_ACP, 0, s, -1, d, (int)max, 0, 0)) d[max - 1] = 0; }
const wchar *base_name(const wchar *p) { const wchar *b = p; for (; *p; p++) if (*p == '\\' || *p == '/' || *p == ':') b = p + 1; return b; }
wchar *wdup(const wchar *s) { u32 n = wlen(s) + 1; wchar *d = alloc(n * 2); memcpy(d, s, n * 2); return d; }

/* UTF-8 输出到 buf，返回长度 */
static u32 format(char *buf, u32 max, const char *f, __builtin_va_list ap) {
    u32 n = 0;
#define OUT(ch) do { char c_ = (char)(ch); if (n + 1 < max) buf[n++] = c_; } while (0)      /* 写满了也要算 ch：它常带着 s++、--k */
    for (; *f; f++) {
        if (*f != '%') { OUT(*f); continue; }
        u32 w = 0;
        char pad = ' ';
        f++;
        if (*f == '0') { pad = '0'; f++; }
        while (*f >= '0' && *f <= '9') w = w * 10 + (u32)(*f++ - '0');
        if (*f == 's') { const char *s = __builtin_va_arg(ap, const char *); if (!s) s = "(null)"; while (*s) OUT(*s++); continue; }
        if (*f == 'S') {
            const wchar *s = __builtin_va_arg(ap, const wchar *);
            if (!s) s = L"(null)";
            for (; *s; s++) {
                u32 c = *s;
                if (c >= 0xd800 && c < 0xdc00 && s[1] >= 0xdc00 && s[1] < 0xe000) { c = 0x10000 + ((c - 0xd800) << 10) + (*++s - 0xdc00u); OUT(0xf0 | c >> 18); OUT(0x80 | (c >> 12 & 63)); OUT(0x80 | (c >> 6 & 63)); OUT(0x80 | (c & 63)); }
                else if (c < 0x80) OUT(c);
                else if (c < 0x800) { OUT(0xc0 | c >> 6); OUT(0x80 | (c & 63)); }
                else { OUT(0xe0 | c >> 12); OUT(0x80 | (c >> 6 & 63)); OUT(0x80 | (c & 63)); }
            }
            continue;
        }
        if (*f == 'c') { OUT(__builtin_va_arg(ap, int)); continue; }
        if (*f == '%') { OUT('%'); continue; }
        u32 v = __builtin_va_arg(ap, u32), k = 0, neg = 0;
        char t[12];
        if (*f == 'd' && (s32)v < 0) { neg = 1; v = -v; }
        if (*f == 'x') do { t[k++] = "0123456789abcdef"[v & 15]; v >>= 4; } while (v);
        else do { t[k++] = (char)('0' + v % 10); v /= 10; } while (v);
        if (neg) t[k++] = '-';
        for (u32 j = k; j < w; j++) OUT(pad);
        while (k) OUT(t[--k]);
    }
#undef OUT
    buf[n] = 0;
    return n;
}

void log_text(const char *f, ...) {
    char buf[2400];
    __builtin_va_list ap;
    u32 err = GetLastError(), k;
    u32 n = 0;
    buf[n++] = '[';
    for (int s = 12; s >= 0; s -= 4) buf[n++] = "0123456789abcdef"[GetCurrentThreadId() >> s & 15];
    static u32 t0;                                         /* 线程号后面是从第一条日志算起的秒数 */
    u32 now = GetTickCount();
    if (!t0) t0 = now;
    now = (now - t0) / 100;
    buf[n++] = ' ';
    for (u32 d = 10000; d; d /= 10) if (now >= d || d <= 10) { if (d == 1) buf[n++] = '.'; buf[n++] = (char)('0' + now / d % 10); }
    buf[n++] = ']'; buf[n++] = ' ';
    __builtin_va_start(ap, f);
    n += format(buf + n, sizeof buf - n - 2, f, ap);
    __builtin_va_end(ap);
    buf[n++] = '\r'; buf[n++] = '\n';
    AcquireSRWLockExclusive(&log_lock);
    WriteFile(g_log, buf, n, &k, 0);
    ReleaseSRWLockExclusive(&log_lock);
    SetLastError(err);
}

void die(u32 code, const char *f, ...) {
    static char buf[1500];
    static wchar w[1500];
    __builtin_va_list ap;
    __builtin_va_start(ap, f);
    u32 n = format(buf, sizeof buf - 3, f, ap), k;
    __builtin_va_end(ap);
    if (g_log) log_text("结束：%s", buf);
    MultiByteToWideChar(65001, 0, buf, -1, w, ARRAY_SIZE(w));
    HANDLE e = GetStdHandle((u32)-12);
    if (GetConsoleWindow() && e && e != INVALID_HANDLE) {
        wchar *msg = w;
        if (GetConsoleMode(e, &k)) { WriteConsoleW(e, L"x86run: ", 8, &k, 0); WriteConsoleW(e, msg, wlen(msg), &k, 0); WriteConsoleW(e, L"\r\n", 2, &k, 0); }
        else { buf[n++] = '\r'; buf[n++] = '\n'; WriteFile(e, "x86run: ", 8, &k, 0); WriteFile(e, buf, n, &k, 0); }
    } else {
        HANDLE u = LoadLibraryExW(L"user32.dll", 0, 0x800);
        s32 (*box)(HANDLE, const wchar *, const wchar *, u32) = u ? (s32 (*)(HANDLE, const wchar *, const wchar *, u32))GetProcAddress(u, "MessageBoxW") : 0;
        if (box) box(0, w, L"x86run", 0x10010);
    }
    TerminateProcess(CURRENT_PROCESS, code);
    for (;;) ;
}
void lock_log(int on) { if (on) AcquireSRWLockExclusive(&log_lock); else ReleaseSRWLockExclusive(&log_lock); }

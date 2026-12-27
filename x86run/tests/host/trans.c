/* 超越函数精度：和真实 CPU 的 x87 比较，按自变量指数分段列出最大末位差（只有 i386 版）。 */
#include "cpu.h"
#include "linux32.h"
static struct cpu C ALIGNED(16);
static u64 rs = 88172645463325252ull;
static u64 rnd(void) { rs ^= rs << 13; rs ^= rs >> 7; rs ^= rs << 17; return rs; }
static void hw(u32 op, const f80 *x, const f80 *y, f80 *r, f80 *r2) {
    u8 a[10], b[10], o[10], p[10] = { 0 };
    memcpy(a, &x->m, 8); memcpy(a + 8, &x->se, 2); memcpy(b, &y->m, 8); memcpy(b + 8, &y->se, 2);
    __asm__ volatile("fninit; fldt %0; fldt %1" ::"m"(b), "m"(a));
    switch (op) {
    case 0xf0: __asm__ volatile("f2xm1"); break;
    case 0xf1: __asm__ volatile("fyl2x"); break;
    case 0xf2: __asm__ volatile("fptan"); break;
    case 0xf3: __asm__ volatile("fpatan"); break;
    case 0xf9: __asm__ volatile("fyl2xp1"); break;
    case 0xfe: __asm__ volatile("fsin"); break;
    case 0xff: __asm__ volatile("fcos"); break;
    case 0xfb: __asm__ volatile("fsincos"); break;
    }
    __asm__ volatile("fstpt %0" : "=m"(o));
    if (op == 0xfb || op == 0xf2) __asm__ volatile("fstpt %0" : "=m"(p));
    __asm__ volatile("fninit");
    memcpy(&r->m, o, 8); memcpy(&r->se, o + 8, 2); memcpy(&r2->m, p, 8); memcpy(&r2->se, p + 8, 2);
}
static void em(u32 op, const f80 *x, const f80 *y, f80 *r, f80 *r2) {
    u8 code[16] = { 0xd9, (u8)op };
    struct insn i;
    x86_decode(&i, code, 0x1000, 15);
    fpu_init(&C);
    C.top = 6; C.empty[6] = C.empty[7] = 0; C.st[6] = *x; C.st[7] = *y; C.eip = 0x1000;
    x86_fpu(&C, &i);
    *r = C.st[C.top]; *r2 = C.st[(C.top + 1) & 7];
}
static u64 ulps(const f80 *a, const f80 *b) {
    if ((a->se ^ b->se) >> 15) return a->m || b->m ? ~0ull : 0;
    s64 d = (s64)((a->se & 0x7fff) - (b->se & 0x7fff));
    if (d == 0) return a->m > b->m ? a->m - b->m : b->m - a->m;
    if (d == 1 && a->m == 1ull << 63) return ~b->m + 1;
    if (d == -1 && b->m == 1ull << 63) return ~a->m + 1;
    return ~0ull;
}
static u32 lg(u64 v) { u32 n = 0; while (v) { n++; v >>= 1; } return n; }
int main(int argc, char **argv) {
    static const struct { u8 op, two; s8 lo, hi; const char *n; } t[] = {
        { 0xf0, 0, -66, -1, "F2XM1" }, { 0xf1, 0, -10, 10, "FYL2X" }, { 0xf9, 0, -66, -2, "FYL2XP1" }, { 0xf3, 0, -70, 70, "FPATAN" },
        { 0xfe, 0, -66, 62, "FSIN" }, { 0xff, 0, -66, 62, "FCOS" }, { 0xf2, 1, -66, 62, "FPTAN" }, { 0xfb, 1, -66, 62, "FSINCOS" } };
    for (u32 k = 0; k < ARRAY_SIZE(t); k++) {
        u64 worst = 0;
        print("%s:", t[k].n);
        for (s32 e = t[k].lo; e <= t[k].hi; e++) {
            u64 mx = 0;
            f80 bx = { 0 }, by = { 0 }, br = { 0 }, bh = { 0 };
            for (u32 n = 0; n < 3000; n++) {
                f80 x = { rnd() | 1ull << 63, (u16)(16383 + e), { 0 } }, y = { 1ull << 63, 16383, { 0 } }, h, h2, m, m2;
                if (t[k].op != 0xf1 && (rnd() & 1)) x.se |= 0x8000;
                if (n < 64) x.m = 1ull << 63 | rnd() << 32 << n % 31;
                if (n < 32) { u64 z = 1ull << 63 | (u64)n << 58; x.m = z + (rnd() & 0xfff); }
                if (t[k].op == 0xf3) y.m = rnd() | 1ull << 63;
                hw(t[k].op, &x, &y, &h, &h2); em(t[k].op, &x, &y, &m, &m2);
                u64 d = ulps(&h, &m);
                if (t[k].two) { u64 d2 = ulps(&h2, &m2); if (d2 > d) d = d2; }
                if (d > mx) { mx = d; bx = x; by = y; br = m; bh = h; }
            }
            if (mx > worst) worst = mx;
            if (mx > 2) print(" [e=%d 差2^%d x=%04x:%016lx y=%04x:%016lx 真机 %04x:%016lx 我 %04x:%016lx]\n", e, lg(mx), bx.se, bx.m, by.se, by.m, bh.se, bh.m, br.se, br.m);
        }
        print(" 最大差 %ld ulp\n", worst);
    }
    return 0;
}

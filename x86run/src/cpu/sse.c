/* MMX、SSE、SSE2、SSE3、SSSE3、SSE4.1。整数部分按字节宽度统一写，MMX 用 8 字节，XMM 用 16 字节。 */
#include "cpu.h"
#include "hostfp.h"

enum { NP, P66, PF3, PF2 };
#define FOR(n) for (u32 k = 0; k < (n); k++)
INLINE u32 satu8(s32 v) { return v < 0 ? 0 : v > 255 ? 255 : (u32)v; }
INLINE s32 sats8(s32 v) { return v < -128 ? -128 : v > 127 ? 127 : v; }
INLINE s32 sats16(s32 v) { return v < -32768 ? -32768 : v > 32767 ? 32767 : v; }
INLINE u32 satu16(s32 v) { return v < 0 ? 0 : v > 65535 ? 65535 : (u32)v; }

/* ---- 标量浮点：NaN 按 x86 的规则选操作数，默认 NaN 是负的 ---- */
typedef union { float f; u32 u; } f32u;
typedef union { double d; u64 u; } f64u;
INLINE int nan32(u32 a) { return (a << 1) > 0xff000000u; }
INLINE int nan64(u64 a) { return (a << 1) > 0xffe0000000000000ull; }
static NOINLINE u32 fix32(u32 a, u32 b) { return nan32(a) ? a | 0x400000 : nan32(b) ? b | 0x400000 : 0xffc00000u; }
static NOINLINE u64 fix64(u64 a, u64 b) { return nan64(a) ? a | 1ull << 51 : nan64(b) ? b | 1ull << 51 : 0xfff8000000000000ull; }
/* 0 加 1 乘 2 减 3 小 4 除 5 大（操作码 58 59 5C 5D 5E 5F） */
static u32 op32(struct cpu *c, u32 op, u32 a, u32 b) {
    f32u x, y, r;
    x.u = a; y.u = b;
    switch (op) {
    case 0x58: r.f = x.f + y.f; break;
    case 0x59: r.f = x.f * y.f; break;
    case 0x5c: r.f = x.f - y.f; break;
    case 0x5e: r.f = x.f / y.f; break;
    case 0x5d: if (UNLIKELY(nan32(a) || nan32(b))) { c->mxcsr |= 1; return b; } return x.f < y.f ? a : b;
    case 0x5f: if (UNLIKELY(nan32(a) || nan32(b))) { c->mxcsr |= 1; return b; } return x.f > y.f ? a : b;
    default: r.f = __builtin_sqrtf(y.f); if (UNLIKELY(nan32(r.u))) return fix32(b, b); return r.u;
    }
    if (UNLIKELY(nan32(r.u))) return fix32(a, b);
    return r.u;
}
static u64 op64(struct cpu *c, u32 op, u64 a, u64 b) {
    f64u x, y, r;
    x.u = a; y.u = b;
    switch (op) {
    case 0x58: r.d = x.d + y.d; break;
    case 0x59: r.d = x.d * y.d; break;
    case 0x5c: r.d = x.d - y.d; break;
    case 0x5e: r.d = x.d / y.d; break;
    case 0x5d: if (UNLIKELY(nan64(a) || nan64(b))) { c->mxcsr |= 1; return b; } return x.d < y.d ? a : b;
    case 0x5f: if (UNLIKELY(nan64(a) || nan64(b))) { c->mxcsr |= 1; return b; } return x.d > y.d ? a : b;
    default: r.d = __builtin_sqrt(y.d); if (UNLIKELY(nan64(r.u))) return fix64(b, b); return r.u;
    }
    if (UNLIKELY(nan64(r.u))) return fix64(a, b);
    return r.u;
}
INLINE int snan32(u32 a) { return nan32(a) && !(a & 0x400000); }
INLINE int snan64(u64 a) { return nan64(a) && !(a >> 51 & 1); }
static u32 cmp32(struct cpu *c, u32 p, u32 a, u32 b) {
    f32u x, y;
    x.u = a; y.u = b;
    u32 un = nan32(a) || nan32(b), r;
    if (UNLIKELY(un) && ((p & 3) == 1 || (p & 3) == 2 || snan32(a) || snan32(b))) c->mxcsr |= 1;
    switch (p & 3) { case 0: r = !un && x.f == y.f; break; case 1: r = !un && x.f < y.f; break; case 2: r = !un && x.f <= y.f; break; default: r = un; break; }
    return r ^ (p >> 2 & 1);
}
static u32 cmp64(struct cpu *c, u32 p, u64 a, u64 b) {
    f64u x, y;
    x.u = a; y.u = b;
    u32 un = nan64(a) || nan64(b), r;
    if (UNLIKELY(un) && ((p & 3) == 1 || (p & 3) == 2 || snan64(a) || snan64(b))) c->mxcsr |= 1;
    switch (p & 3) { case 0: r = !un && x.d == y.d; break; case 1: r = !un && x.d < y.d; break; case 2: r = !un && x.d <= y.d; break; default: r = un; break; }
    return r ^ (p >> 2 & 1);
}
static void comi(struct cpu *c, u32 un, u32 eq, u32 lt) {
    c->fz = un | eq ? 0 : 1; c->fs = un ? 0 : 1; c->fc = un | lt ? 0xc0000000u : 0;
}
INLINE u64 s2d(struct cpu *c, u32 a) { f32u x; f64u r; x.u = a; r.d = (double)x.f; if (UNLIKELY(nan32(a))) { if (snan32(a)) c->mxcsr |= 1; return (u64)(a >> 31) << 63 | 0x7ff8000000000000ull | (u64)(a & 0x7fffff) << 29; } return r.u; }
INLINE u32 d2s(struct cpu *c, u64 a) { f64u x; f32u r; x.u = a; if (UNLIKELY(nan64(a))) { if (snan64(a)) c->mxcsr |= 1; return (u32)(a >> 63) << 31 | 0x7fc00000u | (u32)(a >> 29 & 0x7fffff); } r.f = (float)x.d; return r.u; }
INLINE u32 i2s(s32 v) { f32u r; r.f = (float)v; return r.u; }
INLINE u64 i2d(s32 v) { f64u r; r.d = (double)v; return r.u; }

/* 浮点转整数，纯整数算法。rc = 3 截断。越界返回 0x80000000 并置无效。 */
static s32 d2i(struct cpu *c, u64 a, u32 rc) {
    u32 s = (u32)(a >> 63);
    s32 e = (s32)(a >> 52 & 0x7ff) - 1023;
    u64 m = (a & 0xfffffffffffffull) | 1ull << 52, v, frac;
    if (!(a << 1)) return 0;
    if (e > 31) goto bad;
    if (e >= 0) { v = m >> (52 - e); frac = m << (12 + e); }
    else if (e == -1) { v = 0; frac = m << 11; }
    else { v = 0; frac = 1; }
    if (frac) {
        if (rc == 0 ? frac > 1ull << 63 || (frac == 1ull << 63 && (v & 1)) : rc == 1 ? s : rc == 2 ? !s : 0) v++;
    }
    if (v > 0x7fffffffull + s) { bad: c->mxcsr |= 1; return (s32)0x80000000; }
    if (frac) c->mxcsr |= 0x20;
    return s ? -(s32)(u32)v : (s32)(u32)v;
}
INLINE s32 f2i(struct cpu *c, u32 a, u32 rc) { return d2i(c, s2d(c, a), rc); }
/* ROUNDSS/SD 等 */
static u64 roundd(struct cpu *c, u64 a, u32 imm) {
    u32 rc = imm & 4 ? c->mxcsr >> 13 & 3 : imm & 3, s = (u32)(a >> 63);
    s32 e = (s32)(a >> 52 & 0x7ff) - 1023;
    if (nan64(a)) { if (snan64(a)) c->mxcsr |= 1; return a | 1ull << 51; }
    if (e >= 52 || !(a << 1)) return a;
    u64 sign = (u64)s << 63;
    if (e < 0) {
        if (!(imm & 8)) c->mxcsr |= 0x20;
        int up = rc == 0 ? e == -1 && (a << 12) != 0 : rc == 1 ? s : rc == 2 ? !s : 0;
        return up ? sign | 0x3ff0000000000000ull : sign;
    }
    u64 unit = 1ull << (52 - e), low = unit - 1, rest = a & low, half = unit >> 1;
    if (!rest) return a;
    if (!(imm & 8)) c->mxcsr |= 0x20;
    int up = rc == 0 ? rest > half || (rest == half && (a & unit)) : rc == 1 ? s : rc == 2 ? !s : 0;
    a &= ~low;
    return up ? a + unit : a;
}

/* ---- 整数 SIMD：d = d op s，n = 8 或 16 字节 ---- */
static int vint(u32 op, xmm_t *d, const xmm_t *s, u32 n) {
    xmm_t a = *d, r = a;
    u32 cnt;
    switch (op) {
    case 0x60: FOR(n / 2) { r.b[2 * k] = a.b[k]; r.b[2 * k + 1] = s->b[k]; } break;
    case 0x61: FOR(n / 4) { r.w[2 * k] = a.w[k]; r.w[2 * k + 1] = s->w[k]; } break;
    case 0x62: FOR(n / 8) { r.d[2 * k] = a.d[k]; r.d[2 * k + 1] = s->d[k]; } break;
    case 0x6c: r.q[1] = s->q[0]; break;
    case 0x68: FOR(n / 2) { r.b[2 * k] = a.b[n / 2 + k]; r.b[2 * k + 1] = s->b[n / 2 + k]; } break;
    case 0x69: FOR(n / 4) { r.w[2 * k] = a.w[n / 4 + k]; r.w[2 * k + 1] = s->w[n / 4 + k]; } break;
    case 0x6a: FOR(n / 8) { r.d[2 * k] = a.d[n / 8 + k]; r.d[2 * k + 1] = s->d[n / 8 + k]; } break;
    case 0x6d: r.q[0] = a.q[1]; r.q[1] = s->q[1]; break;
    case 0x63: FOR(n / 2) { r.sb[k] = (s8)sats8(a.sw[k]); r.sb[n / 2 + k] = (s8)sats8(s->sw[k]); } break;
    case 0x67: FOR(n / 2) { r.b[k] = (u8)satu8(a.sw[k]); r.b[n / 2 + k] = (u8)satu8(s->sw[k]); } break;
    case 0x6b: FOR(n / 4) { r.sw[k] = (s16)sats16(a.sd[k]); r.sw[n / 4 + k] = (s16)sats16(s->sd[k]); } break;
    case 0x64: FOR(n) r.b[k] = a.sb[k] > s->sb[k] ? 255 : 0; break;
    case 0x65: FOR(n / 2) r.w[k] = a.sw[k] > s->sw[k] ? 65535 : 0; break;
    case 0x66: FOR(n / 4) r.d[k] = a.sd[k] > s->sd[k] ? ~0u : 0; break;
    case 0x74: FOR(n) r.b[k] = a.b[k] == s->b[k] ? 255 : 0; break;
    case 0x75: FOR(n / 2) r.w[k] = a.w[k] == s->w[k] ? 65535 : 0; break;
    case 0x76: FOR(n / 4) r.d[k] = a.d[k] == s->d[k] ? ~0u : 0; break;
#define CNT(lim) cnt = s->d[1] || s->d[0] > (lim) ? (lim) + 1 : s->d[0]
    case 0xd1: CNT(15); FOR(n / 2) r.w[k] = cnt > 15 ? 0 : (u16)(a.w[k] >> cnt); break;
    case 0xd2: CNT(31); FOR(n / 4) r.d[k] = cnt > 31 ? 0 : a.d[k] >> cnt; break;
    case 0xd3: CNT(63); FOR(n / 8) r.q[k] = cnt > 63 ? 0 : a.q[k] >> cnt; break;
    case 0xe1: CNT(15); if (cnt > 15) cnt = 15; FOR(n / 2) r.sw[k] = (s16)(a.sw[k] >> cnt); break;
    case 0xe2: CNT(31); if (cnt > 31) cnt = 31; FOR(n / 4) r.sd[k] = a.sd[k] >> cnt; break;
    case 0xf1: CNT(15); FOR(n / 2) r.w[k] = cnt > 15 ? 0 : (u16)(a.w[k] << cnt); break;
    case 0xf2: CNT(31); FOR(n / 4) r.d[k] = cnt > 31 ? 0 : a.d[k] << cnt; break;
    case 0xf3: CNT(63); FOR(n / 8) r.q[k] = cnt > 63 ? 0 : a.q[k] << cnt; break;
    case 0xd4: FOR(n / 8) r.q[k] = a.q[k] + s->q[k]; break;
    case 0xfb: FOR(n / 8) r.q[k] = a.q[k] - s->q[k]; break;
    case 0xd5: FOR(n / 2) r.w[k] = (u16)(a.sw[k] * s->sw[k]); break;
    case 0xe4: FOR(n / 2) r.w[k] = (u16)((u32)a.w[k] * s->w[k] >> 16); break;
    case 0xe5: FOR(n / 2) r.w[k] = (u16)((a.sw[k] * s->sw[k]) >> 16); break;
    case 0xf4: FOR(n / 8) r.q[k] = (u64)a.d[2 * k] * s->d[2 * k]; break;
    case 0xf5: FOR(n / 4) r.d[k] = (u32)(a.sw[2 * k] * s->sw[2 * k]) + (u32)(a.sw[2 * k + 1] * s->sw[2 * k + 1]); break;
    case 0xf6: FOR(n / 8) { u32 t = 0; for (u32 j = 0; j < 8; j++) { s32 v = a.b[8 * k + j] - s->b[8 * k + j]; t += (u32)(v < 0 ? -v : v); } r.q[k] = t; } break;
    case 0xd8: FOR(n) r.b[k] = (u8)satu8(a.b[k] - s->b[k]); break;
    case 0xd9: FOR(n / 2) r.w[k] = (u16)satu16(a.w[k] - s->w[k]); break;
    case 0xda: FOR(n) r.b[k] = a.b[k] < s->b[k] ? a.b[k] : s->b[k]; break;
    case 0xde: FOR(n) r.b[k] = a.b[k] > s->b[k] ? a.b[k] : s->b[k]; break;
    case 0xea: FOR(n / 2) r.sw[k] = a.sw[k] < s->sw[k] ? a.sw[k] : s->sw[k]; break;
    case 0xee: FOR(n / 2) r.sw[k] = a.sw[k] > s->sw[k] ? a.sw[k] : s->sw[k]; break;
    case 0xdc: FOR(n) r.b[k] = (u8)satu8(a.b[k] + s->b[k]); break;
    case 0xdd: FOR(n / 2) r.w[k] = (u16)satu16(a.w[k] + s->w[k]); break;
    case 0xe8: FOR(n) r.sb[k] = (s8)sats8(a.sb[k] - s->sb[k]); break;
    case 0xe9: FOR(n / 2) r.sw[k] = (s16)sats16(a.sw[k] - s->sw[k]); break;
    case 0xec: FOR(n) r.sb[k] = (s8)sats8(a.sb[k] + s->sb[k]); break;
    case 0xed: FOR(n / 2) r.sw[k] = (s16)sats16(a.sw[k] + s->sw[k]); break;
    case 0xe0: FOR(n) r.b[k] = (u8)((a.b[k] + s->b[k] + 1) >> 1); break;
    case 0xe3: FOR(n / 2) r.w[k] = (u16)((a.w[k] + s->w[k] + 1) >> 1); break;
    case 0xdb: FOR(n / 4) r.d[k] = a.d[k] & s->d[k]; break;
    case 0xdf: FOR(n / 4) r.d[k] = ~a.d[k] & s->d[k]; break;
    case 0xeb: FOR(n / 4) r.d[k] = a.d[k] | s->d[k]; break;
    case 0xef: FOR(n / 4) r.d[k] = a.d[k] ^ s->d[k]; break;
    case 0xf8: FOR(n) r.b[k] = (u8)(a.b[k] - s->b[k]); break;
    case 0xf9: FOR(n / 2) r.w[k] = (u16)(a.w[k] - s->w[k]); break;
    case 0xfa: FOR(n / 4) r.d[k] = a.d[k] - s->d[k]; break;
    case 0xfc: FOR(n) r.b[k] = (u8)(a.b[k] + s->b[k]); break;
    case 0xfd: FOR(n / 2) r.w[k] = (u16)(a.w[k] + s->w[k]); break;
    case 0xfe: FOR(n / 4) r.d[k] = a.d[k] + s->d[k]; break;
    default: return 0;
    }
    *d = r;
    return 1;
}

/* 0F38 图：SSSE3（两种宽度）和 SSE4.1（只有 16 字节） */
static int v38(u32 op, xmm_t *d, const xmm_t *s, u32 n, const xmm_t *x0) {
    xmm_t a = *d, r = a;
    const u32 h = n / 4;
    if (n == 8 && op > 0x0b && !(op >= 0x1c && op <= 0x1e)) return 0;
    switch (op) {
    case 0x00: FOR(n) r.b[k] = s->b[k] & 0x80 ? 0 : a.b[s->b[k] & (n - 1)]; break;
    case 0x01: FOR(h) { r.w[k] = (u16)(a.w[2 * k] + a.w[2 * k + 1]); r.w[h + k] = (u16)(s->w[2 * k] + s->w[2 * k + 1]); } break;
    case 0x02: FOR(n / 8) { r.d[k] = a.d[2 * k] + a.d[2 * k + 1]; r.d[n / 8 + k] = s->d[2 * k] + s->d[2 * k + 1]; } break;
    case 0x03: FOR(h) { r.sw[k] = (s16)sats16(a.sw[2 * k] + a.sw[2 * k + 1]); r.sw[h + k] = (s16)sats16(s->sw[2 * k] + s->sw[2 * k + 1]); } break;
    case 0x04: FOR(n / 2) r.sw[k] = (s16)sats16(a.b[2 * k] * s->sb[2 * k] + a.b[2 * k + 1] * s->sb[2 * k + 1]); break;
    case 0x05: FOR(h) { r.w[k] = (u16)(a.w[2 * k] - a.w[2 * k + 1]); r.w[h + k] = (u16)(s->w[2 * k] - s->w[2 * k + 1]); } break;
    case 0x06: FOR(n / 8) { r.d[k] = a.d[2 * k] - a.d[2 * k + 1]; r.d[n / 8 + k] = s->d[2 * k] - s->d[2 * k + 1]; } break;
    case 0x07: FOR(h) { r.sw[k] = (s16)sats16(a.sw[2 * k] - a.sw[2 * k + 1]); r.sw[h + k] = (s16)sats16(s->sw[2 * k] - s->sw[2 * k + 1]); } break;
    case 0x08: FOR(n) r.b[k] = s->sb[k] < 0 ? (u8)-a.b[k] : s->b[k] ? a.b[k] : 0; break;
    case 0x09: FOR(n / 2) r.w[k] = s->sw[k] < 0 ? (u16)-a.w[k] : s->w[k] ? a.w[k] : 0; break;
    case 0x0a: FOR(n / 4) r.d[k] = s->sd[k] < 0 ? -a.d[k] : s->d[k] ? a.d[k] : 0; break;
    case 0x0b: FOR(n / 2) r.w[k] = (u16)(((a.sw[k] * s->sw[k] >> 14) + 1) >> 1); break;
    case 0x1c: FOR(n) r.b[k] = s->sb[k] < 0 ? (u8)-s->b[k] : s->b[k]; break;
    case 0x1d: FOR(n / 2) r.w[k] = s->sw[k] < 0 ? (u16)-s->w[k] : s->w[k]; break;
    case 0x1e: FOR(n / 4) r.d[k] = s->sd[k] < 0 ? -s->d[k] : s->d[k]; break;
    case 0x10: FOR(16) if (x0->sb[k] < 0) r.b[k] = s->b[k]; break;
    case 0x14: FOR(4) if (x0->sd[k] < 0) r.d[k] = s->d[k]; break;
    case 0x15: FOR(2) if (x0->sq[k] < 0) r.q[k] = s->q[k]; break;
    case 0x20: FOR(8) r.sw[k] = s->sb[k]; break;
    case 0x21: FOR(4) r.sd[k] = s->sb[k]; break;
    case 0x22: FOR(2) r.sq[k] = s->sb[k]; break;
    case 0x23: FOR(4) r.sd[k] = s->sw[k]; break;
    case 0x24: FOR(2) r.sq[k] = s->sw[k]; break;
    case 0x25: FOR(2) r.sq[k] = s->sd[k]; break;
    case 0x30: FOR(8) r.w[k] = s->b[k]; break;
    case 0x31: FOR(4) r.d[k] = s->b[k]; break;
    case 0x32: FOR(2) r.q[k] = s->b[k]; break;
    case 0x33: FOR(4) r.d[k] = s->w[k]; break;
    case 0x34: FOR(2) r.q[k] = s->w[k]; break;
    case 0x35: FOR(2) r.q[k] = s->d[k]; break;
    case 0x28: FOR(2) r.sq[k] = (s64)a.sd[2 * k] * s->sd[2 * k]; break;
    case 0x29: FOR(2) r.q[k] = a.q[k] == s->q[k] ? ~0ull : 0; break;
    case 0x37: FOR(2) r.q[k] = a.sq[k] > s->sq[k] ? ~0ull : 0; break;
    case 0x2a: r = *s; break;
    case 0x2b: FOR(4) { r.w[k] = (u16)satu16(a.sd[k]); r.w[4 + k] = (u16)satu16(s->sd[k]); } break;
    case 0x38: FOR(16) r.sb[k] = a.sb[k] < s->sb[k] ? a.sb[k] : s->sb[k]; break;
    case 0x39: FOR(4) r.sd[k] = a.sd[k] < s->sd[k] ? a.sd[k] : s->sd[k]; break;
    case 0x3a: FOR(8) r.w[k] = a.w[k] < s->w[k] ? a.w[k] : s->w[k]; break;
    case 0x3b: FOR(4) r.d[k] = a.d[k] < s->d[k] ? a.d[k] : s->d[k]; break;
    case 0x3c: FOR(16) r.sb[k] = a.sb[k] > s->sb[k] ? a.sb[k] : s->sb[k]; break;
    case 0x3d: FOR(4) r.sd[k] = a.sd[k] > s->sd[k] ? a.sd[k] : s->sd[k]; break;
    case 0x3e: FOR(8) r.w[k] = a.w[k] > s->w[k] ? a.w[k] : s->w[k]; break;
    case 0x3f: FOR(4) r.d[k] = a.d[k] > s->d[k] ? a.d[k] : s->d[k]; break;
    case 0x40: FOR(4) r.d[k] = a.d[k] * s->d[k]; break;
    case 0x41: { u32 m = 0; FOR(8) if (s->w[k] < s->w[m]) m = k; r.q[0] = s->w[m] | (u64)m << 16; r.q[1] = 0; break; }
    default: return 0;
    }
    *d = r;
    return 1;
}

INLINE void mmx_enter(struct cpu *c) { c->top = 0; *(u32 *)&c->empty[0] = 0; *(u32 *)&c->empty[4] = 0; }
INLINE void mmx_set(struct cpu *c, u32 n, u64 v) { c->st[n].m = v; c->st[n].se = 0xffff; }
INLINE xmm_t ld128(u32 a) { xmm_t v; v.d[0] = ld32(a); v.d[1] = ld32(a + 4); v.d[2] = ld32(a + 8); v.d[3] = ld32(a + 12); return v; }
INLINE void st128(u32 a, const xmm_t *v) {
    if (UNLIKELY((a & 0xfff) > 0xff0)) st8(a + 15, ld8(a + 15));
    st32(a, v->d[0]); st32(a + 4, v->d[1]); st32(a + 8, v->d[2]); st32(a + 12, v->d[3]);
}

/* 取 XMM 源操作数的低 n 字节 */
static xmm_t srcx(struct cpu *c, const struct insn *i, u32 n) {
    xmm_t v;
    if (!i->mem) return c->xmm[i->rm];
    u32 a = x86_ea(c, i);
    if (n == 16) return ld128(a);
    v.q[0] = v.q[1] = 0;
    if (n == 8) v.q[0] = ld64(a); else if (n == 4) v.d[0] = ld32(a); else if (n == 2) v.w[0] = ld16(a); else v.b[0] = ld8(a);
    return v;
}

/* 有未屏蔽的 SIMD 异常时才检查；平时一条比较就过去 */
static u32 simd_check(struct cpu *c) {
    if (LIKELY((c->mxcsr & 0x1f80) == 0x1f80)) return EV_NONE;
    c->mxcsr |= host_get_fpflags();
    if ((c->mxcsr & 0x3f) & ~(c->mxcsr >> 7 & 0x3f)) return EV_SIMD;
    return EV_NONE;
}

u32 x86_sse(struct cpu *c, const struct insn *i) {
    const u32 op = i->opc, p = i->rep == 0xf2 ? PF2 : i->rep == 0xf3 ? PF3 : i->p66 ? P66 : NP, rc = c->mxcsr >> 13 & 3;
    xmm_t *d = &c->xmm[i->reg], s, t;
    u32 a = i->mem ? x86_ea(c, i) : 0, v;

#define MMX_PENDING() if (UNLIKELY(c->fsw & ~c->fcw & 0x3f)) return EV_FPU
    if (i->map >= 2) {
        if (p == PF2 || p == PF3) return EV_UD;
        if (i->map == 2) {
            if (p == NP) {
                if (!(op <= 0x0b || (op >= 0x1c && op <= 0x1e))) return EV_UD;
                MMX_PENDING();
                s.q[1] = 0; s.q[0] = i->mem ? ld64(a) : c->st[i->rm].m;
                t.q[0] = c->st[i->reg].m; t.q[1] = 0;
                if (!v38(op, &t, &s, 8, NULL)) return EV_UD;
                mmx_enter(c); mmx_set(c, i->reg, t.q[0]);
                return EV_NONE;
            }
            if (op == 0x17) {                             /* PTEST */
                s = srcx(c, i, 16);
                u32 z = ((s.q[0] & d->q[0]) | (s.q[1] & d->q[1])) == 0, cy = ((s.q[0] & ~d->q[0]) | (s.q[1] & ~d->q[1])) == 0;
                c->fz = !z; c->fs = 1; c->fc = cy ? 0xc0000000u : 0;
                return EV_NONE;
            }
            u32 w = 16;
            if (op == 0x2a && !i->mem) return EV_UD;
            if (op >= 0x20 && op <= 0x35 && (op & 15) < 6) { static const u8 sz[6] = { 8, 4, 2, 8, 4, 8 }; w = sz[op & 15]; }
            s = srcx(c, i, w);
            return v38(op, d, &s, 16, &c->xmm[0]) ? EV_NONE : EV_UD;
        }
        /* 0F3A */
        const u32 imm = i->imm & 0xff;
        if (op == 0x0f) {                                 /* PALIGNR */
            u32 n = p == P66 ? 16 : 8;
            u8 buf[32];
            if (n == 8) {
                MMX_PENDING();
                u64 q = i->mem ? ld64(a) : c->st[i->rm].m;
                memcpy(buf, &q, 8); memcpy(buf + 8, &c->st[i->reg].m, 8);
            } else { s = srcx(c, i, 16); memcpy(buf, &s, 16); memcpy(buf + 16, d, 16); }
            u8 out[16];
            FOR(n) out[k] = imm + k < 2 * n ? buf[imm + k] : 0;
            if (n == 8) { u64 q; memcpy(&q, out, 8); mmx_enter(c); mmx_set(c, i->reg, q); } else memcpy(d, out, 16);
            return EV_NONE;
        }
        if (p != P66) return EV_UD;
        switch (op) {
        case 0x08: s = srcx(c, i, 16); FOR(4) t.d[k] = d2s(c, roundd(c, s2d(c, s.d[k]), imm)); *d = t; return simd_check(c);
        case 0x09: s = srcx(c, i, 16); FOR(2) t.q[k] = roundd(c, s.q[k], imm); *d = t; return simd_check(c);
        case 0x0a: s = srcx(c, i, 4); d->d[0] = d2s(c, roundd(c, s2d(c, s.d[0]), imm)); return simd_check(c);
        case 0x0b: s = srcx(c, i, 8); d->q[0] = roundd(c, s.q[0], imm); return simd_check(c);
        case 0x0c: s = srcx(c, i, 16); FOR(4) if (imm >> k & 1) d->d[k] = s.d[k]; return EV_NONE;
        case 0x0d: s = srcx(c, i, 16); FOR(2) if (imm >> k & 1) d->q[k] = s.q[k]; return EV_NONE;
        case 0x0e: s = srcx(c, i, 16); FOR(8) if (imm >> k & 1) d->w[k] = s.w[k]; return EV_NONE;
        case 0x14: v = d->b[imm & 15]; if (i->mem) st8(a, v); else c->r[i->rm] = v; return EV_NONE;
        case 0x15: v = d->w[imm & 7]; if (i->mem) st16(a, v); else c->r[i->rm] = v; return EV_NONE;
        case 0x16: case 0x17: v = d->d[imm & 3]; if (i->mem) st32(a, v); else c->r[i->rm] = v; return EV_NONE;
        case 0x20: v = i->mem ? ld8(a) : c->r[i->rm]; d->b[imm & 15] = (u8)v; return EV_NONE;
        case 0x21: v = i->mem ? ld32(a) : c->xmm[i->rm].d[imm >> 6]; d->d[imm >> 4 & 3] = v; FOR(4) if (imm >> k & 1) d->d[k] = 0; return EV_NONE;
        case 0x22: v = i->mem ? ld32(a) : c->r[i->rm]; d->d[imm & 3] = v; return EV_NONE;
        case 0x40: {
            u32 m[4], x, y;
            s = srcx(c, i, 16);
            FOR(4) m[k] = imm >> (4 + k) & 1 ? op32(c, 0x59, d->d[k], s.d[k]) : 0;
            x = op32(c, 0x58, m[1], m[0]); y = op32(c, 0x58, m[3], m[2]);
            s.d[0] = s.d[1] = op32(c, 0x58, x, y); s.d[2] = s.d[3] = op32(c, 0x58, y, x);
            FOR(4) d->d[k] = imm >> k & 1 ? s.d[k] : 0;
            return simd_check(c);
        }
        case 0x41: {
            u64 m[2], x[2];
            s = srcx(c, i, 16);
            FOR(2) m[k] = imm >> (4 + k) & 1 ? op64(c, 0x59, d->q[k], s.q[k]) : 0;
            x[0] = op64(c, 0x58, m[0], m[1]); x[1] = op64(c, 0x58, m[1], m[0]);      /* 两个不同的 NaN 时，高低两半取的不是同一个 */
            FOR(2) d->q[k] = imm >> k & 1 ? x[k] : 0;
            return simd_check(c);
        }
        case 0x42: {
            s = srcx(c, i, 16);
            const u8 *x = d->b + (imm >> 2 & 1) * 4, *y = s.b + (imm & 3) * 4;
            for (u32 j = 0; j < 8; j++) { u32 sum = 0; FOR(4) { s32 w = x[j + k] - y[k]; sum += (u32)(w < 0 ? -w : w); } t.w[j] = (u16)sum; }
            *d = t;
            return EV_NONE;
        }
        }
        return EV_UD;
    }

    switch (op) {
    /* ---- 传送 ---- */
    case 0x10:
        if (p == NP || p == P66) *d = srcx(c, i, 16);
        else if (p == PF3) { s = srcx(c, i, 4); if (i->mem) *d = s; else d->d[0] = s.d[0]; }
        else { s = srcx(c, i, 8); if (i->mem) *d = s; else d->q[0] = s.q[0]; }
        return EV_NONE;
    case 0x11:
        if (!i->mem) { xmm_t *e = &c->xmm[i->rm]; if (p == PF3) e->d[0] = d->d[0]; else if (p == PF2) e->q[0] = d->q[0]; else *e = *d; return EV_NONE; }
        if (p == PF3) st32(a, d->d[0]); else if (p == PF2) st64(a, d->q[0]); else st128(a, d);
        return EV_NONE;
    case 0x12:
        if (p == PF2) { s = srcx(c, i, 8); d->q[0] = d->q[1] = s.q[0]; return EV_NONE; }
        if (p == PF3) { s = srcx(c, i, 16); d->d[0] = d->d[1] = s.d[0]; d->d[2] = d->d[3] = s.d[2]; return EV_NONE; }
        if (!i->mem) { if (p) return EV_UD; d->q[0] = c->xmm[i->rm].q[1]; } else d->q[0] = ld64(a);
        return EV_NONE;
    case 0x13: if (!i->mem || p > P66) return EV_UD; st64(a, d->q[0]); return EV_NONE;
    case 0x14: if (p > P66) return EV_UD; s = srcx(c, i, 16); if (p) d->q[1] = s.q[0]; else { t.d[0] = d->d[0]; t.d[1] = s.d[0]; t.d[2] = d->d[1]; t.d[3] = s.d[1]; *d = t; } return EV_NONE;
    case 0x15: if (p > P66) return EV_UD; s = srcx(c, i, 16); if (p) { d->q[0] = d->q[1]; d->q[1] = s.q[1]; } else { t.d[0] = d->d[2]; t.d[1] = s.d[2]; t.d[2] = d->d[3]; t.d[3] = s.d[3]; *d = t; } return EV_NONE;
    case 0x16:
        if (p == PF3) { s = srcx(c, i, 16); d->d[0] = d->d[1] = s.d[1]; d->d[2] = d->d[3] = s.d[3]; return EV_NONE; }
        if (p == PF2 || (p && !i->mem)) return EV_UD;
        d->q[1] = i->mem ? ld64(a) : c->xmm[i->rm].q[0];
        return EV_NONE;
    case 0x17: if (!i->mem || p > P66) return EV_UD; st64(a, d->q[1]); return EV_NONE;
    case 0x28: if (p > P66) return EV_UD; *d = srcx(c, i, 16); return EV_NONE;
    case 0x29: case 0x2b:
        if (p > P66 || (op == 0x2b && !i->mem)) return EV_UD;
        if (i->mem) st128(a, d); else c->xmm[i->rm] = *d;
        return EV_NONE;
    case 0x50: if (i->mem || p > P66) return EV_UD; s = c->xmm[i->rm]; c->r[i->reg] = p ? (u32)(s.q[0] >> 63) | (u32)(s.q[1] >> 63) << 1 : s.d[0] >> 31 | s.d[1] >> 31 << 1 | s.d[2] >> 31 << 2 | s.d[3] >> 31 << 3; return EV_NONE;

    /* ---- 转换 ---- */
    case 0x2a:
        if (p == PF3) { v = i->mem ? ld32(a) : c->r[i->rm]; d->d[0] = i2s((s32)v); return simd_check(c); }
        if (p == PF2) { v = i->mem ? ld32(a) : c->r[i->rm]; d->q[0] = i2d((s32)v); return EV_NONE; }
        { if (!i->mem) MMX_PENDING();                       /* 内存操作数不碰 MMX 状态 */
          u64 q = i->mem ? ld64(a) : c->st[i->rm].m;
          if (!i->mem) mmx_enter(c);
          if (p == NP) { d->d[0] = i2s((s32)q); d->d[1] = i2s((s32)(q >> 32)); } else { d->q[0] = i2d((s32)q); d->q[1] = i2d((s32)(q >> 32)); } }
        return simd_check(c);
    case 0x2c: case 0x2d: {
        u32 r = op == 0x2c ? 3 : rc;
        if (p == PF3) { s = srcx(c, i, 4); v = (u32)f2i(c, s.d[0], r); c->r[i->reg] = v; return simd_check(c); }
        if (p == PF2) { s = srcx(c, i, 8); v = (u32)d2i(c, s.q[0], r); c->r[i->reg] = v; return simd_check(c); }
        MMX_PENDING();
        s = srcx(c, i, p ? 16 : 8);
        u64 q = p ? (u32)d2i(c, s.q[0], r) | (u64)(u32)d2i(c, s.q[1], r) << 32 : (u32)f2i(c, s.d[0], r) | (u64)(u32)f2i(c, s.d[1], r) << 32;
        mmx_enter(c); mmx_set(c, i->reg, q);
        return simd_check(c);
    }
    case 0x5a:
        if (p == NP) { s = srcx(c, i, 8); d->q[0] = s2d(c, s.d[0]); d->q[1] = s2d(c, s.d[1]); }
        else if (p == P66) { s = srcx(c, i, 16); t.d[0] = d2s(c, s.q[0]); t.d[1] = d2s(c, s.q[1]); t.q[1] = 0; *d = t; }
        else if (p == PF3) { s = srcx(c, i, 4); d->q[0] = s2d(c, s.d[0]); }
        else { s = srcx(c, i, 8); d->d[0] = d2s(c, s.q[0]); }
        return simd_check(c);
    case 0x5b:
        if (p == PF2) return EV_UD;
        s = srcx(c, i, 16);
        FOR(4) t.d[k] = p == NP ? i2s(s.sd[k]) : (u32)f2i(c, s.d[k], p == PF3 ? 3 : rc);
        *d = t;
        return simd_check(c);
    case 0xe6:
        if (p == NP) return EV_UD;
        if (p == PF3) { s = srcx(c, i, 8); d->q[0] = i2d(s.sd[0]); d->q[1] = i2d(s.sd[1]); return EV_NONE; }
        s = srcx(c, i, 16);
        t.d[0] = (u32)d2i(c, s.q[0], p == P66 ? 3 : rc); t.d[1] = (u32)d2i(c, s.q[1], p == P66 ? 3 : rc); t.q[1] = 0; *d = t;
        return simd_check(c);

    /* ---- 比较和运算 ---- */
    case 0x2e: case 0x2f:
        if (p == NP) { s = srcx(c, i, 4); f32u x, y; x.u = d->d[0]; y.u = s.d[0]; v = nan32(x.u) || nan32(y.u); if (v && (op == 0x2f || snan32(x.u) || snan32(y.u))) c->mxcsr |= 1; comi(c, v, !v && x.f == y.f, !v && x.f < y.f); }
        else if (p == P66) { s = srcx(c, i, 8); f64u x, y; x.u = d->q[0]; y.u = s.q[0]; v = nan64(x.u) || nan64(y.u); if (v && (op == 0x2f || snan64(x.u) || snan64(y.u))) c->mxcsr |= 1; comi(c, v, !v && x.d == y.d, !v && x.d < y.d); }
        else return EV_UD;
        return simd_check(c);
    case 0x51: case 0x58: case 0x59: case 0x5c: case 0x5d: case 0x5e: case 0x5f:
        if (p == NP) { s = srcx(c, i, 16); FOR(4) t.d[k] = op32(c, op, d->d[k], s.d[k]); *d = t; }
        else if (p == P66) { s = srcx(c, i, 16); FOR(2) t.q[k] = op64(c, op, d->q[k], s.q[k]); *d = t; }
        else if (p == PF3) { s = srcx(c, i, 4); d->d[0] = op32(c, op, d->d[0], s.d[0]); }
        else { s = srcx(c, i, 8); d->q[0] = op64(c, op, d->q[0], s.q[0]); }
        return simd_check(c);
    case 0x52: case 0x53:                                 /* 近似倒数：保留 12 位精度 */
        if (p == P66 || p == PF2) return EV_UD;
        s = srcx(c, i, p == PF3 ? 4 : 16);
        t = *d;
        FOR(p == PF3 ? 1u : 4u) {
            f32u x, r;
            x.u = s.d[k];
            if (nan32(x.u)) r.u = x.u | 0x400000;
            else if (!(x.u & 0x7f800000)) r.u = (x.u & 0x80000000u) | 0x7f800000;
            else if (op == 0x52 && x.u >> 31) r.u = 0xffc00000u;
            else {
                r.f = op == 0x52 ? 1.0f / __builtin_sqrtf(x.f) : 1.0f / x.f;
                if (!(r.u & 0x7f800000)) r.u &= 0x80000000u; else r.u = (r.u + 0x400) & 0xfffff800u;
            }
            t.d[k] = r.u;
        }
        *d = t;
        return EV_NONE;
    case 0x54: case 0x55: case 0x56: case 0x57: {
        static const u8 m[4] = { 0xdb, 0xdf, 0xeb, 0xef };
        if (p > P66) return EV_UD;
        s = srcx(c, i, 16); vint(m[op & 3], d, &s, 16);
        return EV_NONE;
    }
    case 0xc2: {
        u32 pr = i->imm & 7;
        if (p == NP) { s = srcx(c, i, 16); FOR(4) t.d[k] = -cmp32(c, pr, d->d[k], s.d[k]); *d = t; }
        else if (p == P66) { s = srcx(c, i, 16); FOR(2) t.q[k] = -(u64)cmp64(c, pr, d->q[k], s.q[k]); *d = t; }
        else if (p == PF3) { s = srcx(c, i, 4); d->d[0] = -cmp32(c, pr, d->d[0], s.d[0]); }
        else { s = srcx(c, i, 8); d->q[0] = -(u64)cmp64(c, pr, d->q[0], s.q[0]); }
        return simd_check(c);
    }
    case 0xc6:
        if (p > P66) return EV_UD;
        s = srcx(c, i, 16); v = i->imm;
        if (p) { t.q[0] = d->q[v & 1]; t.q[1] = s.q[v >> 1 & 1]; }
        else { t.d[0] = d->d[v & 3]; t.d[1] = d->d[v >> 2 & 3]; t.d[2] = s.d[v >> 4 & 3]; t.d[3] = s.d[v >> 6 & 3]; }
        *d = t;
        return EV_NONE;
    case 0x7c: case 0x7d: case 0xd0: {                    /* SSE3 水平加减、交错加减 */
        if (p != P66 && p != PF2) return EV_UD;
        s = srcx(c, i, 16);
        const u32 o = op == 0x7c ? 0x58 : 0x5c;
        if (p == P66) {
            if (op == 0xd0) { t.q[0] = op64(c, 0x5c, d->q[0], s.q[0]); t.q[1] = op64(c, 0x58, d->q[1], s.q[1]); }
            else { t.q[0] = op64(c, o, d->q[0], d->q[1]); t.q[1] = op64(c, o, s.q[0], s.q[1]); }
        } else if (op == 0xd0) FOR(4) t.d[k] = op32(c, k & 1 ? 0x58 : 0x5c, d->d[k], s.d[k]);
        else { t.d[0] = op32(c, o, d->d[0], d->d[1]); t.d[1] = op32(c, o, d->d[2], d->d[3]); t.d[2] = op32(c, o, s.d[0], s.d[1]); t.d[3] = op32(c, o, s.d[2], s.d[3]); }
        *d = t;
        return simd_check(c);
    }

    /* ---- MMX / 整数传送 ---- */
    case 0x6e:
        if (p > P66) return EV_UD;
        if (!p) MMX_PENDING();
        v = i->mem ? ld32(a) : c->r[i->rm];
        if (p) { d->q[0] = v; d->q[1] = 0; } else { mmx_enter(c); mmx_set(c, i->reg, v); }
        return EV_NONE;
    case 0x7e:
        if (p == PF3) { s = srcx(c, i, 8); d->q[0] = s.q[0]; d->q[1] = 0; return EV_NONE; }
        if (p == PF2) return EV_UD;
        if (!p) MMX_PENDING();
        v = p ? d->d[0] : (u32)c->st[i->reg].m;
        if (i->mem) st32(a, v); else c->r[i->rm] = v;
        if (!p) mmx_enter(c);
        return EV_NONE;
    case 0x6f:
        if (p == PF2) return EV_UD;
        if (p) { *d = srcx(c, i, 16); return EV_NONE; }
        MMX_PENDING();
        { u64 q = i->mem ? ld64(a) : c->st[i->rm].m; mmx_enter(c); mmx_set(c, i->reg, q); }
        return EV_NONE;
    case 0x7f:
        if (p == PF2) return EV_UD;
        if (p) { if (i->mem) st128(a, d); else c->xmm[i->rm] = *d; return EV_NONE; }
        MMX_PENDING();
        { u64 q = c->st[i->reg].m; if (i->mem) st64(a, q); mmx_enter(c); if (!i->mem) mmx_set(c, i->rm, q); }
        return EV_NONE;
    case 0xe7:
        if (!i->mem || p > P66) return EV_UD;
        if (p) st128(a, d); else { MMX_PENDING(); st64(a, c->st[i->reg].m); mmx_enter(c); }
        return EV_NONE;
    case 0xd6:
        if (p == P66) { if (i->mem) st64(a, d->q[0]); else { c->xmm[i->rm].q[0] = d->q[0]; c->xmm[i->rm].q[1] = 0; } return EV_NONE; }
        if (i->mem || !p) return EV_UD;
        MMX_PENDING();
        if (p == PF3) { mmx_enter(c); d->q[0] = c->st[i->rm].m; d->q[1] = 0; }
        else { mmx_enter(c); mmx_set(c, i->reg, c->xmm[i->rm].q[0]); }
        return EV_NONE;
    case 0xd7:
        if (i->mem || p > P66) return EV_UD;
        v = 0;
        if (p) { FOR(16) v |= (u32)(c->xmm[i->rm].b[k] >> 7) << k; }
        else { MMX_PENDING(); mmx_enter(c); FOR(8) v |= (u32)(c->st[i->rm].m >> (8 * k + 7) & 1) << k; }
        c->r[i->reg] = v;
        return EV_NONE;
    case 0xf0: if (p != PF2 || !i->mem) return EV_UD; *d = ld128(a); return EV_NONE;
    case 0xf7: {
        if (i->mem || p > P66) return EV_UD;
        u32 e = c->r[EDI];
        if (i->a16) e &= 0xffff;
        e += i->seg == SEG_FS ? c->fsbase : i->seg == SEG_GS ? c->gsbase : 0;
        if (p) { FOR(16) if (c->xmm[i->rm].b[k] & 0x80) st8(e + k, d->b[k]); }
        else { MMX_PENDING(); u64 m = c->st[i->rm].m, q = c->st[i->reg].m; FOR(8) if (m >> (8 * k + 7) & 1) st8(e + k, (u32)(q >> (8 * k))); mmx_enter(c); }
        return EV_NONE;
    }
    case 0x70:
        v = i->imm;
        if (!p) {
            MMX_PENDING();
            mmx_t x, y;
            x.q = i->mem ? ld64(a) : c->st[i->rm].m;
            FOR(4) y.w[k] = x.w[v >> (2 * k) & 3];
            mmx_enter(c); mmx_set(c, i->reg, y.q);
            return EV_NONE;
        }
        s = srcx(c, i, 16); t = s;
        if (p == P66) FOR(4) t.d[k] = s.d[v >> (2 * k) & 3];
        else if (p == PF3) FOR(4) t.w[4 + k] = s.w[4 + (v >> (2 * k) & 3)];
        else FOR(4) t.w[k] = s.w[v >> (2 * k) & 3];
        *d = t;
        return EV_NONE;
    case 0x71: case 0x72: case 0x73: {
        static const u8 tab[3][8] = { { 0, 0, 0xd1, 0, 0xe1, 0, 0xf1, 0 }, { 0, 0, 0xd2, 0, 0xe2, 0, 0xf2, 0 }, { 0, 0, 0xd3, 1, 0, 0, 0xf3, 2 } };
        u32 o = tab[op - 0x71][i->reg], cnt = i->imm & 0xff;
        if (i->mem || !o || p > P66 || (o < 3 && !p)) return EV_UD;
        s.q[0] = cnt; s.q[1] = 0;
        if (!p) { MMX_PENDING(); t.q[0] = c->st[i->rm].m; t.q[1] = 0; vint(o, &t, &s, 8); mmx_enter(c); mmx_set(c, i->rm, t.q[0]); return EV_NONE; }
        if (o < 3) {                                      /* 整体按字节移位 */
            t = c->xmm[i->rm];
            FOR(16) c->xmm[i->rm].b[k] = o == 1 ? (k + cnt < 16 ? t.b[k + cnt] : 0) : (k >= cnt ? t.b[k - cnt] : 0);
        } else vint(o, &c->xmm[i->rm], &s, 16);
        return EV_NONE;
    }
    case 0x77: if (p) return EV_UD; MMX_PENDING(); memset(c->empty, 1, 8); c->top = 0; return EV_NONE;
    case 0xc4:
        if (p > P66) return EV_UD;
        if (!p) MMX_PENDING();
        v = i->mem ? ld16(a) : c->r[i->rm];
        if (p) d->w[i->imm & 7] = (u16)v;
        else { mmx_t x; x.q = c->st[i->reg].m; x.w[i->imm & 3] = (u16)v; mmx_enter(c); mmx_set(c, i->reg, x.q); }
        return EV_NONE;
    case 0xc5:
        if (i->mem || p > P66) return EV_UD;
        if (p) v = c->xmm[i->rm].w[i->imm & 7]; else { MMX_PENDING(); mmx_enter(c); v = (u16)(c->st[i->rm].m >> (16 * (i->imm & 3))); }
        c->r[i->reg] = v;
        return EV_NONE;
    case 0xae:
        if (!i->mem) { if (i->reg >= 5 && !p) { __atomic_thread_fence(__ATOMIC_SEQ_CST); return EV_NONE; } return EV_UD; }
        if (p) return EV_UD;
        switch (i->reg) {
        case 0: if (a & 15) return EV_GP; c->mxcsr |= host_get_fpflags(); fpu_fxsave(c, (u8 *)a); return EV_NONE;
        case 1: if (a & 15) return EV_GP; fpu_fxrstor(c, (const u8 *)a); host_set_fpmode(c->mxcsr); return EV_NONE;
        case 2: v = ld32(a); if (v & 0xffff0000u) return EV_GP; c->mxcsr = v; host_set_fpmode(v); return EV_NONE;
        case 3: c->mxcsr |= host_get_fpflags(); st32(a, c->mxcsr); return EV_NONE;
        case 7: return EV_NONE;
        }
        return EV_UD;
    }

    /* ---- 其余整数 SIMD ---- */
    if (p > P66) return EV_UD;
    if (p == P66) {
        s = srcx(c, i, 16);
        return vint(op, d, &s, 16) ? EV_NONE : EV_UD;
    }
    if (op == 0x6c || op == 0x6d) return EV_UD;
    MMX_PENDING();
    s.q[1] = 0;
    s.q[0] = i->mem ? (op >= 0x60 && op <= 0x62 ? ld32(a) : ld64(a)) : c->st[i->rm].m;
    t.q[0] = c->st[i->reg].m; t.q[1] = 0;
    if (!vint(op, &t, &s, 8)) return EV_UD;
    mmx_enter(c); mmx_set(c, i->reg, t.q[0]);
    return EV_NONE;
}

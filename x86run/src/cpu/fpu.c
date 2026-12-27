/* x87：80 位软件浮点。四则、开方、取整、余数按 IEEE/手册精确实现；超越函数约 1 ulp。 */
#include "cpu.h"
#include "fpu_tables.h"

enum { IE = 1, DE = 2, ZE = 4, OE = 8, UE = 16, PE = 32, SF = 64, C0 = 0x100, C1 = 0x200, C2 = 0x400, C3 = 0x4000 };
enum { RC_NEAR, RC_DOWN, RC_UP, RC_ZERO };

#define RC(c) ((c)->fcw >> 10 & 3)
static const u8 prec_tab[4] = { 24, 53, 53, 64 };
#define PC(c) prec_tab[(c)->fcw >> 8 & 3]

static const f80 INDEF = { 0xc000000000000000ull, 0xffff, { 0 } };
static const f80 ZERO = { 0, 0, { 0 } }, ONE = { 1ull << 63, 16383, { 0 } };

INLINE f80 *sti(struct cpu *c, u32 n) { return &c->st[(c->top + n) & 7]; }
INLINE int is_empty(struct cpu *c, u32 n) { return c->empty[(c->top + n) & 7]; }
INLINE void clr_c1(struct cpu *c) { c->fsw &= (u16)~C1; }

/* 记录异常；返回非零表示有未屏蔽的“运算前”异常，操作应当放弃 */
static u32 exc(struct cpu *c, u32 f) {
    c->fsw |= (u16)f;
    return f & ~c->fcw & 0x3f;
}

/* ---- 128 位辅助 ---- */
INLINE void umul(u64 a, u64 b, u64 *hi, u64 *lo) {
    u32 al = (u32)a, ah = (u32)(a >> 32), bl = (u32)b, bh = (u32)(b >> 32);
    u64 ll = (u64)al * bl, lh = (u64)al * bh, hl = (u64)ah * bl, hh = (u64)ah * bh;
    u64 mid = (ll >> 32) + (u32)lh + (u32)hl;
    *lo = mid << 32 | (u32)ll;
    *hi = hh + (lh >> 32) + (hl >> 32) + (mid >> 32);
}
INLINE u64 mulhi(u64 a, u64 b) { u64 h, l; umul(a, b, &h, &l); return h; }
INLINE int clz64(u64 v) { u32 h = (u32)(v >> 32); return h ? __builtin_clz(h) : 32 + __builtin_clz((u32)v); }

/* 64 位数除以 32 位数，要求商不超过 32 位 */
static u32 div64_32(u64 n, u32 d, u32 *rem) {
    u32 hi = (u32)(n >> 32), lo = (u32)n, q = 0;
    for (int k = 0; k < 32; k++) {
        u32 top = hi >> 31;
        hi = hi << 1 | lo >> 31; lo <<= 1; q <<= 1;
        if (top || hi >= d) { hi -= d; q |= 1; }
    }
    *rem = hi;
    return q;
}
/* (hi:lo) / d，d 的最高位为 1 且 hi < d；余数写到 *rem */
static u64 div128(u64 hi, u64 lo, u64 d, u64 *rem) {
    u32 dh = (u32)(d >> 32), dl = (u32)d;
    u64 q = 0;
    for (int part = 0; part < 2; part++) {
        u32 r32, qd;
        u64 r, p;
        u32 next = part ? (u32)lo : (u32)(lo >> 32);
        if ((u32)(hi >> 32) >= dh) { qd = 0xffffffffu; r = hi - (u64)qd * dh; }
        else { qd = div64_32(hi, dh, &r32); r = r32; }
        p = (u64)qd * dl;
        while (!(r >> 32) && p > (r << 32 | next)) { qd--; r += dh; p -= dl; }
        hi = (hi << 32 | next) - ((u64)qd * dl) - ((u64)qd * dh << 32);
        q = q << 32 | qd;
    }
    *rem = hi;
    return q;
}

/* ---- 分类 ---- */
enum { K_NORM, K_ZERO, K_DEN, K_INF, K_QNAN, K_SNAN, K_BAD };
INLINE u32 classify(const f80 *a) {
    u32 e = a->se & 0x7fff;
    if (e == 0) return a->m == 0 ? K_ZERO : K_DEN;
    if (!(a->m >> 63)) return K_BAD;
    if (e != 0x7fff) return K_NORM;
    if (a->m << 1 == 0) return K_INF;
    return a->m >> 62 & 1 ? K_QNAN : K_SNAN;
}
INLINE int is_nan_kind(u32 k) { return k == K_QNAN || k == K_SNAN; }

/* 打包并舍入：值 = (hi:lo) * 2^(e-16383-63)，hi 最高位为 1（除非整个数为 0） */
static f80 round_pack(struct cpu *c, u32 s, s32 e, u64 hi, u64 lo, u32 prec) {
    const u32 rc = RC(c);
    f80 r = { 0, 0, { 0 } };
    u64 inc_unit = prec == 64 ? 1 : 1ull << (64 - prec), low = inc_unit - 1;
    int tiny = 0;
    if (UNLIKELY(e <= 0)) {
        /* 指数范围不限时舍入后是否还小于最小规格化数 */
        tiny = 1;
        if (e == 0) {
            u64 rest = hi & low, half = inc_unit >> 1;
            int up = rc == RC_NEAR ? (prec == 64 ? (lo > 1ull << 63 || (lo == 1ull << 63 && (hi & 1))) : (rest > half || (rest == half && (lo || (hi & inc_unit)))))
                   : rc == RC_UP ? !s && (rest | lo) : rc == RC_DOWN ? s && (rest | lo) : 0;
            if (up && (hi | low) == ~0ull) tiny = 0;
        }
        if (c->fcw & UE) {
            u32 k = (u32)(1 - e);
            if (k < 64) { lo = hi << (64 - k) | (lo >> k) | ((lo << (64 - k)) != 0); hi >>= k; }
            else if (k == 64) { lo = hi | (lo != 0); hi = 0; }
            else { lo = (hi | lo) != 0; hi = 0; }
            e = 0;
        } else if (tiny) { exc(c, UE); e += 24576; tiny = 0; }
    }
    u64 rest = hi & low;
    if (rest | lo) {
        u64 half = inc_unit >> 1;
        int up;
        if (rc == RC_NEAR)
            up = prec == 64 ? (lo > 1ull << 63 || (lo == 1ull << 63 && (hi & 1)))
                            : (rest > half || (rest == half && (lo || (hi & inc_unit))));
        else up = rc == RC_UP ? !s : rc == RC_DOWN ? s : 0;
        hi &= ~low;
        exc(c, PE | (tiny ? UE : 0));
        if (up) {
            c->fsw |= C1;
            hi += inc_unit;
            if (!hi) { hi = 1ull << 63; e++; }
            else if (e == 0 && hi >> 63) e = 1;
        }
    }
    if (UNLIKELY(e >= 0x7fff)) {
        if (c->fcw & OE) {
            exc(c, OE | PE);
            if (rc == RC_NEAR || (rc == RC_UP && !s) || (rc == RC_DOWN && s)) { r.m = 1ull << 63; e = 0x7fff; c->fsw |= C1; }
            else { r.m = ~low; e = 0x7ffe; clr_c1(c); }
            r.se = (u16)(e | s << 15);
            return r;
        }
        exc(c, OE);
        e -= 24576;
    }
    r.m = hi;
    r.se = (u16)(e | s << 15);
    return r;
}

/* 两个操作数里有 NaN、非法格式时的结果；*stop 非零表示未屏蔽，放弃 */
static f80 nan_result(struct cpu *c, const f80 *a, u32 ka, const f80 *b, u32 kb, u32 *stop) {
    f80 r;
    *stop = 0;
    if (ka == K_BAD || kb == K_BAD) { *stop = exc(c, IE); return INDEF; }
    if (ka == K_SNAN || kb == K_SNAN) *stop = exc(c, IE);
    if (is_nan_kind(ka) && is_nan_kind(kb)) {
        /* 一个 SNaN 一个 QNaN 时取 QNaN；同类取尾数大的，相同取正的 */
        if (ka == K_SNAN && kb == K_QNAN) r = *b;
        else if (kb == K_SNAN && ka == K_QNAN) r = *a;
        else if (a->m != b->m) r = a->m > b->m ? *a : *b;
        else r = a->se >> 15 ? *b : *a;
    } else r = is_nan_kind(ka) ? *a : *b;
    r.m |= 1ull << 62;
    return r;
}

/* 非零有限数 -> 规格化尾数和指数 */
INLINE void unpack(const f80 *a, u64 *m, s32 *e) {
    *m = a->m; *e = a->se & 0x7fff;
    if (!*e) *e = 1;
    if (!(*m >> 63)) { int k = clz64(*m); *m <<= k; *e -= k; }
}
INLINE f80 mk_inf(u32 s) { f80 r = { 1ull << 63, (u16)(0x7fff | s << 15), { 0 } }; return r; }
INLINE f80 mk_zero(u32 s) { f80 r = { 0, (u16)(s << 15), { 0 } }; return r; }

static f80 f_add(struct cpu *c, f80 a, f80 b, u32 neg, u32 *stop) {
    u32 ka = classify(&a), kb = classify(&b);
    *stop = 0;
    if (UNLIKELY(ka >= K_QNAN || kb >= K_QNAN)) return nan_result(c, &a, ka, &b, kb, stop);
    u32 sa = a.se >> 15, sb = (b.se >> 15) ^ neg;
    if (UNLIKELY(ka != K_NORM || kb != K_NORM)) {
        if (ka == K_INF && kb == K_INF) {
            if (sa != sb) { *stop = exc(c, IE); return INDEF; }
            return a;
        }
        if (ka == K_DEN || kb == K_DEN) if ((*stop = exc(c, DE))) return a;
        if (ka == K_INF) return a;
        if (kb == K_INF) { b.se = (u16)(0x7fff | sb << 15); return b; }
        if (ka == K_ZERO && kb == K_ZERO) return mk_zero(sa == sb ? sa : RC(c) == RC_DOWN);
    }
    u64 ma = 0, mb = 0;
    s32 ea = -100000, eb = -100000;
    if (ka != K_ZERO) unpack(&a, &ma, &ea);
    if (kb != K_ZERO) unpack(&b, &mb, &eb);
    if (ea < eb || (ea == eb && ma < mb)) { u64 t = ma; ma = mb; mb = t; s32 x = ea; ea = eb; eb = x; u32 y = sa; sa = sb; sb = y; }
    u64 hi = ma, lo = 0, bh, bl;
    u32 d = (u32)(ea - eb);
    if (d == 0) { bh = mb; bl = 0; }
    else if (d < 64) { bh = mb >> d; bl = mb << (64 - d); }
    else if (d < 128) { bh = 0; bl = d == 64 ? mb : mb >> (d - 64) | ((mb << (128 - d)) != 0); }
    else { bh = 0; bl = mb != 0; }
    if (sa == sb) {
        lo = bl;
        hi = ma + bh;
        if (hi < ma) { lo = lo >> 1 | hi << 63 | (lo & 1); hi = hi >> 1 | 1ull << 63; ea++; }
    } else {
        lo = -bl;
        hi = ma - bh - (bl != 0);
        if (!(hi | lo)) return mk_zero(RC(c) == RC_DOWN);
        if (!hi) { int k = clz64(lo); hi = lo << k; lo = 0; ea -= 64 + k; }
        else if (!(hi >> 63)) { int k = clz64(hi); hi = hi << k | lo >> (64 - k); lo <<= k; ea -= k; }
    }
    return round_pack(c, sa, ea, hi, lo, PC(c));
}

static f80 f_mul(struct cpu *c, f80 a, f80 b, u32 *stop) {
    u32 ka = classify(&a), kb = classify(&b), s = (a.se ^ b.se) >> 15;
    *stop = 0;
    if (UNLIKELY(ka >= K_QNAN || kb >= K_QNAN)) return nan_result(c, &a, ka, &b, kb, stop);
    if (UNLIKELY(ka != K_NORM || kb != K_NORM)) {
        if ((ka == K_INF && kb == K_ZERO) || (ka == K_ZERO && kb == K_INF)) { *stop = exc(c, IE); return INDEF; }
        if (ka == K_DEN || kb == K_DEN) if ((*stop = exc(c, DE))) return a;
        if (ka == K_INF || kb == K_INF) return mk_inf(s);
        if (ka == K_ZERO || kb == K_ZERO) return mk_zero(s);
    }
    u64 ma, mb, hi, lo;
    s32 ea, eb, e;
    unpack(&a, &ma, &ea); unpack(&b, &mb, &eb);
    umul(ma, mb, &hi, &lo);
    e = ea + eb - 16382;
    if (!(hi >> 63)) { hi = hi << 1 | lo >> 63; lo <<= 1; e--; }
    return round_pack(c, s, e, hi, lo, PC(c));
}

static f80 f_div(struct cpu *c, f80 a, f80 b, u32 *stop) {
    u32 ka = classify(&a), kb = classify(&b), s = (a.se ^ b.se) >> 15;
    *stop = 0;
    if (UNLIKELY(ka >= K_QNAN || kb >= K_QNAN)) return nan_result(c, &a, ka, &b, kb, stop);
    if (UNLIKELY(ka != K_NORM || kb != K_NORM)) {
        if ((ka == K_INF && kb == K_INF) || (ka == K_ZERO && kb == K_ZERO)) { *stop = exc(c, IE); return INDEF; }
        if (kb == K_ZERO && ka != K_INF) { if ((*stop = exc(c, ZE))) return a; return mk_inf(s); }
        if (ka == K_DEN || kb == K_DEN) if ((*stop = exc(c, DE))) return a;
        if (ka == K_INF) return mk_inf(s);
        if (kb == K_INF || ka == K_ZERO) return mk_zero(s);
    }
    u64 ma, mb, q, r, lo;
    s32 ea, eb, e;
    unpack(&a, &ma, &ea); unpack(&b, &mb, &eb);
    e = ea - eb + 16383;
    if (ma >= mb) q = div128(ma >> 1, ma << 63, mb, &r);
    else { q = div128(ma, 0, mb, &r); e--; }
    /* 余数和除数比较得到舍入所需的半位与粘滞位 */
    if (!r) lo = 0;
    else { u64 t = mb - r; lo = r > t ? 0xc000000000000000ull : r == t ? 1ull << 63 : 1ull << 62; }
    return round_pack(c, s, e, q, lo, PC(c));
}

static f80 f_sqrt(struct cpu *c, f80 a, u32 *stop) {
    u32 k = classify(&a);
    *stop = 0;
    if (k >= K_QNAN) return nan_result(c, &a, k, &ZERO, K_ZERO, stop);
    if (k == K_ZERO) return a;
    if (a.se >> 15) { *stop = exc(c, IE); return INDEF; }
    if (k == K_INF) return a;
    if (k == K_DEN && (*stop = exc(c, DE))) return a;
    u64 m;
    s32 e;
    unpack(&a, &m, &e);
    /* 被开方数取成 128 位 (hi:lo)，在 [2^126, 2^128) 内；逐位开方得到 64 位根 */
    s32 ue = e - 16383;
    u64 hi = m, lo = 0;
    if (!(ue & 1)) { lo = hi << 63; hi >>= 1; }
    s32 re = (ue - (ue & 1)) / 2 + 16383;
    u64 root = 0, rh = 0, rl = 0;                         /* 余数 rh:rl */
    for (int n = 0; n < 64; n++) {
        rh = rh << 2 | rl >> 62; rl = rl << 2 | hi >> 62;
        hi = hi << 2 | lo >> 62; lo <<= 2;
        u64 th = root >> 62, tl = root << 2 | 1;
        root <<= 1;
        if (rh > th || (rh == th && rl >= tl)) { rh -= th + (rl < tl); rl -= tl; root |= 1; }
    }
    u64 rest = 0;
    if (rh | rl) rest = (rh || rl > root) ? 0xc000000000000000ull : 1ull << 62;
    return round_pack(c, 0, re, root, rest, PC(c));
}

/* 取整：返回 64 位绝对值，*inexact 说明是否丢了小数；超出 64 位返回 0 并置 *big */
static u64 to_int(const f80 *a, u32 rc, int *inexact, int *big, int *up) {
    u64 m = a->m, v, frac;
    s32 e = (a->se & 0x7fff) - 16383;
    u32 s = a->se >> 15;
    *inexact = *big = *up = 0;
    if (!m) return 0;
    if (e > 63) { *big = 1; return 0; }
    if (e == 63) return m;
    if (e >= 0) { v = m >> (63 - e); frac = m << (e + 1); }
    else if (e == -1 && m >> 63) { v = 0; frac = m; }
    else { v = 0; frac = 1; }
    if (frac) {
        *inexact = 1;
        *up = rc == RC_NEAR ? (frac > 1ull << 63 || (frac == 1ull << 63 && (v & 1))) : rc == RC_UP ? !s : rc == RC_DOWN ? s : 0;
        if (*up && !++v) *big = 1;
    }
    return v;
}
static f80 from_u64(u64 v, u32 s) {
    if (!v) return mk_zero(s);
    int k = clz64(v);
    f80 r = { v << k, (u16)((16383 + 63 - k) | s << 15), { 0 } };
    return r;
}
INLINE f80 from_s64(s64 v) { return v < 0 ? from_u64(-(u64)v, 1) : from_u64((u64)v, 0); }

static f80 f_rndint(struct cpu *c, f80 a, u32 *stop) {
    u32 k = classify(&a);
    int inexact, big, up;
    *stop = 0;
    if (k >= K_QNAN) return nan_result(c, &a, k, &ZERO, K_ZERO, stop);
    if (k == K_INF || k == K_ZERO || (a.se & 0x7fff) >= 16383 + 63) return a;
    if (k == K_DEN && (*stop = exc(c, DE))) return a;
    u64 v = to_int(&a, RC(c), &inexact, &big, &up);
    if (inexact) { exc(c, PE); if (up) c->fsw |= C1; }
    if (big) { f80 r = { 1ull << 63, (u16)((16383 + 64) | (a.se & 0x8000)), { 0 } }; return r; }
    return from_u64(v, a.se >> 15);
}

/* ---- 单双精度转换 ---- */
static f80 from_f32(struct cpu *c, u32 v, u32 *stop) {
    u32 e = v >> 23 & 0xff, m = v & 0x7fffff, s = v >> 31;
    f80 r;
    *stop = 0;
    if (e == 0xff) {
        r.se = (u16)(0x7fff | s << 15); r.m = 1ull << 63 | (u64)m << 40;
        if (m && !(m >> 22)) { *stop = exc(c, IE); r.m |= 1ull << 62; }
        return r;
    }
    if (!e) {
        if (!m) return mk_zero(s);
        *stop = exc(c, DE);
        int k = __builtin_clz(m);
        r.m = (u64)m << (32 + k); r.se = (u16)((16383 - 126 + 8 - k) | s << 15);
        return r;
    }
    r.m = 1ull << 63 | (u64)m << 40; r.se = (u16)((e + 16383 - 127) | s << 15);
    return r;
}
static f80 from_f64(struct cpu *c, u64 v, u32 *stop) {
    u32 e = (u32)(v >> 52) & 0x7ff, s = (u32)(v >> 63);
    u64 m = v & 0xfffffffffffffull;
    f80 r;
    *stop = 0;
    if (e == 0x7ff) {
        r.se = (u16)(0x7fff | s << 15); r.m = 1ull << 63 | m << 11;
        if (m && !(m >> 51)) { *stop = exc(c, IE); r.m |= 1ull << 62; }
        return r;
    }
    if (!e) {
        if (!m) return mk_zero(s);
        *stop = exc(c, DE);
        int k = clz64(m);
        r.m = m << k; r.se = (u16)((16383 - 1022 + 11 - k) | s << 15);
        return r;
    }
    r.m = 1ull << 63 | m << 11; r.se = (u16)((e + 16383 - 1023) | s << 15);
    return r;
}
/* 存成窄格式；*stop 非零时不写内存 */
static u64 to_narrow(struct cpu *c, const f80 *a, int dbl, u32 *stop) {
    const u32 mb = dbl ? 52 : 23, emax = dbl ? 0x7ff : 0xff, bias = dbl ? 1023 : 127, sbit = dbl ? 63 : 31;
    u32 k = classify(a), s = a->se >> 15, rc = RC(c);
    u64 sign = (u64)s << sbit, m = a->m;
    *stop = 0;
    if (k == K_BAD) { *stop = exc(c, IE); return (u64)(dbl ? 0xfff8000000000000ull : 0xffc00000u); }
    if (is_nan_kind(k)) {
        if (k == K_SNAN) *stop = exc(c, IE);
        return sign | (u64)emax << mb | ((m | 1ull << 62) << 1 >> 1) >> (63 - mb);
    }
    if (k == K_INF) return sign | (u64)emax << mb;
    if (k == K_ZERO) return sign;
    s32 e = (a->se & 0x7fff) - 16383 + (s32)bias;
    if (k == K_DEN) e = -20000;                           /* 80 位非规格化数在窄格式里一定下溢 */
    u32 drop = 63 - mb;                                   /* 要去掉的低位数 */
    int tiny = 0;
    u64 v, rest, half;
    if (e <= 0) {
        tiny = 1;
        if (e == 0) {                                     /* 舍入后可能正好到最小规格化数 */
            u64 h = 1ull << (drop - 1), l = m & ((1ull << drop) - 1);
            int up = rc == RC_NEAR ? l > h || (l == h && (m >> drop & 1)) : rc == RC_UP ? !s && l : rc == RC_DOWN ? s && l : 0;
            if (up && (m | ((1ull << drop) - 1)) == ~0ull) tiny = 0;
        }
        if (tiny && !(c->fcw & UE)) { *stop = exc(c, UE); return 0; }
        drop += (u32)(1 - e);
        e = 0;
    }
    if (drop >= 65) { v = 0; rest = 1; half = 2; }
    else if (drop == 64) { v = 0; rest = m; half = 1ull << 63; }
    else { v = m >> drop; rest = m & ((1ull << drop) - 1); half = 1ull << (drop - 1); }
    if (rest) {
        int up = rc == RC_NEAR ? rest > half || (rest == half && (v & 1)) : rc == RC_UP ? !s : rc == RC_DOWN ? s : 0;
        if (tiny) exc(c, UE);
        if (up) { v++; c->fsw |= C1; }
        if (v >> (mb + 1)) { v >>= 1; e++; }
        else if (!e && v >> mb) e = 1;
    }
    if (e >= (s32)emax) {
        if (!(c->fcw & OE)) { c->fsw &= (u16)~C1; *stop = exc(c, OE); return 0; }
        exc(c, OE | PE);
        if (rc == RC_NEAR || (rc == RC_UP && !s) || (rc == RC_DOWN && s)) { c->fsw |= C1; return sign | (u64)emax << mb; }
        clr_c1(c);
        return sign | (((u64)emax << mb) - 1);
    }
    if (rest) exc(c, PE);                                 /* 精度异常不阻止写入 */
    return sign | (u64)(u32)e << mb | (v & ((1ull << mb) - 1));
}

/* 存成整数；bits = 16/32/64 */
static u64 to_integer(struct cpu *c, const f80 *a, u32 bits, int chop, u32 *stop) {
    u32 k = classify(a), s = a->se >> 15;
    int inexact = 0, big = 1, up = 0;
    u64 v = 0;
    *stop = 0;
    if (k <= K_DEN) v = to_int(a, chop ? RC_ZERO : RC(c), &inexact, &big, &up);
    if (big || v > (1ull << (bits - 1)) - (s ? 0 : 1)) { clr_c1(c); *stop = exc(c, IE); return 1ull << (bits - 1); }
    if (inexact) { exc(c, PE); if (up) c->fsw |= C1; }
    return s ? -v : v;
}

/* ---- 比较 ---- 返回 C3|C2|C0 */
static u32 f_cmp(struct cpu *c, const f80 *a, const f80 *b, int quiet, u32 *stop) {
    u32 ka = classify(a), kb = classify(b);
    *stop = 0;
    if (ka >= K_QNAN || kb >= K_QNAN) {
        if (!quiet || ka >= K_SNAN || kb >= K_SNAN) *stop = exc(c, IE);
        return C3 | C2 | C0;
    }
    if (ka == K_DEN || kb == K_DEN) *stop = exc(c, DE);
    if (ka == K_ZERO && kb == K_ZERO) return C3;
    u32 sa = a->se >> 15, sb = b->se >> 15;
    if (ka == K_ZERO) return sb ? 0 : C0;
    if (kb == K_ZERO) return sa ? C0 : 0;
    if (sa != sb) return sa ? C0 : 0;
    s32 ea = a->se & 0x7fff, eb = b->se & 0x7fff;
    if (!ea) ea = 1;                                      /* 伪非规格化数与指数 1 等值 */
    if (!eb) eb = 1;
    if (ea == eb && a->m == b->m) return C3;
    int less = ea < eb || (ea == eb && a->m < b->m);
    return (u32)less != sa ? C0 : 0;
}
static void cmp_eflags(struct cpu *c, u32 cc) {
    c->fz = cc & C3 ? 0 : 1; c->fs = cc & C2 ? 0 : 1; c->fc = cc & C0 ? 0xc0000000u : 0;
}

/* ---- 超越函数 ---- */
/* 交错或同号级数：1 -/+ z*(c0 -/+ z*(c1 ...))，结果 Q0.64；返回 0 表示恰好是 1 */
static u64 poly_alt(const u64 *t, int n, u64 z) {
    u64 v = t[n - 1];
    for (int k = n - 2; k >= 0; k--) v = t[k] - mulhi(z, v);
    return -mulhi(z, v);
}
static f80 mul_q64(struct cpu *c, u32 s, u64 m, s32 e, u64 q) {        /* m*2^(e-16383-63) * q(Q0.64)；q==0 表示 1 */
    u64 hi, lo;
    if (!q) return round_pack(c, s, e, m, 0, 64);
    umul(m, q, &hi, &lo);
    if (!(hi >> 63)) { hi = hi << 1 | lo >> 63; lo <<= 1; e--; }
    return round_pack(c, s, e, hi, lo, 64);
}
INLINE void norm128(u64 *hi, u64 *lo, s32 *e) {
    if (!*hi) { *hi = *lo; *lo = 0; *e -= 64; }
    if (!*hi) return;
    int k = clz64(*hi);
    if (k) { *hi = *hi << k | *lo >> (64 - k); *lo <<= k; *e -= k; }
}
/* 角度约化：|x| -> r（m,e 规格化）、象限 n，*neg 表示 r 为负。用处理器同款 66 位 pi。 */
static void trig_reduce(u64 *m, s32 *e, u32 *n, u32 *neg) {
    *n = *neg = 0;
    if (*e < 16382 || (*e == 16382 && *m <= 0xc90fdaa22168c234ull)) return;      /* |x| <= pi/4 */
    const u64 dh = 0xc, dl = 0x90fdaa22168c234cull;       /* pi/2 * 2^67 */
    u64 rh = 0, rl = *m;
    u32 q = 0;
    for (s32 k = *e - 16383 + 4; k > 0; k--) {
        rh = rh << 1 | rl >> 63; rl <<= 1;
        q <<= 1;
        if (rh > dh || (rh == dh && rl >= dl)) { rh -= dh + (rl < dl); rl -= dl; q |= 1; }
    }
    u64 th = rh << 1 | rl >> 63, tl = rl << 1;
    if (th > dh || (th == dh && tl > dl)) { u64 nl = dl - rl; rh = dh - rh - (dl < rl); rl = nl; q++; *neg = 1; }
    *n = q & 3;
    *e = 16383 - 4 + 64;
    norm128(&rh, &rl, e);
    if (rl >> 63) { if (!++rh) { rh = 1ull << 63; ++*e; } }
    *m = rh;
}
INLINE u64 square_q64(u64 m, s32 e) {                      /* r = m*2^(e-16383-63) < 1 -> r^2（Q0.64） */
    s32 k = 16382 - e;                                    /* r 的 Q0.64 表示要右移的位数 */
    if (k >= 32) return 0;
    u64 r = m >> k;
    return mulhi(r, r);
}
static f80 k_sin(struct cpu *c, u32 s, u64 m, s32 e) {
    u64 q = poly_alt(sin_c, 10, square_q64(m, e));
    if (q || e < 64) {
        f80 r = mul_q64(c, s, m, e, q);
        if (e <= 0) exc(c, UE);                           /* 非规格化的结果总算下溢 */
        return r;
    }
    return m == 1ull << 63 ? round_pack(c, s, e - 1, ~0ull, ~0ull, 64) : round_pack(c, s, e, m - 1, ~0ull, 64);   /* 比 x 略小 */
}
static f80 k_cos(struct cpu *c, u32 s, u64 m, s32 e) {
    u64 z = square_q64(m, e), q = poly_alt(cos_c, 10, z);
    /* 角度极小时 cos 略小于 1：给一个粘滞位 */
    if (!q) return m ? round_pack(c, s, 16382, ~0ull, ~0ull, 64) : ONE;
    return round_pack(c, s, 16382, q << clz64(q), 1, 64);
}
/* 返回 0 正常；1 参数超界（C2=1）；2 放弃 */
static u32 trig(struct cpu *c, f80 a, f80 *sinr, f80 *cosr, f80 *tanr) {
    u32 k = classify(&a), stop, n, neg, s = a.se >> 15;
    c->fsw &= (u16)~C2;
    if (k >= K_INF) {
        if (k == K_INF) { stop = exc(c, IE); a = INDEF; } else a = nan_result(c, &a, k, &ZERO, K_ZERO, &stop);
        if (sinr) *sinr = a;
        if (cosr) *cosr = a;
        if (tanr) *tanr = a;
        return stop ? 2 : 0;
    }
    if (k == K_ZERO) { if (sinr) *sinr = a; if (cosr) *cosr = ONE; if (tanr) *tanr = a; return 0; }
    if (k == K_DEN && exc(c, DE)) return 2;
    if ((a.se & 0x7fff) >= 16383 + 63) { c->fsw |= C2; return 1; }
    u64 m;
    s32 e;
    unpack(&a, &m, &e);
    trig_reduce(&m, &e, &n, &neg);
    u32 rs = s ^ neg ^ 0;
    if (sinr) *sinr = n & 1 ? k_cos(c, s ^ (n >> 1), m, e) : k_sin(c, rs ^ (n >> 1), m, e);
    if (cosr) *cosr = n & 1 ? k_sin(c, 1 ^ neg ^ (n >> 1), m, e) : k_cos(c, n >> 1, m, e);
    if (tanr) {
        u64 z = square_q64(m, e), sq = poly_alt(sin_c, 10, z), cq = poly_alt(cos_c, 10, z), hi, lo, r, q;
        s32 te = e;
        if (!sq) sq = ~0ull;
        if (!cq) cq = ~0ull;
        umul(m, sq, &hi, &lo);                            /* 分子 = m*sin 级数 */
        norm128(&hi, &lo, &te);
        s32 ce = 16382;
        int cz = clz64(cq);
        cq <<= cz; ce -= cz;
        if (n & 1) {                                      /* -cos/sin */
            if (cq >= hi) { q = div128(cq >> 1, cq << 63, hi, &r); te = ce - te + 16383; } else { q = div128(cq, 0, hi, &r); te = ce - te + 16382; }
            *tanr = round_pack(c, rs ^ 1, te, q, 1, 64);
        } else {
            if (e <= 0) { *tanr = mul_q64(c, rs, m, e, 0); exc(c, UE); }
            else {
                if (hi >= cq) { q = div128(hi >> 1, hi << 63 | lo >> 1, cq, &r); te = te - ce + 16383; } else { q = div128(hi, lo, cq, &r); te = te - ce + 16382; }
                *tanr = round_pack(c, rs, te, q, 1, 64);
            }
        }
    }
    exc(c, PE);
    return 0;
}

static q128 q_add(q128 a, q128 b) { q128 r; r.lo = a.lo + b.lo; r.hi = a.hi + b.hi + (r.lo < a.lo); return r; }
static q128 q_sub(q128 a, q128 b) { q128 r; r.lo = a.lo - b.lo; r.hi = a.hi - b.hi - (a.lo < b.lo); return r; }
/* m*2^(e-16383-63) 转成小数位为 frac 的 128 位定点 */
static q128 to_q(u64 m, s32 e, u32 frac) {
    s32 sh = (s32)frac - 63 + (e - 16383);                /* 左移位数 */
    q128 r = { 0, 0 };
    if (sh >= 64) r.hi = m << (sh - 64);
    else if (sh > 0) { r.hi = m >> (64 - sh); r.lo = m << sh; }
    else if (sh > -64) r.lo = m >> -sh;
    return r;
}
static f80 from_q(struct cpu *c, u32 s, q128 v, u32 frac) {
    s32 e = 16383 + 63 - (s32)frac + 64;
    norm128(&v.hi, &v.lo, &e);
    return round_pack(c, s, e, v.hi, v.lo | 1, 64);
}
/* a/b 的规格化 64 位商 */
static void ratio(u64 an, s32 ae, u64 bn, s32 be, u64 *q, s32 *e) {
    u64 r;
    if (an >= bn) { *q = div128(an >> 1, an << 63, bn, &r); *e = ae - be + 16383; }
    else { *q = div128(an, 0, bn, &r); *e = ae - be + 16382; }
    if (r > bn - r && !++*q) { *q = 1ull << 63; ++*e; }
}

/* a/(b:bl) 的 128 位商，规格化 */
static void ratio2(u64 an, s32 ae, u64 bn, u64 bl, s32 be, u64 *q, u64 *ql, s32 *e) {
    u64 r, r2;
    if (an >= bn) { *q = div128(an >> 1, an << 63, bn, &r); *e = ae - be + 16383; }
    else { *q = div128(an, 0, bn, &r); *e = ae - be + 16382; }
    *ql = div128(r, 0, bn, &r2);
    if (bl) {                                             /* 除数的低位：商乘 (1 - bl/2^64/bn) */
        u64 x = mulhi(*q, bl), y;
        if (x >= bn) { x -= bn; --*q; }
        y = div128(x, 0, bn, &r2);
        if (*ql < y) --*q;
        *ql -= y;
    }
    if (!(*q >> 63)) { *q = *q << 1 | *ql >> 63; *ql <<= 1; --*e; }
}
static f80 f_patan(struct cpu *c, f80 y, f80 x, u32 *stop) {
    u32 ky = classify(&y), kx = classify(&x), sy = y.se >> 15, sx = x.se >> 15;
    static const q128 zero = { 0, 0 };
    *stop = 0;
    if (ky >= K_QNAN || kx >= K_QNAN) return nan_result(c, &y, ky, &x, kx, stop);
    if ((ky == K_DEN || kx == K_DEN) && (*stop = exc(c, DE))) return y;
    if (ky == K_ZERO || (kx == K_INF && ky != K_INF)) {
        if (sx) return from_q(c, sy, pi_q126, 126);
        return mk_zero(sy);
    }
    if (ky == K_INF && kx == K_INF) {
        q128 q = pi2_q126, h = { q.hi >> 1, q.lo >> 1 | q.hi << 63 };
        return from_q(c, sy, sx ? q_add(q, h) : h, 126);
    }
    if (kx == K_ZERO || ky == K_INF) return from_q(c, sy, pi2_q126, 126);
    u64 my, mx, q;
    s32 ey, ex, e;
    unpack(&y, &my, &ey); unpack(&x, &mx, &ex);
    u32 inv = ey > ex || (ey == ex && my > mx);
    if (inv) ratio(mx, ex, my, ey, &q, &e); else ratio(my, ey, mx, ex, &q, &e);     /* q <= 1 */
    /* 比值太小时，加上象限常数后看不出来；没有象限常数时结果就是比值本身 */
    q128 base = zero, v;
    u32 k = 0;
    if (e >= 16383) k = 32;
    else if (e >= 16383 - 6) k = (u32)((q >> (16382 - e) >> 58) + 1) >> 1;
    u64 t = q;
    s32 te = e;
    u32 tneg = 0;
    if (k) {                                              /* t = (q-c)/(1+q*c) */
        q128 qq = to_q(q, e, 126), cc = { (u64)k << 57, 0 }, den, num;
        tneg = qq.hi < cc.hi;
        num = tneg ? q_sub(cc, qq) : q_sub(qq, cc);
        u64 h, l;
        if (k == 32) { h = qq.hi; l = qq.lo; }
        else umul(qq.hi, (u64)k << 59, &h, &l);           /* q*c，Q2.62 * Q0.64 -> Q2.126 */
        den.hi = h + (1ull << 62); den.lo = l;
        s32 ne = 16383 + 1, de = 16383 + 1;
        norm128(&num.hi, &num.lo, &ne); norm128(&den.hi, &den.lo, &de);
        base = atan_t[k];
        if (num.hi) ratio(num.hi, ne, den.hi, de, &t, &te); else { t = 0; te = 0; }
    }
    if (t && te < 16383 - 40) v = to_q(t, te, 126);
    else if (t) {
        u64 z = square_q64(t, te), pq = poly_alt(odd_c, 12, z), h = t, l = 0;
        if (pq) umul(t, pq, &h, &l);
        s32 xe = te;
        norm128(&h, &l, &xe);
        if (!k && !inv && !sx) return round_pack(c, sy, xe, h, l | 1, 64);
        v = to_q(h, xe, 126);
    } else v = zero;
    if (!k && !inv && !sx) return round_pack(c, sy, te, t, 1, 64);
    v = tneg ? q_sub(base, v) : q_add(base, v);
    if (inv) v = q_sub(pi2_q126, v);
    if (sx) v = q_sub(pi_q126, v);
    return from_q(c, sy, v, 126);
}

INLINE void shr128(u64 *hi, u64 *lo, u32 n) {
    if (n >= 128) *hi = *lo = 0;
    else if (n >= 64) { *lo = n == 64 ? *hi : *hi >> (n - 64); *hi = 0; }
    else if (n) { *lo = *lo >> n | *hi << (64 - n); *hi >>= n; }
}
static f80 f_2xm1(struct cpu *c, f80 a, u32 *stop) {
    u32 k = classify(&a), s = a.se >> 15;
    *stop = 0;
    if (k >= K_QNAN) return nan_result(c, &a, k, &ZERO, K_ZERO, stop);
    if (k == K_ZERO) return a;
    if (k == K_INF) { if (!s) return a; a = ONE; a.se |= 0x8000; return a; }
    if (k == K_DEN && (*stop = exc(c, DE))) return a;
    u64 m;
    s32 e;
    unpack(&a, &m, &e);
    if (e >= 16383) {                                     /* 只定义在 [-1, 1] */
        if (e == 16383 && m == 1ull << 63) { f80 r = ONE; if (s) r.se = 0x8000 | 16382; exc(c, PE); return r; }
        return a;
    }
    /* x = k/16 + f，|f| <= 1/32 */
    u32 j = e >= 16383 - 5 ? (u32)((m >> (16382 - e) >> 59) + 1) >> 1 : 0;
    u64 f = m;
    s32 fe = e;
    u32 fneg = s;
    if (j) {
        q128 x = to_q(m, e, 126), cc = { (u64)j << 58, 0 }, d;
        u32 below = x.hi < cc.hi;
        d = below ? q_sub(cc, x) : q_sub(x, cc);
        fneg = s ^ below;
        fe = 16383 + 1;
        norm128(&d.hi, &d.lo, &fe);
        f = d.hi;
    }
    u64 h = 0, l = 0;
    s32 he = 0;
    if (f) {                                              /* p = |f| * G(f) */
        s32 sh = 16382 - fe;
        u64 fq = sh < 64 ? f >> sh : 0, g = exp_c[13], xh, xl;
        for (int n = 12; n >= 1; n--) g = fneg ? exp_c[n] - mulhi(fq, g) : exp_c[n] + mulhi(fq, g);
        q128 T, G;                                        /* G = ln2 ± f*g，128 位 */
        umul(f, g, &T.hi, &T.lo);
        shr128(&T.hi, &T.lo, (u32)sh);
        G = fneg ? q_sub(ln2_q128, T) : q_add(ln2_q128, T);
        umul(f, G.hi, &h, &l);
        umul(f, G.lo, &xh, &xl);
        l += xh; h += l < xh;
        he = fe;
        norm128(&h, &l, &he);
    }
    if (!j) return round_pack(c, s, he, h, l | 1, 64);
    q128 t = exp_t[s ? 16 - (s32)j : 16 + (s32)j], one = { 1ull << 62, 0 }, v = t;
    if (h) {
        q128 d;                                           /* d = p * T，Q0.128 * Q2.126 -> Q2.126 */
        u64 x;
        shr128(&h, &l, (u32)(16382 - he));
        umul(h, t.hi, &d.hi, &d.lo);
        x = mulhi(h, t.lo); d.lo += x; d.hi += d.lo < x;
        x = mulhi(l, t.hi); d.lo += x; d.hi += d.lo < x;
        v = fneg ? q_sub(t, d) : q_add(t, d);
    }
    return s ? from_q(c, 1, q_sub(one, v), 126) : from_q(c, 0, q_sub(v, one), 126);
}

/* log2(m * 2^(e-16383-63))；结果规格化为 (h:l, *re)，符号 *rs。xp1 非零时参数是 1+x 的 x（带符号 xs）。 */
static void k_log2(u64 m, s32 e, u32 xp1, u32 xs, u64 *h, u64 *l, s32 *re, u32 *rs) {
    s32 k = 0, j = 0;
    u64 t, tl = 0;
    s32 te;
    u32 tneg = 0;
    q128 one = { 1ull << 62, 0 }, a;
    if (xp1 && e < 16383 - 6) {                           /* s = x/(2+x)，保持相对精度 */
        q128 x = to_q(m, e, 126), d = { 1ull << 63, 0 };
        d = xs ? q_sub(d, x) : q_add(d, x);
        s32 de = 16383 + 1;
        norm128(&d.hi, &d.lo, &de);
        ratio2(m, e, d.hi, d.lo, de, &t, &tl, &te);
        tneg = xs;
    } else {
        if (xp1) { a = to_q(m, e, 126); a = xs ? q_sub(one, a) : q_add(one, a); }
        else { a.hi = m >> 1; a.lo = m << 63; k = e - 16383; a.hi = m >> 1; }
        /* a 是 Q2.126；规格化到 [1,2) 再折到 [0.75,1.5) */
        int z = clz64(a.hi);
        if (z == 0) { a.lo = a.lo >> 1 | a.hi << 63; a.hi >>= 1; k++; }
        else if (z > 1) { int n = z - 1; a.hi = a.hi << n | a.lo >> (64 - n); a.lo <<= n; k -= n; }
        if (a.hi >= 3ull << 61) { a.lo = a.lo >> 1 | a.hi << 63; a.hi >>= 1; k++; }
        j = (s32)((a.hi + (1ull << 56)) >> 57) - 32;       /* 最近的 1+j/32 */
        q128 cc = { (u64)(32 + j) << 57, 0 }, num, den;
        tneg = a.hi < cc.hi;
        num = tneg ? q_sub(cc, a) : q_sub(a, cc);
        den = q_add(a, cc);
        s32 ne = 16384, de = 16384;
        norm128(&num.hi, &num.lo, &ne); norm128(&den.hi, &den.lo, &de);
        if (num.hi) ratio2(num.hi, ne, den.hi, den.lo, de, &t, &tl, &te); else { t = 0; te = 0; }
    }
    u64 ph = 0, pl = 0;
    s32 pe = 0;
    if (t) {                                              /* 2/ln2 * atanh(t) */
        u64 z = square_q64(t, te), v = odd_c[7], xh, xl, vh, vl;
        for (int n = 6; n >= 0; n--) v = odd_c[n] + mulhi(z, v);
        umul(t, t, &xh, &xl);                             /* V = t^2 * v，128 位：atanh(t)/t - 1 */
        s32 ze = 2 * (16382 - te);
        umul(xh, v, &vh, &vl);
        umul(xl, v, &xh, &xl);
        vl += xh; vh += vl < xh;
        shr128(&vh, &vl, (u32)ze);
        umul(t, two_over_ln2.hi, &ph, &pl);               /* P = t * 2/ln2 */
        xh = mulhi(t, two_over_ln2.lo); pl += xh; ph += pl < xh;
        xh = mulhi(tl, two_over_ln2.hi); pl += xh; ph += pl < xh;
        u64 p0 = ph, p1 = pl;                             /* P += P * V */
        umul(p0, vh, &xh, &xl);
        pl += xl; ph += xh + (pl < xl);
        xh = mulhi(p0, vl); pl += xh; ph += pl < xh;
        xh = mulhi(p1, vh); pl += xh; ph += pl < xh;
        pe = te + 2;
        norm128(&ph, &pl, &pe);
    }
    if (!k && !j) { *h = ph; *l = pl; *re = pe; *rs = tneg; return; }
    /* 定点相加：Q16.112，有符号 */
    q128 v = { 0, 0 }, lg = log_t[j + 8], p = to_q(ph, pe, 112);
    if (pe - 16383 + 112 - 63 > 0 && pl) { s32 sh = pe - 16383 + 112 - 63; if (sh < 64) { u64 add = pl >> (64 - sh); p.lo += add; p.hi += p.lo < add; } }
    v = j < 0 ? q_sub(v, lg) : lg;
    v = tneg ? q_sub(v, p) : q_add(v, p);
    v.hi += (u64)(s64)k << 48;
    *rs = (u32)(v.hi >> 63);
    if (*rs) { q128 n0 = { 0, 0 }; v = q_sub(n0, v); }
    *re = 16383 + 15;
    norm128(&v.hi, &v.lo, re);
    *h = v.hi; *l = v.lo;
}
static f80 mul_log(struct cpu *c, u32 s, u64 h, u64 l, s32 le, u64 m, s32 e) {
    u64 ph, pl, xh, xl;
    umul(h, m, &ph, &pl);
    umul(l, m, &xh, &xl);
    pl += xh; ph += pl < xh;
    e = e + le - 16382;
    norm128(&ph, &pl, &e);
    return round_pack(c, s, e, ph, pl | 1, 64);
}

static f80 f_yl2x(struct cpu *c, f80 y, f80 x, int xp1, u32 *stop) {
    u32 ky = classify(&y), kx = classify(&x), sy = y.se >> 15, sx = x.se >> 15, rs;
    u64 my, mx, h, l;
    s32 ey, ex, e;
    *stop = 0;
    if (ky >= K_QNAN || kx >= K_QNAN) return nan_result(c, &y, ky, &x, kx, stop);
    if (xp1) {
        if (kx == K_ZERO) { if (ky == K_INF) goto invalid; return mk_zero(sx ^ sy); }
        if (kx == K_INF) { if (sx || ky == K_ZERO) goto invalid; return mk_inf(sy); }
    } else {
        if (kx == K_ZERO) {
            if (ky == K_ZERO) goto invalid;
            if (ky == K_INF) return mk_inf(sy ^ 1);
            if ((*stop = exc(c, ZE))) return y;
            return mk_inf(sy ^ 1);
        }
        if (sx) goto invalid;
        if (kx == K_INF) { if (ky == K_ZERO) goto invalid; return mk_inf(sy); }
    }
    if ((ky == K_DEN || kx == K_DEN) && (*stop = exc(c, DE))) return y;
    unpack(&x, &mx, &ex);
    if (xp1 && sx && ex >= 16383) return y;               /* 超出定义域 */
    int is_one = !xp1 && ex == 16383 && mx == 1ull << 63;
    u32 lneg = xp1 ? sx : ex < 16383;
    if (ky == K_INF) { if (is_one) goto invalid; return mk_inf(sy ^ lneg); }
    if (ky == K_ZERO) return mk_zero(is_one ? sy : sy ^ lneg);
    if (is_one) return mk_zero(sy);
    unpack(&y, &my, &ey);
    k_log2(mx, ex, (u32)xp1, sx, &h, &l, &e, &rs);
    return mul_log(c, sy ^ rs, h, l, e, my, ey);
invalid:
    *stop = exc(c, IE);
    return INDEF;
}

static f80 f_scale(struct cpu *c, f80 a, f80 b, u32 *stop) {
    u32 ka = classify(&a), kb = classify(&b);
    *stop = 0;
    if (ka >= K_QNAN || kb >= K_QNAN) return nan_result(c, &a, ka, &b, kb, stop);
    if (kb == K_INF) {
        if (b.se >> 15) { if (ka == K_INF) goto invalid; return mk_zero(a.se >> 15); }
        if (ka == K_ZERO) goto invalid;
        return mk_inf(a.se >> 15);
    }
    if ((ka == K_DEN || kb == K_DEN) && (*stop = exc(c, DE))) return a;
    if (ka == K_INF || ka == K_ZERO || kb == K_ZERO) { if (ka == K_DEN) goto go; return a; }
go:;
    int ix, big, up;
    u64 v = kb == K_ZERO ? 0 : to_int(&b, RC_ZERO, &ix, &big, &up);
    s32 n = (kb != K_ZERO && big) || v > 0x10000 ? 0x10000 : (s32)v, e;
    if (b.se >> 15) n = -n;
    u64 m;
    unpack(&a, &m, &e);
    e += n;
    if (!(c->fcw & OE) && e - 24576 > 0x7ffe) { exc(c, OE | PE); c->fsw |= C1; return mk_inf(a.se >> 15); }     /* 调整指数后还是放不下 */
    if (!(c->fcw & UE) && e + 24576 < 1) { exc(c, UE | PE); return mk_zero(a.se >> 15); }
    return round_pack(c, a.se >> 15, e, m, 0, 64);
invalid:
    *stop = exc(c, IE);
    return INDEF;
}

static f80 f_prem(struct cpu *c, f80 a, f80 b, int ieee, u32 *stop) {
    u32 ka = classify(&a), kb = classify(&b), s = a.se >> 15, q = 0;
    *stop = 0;
    c->fsw &= (u16)~C2;
    if (ka >= K_QNAN || kb >= K_QNAN) return nan_result(c, &a, ka, &b, kb, stop);
    if (ka == K_INF || kb == K_ZERO) { *stop = exc(c, IE); return INDEF; }
    if ((ka == K_DEN || kb == K_DEN) && (*stop = exc(c, DE))) return a;
    c->fsw &= (u16)~(C0 | C1 | C2 | C3);
    if (ka == K_ZERO || kb == K_INF) return a;
    u64 ma, mb;
    s32 ea, eb;
    unpack(&a, &ma, &ea); unpack(&b, &mb, &eb);
    s32 d = ea - eb;
    if (d < -1 || (d < 0 && !ieee)) return ka == K_DEN ? round_pack(c, s, ea, ma, 0, 64) : a;
    if (d >= 64) {                                        /* 只减去一部分，C2=1 让程序继续 */
        s32 n = 32 + (d & 31), k;
        u64 r = ma;
        if (r >= mb) r -= mb;
        for (k = 0; k < n; k++) { u32 top = (u32)(r >> 63); r <<= 1; if (top || r >= mb) r -= mb; }
        c->fsw |= C2;
        if (!r) return mk_zero(s);
        s32 e = ea - n, z = clz64(r);
        return round_pack(c, s, e - z, r << z, 0, 64);
    }
    u64 r = ma;
    s32 e = eb;
    if (d < 0) {                                          /* ieee 且 d == -1：商为 0 或 1 */
        if (ma > mb) { r = mb + (mb - ma); q = 1; s ^= 1; e = eb - 1; }        /* |a| > |b|/2 */
        else { return a; }
        if (!r) return mk_zero(s);
        s32 z = clz64(r);
        c->fsw |= (q & 1) << 9;
        return round_pack(c, s, e - z, r << z, 0, 64);
    }
    if (r >= mb) { r -= mb; q = 1; }
    for (s32 k = 0; k < d; k++) { u32 top = (u32)(r >> 63); r <<= 1; q <<= 1; if (top || r >= mb) { r -= mb; q |= 1; } }
    if (ieee) {                                           /* 四舍六入到最近的偶数商 */
        u64 t = mb - r;
        if (r > t || (r == t && (q & 1))) { r = t; q++; s ^= 1; }
    }
    c->fsw |= (q >> 2 & 1) << 8 | (q >> 1 & 1) << 14 | (q & 1) << 9;
    if (!r) return mk_zero(a.se >> 15);
    s32 z = clz64(r);
    return round_pack(c, s, e - z, r << z, 0, 64);
}

/* ---- 栈 ---- */
static int underflow(struct cpu *c) { clr_c1(c); return (int)exc(c, IE | SF); }
static void push80(struct cpu *c, f80 v) {
    u32 n = (c->top - 1) & 7;
    if (UNLIKELY(!c->empty[n])) {
        u32 stop = exc(c, IE | SF);
        c->fsw |= C1;
        if (stop) return;
        v = INDEF;
    }
    c->top = n; c->st[n] = v; c->empty[n] = 0;
}
INLINE void pop80(struct cpu *c) { c->empty[c->top] = 1; c->top = (c->top + 1) & 7; }

static f80 arith(struct cpu *c, u32 op, f80 a, f80 b, u32 *stop) {
    switch (op) {
    case 0: return f_add(c, a, b, 0, stop);
    case 1: return f_mul(c, a, b, stop);
    case 4: return f_add(c, a, b, 1, stop);
    case 5: return f_add(c, b, a, 1, stop);
    case 6: return f_div(c, a, b, stop);
    default: return f_div(c, b, a, stop);
    }
}

/* 读内存操作数为 80 位：mf = 0 m32fp，1 m32int，2 m64fp，3 m16int */
static f80 load_mf(struct cpu *c, u32 a, u32 mf, u32 *stop, u32 *den) {
    f80 r;
    u32 sw = c->fsw, cw = c->fcw;
    *stop = *den = 0;
    if (mf == 1) return from_s64((s32)ld32(a));
    if (mf == 3) return from_s64((s16)ld16(a));
    /* 非规格化操作数异常排在无效、除零之后，先记下，由 mem_arith 决定要不要报 */
    c->fcw |= DE; c->fsw = (u16)(c->fsw & ~DE);
    r = mf ? from_f64(c, ld64(a), stop) : from_f32(c, ld32(a), stop);
    *den = c->fsw & DE;
    if (c->fsw & ~sw & IE || (*stop & IE) || (classify(&r) == K_QNAN && !(mf ? ld32(a + 4) & 0x80000 : ld32(a) & 0x400000))) r.m &= ~(1ull << 62);
    *stop = 0;
    c->fcw = (u16)cw; c->fsw = (u16)((c->fsw & ~(DE | IE)) | (sw & (DE | IE)));
    return r;
}
/* a 或 b 来自内存且是非规格化数：先看会不会有优先级更高的异常或 NaN */
static u32 den_first(struct cpu *c, u32 op, const f80 *a, const f80 *b) {
    u32 ka = classify(a), kb = classify(b);
    if (ka >= K_QNAN || kb >= K_QNAN) return 0;
    if (op == 1 && (ka == K_INF || kb == K_INF) && (ka == K_ZERO || kb == K_ZERO)) return 0;
    if (op == 6 && kb == K_ZERO && ka != K_INF) return 0;
    if (op == 7 && ka == K_ZERO && kb != K_INF) return 0;
    return exc(c, DE);
}

void fpu_init(struct cpu *c) {
    c->fcw = 0x37f; c->fsw = 0; c->top = 0; c->fip = c->fdp = 0; c->fopcode = 0;
    memset(c->empty, 1, 8);
}
static u32 read_sw(struct cpu *c) {
    u32 v = (u32)(c->fsw & 0x477f) | c->top << 11;
    if (c->fsw & ~c->fcw & 0x3f) v |= 0x8080;
    return v;
}
static u32 full_tag(struct cpu *c) {
    u32 t = 0;
    for (u32 n = 0; n < 8; n++) {
        u32 k = c->empty[n] ? 3 : classify(&c->st[n]) == K_NORM ? 0 : classify(&c->st[n]) == K_ZERO ? 1 : 2;
        t |= k << (n * 2);
    }
    return t;
}
static void write_sw(struct cpu *c, u32 v) { c->fsw = (u16)(v & 0x477f); c->top = v >> 11 & 7; }

void fpu_fsave(struct cpu *c, u8 *p, int with_regs, int w16) {
    u32 a = (u32)(uptr)p, r = a + (w16 ? 14 : 28);
    if (w16) {                                            /* 操作数前缀 66：16 位格式，指针只留低 16 位 */
        st16(a, c->fcw); st16(a + 2, read_sw(c)); st16(a + 4, full_tag(c));
        st16(a + 6, c->fip); st16(a + 8, 0x23); st16(a + 10, c->fdp); st16(a + 12, 0x2b);
    } else {
        st32(a, 0xffff0000u | c->fcw); st32(a + 4, 0xffff0000u | read_sw(c)); st32(a + 8, 0xffff0000u | full_tag(c));
        st32(a + 12, c->fip); st32(a + 16, 0x23u | (u32)(c->fopcode & 0x7ff) << 16); st32(a + 20, c->fdp); st32(a + 24, 0xffff0000u | 0x2b);
    }
    if (with_regs) for (u32 n = 0; n < 8; n++) { st64(r + n * 10, sti(c, n)->m); st16(r + 8 + n * 10, sti(c, n)->se); }
}
void fpu_frstor(struct cpu *c, const u8 *p, int with_regs, int w16) {
    u32 a = (u32)(uptr)p, r = a + (w16 ? 14 : 28), k = w16 ? 2 : 4, cw = ld16(a), sw = ld16(a + k), tag = ld16(a + 2 * k);
    u32 ip = w16 ? ld16(a + 6) : ld32(a + 12), op = w16 ? 0 : ld16(a + 18), dp = w16 ? ld16(a + 10) : ld32(a + 20);
    f80 t[8];
    if (with_regs) for (u32 n = 0; n < 8; n++) { t[n].m = ld64(r + n * 10); t[n].se = ld16(r + 8 + n * 10); }
    c->fcw = (u16)((cw & 0x1f3f) | 0x40); write_sw(c, sw);
    c->fip = ip; c->fdp = dp; c->fopcode = op & 0x7ff;
    for (u32 n = 0; n < 8; n++) c->empty[n] = (tag >> (n * 2) & 3) == 3;
    if (with_regs) for (u32 n = 0; n < 8; n++) *sti(c, n) = t[n];
}
void fpu_fxsave(struct cpu *c, u8 *p) {
    u32 a = (u32)(uptr)p, t = 0;
    for (u32 n = 0; n < 8; n++) t |= (u32)!c->empty[n] << n;
    st16(a, c->fcw); st16(a + 2, read_sw(c)); st16(a + 4, t); st16(a + 6, c->fopcode & 0x7ff);
    st32(a + 8, c->fip); st32(a + 12, 0x23); st32(a + 16, c->fdp); st32(a + 20, 0x2b);
    st32(a + 24, c->mxcsr); st32(a + 28, 0xffff);
    for (u32 n = 0; n < 8; n++) {
        st64(a + 32 + n * 16, sti(c, n)->m); st32(a + 40 + n * 16, sti(c, n)->se); st32(a + 44 + n * 16, 0);
        st64(a + 160 + n * 16, c->xmm[n].q[0]); st64(a + 168 + n * 16, c->xmm[n].q[1]);
    }
}
void fpu_fxrstor(struct cpu *c, const u8 *p) {
    u32 a = (u32)(uptr)p, t = ld8(a + 4);
    (void)ld8(a + 511);
    c->fcw = (u16)((ld16(a) & 0x1f3f) | 0x40); write_sw(c, ld16(a + 2));
    for (u32 n = 0; n < 8; n++) c->empty[n] = !(t >> n & 1);
    c->fopcode = ld16(a + 6) & 0x7ff; c->fip = ld32(a + 8); c->fdp = ld32(a + 16);
    c->mxcsr = ld32(a + 24) & 0xffff;
    for (u32 n = 0; n < 8; n++) {
        sti(c, n)->m = ld64(a + 32 + n * 16); sti(c, n)->se = ld16(a + 40 + n * 16);
        c->xmm[n].q[0] = ld64(a + 160 + n * 16); c->xmm[n].q[1] = ld64(a + 168 + n * 16);
    }
}

static f80 fld_const(struct cpu *c, u32 n) {
    static const struct { u64 m; u16 e; u8 up; } t[5] = { { FC_L2T }, { FC_L2E }, { FC_PI }, { FC_LG2 }, { FC_LN2 } };
    if (n == 0) return ONE;
    if (n == 6) return ZERO;
    u32 rc = RC(c);
    f80 r = { t[n - 1].m + ((rc == RC_NEAR && t[n - 1].up) || rc == RC_UP), t[n - 1].e, { 0 } };
    return r;
}

/* BCD */
static f80 load_bcd(u32 a) {
    u64 v = 0;
    u8 b[10];
    for (int k = 0; k < 10; k++) b[k] = ld8(a + (u32)k);
    for (int k = 8; k >= 0; k--) v = v * 100 + (b[k] >> 4) * 10u + (b[k] & 15);
    return from_u64(v, b[9] >> 7);
}
static u32 store_bcd(struct cpu *c, u32 a, const f80 *x) {
    u32 k = classify(x), s = x->se >> 15;
    int ix = 0, big = 1, up = 0;
    u64 v = 0;
    if (k <= K_DEN) v = to_int(x, RC(c), &ix, &big, &up);
    if (big || v > 999999999999999999ull) {
        clr_c1(c);
        if (exc(c, IE)) return 1;
        st64(a, 0xc000000000000000ull); st16(a + 8, 0xffff);
        return 0;
    }
    u8 b[10];
    for (int n = 0; n < 9; n++) {                         /* v 除以 100：用乘法，不用除法指令 */
        u64 q = mulhi(v >> 2, 0x28f5c28f5c28f5c3ull) >> 2;
        u32 r = (u32)(v - q * 100);
        b[n] = (u8)(r / 10 << 4 | r % 10);
        v = q;
    }
    b[9] = (u8)(s << 7);
    (void)ld8(a); st8(a + 9, b[9]);
    for (int n = 0; n < 9; n++) st8(a + (u32)n, b[n]);
    if (ix) { exc(c, PE); if (up) c->fsw |= C1; }
    return 0;
}

#define PENDING() if (UNLIKELY(c->fsw & ~c->fcw & 0x3f)) return EV_FPU
#define NEED(n) if (UNLIKELY(is_empty(c, n))) { if (underflow(c)) return EV_NONE; under = 1; }

/* 寄存器形式里不存在的编码 */
static int bad_reg(u32 g, u32 r, u32 n) {
    switch (g << 3 | r) {
    case 1 << 3 | 2: return n != 0;
    case 1 << 3 | 4: return 1 << n & 0xcc;
    case 1 << 3 | 5: return n == 7;
    case 2 << 3 | 4: case 2 << 3 | 6: case 2 << 3 | 7: case 3 << 3 | 7: case 5 << 3 | 6: case 5 << 3 | 7: case 7 << 3 | 7: return 1;
    case 2 << 3 | 5: case 6 << 3 | 3: return n != 1;
    case 3 << 3 | 4: return n > 4;
    case 7 << 3 | 4: return n != 0;
    }
    return 0;
}
static u32 fpu_reg(struct cpu *c, const struct insn *i);
u32 x86_fpu(struct cpu *c, const struct insn *i) {
    const u32 g = i->opc & 7, r = i->reg;
    u32 stop = 0, under = 0, cc, a;
    f80 v, w;
    /* 不等待、不检查挂起异常的控制指令 */
    if (i->mem) {
        a = x86_ea(c, i);
        if (g == 1 && r == 6) { fpu_fsave(c, (u8 *)a, 0, i->p66); c->fcw |= 0x3f; return EV_NONE; }
        if (g == 1 && r == 7) { st16(a, c->fcw); return EV_NONE; }
        if (g == 5 && r == 6) { fpu_fsave(c, (u8 *)a, 1, i->p66); fpu_init(c); return EV_NONE; }
        if (g == 5 && r == 7) { st16(a, read_sw(c)); return EV_NONE; }
    } else {
        a = 0;
        if (g == 3 && r == 4) {
            if (i->rm == 2) { c->fsw &= 0x4700; return EV_NONE; }
            if (i->rm == 3) { fpu_init(c); return EV_NONE; }
            if (i->rm < 2 || i->rm == 4) return EV_NONE;
            return EV_UD;
        }
        if (g == 7 && r == 4 && i->rm == 0) { c->r[EAX] = (c->r[EAX] & 0xffff0000u) | read_sw(c); return EV_NONE; }
    }
    if (i->mem ? (g == 1 && r == 1) || (g == 3 && (r == 4 || r == 6)) || (g == 5 && r == 5) : bad_reg(g, r, i->rm)) return EV_UD;
    PENDING();
    if (i->mem) {
        if (g == 1 && r == 4) { fpu_frstor(c, (const u8 *)a, 0, i->p66); return EV_NONE; }
        if (g == 5 && r == 4) { fpu_frstor(c, (const u8 *)a, 1, i->p66); return EV_NONE; }
        if (g == 1 && r == 5) { c->fcw = (u16)((ld16(a) & 0x1f3f) | 0x40); return EV_NONE; }
        u32 fop = (u32)(i->opc & 7) << 8 | i->modrm;
        if (!(g & 1)) {                                   /* D8 DA DC DE：ST0 op 内存 */
            u32 mf = g >> 1;
            stop = 0;
            u32 sw = c->fsw, den;
            f80 m = load_mf(c, a, mf, &stop, &den);
            c->fip = i->eip; c->fdp = a; c->fopcode = (u16)fop;
            clr_c1(c);
            if (is_empty(c, 0)) {
                c->fsw = (u16)sw;                         /* 栈下溢优先于操作数异常 */
                stop = (u32)underflow(c);
                if (r == 2 || r == 3) { c->fsw |= C3 | C2 | C0; if (!stop && r == 3) pop80(c); }
                else if (!stop) { *sti(c, 0) = INDEF; c->empty[c->top] = 0; }
                return EV_NONE;
            }
            v = *sti(c, 0);
            if (den) stop |= den_first(c, r, &v, &m);
            if (r == 2 || r == 3) {
                u32 s2;
                cc = f_cmp(c, &v, &m, 0, &s2);
                c->fsw = (u16)((c->fsw & ~(C0 | C2 | C3)) | cc);   /* 未屏蔽时条件码照样更新，只是不出栈 */
                if (!(stop | s2) && r == 3) pop80(c);
                return EV_NONE;
            }
            if (stop) return EV_NONE;
            w = arith(c, r, v, m, &stop);
            if (!stop) *sti(c, 0) = w;
            return EV_NONE;
        }
        clr_c1(c);
        switch (g << 3 | r) {
        case 1 << 3 | 0: case 5 << 3 | 0: {
            u32 sw = c->fsw;
            v = g == 1 ? from_f32(c, ld32(a), &stop) : from_f64(c, ld64(a), &stop);
            if (!c->empty[(c->top - 1) & 7]) { c->fsw = (u16)sw; stop = 0; }
            stop &= IE;
            goto load;
        }
        case 3 << 3 | 0: v = from_s64((s32)ld32(a)); goto load;
        case 7 << 3 | 0: v = from_s64((s16)ld16(a)); goto load;
        case 7 << 3 | 5: v = from_s64((s64)ld64(a)); goto load;
        case 3 << 3 | 5: v.m = ld64(a); v.se = ld16(a + 8); goto load;
        case 7 << 3 | 4: v = load_bcd(a); goto load;
        load:
            c->fip = i->eip; c->fdp = a; c->fopcode = (u16)fop;
            if (stop) return EV_NONE;
            push80(c, v);
            return EV_NONE;
        /* 存到内存 */
        case 1 << 3 | 2: case 1 << 3 | 3: case 5 << 3 | 2: case 5 << 3 | 3: {
            u32 dbl = g == 5;
            NEED(0);
            u64 x = under ? (dbl ? 0xfff8000000000000ull : 0xffc00000u) : 0;
            if (!under) {
                u32 sw = c->fsw;
                x = to_narrow(c, sti(c, 0), (int)dbl, &stop);
                if (!stop) { u32 nw = c->fsw; c->fsw = (u16)sw; if (dbl) st64(a, x); else st32(a, (u32)x); c->fsw = (u16)nw; }
            } else if (dbl) st64(a, x); else st32(a, (u32)x);
            c->fip = i->eip; c->fdp = a; c->fopcode = (u16)fop;
            if (!stop && r == 3) pop80(c);
            return EV_NONE;
        }
        case 3 << 3 | 7:
            NEED(0);
            v = under ? INDEF : *sti(c, 0);
            (void)ld8(a); st16(a + 8, v.se); st64(a, v.m);
            c->fip = i->eip; c->fdp = a; c->fopcode = (u16)fop;
            pop80(c);
            return EV_NONE;
        case 3 << 3 | 1: case 3 << 3 | 2: case 3 << 3 | 3: case 5 << 3 | 1:
        case 7 << 3 | 1: case 7 << 3 | 2: case 7 << 3 | 3: case 7 << 3 | 7: {
            u32 bits = g == 3 ? 32 : g == 5 || r == 7 ? 64 : 16;
            NEED(0);
            u64 x = 1ull << (bits - 1);
            u32 sw = c->fsw;
            if (!under) x = to_integer(c, sti(c, 0), bits, r == 1, &stop);
            if (!stop) {
                u32 nw = c->fsw;
                c->fsw = (u16)sw;
                if (bits == 64) st64(a, x); else if (bits == 32) st32(a, (u32)x); else st16(a, (u32)x);
                c->fsw = (u16)nw;
            }
            c->fip = i->eip; c->fdp = a; c->fopcode = (u16)fop;
            if (!stop && r != 2) pop80(c);
            return EV_NONE;
        }
        case 7 << 3 | 6:
            NEED(0);
            v = under ? INDEF : *sti(c, 0);
            stop = store_bcd(c, a, &v);
            c->fip = i->eip; c->fdp = a; c->fopcode = (u16)fop;
            if (!stop) pop80(c);
            return EV_NONE;
        }
        return EV_UD;
    }
    return fpu_reg(c, i);
}

static NOINLINE u32 fpu_reg(struct cpu *c, const struct insn *i) {
    const u32 g = i->opc & 7, r = i->reg, n = i->rm;
    u32 stop = 0, under = 0, cc, rst = (c->top + n) & 7;
    f80 v, w;
    if (!(g == 1 && r == 2 && n == 0) && !(g == 5 && r == 0)) { c->fip = i->eip; c->fopcode = (u16)((u32)(i->opc & 7) << 8 | i->modrm); }
    if (!((g == 2 || g == 3) && r < 4) && !((g & 3) == 3 && (r == 5 || r == 6)) && !(g == 1 && r == 2)) clr_c1(c);   /* FCMOV、FCOMI、FNOP 不动 C1 */
    switch (g << 3 | r) {
    /* D8：ST0 = ST0 op STi */
    case 0: case 1: case 4: case 5: case 6: case 7:
        NEED(0); if (!under) NEED(n);
        v = under ? INDEF : arith(c, r, *sti(c, 0), *sti(c, n), &stop);
        if (!stop) { *sti(c, 0) = v; c->empty[c->top] = 0; }
        return EV_NONE;
    /* DC / DE：STi = STi op ST0（减、除的方向与 D8 编码相反） */
    case 4 << 3 | 0: case 4 << 3 | 1: case 4 << 3 | 4: case 4 << 3 | 5: case 4 << 3 | 6: case 4 << 3 | 7:
    case 6 << 3 | 0: case 6 << 3 | 1: case 6 << 3 | 4: case 6 << 3 | 5: case 6 << 3 | 6: case 6 << 3 | 7:
        NEED(0); if (!under) NEED(n);
        v = under ? INDEF : arith(c, r, *sti(c, 0), *sti(c, n), &stop);
        if (!stop) { c->st[rst] = v; c->empty[rst] = 0; if (g == 6) pop80(c); }
        return EV_NONE;
    /* 比较 */
    case 2: case 3: case 4 << 3 | 2: case 4 << 3 | 3: case 6 << 3 | 2: case 5 << 3 | 4: case 5 << 3 | 5: {
        int quiet = g == 5;
        if (is_empty(c, 0) || is_empty(c, n)) c->fsw |= C3 | C2 | C0;
        NEED(0); if (!under) NEED(n);
        cc = under ? C3 | C2 | C0 : f_cmp(c, sti(c, 0), sti(c, n), quiet, &stop);
        c->fsw = (u16)((c->fsw & ~(C0 | C2 | C3)) | cc);
        if (stop) return EV_NONE;
        if (r == 3 || g == 6 || (g == 5 && r == 5)) pop80(c);
        return EV_NONE;
    }
    case 6 << 3 | 3: case 2 << 3 | 5:                     /* FCOMPP / FUCOMPP */
        if (n != 1) return EV_UD;
        if (is_empty(c, 0) || is_empty(c, 1)) c->fsw |= C3 | C2 | C0;
        NEED(0); if (!under) NEED(1);
        cc = under ? C3 | C2 | C0 : f_cmp(c, sti(c, 0), sti(c, 1), g == 2, &stop);
        c->fsw = (u16)((c->fsw & ~(C0 | C2 | C3)) | cc);
        if (stop) return EV_NONE;
        pop80(c); pop80(c);
        return EV_NONE;
    case 3 << 3 | 5: case 3 << 3 | 6: case 7 << 3 | 5: case 7 << 3 | 6:  /* F(U)COMI(P) */
        if (is_empty(c, 0) || is_empty(c, n)) cmp_eflags(c, C3 | C2 | C0);
        NEED(0); if (!under) NEED(n);
        cc = under ? C3 | C2 | C0 : f_cmp(c, sti(c, 0), sti(c, n), r == 5, &stop);
        cmp_eflags(c, cc);
        if (!stop && g == 7) pop80(c);
        return EV_NONE;
    /* 传送 */
    case 1 << 3 | 0:
        NEED(n);
        if (under) { c->top = (c->top - 1) & 7; *sti(c, 0) = INDEF; c->empty[c->top] = 0; return EV_NONE; }
        push80(c, *sti(c, n));
        return EV_NONE;
    case 1 << 3 | 1: case 5 << 3 | 1: case 7 << 3 | 1:    /* FXCH */
        if (is_empty(c, 0) || is_empty(c, n)) {
            if (underflow(c)) return EV_NONE;
            if (is_empty(c, 0)) { *sti(c, 0) = INDEF; c->empty[c->top] = 0; }
            if (is_empty(c, n)) { *sti(c, n) = INDEF; c->empty[rst] = 0; }
        }
        v = *sti(c, 0); *sti(c, 0) = *sti(c, n); *sti(c, n) = v;
        return EV_NONE;
    case 1 << 3 | 2: return n == 0 ? EV_NONE : EV_UD;     /* FNOP */
    case 5 << 3 | 0: c->empty[rst] = 1; return EV_NONE;   /* FFREE */
    case 7 << 3 | 0: c->empty[rst] = 1; pop80(c); return EV_NONE;
    case 1 << 3 | 3: if (is_empty(c, 0)) { pop80(c); return EV_NONE; }     /* D9 D8+i：空栈也不报错 */
        /* fallthrough */
    case 5 << 3 | 2: case 5 << 3 | 3: case 7 << 3 | 2: case 7 << 3 | 3:
        NEED(0);
        c->st[rst] = under ? INDEF : *sti(c, 0); c->empty[rst] = 0;
        if (!(g == 5 && r == 2)) pop80(c);
        return EV_NONE;
    case 2 << 3 | 0: case 2 << 3 | 1: case 2 << 3 | 2: case 2 << 3 | 3:
    case 3 << 3 | 0: case 3 << 3 | 1: case 3 << 3 | 2: case 3 << 3 | 3: {    /* FCMOVcc */
        static const u8 cond[4] = { 2, 4, 6, 10 };
        NEED(0); if (!under) NEED(n);
        if (under) { *sti(c, 0) = INDEF; c->empty[c->top] = 0; return EV_NONE; }
        if (x86_cond(c, cond[r]) ^ (g == 3)) *sti(c, 0) = *sti(c, n);
        return EV_NONE;
    }
    case 1 << 3 | 4:
        if (n == 0 || n == 1) {                           /* FCHS FABS */
            NEED(0);
            if (under) { *sti(c, 0) = INDEF; c->empty[c->top] = 0; return EV_NONE; }
            sti(c, 0)->se = n ? sti(c, 0)->se & 0x7fff : sti(c, 0)->se ^ 0x8000;
            return EV_NONE;
        }
        if (n == 4) {                                     /* FTST */
            if (is_empty(c, 0)) c->fsw |= C3 | C2 | C0;
            NEED(0);
            cc = under ? C3 | C2 | C0 : f_cmp(c, sti(c, 0), &ZERO, 0, &stop);
            c->fsw = (u16)((c->fsw & ~(C0 | C2 | C3)) | cc);
            return EV_NONE;
        }
        if (n == 5) {                                     /* FXAM */
            static const u16 t[7] = { C2, C3, C3 | C2, C2 | C0, C0, C0, 0 };
            v = *sti(c, 0);
            cc = is_empty(c, 0) ? C3 | C0 : t[classify(&v)];
            c->fsw = (u16)((c->fsw & ~(C0 | C1 | C2 | C3)) | cc | (v.se >> 15 ? C1 : 0));
            return EV_NONE;
        }
        return EV_UD;
    case 1 << 3 | 5: if (n == 7) return EV_UD; push80(c, fld_const(c, n)); return EV_NONE;
    case 1 << 3 | 6: case 1 << 3 | 7: break;
    default: return EV_UD;
    }
    /* D9 F0..FF */
    const u32 k = (r & 1) << 3 | n;
    if (k == 6) { c->top = (c->top - 1) & 7; return EV_NONE; }
    if (k == 7) { c->top = (c->top + 1) & 7; return EV_NONE; }
    if (k == 2 || k == 5 || k == 8 || k == 11 || k == 14 || k == 15)          /* 会改 C2 的指令：栈出错时 C2 清零 */
        if (is_empty(c, 0) || ((k == 5 || k == 8) && is_empty(c, 1))) c->fsw &= (u16)~C2;
    NEED(0);
    v = *sti(c, 0);
    switch (k) {
    case 0: w = under ? INDEF : f_2xm1(c, v, &stop); goto set0;
    case 10: w = under ? INDEF : f_sqrt(c, v, &stop); goto set0;
    case 12: w = under ? INDEF : f_rndint(c, v, &stop); goto set0;
    case 14: case 15:
        if (under) { w = INDEF; goto set0; }
        stop = trig(c, v, k == 14 ? &w : NULL, k == 15 ? &w : NULL, NULL);
        goto set0;
    case 2: case 11:                                      /* FPTAN / FSINCOS */
        if (under) { v = w = INDEF; }
        else {
            if (!is_empty(c, 7)) { stop = exc(c, IE | SF); c->fsw = (u16)((c->fsw | C1) & ~C2); if (stop) return EV_NONE; w = v = INDEF; }
            else if (k == 2) { stop = trig(c, v, NULL, NULL, &w); v = classify(&w) >= K_QNAN ? w : ONE; }
            else stop = trig(c, v, &w, &v, NULL);
        }
        if (stop) return EV_NONE;
        *sti(c, 0) = w; c->empty[c->top] = 0;
        c->top = (c->top - 1) & 7; *sti(c, 0) = v; c->empty[c->top] = 0;
        return EV_NONE;
    case 1: case 3: case 9:
        if (!under) NEED(1);
        w = under ? INDEF : k == 3 ? f_patan(c, *sti(c, 1), v, &stop) : f_yl2x(c, *sti(c, 1), v, k == 9, &stop);
        if (stop) return EV_NONE;
        pop80(c);
        *sti(c, 0) = w; c->empty[c->top] = 0;
        return EV_NONE;
    case 4: {                                             /* FXTRACT */
        u32 kk = classify(&v);
        f80 ex;
        if (!under && !is_empty(c, 7)) { stop = exc(c, IE | SF); c->fsw |= C1; if (stop) return EV_NONE; under = 1; }
        if (under) ex = w = INDEF;
        else if (kk >= K_QNAN) { ex = w = nan_result(c, &v, kk, &ZERO, K_ZERO, &stop); }
        else if (kk == K_INF) { w = v; ex = mk_inf(0); }
        else if (kk == K_ZERO) { stop = exc(c, ZE); w = v; ex = mk_inf(1); }
        else {
            u64 m;
            s32 e;
            if (kk == K_DEN) stop = exc(c, DE);
            unpack(&v, &m, &e);
            ex = from_s64(e - 16383);
            w.m = m; w.se = (u16)(16383 | (v.se & 0x8000));
        }
        if (stop) return EV_NONE;
        *sti(c, 0) = ex; c->empty[c->top] = 0;
        c->top = (c->top - 1) & 7; *sti(c, 0) = w; c->empty[c->top] = 0;
        return EV_NONE;
    }
    case 5: case 8: case 13:
        if (!under) NEED(1);
        w = under ? INDEF : k == 13 ? f_scale(c, v, *sti(c, 1), &stop) : f_prem(c, v, *sti(c, 1), k == 5, &stop);
        goto set0;
    }
    return EV_UD;
set0:
    if (!stop) { *sti(c, 0) = w; c->empty[c->top] = 0; }
    return EV_NONE;
}

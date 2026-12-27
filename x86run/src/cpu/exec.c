/* x86-32 整数指令的执行。每条指令都先做会出错的内存访问，再改寄存器。 */
#include "cpu.h"

/* ---- 标志 ---- */
u32 x86_get_flags(const struct cpu *c) {
    return (c->eflags & ~FL_ARITH) | 2 | fl_cf(c) | fl_pf(c) << 2 | fl_af(c) << 4 | fl_zf(c) << 6 | fl_sf(c) << 7 | fl_of(c) << 11;
}
static void set_arith(struct cpu *c, u32 v) {
    c->fz = v & FL_ZF ? 0 : 1;
    c->fs = (v & FL_SF ? 0x80000000u : 0) | (v & FL_PF ? 0 : 1);
    u32 cf = v & 1, of = v >> 11 & 1;
    c->fc = cf << 31 | (cf ^ of) << 30 | (v >> 4 & 1) << 3;
}
void x86_set_flags(struct cpu *c, u32 v) {
    const u32 user = FL_TF | FL_DF | FL_NT | FL_AC | FL_ID;
    set_arith(c, v);
    c->eflags = (c->eflags & ~(user | FL_ARITH)) | (v & user) | FL_IF | 2;
}
u32 x86_cond(const struct cpu *c, u32 cc) {
    u32 v;
    switch (cc >> 1 & 7) {
    case 0: v = fl_of(c); break;
    case 1: v = fl_cf(c); break;
    case 2: v = fl_zf(c); break;
    case 3: v = fl_cf(c) | fl_zf(c); break;
    case 4: v = fl_sf(c); break;
    case 5: v = fl_pf(c); break;
    case 6: v = fl_sf(c) ^ fl_of(c); break;
    default: v = fl_zf(c) | (fl_sf(c) ^ fl_of(c)); break;
    }
    return v ^ (cc & 1);
}

/* ---- 寄存器和操作数 ---- */
INLINE u32 r8(const struct cpu *c, u32 n) { return n < 4 ? c->r[n] & 0xff : c->r[n - 4] >> 8 & 0xff; }
INLINE void w8(struct cpu *c, u32 n, u32 v) {
    if (n < 4) c->r[n] = (c->r[n] & ~0xffu) | (v & 0xff);
    else c->r[n - 4] = (c->r[n - 4] & ~0xff00u) | (v & 0xff) << 8;
}
INLINE u32 rd_reg(const struct cpu *c, u32 n, u32 sz) { return sz == 4 ? c->r[n] : sz == 2 ? c->r[n] & 0xffff : r8(c, n); }
INLINE void wr_reg(struct cpu *c, u32 n, u32 sz, u32 v) {
    if (sz == 4) c->r[n] = v;
    else if (sz == 2) c->r[n] = (c->r[n] & 0xffff0000u) | (v & 0xffff);
    else w8(c, n, v);
}
INLINE u32 ld(u32 a, u32 sz) { return sz == 4 ? ld32(a) : sz == 2 ? ld16(a) : ld8(a); }
INLINE void st(u32 a, u32 sz, u32 v) { if (sz == 4) st32(a, v); else if (sz == 2) st16(a, v); else st8(a, v); }
INLINE u32 rd_rm(const struct cpu *c, const struct insn *i, u32 sz) { return i->mem ? ld(x86_ea(c, i), sz) : rd_reg(c, i->rm, sz); }
INLINE void wr_rm(struct cpu *c, const struct insn *i, u32 sz, u32 v) { if (i->mem) st(x86_ea(c, i), sz, v); else wr_reg(c, i->rm, sz, v); }
INLINE u32 sext(u32 v, u32 sz) { return sz == 4 ? v : sz == 2 ? (u32)(s16)v : (u32)(s8)v; }
INLINE u32 mask(u32 sz) { return sz == 4 ? 0xffffffffu : sz == 2 ? 0xffffu : 0xffu; }

INLINE u32 carries(u32 v, u32 sz) { return sz == 4 ? v : (v << (32 - sz * 8)) | (v & 8); }
INLINE void set_res(struct cpu *c, u32 r, u32 sz) { c->fz = c->fs = sext(r, sz); }

/* 一次 ALU 运算；返回结果并写标志 */
INLINE u32 alu(struct cpu *c, u32 op, u32 a, u32 b, u32 sz) {
    u32 r;
    switch (op) {
    case OP_ADD: r = a + b; c->fc = carries((a & b) | ((a | b) & ~r), sz); break;
    case OP_ADC: r = a + b + fl_cf(c); c->fc = carries((a & b) | ((a | b) & ~r), sz); break;
    case OP_SUB: case OP_CMP: r = a - b; c->fc = carries((~a & b) | ((~a | b) & r), sz); break;
    case OP_SBB: r = a - b - fl_cf(c); c->fc = carries((~a & b) | ((~a | b) & r), sz); break;
    case OP_AND: case OP_TEST: r = a & b; c->fc = 0; break;
    case OP_OR: r = a | b; c->fc = 0; break;
    default: r = a ^ b; c->fc = 0; break;
    }
    set_res(c, r, sz);
    return r;
}

/* 带 lock 前缀或 xchg 的原子读改写。地址不对齐时用全局锁，跟总线锁一样只保证 x86 线程之间互斥。 */
static u32 split_lock;
INLINE int cas(u32 a, u32 sz, u32 old, u32 val) {
    if (LIKELY(!(a & (sz - 1)))) {
        if (sz == 4) return __atomic_compare_exchange_n((u32 *)a, &old, val, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
        if (sz == 2) { u16 o = (u16)old; return __atomic_compare_exchange_n((u16 *)a, &o, (u16)val, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST); }
        u8 o = (u8)old; return __atomic_compare_exchange_n((u8 *)a, &o, (u8)val, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
    }
    (void)ld8(a + sz - 1); st8(a, ld8(a)); st8(a + sz - 1, ld8(a + sz - 1));   /* 会出错就在拿锁之前出错 */
    while (__atomic_exchange_n(&split_lock, 1, __ATOMIC_ACQUIRE)) ;
    int ok = ld(a, sz) == (old & mask(sz));
    if (ok) st(a, sz, val);
    __atomic_store_n(&split_lock, 0, __ATOMIC_RELEASE);
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
    return ok;
}

static u32 locked_rmw(struct cpu *c, const struct insn *i, u32 b) {
    u32 a = x86_ea(c, i), sz = i->sz;
    for (;;) {
        u32 fz = c->fz, fs = c->fs, fc = c->fc, old = ld(a, sz), r;
        switch (i->op) {
        case OP_INC: r = old + 1; break;
        case OP_DEC: r = old - 1; break;
        case OP_NOT: r = ~old; break;
        case OP_NEG: r = -old; break;
        case OP_XCHG: r = b; break;
        case OP_XADD: r = old + b; break;
        case OP_ADC: r = old + b + fl_cf(c); break;
        case OP_SBB: r = old - b - fl_cf(c); break;
        case OP_ADD: r = old + b; break;
        case OP_SUB: r = old - b; break;
        case OP_AND: r = old & b; break;
        case OP_OR: r = old | b; break;
        default: r = old ^ b; break;
        }
        (void)fz; (void)fs; (void)fc;
        if (LIKELY(cas(a, sz, old, r))) return old;
    }
}

/* ---- 移位 ---- */
static u32 shift(struct cpu *c, u32 op, u32 v, u32 n, u32 sz) {
    const u32 bits = sz * 8, m = mask(sz);
    u32 r = v, cf, of, k;
    n &= 31;
    if (!n) return v;
    v &= m;
    switch (op) {
    case OP_ROL:
        k = n & (bits - 1);
        r = k ? ((v << k) | (v >> (bits - k))) & m : v;
        cf = r & 1; of = (r >> (bits - 1) & 1) ^ cf;
        fl_setco(c, cf, of);
        return r;
    case OP_ROR:
        k = n & (bits - 1);
        r = k ? ((v >> k) | (v << (bits - k))) & m : v;
        cf = r >> (bits - 1) & 1; of = cf ^ (r >> (bits - 2) & 1);
        fl_setco(c, cf, of);
        return r;
    case OP_RCL: case OP_RCR: {
        u64 w = v | (u64)fl_cf(c) << bits, wm = ((u64)1 << (bits + 1)) - 1;
        k = n % (bits + 1);
        if (!k) return v;                                   /* 8/16 位时转了整圈 */
        if (op == OP_RCR) k = bits + 1 - k;
        w = ((w << k) | (w >> (bits + 1 - k))) & wm;
        r = (u32)w & m; cf = (u32)(w >> bits) & 1;
        of = op == OP_RCL ? (r >> (bits - 1) & 1) ^ cf : (r >> (bits - 1) & 1) ^ (r >> (bits - 2) & 1);
        fl_setco(c, cf, of);
        return r;
    }
    case OP_SHL: case OP_SAL:
        cf = n <= bits ? v >> (bits - n) & 1 : 0;
        r = n < bits ? v << n & m : 0;
        of = (r >> (bits - 1) & 1) ^ cf;
        break;
    case OP_SHR:
        cf = n <= bits ? v >> (n - 1) & 1 : 0;
        r = n < bits ? v >> n : 0;
        of = n == 1 ? v >> (bits - 1) & 1 : 0;
        break;
    default: {
        s32 s = (s32)sext(v, sz);
        cf = (u32)(s >> (n - 1)) & 1;
        r = (u32)(s >> n) & m;
        of = 0;
        break;
    }
    }
    set_res(c, r, sz);
    c->fc = cf << 31 | (cf ^ of) << 30;
    return r;
}

static u32 shiftd(struct cpu *c, u32 op, u32 a, u32 b, u32 n, u32 sz) {
    const u32 bits = sz * 8;
    u32 r, cf;
    n &= 31;
    if (!n) return a;
    if (sz == 4) {
        if (op == OP_SHLD) { r = a << n | b >> (32 - n); cf = a >> (32 - n) & 1; }
        else { r = a >> n | b << (32 - n); cf = a >> (n - 1) & 1; }
    } else {
        a &= 0xffff; b &= 0xffff;
        /* 16 位、次数大于 16 时手册说未定义；实际处理器按 a:b:a 拼起来移位 */
        if (op == OP_SHLD) {
            u64 w = (u64)a << 32 | (u64)b << 16 | a;
            r = (u32)(w << n >> 32) & 0xffff; cf = (u32)(w >> (48 - n)) & 1;
        } else {
            u64 w = (u64)a << 32 | (u64)b << 16 | a;
            r = (u32)(w >> n) & 0xffff; cf = (u32)(w >> (n - 1)) & 1;
        }
    }
    u32 of = (r ^ a) >> (bits - 1) & 1;
    set_res(c, r, sz);
    c->fc = cf << 31 | (cf ^ of) << 30;
    return r;
}

/* ---- 除法：不用硬件除法指令，老的 ARMv7（例如 Cortex-A9）没有 ---- */
static u32 udiv64(u32 hi, u32 lo, u32 d, u32 *rem) {        /* 调用者保证 hi < d */
    if (!hi) { u32 q = lo / d; *rem = lo - q * d; return q; }
    u32 q = 0;
    for (int k = 0; k < 32; k++) {
        u32 top = hi >> 31;
        hi = hi << 1 | lo >> 31;
        lo <<= 1;
        q <<= 1;
        if (top || hi >= d) { hi -= d; q |= 1; }
    }
    *rem = hi;
    return q;
}

static u32 divide(struct cpu *c, const struct insn *i) {
    u32 sz = i->sz, d = rd_rm(c, i, sz), q, r;
    if (!d) return EV_DIV0;
    if (i->op == OP_DIV) {
        if (sz == 4) {
            if (c->r[EDX] >= d) return EV_DIVOVF;
            q = udiv64(c->r[EDX], c->r[EAX], d, &r);
            c->r[EAX] = q; c->r[EDX] = r;
        } else if (sz == 2) {
            u32 n = (c->r[EDX] & 0xffff) << 16 | (c->r[EAX] & 0xffff);
            q = n / d;
            if (q > 0xffff) return EV_DIVOVF;
            r = n - q * d;
            wr_reg(c, EAX, 2, q); wr_reg(c, EDX, 2, r);
        } else {
            u32 n = c->r[EAX] & 0xffff;
            q = n / d;
            if (q > 0xff) return EV_DIVOVF;
            wr_reg(c, EAX, 2, q | (n - q * d) << 8);
        }
        return EV_NONE;
    }
    if (sz == 4) {
        u32 lo = c->r[EAX], hi = c->r[EDX], neg = hi >> 31, dn = d >> 31, qn = neg ^ dn;
        if (neg) { lo = -lo; hi = ~hi + (lo == 0); }
        if (dn) d = -d;
        if (hi >= d) return EV_DIVOVF;
        q = udiv64(hi, lo, d, &r);
        if (qn ? q > 0x80000000u : q > 0x7fffffffu) return EV_DIVOVF;
        c->r[EAX] = qn ? -q : q; c->r[EDX] = neg ? -r : r;
    } else if (sz == 2) {
        s32 n = (s32)((c->r[EDX] & 0xffff) << 16 | (c->r[EAX] & 0xffff)), dd = (s16)d;
        if (n == (s32)0x80000000 && dd == -1) return EV_DIVOVF;
        s32 qq = n / dd;
        if (qq != (s16)qq) return EV_DIVOVF;
        wr_reg(c, EAX, 2, (u32)qq); wr_reg(c, EDX, 2, (u32)(n - qq * dd));
    } else {
        s32 n = (s16)c->r[EAX], dd = (s8)d, qq = n / dd;
        if (qq != (s8)qq) return EV_DIVOVF;
        wr_reg(c, EAX, 2, ((u32)qq & 0xff) | (u32)(n - qq * dd) << 8);
    }
    return EV_NONE;
}

static void multiply(struct cpu *c, const struct insn *i) {
    u32 sz = i->sz, b = rd_rm(c, i, sz), hi, lo, big;
    if (i->op == OP_MUL) {
        if (sz == 4) { u64 p = (u64)c->r[EAX] * b; lo = (u32)p; hi = (u32)(p >> 32); c->r[EAX] = lo; c->r[EDX] = hi; big = hi != 0; }
        else if (sz == 2) { lo = (c->r[EAX] & 0xffff) * b; wr_reg(c, EAX, 2, lo); wr_reg(c, EDX, 2, lo >> 16); big = lo >> 16 != 0; }
        else { lo = (c->r[EAX] & 0xff) * b; wr_reg(c, EAX, 2, lo); big = lo >> 8 != 0; }
    } else {
        if (sz == 4) { s64 p = (s64)(s32)c->r[EAX] * (s32)b; lo = (u32)p; hi = (u32)(p >> 32); c->r[EAX] = lo; c->r[EDX] = hi; big = hi != (u32)((s32)lo >> 31); }
        else if (sz == 2) { s32 p = (s32)(s16)c->r[EAX] * (s16)b; lo = (u32)p; wr_reg(c, EAX, 2, lo); wr_reg(c, EDX, 2, lo >> 16); big = p != (s16)p; }
        else { s32 p = (s32)(s8)c->r[EAX] * (s8)b; lo = (u32)p; wr_reg(c, EAX, 2, lo); big = p != (s8)p; }
    }
    set_res(c, lo, sz);
    c->fc = big << 31;
}
INLINE u32 imul2(struct cpu *c, u32 a, u32 b, u32 sz) {
    u32 r, big;
    if (sz == 4) { s64 p = (s64)(s32)a * (s32)b; r = (u32)p; big = p != (s32)p; }
    else { s32 p = (s32)(s16)a * (s16)b; r = (u32)p & 0xffff; big = p != (s16)p; }
    set_res(c, r, sz);
    c->fc = big << 31;
    return r;
}

/* ---- 字符串指令：按页分段，段内第一次访问若出错则本段没有任何进展 ---- */
INLINE u32 room(u32 a, u32 sz, s32 step) {               /* 从 a 起还能在本页内完整访问几个元素 */
    if ((a & 0xfff) > 0x1000 - sz) return 1;
    return step > 0 ? (0x1000 - (a & 0xfff)) / sz : (a & 0xfff) / sz + 1;
}
static u32 strings(struct cpu *c, const struct insn *i) {
    const u32 sz = i->sz, rep = i->rep;
    const s32 step = c->eflags & FL_DF ? -(s32)sz : (s32)sz;
    const u32 am = i->a16 ? 0xffffu : 0xffffffffu;
    const u32 segb = i->seg == SEG_FS ? c->fsbase : i->seg == SEG_GS ? c->gsbase : 0;
#define IDX(R) (c->r[R] & am)
#define ADV(R, by) (c->r[R] = am == 0xffffffffu ? c->r[R] + (u32)(by) : (c->r[R] & 0xffff0000u) | ((c->r[R] + (u32)(by)) & 0xffff))
    if (!rep) {
        u32 a, b;
        switch (i->op) {
        case OP_MOVS: a = ld(IDX(ESI) + segb, sz); st(IDX(EDI), sz, a); ADV(ESI, step); ADV(EDI, step); break;
        case OP_STOS: st(IDX(EDI), sz, c->r[EAX]); ADV(EDI, step); break;
        case OP_LODS: a = ld(IDX(ESI) + segb, sz); wr_reg(c, EAX, sz, a); ADV(ESI, step); break;
        case OP_CMPS: a = ld(IDX(ESI) + segb, sz); b = ld(IDX(EDI), sz); alu(c, OP_CMP, a, b, sz); ADV(ESI, step); ADV(EDI, step); break;
        default: b = ld(IDX(EDI), sz); alu(c, OP_CMP, c->r[EAX] & mask(sz), b, sz); ADV(EDI, step); break;
        }
        return EV_NONE;
    }
    while (IDX(ECX)) {
        u32 n = IDX(ECX), s = IDX(ESI) + segb, d = IDX(EDI), k, a = 0, b = 0;
        if (i->op != OP_LODS) { k = room(d, sz, step); if (k < n) n = k; }
        if (i->op != OP_STOS && i->op != OP_SCAS) { k = room(s, sz, step); if (k < n) n = k; }
        if (am == 0xffff && n > 1) n = 1;
        switch (i->op) {
        case OP_MOVS:
            /* 不重叠（或安全方向重叠）的正向拷贝可以整块做；其余逐个来，保持 x86 的逐元素传播语义 */
            if (step > 0 && n >= 8 && (d - s >= n * sz)) {
                (void)ld8(s); st8(d, ld8(d));
                memmove((void *)d, (const void *)s, n * sz);
                barrier();
            } else for (k = 0; k < n; k++) st(d + k * (u32)step, sz, ld(s + k * (u32)step, sz));
            ADV(ESI, step * (s32)n); ADV(EDI, step * (s32)n); ADV(ECX, -(s32)n);
            break;
        case OP_STOS: {
            u32 v = c->r[EAX];
            if (step > 0 && n >= 8 && (sz == 1 || (v & 0xff) * 0x01010101u == (sz == 2 ? (v & 0xffff) * 0x10001u : v))) {
                st8(d, v);
                memset((void *)d, (int)(v & 0xff), n * sz);
                barrier();
            } else for (k = 0; k < n; k++) st(d + k * (u32)step, sz, v);
            ADV(EDI, step * (s32)n); ADV(ECX, -(s32)n);
            break;
        }
        case OP_LODS:
            for (k = 0; k < n; k++) a = ld(s + k * (u32)step, sz);
            wr_reg(c, EAX, sz, a);
            ADV(ESI, step * (s32)n); ADV(ECX, -(s32)n);
            break;
        case OP_CMPS: case OP_SCAS: {
            const u32 want = rep == 0xf3, cmps = i->op == OP_CMPS;
            int stop = 0;
            for (k = 0; k < n && !stop; k++) {
                a = cmps ? ld(s + k * (u32)step, sz) : c->r[EAX] & mask(sz);
                b = ld(d + k * (u32)step, sz);
                stop = (a == b) != want;
            }
            if (cmps) ADV(ESI, step * (s32)k);
            ADV(EDI, step * (s32)k); ADV(ECX, -(s32)k);
            alu(c, OP_CMP, a, b, sz);
            if (stop) return EV_NONE;
            break;
        }
        }
    }
    return EV_NONE;
#undef IDX
#undef ADV
}

/* ---- 栈 ---- */
INLINE void push(struct cpu *c, u32 sz, u32 v) { u32 a = c->r[ESP] - sz; st(a, sz, v); c->r[ESP] = a; }

static u32 bit_op(struct cpu *c, const struct insn *i) {
    const u32 sz = i->sz, bits = sz * 8;
    u32 off = i->form == F_RM_I ? i->imm : rd_reg(c, i->reg, sz), v, r, a = 0;
    if (i->mem) {
        a = x86_ea(c, i);
        if (i->form == F_RM_R) a += (u32)((s32)sext(off, sz) >> (sz == 4 ? 5 : 4)) * sz;
        off &= bits - 1;
        if (i->lock) {
            for (;;) {
                v = ld(a, sz);
                r = i->op == OP_BTS ? v | 1u << off : i->op == OP_BTR ? v & ~(1u << off) : v ^ 1u << off;
                if (cas(a, sz, v, r)) break;
            }
            c->fc = (c->fc & 0x3fffffff) | (v >> off & 1) << 31 | ((v >> off & 1) ^ fl_of(c)) << 30;
            return EV_NONE;
        }
        v = ld(a, sz);
    } else { off &= bits - 1; v = rd_reg(c, i->rm, sz); }
    u32 cf = v >> off & 1;
    if (i->op != OP_BT) {
        r = i->op == OP_BTS ? v | 1u << off : i->op == OP_BTR ? v & ~(1u << off) : v ^ 1u << off;
        if (i->mem) st(a, sz, r); else wr_reg(c, i->rm, sz, r);
    }
    c->fc = (c->fc & 0x3fffffff) | cf << 31 | (cf ^ fl_of(c)) << 30;
    return EV_NONE;
}

static void bcd(struct cpu *c, const struct insn *i) {
    u32 al = c->r[EAX] & 0xff, ah = c->r[EAX] >> 8 & 0xff, cf = fl_cf(c), af = fl_af(c), ncf = 0, naf = 0;
    switch (i->op) {
    case OP_DAA: case OP_DAS: {
        u32 old = al, sub = i->op == OP_DAS;
        if ((al & 15) > 9 || af) { ncf = sub ? cf | (al < 6) : cf | (al + 6 > 0xff); al = (sub ? al - 6 : al + 6) & 0xff; naf = 1; }
        if (old > 0x99 || cf) { al = (sub ? al - 0x60 : al + 0x60) & 0xff; ncf = 1; }
        else if (!sub) ncf = 0;
        wr_reg(c, EAX, 1, al);
        break;
    }
    case OP_AAA: case OP_AAS:
        if ((al & 15) > 9 || af) {
            u32 ax = c->r[EAX] & 0xffff;
            ax = i->op == OP_AAA ? ax + 0x106 : ax - 0x106;
            wr_reg(c, EAX, 2, (ax & 0xff00) | (ax & 15));
            naf = ncf = 1;
        } else wr_reg(c, EAX, 1, al & 15);
        al = c->r[EAX] & 0xff;
        break;
    case OP_AAM: wr_reg(c, EAX, 2, al / i->imm << 8 | al % i->imm); al = c->r[EAX] & 0xff; break;
    case OP_AAD: al = (al + ah * i->imm) & 0xff; wr_reg(c, EAX, 2, al); break;
    }
    set_res(c, al, 1);
    c->fc = ncf << 31 | ncf << 30 | naf << 3;
}

typedef u64 u64_a8 ALIGNED(8);
static u32 cmpxchg8b(struct cpu *c, const struct insn *i) {
    u32 a = x86_ea(c, i);
    u64 want = c->r[EAX] | (u64)c->r[EDX] << 32, nv = c->r[EBX] | (u64)c->r[ECX] << 32, old;
    if (LIKELY(!(a & 7))) {
        (void)ld32(a);
        old = __sync_val_compare_and_swap((u64_a8 *)a, want, nv);
        barrier();
    } else {
        (void)ld64(a); st8(a, ld8(a)); st8(a + 7, ld8(a + 7));
        while (__atomic_exchange_n(&split_lock, 1, __ATOMIC_ACQUIRE)) ;
        old = ld64(a);
        if (old == want) st64(a, nv);
        __atomic_store_n(&split_lock, 0, __ATOMIC_RELEASE);
    }
    u32 z = old == want, fl = x86_get_flags(c);
    if (!z) { c->r[EAX] = (u32)old; c->r[EDX] = (u32)(old >> 32); }
    set_arith(c, z ? fl | FL_ZF : fl & ~FL_ZF);
    return EV_NONE;
}

static u32 crc32c(u32 crc, u32 v, u32 sz) {
    for (u32 k = 0; k < sz; k++, v >>= 8) {
        crc ^= v & 0xff;
        for (int b = 0; b < 8; b++) crc = crc >> 1 ^ (0x82f63b78 & -(crc & 1));
    }
    return crc;
}

void x86_cpuid(u32 leaf, u32 sub, u32 o[4]) {
    static const char brand[48] ALIGNED(4) = "X86Run Virtual CPU (Pentium 4 class) on ARM32  ";
    (void)sub;
    o[0] = o[1] = o[2] = o[3] = 0;
    switch (leaf) {
    case 0: o[0] = 2; o[1] = 0x756e6547; o[3] = 0x49656e69; o[2] = 0x6c65746e; break;   /* GenuineIntel */
    case 1:
        o[0] = 0x000006fb;                               /* 6 系 15 型：有 SSSE3 的酷睿 */
        o[1] = 0x00010800;
        o[2] = 1u << 0 | 1u << 9;                        /* SSE3 SSSE3 */
        /* FPU TSC CX8 CMOV CLFSH MMX FXSR SSE SSE2 */
        o[3] = 1u << 0 | 1u << 4 | 1u << 8 | 1u << 15 | 1u << 19 | 1u << 23 | 1u << 24 | 1u << 25 | 1u << 26;
        break;
    case 2: o[0] = 0x05b0b101; o[1] = 0x005657f0; o[3] = 0x2cb43049; break;
    case 0x80000000: o[0] = 0x80000004; break;
    case 0x80000002: case 0x80000003: case 0x80000004: memcpy(o, brand + (leaf - 0x80000002) * 16, 16); break;
    }
}

void x86_reset(struct cpu *c) {
    memset(c, 0, sizeof *c);
    c->eflags = FL_IF | 2;
    c->fz = 1; c->fs = 1;
    c->mxcsr = 0x1f80;
    c->seg[SEG_CS] = 0x23; c->seg[SEG_DS] = c->seg[SEG_ES] = c->seg[SEG_SS] = 0x2b; c->seg[SEG_FS] = 0x53; c->seg[SEG_GS] = 0x2b;
    fpu_init(c);
}

#ifdef STATS
u32 g_stat_op[OP_COUNT], g_stat_sse[4][3][256], g_stat_total;
void stat_dump(void);
struct vj { u32 key, eip, n; } g_vj[1024];                  /* 交给解释器的指令：操作、形式等 */
static void stat_insn(const struct insn *i) {
    if (i->viajit) {
        u32 key = i->op | (u32)i->form << 8 | (u32)i->sz << 12 | (u32)(i->mem != 0) << 15 | (u32)(i->seg != 0) << 16 | (u32)(i->lock != 0) << 17 | (u32)(i->rep != 0) << 18 | (u32)i->p66 << 19 | (u32)i->opc << 24, h = (key * 0x9e3779b1u) >> 22;
        while (g_vj[h].n && g_vj[h].key != key) h = (h + 1) & 1023;
        g_vj[h].key = key; g_vj[h].eip = i->eip; g_vj[h].n++;
    }
    g_stat_op[i->op]++;
    if (i->op == OP_SSE) g_stat_sse[i->p66 ? 1 : i->rep == 0xf2 ? 2 : i->rep ? 3 : 0][i->map - 1][i->opc]++;
    if (!(++g_stat_total & 0xfffff)) stat_dump();
}
#endif
u32 x86_exec(struct cpu *c, const struct insn *i) {
#ifdef STATS
    stat_insn(i);
#endif
    const u32 sz = i->sz;
    u32 a, b, r, next = i->eip + i->len;
    switch (i->op) {
    /* 每个 ALU 操作单独展开，读写路径在编译期就定下来 */
#define ALU(OP) case OP: \
        if (i->form == F_R_RM) { b = rd_rm(c, i, sz); r = alu(c, OP, rd_reg(c, i->reg, sz), b, sz); if (OP != OP_CMP && OP != OP_TEST) wr_reg(c, i->reg, sz, r); break; } \
        b = i->form == F_RM_I ? i->imm & mask(sz) : rd_reg(c, i->reg, sz); \
        if (!i->mem) { r = alu(c, OP, rd_reg(c, i->rm, sz), b, sz); if (OP != OP_CMP && OP != OP_TEST) wr_reg(c, i->rm, sz, r); break; } \
        if (i->lock) { a = locked_rmw(c, i, b); alu(c, OP, a, b, sz); break; } \
        { u32 ad = x86_ea(c, i); a = ld(ad, sz); \
          if (OP == OP_CMP || OP == OP_TEST) { alu(c, OP, a, b, sz); break; } \
          u32 cin = fl_cf(c); \
          r = OP == OP_ADD ? a + b : OP == OP_ADC ? a + b + cin : OP == OP_SUB ? a - b : OP == OP_SBB ? a - b - cin : OP == OP_AND ? a & b : OP == OP_OR ? a | b : a ^ b; \
          st(ad, sz, r); alu(c, OP, a, b, sz); } \
        break;
    ALU(OP_ADD) ALU(OP_OR) ALU(OP_ADC) ALU(OP_SBB) ALU(OP_AND) ALU(OP_SUB) ALU(OP_XOR) ALU(OP_CMP) ALU(OP_TEST)

    case OP_MOV:
        if (i->form == F_R_RM) wr_reg(c, i->reg, sz, rd_rm(c, i, sz));
        else wr_rm(c, i, sz, i->form == F_RM_I ? i->imm : rd_reg(c, i->reg, sz));
        break;
    case OP_MOVNTI: st32(x86_ea(c, i), c->r[i->reg]); break;
    case OP_LEA: wr_reg(c, i->reg, sz, x86_ea_noseg(c, i)); break;
    case OP_MOVZX: r = i->opc & 1; b = rd_rm(c, i, r ? 2 : 1); wr_reg(c, i->reg, sz, b); break;
    case OP_MOVSX: r = i->opc & 1; b = rd_rm(c, i, r ? 2 : 1); wr_reg(c, i->reg, sz, sext(b, r ? 2 : 1)); break;
    case OP_CWDE: if (sz == 4) c->r[EAX] = (u32)(s16)c->r[EAX]; else wr_reg(c, EAX, 2, (u32)(s8)c->r[EAX]); break;
    case OP_CDQ: if (sz == 4) c->r[EDX] = (u32)((s32)c->r[EAX] >> 31); else wr_reg(c, EDX, 2, (u32)((s16)c->r[EAX] >> 15)); break;
    case OP_CMOV: b = rd_rm(c, i, sz); if (x86_cond(c, i->opc & 15)) wr_reg(c, i->reg, sz, b); break;
    case OP_SETCC: wr_rm(c, i, 1, x86_cond(c, i->opc & 15)); break;
    case OP_XCHG:
        b = rd_reg(c, i->reg, sz);
        if (i->mem) a = locked_rmw(c, i, b); else { a = rd_reg(c, i->rm, sz); wr_reg(c, i->rm, sz, b); }
        wr_reg(c, i->reg, sz, a);
        break;
    case OP_XADD:
        b = rd_reg(c, i->reg, sz);
        if (i->lock) { a = locked_rmw(c, i, b); alu(c, OP_ADD, a, b, sz); wr_reg(c, i->reg, sz, a); break; }
        a = rd_rm(c, i, sz);
        if (i->mem) { wr_rm(c, i, sz, a + b); alu(c, OP_ADD, a, b, sz); wr_reg(c, i->reg, sz, a); }
        else { r = alu(c, OP_ADD, a, b, sz); wr_reg(c, i->reg, sz, a); wr_reg(c, i->rm, sz, r); }
        break;
    case OP_CMPXCHG:
        b = rd_reg(c, i->reg, sz); r = rd_reg(c, EAX, sz);
        if (i->lock) {
            u32 ad = x86_ea(c, i);
            for (;;) {
                a = ld(ad, sz);
                if (a != r || cas(ad, sz, a, b)) break;
            }
            alu(c, OP_CMP, r, a, sz);
            if (a != r) wr_reg(c, EAX, sz, a);
            break;
        }
        a = rd_rm(c, i, sz);
        if (i->mem) wr_rm(c, i, sz, a == r ? b : a);       /* 不相等时也会写回原值 */
        alu(c, OP_CMP, r, a, sz);
        if (a == r) { if (!i->mem) wr_reg(c, i->rm, sz, b); } else wr_reg(c, EAX, sz, a);
        break;
    case OP_CMPXCHG8B: cmpxchg8b(c, i); break;
    case OP_INC: case OP_DEC: {
        u32 cf = fl_cf(c), cv;
        if (i->lock) a = locked_rmw(c, i, 0); else a = rd_rm(c, i, sz);
        if (i->op == OP_INC) { r = a + 1; cv = carries((a & 1) | ((a | 1) & ~r), sz); }
        else { r = a - 1; cv = carries((~a & 1) | ((~a | 1) & r), sz); }
        if (!i->lock) wr_rm(c, i, sz, r);
        set_res(c, r, sz);
        c->fc = (cv & 8) | cf << 31 | (cf ^ ((cv ^ cv << 1) >> 31)) << 30;
        break;
    }
    case OP_NOT: if (i->lock) locked_rmw(c, i, 0); else wr_rm(c, i, sz, ~rd_rm(c, i, sz)); break;
    case OP_NEG:
        if (i->lock) a = locked_rmw(c, i, 0); else { a = rd_rm(c, i, sz); wr_rm(c, i, sz, -a); }
        alu(c, OP_SUB, 0, a, sz);
        break;
    case OP_MUL: case OP_IMUL: multiply(c, i); break;
    case OP_DIV: case OP_IDIV: if ((r = divide(c, i)) != EV_NONE) return r; break;
    case OP_IMUL2: b = rd_rm(c, i, sz); wr_reg(c, i->reg, sz, imul2(c, rd_reg(c, i->reg, sz), b, sz)); break;
    case OP_IMUL3: b = rd_rm(c, i, sz); wr_reg(c, i->reg, sz, imul2(c, b, i->imm, sz)); break;
    case OP_ROL: case OP_ROR: case OP_RCL: case OP_RCR: case OP_SHL: case OP_SHR: case OP_SAL: case OP_SAR: {
        u32 n = i->form == F_RM_CL ? c->r[ECX] & 31 : i->imm;
        if (!i->mem) { wr_reg(c, i->rm, sz, shift(c, i->op, rd_reg(c, i->rm, sz), n, sz)); break; }
        u32 ad = x86_ea(c, i);
        a = ld(ad, sz);
        st(ad, sz, a);                                    /* 先确认可写，再算标志 */
        st(ad, sz, shift(c, i->op, a, n, sz));
        break;
    }
    case OP_SHLD: case OP_SHRD: {
        u32 n = i->form == F_RM_CL ? c->r[ECX] & 31 : i->imm;
        a = rd_rm(c, i, sz);
        if (i->mem) wr_rm(c, i, sz, a);
        wr_rm(c, i, sz, shiftd(c, i->op, a, rd_reg(c, i->reg, sz), n, sz));
        break;
    }
    case OP_BT: case OP_BTS: case OP_BTR: case OP_BTC: bit_op(c, i); break;
    case OP_BSF: case OP_BSR: {
        b = rd_rm(c, i, sz) & mask(sz);
        u32 fl = x86_get_flags(c);
        if (b) wr_reg(c, i->reg, sz, i->op == OP_BSF ? (u32)__builtin_ctz(b) : 31u - (u32)__builtin_clz(b));
        set_arith(c, b ? fl & ~FL_ZF : fl | FL_ZF);
        break;
    }
    case OP_POPCNT:
        b = rd_rm(c, i, sz) & mask(sz);
        for (r = 0, a = b; a; a &= a - 1) r++;
        wr_reg(c, i->reg, sz, r);
        c->fz = b; c->fs = 1; c->fc = 0;
        break;
    case OP_CRC32: b = rd_rm(c, i, sz); c->r[i->reg] = crc32c(c->r[i->reg], b, sz); break;
    case OP_BSWAP: c->r[i->rm] = sz == 4 ? __builtin_bswap32(c->r[i->rm]) : c->r[i->rm] & 0xffff0000u; break;

    case OP_PUSH: b = i->form == F_I ? i->imm : rd_rm(c, i, sz); push(c, sz, b); break;
    case OP_POP:
        a = ld(c->r[ESP], sz);
        if (i->mem) {                                     /* 地址用弹出之后的 ESP 计算 */
            c->r[ESP] += sz; r = x86_ea(c, i); c->r[ESP] -= sz;
            st(r, sz, a); c->r[ESP] += sz;
        } else { c->r[ESP] += sz; wr_reg(c, i->rm, sz, a); }
        break;
    case OP_PUSHA:
        a = c->r[ESP];
        st(a - 8 * sz, sz, c->r[EDI]);
        for (r = 0; r < 8; r++) st(a - (r + 1) * sz, sz, c->r[r]);
        c->r[ESP] = a - 8 * sz;
        break;
    case OP_POPA: {
        u32 v[8];
        a = c->r[ESP];
        for (r = 0; r < 8; r++) v[r] = ld(a + (7 - r) * sz, sz);
        for (r = 0; r < 8; r++) if (r != ESP) wr_reg(c, r, sz, v[r]);
        c->r[ESP] = a + 8 * sz;
        break;
    }
    case OP_PUSHF: push(c, sz, x86_get_flags(c) & ~(u32)(FL_RF | FL_TF)); break;
    case OP_POPF:
        a = ld(c->r[ESP], sz);
        if (sz == 2) a |= x86_get_flags(c) & 0xffff0000u;
        c->r[ESP] += sz;
        x86_set_flags(c, a);
        break;
    case OP_ENTER: {
        u32 lvl = i->imm2 & 31, sp = c->r[ESP], bp = c->r[EBP], fr;
        st(sp - sz, sz, bp); sp -= sz; fr = sp;
        for (r = 1; r < lvl; r++) { bp -= sz; st(sp - sz, sz, ld(bp, sz)); sp -= sz; }
        if (lvl) { st(sp - sz, sz, fr); sp -= sz; }
        sp -= i->imm;
        (void)ld8(sp);
        wr_reg(c, EBP, sz, fr); c->r[ESP] = sp;
        break;
    }
    case OP_LEAVE: a = ld(c->r[EBP], sz); c->r[ESP] = c->r[EBP] + sz; wr_reg(c, EBP, sz, a); break;

    case OP_JMP: next += i->imm; if (UNLIKELY(sz == 2)) next &= 0xffff; break;
    case OP_JMPI: next = rd_rm(c, i, sz); break;
    case OP_CALL: push(c, sz, next); next += i->imm; if (UNLIKELY(sz == 2)) next &= 0xffff; break;
    case OP_CALLI: a = rd_rm(c, i, sz); push(c, sz, next); next = a; break;
    case OP_RET: a = ld(c->r[ESP], sz); c->r[ESP] += sz + (i->opc == 0xc2 ? i->imm : 0); next = a; break;
    case OP_JCC: if (x86_cond(c, i->opc & 15)) { next += i->imm; if (UNLIKELY(sz == 2)) next &= 0xffff; } break;
    case OP_JECXZ: if (!(i->a16 ? c->r[ECX] & 0xffff : c->r[ECX])) next += i->imm; break;
    case OP_LOOP:
        if (i->a16) { wr_reg(c, ECX, 2, c->r[ECX] - 1); a = c->r[ECX] & 0xffff; } else a = --c->r[ECX];
        if (a && (i->opc == 0xe2 || fl_zf(c) == (i->opc & 1))) next += i->imm;
        break;
    case OP_MOVS: case OP_CMPS: case OP_STOS: case OP_LODS: case OP_SCAS: strings(c, i); break;

    case OP_CLC: fl_setco(c, 0, fl_of(c)); break;
    case OP_STC: fl_setco(c, 1, fl_of(c)); break;
    case OP_CMC: fl_setco(c, !fl_cf(c), fl_of(c)); break;
    case OP_CLD: c->eflags &= ~(u32)FL_DF; break;
    case OP_STD: c->eflags |= FL_DF; break;
    case OP_LAHF: w8(c, 4, (x86_get_flags(c) & 0xd5) | 2); break;
    case OP_SAHF: set_arith(c, (r8(c, 4) & 0xd5) | fl_of(c) << 11); break;
    case OP_SALC: wr_reg(c, EAX, 1, fl_cf(c) ? 0xff : 0); break;
    case OP_AAM: if (!i->imm) return EV_DIV0; bcd(c, i); break;
    case OP_DAA: case OP_DAS: case OP_AAA: case OP_AAS: case OP_AAD: bcd(c, i); break;
    case OP_XLAT:
        a = c->r[EBX] + (c->r[EAX] & 0xff);
        if (i->a16) a &= 0xffff;
        a += i->seg == SEG_FS ? c->fsbase : i->seg == SEG_GS ? c->gsbase : 0;
        wr_reg(c, EAX, 1, ld8(a));
        break;
    case OP_BOUND: {
        u32 ad = x86_ea(c, i);
        s32 v = (s32)sext(rd_reg(c, i->reg, sz), sz), lo = (s32)sext(ld(ad, sz), sz), hi = (s32)sext(ld(ad + sz, sz), sz);
        if (v < lo || v > hi) return EV_BOUND;
        break;
    }
    case OP_INTO: if (fl_of(c)) { c->eip = next; return EV_INTO; } break;
    case OP_INT3: c->eip = next; return EV_INT3;
    case OP_INTN: c->evarg = i->imm; return EV_INTN;      /* EIP 仍指向 int 指令 */
    case OP_PRIV: return EV_PRIV;
    case OP_BAD: case OP_UD: return EV_UD;
    case OP_HOSTCALL: c->evarg = i->imm; c->eip = next; return EV_HOSTCALL;
    case OP_NOP: break;
    case OP_CPUID: { u32 o[4]; x86_cpuid(c->r[EAX], c->r[ECX], o); c->r[EAX] = o[0]; c->r[EBX] = o[1]; c->r[ECX] = o[2]; c->r[EDX] = o[3]; break; }
    case OP_RDTSC: { u64 t = x86_rdtsc(); c->r[EAX] = (u32)t; c->r[EDX] = (u32)(t >> 32); break; }
    case OP_XGETBV: return EV_UD;
    case OP_MOVFSEG: if (i->mem) st16(x86_ea(c, i), c->seg[i->reg]); else wr_reg(c, i->rm, sz, c->seg[i->reg]); break;
    case OP_PUSHSEG: push(c, sz, c->seg[i->reg]); break;
    case OP_MOVTSEG: case OP_POPSEG:
        a = i->op == OP_POPSEG ? ld(c->r[ESP], sz) & 0xffff : rd_rm(c, i, 2);
        /* 平坦模式下只有原来那几个选择子有意义；FS 的值只能写回它自己 */
        if ((a | 3) != 0x2b && (a | 3) != 0x53 && (a | 3) != 0x23 && a > 3) return EV_GP;
        c->seg[i->reg] = (u16)a;
        if (i->op == OP_POPSEG) c->r[ESP] += sz;
        break;
    case OP_LSEG: return EV_GP;
    case OP_LAR: case OP_LSL: case OP_VERR: {
        a = rd_rm(c, i, 2) | 3;
        u32 fl = x86_get_flags(c), ok = a == 0x23 || a == 0x2b || a == 0x53;
        if (ok && i->op == OP_LAR) wr_reg(c, i->reg, sz, a == 0x23 ? 0xcffb00 : a == 0x2b ? 0xcff300 : 0x40f300);
        if (ok && i->op == OP_LSL) wr_reg(c, i->reg, sz, a == 0x53 ? 0xfff : 0xffffffff);
        if (i->op == OP_VERR && i->reg == 5) ok = a != 0x23 && ok;
        set_arith(c, ok ? fl | FL_ZF : fl & ~FL_ZF);
        break;
    }
    case OP_SGDT: a = x86_ea(c, i); st16(a, i->reg ? 0xfff : 0x7f); st32(a + 2, i->reg ? 0x8003f400u : 0x8003f000u); break;
    case OP_SMSW: if (i->mem) st16(x86_ea(c, i), 0x3b); else wr_reg(c, i->rm, sz, 0x8001003b); break;
    case OP_STR: a = i->reg ? 0x28 : 0; if (i->mem) st16(x86_ea(c, i), a); else wr_reg(c, i->rm, sz, a); break;
    case OP_FPU: { u32 e = x86_fpu(c, i); if (UNLIKELY(e)) return e; break; }
    case OP_FWAIT: if (UNLIKELY(c->fsw & ~c->fcw & 0x3f)) return EV_FPU; break;
    case OP_SSE: { u32 e = x86_sse(c, i); if (UNLIKELY(e)) return e; break; }
    default: return EV_UD;
    }
    c->eip = next;
    return EV_NONE;
}

/* SSE、SSE2 和常用的 SSSE3 -> NEON / VFP。只被 jit.c 包含。
 *
 * 一块代码里 XMMn 放在 qn（= d2n、d2n+1 = s4n..s4n+3），第一次用到时才从内存装入，改过的先不写回：
 * 块结束、调用解释器之前再写。中途内存出错时，平台层按 map 里记的“哪些没写回”从出错现场取。
 * q8-q15 是临时寄存器。单精度运算只能用 s0-s31，需要临时的就向暂时不用的 XMM 借一个（steal）。
 *
 * 浮点四则运算用 VFP 标量指令逐个做，不用 NEON 的打包浮点：NEON 会把非规格化数当成 0，也不理会舍入方式。
 * 结果是 NaN 时两种处理器给的值不同（符号、取哪个操作数），这种少见的情况转到块末尾的慢路径，由解释器重做这一条。
 */

/* ---------------------------------------------------------------- 编码。寄存器都写 D 号（0-31），Q 用它的低 D 号；单精度写 S 号 */
#define VD(d) (((d) & 15) << 12)
#define VDX(d) ((d) >> 4 << 6)
#define VN(n) ((n) & 15)
#define VNX(n) ((n) >> 4 << 7)
#define VM(m) (((m) >> 4 << 5) | ((m) & 15))
enum { Q1 = 1, D1 = 0 };
enum { T8 = 16, T9 = 18, T10 = 20, T11 = 22, DTMP = 31 };
static void n3(struct j *j, u32 u, u32 opc, u32 o1, u32 sz, u32 q, u32 d, u32 n, u32 m) { h2(j, 0xef00 | u << 12 | VDX(d) | sz << 4 | VN(n), VD(d) | opc << 8 | VNX(n) | q << 6 | o1 << 4 | VM(m)); }
static void nlong(struct j *j, u32 u, u32 opc, u32 sz, u32 d, u32 n, u32 m) { h2(j, 0xef80 | u << 12 | VDX(d) | sz << 4 | VN(n), VD(d) | opc << 8 | VNX(n) | VM(m)); }
static void n2(struct j *j, u32 a, u32 b, u32 sz, u32 d, u32 m) { h2(j, 0xffb0 | VDX(d) | sz << 2 | a, VD(d) | b << 6 | VM(m)); }        /* b 的最低位是 Q */
static void nshi(struct j *j, u32 u, u32 opc, u32 l, u32 q, u32 imm6, u32 d, u32 m) { h2(j, 0xef80 | u << 12 | VDX(d) | imm6, VD(d) | opc << 8 | l << 7 | q << 6 | 0x10 | VM(m)); }
static void nimm(struct j *j, u32 q, u32 cmode, u32 op, u32 v, u32 d) { h2(j, 0xef80 | v >> 7 << 12 | VDX(d) | (v >> 4 & 7), VD(d) | cmode << 8 | q << 6 | op << 5 | 0x10 | (v & 15)); }
static void next(struct j *j, u32 q, u32 d, u32 n, u32 m, u32 by) { h2(j, 0xefb0 | VDX(d) | VN(n), VD(d) | by << 8 | VNX(n) | q << 6 | VM(m)); }      /* {m:n} 右移 by 字节 */
static void ndup(struct j *j, u32 q, u32 bits, u32 d, u32 m, u32 x) { h2(j, 0xffb0 | VDX(d) | (bits == 32 ? x << 3 | 4 : x << 2 | 2), VD(d) | 0xc00 | q << 6 | VM(m)); }
static void ntbl(struct j *j, u32 d, u32 n, u32 two, u32 m) { h2(j, 0xffb0 | VDX(d) | VN(n), VD(d) | 0x800 | two << 8 | VNX(n) | VM(m)); }
static void nzero(struct j *j, u32 q, u32 d) { nimm(j, q, 0, 0, 0, d); }
static void movq(struct j *j, u32 d, u32 m) { if (d != m) n3(j, 0, 1, 1, 2, Q1, d, m, m); }
static void movd(struct j *j, u32 d, u32 m) { if (d != m) n3(j, 0, 1, 1, 2, D1, d, m, m); }
/* 通用寄存器 <-> 向量 */
static void set32(struct j *j, u32 d, u32 x, u32 r) { h2(j, 0xee00 | x << 5 | VN(d), r << 12 | 0xb10 | VNX(d)); }
static void get32(struct j *j, u32 r, u32 d, u32 x) { h2(j, 0xee10 | x << 5 | VN(d), r << 12 | 0xb10 | VNX(d)); }
static void set16(struct j *j, u32 d, u32 x, u32 r) { h2(j, 0xee00 | (x >> 1) << 5 | VN(d), r << 12 | 0xb30 | (x & 1) << 6 | VNX(d)); }
static void get16(struct j *j, u32 r, u32 d, u32 x) { h2(j, 0xee90 | (x >> 1) << 5 | VN(d), r << 12 | 0xb30 | (x & 1) << 6 | VNX(d)); }
static void setd(struct j *j, u32 d, u32 lo, u32 hi) { h2(j, 0xec40 | hi, lo << 12 | 0xb10 | VM(d)); }
static void getd(struct j *j, u32 lo, u32 hi, u32 d) { h2(j, 0xec50 | hi, lo << 12 | 0xb10 | VM(d)); }
static void sets(struct j *j, u32 s, u32 r) { h2(j, 0xee00 | s >> 1, r << 12 | 0xa10 | (s & 1) << 7); }
static void gets(struct j *j, u32 r, u32 s) { h2(j, 0xee10 | s >> 1, r << 12 | 0xa10 | (s & 1) << 7); }
/* VFP。dbl：双精度，寄存器写 D 号，否则写 S 号 */
#define FD(dbl, r) ((dbl) ? VD(r) : ((r) >> 1) << 12)
#define FDX(dbl, r) ((dbl) ? VDX(r) : ((r) & 1) << 6)
#define FN(dbl, r) ((dbl) ? VN(r) : (r) >> 1)
#define FNX(dbl, r) ((dbl) ? VNX(r) : ((r) & 1) << 7)
#define FM(dbl, r) ((dbl) ? VM(r) : ((r) & 1) << 5 | (r) >> 1)
enum { fADD = 0xee300000, fSUB = 0xee300040, fMUL = 0xee200000, fDIV = 0xee800000 };
static void vop(struct j *j, u32 op, u32 dbl, u32 d, u32 n, u32 m) { h2(j, op >> 16 | FDX(dbl, d) | FN(dbl, n), FD(dbl, d) | 0xa00 | dbl << 8 | FNX(dbl, n) | (op & 0x40) | FM(dbl, m)); }
static void vone(struct j *j, u32 op, u32 bits, u32 ddbl, u32 mdbl, u32 d, u32 m) { h2(j, op | FDX(ddbl, d), FD(ddbl, d) | 0xa40 | bits | FM(mdbl, m)); }
static void vsqrt(struct j *j, u32 dbl, u32 d, u32 m) { vone(j, 0xeeb1, 0x80 | dbl << 8, dbl, dbl, d, m); }
static void vmovs(struct j *j, u32 dbl, u32 d, u32 m) { if (d != m) vone(j, 0xeeb0, dbl << 8, dbl, dbl, d, m); }
static void vcmp(struct j *j, u32 dbl, u32 sig, u32 a, u32 b) { vone(j, 0xeeb4, dbl << 8 | sig << 7, dbl, dbl, a, b); h2(j, 0xeef1, 0xfa10); }        /* 结果进 ARM 条件码 */
static void s2dbl(struct j *j, u32 d, u32 s) { vone(j, 0xeeb7, 0x80, 1, 0, d, s); }
static void dbl2s(struct j *j, u32 s, u32 d) { vone(j, 0xeeb7, 0x180, 0, 1, s, d); }
static void i2f(struct j *j, u32 dbl, u32 d, u32 s) { vone(j, 0xeeb8, dbl << 8 | 0x80, dbl, 0, d, s); }
static void f2i(struct j *j, u32 dbl, u32 trunc, u32 s, u32 m) { vone(j, 0xeebd, dbl << 8 | trunc << 7, 0, dbl, s, m); }

/* ---------------------------------------------------------------- XMM 的缓存 */
enum { XMM = __builtin_offsetof(struct cpu, xmm) };
static void xmem(struct j *j, u32 load, u32 n) {
    for (u32 k = 0; k < 2; k++) h2(j, (load ? 0xed90 : 0xed80) | CPU, (2 * n + k) << 12 | 0xb00 | (XMM + 16 * n + 8 * k) / 4);
}
static u32 xget(struct j *j, u32 n) { if (!(j->valid >> n & 1)) { xmem(j, 1, n); j->valid |= (u8)(1u << n); } return 2 * n; }
static void xset(struct j *j, u32 n) { j->valid |= (u8)(1u << n); j->dirty |= (u8)(1u << n); }
static void xflush(struct j *j) { for (u32 n = 0; n < 8; n++) if (j->dirty >> n & 1) xmem(j, 0, n); j->dirty = 0; }
static u32 steal(struct j *j, u32 keep) {                  /* 借一个 q0-q7 当临时寄存器，返回 D 号 */
    u32 best = 8;
    for (u32 n = 0; n < 8; n++) {
        if (keep >> n & 1) continue;
        if (!(j->valid >> n & 1)) { best = n; break; }
        if (best == 8 || (j->dirty >> best & 1 && !(j->dirty >> n & 1))) best = n;
    }
    if (j->dirty >> best & 1) xmem(j, 0, best);
    j->valid &= (u8)~(1u << best); j->dirty &= (u8)~(1u << best);
    return 2 * best;
}

/* ---------------------------------------------------------------- 内存 */
static u32 ea_reg(struct j *j, const struct insn *i) {
    struct ea e = addr(j, i);
    u32 b = e.base;
    j->fmask = j->dirty;
    if (e.index != 16) { dpr(j, dADD, 0, 1, b, e.index, LSL, e.shift); b = 1; }
    if (e.off) { dp(j, dADD, 0, 1, b, IMM((u32)e.off), 3); b = 1; }
    return b;
}
static void vmem(struct j *j, const struct insn *i, u32 load, u32 bytes, u32 d) {      /* 4 字节：只动 d 的低一半 */
    u32 r = ea_reg(j, i), l = load ? 0x20 : 0;
    if (bytes == 4) h2(j, 0xf980 | l | VDX(d) | r, VD(d) | 0x80f);
    else h2(j, 0xf900 | l | VDX(d) | r, VD(d) | (bytes == 16 ? 0xa0f : 0x70f));
}
/* 要整个覆盖 XMMn 时从内存装入哪里：旧值已经在内存里就可以直接装，否则先装进临时的，出错时旧值还在 */
static u32 landing(struct j *j, u32 n) { return j->dirty >> n & 1 ? (u32)T8 : 2 * n; }
static u32 srcv(struct j *j, const struct insn *i, u32 bytes) { if (!i->mem) return xget(j, i->rm); vmem(j, i, 1, bytes, T9); return T9; }

/* ---------------------------------------------------------------- 慢路径 */
static void slow_if(struct j *j, const struct insn *i, u32 cond, u32 undo) {           /* undo：1 先从 T8 恢复目的寄存器的低一半，2 恢复整个 */
    if (!j->nslow || j->slow[j->nslow - 1].i != i) j->slow[j->nslow++] = (struct slow){ .i = i, .undo = (u8)undo };
    struct slow *s = &j->slow[j->nslow - 1];
    s->at[s->at[0] != 0] = j->p;                           /* 一条指令最多两处跳转 */
    j->p[0] = (u16)cond; j->p += 2;
}
static void slow_done(struct j *j, u32 before) { struct slow *s = &j->slow[j->nslow - 1]; s->back = j->p; s->dirty = (u8)before; s->valid = j->valid; }
static void branch_to(u16 *at, u32 cond, const u16 *to) {  /* b<cond>.w；cond = cAL 时 b.w */
    s32 d = (s32)(to - at) - 2;
    u32 s = (u32)d >> 31, v = (u32)d;
    if (cond == cAL) { at[0] = (u16)(0xf000 | s << 10 | (v >> 11 & 0x3ff)); at[1] = (u16)(0x9000 | ((v >> 22 & 1) ^ s ^ 1) << 13 | ((v >> 21 & 1) ^ s ^ 1) << 11 | (v & 0x7ff)); }
    else { at[0] = (u16)(0xf000 | s << 10 | cond << 6 | (v >> 11 & 0x3f)); at[1] = (u16)(0x8000 | (v >> 17 & 1) << 13 | (v >> 18 & 1) << 11 | (v & 0x7ff)); }
}
static void slow_emit(struct j *j) {
    for (u32 k = 0; k < j->nslow; k++) {
        struct slow *s = &j->slow[k];
        for (u32 q = 0; q < 2; q++) if (s->at[q]) branch_to(s->at[q], s->at[q][0], j->p);
        if (s->undo == 1) movd(j, 2 * s->i->reg, T8); else if (s->undo == 2) movq(j, 2 * s->i->reg, T8);
        for (u32 n = 0; n < 8; n++) if (s->dirty >> n & 1) xmem(j, 0, n);
        call_interp(j, s->i);
        for (u32 n = 0; n < 8; n++) if (s->valid >> n & 1) xmem(j, 1, n);
        branch_to(j->p, cAL, s->back);
        j->p += 2;
    }
}

/* ---------------------------------------------------------------- 整数：qd = qd op qb。返回 0：不会 */
static int vec(struct j *j, u32 op, u32 d, u32 b) {
    u32 sz;
    switch (op) {
    case 0x60: case 0x61: case 0x62:                       /* 低一半交错 */
        movd(j, d + 1, b);
        if (op == 0x62) n2(j, 2, 2, 2, d, d + 1); else n2(j, 2, 6, op & 3, d, d + 1);
        return 1;
    case 0x68: case 0x69: case 0x6a:
        movd(j, d, d + 1); movd(j, d + 1, b + 1);
        if (op == 0x6a) n2(j, 2, 2, 2, d, d + 1); else n2(j, 2, 6, op & 3, d, d + 1);
        return 1;
    case 0x6c: movd(j, d + 1, b); return 1;
    case 0x6d: movd(j, d, d + 1); movd(j, d + 1, b + 1); return 1;
    case 0x63: case 0x67: case 0x6b:                       /* 饱和收窄 */
        sz = op == 0x6b; n2(j, 2, op == 0x67 ? 9 : 10, sz, d, d);
        if (b == d) movd(j, d + 1, d); else n2(j, 2, op == 0x67 ? 9 : 10, sz, d + 1, b);
        return 1;
    case 0x64: case 0x65: case 0x66: n3(j, 0, 3, 0, op & 3, Q1, d, d, b); return 1;
    case 0x74: case 0x75: case 0x76: n3(j, 1, 8, 1, op & 3, Q1, d, d, b); return 1;
    case 0xfc: case 0xfd: case 0xfe: n3(j, 0, 8, 0, op & 3, Q1, d, d, b); return 1;
    case 0xd4: n3(j, 0, 8, 0, 3, Q1, d, d, b); return 1;
    case 0xf8: case 0xf9: case 0xfa: case 0xfb: n3(j, 1, 8, 0, op & 3, Q1, d, d, b); return 1;
    case 0xd8: case 0xd9: n3(j, 1, 2, 1, op & 1, Q1, d, d, b); return 1;
    case 0xe8: case 0xe9: n3(j, 0, 2, 1, op & 1, Q1, d, d, b); return 1;
    case 0xdc: case 0xdd: n3(j, 1, 0, 1, op & 1, Q1, d, d, b); return 1;
    case 0xec: case 0xed: n3(j, 0, 0, 1, op & 1, Q1, d, d, b); return 1;
    case 0xda: n3(j, 1, 6, 1, 0, Q1, d, d, b); return 1;
    case 0xde: n3(j, 1, 6, 0, 0, Q1, d, d, b); return 1;
    case 0xea: n3(j, 0, 6, 1, 1, Q1, d, d, b); return 1;
    case 0xee: n3(j, 0, 6, 0, 1, Q1, d, d, b); return 1;
    case 0xe0: n3(j, 1, 1, 0, 0, Q1, d, d, b); return 1;
    case 0xe3: n3(j, 1, 1, 0, 1, Q1, d, d, b); return 1;
    case 0xdb: n3(j, 0, 1, 1, 0, Q1, d, d, b); return 1;
    case 0xdf: n3(j, 0, 1, 1, 1, Q1, d, b, d); return 1;   /* vbic：b & ~d */
    case 0xeb: n3(j, 0, 1, 1, 2, Q1, d, d, b); return 1;
    case 0xef: n3(j, 1, 1, 1, 0, Q1, d, d, b); return 1;
    case 0xd5: n3(j, 0, 9, 1, 1, Q1, d, d, b); return 1;
    case 0xe4: case 0xe5:                                  /* 乘积的高 16 位 */
        nlong(j, op == 0xe4, 12, 1, T8, d, b); nlong(j, op == 0xe4, 12, 1, T10, d + 1, b + 1);
        nshi(j, 0, 8, 0, 0, 16, d, T8); nshi(j, 0, 8, 0, 0, 16, d + 1, T10);
        return 1;
    case 0xf4: n2(j, 2, 8, 2, T8, d); n2(j, 2, 8, 2, T8 + 1, b); nlong(j, 1, 12, 2, d, T8, T8 + 1); return 1;
    case 0xf5:
        nlong(j, 0, 12, 1, T8, d, b); nlong(j, 0, 12, 1, T10, d + 1, b + 1);
        n3(j, 0, 11, 1, 2, D1, d, T8, T8 + 1); n3(j, 0, 11, 1, 2, D1, d + 1, T10, T10 + 1);
        return 1;
    case 0xf6: n3(j, 1, 7, 0, 0, Q1, d, d, b); n2(j, 0, 11, 0, d, d); n2(j, 0, 11, 1, d, d); n2(j, 0, 11, 2, d, d); return 1;
    case 0xd1: case 0xd2: case 0xd3: case 0xe1: case 0xe2: case 0xf1: case 0xf2: case 0xf3: {      /* 次数在 b 的低 64 位 */
        sz = op & 3;
        n2(j, 2, 11, 2, T9, b);                            /* 饱和到 32 位 */
        nimm(j, D1, 0, 0, 8u << sz, T9 + 1);
        n3(j, 1, 6, 1, 2, D1, T9, T9, T9 + 1);
        ndup(j, Q1, sz == 1 ? 16 : 32, T9, T9, 0);
        if (op < 0xf0) n2(j, 1, 15, sz == 1 ? 1 : 2, T9, T9);
        n3(j, op >> 4 != 14, 4, 0, sz, Q1, d, T9, d);
        return 1;
    }
    }
    return 0;
}
/* 立即数移位。kind：2 逻辑右 4 算术右 6 左 */
static void vshift(struct j *j, u32 kind, u32 sz, u32 n, u32 d) {
    u32 bits = 8u << sz, l = sz == 3;
    if (kind == 4 && n >= bits) n = bits;
    if (!n) return;
    if (kind != 4 && n >= bits) { nzero(j, Q1, d); return; }
    if (kind == 6) nshi(j, 0, 5, l, Q1, l ? n : bits + n, d, d);
    else nshi(j, kind == 2, 0, l, Q1, l ? 64 - n : 2 * bits - n, d, d);
}
/* dd = { src[a], src[b] }，32 位一个；dd 不能是 src 的一部分 */
static void pair(struct j *j, u32 dd, u32 src, u32 a, u32 b) {
    u32 x = src + a / 2, y = src + b / 2;
    if (a == b) ndup(j, D1, 32, dd, x, a & 1);
    else if (b == a + 1 && !(a & 1)) movd(j, dd, x);
    else if (a == b + 1 && !(b & 1)) n2(j, 0, 0, 2, dd, x);
    else if (a & 1 && !(b & 1)) next(j, D1, dd, x, y, 4);
    else { ndup(j, D1, 32, DTMP, x, a & 1); ndup(j, D1, 32, dd, y, b & 1); next(j, D1, dd, DTMP, dd, 4); }
}
static void words4(struct j *j, u32 dd, u32 s, u32 v) {    /* 一个 D 里四个 16 位数重排 */
    u32 r[2] = { 0, 0 };
    if (v == 0xe4) { movd(j, dd, s); return; }
    if (v == 0xb1) { n2(j, 0, 2, 1, dd, s); return; }
    if (v == 0x1b) { n2(j, 0, 0, 1, dd, s); return; }
    if (v == 0x4e) { n2(j, 0, 0, 2, dd, s); return; }
    if (v == (v & 3) * 0x55) { ndup(j, D1, 16, dd, s, v & 3); return; }
    for (u32 k = 0; k < 4; k++) { u32 w = v >> (2 * k) & 3; r[k >> 1] |= (2 * w | (2 * w + 1) << 8) << 16 * (k & 1); }
    movi(j, 0, r[0]); movi(j, 2, r[1]); setd(j, DTMP, 0, 2);
    ntbl(j, dd, s, 0, DTMP);
}

/* ---------------------------------------------------------------- 一条指令 */
enum { pNP, p66, pF3, pF2 };
u32 g_jit_fpexc;                                           /* 有程序打开了 SIMD 浮点异常：会产生异常的指令都解释执行 */
static u32 sse_prefix(const struct insn *i) { return i->rep == 0xf2 ? pF2 : i->rep == 0xf3 ? pF3 : i->p66 ? p66 : pNP; }
static int is_comis(const struct insn *i) { return i->op == OP_SSE && i->map == 1 && (i->opc == 0x2e || i->opc == 0x2f) && !i->rep && !g_jit_fpexc; }
/* 单精度内存操作数要放进 s 寄存器：借一个。返回 S 号 */
static u32 srcs(struct j *j, const struct insn *i, u32 bytes, u32 keep) {
    if (!i->mem) return xget(j, i->rm) * 2;
    u32 t = steal(j, keep);
    vmem(j, i, 1, bytes, t);
    return 2 * t;
}
static void skip1(struct j *j, u32 cond) { h1(j, 0xd000 | cond << 8 | 1); }            /* 条件成立就跳过下一条（4 字节） */

static int fparith(struct j *j, const struct insn *i, u32 p) {
    const u32 op = i->opc, D = i->reg, d = 2 * D, sqrt = op == 0x51;
    const u32 f = op == 0x58 ? fADD : op == 0x59 ? fMUL : op == 0x5c ? fSUB : fDIV;
    u32 b;
    xget(j, D);
    if (op == 0x5d || op == 0x5f) {                        /* min max：不满足就取第二个操作数，包括相等和 NaN */
        u32 dbl = p == p66 || p == pF2, n = p == pNP ? 4 : p == p66 ? 2 : 1;
        b = dbl ? srcv(j, i, n * 8) : srcs(j, i, n * 4, 1u << D);
        for (u32 k = 0; k < n; k++) { u32 a = dbl ? d + k : 2 * d + k; vcmp(j, dbl, 1, a, b + k); if (a == b + k) continue; skip1(j, op == 0x5d ? cMI : cGT); vmovs(j, dbl, a, b + k); }
        xset(j, D);
        return 1;
    }
    if (p == pF3 || p == pNP) {
        u32 n = p == pNP ? 4 : 1;
        b = srcs(j, i, n * 4, 1u << D);
        u32 was = j->dirty;
        if (n == 4) movq(j, T8, d); else movd(j, T8, d);
        for (u32 k = 0; k < n; k++) if (sqrt) vsqrt(j, 0, 2 * d + k, b + k); else vop(j, f, 0, 2 * d + k, 2 * d + k, b + k);
        if (n == 1) { vcmp(j, 0, 0, 2 * d, 2 * d); slow_if(j, i, cVS, 1); }
        else {
            n3(j, 0, 14, 0, 0, Q1, T9, d, d);              /* 不是 NaN 的位置全 1 */
            n3(j, 0, 1, 1, 0, D1, T9, T9, T9 + 1);
            getd(j, 0, 2, T9);
            dpr(j, dAND, 0, 0, 0, 2, 0, 0);
            dpi_raw(j, dADD, 1, 0, 0, 1);
            slow_if(j, i, cNE, 2);
        }
        slow_done(j, was);
    } else {
        u32 n = p == p66 ? 2 : 1;
        b = srcv(j, i, n * 8);
        for (u32 k = 0; k < n; k++) if (sqrt) vsqrt(j, 1, T8 + k, b + k); else vop(j, f, 1, T8 + k, d + k, b + k);
        for (u32 k = 0; k < n; k++) { vcmp(j, 1, 0, T8 + k, T8 + k); slow_if(j, i, cVS, 0); }
        if (n == 2) movq(j, d, T8); else movd(j, d, T8);
        slow_done(j, j->dirty);
    }
    xset(j, D);
    return 1;
}
static int fpcmp(struct j *j, const struct insn *i, u32 p) {
    static const u8 cc[8] = { cEQ, cMI, cLS, cVS, cNE, cPL, cHI, cVC };
    const u32 D = i->reg, d = 2 * D, pr = i->imm & 7, dbl = p == p66 || p == pF2, n = p == pNP ? 4 : p == p66 ? 2 : 1, sig = (pr & 3) == 1 || (pr & 3) == 2;
    xget(j, D);
    u32 b = dbl ? srcv(j, i, n * 8) : srcs(j, i, n * 4, 1u << D);
    for (u32 k = 0; k < n; k++) { vcmp(j, dbl, sig, dbl ? d + k : 2 * d + k, b + k); movi(j, k, 0); skip1(j, cc[pr] ^ 1); movi(j, k, ~0u); }
    if (dbl) for (u32 k = 0; k < n; k++) setd(j, d + k, k, k);
    else if (n == 1) set32(j, d, 0, 0); else { setd(j, d, 0, 1); setd(j, d + 1, 2, 3); }
    xset(j, D);
    return 1;
}
static int comis(struct j *j, const struct insn *i, u32 p, u32 need) {
    const u32 d = xget(j, i->reg), dbl = p == p66;
    u32 b = dbl ? srcv(j, i, 8) : srcs(j, i, 4, 1u << i->reg);
    vcmp(j, dbl, i->opc == 0x2f, dbl ? d : 2 * d, b);      /* 下面都不改 ARM 条件码：后面的条件指令可能直接用 */
    if (need & (ZF | SF | PF)) { movi(j, 1, 1); skip1(j, cVC); movi(j, 1, 0); if (need & (SF | PF)) stc(j, 1, FS); }
    if (need & ZF) { movi(j, 0, 1); skip1(j, cNE); movi(j, 0, 0); dpr(j, dAND, 0, 0, 0, 1, 0, 0); stc(j, 0, FZ); }
    if (need & (CF | OF | AF)) { movi(j, 2, 0); skip1(j, cGE); movi(j, 2, 0xc0000000u); stc(j, 2, FC); }
    return 1;
}
static int convert(struct j *j, const struct insn *i, u32 p) {
    const u32 op = i->opc, D = i->reg, d = 2 * D;
    u32 b, t, r;
    switch (op) {
    case 0x2a:
        if (p < pF3) return 0;
        xget(j, D);
        if (i->mem) { struct ea e = addr(j, i); mem(j, oLDR, 0, &e); r = 0; } else r = R(i->rm);
        sets(j, 2 * d, r);
        i2f(j, p == pF2, p == pF2 ? d : 2 * d, 2 * d);
        xset(j, D);
        return 1;
    case 0x2c: case 0x2d: {                                /* 越界和 NaN 两边结果不同，走慢路径 */
        if (p < pF3) return 0;
        u32 dbl = p == pF2, keep = i->mem ? 0 : 1u << i->rm;
        if (dbl) { b = srcv(j, i, 8); t = 2 * steal(j, keep); }
        else if (i->mem) { t = b = srcs(j, i, 4, 0); }
        else { b = 2 * xget(j, i->rm); t = 2 * steal(j, keep); }
        vcmp(j, dbl, 0, b, b); slow_if(j, i, cVS, 0);
        f2i(j, dbl, op == 0x2c, t, b);
        gets(j, 0, t);
        dpr(j, dORN, 0, 1, 15, 0, 0, 0);
        dpi_raw(j, dSUB, 1, 15, 1, (u32)modimm(0x80000000u)); slow_if(j, i, cEQ, 0);
        movr(j, R(D), 0);
        slow_done(j, j->dirty);
        return 1;
    }
    case 0x5a:
        if (p == pNP) { b = srcs(j, i, 8, 0); s2dbl(j, d + 1, b + 1); s2dbl(j, d, b); }
        else if (p == p66) { b = srcv(j, i, 16); dbl2s(j, 2 * d, b); dbl2s(j, 2 * d + 1, b + 1); nzero(j, D1, d + 1); }
        else { xget(j, D); if (p == pF3) { b = srcs(j, i, 4, 1u << D); s2dbl(j, d, b); } else { b = srcv(j, i, 8); dbl2s(j, 2 * d, b); } }
        xset(j, D);
        return 1;
    case 0x5b:
        if (p == pF2) return 0;
        b = srcs(j, i, 16, 0);
        if (p == pNP) { for (u32 k = 0; k < 4; k++) i2f(j, 0, 2 * d + k, b + k); xset(j, D); return 1; }
        n3(j, 0, 14, 0, 0, Q1, T9, b / 2, b / 2); n2(j, 0, 23, 0, T9, T9); vshift(j, 6, 2, 31, T9);        /* NaN 的位置 = 0x80000000 */
        for (u32 k = 0; k < 4; k++) f2i(j, 0, p == pF3, 2 * d + k, b + k);
        nimm(j, Q1, 6, 1, 0x80, T10);                      /* 0x7fffffff 只可能是越界：换成 0x80000000 */
        n3(j, 1, 8, 1, 2, Q1, T10, d, T10); n3(j, 1, 1, 1, 0, Q1, d, d, T10); n3(j, 0, 1, 1, 2, Q1, d, d, T9);
        xset(j, D);
        return 1;
    default:                                               /* E6 */
        if (p != pF3) return 0;
        b = srcs(j, i, 8, 0); i2f(j, 1, d + 1, b + 1); i2f(j, 1, d, b);
        xset(j, D);
        return 1;
    }
}

static int sse(struct j *j, const struct insn *i, u32 need) {
    const u32 op = i->opc, p = sse_prefix(i), m = i->mem, D = i->reg, S = i->rm, d = 2 * D, s = 2 * S;
    const u32 imm = i->imm & 0xff;
    u32 b, t;
    if (i->map == 2) {
        if (p != p66) return 0;
        switch (op) {
        case 0x00:
            xget(j, D); b = srcv(j, i, 16);
            nimm(j, Q1, 14, 0, 0x8f, T8); n3(j, 0, 1, 1, 0, Q1, T8, b, T8);
            ntbl(j, T10, d, 1, T8); ntbl(j, T10 + 1, d, 1, T8 + 1);
            movq(j, d, T10);
            break;
        case 0x01: case 0x02:
            xget(j, D); b = srcv(j, i, 16);
            n3(j, 0, 11, 1, op, D1, T8, d, d + 1); n3(j, 0, 11, 1, op, D1, T8 + 1, b, b + 1);
            movq(j, d, T8);
            break;
        case 0x04:                                         /* 无符号 x 有符号，相邻两个饱和相加 */
            xget(j, D); b = srcv(j, i, 16);
            for (u32 k = 0; k < 2; k++) {
                u32 q = k ? T11 : T8;
                nshi(j, 1, 10, 0, 0, 8, q, d + k); nshi(j, 0, 10, 0, 0, 8, T10, b + k);
                n3(j, 0, 9, 1, 1, Q1, q, q, T10); n2(j, 0, 9, 1, q, q);
            }
            n2(j, 2, 10, 1, d, T8); n2(j, 2, 10, 1, d + 1, T11);
            break;
        case 0x1c: case 0x1d: case 0x1e: b = srcv(j, i, 16); n2(j, 1, 13, op & 3, d, b); break;
        default: return 0;
        }
        xset(j, D);
        return 1;
    }
    if (i->map == 3) {
        if (op != 0x0f || p != p66) return 0;
        xget(j, D); b = srcv(j, i, 16);
        if (imm < 16) next(j, Q1, d, b, d, imm); else if (imm < 32) { nzero(j, Q1, T8); next(j, Q1, d, d, T8, imm - 16); } else nzero(j, Q1, d);
        xset(j, D);
        return 1;
    }
    switch (op) {
    /* ---- 传送 ---- */
    case 0x10: case 0x7e: case 0x6e:
        if (op == 0x7e && p == p66) { xget(j, D); if (m) vmem(j, i, 0, 4, d); else get32(j, R(S), d, 0); return 1; }
        if (op == 0x7e ? p != pF3 : op == 0x6e ? p != p66 : 0) return 0;
        if (op == 0x10 && p <= p66) goto load;
        if (op == 0x6e || (op == 0x10 && p == pF3)) {
            if (m) { t = landing(j, D); nzero(j, Q1, t); vmem(j, i, 1, 4, t); movq(j, d, t); }
            else if (op == 0x6e) { nzero(j, Q1, d); set32(j, d, 0, R(S)); }
            else { xget(j, D); xget(j, S); vmovs(j, 0, 2 * d, 2 * s); }
        } else if (m) { t = landing(j, D); vmem(j, i, 1, 8, t); nzero(j, D1, t + 1); movq(j, d, t); }
        else { xget(j, S); if (op == 0x10) xget(j, D); movd(j, d, s); if (op == 0x7e) nzero(j, D1, d + 1); }
        xset(j, D);
        return 1;
    case 0x6f: if (p != p66 && p != pF3) return 0; goto load;
    case 0xf0: if (p != pF2 || !m) return 0; goto load;
    case 0x28: if (p > p66) return 0;
    load:
        if (m) { t = landing(j, D); vmem(j, i, 1, 16, t); movq(j, d, t); }
        else { if (D == S) return 1; xget(j, S); movq(j, d, s); }
        xset(j, D);
        return 1;
    case 0x11:
        if (p <= p66) goto store;
        xget(j, D);
        if (m) { vmem(j, i, 0, p == pF3 ? 4 : 8, d); return 1; }
        xget(j, S);
        if (p == pF3) vmovs(j, 0, 2 * s, 2 * d); else movd(j, s, d);
        xset(j, S);
        return 1;
    case 0x7f: if (p != p66 && p != pF3) return 0; goto store;
    case 0x2b: case 0xe7: if (!m || (op == 0xe7 ? p != p66 : p > p66)) return 0; goto store;
    case 0x29: if (p > p66) return 0;
    store:
        if (!m && D == S) return 1;
        xget(j, D);
        if (m) vmem(j, i, 0, 16, d); else { movq(j, s, d); xset(j, S); }
        return 1;
    case 0xd6:
        if (p != p66) return 0;
        xget(j, D);
        if (m) vmem(j, i, 0, 8, d); else { movd(j, s, d); nzero(j, D1, s + 1); xset(j, S); }
        return 1;
    case 0x12: case 0x16: {
        const u32 h = op == 0x16;
        if (p == pF3) { b = srcv(j, i, 16); movq(j, T8, b); movq(j, T10, b); n2(j, 2, 3, 2, T8, T10); movq(j, d, h ? T10 : T8); xset(j, D); return 1; }
        if (p == pF2) {
            if (h) return 0;
            if (m) { t = landing(j, D); vmem(j, i, 1, 8, t); } else t = xget(j, S);
            movd(j, d + 1, t); movd(j, d, t);
            xset(j, D);
            return 1;
        }
        if (!m && p) return 0;
        xget(j, D);
        if (m) { t = j->dirty >> D & 1 ? (u32)T8 : d + h; vmem(j, i, 1, 8, t); movd(j, d + h, t); }
        else { xget(j, S); movd(j, d + h, s + !h); }
        xset(j, D);
        return 1;
    }
    case 0x13: case 0x17: if (!m || p > p66) return 0; xget(j, D); vmem(j, i, 0, 8, d + (op == 0x17)); return 1;
    case 0x50:
        if (m || p > p66) return 0;
        xget(j, S);
        if (p) { get32(j, 0, s, 1); get32(j, 1, s + 1, 1); shi(j, LSR, 0, 0, 31); shi(j, LSR, 1, 1, 31); dpr(j, dORR, 0, R(D), 0, 1, LSL, 1); return 1; }
        nshi(j, 0, 8, 0, 0, 16, T8, s);                    /* 每个数的高 16 位 */
        getd(j, 0, 2, T8);
        shi(j, LSR, 1, 0, 31); ubfx(j, 0, 0, 15, 1); dpr(j, dORR, 0, 0, 0, 1, LSL, 1);
        ubfx(j, 1, 2, 15, 1); dpr(j, dORR, 0, 0, 0, 1, LSL, 2);
        shi(j, LSR, 1, 2, 31); dpr(j, dORR, 0, R(D), 0, 1, LSL, 3);
        return 1;
    case 0xd7:
        if (m || p != p66) return 0;
        xget(j, S);
        movi(j, 0, 0x08040201); movi(j, 2, 0x80402010); setd(j, T9, 0, 2);
        nshi(j, 0, 0, 0, Q1, 9, T8, s);                    /* 符号铺满每个字节 */
        n3(j, 0, 1, 1, 0, D1, T8, T8, T9); n3(j, 0, 1, 1, 0, D1, T8 + 1, T8 + 1, T9);
        n3(j, 0, 11, 1, 0, D1, T8, T8, T8 + 1); n3(j, 0, 11, 1, 0, D1, T8, T8, T8); n3(j, 0, 11, 1, 0, D1, T8, T8, T8);
        get16(j, R(D), T8, 0);
        return 1;
    case 0xc4:
        if (p != p66) return 0;
        xget(j, D);
        if (m) { struct ea e = addr(j, i); mem(j, oLDRH, 0, &e); t = 0; } else t = R(S);
        set16(j, d + (imm >> 2 & 1), imm & 3, t);
        xset(j, D);
        return 1;
    case 0xc5: if (m || p != p66) return 0; xget(j, S); get16(j, R(D), s + (imm >> 2 & 1), imm & 3); return 1;

    /* ---- 重排 ---- */
    case 0x70:
        if (!p) return 0;
        b = srcv(j, i, 16);
        if (p != p66) { u32 h = p == pF3; if (D != S || m) movd(j, d + !h, b + !h); words4(j, d + h, b + h, imm); }
        else if (imm == 0xe4) movq(j, d, b);
        else if (imm == 0x4e) next(j, Q1, d, b, b, 8);
        else if (imm == 0xb1) n2(j, 0, 1, 2, d, b);
        else if (imm == (imm & 3) * 0x55) ndup(j, Q1, 32, d, b + (imm >> 1 & 1), imm & 1);
        else { t = b == d ? (u32)T8 : d; pair(j, t, b, imm & 3, imm >> 2 & 3); pair(j, t + 1, b, imm >> 4 & 3, imm >> 6); movq(j, d, t); }
        xset(j, D);
        return 1;
    case 0xc6:
        if (p > p66) return 0;
        xget(j, D); b = srcv(j, i, 16);
        if (p) { movd(j, T8, d + (imm & 1)); movd(j, T8 + 1, b + (imm >> 1 & 1)); }
        else { pair(j, T8, d, imm & 3, imm >> 2 & 3); pair(j, T8 + 1, b, imm >> 4 & 3, imm >> 6); }
        movq(j, d, T8);
        xset(j, D);
        return 1;
    case 0x71: case 0x72: case 0x73: {
        const u32 kind = D, sz = op - 0x70;
        if (m || p != p66 || kind < 2) return 0;
        if (kind & 1 ? op != 0x73 : kind == 4 && op == 0x73) return 0;
        xget(j, S);
        if (!(kind & 1)) vshift(j, kind, sz, imm, s);
        else if (imm > 15) nzero(j, Q1, s);
        else if (imm) { nzero(j, Q1, T8); if (kind == 3) next(j, Q1, s, s, T8, imm); else next(j, Q1, s, T8, s, 16 - imm); }
        xset(j, S);
        return 1;
    }
    /* ---- 浮点 ---- */
    case 0x51: case 0x58: case 0x59: case 0x5c: case 0x5d: case 0x5e: case 0x5f: return g_jit_fpexc ? 0 : fparith(j, i, p);
    case 0xc2: return g_jit_fpexc ? 0 : fpcmp(j, i, p);
    case 0x2e: case 0x2f: return is_comis(i) ? comis(j, i, p, need) : 0;
    case 0x2a: case 0x2c: case 0x2d: case 0x5a: case 0x5b: case 0xe6: return g_jit_fpexc ? 0 : convert(j, i, p);
    }
    /* ---- 其余：qd = qd op 源 ---- */
    u32 v = op;
    if (op >= 0x54 && op <= 0x57) { static const u8 tab[4] = { 0xdb, 0xdf, 0xeb, 0xef }; if (p > p66) return 0; v = tab[op & 3]; }
    else if (op == 0x14 || op == 0x15) { if (p > p66) return 0; v = p ? op + 0x58 : op == 0x14 ? 0x62 : 0x6a; }
    else if (p != p66 || !((op >= 0x60 && op <= 0x6d) || (op >= 0x74 && op <= 0x76) || (op >= 0xd1 && op != 0xd6 && op != 0xf0 && op != 0xf7 && op < 0xff))) return 0;
    if (!m && D == S && (v == 0xef || (v >= 0xf8 && v <= 0xfb) || (v >= 0x64 && v <= 0x66))) { nzero(j, Q1, d); xset(j, D); return 1; }
    if (!m && D == S && v >= 0x74 && v <= 0x76) { nimm(j, Q1, 14, 0, 0xff, d); xset(j, D); return 1; }
    xget(j, D); b = srcv(j, i, 16);
    if (!vec(j, v, d, b)) return 0;
    xset(j, D);
    return 1;
}

/* x86 -> Thumb-2。
 *
 * r4-r11 = EAX ECX EDX EBX ESP EBP ESI EDI，r12 = struct cpu，r0-r3 和 lr 随便用。
 * 栈上：[0] cpu，[4] 直接跳转出口，[8] 事件出口，[12] 调用解释器。
 *
 * 每条 x86 指令先做完可能出错的内存访问，再改寄存器；出错时由平台层按代码偏移找到是哪一条，
 * 从 r4-r11 取回寄存器，因此随时可以从出错的那一条重来。
 * 标志只在后面确实有人用时才算；紧跟着的条件指令直接用 ARM 的条件码。
 */
#include "jit.h"

u32 g_jit_div, g_jit_host;
enum { CF = 1, PF = 2, AF = 4, ZF = 8, SF = 16, OF = 32, ALL = 63 };
enum { FC = __builtin_offsetof(struct cpu, fc), FZ = __builtin_offsetof(struct cpu, fz), FS = __builtin_offsetof(struct cpu, fs), EIP = __builtin_offsetof(struct cpu, eip),
       FSB = __builtin_offsetof(struct cpu, fsbase), GSB = __builtin_offsetof(struct cpu, gsbase), JC = __builtin_offsetof(struct cpu, jcache) };
enum { LR = 14, PC = 15, CPU = 12 };
#define R(n) (4 + (n))
/* ARM 条件 */
enum { cEQ, cNE, cCS, cCC, cMI, cPL, cVS, cVC, cHI, cLS, cGE, cLT, cGT, cLE, cAL };
/* 数据处理指令 */
enum { dAND = 0, dBIC = 1, dORR = 2, dORN = 3, dEOR = 4, dADD = 8, dADC = 10, dSBC = 11, dSUB = 13, dRSB = 14 };
enum { LSL, LSR, ASR, ROR };

struct slow { const struct insn *i; u16 *at[2], *back; u8 dirty, valid, undo; };
struct j {
    u16 *p, *start;
    u8 valid, dirty, fmask;                                /* XMM：已在 q 寄存器里的，改过还没写回内存的，这条指令访问内存时没写回的 */
    u32 nslow; struct slow slow[64];
};

/* ---------------------------------------------------------------- 编码 */
INLINE void h1(struct j *j, u32 a) { *j->p++ = (u16)a; }
INLINE void h2(struct j *j, u32 a, u32 b) { j->p[0] = (u16)a; j->p[1] = (u16)b; j->p += 2; }
static void dpr(struct j *j, u32 op, u32 s, u32 d, u32 n, u32 m, u32 type, u32 sh) { h2(j, 0xea00 | op << 5 | s << 4 | n, (sh >> 2) << 12 | d << 8 | (sh & 3) << 6 | type << 4 | m); }
static s32 modimm(u32 v) {                                 /* Thumb-2 的 12 位立即数编码，不行返回 -1 */
    if (v < 256) return (s32)v;
    u32 b = v & 0xff;
    if (v == (b | b << 16)) return (s32)(0x100 | b);
    if (v == (b << 8 | b << 24)) return -1;
    if (v == b * 0x01010101u) return (s32)(0x300 | b);
    if ((v & 0xff00ff) == 0 && (v >> 8 & 0xff) == v >> 24) return (s32)(0x200 | (v >> 8 & 0xff));
    u32 z = (u32)__builtin_clz(v), rot = z + 8;
    u32 w = v << z;                                        /* 最高位在 31 */
    if (w & 0x00ffffff) return -1;
    return (s32)(rot << 7 | (w >> 24 & 0x7f));
}
static void dpi_raw(struct j *j, u32 op, u32 s, u32 d, u32 n, u32 e) { h2(j, 0xf000 | (e >> 11 & 1) << 10 | op << 5 | s << 4 | n, (e >> 8 & 7) << 12 | d << 8 | (e & 0xff)); }
static void movr(struct j *j, u32 d, u32 m) { if (d != m) h1(j, 0x4600 | (d & 8) << 4 | m << 3 | (d & 7)); }
static void movw(struct j *j, u32 d, u32 v, u32 top) { h2(j, (top ? 0xf2c0 : 0xf240) | (v >> 11 & 1) << 10 | v >> 12, (v >> 8 & 7) << 12 | d << 8 | (v & 0xff)); }
static void movi(struct j *j, u32 d, u32 v) {
    s32 e;
    if ((e = modimm(v)) >= 0) { dpi_raw(j, dORR, 0, d, 15, (u32)e); return; }
    if ((e = modimm(~v)) >= 0) { dpi_raw(j, dORN, 0, d, 15, (u32)e); return; }
    movw(j, d, v & 0xffff, 0);
    if (v >> 16) movw(j, d, v >> 16, 1);
}
struct opd { u32 imm, v; };                                /* 寄存器号或立即数 */
#define REG(r) ((struct opd){ 0, (r) })
#define IMM(x) ((struct opd){ 1, (x) })
static void dp(struct j *j, u32 op, u32 s, u32 d, u32 n, struct opd b, u32 tmp) {
    s32 e;
    if (!b.imm) { dpr(j, op, s, d, n, b.v, 0, 0); return; }
    if ((e = modimm(b.v)) >= 0) { dpi_raw(j, op, s, d, n, (u32)e); return; }
    if (!s) {
        if (op == dADD && (e = modimm(-b.v)) >= 0) { dpi_raw(j, dSUB, 0, d, n, (u32)e); return; }
        if (op == dSUB && (e = modimm(-b.v)) >= 0) { dpi_raw(j, dADD, 0, d, n, (u32)e); return; }
        if ((op == dADD || op == dSUB) && b.v < 4096) { h2(j, (op == dADD ? 0xf200 : 0xf2a0) | (b.v >> 11) << 10 | n, (b.v >> 8 & 7) << 12 | d << 8 | (b.v & 0xff)); return; }
        if (op == dAND && (e = modimm(~b.v)) >= 0) { dpi_raw(j, dBIC, 0, d, n, (u32)e); return; }
    }
    movi(j, tmp, b.v);
    dpr(j, op, s, d, n, tmp, 0, 0);
}
static void shi(struct j *j, u32 type, u32 d, u32 m, u32 n) { dpr(j, dORR, 0, d, 15, m, type, n); }          /* 移位量 1..31 */
static void cmpz(struct j *j, u32 r) { dpi_raw(j, dSUB, 1, 15, r, 0); }
static void ubfx(struct j *j, u32 d, u32 n, u32 lsb, u32 w) { h2(j, 0xf3c0 | n, (lsb >> 2) << 12 | d << 8 | (lsb & 3) << 6 | (w - 1)); }
static void sbfx(struct j *j, u32 d, u32 n, u32 lsb, u32 w) { h2(j, 0xf340 | n, (lsb >> 2) << 12 | d << 8 | (lsb & 3) << 6 | (w - 1)); }
static void bfi(struct j *j, u32 d, u32 n, u32 lsb, u32 w) { h2(j, 0xf360 | n, (lsb >> 2) << 12 | d << 8 | (lsb & 3) << 6 | (lsb + w - 1)); }
static void sext_to(struct j *j, u32 d, u32 m, u32 sz) { if (sz == 4) movr(j, d, m); else h2(j, sz == 1 ? 0xfa4f : 0xfa0f, 0xf080 | d << 8 | m); }
static void zext_to(struct j *j, u32 d, u32 m, u32 sz) { if (sz == 4) movr(j, d, m); else h2(j, sz == 1 ? 0xfa5f : 0xfa1f, 0xf080 | d << 8 | m); }
static void clz(struct j *j, u32 d, u32 m) { h2(j, 0xfab0 | m, 0xf080 | d << 8 | m); }
static void it(struct j *j, u32 cond) { h1(j, 0xbf08 | cond << 4); }
/* 读写内存：基址寄存器加 0..4095 */
enum { oSTRB = 0xf880, oLDRB = 0xf890, oSTRH = 0xf8a0, oLDRH = 0xf8b0, oSTR = 0xf8c0, oLDR = 0xf8d0, oLDRSB = 0xf990, oLDRSH = 0xf9b0 };
static void lsi(struct j *j, u32 op, u32 t, u32 n, u32 off) { h2(j, op | n, t << 12 | off); }
static void ldc(struct j *j, u32 t, u32 off) { lsi(j, oLDR, t, CPU, off); }
static void stc(struct j *j, u32 t, u32 off) { lsi(j, oSTR, t, CPU, off); }

/* ---------------------------------------------------------------- 内存操作数 */
struct ea { u32 base, index, shift; s32 off; };            /* index = 16 表示没有 */
static struct ea addr(struct j *j, const struct insn *i) { /* 需要时用 r1 */
    struct ea e = { 1, 16, 0, 0 };
    u32 b = i->base, x = i->index;
    s32 d = (s32)i->disp;
    if (!i->seg) {
        if (b != NOREG && x == NOREG && d > -256 && d < 4096) { e.base = R(b); e.off = d; return e; }
        if (b != NOREG && x != NOREG && !d) { e.base = R(b); e.index = R(x); e.shift = i->scale; return e; }
        if (b != NOREG && x != NOREG && d > -256 && d < 4096) { dpr(j, dADD, 0, 1, R(b), R(x), LSL, i->scale); e.off = d; return e; }
        if (b == NOREG && x == NOREG) { movi(j, 1, i->disp & ~0xfffu); e.off = (s32)(i->disp & 0xfff); return e; }
    } else {
        ldc(j, 1, i->seg == SEG_FS ? FSB : GSB);
        if (b == NOREG && x == NOREG && d >= 0 && d < 4096) { e.off = d; return e; }
        dp(j, dADD, 0, 1, 1, IMM(i->disp), 3);
        if (b != NOREG) dpr(j, dADD, 0, 1, 1, R(b), 0, 0);
        if (x != NOREG) dpr(j, dADD, 0, 1, 1, R(x), LSL, i->scale);
        return e;
    }
    movi(j, 1, i->disp);
    if (b != NOREG) { if (x != NOREG) dpr(j, dADD, 0, 1, 1, R(b), 0, 0); else { e.index = R(b); return e; } }
    if (x != NOREG) { e.index = R(x); e.shift = i->scale; }
    return e;
}
static void mem(struct j *j, u32 op, u32 t, const struct ea *e) {
    if (e->index != 16) h2(j, (op & ~0x80u) | e->base, t << 12 | e->shift << 4 | e->index);
    else if (e->off >= 0) h2(j, op | e->base, t << 12 | (u32)e->off);
    else h2(j, (op & ~0x80u) | e->base, t << 12 | 0xc00 | (u32)-e->off);
}
static u32 ldop(u32 sz) { return sz == 4 ? oLDR : sz == 2 ? oLDRH : oLDRB; }
static u32 stop(u32 sz) { return sz == 4 ? oSTR : sz == 2 ? oSTRH : oSTRB; }

/* ---------------------------------------------------------------- 寄存器操作数 */
/* 取寄存器值，零扩展；32 位时直接给出所在的 ARM 寄存器 */
static u32 rdreg(struct j *j, u32 n, u32 sz, u32 tmp) {
    if (sz == 4) return R(n);
    if (sz == 2) zext_to(j, tmp, R(n), 2);
    else if (n < 4) zext_to(j, tmp, R(n), 1);
    else ubfx(j, tmp, R(n - 4), 8, 8);
    return tmp;
}
static void wrreg(struct j *j, u32 n, u32 sz, u32 v) {
    if (sz == 4) movr(j, R(n), v);
    else if (sz == 2) bfi(j, R(n), v, 0, 16);
    else if (n < 4) bfi(j, R(n), v, 0, 8);
    else bfi(j, R(n - 4), v, 8, 8);
}

static void call_interp(struct j *j, const struct insn *i) {
#ifdef STATS
    ((struct insn *)i)->viajit = 1;
#endif
    movi(j, 1, (u32)i);
    lsi(j, oLDR, 3, 13, 12);
    h1(j, 0x4780 | 3 << 3);
}
#include "neon.h"

/* ---------------------------------------------------------------- 标志分析 */
static u32 cond_use(u32 cc) {
    static const u8 t[8] = { OF, CF, ZF, CF | ZF, SF, PF, SF | OF, ZF | SF | OF };
    return t[cc >> 1 & 7];
}
static void effects(const struct insn *i, u32 *use, u32 *def) {
    u32 u = 0, d = 0, n;
    switch (i->op) {
    case OP_ADD: case OP_OR: case OP_AND: case OP_SUB: case OP_XOR: case OP_CMP: case OP_TEST: case OP_NEG: case OP_XADD: case OP_CMPXCHG:
    case OP_MUL: case OP_IMUL: case OP_IMUL2: case OP_IMUL3: case OP_POPCNT: d = ALL; break;
    case OP_ADC: case OP_SBB: u = CF; d = ALL; break;
    case OP_INC: case OP_DEC: d = ALL & ~CF; break;
    case OP_ROL: case OP_ROR: if (i->form != F_RM_CL && i->imm & 31) d = CF | OF; break;
    case OP_RCL: case OP_RCR: u = CF; break;
    case OP_SHL: case OP_SHR: case OP_SAL: case OP_SAR: case OP_SHLD: case OP_SHRD: if (i->form != F_RM_CL && i->imm & 31) d = ALL; break;
    case OP_BT: case OP_BTS: case OP_BTR: case OP_BTC: case OP_CLC: case OP_STC: d = CF; break;
    case OP_BSF: case OP_BSR: d = ZF; break;
    case OP_CMC: u = CF; d = CF; break;
    case OP_SALC: u = CF; break;
    case OP_SETCC: case OP_CMOV: case OP_JCC: u = cond_use(i->opc & 15); break;
    case OP_LOOP: if (i->opc != 0xe2) u = ZF; break;
    case OP_LAHF: u = ALL & ~OF; break;
    case OP_SAHF: d = ALL & ~OF; break;
    case OP_DAA: case OP_DAS: case OP_AAA: case OP_AAS: u = CF | AF; d = ALL; break;
    case OP_CMPS: case OP_SCAS: if (!i->rep) d = ALL; break;
    case OP_POPF: d = ALL; break;
    case OP_FPU:
        n = i->opc & 7;
        if (!i->mem && (n == 2 || (n == 3 && i->reg < 4))) u = ALL;
        if (!i->mem && (n == 3 || n == 7) && (i->reg == 5 || i->reg == 6)) d = ALL;
        break;
    case OP_SSE: if ((i->map == 1 && (i->opc == 0x2e || i->opc == 0x2f)) || (i->map == 2 && i->opc == 0x17)) d = ALL; break;
    case OP_MOV: case OP_LEA: case OP_XCHG: case OP_CMPXCHG8B: case OP_MOVNTI: case OP_NOT: case OP_DIV: case OP_IDIV: case OP_BSWAP: case OP_CRC32:
    case OP_MOVZX: case OP_MOVSX: case OP_CWDE: case OP_CDQ: case OP_PUSH: case OP_POP: case OP_PUSHA: case OP_POPA: case OP_ENTER: case OP_LEAVE:
    case OP_JMP: case OP_CALL: case OP_JECXZ: case OP_MOVS: case OP_STOS: case OP_LODS: case OP_CLD: case OP_STD: case OP_XLAT: case OP_NOP:
    case OP_CPUID: case OP_RDTSC: case OP_MOVFSEG: case OP_MOVTSEG: case OP_PUSHSEG: case OP_POPSEG: case OP_LAR: case OP_LSL: case OP_VERR:
    case OP_SGDT: case OP_SMSW: case OP_STR: case OP_FWAIT: break;
    default: u = ALL;                                      /* 间接跳转、返回、中断：不知道后面谁会看 */
    }
    *use = u; *def = d;
}
/* 从 pc 开始往前看几条，哪些标志可能被用到。结果记下来，同一个目标常被问很多次 */
enum { NLIVE = 8192 };
static struct { u32 pc, live; } seen[NLIVE];
void jit_forget(void) { memset(seen, 0, sizeof seen); }
static u32 look(u32 pc, u32 depth);
static u32 live_at(u32 pc, u32 depth) {
    u32 h = (pc ^ pc >> 13) & (NLIVE - 1);
    if (!jit_may_peek(pc)) return ALL;
    if (seen[h].pc == pc && pc) return seen[h].live;
    u32 v = look(pc, depth);
    seen[h].pc = pc; seen[h].live = v;
    return v;
}
static u32 look(u32 pc, u32 depth) {
    u32 live = 0, open = ALL;                              /* open：还没有被改写的标志 */
    for (u32 k = 0; k < 10 && open; k++) {
        struct insn x;
        u8 raw[16];
        u32 u, d;
        if (!jit_peek(pc, raw) || !x86_decode(&x, raw, pc, 15)) return live | open;
        effects(&x, &u, &d);
        live |= u & open;
        open &= ~d;
        if (x.op == OP_JCC || x.op == OP_LOOP || x.op == OP_JECXZ) {
            if (!open || !depth || x.p66) return live | open;
            return live | (open & (live_at(pc + x.len, depth - 1) | live_at(pc + x.len + x.imm, depth - 1)));
        }
        if (x.op == OP_JMP || x.op == OP_CALL) { if (x.p66) return live | open; pc += x.len + x.imm; continue; }
        if (x.end) return live | open;
        pc += x.len;
    }
    return live | open;
}

/* ---------------------------------------------------------------- 条件 */
enum { K_NONE, K_SUB, K_ADD, K_INC, K_SH, K_FP };                /* 产生 ARM 条件码的方式 */
static u32 producer(const struct insn *i) {
    if (i->lock || i->a16) return K_NONE;
    switch (i->op) {
    case OP_SUB: case OP_CMP: case OP_AND: case OP_OR: case OP_XOR: case OP_TEST: case OP_NEG: return K_SUB;
    case OP_ADD: return K_ADD;
    case OP_INC: case OP_DEC: return K_INC;
    case OP_SSE: return is_comis(i) ? K_FP : K_NONE;
    case OP_SHL: case OP_SAL: case OP_SHR: case OP_SAR: return i->sz == 4 && i->form != F_RM_CL && i->imm & 31 ? K_SH : K_NONE;
    }
    return K_NONE;
}
static s32 armcond(u32 kind, u32 cc) {
    static const s8 sub[16] = { cVS, cVC, cCC, cCS, cEQ, cNE, cLS, cHI, cMI, cPL, -1, -1, cLT, cGE, cLE, cGT };
    s32 r = sub[cc];
    if (kind == K_FP) return cc == 2 ? cLT : cc == 3 ? cGE : cc == 6 ? cLE : cc == 7 ? cGT : cc == 10 ? cVS : cc == 11 ? cVC : -1;      /* 不可比较时 CF ZF PF 都是 1 */
    if (kind == K_ADD) { if (cc == 2) return cCS; if (cc == 3) return cCC; if (cc == 6 || cc == 7) return -1; }
    if (kind == K_INC && cc >= 2 && cc <= 7 && cc != 4 && cc != 5) return -1;
    if (kind == K_SH && cc != 4 && cc != 5 && cc != 8 && cc != 9) return -1;
    return r;
}
/* 哪些条件指令能直接接前面运算留下的 ARM 条件码。arm[k]：第 k 条要留下条件码；fused[k]：第 k 条用哪个 ARM 条件，-1 = 从内存算 */
static void fuse(const struct insn *i, u32 n, u8 *arm, s8 *fused) {
    for (u32 k = 0; k < n; k++) { arm[k] = 0; fused[k] = -1; }
    for (u32 k = 0; k < n; k++) {
        u32 kind = producer(&i[k]);
        if (!kind) continue;
        for (u32 q = k + 1; q < n; q++) {
            const struct insn *x = &i[q];
            if (x->lock || x->a16) break;
            if (x->op == OP_JCC || (x->op == OP_CMOV && x->sz == 4) || (x->op == OP_SETCC && !(x->mem && x->seg))) {
                s32 c = x->p66 && x->op == OP_JCC ? -1 : armcond(kind, x->opc & 15);
                if (c < 0) break;                          /* 要从内存算，会改 ARM 标志 */
                fused[q] = (s8)c; arm[k] = 1;
                continue;
            }
            /* 这些翻译出来不碰 ARM 条件码 */
            if (x->op == OP_MOV || (x->op == OP_LEA && x->sz == 4) || ((x->op == OP_MOVZX || x->op == OP_MOVSX) && x->sz == 4) || x->op == OP_NOP ||
                ((x->op == OP_PUSH || (x->op == OP_POP && !x->mem)) && x->sz == 4)) continue;
            break;
        }
    }
}
/* 第 k 条访问内存出错，要从它重来，后面改由解释器接着做。前面的比较结果可能只在 ARM 条件码里（没有写进内存），换算回来。
   不换算的话，“比较、写内存、条件跳转”中间那次写碰到写保护时，跳转会用到更早的旧标志 */
void jit_flags_back(struct cpu *c, const struct insn *i, u32 n, u32 k, u32 cpsr) {
    u8 arm[64];
    s8 fused[64];
    u32 p = k, q = k, N = cpsr >> 31, Z = cpsr >> 30 & 1, C = cpsr >> 29 & 1, V = cpsr >> 28 & 1, cf;
    if (n > 60) return;
    fuse(i, n, arm, fused);
    while (q < n && fused[q] < 0 && !arm[q]) q++;          /* 后面第一个用条件码的 */
    if (q == n || fused[q] < 0) return;
    while (p && !arm[p - 1]) p--;
    if (!p) return;
    switch (producer(&i[p - 1])) {
    case K_FP: cf = N | V; c->fc = cf << 31 | cf << 30; c->fz = !(Z | V); c->fs = !V; return;      /* 不可比较：C V；PF 由 fs 低 8 位定 */
    case K_SUB: cf = !C; c->fc = (c->fc & 8) | cf << 31 | (cf ^ V) << 30; break;
    case K_ADD: cf = C; c->fc = (c->fc & 8) | cf << 31 | (cf ^ V) << 30; break;
    case K_INC: c->fc = (c->fc & ~(1u << 30)) | (c->fc >> 31 ^ V) << 30; break;                    /* CF 不变 */
    }
    c->fz = !Z;
    c->fs = (c->fs & 0x7fffffff) | N << 31;                /* PF 没人用条件码算，要用的话已经在内存里 */
}
/* 从内存里的标志算条件，返回 ARM 条件；用 r2 r3 */
static u32 memcond(struct j *j, u32 cc) {
    u32 inv = cc & 1;
    switch (cc >> 1) {
    case 0: ldc(j, 3, FC); dpr(j, dEOR, 1, 3, 3, 3, LSL, 1); return inv ? cPL : cMI;
    case 1: ldc(j, 3, FC); cmpz(j, 3); return inv ? cPL : cMI;
    case 2: ldc(j, 3, FZ); cmpz(j, 3); return inv ? cNE : cEQ;
    case 3: ldc(j, 2, FZ); ldc(j, 3, FC); clz(j, 2, 2); shi(j, LSR, 2, 2, 5); dpr(j, dORR, 1, 3, 2, 3, LSR, 31); return inv ? cEQ : cNE;
    case 4: ldc(j, 3, FS); cmpz(j, 3); return inv ? cPL : cMI;
    case 5: ldc(j, 3, FS); dpr(j, dEOR, 0, 3, 3, 3, LSR, 4); dp(j, dAND, 0, 3, 3, IMM(15), 0); movw(j, 2, 0x9669, 0); h2(j, 0xfa20 | 2, 0xf000 | 2 << 8 | 3); dp(j, dAND, 1, 15, 2, IMM(1), 0); return inv ? cEQ : cNE;
    case 6: ldc(j, 3, FS); ldc(j, 2, FC); dpr(j, dEOR, 0, 2, 2, 2, LSL, 1); dpr(j, dEOR, 1, 3, 3, 2, 0, 0); return inv ? cPL : cMI;
    default: ldc(j, 3, FS); ldc(j, 2, FC); dpr(j, dEOR, 0, 2, 2, 2, LSL, 1); dpr(j, dEOR, 0, 3, 3, 2, 0, 0); ldc(j, 2, FZ); clz(j, 2, 2); shi(j, LSR, 2, 2, 5); dpr(j, dORR, 1, 3, 2, 3, LSR, 31); return inv ? cEQ : cNE;
    }
}

/* ---------------------------------------------------------------- 运算和标志 */
/* 结果在 r；a、b 还在；用 r1、lr。need：要写进内存的标志 */
static void put_res(struct j *j, u32 r, u32 sz, u32 need) {
    if (sz < 4 && need & (ZF | SF | PF)) { sext_to(j, LR, r, sz); r = LR; }
    if (need & ZF) stc(j, r, FZ);
    if (need & (SF | PF)) stc(j, r, FS);
}
static void put_carry(struct j *j, u32 v, u32 sz, u32 need) {      /* v 是进位向量，会被改 */
    if (sz < 4) {
        if (need & AF) dp(j, dAND, 0, LR, v, IMM(8), 0);
        shi(j, LSL, v, v, 32 - sz * 8);
        if (need & AF) dpr(j, dORR, 0, v, v, LR, 0, 0);
    }
    stc(j, v, FC);
}
enum { G_ADD, G_SUB, G_LOGIC };
static void put_flags(struct j *j, u32 how, u32 a, struct opd b, u32 r, u32 sz, u32 need) {
    if (need & (CF | OF | AF)) {
        if (how == G_LOGIC) { movi(j, 1, 0); stc(j, 1, FC); }
        else if (how == G_ADD) { dpr(j, dAND, 0, 1, a, b.v, 0, 0); dpr(j, dORR, 0, LR, a, b.v, 0, 0); dpr(j, dBIC, 0, LR, LR, r, 0, 0); dpr(j, dORR, 0, 1, 1, LR, 0, 0); put_carry(j, 1, sz, need); }
        else { dpr(j, dBIC, 0, 1, b.v, a, 0, 0); dpr(j, dORN, 0, LR, b.v, a, 0, 0); dpr(j, dAND, 0, LR, LR, r, 0, 0); dpr(j, dORR, 0, 1, 1, LR, 0, 0); put_carry(j, 1, sz, need); }
    }
    put_res(j, r, sz, need);
}
/* 给紧跟着的条件指令准备 ARM 条件码；a、b、r 都还在，用 r1、lr */
static void put_arm(struct j *j, u32 how, u32 a, struct opd b, u32 r, u32 sz) {
    u32 k = 32 - sz * 8;
    if (how == G_LOGIC) { if (k) { shi(j, LSL, LR, r, k); r = LR; } cmpz(j, r); return; }
    if (!k) { dp(j, how == G_ADD ? dADD : dSUB, 1, 15, a, b, LR); return; }
    shi(j, LSL, 1, a, k);
    if (b.imm) dp(j, how == G_ADD ? dADD : dSUB, 1, 15, 1, IMM(b.v << k), LR);
    else dpr(j, how == G_ADD ? dADD : dSUB, 1, 15, 1, b.v, LSL, k);
}

/* 原子操作：32 位、地址对齐的就地用 ldrex/strex 做，不对齐的走慢路径。临时寄存器 r0 r1 r2 r3 lr；producer() 不会让它们供 ARM 条件码 */
static void dmb(struct j *j) { h2(j, 0xf3bf, 0x8f5b); }
static void ldrex(struct j *j, u32 t, u32 n) { h2(j, 0xe850 | n, t << 12 | 0xf00); }
static void strex(struct j *j, u32 d, u32 t, u32 n) { h2(j, 0xe840 | n, t << 12 | d << 8); }
static void back_ne(struct j *j, const u16 *to) { s32 d = (s32)(to - j->p) - 2; h1(j, 0xd100 | ((u32)d & 0xff)); }
static int atomic(struct j *j, const struct insn *i, u32 need) {
    const u32 op = i->op;
    u32 ra, how = 0, dop = 0;
    struct opd b = IMM(0);
    u16 *top, *out;
    if (i->sz != 4 || !i->mem || i->a16) return 0;
    switch (op) {
    case OP_CMPXCHG: case OP_XADD: case OP_XCHG: break;
    case OP_ADD: dop = dADD; how = G_ADD; break;
    case OP_SUB: dop = dSUB; how = G_SUB; break;
    case OP_AND: dop = dAND; how = G_LOGIC; break;
    case OP_OR: dop = dORR; how = G_LOGIC; break;
    case OP_XOR: dop = dEOR; how = G_LOGIC; break;
    case OP_INC: case OP_DEC: if (need & (CF | OF | AF)) return 0; dop = op == OP_INC ? dADD : dSUB; how = G_LOGIC; b = IMM(1); break;
    default: return 0;
    }
    ra = ea_reg(j, i);                                     /* r1 或者就是基址寄存器 */
    dpi_raw(j, dAND, 1, 15, ra, 3);
    slow_if(j, i, cNE, 0);
    dmb(j);
    if (op == OP_CMPXCHG) {
        top = j->p;
        ldrex(j, 0, ra);
        dpr(j, dSUB, 1, 15, 0, R(EAX), 0, 0);
        out = j->p++;
        strex(j, 2, R(i->reg), ra);
        cmpz(j, 2); back_ne(j, top);
        *out = (u16)(0xd100 | ((j->p - out - 2) & 0xff));
        dmb(j);
        if (need) { dpr(j, dSUB, 0, 3, R(EAX), 0, 0, 0); put_flags(j, G_SUB, R(EAX), REG(0), 3, 4, need); }
        movr(j, R(EAX), 0);
    } else if (op == OP_XCHG) {
        top = j->p;
        ldrex(j, 0, ra); strex(j, 2, R(i->reg), ra);
        cmpz(j, 2); back_ne(j, top);
        dmb(j);
        movr(j, R(i->reg), 0);
    } else {
        if (op == OP_XADD) { dop = dADD; how = G_ADD; b = REG(R(i->reg)); }
        else if (op != OP_INC && op != OP_DEC) {
            if (i->form == F_RM_R) b = REG(R(i->reg));
            else { b = IMM(i->imm); if (modimm(i->imm) < 0 || (how != G_LOGIC && need & (CF | OF | AF))) { movi(j, 2, i->imm); b = REG(2); } }
        }
        top = j->p;
        ldrex(j, 0, ra);
        dp(j, dop, 0, 3, 0, b, LR);
        strex(j, LR, 3, ra);
        cmpz(j, LR); back_ne(j, top);
        dmb(j);
        put_flags(j, how, 0, b, 3, 4, need);
        if (op == OP_XADD) movr(j, R(i->reg), 0);
    }
    slow_done(j, j->dirty);
    return 1;
}
/* 不带重复前缀的 STOS、MOVS、LODS。DF = 1（极少）走慢路径。先访问内存再改寄存器，出错时寄存器还是原样 */
static int string1(struct j *j, const struct insn *i) {
    const u32 op = i->op, sz = i->sz;
    if (i->rep || i->seg) return 0;
    ldc(j, 2, __builtin_offsetof(struct cpu, eflags));
    dp(j, dAND, 1, 15, 2, IMM(FL_DF), 0);
    slow_if(j, i, cNE, 0);
    struct ea s = { R(ESI), 16, 0, 0 }, d = { R(EDI), 16, 0, 0 };
    if (op != OP_STOS) mem(j, ldop(sz), 0, &s);
    if (op != OP_LODS) mem(j, stop(sz), op == OP_STOS ? R(EAX) : 0, &d); else wrreg(j, EAX, sz, 0);
    if (op != OP_STOS) dp(j, dADD, 0, R(ESI), R(ESI), IMM(sz), 0);
    if (op != OP_LODS) dp(j, dADD, 0, R(EDI), R(EDI), IMM(sz), 0);
    slow_done(j, j->dirty);
    return 1;
}
/* 8、16 位的立即数移位。要进位之类的标志时交给解释器 */
static int shift_small(struct j *j, const struct insn *i, u32 need) {
    const u32 op = i->op, sz = i->sz, bits = sz * 8;
    u32 n = i->imm & 31, a;
    struct ea e;
    if (i->form == F_RM_CL || need & (CF | OF | AF) || !n) return 0;
    if (op == OP_ROL || op == OP_ROR) { need = 0; n &= bits - 1; if (!n) return 0; if (op == OP_ROR) n = bits - n; } else if (n >= bits) return 0;
    if (i->mem) { e = addr(j, i); mem(j, ldop(sz), 0, &e); a = 0; } else a = rdreg(j, i->rm, sz, 0);
    if (op == OP_SAR) { sext_to(j, 2, a, sz); shi(j, ASR, 3, 2, n); }
    else if (op == OP_SHR) shi(j, LSR, 3, a, n);
    else { shi(j, LSL, 3, a, n); if (op == OP_ROL || op == OP_ROR) dpr(j, dORR, 0, 3, 3, a, LSR, bits - n); }
    if (i->mem) mem(j, stop(sz), 3, &e);
    put_res(j, 3, sz, need);
    if (!i->mem) wrreg(j, i->rm, sz, 3);
    return 1;
}

/* ---------------------------------------------------------------- 单条指令。返回 0：交给解释器 */
static int emit(struct j *j, const struct insn *i, u32 need, u32 arm, s32 fused) {
    const u32 sz = i->sz, op = i->op;
    struct ea e;
    u32 a, r, how, dop;
    struct opd b;
    if (i->lock) return atomic(j, i, need);
    if (i->a16) return 0;
    switch (op) {
    case OP_ADD: case OP_SUB: case OP_AND: case OP_OR: case OP_XOR: case OP_CMP: case OP_TEST: case OP_ADC: case OP_SBB: {
        const u32 wr = op != OP_CMP && op != OP_TEST, c_in = op == OP_ADC || op == OP_SBB;
        u32 dst = NOREG;                                   /* 写到寄存器时的编号 */
        how = op == OP_ADD || op == OP_ADC ? G_ADD : op == OP_SUB || op == OP_SBB || op == OP_CMP ? G_SUB : G_LOGIC;
        dop = op == OP_ADD ? dADD : op == OP_ADC ? dADC : op == OP_SBB ? dSBC : how == G_SUB ? dSUB : op == OP_OR ? dORR : op == OP_XOR ? dEOR : dAND;
        if (i->form == F_R_RM) {
            dst = i->reg;
            if (i->mem) { e = addr(j, i); mem(j, ldop(sz), 2, &e); b = REG(2); } else b = REG(rdreg(j, i->rm, sz, 2));
            a = rdreg(j, dst, sz, 0);
        } else {
            if (i->mem) { e = addr(j, i); mem(j, ldop(sz), 0, &e); a = 0; } else { dst = i->rm; a = rdreg(j, dst, sz, 0); }
            if (i->form == F_RM_I) b = IMM(i->imm & (sz == 4 ? 0xffffffffu : sz == 2 ? 0xffffu : 0xffu)); else b = REG(rdreg(j, i->reg, sz, 2));
        }
        /* 清零的惯用写法 */
        if (op == OP_XOR && !b.imm && a == b.v && sz == 4) {
            movi(j, R(dst), 0);
            if (need & (CF | OF | AF)) stc(j, R(dst), FC);
            put_res(j, R(dst), 4, need);
            if (arm) cmpz(j, R(dst));
            return 1;
        }
        if (c_in) { ldc(j, 3, FC); if (op == OP_ADC) dpr(j, dADD, 1, 3, 3, 3, 0, 0); else { shi(j, LSR, 3, 3, 31); dpi_raw(j, dRSB, 1, 3, 3, 0); } }
        if (b.imm && how != G_LOGIC && need & (CF | OF | AF)) { movi(j, 2, b.v); b = REG(2); }
        if (!need && dst != NOREG && sz == 4 && wr) {      /* 最常见：不要标志，或者只要 ARM 条件码 */
            if (arm && how != G_LOGIC) dp(j, dop, 1, R(dst), a, b, LR);
            else { dp(j, dop, 0, R(dst), a, b, LR); if (arm) cmpz(j, R(dst)); }
            return 1;
        }
        if (!need && !wr) {
            if (!arm) return 1;                            /* 标志没人要；内存已经读过 */
            if (sz == 4) { dp(j, how == G_LOGIC ? dAND : dSUB, 1, how == G_LOGIC ? 3 : 15, a, b, LR); if (how == G_LOGIC) cmpz(j, 3); return 1; }
            if (how == G_SUB) { put_arm(j, how, a, b, 0, sz); return 1; }
        }
        dp(j, dop, 0, 3, a, b, LR);
        if (wr && dst == NOREG) mem(j, stop(sz), 3, &e);
        put_flags(j, how, a, b, 3, sz, need);
        if (arm) put_arm(j, how, a, b, 3, sz);
        if (wr && dst != NOREG) wrreg(j, dst, sz, 3);
        return 1;
    }
    case OP_INC: case OP_DEC: case OP_NEG: {
        how = op == OP_INC ? G_ADD : G_SUB;
        if (i->mem) { e = addr(j, i); mem(j, ldop(sz), 0, &e); a = 0; } else a = rdreg(j, i->rm, sz, 0);
        if (!need && !i->mem && sz == 4) { if (op == OP_NEG) dpi_raw(j, dRSB, arm, R(i->rm), a, 0); else dpi_raw(j, op == OP_INC ? dADD : dSUB, arm, R(i->rm), a, 1); return 1; }
        if (op == OP_NEG) dpi_raw(j, dRSB, 0, 3, a, 0); else dpi_raw(j, op == OP_INC ? dADD : dSUB, 0, 3, a, 1);
        if (i->mem) mem(j, stop(sz), 3, &e);
        if (op == OP_NEG) {
            if (need & (CF | OF | AF)) { dpr(j, dORR, 0, 1, a, 3, 0, 0); put_carry(j, 1, sz, need); }
            put_res(j, 3, sz, need);
            if (arm) { u32 k = 32 - sz * 8; if (k) shi(j, LSL, 1, a, k); dpi_raw(j, dRSB, 1, 1, k ? 1 : a, 0); }
        } else {
            if (need & (OF | AF)) {
                movi(j, 2, 1);
                if (how == G_ADD) { dpr(j, dAND, 0, 1, a, 2, 0, 0); dpr(j, dORR, 0, LR, a, 2, 0, 0); dpr(j, dBIC, 0, LR, LR, 3, 0, 0); }
                else { dpr(j, dBIC, 0, 1, 2, a, 0, 0); dpr(j, dORN, 0, LR, 2, a, 0, 0); dpr(j, dAND, 0, LR, LR, 3, 0, 0); }
                dpr(j, dORR, 0, 1, 1, LR, 0, 0);           /* 进位向量 */
                dp(j, dAND, 0, 2, 1, IMM(8), 0);
                if (sz < 4) shi(j, LSL, 1, 1, 32 - sz * 8);
                dpr(j, dEOR, 0, 1, 1, 1, LSL, 1);          /* 最高位 = OF */
                ldc(j, LR, FC);
                dp(j, dAND, 0, LR, LR, IMM(0x80000000u), 0);
                dpr(j, dORR, 0, 2, 2, LR, 0, 0);
                dpr(j, dEOR, 0, 1, 1, LR, 0, 0);
                dp(j, dAND, 0, 1, 1, IMM(0x80000000u), 0);
                dpr(j, dORR, 0, 1, 2, 1, LSR, 1);
                stc(j, 1, FC);
            }
            put_res(j, 3, sz, need);
            if (arm) put_arm(j, how, a, IMM(1), 3, sz);
        }
        if (!i->mem) wrreg(j, i->rm, sz, 3);
        return 1;
    }
    case OP_NOT:
        if (i->mem) { e = addr(j, i); mem(j, ldop(sz), 0, &e); dpr(j, dORN, 0, 0, 15, 0, 0, 0); mem(j, stop(sz), 0, &e); }
        else if (sz == 4) dpr(j, dORN, 0, R(i->rm), 15, R(i->rm), 0, 0);
        else { rdreg(j, i->rm, sz, 0); dpr(j, dORN, 0, 0, 15, 0, 0, 0); wrreg(j, i->rm, sz, 0); }
        return 1;
    case OP_MOV:
        if (i->form == F_R_RM) {
            if (!i->mem) { if (sz == 4) movr(j, R(i->reg), R(i->rm)); else wrreg(j, i->reg, sz, rdreg(j, i->rm, sz, 0)); return 1; }
            e = addr(j, i);
            if (sz == 4) mem(j, oLDR, R(i->reg), &e); else { mem(j, ldop(sz), 0, &e); wrreg(j, i->reg, sz, 0); }
            return 1;
        }
        if (i->form == F_RM_I) {
            if (!i->mem && sz == 4) { movi(j, R(i->rm), i->imm); return 1; }
            movi(j, 0, i->imm & (sz == 4 ? 0xffffffffu : sz == 2 ? 0xffffu : 0xffu)); a = 0;
        } else if (sz == 4 || (sz == 2 && i->mem) || (sz == 1 && i->mem && i->reg < 4)) a = R(i->reg);
        else a = rdreg(j, i->reg, sz, 0);
        if (i->mem) { e = addr(j, i); mem(j, stop(sz), a, &e); } else wrreg(j, i->rm, sz, a);
        return 1;
    case OP_LEA: {
        struct insn x = *i;
        if (sz != 4) return 0;
        x.seg = 0;
        if (x.base == NOREG && x.index == NOREG) { movi(j, R(i->reg), x.disp); return 1; }
        if (x.base == NOREG) { shi(j, LSL, 3, R(x.index), x.scale); a = 3; if (!x.scale) a = R(x.index); }
        else if (x.index == NOREG) a = R(x.base);
        else if (!x.disp) { dpr(j, dADD, 0, R(i->reg), R(x.base), R(x.index), LSL, x.scale); return 1; }
        else { dpr(j, dADD, 0, 3, R(x.base), R(x.index), LSL, x.scale); a = 3; }
        if (x.disp) dp(j, dADD, 0, R(i->reg), a, IMM(x.disp), LR); else movr(j, R(i->reg), a);
        return 1;
    }
    case OP_MOVZX: case OP_MOVSX: {
        u32 from = i->opc & 1 ? 2 : 1, sx = op == OP_MOVSX;
        if (sz != 4) return 0;
        if (i->mem) { e = addr(j, i); mem(j, sx ? from == 1 ? oLDRSB : oLDRSH : ldop(from), R(i->reg), &e); return 1; }
        if (from == 1 && i->rm >= 4) { if (sx) sbfx(j, R(i->reg), R(i->rm - 4), 8, 8); else ubfx(j, R(i->reg), R(i->rm - 4), 8, 8); }
        else if (sx) sext_to(j, R(i->reg), R(i->rm), from); else zext_to(j, R(i->reg), R(i->rm), from);
        return 1;
    }
    case OP_CWDE: if (sz != 4) return 0; sext_to(j, R(EAX), R(EAX), 2); return 1;
    case OP_CDQ: if (sz != 4) return 0; shi(j, ASR, R(EDX), R(EAX), 31); return 1;
    case OP_BSWAP: if (sz != 4) return 0; h2(j, 0xfa90 | R(i->rm), 0xf080 | R(i->rm) << 8 | R(i->rm)); return 1;
    case OP_XCHG: if (i->mem) return atomic(j, i, need); if (sz != 4) return 0; movr(j, 0, R(i->reg)); movr(j, R(i->reg), R(i->rm)); movr(j, R(i->rm), 0); return 1;
    case OP_NOP: return 1;
    case OP_SSE: return sse(j, i, need);
    case OP_MOVNTI: if (sz != 4 || !i->mem) return 0; e = addr(j, i); mem(j, oSTR, R(i->reg), &e); return 1;
    case OP_PUSH:
        if (sz != 4) return 0;
        if (i->form == F_I) { movi(j, 0, i->imm); a = 0; }
        else if (i->mem) { e = addr(j, i); mem(j, oLDR, 0, &e); a = 0; }
        else if (i->rm == ESP) { movr(j, 0, R(ESP)); a = 0; }
        else a = R(i->rm);
        h2(j, 0xf840 | R(ESP), a << 12 | 0xd04);           /* str a,[esp,#-4]! */
        return 1;
    case OP_POP:
        if (sz != 4 || i->mem) return 0;
        if (i->rm == ESP) lsi(j, oLDR, R(ESP), R(ESP), 0);
        else h2(j, 0xf850 | R(ESP), R(i->rm) << 12 | 0xb04);       /* ldr r,[esp],#4 */
        return 1;
    case OP_LEAVE:
        if (sz != 4) return 0;
        lsi(j, oLDR, 0, R(EBP), 0); dpi_raw(j, dADD, 0, R(ESP), R(EBP), 4); movr(j, R(EBP), 0);
        return 1;
    case OP_SETCC: case OP_CMOV: {
        u32 cc;
        if (op == OP_SETCC && i->mem && i->seg) return 0;  /* 算地址会用 r3 */
        if (op == OP_CMOV) { if (sz != 4) return 0; if (i->mem) { e = addr(j, i); mem(j, oLDR, 0, &e); a = 0; } else a = R(i->rm); }
        cc = fused >= 0 ? (u32)fused : memcond(j, i->opc & 15);
        if (op == OP_CMOV) { if (a != R(i->reg)) { it(j, cc); movr(j, R(i->reg), a); } return 1; }
        movi(j, 0, 0);
        it(j, cc); h1(j, 0x2001);                          /* IT 里的 mov r0,#1，不动标志；新处理器只认 16 位的 */
        if (i->mem) { e = addr(j, i); mem(j, oSTRB, 0, &e); } else wrreg(j, i->rm, 1, 0);
        return 1;
    }
    case OP_IMUL2: case OP_IMUL3:
        if (sz != 4) return 0;
        if (i->mem) { e = addr(j, i); mem(j, oLDR, 0, &e); a = 0; } else a = R(i->rm);
        if (op == OP_IMUL3) { movi(j, 2, i->imm); r = 2; } else r = R(i->reg);
        if (!need) { h2(j, 0xfb00 | a, 0xf000 | R(i->reg) << 8 | r); return 1; }
        h2(j, 0xfb80 | a, 3 << 12 | 1 << 8 | r);           /* smull r3,r1 */
        goto mulflags;
    case OP_MUL: case OP_IMUL:
        if (sz != 4) return 0;
        if (i->mem) { e = addr(j, i); mem(j, oLDR, 0, &e); a = 0; } else a = R(i->rm);
        h2(j, (op == OP_MUL ? 0xfba0 : 0xfb80) | a, 3 << 12 | 1 << 8 | R(EAX));
        movr(j, R(EDX), 1);
    mulflags:
        if (need & (CF | OF | AF)) {
            if (op != OP_MUL) dpr(j, dEOR, 0, 1, 1, 3, ASR, 31);
            clz(j, 1, 1); shi(j, LSR, 1, 1, 5); dpi_raw(j, dEOR, 0, 1, 1, 1); shi(j, LSL, 1, 1, 31); stc(j, 1, FC);
        }
        put_res(j, 3, 4, need);
        movr(j, op == OP_MUL || op == OP_IMUL ? R(EAX) : R(i->reg), 3);
        return 1;
    case OP_SHL: case OP_SAL: case OP_SHR: case OP_SAR: case OP_ROL: case OP_ROR: {
        u32 n = i->imm & 31, type = op == OP_SHR ? LSR : op == OP_SAR ? ASR : op == OP_ROL || op == OP_ROR ? ROR : LSL, rot = type == ROR;
        if (sz != 4) return arm ? 0 : shift_small(j, i, need);
        if (i->form == F_RM_CL) {
            if (arm || (rot && need & (CF | OF))) return 0;
            if (rot) need = 0;
            if (i->mem) { e = addr(j, i); mem(j, oLDR, 0, &e); a = 0; } else a = R(i->rm);
            dp(j, dAND, 0, 2, R(ECX), IMM(31), 0);
            if (op == OP_ROL) dpi_raw(j, dRSB, 0, 2, 2, 32), dp(j, dAND, 0, 2, 2, IMM(31), 0);
            r = i->mem || need ? 3 : R(i->rm);
            h2(j, 0xfa00 | type << 5 | a, 0xf000 | r << 8 | 2);
            if (i->mem) mem(j, oSTR, r, &e);
            if (need) {                                    /* 次数为 0 时标志不变：整段跳过 */
                u16 *skip = j->p++;
                if (need & (CF | OF | AF)) {
                    dpi_raw(j, dSUB, 0, LR, 2, 1);
                    h2(j, 0xfa00 | type << 5 | a, 0xf000 | 1 << 8 | LR);
                    if (type != LSL) sbfx(j, 1, 1, 0, 1);
                    dp(j, dAND, 0, 1, 1, IMM(0xc0000000u), 0);
                    if (type == LSR) { dp(j, dAND, 0, LR, r, IMM(0x40000000u), 0); dpr(j, dEOR, 0, 1, 1, LR, 0, 0); }   /* 只有移 1 位时结果的第 30 位才可能是原来的最高位 */
                    stc(j, 1, FC);
                }
                put_res(j, r, 4, need);
                u32 d = (u32)(j->p - skip) - 2;            /* cbz r2：最多向前 63 个半字 */
                *skip = (u16)(0xb100 | (d & 0x20) << 4 | (d & 0x1f) << 3 | 2);
                if (!i->mem) movr(j, R(i->rm), r);
            }
            return 1;
        }
        if (rot && need & (CF | OF)) return 0;
        if (i->mem) { e = addr(j, i); mem(j, oLDR, 0, &e); a = 0; } else a = R(i->rm);
        if (!n) { if (i->mem) mem(j, oSTR, 0, &e); return 1; }
        if (op == OP_ROL) n = 32 - n;
        if (rot) need = 0;
        r = i->mem || need ? 3 : R(i->rm);
        shi(j, type, r, a, n);
        if (i->mem) mem(j, oSTR, r, &e);
        if (need & (CF | OF | AF)) {
            if (type == LSL) { if (n > 1) shi(j, LSL, 1, a, n - 1); else movr(j, 1, a); dp(j, dAND, 0, 1, 1, IMM(0xc0000000u), 0); }
            else {
                sbfx(j, 1, a, n - 1, 1); dp(j, dAND, 0, 1, 1, IMM(0xc0000000u), 0);
                if (n == 1 && type == LSR) { dp(j, dAND, 0, 2, a, IMM(0x80000000u), 0); dpr(j, dEOR, 0, 1, 1, 2, LSR, 1); }
            }
            stc(j, 1, FC);
        }
        put_res(j, r, 4, need);
        if (arm) cmpz(j, r);
        if (!i->mem) movr(j, R(i->rm), r);
        return 1;
    }
    case OP_SHLD: case OP_SHRD: {
        u32 n = i->imm & 31;
        if (sz == 4 && i->form == F_RM_CL && !need && !i->mem) {       /* 移 32 位得 0，正好对上 CL = 0 时不变 */
            const u32 l = op == OP_SHLD;
            dp(j, dAND, 0, 2, R(ECX), IMM(31), 0);
            h2(j, (l ? 0xfa00 : 0xfa20) | R(i->rm), 0xf000 | 3 << 8 | 2);
            dpi_raw(j, dRSB, 0, 2, 2, 32);
            h2(j, (l ? 0xfa20 : 0xfa00) | R(i->reg), 0xf000 | 1 << 8 | 2);
            dpr(j, dORR, 0, R(i->rm), 3, 1, 0, 0);
            return 1;
        }
        if (sz != 4 || i->form == F_RM_CL || need || !n) return 0;
        if (i->mem) { e = addr(j, i); mem(j, oLDR, 0, &e); a = 0; } else a = R(i->rm);
        shi(j, op == OP_SHLD ? LSL : LSR, 3, a, n);
        dpr(j, dORR, 0, 3, 3, R(i->reg), op == OP_SHLD ? LSR : LSL, 32 - n);
        if (i->mem) mem(j, oSTR, 3, &e); else movr(j, R(i->rm), 3);
        return 1;
    }
    case OP_BSF: case OP_BSR:
        if (sz != 4) return 0;
        if (i->mem) { e = addr(j, i); mem(j, oLDR, 0, &e); a = 0; } else a = R(i->rm);
        if (need & ZF) stc(j, a, FZ);
        if (op == OP_BSF) { h2(j, 0xfa90 | a, 0xf0a0 | 2 << 8 | a); clz(j, 2, 2); } else { clz(j, 2, a); dpi_raw(j, dEOR, 0, 2, 2, 31); }
        cmpz(j, a); it(j, cNE); movr(j, R(i->reg), 2);
        return 1;
    case OP_STOS: case OP_MOVS: case OP_LODS: return string1(j, i);
    case OP_BT: {
        u32 n = i->imm & 31;
        if (sz != 4 || (i->mem && i->form != F_RM_I)) return 0;        /* 位号在寄存器里时还会改地址 */
        if (i->mem) { e = addr(j, i); mem(j, oLDR, 0, &e); a = 0; } else a = R(i->rm);
        if (!(need & CF)) return 1;                        /* 只改 CF，保留 OF */
        if (i->form == F_RM_I) { if (n < 31) shi(j, LSL, 1, a, 31 - n); else movr(j, 1, a); }
        else { dp(j, dAND, 0, 2, R(i->reg), IMM(31), 0); h2(j, 0xfa20 | R(i->rm), 0xf100 | 2); shi(j, LSL, 1, 1, 31); }
        dp(j, dAND, 0, 1, 1, IMM(0x80000000u), 0);
        ldc(j, 2, FC);
        dpr(j, dEOR, 0, 3, 2, 2, LSL, 1);                  /* 最高位 = OF */
        dp(j, dAND, 0, 2, 2, IMM(8), 0);
        dpr(j, dEOR, 0, 3, 3, 1, 0, 0);
        dp(j, dAND, 0, 3, 3, IMM(0x80000000u), 0);
        dpr(j, dORR, 0, 2, 2, 1, 0, 0);
        dpr(j, dORR, 0, 2, 2, 3, LSR, 1);
        stc(j, 2, FC);
        return 1;
    }
    }
    return 0;
}

/* ---------------------------------------------------------------- 整块 */
static void interp1(struct j *j, const struct insn *i) {
    xflush(j);
    call_interp(j, i);
    j->valid = i->op == OP_SSE ? 0 : j->valid & 0xf0;      /* C 函数保留 q4-q7 */
}
/* 除法：商能用一条硬件指令算出来的情况就地做 */
static void divide(struct j *j, const struct insn *i) {
    u16 *f1, *f2, *f3 = 0;
    struct ea e;
    u32 sg = i->op == OP_IDIV;
    xflush(j);                                             /* 两条路要汇合到同样的状态 */
    j->valid &= 0xf0;
    if (i->mem) { e = addr(j, i); mem(j, oLDR, 0, &e); } else movr(j, 0, R(i->rm));
    if (sg) { dpr(j, dEOR, 1, 3, R(EDX), R(EAX), ASR, 31); f1 = j->p++; dpi_raw(j, dADD, 1, 3, 0, 1); f3 = j->p++; } else { cmpz(j, R(EDX)); f1 = j->p++; }
    cmpz(j, 0); f2 = j->p++;
    h2(j, (sg ? 0xfb90 : 0xfbb0) | R(EAX), 0xf0f0 | 2 << 8 | 0);
    h2(j, 0xfb00 | 2, R(EAX) << 12 | R(EDX) << 8 | 0x10 | 0);      /* mls edx, r2, r0, eax */
    movr(j, R(EAX), 2);
    u16 *over = j->p++;
    u16 *slow = j->p;
    *f1 = (u16)(0xd100 | ((slow - f1 - 2) & 0xff));        /* bne */
    *f2 = (u16)(0xd000 | ((slow - f2 - 2) & 0xff));        /* beq */
    if (f3) *f3 = (u16)(0xd000 | ((slow - f3 - 2) & 0xff));
    call_interp(j, i);
    *over = (u16)(0xe000 | ((j->p - over - 2) & 0x7ff));
}
static void indirect(struct j *j) {                        /* r0 = x86 地址 */
    dpr(j, dEOR, 0, 2, 0, 0, LSR, 10);
    ubfx(j, 2, 2, 0, 12);
    ldc(j, 1, JC);
    dpr(j, dADD, 0, 1, 1, 2, LSL, 3);
    h2(j, 0xe9d0 | 1, 2 << 12 | 3 << 8);                   /* ldrd r2,r3,[r1] */
    dpr(j, dSUB, 1, 15, 2, 0, 0, 0);
    it(j, cEQ); h1(j, 0x4700 | 3 << 3);
    stc(j, 0, EIP);
    dpi_raw(j, dORR, 0, 0, 15, 0);
    lsi(j, oLDR, PC, 13, 8);
}

u32 jit_compile(const struct insn *i, u32 n, u32 next, u8 *buf, u32 room, u16 *map, struct jcode *out) {
    struct j jj, *j = &jj;
    u8 need[64], arm[64];
    s8 fused[64];                                          /* 条件指令能不能直接接 ARM 条件码 */
    u16 *fix[2];
    u32 target[2], nslot = 0, live, k;
    if (n > 60 || room < 200 + n * 520) return 0;
    j->p = j->start = (u16 *)buf;
    j->valid = j->dirty = 0; j->nslow = 0; out->slow = 0;
    fuse(i, n, arm, fused);
    /* 从后往前算哪些标志要写进内存 */
    const struct insn *z = &i[n - 1];
    if (z->p66 && (z->op == OP_JCC || z->op == OP_JMP || z->op == OP_CALL)) live = ALL;
    else if (z->op == OP_JCC || z->op == OP_LOOP || z->op == OP_JECXZ) live = live_at(next, 2) | live_at(next + z->imm, 2);
    else if (z->op == OP_JMP || z->op == OP_CALL) live = live_at(next + z->imm, 2);
    else if (z->end) live = ALL;
    else live = live_at(next, 2);
    for (k = n; k--; ) {
        u32 u, d;
        effects(&i[k], &u, &d);
        if (fused[k] >= 0) u = 0;
        need[k] = (u8)(live & d);
        if (!d) need[k] = i[k].form == F_RM_CL ? (u8)live : 0;     /* 按 CL 移位：可能改标志 */
        live = (live & ~d) | u;
    }
    for (k = 0; k < n; k++) {
        const struct insn *x = &i[k];
        map[k] = (u16)((u8 *)j->p - buf);
        map[n + 1 + k] = j->fmask = j->dirty;
        if (x->end) xflush(j);                             /* 不动 ARM 条件码 */
        if (x->end || k == n - 1) {
            u32 plain = !x->p66 && !x->a16 && !x->lock;
            if (x->op == OP_JCC && plain) {
                u32 c = fused[k] >= 0 ? (u32)fused[k] : memcond(j, x->opc & 15);
                h1(j, 0xd000 | c << 8 | 1);                /* 跳过下一条 4 字节指令 */
                target[0] = next; target[1] = next + x->imm; nslot = 2;
                fix[0] = j->p; j->p += 2; fix[1] = j->p; j->p += 2;
                break;
            }
            if (x->op == OP_JECXZ && plain) { cmpz(j, R(ECX)); h1(j, 0xd000 | 1); target[0] = next; target[1] = next + x->imm; nslot = 2; fix[0] = j->p; j->p += 2; fix[1] = j->p; j->p += 2; break; }
            if (x->op == OP_LOOP && plain && x->opc == 0xe2) { dpi_raw(j, dSUB, 1, R(ECX), R(ECX), 1); h1(j, 0xd100 | 1); target[0] = next; target[1] = next + x->imm; nslot = 2; fix[0] = j->p; j->p += 2; fix[1] = j->p; j->p += 2; break; }
            if ((x->op == OP_JMP || x->op == OP_CALL) && plain) {
                if (x->op == OP_CALL) { movi(j, 0, next); h2(j, 0xf840 | R(ESP), 0 << 12 | 0xd04); }
                target[0] = next + x->imm; nslot = 1; fix[0] = j->p; j->p += 2;
                break;
            }
            if ((x->op == OP_JMPI || x->op == OP_CALLI) && plain) {
                if (x->mem) { struct ea e = addr(j, x); mem(j, oLDR, 0, &e); } else movr(j, 0, R(x->rm));
                if (x->op == OP_CALLI) { movi(j, 2, next); h2(j, 0xf840 | R(ESP), 2 << 12 | 0xd04); }
                indirect(j);
                break;
            }
            if (x->op == OP_RET && plain) {
                h2(j, 0xf850 | R(ESP), 0 << 12 | 0xb04);
                if (x->opc == 0xc2 && x->imm) dp(j, dADD, 0, R(ESP), R(ESP), IMM(x->imm), 1);
                indirect(j);
                break;
            }
            if (x->op == OP_HOSTCALL && g_jit_host && x->imm >= 256) { movi(j, 0, x->imm); movi(j, 3, g_jit_host); h1(j, 0x4700 | 3 << 3); break; }
            if (x->end) {                                  /* 其他会改 eip 的：解释执行后回到 C */
                call_interp(j, x);
                dpi_raw(j, dORR, 0, 0, 15, 0);
                lsi(j, oLDR, PC, 13, 8);
                break;
            }
        }
        if (g_jit_div && (x->op == OP_DIV || x->op == OP_IDIV) && x->sz == 4 && !x->lock && !x->a16) divide(j, x);
        else if (!emit(j, x, need[k], arm[k], fused[k])) { interp1(j, x); out->slow++; }
        map[n + 1 + k] = j->fmask;
        if (k == n - 1) { xflush(j); target[0] = next; nslot = 1; fix[0] = j->p; j->p += 2; }
    }
    map[n] = (u16)((u8 *)j->p - buf);
    /* 跳转槽和各自的出口 */
    if ((uptr)j->p & 2) h1(j, 0xbf00);
    struct jslot *s = (struct jslot *)j->p;
    j->p += nslot * sizeof(struct jslot) / 2;
    for (k = 0; k < nslot; k++) {
        u32 off = (u32)&s[k].host - (((u32)(uptr)fix[k] + 4) & ~3u);
        fix[k][0] = 0xf8df; fix[k][1] = (u16)(0xf000 | off);       /* ldr.w pc,[pc,#off] */
        s[k].stub = s[k].host = (u32)(uptr)j->p | 1;
        s[k].guest = target[k]; s[k].next = 0;
        out->slot[k] = &s[k];
        movw(j, 1, (u32)(uptr)&s[k] & 0xffff, 0); movw(j, 1, (u32)(uptr)&s[k] >> 16, 1);
        lsi(j, oLDR, PC, 13, 4);
    }
    for (; k < 2; k++) out->slot[k] = 0;
    slow_emit(j);
    out->entry = (u32)(uptr)buf | 1;
    out->size = (u32)((u8 *)j->p - buf);
    out->map = map;
    return (out->size + 7) & ~7u;
}

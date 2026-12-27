/* 处理器核心的对照测试。
 *
 * i386 版：随机生成一条指令和一整套初始状态，先在真实 CPU 上执行（用信号装入和取回全部寄存器），
 * 再用解释器执行，逐项比较；同时把每个用例的结果哈希写到文件。
 * ARM 版：用同样的种子生成同样的用例，和真实 CPU 的哈希比较。
 *
 *   diff gen  FILE 起始 个数      （只在 i386 上有）
 *   diff check FILE
 */
#include "cpu.h"
#include "hostfp.h"
#include "linux32.h"
#include "jit.h"

#define CODE 0x20000000u
#define DATA 0x21000000u
#define WIN  (DATA + 0x400)
#define WLEN 0x400u
#define STK  (WIN + 0x300)

struct state {
    u32 r[8], eip, fl, sig, mxcsr;
    u16 cw, sw;
    u8 empty[8];
    u32 pad;
    f80 st[8];
    xmm_t x[8];
    u8 mem[WLEN];
};
static struct state in, em;
#if defined(__i386__)
static struct state hw;
#endif
static struct insn I;
static u8 ibuf[16];
static u32 ilen;
static struct cpu C ALIGNED(16);

/* ---- 随机数 ---- */
static u64 rs;
static u32 rnd(void) { rs += 0x9e3779b97f4a7c15ull; u64 z = rs; z = (z ^ z >> 30) * 0xbf58476d1ce4e5b9ull; z = (z ^ z >> 27) * 0x94d049bb133111ebull; return (u32)(z ^ z >> 31); }
static u32 below(u32 n) { return (u32)((u64)rnd() * n >> 32); }
static int chance(u32 pct) { return below(100) < pct; }
static u32 rval(void) {
    static const u32 t[] = { 0, 1, 2, 3, 7, 8, 15, 16, 31, 32, 0x7f, 0x80, 0xff, 0x100, 0x7fff, 0x8000, 0xffff, 0x10000, 0x7fffffff, 0x80000000, 0x80000001, 0xffffffff, 0xfffffffe, 0xffffff80, 0xffff8000, 0x99, 0x9a, 0x0909 };
    u32 k = below(10);
    if (k < 4) return t[below(ARRAY_SIZE(t))];
    if (k < 5) return below(256);
    if (k < 6) return t[below(ARRAY_SIZE(t))] << 16 | t[below(ARRAY_SIZE(t))];
    return rnd();
}
static u32 rf32(void) {
    static const u32 t[] = { 0, 0x80000000, 0x3f800000, 0xbf800000, 0x7f800000, 0xff800000, 0x7fc00000, 0xffc00000, 0x7f800001, 0xff812345, 0x7fc12345, 1, 0x80000001, 0x007fffff, 0x00800000, 0x7f7fffff, 0xff7fffff, 0x4f000000, 0xcf000000, 0x4effffff, 0x3f000000, 0x40200000, 0x3fc00000, 0xc0200000 };
    u32 k = below(10);
    if (k < 3) return t[below(ARRAY_SIZE(t))];
    if (k < 8) return (rnd() & 0x807fffff) | (110 + below(36)) << 23;
    return rnd();
}
static u64 rf64(void) {
    static const u64 t[] = { 0, 1ull << 63, 0x3ff0000000000000ull, 0xbff0000000000000ull, 0x7ff0000000000000ull, 0xfff0000000000000ull, 0x7ff8000000000000ull, 0xfff8000000000000ull, 0x7ff0000000000001ull, 0xfff4000012345678ull, 0x7ff8123456789abcull, 1, 0x000fffffffffffffull, 0x0010000000000000ull, 0x7fefffffffffffffull, 0x41dfffffffc00000ull, 0x41e0000000000000ull, 0xc1e0000000000000ull, 0xc1e0000000200000ull, 0x3fe0000000000000ull, 0x4004000000000000ull, 0x3ff8000000000000ull, 0x36a0000000000000ull, 0x47efffffe0000000ull, 0x47effffff0000000ull };
    u32 k = below(10);
    u64 v = rnd() | (u64)rnd() << 32;
    if (k < 3) return t[below(ARRAY_SIZE(t))];
    if (k < 7) return (v & 0x800fffffffffffffull) | (u64)(1000 + below(48)) << 52;
    if (k < 8) return (v & 0x800fffffe0000000ull) | (u64)(1000 + below(48)) << 52;
    if (k < 9) return (v & 0x800fffffffffffffull) | (u64)(860 + below(330)) << 52;
    return v;
}
static f80 rf80(void) {
    f80 r = { 0, 0, { 0 } };
    u32 k = below(20), s = rnd() & 0x8000;
    u64 v = rnd() | (u64)rnd() << 32;
    if (k < 8) { u64 d = rf64(); u32 e = (u32)(d >> 52) & 0x7ff; if (e && e != 0x7ff) { r.m = 1ull << 63 | d << 11; r.se = (u16)((e - 1023 + 16383) | s); return r; } }
    if (k < 11) { u32 n = rval(); if (!n) return r; int z = __builtin_clz(n); r.m = (u64)n << (32 + z); r.se = (u16)((16383 + 31 - z) | s); return r; }
    if (k < 15) { r.m = v | 1ull << 63; r.se = (u16)((16383 - 40 + below(80)) | s); return r; }
    if (k == 15) { r.m = v | 1ull << 63; r.se = (u16)(below(0x7fff) | s); return r; }
    static const f80 t[] = { { 0, 0, { 0 } }, { 0, 0x8000, { 0 } }, { 1ull << 63, 0x7fff, { 0 } }, { 1ull << 63, 0xffff, { 0 } }, { 0xc000000000000000ull, 0xffff, { 0 } }, { 0xc000000000001234ull, 0x7fff, { 0 } }, { 0x8000000000000001ull, 0x7fff, { 0 } }, { 0x8123456789abcdefull, 0xffff, { 0 } }, { 1, 0, { 0 } }, { 0x7fffffffffffffffull, 0x8000, { 0 } }, { 1ull << 63, 1, { 0 } }, { 1ull << 63, 0, { 0 } }, { ~0ull, 0x7ffe, { 0 } }, { 1ull << 63, 16383, { 0 } }, { 1ull << 63, 16382, { 0 } }, { 0xc000000000000000ull, 16383, { 0 } }, { 0xffffffffffffffffull, 16382, { 0 } }, { 0x7fffffffffffffffull, 16383, { 0 } }, { 0, 0x7fff, { 0 } }, { 0x1000000000000000ull, 0x4000, { 0 } } };
    if (k < 19) return t[below(ARRAY_SIZE(t))];
    r.m = v; r.se = (u16)rnd();
    return r;
}

/* ---- 生成一条指令 ---- */
static u32 cls;                    /* 只测某一类时用：0 全部 1 整数 2 x87 3 SSE/MMX */
static int skip1(u32 b) {
    static const u8 t[] = { 0x07, 0x17, 0x1f, 0x62, 0x63, 0x8e, 0x9a, 0xc4, 0xc5, 0xca, 0xcb, 0xcc, 0xcd, 0xcf, 0xea, 0xf1, 0x0f, 0x26, 0x2e, 0x36, 0x3e, 0x64, 0x65, 0x66, 0x67, 0xf0, 0xf2, 0xf3, 0x06, 0x0e, 0x16, 0x1e, 0x8c };
    for (u32 k = 0; k < ARRAY_SIZE(t); k++) if (t[k] == b) return 1;
    return 0;
}
static int skip2(u32 b) {
    static const u8 t[] = { 0x00, 0x01, 0x02, 0x03, 0x05, 0x07, 0x0f, 0x31, 0x33, 0x34, 0x37, 0x3f, 0x38, 0x3a, 0xa0, 0xa1, 0xa2, 0xa8, 0xa9, 0x78, 0x79, 0xff, 0xb9, 0x0d, 0x04, 0x0a, 0x0c, 0x24, 0x25, 0x26, 0x27, 0x36, 0x39, 0x3b, 0x3c, 0x3d, 0x3e, 0x7a, 0x7b, 0xa6, 0xa7, 0x52, 0x53, 0x1a, 0x1b, 0x1e, 0xaa, 0x30, 0x32, 0x35, 0xb2, 0xb4, 0xb5, 0x08, 0x09, 0x06, 0x20, 0x21, 0x22, 0x23 };
    for (u32 k = 0; k < ARRAY_SIZE(t); k++) if (t[k] == b) return 1;
    return 0;
}
static void put(u32 b) { ibuf[ilen++] = (u8)b; }
static void put32(u32 v) { put(v); put(v >> 8); put(v >> 16); put(v >> 24); }

static int gen(void) {
    u32 b, map, k = below(100), mm = 0xff, force = 0;
    ilen = 0;
    memset(ibuf, 0xcc, sizeof ibuf);
    u32 kind = cls ? cls : k < 45 ? 1 : k < 70 ? 2 : 3;
    if (kind == 1) {
        map = chance(75) ? 0 : 1;
        do b = below(256); while (map ? skip2(b) || (b >= 0x10 && b <= 0x17) || (b >= 0x28 && b < 0x40) || (b >= 0x50 && b < 0x80) || b == 0xae || b == 0xc2 || (b >= 0xc4 && b <= 0xc6) || b >= 0xd0 : skip1(b) || (b >= 0xd8 && b < 0xe0));
    } else if (kind == 2) { map = 0; b = 0xd8 + below(8); if (chance(3)) b = 0x9b; }
    else {
        u32 q = below(10);
        map = q < 8 ? 1 : q == 8 ? 2 : 3;
        if (map == 1) { do b = below(256); while (skip2(b) || !((b >= 0x10 && b <= 0x17) || (b >= 0x28 && b < 0x30) || (b >= 0x50 && b < 0x80) || b == 0xae || b == 0xc2 || (b >= 0xc4 && b <= 0xc6) || (b >= 0xd0 && b < 0xff))); }
        else if (map == 2) { do b = below(0x42); while ((b > 0x0b && b < 0x10) || (b > 0x10 && b < 0x14) || b == 0x16 || (b > 0x17 && b < 0x1c) || b == 0x1f || b == 0x26 || b == 0x27 || (b > 0x2b && b < 0x30) || b == 0x36); if (chance(5)) b = 0xf0 + below(2); }
        else { static const u8 t[] = { 8, 9, 10, 11, 12, 13, 14, 15, 15, 15, 0x14, 0x15, 0x16, 0x17, 0x20, 0x21, 0x22, 0x40, 0x41, 0x42 }; b = t[below(sizeof t)]; }
    }
    if (chance(kind == 3 ? 55 : kind == 2 ? 3 : 25)) put(0x66);
    if (chance(kind == 3 ? 40 : 8)) put(chance(50) ? 0xf2 : 0xf3);
    if (kind == 1 && chance(4)) put(0xf0);
    if (chance(2)) put(0x3e);
    if (map) put(0x0f);
    if (map > 1) put(map == 2 ? 0x38 : 0x3a);
    put(b);
    /* 用解码器自己来判断需不需要 modrm：先随便填，再看长度 */
    u32 at = ilen;
    u32 mod = chance(kind == 2 ? 50 : 55) ? 3 : below(3), rm = below(8), reg = below(8);
    if (map == 1 && b == 0xae) { static const u8 g[] = { 2, 3, 2, 3, 0 }; if (mod == 3) { reg = 5 + below(3); put(0); ibuf[--ilen] = 0; } else reg = g[below(5)]; }
    if (map == 1 && b == 0xc7) { reg = 1; mod = below(3); }
    if (!map && b == 0xff) { static const u8 g[] = { 0, 1, 2, 4, 6 }; reg = g[below(5)]; }
    if (map == 1 && b >= 0x71 && b <= 0x73) { mod = 3; static const u8 g[] = { 2, 4, 6, 3, 7 }; reg = g[below(5)]; }
    mm = mod << 6 | reg << 3 | rm;
    ibuf[ilen++] = (u8)mm;
    if (mod != 3 && rm == 4) put(rnd());
    u32 dpos = ilen;
    if (mod == 0 && (rm == 5 || (rm == 4 && (ibuf[ilen - 1] & 7) == 5))) { put32(WIN + 0x100 + below(0x80)); force = 1; }
    else if (mod == 1) put(rnd()); else if (mod == 2) put32(chance(50) ? (u32)(s8)rnd() : rnd());
    (void)dpos; (void)force; (void)at;
    /* 立即数 */
    while (ilen < 15) { u32 v = rval(); put(v); if (ilen < 15) put(v >> 8); if (ilen < 15) put(v >> 16); if (ilen < 15) put(v >> 24); }
    if (!x86_decode(&I, ibuf, CODE + 0x100, 15)) return 0;
    if (I.op == OP_UD && kind == 1 && !chance(5)) return 0;
    if (I.len > 14) return 0;
    if (I.a16 || I.seg) return 0;
    ilen = I.len;
    /* 没有 modrm 但带绝对地址的（A0..A3） */
    if (!map && b >= 0xa0 && b <= 0xa3) { u32 v = WIN + 0x100 + below(0x80); memcpy(ibuf + ilen - 4, &v, 4); }
    /* 转移目标都落在填满 INT3 的区域 */
    if (I.op == OP_JCC || I.op == OP_JMP || I.op == OP_CALL || I.op == OP_LOOP || I.op == OP_JECXZ) {
        if (I.sz == 2 || I.p66) return 0;
        u32 rel8 = !I.map && ((I.opc >> 4) == 7 || I.opc == 0xeb || (I.opc >= 0xe0 && I.opc <= 0xe3));
        if (rel8) ibuf[ilen - 1] = (u8)below(100); else { u32 v = below(0x300); memcpy(ibuf + ilen - 4, &v, 4); }
    }
    if ((I.op == OP_JMPI || I.op == OP_CALLI || I.op == OP_RET) && I.p66) return 0;
    if (I.op == OP_ENTER) { ibuf[ilen - 3] &= 0x3f; ibuf[ilen - 2] = 0; if (chance(70)) ibuf[ilen - 1] &= 3; }
    memset(ibuf + ilen, 0xcc, 16 - ilen);
    x86_decode(&I, ibuf, CODE + 0x100, 15);
    return I.len == ilen;
}

/* 生成初始状态，让内存操作数落在窗口里 */
static int setup(void) {
    for (u32 k = 0; k < 8; k++) in.r[k] = rval();
    in.r[ESP] = STK + (chance(70) ? 0 : below(16));
    for (u32 k = 0; k < WLEN; k += 4) { u32 v = chance(50) ? rval() : chance(50) ? rf32() : rnd(); memcpy(in.mem + k, &v, 4); }
    for (u32 k = 0; k < 20; k++) { u32 o = 0x100 + below(32) * 8; if (chance(70)) { u64 d = rf64(); memcpy(in.mem + o, &d, 8); } else { f80 f = rf80(); memcpy(in.mem + o, &f, 10); } }
    in.fl = 0x202 | (rnd() & (FL_ARITH | FL_DF));
    if (I.op == OP_MOVS || I.op == OP_CMPS || I.op == OP_STOS || I.op == OP_LODS || I.op == OP_SCAS) {
        in.r[ESI] = WIN + 0x100 + below(0x80); in.r[EDI] = chance(30) ? in.r[ESI] + below(16) - 8 : WIN + 0x100 + below(0x80);
        if (I.rep) in.r[ECX] = below(24);
        if (I.op == OP_CMPS && chance(60)) memcpy(in.mem + in.r[EDI] - WIN, in.mem + in.r[ESI] - WIN, 32);
        if (I.op == OP_SCAS && chance(60)) memset(in.mem + in.r[EDI] - WIN - 16, (int)(in.r[EAX] & 0xff), 24);
    }
    if (I.op == OP_XLAT) in.r[EBX] = WIN + below(0x100);
    if (I.op == OP_LEAVE || I.op == OP_ENTER) in.r[EBP] = STK + 0x20 + below(0x40);
    if (I.op == OP_SSE && I.map == 1 && I.opc == 0xf7) in.r[EDI] = WIN + 0x100 + below(0x40);
    if (I.op == OP_LOOP || I.op == OP_JECXZ) in.r[ECX] = below(4);
    if (I.mem) {
        u32 t = WIN + 0x110 + below(0x80), want;
        if (chance(70)) t &= ~15u;
        if ((I.op == OP_BT || I.op == OP_BTS || I.op == OP_BTR || I.op == OP_BTC) && I.form == F_RM_R && (I.reg == I.base || I.reg == I.index)) return 0;
        if ((I.op == OP_BT || I.op == OP_BTS || I.op == OP_BTR || I.op == OP_BTC) && I.form == F_RM_R) in.r[I.reg] = below(0x400) - 0x200;
        /* SSE 的 16 字节内存操作数必须对齐，否则真实 CPU 会报错 */
        if (I.op == OP_SSE) t &= ~15u;
        if (I.op == OP_SSE && I.map == 1 && I.opc == 0xae && I.reg < 2) t = WIN;
        u32 fixed = I.disp;
        if (I.base == NOREG && I.index == NOREG) { want = I.disp; if (I.op == OP_SSE && (want & 15)) return 0; }
        else if (I.base != NOREG && I.index != NOREG && I.base != I.index) {
            if (I.base == ESP) {                          /* 栈指针不能乱动，改变址寄存器 */
                if (I.scale) return 0;
                in.r[I.index] = t - fixed - in.r[ESP];
            } else in.r[I.base] = t - fixed - (in.r[I.index] << I.scale);
        } else if (I.base != NOREG && I.index != NOREG) {
            u32 mul = 1 + (1u << I.scale), v = t - fixed;
            in.r[I.base] = v / mul;
            if (I.op == OP_SSE && v % mul) return 0;
        } else if (I.base != NOREG) {
            if (I.base == ESP) { if ((s32)fixed < -0x80 || (s32)fixed > 0x80) return 0; if (I.op == OP_SSE) { in.r[ESP] = STK - (fixed & 15); } }
            else in.r[I.base] = t - fixed;
        } else {
            in.r[I.index] = (t - fixed) >> I.scale;
            if (I.op == OP_SSE && ((t - fixed) & ((1u << I.scale) - 1))) return 0;
        }
        u32 ea = I.disp + (I.base != NOREG ? in.r[I.base] : 0) + (I.index != NOREG ? in.r[I.index] << I.scale : 0);
        if (I.op != OP_LEA && I.op != OP_NOP && (ea < WIN || ea >= WIN + WLEN - 0x40)) return 0;
        if (I.op == OP_JMPI || I.op == OP_CALLI) { u32 v = CODE + 0x200 + below(0x200); memcpy(in.mem + ea - WIN, &v, 4); }
        if (I.op == OP_SSE && I.map == 1 && I.opc == 0xae && I.reg == 2) { u32 v = 0x1f80 | (rnd() & 0x603f); if (chance(10)) v |= 0x10000; memcpy(in.mem + ea - WIN, &v, 4); }
        if (I.op == OP_CMPXCHG && chance(60)) { u32 v; memcpy(&v, in.mem + ea - WIN, 4); in.r[EAX] = v; }
        if (I.op == OP_CMPXCHG8B && chance(60)) { memcpy(&in.r[EAX], in.mem + ea - WIN, 4); memcpy(&in.r[EDX], in.mem + ea - WIN + 4, 4); }
        if (I.op == OP_CMPXCHG || I.op == OP_CMPXCHG8B) { u32 e2 = I.disp + (I.base != NOREG ? in.r[I.base] : 0) + (I.index != NOREG ? in.r[I.index] << I.scale : 0); if (e2 != ea) return 0; }
        if (I.op == OP_FPU && (I.opc & 7) == 1 && I.reg == 5) { u32 v = 0x7f | (rnd() & 0xf00); if (chance(20)) v = rnd() & 0xffff; memcpy(in.mem + ea - WIN, &v, 2); }
        if (I.op == OP_FPU && (I.opc & 7) == 7 && I.reg == 4) FOR_BCD: for (u32 k = 0; k < 9; k++) in.mem[ea - WIN + k] = (u8)(below(10) << 4 | below(10));
        if (0) goto FOR_BCD;
        if (I.op == OP_FPU && ((I.opc & 7) == 1 || (I.opc & 7) == 5) && I.reg == 4) { u16 v = (u16)(0x7f | (rnd() & 0xf00)); memcpy(in.mem + ea - WIN, &v, 2); v = rnd() & 0x7f7f; memcpy(in.mem + ea - WIN + 4, &v, 2); v = (u16)rnd(); memcpy(in.mem + ea - WIN + 8, &v, 2); }
    } else if (I.op == OP_JMPI || I.op == OP_CALLI) in.r[I.rm] = CODE + 0x200 + below(0x200);
    if (I.op == OP_RET) { u32 v = CODE + 0x200 + below(0x200); memcpy(in.mem + in.r[ESP] - WIN, &v, 4); }
    if (I.op == OP_JMPI || I.op == OP_CALLI) if (!I.mem && I.rm == ESP) return 0;
    if (I.op == OP_POPF) { u32 v; memcpy(&v, in.mem + in.r[ESP] - WIN, 4); v &= FL_ARITH | FL_DF | FL_ID; memcpy(in.mem + in.r[ESP] - WIN, &v, 4); }
    if ((I.op == OP_DIV || I.op == OP_IDIV) && chance(70)) { in.r[EDX] = chance(50) ? below(16) : -below(16); if (I.sz < 4) in.r[EAX] = rnd() & 0x3fff; }
    /* 浮点 */
    in.cw = (u16)(0x37f & ~0xc00) | (u16)(below(4) << 10);
    if (chance(40)) in.cw = (u16)((in.cw & ~0x300) | (chance(50) ? 0x200 : chance(50) ? 0 : 0x300));
    if (chance(8)) in.cw &= (u16)~(1u << below(6));
    u32 top = below(8);
    in.sw = (u16)(top << 11 | (rnd() & 0x4700) | (chance(20) ? rnd() & 0x3f : 0));
    if (in.sw & ~in.cw & 0x3f) in.sw = (u16)(chance(20) ? in.sw | 0x8080 : in.sw & ~0x3f);
    for (u32 k = 0; k < 8; k++) { in.st[k] = rf80(); in.empty[k] = chance(12); }
    if (I.op == OP_FPU && chance(85)) {                   /* 大多数时候栈是合理的：顶上两个有值，底下留空 */
        in.empty[top] = in.empty[(top + 1) & 7] = 0; in.empty[(top + 7) & 7] = 1;
        if (!I.mem) in.empty[(top + I.rm) & 7] = 0;
    }
    if (I.op == OP_FPU && !I.mem && I.opc == 0xd9 && I.modrm >= 0xf0) {   /* 超越函数的参数多给合理范围 */
        f80 *a = &in.st[top], *b = &in.st[(top + 1) & 7];
        if (chance(60)) { a->m |= 1ull << 63; a->se = (u16)((16383 - below(12) + (I.modrm == 0xf0 ? 0 : below(8))) | (a->se & 0x8000)); }
        /* F2XM1 只对 -1 到 1 有定义，超出时真机的结果和状态字都没有规律，不拿来比 */
        if (I.modrm == 0xf0 && (a->se & 0x7fff) >= 16383 && (a->se & 0x7fff) != 0x7fff) a->se = (u16)((16382 - below(12)) | (a->se & 0x8000));
        if (I.modrm == 0xf9 && chance(80)) { a->se = (u16)((16383 - 2 - below(12)) | (a->se & 0x8000)); }
        if (I.modrm == 0xf9 && (a->se & 0x7fff) >= 16381 && (a->se & 0x7fff) != 0x7fff) return 0;   /* 手册：定义域外结果未定义 */
        if (I.modrm == 0xf1 && chance(80)) a->se &= 0x7fff;
        if ((I.modrm == 0xf8 || I.modrm == 0xf5) && chance(70)) { b->m |= 1ull << 63; b->se = (u16)(((a->se & 0x7fff) - below(70)) & 0x7fff); }
        if (I.modrm == 0xfd && chance(70)) { b->m |= 1ull << 63; b->se = (u16)((16383 + below(16)) | (b->se & 0x8000)); }
    }
    for (u32 k = 0; k < 8; k++) {
        u32 q = below(4);
        for (u32 j = 0; j < 4; j++) in.x[k].d[j] = q == 0 ? rf32() : rval();
        if (q == 1) { in.x[k].q[0] = rf64(); in.x[k].q[1] = rf64(); }
        if (q == 2) { in.x[k].q[0] = below(80); in.x[k].q[1] = 0; }
    }
    in.mxcsr = 0x1f80 | (chance(40) ? below(4) << 13 : 0);
    in.eip = CODE + 0x100;
    return 1;
}

/* ---- 翻译成 ARM 代码执行（只在 ARM 上） ---- */
static __attribute__((unused)) u32 use_jit;
#if defined(__arm__)
static u8 *jbuf;
static u16 jmap[140];
static u32 jn, sse_count[4][3][256][2];                    /* SSE 指令：[前缀][表][操作码] 原生翻译 / 交给解释器 的次数 */
static const struct insn *ji;
static struct jcode jo;
static struct jcache jc[NJCACHE] ALIGNED(8);
int jit_may_peek(u32 pc) { (void)pc; return 1; }
int jit_peek(u32 pc, u8 buf[16]) { if (pc < CODE + 0x100 || pc + 16 > CODE + 0x1000) return 0; memcpy(buf, (const void *)pc, 16); return 1; }
static u32 run_jit(struct cpu *c, const struct insn *i, u32 n, u32 next) {
    if (!jbuf) {
        jbuf = (u8 *)sys_mmap(0, 65536, PROT_R | PROT_W | PROT_X, MAP_PRIVATE_ | MAP_ANON_);
        for (u32 k = 0; k < NJCACHE; k++) { jc[k].pc = 0xffffffff; jc[k].host = (u32)jit_miss | 1; }
    }
    c->jcache = (u32)jc; c->link = 0; ji = i; jn = n;
    jit_forget();
    u32 sz = jit_compile(i, n, next, jbuf, 65536, jmap, &jo);
    if (!sz) { print("翻译失败\n"); sys_exit(4); }
    if (n == 1 && i->op == OP_SSE) sse_count[i->rep == 0xf2 ? 3 : i->rep ? 2 : i->p66][i->map - 1][i->opc][jo.slow != 0]++;
    clear_cache(jbuf, jbuf + sz);
    return jit_enter(c, jo.entry);
}
/* 在翻译出来的代码里出错：按代码偏移找回是哪条指令。r：ARM 的 r0.. */
static void jit_spill(struct cpu *c, const u32 *r, u32 pc, const u32 *vfp) {
    u32 off = pc - (u32)jbuf, k = 0;
    if (!jbuf || off >= jo.size) return;
    while (off >= jmap[k + 1]) k++;
    memcpy(c->r, r + 4, 32);
    if (vfp[0] != 0x56465001) { print("信号现场里没有浮点寄存器\n"); sys_exit(5); }
    for (u32 n = 0; n < 8; n++) if (jmap[jn + 1 + k] >> n & 1) memcpy(&c->xmm[n], vfp + 2 + 4 * n, 16);
    jit_flags_back(c, ji, jn, k, r[16]);
    c->eip = ji[k].eip;
}
/* “中途写保护”：数据页先设成只读，翻译出来的代码第一次写就出错，跟写了翻译过的代码页一样；恢复现场后从那一条接着解释执行 */
static u32 smc_mode;
static volatile u32 smc_armed, smc_hits;
#endif

/* ---- 解释器执行 ---- */
static void *emu_jb[5];
static volatile u32 emu_active;
static void run_emu(void) {
    static volatile u32 ev;
    memcpy((void *)WIN, in.mem, WLEN);
    memset(&C, 0, sizeof C);
    memcpy(C.r, in.r, 32);
    C.eip = in.eip;
    x86_set_flags(&C, in.fl);
    C.fcw = in.cw; C.fsw = in.sw & 0x477f; C.top = in.sw >> 11 & 7;
    memcpy(C.st, in.st, sizeof C.st); memcpy(C.empty, in.empty, 8);
    memcpy(C.xmm, in.x, sizeof C.xmm);
    C.mxcsr = in.mxcsr;
    host_set_fpmode(C.mxcsr);
    emu_active = 1;
    if (!__builtin_setjmp(emu_jb)) {
#if defined(__arm__)
        if (use_jit) ev = run_jit(&C, &I, 1, CODE + 0x100 + I.len); else
#endif
        ev = x86_exec(&C, &I);
    } else ev = EV_FAULT;
    emu_active = 0;
    C.mxcsr |= host_get_fpflags();
    host_default_fpmode();
    memset(&em, 0, sizeof em);
    memcpy(em.r, C.r, 32);
    em.eip = C.eip; em.fl = x86_get_flags(&C); em.mxcsr = C.mxcsr;
    em.cw = C.fcw; em.sw = (u16)((C.fsw & 0x477f) | C.top << 11);
    if (C.fsw & ~C.fcw & 0x3f) em.sw |= 0x8080;
    memcpy(em.empty, C.empty, 8); memcpy(em.st, C.st, sizeof em.st); memcpy(em.x, C.xmm, sizeof em.x);
    memcpy(em.mem, (void *)WIN, WLEN);
    switch (ev) {                                         /* 换成 Linux 的陷阱号 */
    case EV_NONE: em.sig = 3; break;
    case EV_UD: em.sig = 6; break;
    case EV_PRIV: case EV_GP: em.sig = 13; break;
    case EV_DIV0: case EV_DIVOVF: em.sig = 0; break;
    case EV_INTO: em.sig = 4; break;
    case EV_FPU: em.sig = 16; break;
    case EV_SIMD: em.sig = 19; break;
    case EV_FAULT: em.sig = 14; break;
    default: em.sig = 100 + ev; break;
    }
}

/* ---- 归一化：抹掉手册规定未定义的部分 ---- */
static u32 undef_flags(void) {
    u32 n = I.form == F_RM_CL ? in.r[ECX] & 31 : I.imm & 31;
    switch (I.op) {
    case OP_AND: case OP_OR: case OP_XOR: case OP_TEST: return FL_AF;
    case OP_SHL: case OP_SAL: case OP_SHR: case OP_SAR: return !n ? 0 : FL_AF | (n > 1 ? FL_OF : 0) | (n >= I.sz * 8u ? FL_CF : 0);
    case OP_ROL: case OP_ROR: case OP_RCL: case OP_RCR: return n == 1 ? 0 : FL_OF;
    case OP_SHLD: case OP_SHRD: return !n ? 0 : FL_AF | (n > 1 ? FL_OF : 0) | (I.sz == 2 && n > 16 ? FL_ARITH : 0);
    case OP_MUL: case OP_IMUL: case OP_IMUL2: case OP_IMUL3: return FL_SF | FL_ZF | FL_AF | FL_PF;
    case OP_DIV: case OP_IDIV: return FL_ARITH;
    case OP_BSF: case OP_BSR: return FL_ARITH & ~FL_ZF;
    case OP_DAA: case OP_DAS: return FL_OF;
    case OP_AAA: case OP_AAS: return FL_OF | FL_SF | FL_ZF | FL_PF;
    case OP_AAM: case OP_AAD: return FL_OF | FL_AF | FL_CF;
    }
    return 0;
}
static u32 approx;                 /* 超越函数：允许末位误差 */
static int is_nanv(const f80 *a) { return (a->se & 0x7fff) == 0x7fff && a->m << 1; }
static void normalize(struct state *s) {
    s->fl &= ~(undef_flags() | FL_RF) & 0x3fffff;
    if (I.op == OP_SHLD || I.op == OP_SHRD) if (I.sz == 2 && (I.form == F_RM_CL ? in.r[ECX] & 31 : I.imm) > 16) { memset(s->r, 0, 32); memset(s->mem, 0, WLEN); }
    if (s->sig == 0 || s->sig == 6 || s->sig == 13 || s->sig == 14 || s->sig == 19) s->fl = 0;
    if (I.op == OP_PUSHF) s->mem[(in.r[ESP] - I.sz - WIN) + 2] = 0;    /* RF 等 */
    s->mxcsr &= 0xffff & ~2u;                             /* 非规格化操作数标志：ARM 不产生 */
    for (u32 k = 0; k < 8; k++) if (s->empty[k]) { s->st[k].m = 0; s->st[k].se = 0; }
    for (u32 k = 0; k < 8; k++) memset(s->st[k].pad, 0, 6);
    if (approx) s->sw &= (u16)~0x220;                     /* 不要求 C1 和精度标志一致 */
    if (I.op == OP_FPU && I.mem && ((I.opc & 7) == 1 || (I.opc & 7) == 5) && I.reg == 6) {   /* 环境里的指针、标签由另外的测试管 */
        u32 ea = I.disp + (I.base != NOREG ? in.r[I.base] : 0) + (I.index != NOREG ? in.r[I.index] << I.scale : 0) - WIN;
        if (I.p66) { memset(s->mem + ea + 6, 0, 8); return; }
        memset(s->mem + ea + 2, 0, 2); memset(s->mem + ea + 6, 0, 2); memset(s->mem + ea + 10, 0, 18);
    }
    if (I.op == OP_SSE && I.map == 1 && I.opc == 0xae && I.mem && I.reg == 0) {        /* FXSAVE：指针和保留区不比 */
        u32 ea = I.disp + (I.base != NOREG ? in.r[I.base] : 0) + (I.index != NOREG ? in.r[I.index] << I.scale : 0) - WIN;
        memset(s->mem + ea + 6, 0, 18); memset(s->mem + ea + 28, 0, 4);
        if (ea + 512 <= WLEN) memset(s->mem + ea + 288, 0, 224);
    }
}
static u64 fnv(const void *p, u32 n) { const u32 *b = p; u64 h = 0xcbf29ce484222325ull; for (u32 k = 0; k < n / 4; k++) h = (h ^ b[k]) * 0x100000001b3ull; return h ^ h >> 29; }
static u64 hash_state(struct state *s) { return fnv(s, sizeof *s); }

__attribute__((unused)) static int ulp_ok(const f80 *a, const f80 *b, u32 lim) {
    if (is_nanv(a) && is_nanv(b)) return a->se == b->se && a->m == b->m;
    if (a->se == b->se) { u64 d = a->m > b->m ? a->m - b->m : b->m - a->m; return d <= lim; }
    /* 跨 2 的幂 */
    if ((u16)(a->se + 1) == b->se && b->m == 1ull << 63) return ~a->m < lim;
    if ((u16)(b->se + 1) == a->se && a->m == 1ull << 63) return ~b->m < lim;
    return 0;
}

static int build(u64 seed) {
    rs = seed * 0x2545f4914f6cdd1dull + 12345;
    memset(&in, 0, sizeof in);
    do ; while (!gen() || !setup());
    approx = I.op == OP_FPU && !I.mem && I.opc == 0xd9 && (I.modrm == 0xf0 || I.modrm == 0xf1 || I.modrm == 0xf2 || I.modrm == 0xf3 || I.modrm == 0xf9 || I.modrm == 0xfb || I.modrm >= 0xfe);
    memcpy((void *)(CODE + 0x100), ibuf, 16);
    return 1;
}

/* ---- 信号 ---- */
struct sigaction32 { u32 handler, flags, restorer; u32 mask[2]; };
struct sigstack32 { u32 sp, flags, size; };
#if defined(__i386__)
struct fpreg { u16 m[4]; u16 se; } __attribute__((packed));
struct fpstate {
    u32 cw, sw, tag, ipoff, cssel, dataoff, datasel;
    struct fpreg st[8];
    u16 status, magic;
    u32 fxenv[6], mxcsr, res;
    u32 fxst[8][4];
    u32 xmm[8][4];
};
struct sigctx { u16 gs, x1, fs, x2, es, x3, ds, x4; u32 edi, esi, ebp, esp, ebx, edx, ecx, eax, trapno, err, eip; u16 cs, x5; u32 eflags, espsig; u16 ss, x6; struct fpstate *fp; u32 oldmask, cr2; };
struct uctx { u32 flags, link; struct sigstack32 stack; struct sigctx mc; };
static volatile u32 mode;
static struct sigctx saved;
static struct fpstate savedfp;

static void load_state(struct uctx *u) {
    struct sigctx *m = &u->mc;
    struct fpstate *f = m->fp;
    m->eax = in.r[0]; m->ecx = in.r[1]; m->edx = in.r[2]; m->ebx = in.r[3]; m->esp = in.r[4]; m->ebp = in.r[5]; m->esi = in.r[6]; m->edi = in.r[7];
    m->eip = in.eip; m->eflags = in.fl;
    f->cw = 0xffff0000u | in.cw; f->sw = 0xffff0000u | in.sw; f->status = in.sw;
    u32 tag = 0, top = in.sw >> 11 & 7;
    for (u32 k = 0; k < 8; k++) tag |= (in.empty[k] ? 3u : 0u) << (2 * k);
    f->tag = 0xffff0000u | tag;
    for (u32 k = 0; k < 8; k++) { memcpy(f->st[k].m, &in.st[(top + k) & 7].m, 8); f->st[k].se = in.st[(top + k) & 7].se; memcpy(f->fxst[k], &in.st[(top + k) & 7], 16); }
    f->mxcsr = in.mxcsr;
    memcpy(f->xmm, in.x, 128);
}
static void save_state(struct uctx *u) {
    struct sigctx *m = &u->mc;
    struct fpstate *f = m->fp;
    memset(&hw, 0, sizeof hw);
    hw.r[0] = m->eax; hw.r[1] = m->ecx; hw.r[2] = m->edx; hw.r[3] = m->ebx; hw.r[4] = m->esp; hw.r[5] = m->ebp; hw.r[6] = m->esi; hw.r[7] = m->edi;
    hw.eip = m->eip; hw.fl = m->eflags; hw.sig = m->trapno;
    if (hw.sig == 3) hw.eip--;                            /* 停在 INT3 上 */
    hw.cw = (u16)f->cw; hw.sw = (u16)f->sw; hw.mxcsr = f->mxcsr;
    u32 top = hw.sw >> 11 & 7;
    for (u32 k = 0; k < 8; k++) { u32 p = (top + k) & 7; memcpy(&hw.st[p].m, f->st[k].m, 8); hw.st[p].se = f->st[k].se; hw.empty[p] = (f->tag >> (2 * p) & 3) == 3; }
    memcpy(hw.x, f->xmm, 128);
    memcpy(hw.mem, (void *)WIN, WLEN);
}
static void handler(int sig, void *info, struct uctx *u) {
    (void)info;
    if (emu_active) { emu_active = 0; __builtin_longjmp(emu_jb, 1); }
    if (mode == 1) { saved = u->mc; memcpy(&savedfp, u->mc.fp, sizeof savedfp); load_state(u); mode = 2; return; }
    if (mode == 2) { save_state(u); struct fpstate *f = u->mc.fp; u->mc = saved; u->mc.fp = f; memcpy(f, &savedfp, sizeof savedfp); mode = 0; return; }
    print("意外信号 %d eip=%x cr2=%x\n", sig, u->mc.eip, u->mc.cr2);
    sys_exit(3);
}
__asm__(".globl restore_rt\nrestore_rt: mov $173, %eax\n int $0x80\n");
extern void restore_rt(void);
static void run_hw(void) {
    memcpy((void *)WIN, in.mem, WLEN);
    mode = 1;
    __asm__ volatile("push $0x202; popf; int3" ::: "memory", "cc", "eax", "ecx", "edx");   /* 先清掉上一例留下的 ID、AC */
    if (mode) { print("状态机错误 %d\n", mode); sys_exit(3); }
}
static void dump_diff(u64 seed, const struct state *h, const struct state *e) {
    print("种子 %ld  op=%d map=%d opc=%02x modrm=%02x sz=%d 字节:", seed, I.op, I.map, I.opc, I.modrm, I.sz);
    for (u32 k = 0; k < ilen; k++) print(" %02x", ibuf[k]);
    print("\n");
    if (I.op == OP_FPU) for (u32 k = 0; k < 2; k++) { u32 q = ((in.sw >> 11) + k) & 7; print("   st%d = %04x:%016lx(%d)\n", k, in.st[q].se, in.st[q].m, in.empty[q]); }
    static const char *const rn[8] = { "eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi" };
    if (h->sig != e->sig) print("   陷阱 真机 %d 解释器 %d\n", h->sig, e->sig);
    if (h->eip != e->eip) print("   eip 真机 %x 解释器 %x\n", h->eip, e->eip);
    for (u32 k = 0; k < 8; k++) if (h->r[k] != e->r[k]) print("   %s 初值 %x 真机 %x 解释器 %x\n", rn[k], in.r[k], h->r[k], e->r[k]);
    if (h->fl != e->fl) print("   标志 初值 %x 真机 %x 解释器 %x 差 %x\n", in.fl, h->fl, e->fl, h->fl ^ e->fl);
    if (h->cw != e->cw || h->sw != e->sw) print("   cw/sw 初值 %x/%x 真机 %x/%x 解释器 %x/%x\n", in.cw, in.sw, h->cw, h->sw, e->cw, e->sw);
    if (h->mxcsr != e->mxcsr) print("   mxcsr 初值 %x 真机 %x 解释器 %x\n", in.mxcsr, h->mxcsr, e->mxcsr);
    for (u32 k = 0; k < 8; k++) if (h->empty[k] != e->empty[k] || h->st[k].m != e->st[k].m || h->st[k].se != e->st[k].se)
        print("   R%d 初值 %04x:%016lx(%d) 真机 %04x:%016lx(%d) 解释器 %04x:%016lx(%d)\n", k, in.st[k].se, in.st[k].m, in.empty[k], h->st[k].se, h->st[k].m, h->empty[k], e->st[k].se, e->st[k].m, e->empty[k]);
    for (u32 k = 0; k < 8; k++) if (memcmp(&h->x[k], &e->x[k], 16)) print("   xmm%d 初值 %016lx%016lx 真机 %016lx%016lx 解释器 %016lx%016lx\n", k, in.x[k].q[1], in.x[k].q[0], h->x[k].q[1], h->x[k].q[0], e->x[k].q[1], e->x[k].q[0]);
    if (memcmp(h->mem, e->mem, WLEN)) for (u32 k = 0, n = 0; k < WLEN && n < 5; k += 4) { u32 a, b, i0; memcpy(&a, h->mem + k, 4); memcpy(&b, e->mem + k, 4); memcpy(&i0, in.mem + k, 4); if (a != b) { print("   内存+%x 初值 %x 真机 %x 解释器 %x\n", k, i0, a, b); n++; } }
}
#else
/* ARM：只要能从解释器的内存错误里跳出来 */
static void handler(int sig, void *info, u32 *u) {
    (void)info;
    if (emu_active) {
        if (use_jit) jit_spill(&C, u + 8, u[8 + 15], u + 58);       /* ucontext：5 个字的头，3 个字，然后 r0-r15、cpsr；出错地址在 info 里 */
        if (smc_armed) { sys_mprotect(DATA, 0x1000, PROT_R | PROT_W); smc_armed = ((u32 *)info)[3] - DATA < 0x1000 ? 2 : 0; }
        emu_active = 0; __builtin_longjmp(emu_jb, 1);
    }
    print("意外信号 %d\n", sig);
    sys_exit(3);
}
#endif

#if defined(__arm__)
/* ---- 多条指令：同一段代码，先整块翻译后执行，再逐条解释执行，结果必须完全一样 ---- */
static u8 *cp;
static void b1(u32 v) { *cp++ = (u8)v; }
static void imm(u32 v, u32 n) { while (n--) { b1(v); v >>= 8; } }
static void rm_op(u32 reg, u32 mem) {                      /* 写 modrm */
    static const u8 ptr[3] = { ESI, EDI, EBP };
    if (!mem) { b1(0xc0 | reg << 3 | below(4)); return; }
    if (chance(6)) { b1(0x04 | reg << 3); b1(below(4) << 3 | ESI); return; }        /* 变址用的是随机数：多半会出错 */
    if (chance(8)) { b1(0x05 | reg << 3); imm(WIN + 0x100 + below(0x80), 4); return; }
    if (chance(8)) { b1(0x44 | reg << 3); b1(0x24); b1(below(32) * 4); return; }
    b1(0x40 | reg << 3 | ptr[below(3)]); b1(below(0x40));
}
/* 一条 SSE 指令 */
static u32 sse_mode, want_cc;
static void one_sse(void) {
    static const u8 np[] = { 0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x28, 0x29, 0x2b, 0x2e, 0x2f, 0x50, 0x51, 0x52, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x58, 0x59, 0x59, 0x5a, 0x5b, 0x5c, 0x5d, 0x5e, 0x5f, 0xc2, 0xc6, 0xc6, 0xc6 };
    static const u8 f3[] = { 0x10, 0x10, 0x11, 0x11, 0x12, 0x16, 0x2a, 0x2c, 0x2d, 0x51, 0x53, 0x58, 0x59, 0x5a, 0x5b, 0x5c, 0x5d, 0x5e, 0x5f, 0x6f, 0x70, 0x7e, 0x7f, 0xc2, 0xe6 };
    static const u8 f2[] = { 0x10, 0x10, 0x11, 0x11, 0x12, 0x2a, 0x2c, 0x2d, 0x51, 0x58, 0x59, 0x5a, 0x5c, 0x5d, 0x5e, 0x5f, 0x70, 0x7c, 0xc2, 0xe6, 0xf0 };
    static const u8 v38[] = { 0x00, 0x00, 0x01, 0x02, 0x04, 0x08, 0x0b, 0x1c, 0x1d, 0x1e };
    u32 k = below(100), o, m = chance(35), reg = below(8), gd = 0, has_imm = 0, x38 = 0;
    if (want_cc && chance(60)) { want_cc = 0; b1(0x0f); if (chance(50)) { b1(0x90 | below(16)); rm_op(0, chance(30)); } else { b1(0x40 | below(16)); rm_op(below(4), 0); } return; }
    want_cc = 0;
    if (k < 25) o = np[below(sizeof np)];
    else if (k < 70) {
        b1(0x66);
        if (chance(8)) { b1(0x0f); if (chance(70)) { b1(0x38); o = v38[below(sizeof v38)]; } else { b1(0x3a); o = 0x0f; has_imm = 1; } x38 = 1; }
        else do o = below(256); while (!((o >= 0x10 && o <= 0x17) || o == 0x28 || o == 0x29 || o == 0x2e || o == 0x2f || o == 0x50 || o == 0x51 || (o >= 0x54 && o <= 0x76) || o == 0x7e || o == 0x7f || o == 0xc2 || (o >= 0xc4 && o <= 0xc6) || (o >= 0xd1 && o != 0xf0 && o != 0xf7 && o != 0xff)));
        if (!x38) { if ((o == 0x12 || o == 0x13 || o == 0x16 || o == 0x17 || o == 0xe7)) m = 1; if (o == 0xc5 || o == 0xd7) m = 0; if (o >= 0x71 && o <= 0x73) { static const u8 g[] = { 2, 4, 6, 3, 7 }; m = 0; reg = g[below(o == 0x73 ? 5 : 3)]; if (o == 0x73 && reg == 4) reg = 2; has_imm = 1; } if (o == 0x70 || (o >= 0xc4 && o <= 0xc6)) has_imm = 1; }
    } else if (k < 87) { b1(0xf3); o = f3[below(sizeof f3)]; }
    else { b1(0xf2); o = f2[below(sizeof f2)]; if (o == 0xf0) m = 1; }
    if (!x38) {
        b1(0x0f);
        if (o == 0x13 || o == 0x17 || o == 0x2b) m = 1;
        if (o == 0x50) m = 0;
        if (o == 0xc2 || o == 0xc6 || o == 0x70) has_imm = 1;
        if (o == 0x2e || o == 0x2f) want_cc = 1;
        if (o == 0x50 || o == 0xc5 || o == 0xd7 || ((o == 0x2c || o == 0x2d) && k >= 70)) reg = below(4);        /* 写通用寄存器 */
        gd = o == 0x7e && k < 70;
    }
    b1(o);
    if (m) rm_op(reg, 1); else b1(0xc0 | reg << 3 | below(gd ? 4 : 8));
    if (has_imm) b1(chance(o >= 0x71 && o <= 0x73 ? 90 : 0) ? below(o == 0x71 ? 18 : o == 0x72 ? 34 : reg & 1 ? 18 : 66) : rnd());
}
/* 带锁的指令。比较交换一半时候先把那处内存读进 eax，让比较能相等（分成两条，第二条留到下次） */
static u8 later[16];
static u32 nlater;
static void one_lock(void) {
    static const u8 grp[] = { 0, 1, 4, 5, 6 };
    u32 k = below(100), w16 = chance(10);
    if (k < 35) {
        u8 *at = cp;
        if (chance(50)) {
            u32 r = below(4);
            b1(0x8b); rm_op(0, 1);
            later[0] = 0xf0; later[1] = 0x0f; later[2] = 0xb1;
            nlater = 3;
            for (u8 *q = at + 1; q < cp; q++) later[nlater++] = *q;
            later[3] = (u8)(later[3] | r << 3);
            return;
        }
        b1(0xf0); if (w16) b1(0x66); b1(0x0f); b1(0xb1); rm_op(below(4), 1);
        return;
    }
    if (k < 45) { if (w16) b1(0x66); b1(0x87); rm_op(below(4), 1); return; }
    b1(0xf0); if (w16) b1(0x66);
    if (k < 60) { b1(0x0f); b1(0xc1); rm_op(below(4), 1); }
    else if (k < 70) { b1(0xff); rm_op(below(2), 1); }
    else if (k < 80) { b1(grp[below(5)] << 3 | 1); rm_op(below(4), 1); }
    else if (k < 92) { b1(0x83); rm_op(grp[below(5)], 1); b1(rval()); }
    else { b1(0x81); rm_op(grp[below(5)], 1); imm(rval(), w16 ? 2 : 4); }
}
static void one(void) {
    if (nlater) { for (u32 q = 0; q < nlater; q++) b1(later[q]); nlater = 0; return; }
    if (sse_mode && chance(75)) { one_sse(); return; }
    if (chance(7)) { one_lock(); return; }
    if (chance(5)) {                                       /* 单条串操作，偶尔改方向；按 CL 移的双精度移位 */
        static const u8 t[] = { 0xa4, 0xa5, 0xa5, 0xaa, 0xab, 0xab, 0xac, 0xad };
        u32 q = below(100);
        if (q < 6) b1(0xfd); else if (q < 10) b1(0xfc);
        else if (q < 25) { b1(0x0f); b1(chance(50) ? 0xa5 : 0xad); rm_op(below(4), chance(20)); }
        else if (q < 40) { b1(0x0f); b1(0xba); rm_op(4, 1); b1(rnd()); }
        else { if (chance(15)) b1(0x66); b1(t[below(8)]); }
        return;
    }
    u32 sz = below(10), w = 1, k = below(100), m = chance(30), n;
    if (sz < 2) w = 0;
#define P66 do { if (sz == 2) b1(0x66); } while (0)
    n = sz == 2 ? 2 : 4;
    if (k < 16) { P66; b1(below(8) << 3 | (chance(50) ? 2 : 0) | w); rm_op(below(w ? 4 : 8), m); }
    else if (k < 28) { P66; u32 s8f = w && chance(60); b1(s8f ? 0x83 : 0x80 | w); rm_op(below(8), m); if (s8f || !w) b1(rval()); else imm(rval(), n); }
    else if (k < 34) { P66; b1(0x84 | w); rm_op(below(w ? 4 : 8), m); }
    else if (k < 40) { P66; b1((chance(50) ? 0x40 : 0x48) | below(4)); }
    else if (k < 42) { P66; b1(0xfe | w); rm_op(below(2), m); }
    else if (k < 45) { P66; b1(0xf6 | w); rm_op(2 + below(2), m); }
    else if (k < 53) { P66; u32 f = below(3), op = below(8); if (op == 2 || op == 3) op = 4; b1((f == 0 ? 0xc0 : f == 1 ? 0xd0 : 0xd2) | w); rm_op(op, m); if (!f) b1(chance(80) ? below(32) : rnd()); }
    else if (k < 56) { if (chance(50)) { b1(0xf7); rm_op(4 + below(2), m); } else if (chance(50)) { b1(0x0f); b1(0xaf); rm_op(below(4), m); } else { b1(0x6b); rm_op(below(4), m); b1(rval()); } }
    else if (k < 62) { b1(0x0f); b1(0x90 | below(16)); rm_op(0, m); }
    else if (k < 68) { P66; b1(0x0f); b1(0x40 | below(16)); rm_op(below(4), m); }
    else if (k < 72) { P66; b1(0x0f); b1((chance(50) ? 0xb6 : 0xbe) | below(2)); rm_op(below(4), m); }
    else if (k < 82) { P66; if (chance(70)) { b1((chance(50) ? 0x88 : 0x8a) | w); rm_op(below(w ? 4 : 8), m); } else { b1(0xc6 | w); rm_op(0, m); imm(rval(), w ? n : 1); } }
    else if (k < 84) { b1(0x8d); u32 r = below(4); if (chance(50)) { b1(0x84 | r << 3); b1(below(4) << 6 | below(4) << 3 | below(4)); imm(chance(50) ? rval() : (u32)(s8)rnd(), 4); } else { b1(0x44 | r << 3); b1(below(4) << 6 | below(4) << 3 | below(8)); b1(rnd()); } }
    else if (k < 88) { if (chance(60)) b1(0x50 | below(8)); else if (chance(50)) { b1(0x6a); b1(rnd()); } else { b1(0xff); rm_op(6, 1); } }
    else if (k < 90) b1(0x58 | below(4));
    else if (k < 91) b1(chance(50) ? 0x98 : 0x99);
    else if (k < 92) { b1(0x0f); b1(chance(50) ? 0xa4 : 0xac); rm_op(below(4), m); b1(below(34)); }
    else if (k < 93) { b1(0x0f); b1(0xc8 | below(4)); }
    else if (k < 94) { b1(0x0f); b1(0xbc | below(2)); rm_op(below(4), m); }
    else if (k < 96) { b1(0x0f); if (chance(50)) { b1(0xa3); rm_op(below(4), 0); } else { b1(0xba); rm_op(4 + below(4), m); b1(rnd()); } }
    else if (k < 97) b1(0x90 | below(4));
    else if (k < 98) { static const u8 t[] = { 0xf5, 0xf8, 0xf9, 0x9e, 0x9f, 0xd6, 0x27, 0x9c }; b1(t[below(8)]); }
    else if (k < 99) { b1(0x64); b1(0x8b); b1(0x05 | below(4) << 3); imm(below(0x40), 4); }
    else { b1(0xf7); rm_op(6 + below(2), m); }
}
/* 比较或运算、一两次写内存、再按结果跳转：编译器常这样排，写内存那条正好可能碰到写保护 */
static void one_smc(struct insn *q, u32 *n) {
    u32 k = 2 + below(3);
    for (u32 m = 0; m < k; m++) {
        u8 *at = cp;
        if (!m) {
            u32 t = below(6);
            if (t == 0) { b1(0x39 | below(2) << 1); rm_op(below(4), 0); } else if (t == 1) { b1(0x83); rm_op(below(8) & 5 ? 7 : 0, 0); b1(rval()); }
            else if (t == 2) { b1(0x85); rm_op(below(4), 0); } else if (t == 3) b1((chance(50) ? 0x40 : 0x48) | below(4));
            else if (t == 4) { b1(0xc1); rm_op(4 + below(2), 0); b1(1 + below(31)); }
            else { if (chance(50)) b1(0x66); b1(0x0f); b1(0x2e | below(2)); b1(0xc0 | below(64)); }
        } else if (chance(20)) { b1(0x0f); b1(0x90 | below(16)); rm_op(0, 1); }
        else if (chance(30)) b1(0x50 | below(4));
        else if (chance(20)) { b1(0xc7); rm_op(0, 1); imm(rval(), 4); }
        else { b1(0x88 | below(2)); rm_op(below(4), 1); }
        x86_decode(&q[(*n)++], at, (u32)at, 15);
    }
}
enum { SA = CODE + 0x100, SB = CODE + 0x600 };
static u32 wild;                                           /* 访问到了测试区以外的内存：结果不可比 */
static void check_ea(const struct insn *x) { if (x->mem && x->op != OP_LEA && x->op != OP_NOP) { u32 a = x86_ea(&C, x); if (a < DATA || a > DATA + 0xff0) wild = 1; } }
static u32 follow(u32 ev) {                                /* 从当前位置解释到 INT3 */
    struct insn x;
    for (u32 k = 0; !ev && k < 200; k++) { x86_decode(&x, (const u8 *)C.eip, C.eip, 15); if (x.op == OP_INT3) return 0; check_ea(&x); ev = x86_exec(&C, &x); }
    return ev;
}
static struct insn sq[64];
static u32 seq_run(u32 jit, u32 n, u32 next, struct state *o) {
    static volatile u32 ev;
    memset((void *)DATA, 0, 0x1000);
    memcpy((void *)WIN, in.mem, WLEN);
    memset(&C, 0, sizeof C);
    memcpy(C.r, in.r, 32);
    C.eip = SA; C.fcw = 0x37f; C.mxcsr = in.mxcsr; C.fsbase = WIN + 0x40;
    memcpy(C.xmm, in.x, sizeof C.xmm);
    host_set_fpmode(C.mxcsr);
    x86_set_flags(&C, in.fl);
    smc_armed = jit && smc_mode;
    if (smc_armed) sys_mprotect(DATA, 0x1000, PROT_R);
    use_jit = jit;
    u32 again = (u32)__builtin_setjmp(emu_jb);
    emu_active = 1;
    if (again && smc_armed == 2) {                         /* 写保护解除了，从那一条接着做 */
        smc_armed = 0; use_jit = 0; smc_hits++;
        ev = follow(0);
    } else if (!again) {
        if (jit) ev = run_jit(&C, sq, n, next); else { ev = 0; for (u32 k = 0; k < n && !ev; k++) { check_ea(&sq[k]); ev = x86_exec(&C, &sq[k]); } }
        use_jit = 0;
        ev = follow(ev);
    } else ev = EV_FAULT;
    emu_active = 0;
    if (smc_armed) { smc_armed = 0; sys_mprotect(DATA, 0x1000, PROT_R | PROT_W); }
    C.mxcsr |= host_get_fpflags();
    host_default_fpmode();
    memset(o, 0, sizeof *o);
    memcpy(o->x, C.xmm, sizeof o->x); o->mxcsr = C.mxcsr & ~2u;
    memcpy(o->r, C.r, 32);
    o->eip = C.eip; o->sig = ev; o->fl = ev ? 0 : x86_get_flags(&C);
    memcpy(o->mem, (void *)WIN, WLEN);
    o->st[0].m = fnv((void *)DATA, 0x1000);
    return ev;
}
static int seq(u32 first, u32 count) {
    static struct state a, b;
    u32 bad = 0, t0 = now_us(), faults = 0, skipped = 0;
    for (u32 q = 0; q < count; q++) {
        rs = (u64)(first + q) * 0x2545f4914f6cdd1dull + 777;
        memset(&in, 0, sizeof in);
        for (u32 k = 0; k < 4; k++) in.r[k] = rval();
        if (chance(30)) in.r[rnd() & 3] = below(0x40);
        in.r[ESP] = STK; in.r[EBP] = WIN + 0x200 + below(64); in.r[ESI] = WIN + 0x100 + below(64); in.r[EDI] = WIN + 0x180 + below(64);
        for (u32 k = 0; k < WLEN; k += 4) { u32 v = rval(); memcpy(in.mem + k, &v, 4); }
        in.fl = 0x202 | (rnd() & FL_ARITH);
        in.mxcsr = 0x1f80; want_cc = 0;
        if (sse_mode) {
            if (chance(30)) in.mxcsr |= below(4) << 13;
            for (u32 k = 0; k < 8; k++) {
                u32 t = below(4);
                for (u32 m = 0; m < 4; m++) in.x[k].d[m] = t == 0 ? rf32() : t == 1 ? 0x3f800000 + (rnd() >> 6) : rval();
                if (t == 2) { in.x[k].q[0] = rf64(); in.x[k].q[1] = rf64(); }
            }
            for (u32 k = 0x100; k < 0x280; k += 4) { u32 v = chance(50) ? rf32() : 0x3f000000 + (rnd() >> 6); if (chance(60)) memcpy(in.mem + k, &v, 4); }
        }
        memset((void *)CODE, 0xcc, 0x1000);
        nlater = 0;
        u32 n = 0, want = 1 + below(sse_mode ? 16 : 7), end = 0;
        cp = (u8 *)SA;
        while (n < want) {
            u8 *at = cp;
            one();
            x86_decode(&sq[n], at, (u32)at, 15);
            if (at + sq[n].len != cp) { print("生成的指令长度不对 %02x %02x %02x\n", at[0], at[1], at[2]); return 2; }
            if (sq[n++].end) { end = 1; break; }
        }
        if (smc_mode && !end && !nlater && chance(70)) one_smc(sq, &n);
        if (!end) {
            u8 *at = cp;
            u32 k = below(20), rel = 1;
            if (k < 11) { b1(0x0f); b1(0x80 | below(16)); }
            else if (k < 12) { b1(0xe9); } else if (k < 13) b1(0xe8);
            else if (k < 15) { rel = 0; b1(0xe0 + below(4)); b1(below(3)); if (cp[-2] == 0xe3 || 1) cp[-1] = 0; }
            else { rel = 0; if (k < 17) { b1(0x68); imm(SB, 4); x86_decode(&sq[n++], at, (u32)at, 15); at = cp; if (chance(50)) b1(0xc3); else { b1(0xc2); b1(8); b1(0); } } else if (k < 18) { b1(0xb8); imm(SB, 4); x86_decode(&sq[n++], at, (u32)at, 15); at = cp; b1(0xff); b1(chance(50) ? 0xe0 : 0xd0); } }
            if (rel) imm(SB - ((u32)cp + 4), 4);
            if (cp != at) x86_decode(&sq[n++], at, (u32)at, 15);
        }
        u32 next = (u32)cp;
        for (u32 k = below(5); k; k--) one();
        cp = (u8 *)SB;
        for (u32 k = below(5); k; k--) one();
        wild = 0;
        seq_run(0, n, next, &a);
        if (wild && a.sig != EV_FAULT) { skipped++; continue; }
        seq_run(1, n, next, &b);
        if (count == 1) {                                  /* 只跑一段：打印生成的代码 */
            print("初值"); for (u32 k = 0; k < 8; k++) print(" %x", in.r[k]); print("  fl=%x\n", in.fl);
            for (u32 k = 0; k < n; k++) { print("%d:", k); for (u32 m = jmap[k]; m < jmap[k + 1]; m += 2) print(" %04x", *(u16 *)(jbuf + m)); print("\n"); }
            print("后续："); for (u32 m = 0; m < 24; m++) print("%02x ", ((u8 *)next)[m]); print(" | "); for (u32 m = 0; m < 24; m++) print("%02x ", ((u8 *)SB)[m]); print("\n");
        }
        if (a.sig == EV_FAULT) faults++;
        if (memcmp(&a, &b, sizeof a)) {
            if (bad++ < 6) {
                print("种子 %d：", first + q);
                for (u32 k = 0; k < n; k++) { for (u32 m = 0; m < sq[k].len; m++) print("%02x ", ((u8 *)sq[k].eip)[m]); print("| "); }
                print("\n  解释 eip=%x ev=%d fl=%x  翻译 eip=%x ev=%d fl=%x\n", a.eip, a.sig, a.fl, b.eip, b.sig, b.fl);
                for (u32 k = 0; k < 8; k++) if (a.r[k] != b.r[k]) print("  r%d 初值 %x 解释 %x 翻译 %x\n", k, in.r[k], a.r[k], b.r[k]);
                for (u32 k = 0; k < WLEN; k += 4) if (memcmp(a.mem + k, b.mem + k, 4)) print("  内存 +%x 不同\n", k);
                for (u32 k = 0; k < 8; k++) if (memcmp(&a.x[k], &b.x[k], 16)) print("  xmm%d 初值 %016lx%016lx 解释 %016lx%016lx 翻译 %016lx%016lx\n", k, in.x[k].q[1], in.x[k].q[0], a.x[k].q[1], a.x[k].q[0], b.x[k].q[1], b.x[k].q[0]);
                if (a.mxcsr != b.mxcsr) print("  mxcsr 初值 %x 解释 %x 翻译 %x\n", in.mxcsr, a.mxcsr, b.mxcsr);
            }
        }
    }
    print("序列对照：%d 段，%d 段不一致，跳过 %d，其中 %d 段中途出错，%d 毫秒\n", count, bad, skipped, faults, (now_us() - t0) / 1000);
    if (smc_mode) print("  其中 %d 段中途碰到写保护\n", smc_hits);
    return bad ? 1 : 0;
}
#endif

__attribute__((unused)) static u32 parse(const char *s) { u32 v = 0; while (*s >= '0' && *s <= '9') v = v * 10 + (u32)(*s++ - '0'); return v; }
static u8 altstk[65536] ALIGNED(16);
static u64 hbuf[4096];

int main(int argc, char **argv) {
    if (sys_mmap(CODE, 0x2000, PROT_R | PROT_W | PROT_X, MAP_PRIVATE_ | MAP_FIXED_ | MAP_ANON_) != (s32)CODE) return 2;
    if (sys_mmap(DATA, 0x1000, PROT_R | PROT_W, MAP_PRIVATE_ | MAP_FIXED_ | MAP_ANON_) != (s32)DATA) return 2;
    memset((void *)CODE, 0xcc, 0x2000);
    struct sigstack32 ss = { (u32)(uptr)altstk, 0, sizeof altstk };
    sys6(NR_sigaltstack, (u32)(uptr)&ss, 0, 0, 0, 0, 0);
    /* SA_SIGINFO | SA_RESTORER | SA_ONSTACK | SA_NODEFER */
    struct sigaction32 sa = { (u32)(uptr)handler, 4 | 0x04000000 | 0x08000000 | 0x40000000, 0, { 0, 0 } };
#if defined(__i386__)
    sa.restorer = (u32)(uptr)restore_rt;
#else
    sa.flags &= ~0x04000000u;
#endif
    static const u8 sigs[] = { 4, 5, 7, 8, 11 };
    for (u32 k = 0; k < sizeof sigs; k++) sys6(NR_rt_sigaction, sigs[k], (u32)(uptr)&sa, 0, 8, 0, 0);
    if (argc < 3) { print("用法：diff gen FILE 起始 个数 [类别] | diff check FILE | diff one 种子 类别\n"); return 2; }
    u32 first = 0, count = 0, bad = 0, fails[OP_COUNT] = { 0 }, t0 = now_us();
#if defined(__i386__)
    if (argv[1][0] == 'g') {
        first = parse(argv[3]); count = parse(argv[4]);
        cls = argc > 5 ? parse(argv[5]) : 0;
        s32 fd = sys_open(argv[2], 0x241, 0644);
        u32 hdr[4] = { 0x31544e49, first, count, cls }, fill = 0, printed = 0, soft = 0;
        sys_write(fd, hdr, 16);
        for (u32 n = 0; n < count; n++) {
            build(first + n);
            run_hw(); run_emu();
            normalize(&hw); normalize(&em);
            u64 h = hash_state(&hw);
            if (h != hash_state(&em)) {
                int ok = 0;
                if (approx) {                             /* 允许末位误差：把解释器的值替成真机的再比 */
                    struct state e2 = em;
                    ok = 1;
                    for (u32 k = 0; k < 8; k++) if (e2.st[k].m != hw.st[k].m || e2.st[k].se != hw.st[k].se) { if (!ulp_ok(&e2.st[k], &hw.st[k], 4)) ok = 0; e2.st[k] = hw.st[k]; }
                    if (ok && hash_state(&e2) != h) ok = 0;
                    if (ok) { soft++; h = 0; }
                }
                if (!ok) { bad++; if (fails[I.op]++ < 4 && printed < 40) { dump_diff(first + n, &hw, &em); printed++; } h = 0; }
            }
            hbuf[fill++] = h;
            if (fill == ARRAY_SIZE(hbuf) || n + 1 == count) { sys_write(fd, hbuf, fill * 8); fill = 0; }
        }
        print("真机对照：%d 个用例，%d 个不一致，%d 个超越函数在末位误差内，%d 毫秒\n", count, bad, soft, (now_us() - t0) / 1000);
        for (u32 k = 0; k < OP_COUNT; k++) if (fails[k]) print("  op %d: %d\n", k, fails[k]);
        return bad ? 1 : 0;
    }
#endif
#if defined(__arm__)
    g_jit_div = 1;
    if (argv[1][0] == 'x' || argv[1][0] == 'p') sse_mode = 1;
    if (argv[1][0] == 'p') smc_mode = 1;
    if (argv[1][0] == 's' || argv[1][0] == 'x' || argv[1][0] == 'p') return seq(parse(argv[2]), parse(argv[3]));
    if (argv[1][0] == 'j') use_jit = 1;
#endif
    if (argv[1][0] == 'o') {                              /* diff one 种子 类别：只看解释器的结果 */
        cls = argc > 3 ? parse(argv[3]) : 0;
        build(parse(argv[2]));
        print("初值 eax=%x ecx=%x edx=%x ebx=%x esi=%x edi=%x ebp=%x\n", in.r[0], in.r[1], in.r[2], in.r[3], in.r[6], in.r[7], in.r[5]);
        run_emu(); normalize(&em);
        print("结果 eax=%x ecx=%x edx=%x ebx=%x esi=%x edi=%x ebp=%x fl=%x sig=%d\n", em.r[0], em.r[1], em.r[2], em.r[3], em.r[6], em.r[7], em.r[5], em.fl, em.sig);
        return 0;
    }
    s32 fd = sys_open(argv[2], 0, 0);
    u32 hdr[4];
    if (fd < 0 || sys_read(fd, hdr, 16) != 16 || hdr[0] != 0x31544e49) { print("读不到向量文件\n"); return 2; }
    first = hdr[1]; count = hdr[2]; cls = hdr[3];
    u32 skipped = 0, printed = 0;
    for (u32 n = 0; n < count; n++) {
        if (n % ARRAY_SIZE(hbuf) == 0) { u32 want = (count - n < ARRAY_SIZE(hbuf) ? count - n : ARRAY_SIZE(hbuf)) * 8; if (sys_read(fd, hbuf, want) != (s32)want) { print("向量文件短了\n"); return 2; } }
        u64 h = hbuf[n % ARRAY_SIZE(hbuf)];
        if (!h) { skipped++; continue; }
        build(first + n);
        run_emu();
        normalize(&em);
        if (hash_state(&em) != h) {
            bad++;
            if (fails[I.op]++ < 3 && printed++ < 30) {
                print("种子 %d op=%d map=%d opc=%02x modrm=%02x 字节:", first + n, I.op, I.map, I.opc, I.modrm);
                for (u32 k = 0; k < ilen; k++) print(" %02x", ibuf[k]);
                print(" sig=%d fl=%x sw=%x mxcsr=%x\n", em.sig, em.fl, em.sw, em.mxcsr);
            }
        }
    }
    print("向量对照：%d 个用例，%d 个不一致，跳过 %d，%d 毫秒\n", count, bad, skipped, (now_us() - t0) / 1000);
    for (u32 k = 0; k < OP_COUNT; k++) if (fails[k]) print("  op %d: %d\n", k, fails[k]);
#if defined(__arm__)
    if (use_jit) {
        u32 nat = 0, slow = 0;
        for (u32 k = 0; k < 4 * 3 * 256; k++) { nat += sse_count[0][0][k][0]; slow += sse_count[0][0][k][1]; }
        if (nat + slow) {
            print("SSE：原生翻译 %d 条，交给解释器 %d 条。后者是：", nat, slow);
            static const char *const pre[4] = { "", "66:", "f3:", "f2:" };
            for (u32 a = 0; a < 4; a++) for (u32 b = 0; b < 3; b++) for (u32 k = 0; k < 256; k++) if (sse_count[a][b][k][1]) print(" %s%s%x", pre[a], b == 0 ? "" : b == 1 ? "38." : "3a.", k);
            print("\n");
        }
    }
#endif
    return bad ? 1 : 0;
}

/* 32 位 x86 处理器：状态、已解码指令和执行接口。
 *
 * 客户程序的地址就是本进程的地址，没有换算。所有访问客户内存的地方都先访问、后改寄存器，
 * 所以访问出错时处理器状态仍是那条指令之前的样子，可以直接交给 x86 的异常处理。
 */
#ifndef CPU_H
#define CPU_H
#include "base.h"

enum { EAX, ECX, EDX, EBX, ESP, EBP, ESI, EDI };
enum { SEG_ES, SEG_CS, SEG_SS, SEG_DS, SEG_FS, SEG_GS };
#define NOREG 255

/* 80 位浮点；MMX 寄存器就是 m */
typedef struct { u64 m; u16 se; u16 pad[3]; } f80;

typedef union {
    u8 b[16]; s8 sb[16]; u16 w[8]; s16 sw[8]; u32 d[4]; s32 sd[4]; u64 q[2]; s64 sq[2];
    float f[4]; double lf[2];
} ALIGNED(16) xmm_t;
typedef union { u8 b[8]; s8 sb[8]; u16 w[4]; s16 sw[4]; u32 d[2]; s32 sd[2]; u64 q; float f[2]; double lf; } mmx_t;

struct cpu {
    u32 r[8];              /*   0 */
    u32 eip;               /*  32 */
    /* 延迟标志：ZF=(fz==0)，SF=fs 的 31 位，PF=fs 低 8 位的奇偶，
     * CF=fc 的 31 位，OF=fc 的 31 位异或 30 位，AF=fc 的 3 位。 */
    u32 fz, fs, fc;        /*  36 */
    u32 eflags;            /*  48  其余标志：TF IF DF AC ID 等 */
    u32 fsbase, gsbase;    /*  52 */
    u32 mxcsr;             /*  60 */
    u16 seg[6];            /*  64 */
    u16 fcw, fsw;          /*  76  fsw 不含 TOP */
    u32 top;               /*  80 */
    u8 empty[8];           /*  84  物理寄存器是否为空 */
    u32 fip, fdp;          /*  92 */
    u16 fopcode, fpad;     /* 100 */
    u32 event;             /* 104 */
    u32 evarg;             /* 108 */
    u32 evaddr;            /* 112 */
    u32 jcache;            /* 116  翻译代码用：间接跳转的查找表 */
    u32 link;              /* 120  刚从哪个直接跳转槽出来 */
    u32 pad;
    f80 st[8];             /* 128  物理寄存器 */
    xmm_t xmm[8];          /* 256 */
};
_Static_assert(__builtin_offsetof(struct cpu, st) == 128 && __builtin_offsetof(struct cpu, xmm) == 256, "布局");

/* EFLAGS 位 */
enum { FL_CF = 1, FL_PF = 4, FL_AF = 16, FL_ZF = 64, FL_SF = 128, FL_TF = 256, FL_IF = 512, FL_DF = 1024, FL_OF = 2048,
       FL_NT = 1 << 14, FL_RF = 1 << 16, FL_AC = 1 << 18, FL_ID = 1 << 21,
       FL_ARITH = FL_CF | FL_PF | FL_AF | FL_ZF | FL_SF | FL_OF };

/* 执行一条指令后的事件 */
enum {
    EV_NONE, EV_HOSTCALL, EV_UD, EV_PRIV, EV_INT3, EV_DIV0, EV_DIVOVF, EV_INTN, EV_INTO, EV_BOUND, EV_FPU, EV_SIMD, EV_STEP, EV_GP,
    EV_FAULT, EV_EXIT
};

enum {
    OP_BAD,
    /* 前 9 个的顺序就是 x86 的 ALU 组顺序 */
    OP_ADD, OP_OR, OP_ADC, OP_SBB, OP_AND, OP_SUB, OP_XOR, OP_CMP, OP_TEST,
    OP_MOV, OP_LEA, OP_XCHG, OP_XADD, OP_CMPXCHG, OP_CMPXCHG8B, OP_MOVNTI,
    OP_INC, OP_DEC, OP_NOT, OP_NEG, OP_MUL, OP_IMUL, OP_DIV, OP_IDIV, OP_IMUL2, OP_IMUL3,
    OP_ROL, OP_ROR, OP_RCL, OP_RCR, OP_SHL, OP_SHR, OP_SAL, OP_SAR, OP_SHLD, OP_SHRD,
    OP_BT, OP_BTS, OP_BTR, OP_BTC, OP_BSF, OP_BSR, OP_POPCNT, OP_BSWAP, OP_CRC32, OP_MOVBE,
    OP_MOVZX, OP_MOVSX, OP_CWDE, OP_CDQ,
    OP_PUSH, OP_POP, OP_PUSHA, OP_POPA, OP_PUSHF, OP_POPF, OP_ENTER, OP_LEAVE,
    OP_JMP, OP_JMPI, OP_CALL, OP_CALLI, OP_RET, OP_JCC, OP_JECXZ, OP_LOOP, OP_SETCC, OP_CMOV,
    OP_MOVS, OP_CMPS, OP_STOS, OP_LODS, OP_SCAS,
    OP_CLC, OP_STC, OP_CMC, OP_CLD, OP_STD, OP_LAHF, OP_SAHF, OP_SALC,
    OP_DAA, OP_DAS, OP_AAA, OP_AAS, OP_AAM, OP_AAD, OP_XLAT, OP_BOUND,
    OP_INTO, OP_INT3, OP_INTN, OP_PRIV, OP_UD, OP_NOP, OP_CPUID, OP_RDTSC, OP_XGETBV,
    OP_MOVFSEG, OP_MOVTSEG, OP_PUSHSEG, OP_POPSEG, OP_LSEG, OP_LAR, OP_LSL, OP_VERR, OP_SGDT, OP_SMSW, OP_STR,
    OP_HOSTCALL, OP_FPU, OP_FWAIT, OP_SSE,
    OP_COUNT
};
/* 操作数形式 */
enum { F_RM_R, F_R_RM, F_RM_I, F_RM_1, F_RM_CL, F_I, F_RM };

struct insn {
    u16 op;
    u8 len;                /* 指令长度 */
    u8 sz;                 /* 操作数字节数 1/2/4 */
    u8 form;
    u8 reg;                /* modrm.reg */
    u8 rm;                 /* mem==0 时的寄存器号 */
    u8 mem;
    u8 base, index, scale; /* NOREG 表示没有 */
    u8 seg;                /* 0，或 SEG_FS / SEG_GS */
    u8 rep;                /* 0 / 0xF2 / 0xF3 */
    u8 lock;
    u8 a16;                /* 16 位地址 */
    u8 opc;                /* 最后一个操作码字节 */
    u8 map;                /* 1: 0F，2: 0F38，3: 0F3A */
    u8 p66;
    u8 modrm;
    u8 end;                /* 1 = 基本块到此结束 */
    u32 disp, imm, imm2, eip;
#ifdef STATS
    u32 viajit;            /* 从翻译代码里交给解释器的 */
#endif
};
#ifndef STATS
_Static_assert(sizeof(struct insn) == 36, "指令结构");
#endif

/* 从 pc 处解码一条指令；avail 是可以读的字节数。返回指令长度，0 表示字节不够（页尾）。 */
int x86_decode(struct insn *i, const u8 *p, u32 pc, u32 avail);
/* 执行一条已解码的指令，返回事件。 */
u32 x86_exec(struct cpu *c, const struct insn *i);

u32 x86_fpu(struct cpu *c, const struct insn *i);
u32 x86_sse(struct cpu *c, const struct insn *i);
void x86_reset(struct cpu *c);
void fpu_init(struct cpu *c);
void x86_cpuid(u32 leaf, u32 sub, u32 out[4]);
u64 x86_rdtsc(void);                       /* 由平台层提供 */
/* FXSAVE / FXRSTOR / FSAVE 的内存格式，也用于 x86 CONTEXT */
void fpu_fxsave(struct cpu *c, u8 *p);
void fpu_fxrstor(struct cpu *c, const u8 *p);
void fpu_fsave(struct cpu *c, u8 *p, int with_regs, int w16);
void fpu_frstor(struct cpu *c, const u8 *p, int with_regs, int w16);

/* ---- 客户内存访问 ---- */
#define barrier() __asm__ volatile("" ::: "memory")
struct __attribute__((packed, may_alias)) p16 { u16 v; };
struct __attribute__((packed, may_alias)) p32 { u32 v; };
INLINE u8 ld8(u32 a) { barrier(); u8 v = *(volatile u8 *)a; barrier(); return v; }
INLINE u16 ld16(u32 a) { barrier(); u16 v = ((volatile struct p16 *)a)->v; barrier(); return v; }
INLINE u32 ld32(u32 a) { barrier(); u32 v = ((volatile struct p32 *)a)->v; barrier(); return v; }
INLINE u64 ld64(u32 a) { u32 lo = ld32(a), hi = ld32(a + 4); return lo | (u64)hi << 32; }
INLINE void st8(u32 a, u32 v) { barrier(); *(volatile u8 *)a = (u8)v; barrier(); }
INLINE void st16(u32 a, u32 v) { barrier(); ((volatile struct p16 *)a)->v = (u16)v; barrier(); }
INLINE void st32(u32 a, u32 v) { barrier(); ((volatile struct p32 *)a)->v = v; barrier(); }
/* 跨两个字的写：先确认后一半可写，再动前一半，避免写一半就出错 */
INLINE void st64(u32 a, u64 v) {
    if (UNLIKELY((a & 0xfff) > 0xff8)) st8(a + 7, ld8(a + 7));
    st32(a, (u32)v); st32(a + 4, (u32)(v >> 32));
}

/* ---- 标志 ---- */
INLINE u32 fl_cf(const struct cpu *c) { return c->fc >> 31; }
INLINE u32 fl_of(const struct cpu *c) { return (c->fc ^ (c->fc << 1)) >> 31; }
INLINE u32 fl_zf(const struct cpu *c) { return c->fz == 0; }
INLINE u32 fl_sf(const struct cpu *c) { return c->fs >> 31; }
INLINE u32 fl_af(const struct cpu *c) { return c->fc >> 3 & 1; }
INLINE u32 fl_pf(const struct cpu *c) { u32 x = c->fs & 0xff; x ^= x >> 4; return (0x9669 >> (x & 15)) & 1; }
INLINE void fl_setco(struct cpu *c, u32 cf, u32 of) { c->fc = (c->fc & 8) | cf << 31 | (cf ^ of) << 30; }
u32 x86_get_flags(const struct cpu *c);
void x86_set_flags(struct cpu *c, u32 v);       /* 设置全部可由用户态修改的位 */
u32 x86_cond(const struct cpu *c, u32 cc);      /* 16 个条件码 */

INLINE u32 x86_ea_noseg(const struct cpu *c, const struct insn *i) {
    u32 a = i->disp;
    if (i->base != NOREG) a += c->r[i->base];
    if (i->index != NOREG) a += c->r[i->index] << i->scale;
    if (UNLIKELY(i->a16)) a &= 0xffff;
    return a;
}
INLINE u32 x86_ea(const struct cpu *c, const struct insn *i) {
    u32 a = x86_ea_noseg(c, i);
    if (UNLIKELY(i->seg)) a += i->seg == SEG_FS ? c->fsbase : c->gsbase;
    return a;
}
#endif

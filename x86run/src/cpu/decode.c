/* x86-32 指令解码：把字节变成 struct insn。只解码，不访问处理器状态。 */
#include "cpu.h"

/* 每个操作码的格式：M = 有 modrm，1 = imm8，Z = imm16/32，W = imm16，A = moffs，F = 远指针，E = enter */
enum { M = 1, I1 = 2, IZ = 4, IW = 8, IA = 16, IF_ = 32, BAD = 128 };
static const u8 fmt1[256] = {
    /* 00 */ M,M,M,M,I1,IZ,0,0, M,M,M,M,I1,IZ,0,0,
    /* 10 */ M,M,M,M,I1,IZ,0,0, M,M,M,M,I1,IZ,0,0,
    /* 20 */ M,M,M,M,I1,IZ,0,0, M,M,M,M,I1,IZ,0,0,
    /* 30 */ M,M,M,M,I1,IZ,0,0, M,M,M,M,I1,IZ,0,0,
    /* 40 */ 0,0,0,0,0,0,0,0, 0,0,0,0,0,0,0,0,
    /* 50 */ 0,0,0,0,0,0,0,0, 0,0,0,0,0,0,0,0,
    /* 60 */ 0,0,M,M,0,0,0,0, IZ,M|IZ,I1,M|I1,0,0,0,0,
    /* 70 */ I1,I1,I1,I1,I1,I1,I1,I1, I1,I1,I1,I1,I1,I1,I1,I1,
    /* 80 */ M|I1,M|IZ,M|I1,M|I1,M,M,M,M, M,M,M,M,M,M,M,M,
    /* 90 */ 0,0,0,0,0,0,0,0, 0,0,IF_,0,0,0,0,0,
    /* A0 */ IA,IA,IA,IA,0,0,0,0, I1,IZ,0,0,0,0,0,0,
    /* B0 */ I1,I1,I1,I1,I1,I1,I1,I1, IZ,IZ,IZ,IZ,IZ,IZ,IZ,IZ,
    /* C0 */ M|I1,M|I1,IW,0,M,M,M|I1,M|IZ, IW|I1,0,IW,0,0,I1,0,0,
    /* D0 */ M,M,M,M,I1,I1,0,0, M,M,M,M,M,M,M,M,
    /* E0 */ I1,I1,I1,I1,I1,I1,I1,I1, IZ,IZ,IF_,I1,0,0,0,0,
    /* F0 */ 0,0,0,0,0,0,M,M, 0,0,0,0,0,0,M,M,
};
static const u8 fmt2[256] = {
    /* 00 */ M,M,M,M,BAD,BAD,0,BAD, 0,0,BAD,0,BAD,M,0,BAD,
    /* 10 */ M,M,M,M,M,M,M,M, M,M,M,M,M,M,M,M,
    /* 20 */ M,M,M,M,BAD,BAD,BAD,BAD, M,M,M,M,M,M,M,M,
    /* 30 */ 0,0,0,0,0,0,BAD,0, 0,BAD,0,BAD,BAD,BAD,BAD,IZ,       /* 0F 3F id32：调用宿主 */
    /* 40 */ M,M,M,M,M,M,M,M, M,M,M,M,M,M,M,M,
    /* 50 */ M,M,M,M,M,M,M,M, M,M,M,M,M,M,M,M,
    /* 60 */ M,M,M,M,M,M,M,M, M,M,M,M,M,M,M,M,
    /* 70 */ M|I1,M|I1,M|I1,M|I1,M,M,M,0, M,M,BAD,BAD,M,M,M,M,
    /* 80 */ IZ,IZ,IZ,IZ,IZ,IZ,IZ,IZ, IZ,IZ,IZ,IZ,IZ,IZ,IZ,IZ,
    /* 90 */ M,M,M,M,M,M,M,M, M,M,M,M,M,M,M,M,
    /* A0 */ 0,0,0,M,M|I1,M,BAD,BAD, 0,0,0,M,M|I1,M,M,M,
    /* B0 */ M,M,M,M,M,M,M,M, M,M,M|I1,M,M,M,M,M,
    /* C0 */ M,M,M|I1,M,M|I1,M|I1,M|I1,M, 0,0,0,0,0,0,0,0,
    /* D0 */ M,M,M,M,M,M,M,M, M,M,M,M,M,M,M,M,
    /* E0 */ M,M,M,M,M,M,M,M, M,M,M,M,M,M,M,M,
    /* F0 */ M,M,M,M,M,M,M,M, M,M,M,M,M,M,M,M,
};

INLINE void set_mem_abs(struct insn *i, u32 disp) {
    i->mem = 1; i->base = i->index = NOREG; i->scale = 0; i->disp = disp;
}

/* 返回 modrm（含 SIB 和位移）占的字节数，0 表示字节不够 */
static u32 modrm(struct insn *i, const u8 *p, u32 avail) {
    if (avail < 1) return 0;
    u32 b = p[0], mod = b >> 6, rm = b & 7, n = 1;
    i->modrm = (u8)b;
    i->reg = b >> 3 & 7;
    i->rm = (u8)rm;
    i->base = i->index = NOREG;
    i->scale = 0;
    i->disp = 0;
    if (mod == 3) { i->mem = 0; return 1; }
    i->mem = 1;
    if (i->a16) {
        static const u8 b16[8] = { EBX, EBX, EBP, EBP, ESI, EDI, EBP, EBX };
        static const u8 x16[8] = { ESI, EDI, ESI, EDI, NOREG, NOREG, NOREG, NOREG };
        i->base = b16[rm]; i->index = x16[rm];
        if (mod == 0 && rm == 6) { i->base = NOREG; mod = 2; }
        if (mod == 1) { if (avail < 2) return 0; i->disp = (u32)(s8)p[1]; return 2; }
        if (mod == 2) { if (avail < 3) return 0; i->disp = (u32)(s16)(p[1] | p[2] << 8); return 3; }
        return 1;
    }
    if (rm == 4) {
        if (avail < 2) return 0;
        u32 s = p[1];
        n = 2;
        i->base = s & 7;
        if ((s >> 3 & 7) != 4) { i->index = s >> 3 & 7; i->scale = (u8)(s >> 6); }
        if ((s & 7) == 5 && mod == 0) { i->base = NOREG; mod = 2; }
    } else if (rm == 5 && mod == 0) {
        mod = 2;
    } else i->base = (u8)rm;
    if (mod == 1) { if (avail < n + 1) return 0; i->disp = (u32)(s8)p[n]; return n + 1; }
    if (mod == 2) {
        if (avail < n + 4) return 0;
        i->disp = p[n] | p[n + 1] << 8 | p[n + 2] << 16 | (u32)p[n + 3] << 24;
        return n + 4;
    }
    return n;
}

static void op1(struct insn *i, u32 b, u32 osz);
static void op2(struct insn *i, u32 b, u32 osz);

int x86_decode(struct insn *i, const u8 *p, u32 pc, u32 avail) {
    u32 n = 0, b, f, osz = 4;
    if (avail > 15) avail = 15;
    i->op = OP_BAD; i->form = 0; i->reg = i->rm = i->mem = 0; i->base = i->index = NOREG; i->scale = 0;
    i->seg = i->rep = i->lock = i->a16 = i->map = i->p66 = i->modrm = i->end = 0;
    i->disp = i->imm = i->imm2 = 0; i->eip = pc;
    for (;;) {
        if (n >= avail) goto more;
        b = p[n++];
        switch (b) {
        case 0x26: case 0x2e: case 0x36: case 0x3e: i->seg = 0; continue;
        case 0x64: i->seg = SEG_FS; continue;
        case 0x65: i->seg = SEG_GS; continue;
        case 0x66: osz = 2; i->p66 = 1; continue;
        case 0x67: i->a16 = 1; continue;
        case 0xf0: i->lock = 1; continue;
        case 0xf2: case 0xf3: i->rep = (u8)b; continue;
        }
        break;
    }
    if (b == 0x0f) {
        if (n >= avail) goto more;
        b = p[n++];
        i->map = 1;
        if (b == 0x38 || b == 0x3a) {
            i->map = b == 0x38 ? 2 : 3;
            if (n >= avail) goto more;
            b = p[n++];
            f = i->map == 2 ? M : M | I1;
        } else f = fmt2[b];
        if (b == 0x3f && i->map == 1) osz = 4;
    } else f = fmt1[b];
    i->opc = (u8)b;
    i->sz = (u8)osz;
    if (f & BAD) { i->op = OP_UD; i->end = 1; i->len = (u8)n; return (int)n; }
    if (f & M) {
        u32 k = modrm(i, p + n, avail - n);
        if (!k) goto more;
        n += k;
    }
    /* F6/F7 的 /0 和 /1 带立即数 */
    if (!i->map && (b == 0xf6 || b == 0xf7) && i->reg < 2) f |= b == 0xf6 ? I1 : IZ;
    /* imul r, rm, imm8 和 83 组：符号扩展由后面处理 */
    if (f & IA) {
        u32 k = i->a16 ? 2 : 4;
        if (avail - n < k) goto more;
        set_mem_abs(i, k == 2 ? (u32)(p[n] | p[n + 1] << 8) : (u32)(p[n] | p[n + 1] << 8 | p[n + 2] << 16) | (u32)p[n + 3] << 24);
        n += k;
    }
    if (f & IW) {
        if (avail - n < 2) goto more;
        i->imm = (u32)(p[n] | p[n + 1] << 8);
        n += 2;
        if (f & I1) { if (n >= avail) goto more; i->imm2 = p[n++]; }
    } else if (f & I1) {
        if (n >= avail) goto more;
        i->imm = (u32)(s8)p[n++];
    } else if (f & (IZ | IF_)) {
        if (osz == 2) {
            if (avail - n < 2) goto more;
            i->imm = (u32)(p[n] | p[n + 1] << 8);
            n += 2;
        } else {
            if (avail - n < 4) goto more;
            i->imm = (u32)(p[n] | p[n + 1] << 8 | p[n + 2] << 16) | (u32)p[n + 3] << 24;
            n += 4;
        }
        if (f & IF_) {
            if (avail - n < 2) goto more;
            i->imm2 = (u32)(p[n] | p[n + 1] << 8);
            n += 2;
        }
    }
    i->len = (u8)n;
    if (i->map) op2(i, b, osz); else op1(i, b, osz);
    /* lock 只允许用在写内存的读改写指令上 */
    if (i->lock) {
        int ok = i->mem && ((i->op >= OP_ADD && i->op <= OP_XOR && i->form != F_R_RM) || i->op == OP_INC || i->op == OP_DEC ||
                 i->op == OP_NOT || i->op == OP_NEG || i->op == OP_XCHG || i->op == OP_XADD || i->op == OP_CMPXCHG ||
                 i->op == OP_CMPXCHG8B || i->op == OP_BTS || i->op == OP_BTR || i->op == OP_BTC);
        if (!ok) i->op = OP_UD;
    }
    if (i->op == OP_UD || i->op == OP_BAD || i->op == OP_PRIV) { if (i->op == OP_BAD) i->op = OP_UD; i->end = 1; }
    return (int)n;
more:
    if (avail >= 15) { i->op = OP_UD; i->end = 1; i->len = 15; return 15; }   /* 超过 15 字节 */
    return 0;
}

INLINE void reg_rm(struct insn *i, u32 r) { i->mem = 0; i->rm = (u8)r; i->base = i->index = NOREG; i->disp = 0; }

static void op1(struct insn *i, u32 b, u32 osz) {
    u32 w = b & 1 ? osz : 1;
    if (b < 0x40) {
        u32 k = b & 7;
        if (k < 6) {
            i->op = (u16)(OP_ADD + (b >> 3));
            i->sz = (u8)w;
            if (k < 2) i->form = F_RM_R;
            else if (k < 4) i->form = F_R_RM;
            else { reg_rm(i, EAX); i->form = F_RM_I; }
            return;
        }
        switch (b) {
        case 0x06: case 0x0e: case 0x16: case 0x1e: i->op = OP_PUSHSEG; i->reg = (u8)(b >> 3); return;
        case 0x07: case 0x17: case 0x1f: i->op = OP_POPSEG; i->reg = (u8)(b >> 3); return;
        case 0x27: i->op = OP_DAA; return;
        case 0x2f: i->op = OP_DAS; return;
        case 0x37: i->op = OP_AAA; return;
        case 0x3f: i->op = OP_AAS; return;
        }
        return;
    }
    switch (b >> 4) {
    case 4: i->op = b & 8 ? OP_DEC : OP_INC; reg_rm(i, b & 7); return;
    case 5: i->op = b & 8 ? OP_POP : OP_PUSH; reg_rm(i, b & 7); i->form = F_RM; return;
    case 7: i->op = OP_JCC; i->sz = 4; i->end = 1; if (osz == 2) i->sz = 2; return;
    case 0xb: i->op = OP_MOV; reg_rm(i, b & 7); i->form = F_RM_I; i->sz = (u8)(b & 8 ? osz : 1); return;
    }
    switch (b) {
    case 0x60: i->op = OP_PUSHA; return;
    case 0x61: i->op = OP_POPA; return;
    case 0x62: i->op = i->mem ? OP_BOUND : OP_UD; return;
    case 0x63: i->op = OP_UD; return;                   /* ARPL：用户程序里没有意义 */
    case 0x68: i->op = OP_PUSH; i->form = F_I; return;
    case 0x69: case 0x6b: i->op = OP_IMUL3; return;
    case 0x6a: i->op = OP_PUSH; i->form = F_I; return;
    case 0x6c: case 0x6d: case 0x6e: case 0x6f: i->op = OP_PRIV; return;
    case 0x80: case 0x81: case 0x82: case 0x83:
        i->op = (u16)(OP_ADD + i->reg); i->form = F_RM_I; i->sz = (u8)w; return;
    case 0x84: case 0x85: i->op = OP_TEST; i->form = F_RM_R; i->sz = (u8)w; return;
    case 0x86: case 0x87: i->op = OP_XCHG; i->sz = (u8)w; return;
    case 0x88: case 0x89: i->op = OP_MOV; i->form = F_RM_R; i->sz = (u8)w; return;
    case 0x8a: case 0x8b: i->op = OP_MOV; i->form = F_R_RM; i->sz = (u8)w; return;
    case 0x8c: i->op = i->reg < 6 ? OP_MOVFSEG : OP_UD; return;
    case 0x8d: i->op = i->mem ? OP_LEA : OP_UD; return;
    case 0x8e: i->op = i->reg < 6 && i->reg != SEG_CS ? OP_MOVTSEG : OP_UD; return;
    case 0x8f: i->op = i->reg == 0 ? OP_POP : OP_UD; i->form = F_RM; return;
    case 0x90:
        if (i->rep != 0xf3 && 0) return;
        i->op = OP_NOP; return;
    case 0x91: case 0x92: case 0x93: case 0x94: case 0x95: case 0x96: case 0x97:
        i->op = OP_XCHG; reg_rm(i, b & 7); i->reg = EAX; return;
    case 0x98: i->op = OP_CWDE; return;
    case 0x99: i->op = OP_CDQ; return;
    case 0x9a: case 0xea: i->op = OP_PRIV; return;      /* 远转移 */
    case 0x9b: i->op = OP_FWAIT; return;
    case 0x9c: i->op = OP_PUSHF; return;
    case 0x9d: i->op = OP_POPF; i->end = 1; return;
    case 0x9e: i->op = OP_SAHF; return;
    case 0x9f: i->op = OP_LAHF; return;
    case 0xa0: case 0xa1: i->op = OP_MOV; i->form = F_R_RM; i->reg = EAX; i->sz = (u8)w; return;
    case 0xa2: case 0xa3: i->op = OP_MOV; i->form = F_RM_R; i->reg = EAX; i->sz = (u8)w; return;
    case 0xa4: case 0xa5: i->op = OP_MOVS; i->sz = (u8)w; return;
    case 0xa6: case 0xa7: i->op = OP_CMPS; i->sz = (u8)w; return;
    case 0xa8: case 0xa9: i->op = OP_TEST; i->form = F_RM_I; reg_rm(i, EAX); i->sz = (u8)w; return;
    case 0xaa: case 0xab: i->op = OP_STOS; i->sz = (u8)w; return;
    case 0xac: case 0xad: i->op = OP_LODS; i->sz = (u8)w; return;
    case 0xae: case 0xaf: i->op = OP_SCAS; i->sz = (u8)w; return;
    case 0xc0: case 0xc1: i->op = (u16)(OP_ROL + i->reg); i->form = F_RM_I; i->sz = (u8)w; i->imm &= 31; return;
    case 0xd0: case 0xd1: i->op = (u16)(OP_ROL + i->reg); i->form = F_RM_I; i->sz = (u8)w; i->imm = 1; return;
    case 0xd2: case 0xd3: i->op = (u16)(OP_ROL + i->reg); i->form = F_RM_CL; i->sz = (u8)w; return;
    case 0xc2: case 0xc3: i->op = OP_RET; i->end = 1; return;
    case 0xc4: case 0xc5: i->op = i->mem ? OP_LSEG : OP_UD; return;
    case 0xc6: case 0xc7: i->op = i->reg == 0 ? OP_MOV : OP_UD; i->form = F_RM_I; i->sz = (u8)w; return;
    case 0xc8: i->op = OP_ENTER; return;
    case 0xc9: i->op = OP_LEAVE; return;
    case 0xca: case 0xcb: case 0xcf: i->op = OP_PRIV; return;   /* 远返回、iret */
    case 0xcc: i->op = OP_INT3; i->end = 1; return;
    case 0xcd: i->op = OP_INTN; i->imm &= 0xff; i->end = 1; return;
    case 0xce: i->op = OP_INTO; return;
    case 0xd4: i->op = OP_AAM; i->imm &= 0xff; return;
    case 0xd5: i->op = OP_AAD; i->imm &= 0xff; return;
    case 0xd6: i->op = OP_SALC; return;
    case 0xd7: i->op = OP_XLAT; return;
    case 0xd8: case 0xd9: case 0xda: case 0xdb: case 0xdc: case 0xdd: case 0xde: case 0xdf: i->op = OP_FPU; return;
    case 0xe0: case 0xe1: case 0xe2: i->op = OP_LOOP; i->end = 1; return;
    case 0xe3: i->op = OP_JECXZ; i->end = 1; return;
    case 0xe4: case 0xe5: case 0xe6: case 0xe7: case 0xec: case 0xed: case 0xee: case 0xef: i->op = OP_PRIV; return;
    case 0xe8: i->op = OP_CALL; i->end = 1; if (osz == 2) i->imm = (u32)(s16)i->imm; return;
    case 0xe9: i->op = OP_JMP; i->end = 1; if (osz == 2) i->imm = (u32)(s16)i->imm; return;
    case 0xeb: i->op = OP_JMP; i->end = 1; return;
    case 0xf1: i->op = OP_PRIV; return;
    case 0xf4: case 0xfa: case 0xfb: i->op = OP_PRIV; return;
    case 0xf5: i->op = OP_CMC; return;
    case 0xf8: i->op = OP_CLC; return;
    case 0xf9: i->op = OP_STC; return;
    case 0xfc: i->op = OP_CLD; return;
    case 0xfd: i->op = OP_STD; return;
    case 0xf6: case 0xf7: {
        static const u8 g3[8] = { OP_TEST, OP_TEST, OP_NOT, OP_NEG, OP_MUL, OP_IMUL, OP_DIV, OP_IDIV };
        i->op = g3[i->reg]; i->form = F_RM_I; i->sz = (u8)w; return;
    }
    case 0xfe: i->op = i->reg == 0 ? OP_INC : i->reg == 1 ? OP_DEC : OP_UD; i->sz = 1; return;
    case 0xff:
        switch (i->reg) {
        case 0: i->op = OP_INC; return;
        case 1: i->op = OP_DEC; return;
        case 2: i->op = OP_CALLI; i->end = 1; return;
        case 4: i->op = OP_JMPI; i->end = 1; return;
        case 6: i->op = OP_PUSH; i->form = F_RM; return;
        case 3: case 5: i->op = i->mem ? OP_PRIV : OP_UD; return;
        }
        i->op = OP_UD; return;
    }
}

static void op2(struct insn *i, u32 b, u32 osz) {
    u32 w = b & 1 ? osz : 1;
    if (i->map == 2 && (b == 0xf0 || b == 0xf1)) {
        if (i->rep == 0xf2) { i->op = OP_CRC32; i->sz = (u8)w; return; }
        i->op = OP_UD; return;                                  /* MOVBE：不对外声明 */
    }
    if (i->map != 1) { i->op = OP_SSE; return; }
    switch (b >> 4) {
    case 4: i->op = OP_CMOV; return;
    case 8: i->op = OP_JCC; i->end = 1; if (osz == 2) i->imm = (u32)(s16)i->imm; return;
    case 9: i->op = OP_SETCC; i->sz = 1; return;
    }
    switch (b) {
    case 0x00:
        switch (i->reg) {
        case 0: case 1: i->op = OP_STR; return;
        case 2: case 3: i->op = OP_PRIV; return;
        case 4: case 5: i->op = OP_VERR; return;
        }
        i->op = OP_UD; return;
    case 0x01:
        if (!i->mem) {
            if (i->modrm == 0xd0) { i->op = OP_XGETBV; return; }
            i->op = i->reg == 4 ? OP_SMSW : i->reg == 6 ? OP_PRIV : OP_UD; return;
        }
        i->op = i->reg < 2 ? OP_SGDT : i->reg == 4 ? OP_SMSW : i->reg == 5 ? OP_UD : OP_PRIV; return;
    case 0x02: i->op = OP_LAR; return;
    case 0x03: i->op = OP_LSL; return;
    case 0x06: case 0x08: case 0x09: case 0x20: case 0x21: case 0x22: case 0x23: case 0x30: case 0x32: case 0x33: case 0x35:
        i->op = OP_PRIV; return;
    case 0x04: case 0x05: case 0x07: case 0x0a: case 0x0b: case 0x0c: case 0x0e: case 0x0f: case 0x24: case 0x25: case 0x26: case 0x27:
    case 0x34: case 0x36: case 0x37: case 0x39: case 0x3b: case 0x3c: case 0x3d: case 0x3e: case 0x78: case 0x79: case 0x7a: case 0x7b:
    case 0xa6: case 0xa7: case 0xaa: i->op = OP_UD; return;
    case 0x0d: case 0x18: case 0x19: case 0x1a: case 0x1b: case 0x1c: case 0x1d: case 0x1e: case 0x1f: i->op = OP_NOP; return;
    case 0x31: i->op = OP_RDTSC; return;
    case 0x3f: i->op = OP_HOSTCALL; i->end = 1; return;
    case 0xa0: case 0xa8: i->op = OP_PUSHSEG; i->reg = b == 0xa0 ? SEG_FS : SEG_GS; return;
    case 0xa1: case 0xa9: i->op = OP_POPSEG; i->reg = b == 0xa1 ? SEG_FS : SEG_GS; return;
    case 0xa2: i->op = OP_CPUID; return;
    case 0xa3: i->op = OP_BT; i->form = F_RM_R; return;
    case 0xab: i->op = OP_BTS; i->form = F_RM_R; return;
    case 0xb3: i->op = OP_BTR; i->form = F_RM_R; return;
    case 0xbb: i->op = OP_BTC; i->form = F_RM_R; return;
    case 0xba:
        if (i->reg < 4) { i->op = OP_UD; return; }
        i->op = (u16)(OP_BT + i->reg - 4); i->form = F_RM_I; return;
    case 0xa4: i->op = OP_SHLD; i->form = F_RM_I; i->imm &= 31; return;
    case 0xa5: i->op = OP_SHLD; i->form = F_RM_CL; return;
    case 0xac: i->op = OP_SHRD; i->form = F_RM_I; i->imm &= 31; return;
    case 0xad: i->op = OP_SHRD; i->form = F_RM_CL; return;
    case 0xae: i->op = OP_SSE; if (i->mem && (i->reg == 1 || i->reg == 2)) i->end = 1; return;      /* 换了 MXCSR：回到主循环看有没有打开异常 */
    case 0xaf: i->op = OP_IMUL2; return;
    case 0xb0: case 0xb1: i->op = OP_CMPXCHG; i->sz = (u8)w; return;
    case 0xb2: case 0xb4: case 0xb5: i->op = i->mem ? OP_LSEG : OP_UD; return;
    case 0xb6: case 0xb7: i->op = OP_MOVZX; return;
    case 0xbe: case 0xbf: i->op = OP_MOVSX; return;
    case 0xb8: i->op = i->rep == 0xf3 ? OP_POPCNT : OP_UD; return;
    case 0xb9: i->op = OP_UD; return;
    case 0xbc: i->op = OP_BSF; return;
    case 0xbd: i->op = OP_BSR; return;
    case 0xc0: case 0xc1: i->op = OP_XADD; i->sz = (u8)w; return;
    case 0xc3: i->op = i->mem && !i->p66 && !i->rep ? OP_MOVNTI : OP_UD; return;
    case 0xc7: i->op = i->mem && i->reg == 1 ? OP_CMPXCHG8B : OP_UD; return;
    case 0xc8: case 0xc9: case 0xca: case 0xcb: case 0xcc: case 0xcd: case 0xce: case 0xcf:
        i->op = OP_BSWAP; reg_rm(i, b & 7); return;
    case 0xff: i->op = OP_UD; return;
    }
    i->op = OP_SSE;
}

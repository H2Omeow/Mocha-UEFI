import struct, sys, bisect
from pathlib import Path
from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
from capstone.arm import *
class PE:
    def __init__(s, path):
        b = s.b = Path(path).read_bytes(); o = struct.unpack_from('<I', b, 60)[0]; s.opt = o + 24
        n, = struct.unpack_from('<H', b, o + 6); so = s.opt + struct.unpack_from('<H', b, o + 20)[0]
        s.base, = struct.unpack_from('<I', b, s.opt + 28); s.sec = []
        for i in range(n):
            q = so + 40 * i; vs, va, rs, ro = struct.unpack_from('<IIII', b, q + 8); s.sec.append((b[q:q+8].rstrip(b'\0').decode(), va, vs, ro, rs))
        d = lambda k: struct.unpack_from('<II', b, s.opt + 96 + 8 * k)
        s.names = {}
        va, _ = d(1)
        while va:
            olt, _, _, nm, iat = struct.unpack_from('<5I', b, s.off(va))
            if not nm: break
            i = 0
            while True:
                t, = struct.unpack_from('<I', b, s.off((olt or iat) + 4 * i))
                if not t: break
                s.names[iat + 4 * i] = (s.cstr(t + 2) if not t >> 31 else f'#{t & 0xffff}'); i += 1
            va += 20
        va, size = d(3); s.fun = []
        for i in range(0, size, 8):
            a, u = struct.unpack_from('<II', b, s.off(va + i))
            if not a: continue
            f = u & 3; ln = (u >> 2 & 0x7ff) * 2 if f else (struct.unpack_from('<I', b, s.off(u))[0] & 0x3ffff) * 2
            s.fun.append((a & ~1, ln))
        s.fun.sort(); s.start = [f[0] for f in s.fun]
        s.md = Cs(CS_ARCH_ARM, CS_MODE_THUMB); s.md.detail = True
        ev, es = d(0); s.exp = {}
        if ev:
            _, _, _, _, _, nf, nn, fa, na, oa = struct.unpack_from('<IIHHIIIIIII', b, s.off(ev))[0:10] if False else (0,)*10
    def off(s, va):
        for n, a, vs, ro, rs in s.sec:
            if a <= va < a + max(vs, rs): return va - a + ro
        raise KeyError(hex(va))
    def cstr(s, va):
        o = s.off(va); return s.b[o:s.b.index(b'\0', o)].decode('latin1')
    def u32(s, va):
        return struct.unpack_from('<I', s.b, s.off(va))[0]
    def body(s, i):
        a, ln = s.fun[i]; return list(s.md.disasm(s.b[s.off(a):s.off(a) + ln], a))
    def of(s, va):
        i = bisect.bisect_right(s.start, va) - 1; return i
    def text(s, i, mark=()):
        """annotated listing of function i"""
        low, out = {}, []
        for x in s.body(i):
            note = ''; ops = x.operands
            if x.id == ARM_INS_MOVW: low[ops[0].reg] = ops[1].imm
            elif x.id in (ARM_INS_MOV, ) and len(ops) == 2 and ops[1].type == ARM_OP_IMM: low[ops[0].reg] = ops[1].imm & 0xffffffff
            elif x.id == ARM_INS_MOVT and ops[0].reg in low: low[ops[0].reg] = low[ops[0].reg] & 0xffff | ops[1].imm << 16; note = s.name(low[ops[0].reg])
            elif x.id == ARM_INS_LDR and len(ops) == 2 and ops[1].type == ARM_OP_MEM:
                if ops[1].mem.base == ARM_REG_PC:
                    v = s.u32((x.address + 4 & ~3) + ops[1].mem.disp); low[ops[0].reg] = v; note = '= ' + s.name(v)
                else:
                    if ops[1].mem.base in low and not ops[1].mem.index:
                        t = low[ops[1].mem.base] + ops[1].mem.disp - s.base; note = '; [' + s.names.get(t, hex(t & 0xffffffff)) + ']'
                    low.pop(ops[0].reg, None)
            elif x.id in (ARM_INS_BL, ARM_INS_B, ARM_INS_BLX) and ops and ops[0].type == ARM_OP_IMM: note = s.sub(ops[0].imm)
            out.append(f"{'>>' if x.address in mark else '  '}{x.address:6x}  {x.mnemonic:8s} {x.op_str:32s} {note}")
        return out
    def sub(s, t):
        """a call target; import stubs by name"""
        try:
            k = list(s.md.disasm(s.b[s.off(t):s.off(t) + 12], t))[:3]
            if [y.id for y in k][:2] == [ARM_INS_MOVW, ARM_INS_MOVT]:
                v = (k[0].operands[1].imm | k[1].operands[1].imm << 16) - s.base
                if v in s.names: return '-> ' + s.names[v]
        except Exception: pass
        return f'-> sub_{t:x}'
    def name(s, v):
        r = v - s.base; return hex(v) + (f' [{s.names[r]}]' if r in s.names else '')
    def const(s, want):
        for i in range(len(s.fun)):
            low = {}
            for x in s.body(i):
                ops = x.operands; v = None
                if x.id == ARM_INS_MOVW or (x.id == ARM_INS_MOV and len(ops) == 2 and ops[1].type == ARM_OP_IMM): low[ops[0].reg] = v = ops[1].imm & 0xffffffff
                elif x.id == ARM_INS_MOVT and ops[0].reg in low: v = low[ops[0].reg] = low[ops[0].reg] & 0xffff | ops[1].imm << 16
                elif x.id == ARM_INS_LDR and len(ops) == 2 and ops[1].type == ARM_OP_MEM and ops[1].mem.base == ARM_REG_PC:
                    try: v = s.u32((x.address + 4 & ~3) + ops[1].mem.disp)
                    except KeyError: pass
                if v == want: yield i, x.address
B = 'build/win15035-idle-check.3nBYD9X5/'

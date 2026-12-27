import struct, sys
import pefile
from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
class PE:
    def __init__(s, path):
        s.pe = pefile.PE(path); s.base = s.pe.OPTIONAL_HEADER.ImageBase; s.img = s.pe.get_memory_mapped_image()
        s.imp = {}
        for d in getattr(s.pe, 'DIRECTORY_ENTRY_IMPORT', []):
            for i in d.imports: s.imp[i.address] = (d.dll.decode() + '!' + (i.name.decode() if i.name else '#%d' % i.ordinal))
        for d in getattr(s.pe, 'DIRECTORY_ENTRY_DELAY_IMPORT', []):
            for i in d.imports: s.imp[i.address] = (d.dll.decode() + '!' + (i.name.decode() if i.name else '#%d' % i.ordinal))
        s.exp = {}
        for e in getattr(getattr(s.pe, 'DIRECTORY_ENTRY_EXPORT', None), 'symbols', []) or []:
            s.exp[s.base + (e.address & ~1)] = e.name.decode() if e.name else '#%d' % e.ordinal
        s.md = Cs(CS_ARCH_ARM, CS_MODE_THUMB); s.md.detail = False
        s.funcs = sorted(s.base + (struct.unpack_from('<I', s.img, o)[0] & ~1) for o in range(s.pe.OPTIONAL_HEADER.DATA_DIRECTORY[3].VirtualAddress, s.pe.OPTIONAL_HEADER.DATA_DIRECTORY[3].VirtualAddress + s.pe.OPTIONAL_HEADER.DATA_DIRECTORY[3].Size, 8))
    def word(s, a): return struct.unpack_from('<I', s.img, a - s.base)[0]
    def wstr(s, a, n=80):
        o = a - s.base; out = ''
        while len(out) < n:
            c = struct.unpack_from('<H', s.img, o)[0]
            if c == 0: break
            if not 32 <= c < 127: return None
            out += chr(c); o += 2
        return out if len(out) > 2 else None
    def cstr(s, a, n=100):
        o = a - s.base; e = s.img.find(b'\0', o, o + n)
        if e < 0: return None
        b = s.img[o:e]
        return b.decode() if len(b) > 3 and all(32 <= c < 127 for c in b) else None
    def fstart(s, a):
        import bisect
        i = bisect.bisect_right(s.funcs, a) - 1
        return s.funcs[i], (s.funcs[i + 1] if i + 1 < len(s.funcs) else a + 0x1000)
    def note(s, v):
        if v in s.imp: return s.imp[v]
        if s.base <= v < s.base + len(s.img) - 4:
            t = s.wstr(v) or s.cstr(v)
            if t: return repr(t)
            if (v & ~1) in s.exp: return 'exp ' + s.exp[v & ~1]
        return ''
    def dis(s, a, end=None, limit=4000):
        f, e = s.fstart(a)
        end = end or e; regs = {}; out = []
        for i in s.md.disasm(bytes(s.img[a - s.base:end - s.base]), a):
            t = f'{i.address:08x} {i.mnemonic:8} {i.op_str}'
            ops = i.op_str.split(', ')
            if i.mnemonic in ('movw', 'mov.w') and len(ops) == 2 and ops[1].startswith('#'): regs[ops[0]] = int(ops[1][1:], 0)
            elif i.mnemonic == 'movt' and ops[0] in regs:
                regs[ops[0]] = (regs[ops[0]] & 0xffff) | int(ops[1][1:], 0) << 16; n = s.note(regs[ops[0]]); t += f'   ; ={regs[ops[0]]:08x} {n}'
            elif i.mnemonic.startswith('ldr') and '[pc' in i.op_str:
                try:
                    off = int(i.op_str.split('#')[1].rstrip(']'), 0); v = s.word(((i.address + 4) & ~3) + off); n = s.note(v); t += f'   ; ={v:08x} {n}'
                except Exception: pass
            out.append(t)
            if len(out) >= limit: break
        return out
    def refs(s, target):
        """functions whose movw/movt pair or literal loads target"""
        hits = []
        for sec in s.pe.sections:
            if not sec.Characteristics & 0x20000000: continue
            a = s.base + sec.VirtualAddress; data = bytes(s.img[sec.VirtualAddress:sec.VirtualAddress + sec.Misc_VirtualSize])
            for o in range(0, len(data) - 8, 2):
                h1, h2, h3, h4 = struct.unpack_from('<4H', data, o)
                if (h1 & 0xfbf0) == 0xf240 and (h3 & 0xfbf0) == 0xf2c0 and (h2 >> 8 & 15) == (h4 >> 8 & 15):
                    im = lambda x, y: (x & 15) << 12 | (x >> 10 & 1) << 11 | (y >> 12 & 7) << 8 | (y & 0xff)
                    if im(h1, h2) | im(h3, h4) << 16 == target: hits.append(a + o)
        return hits
    def find_w(s, text):
        b = text.encode('utf-16le') + b'\0\0'; o = -1; r = []
        while True:
            o = s.img.find(b, o + 1)
            if o < 0: return r
            r.append(s.base + o)

"""functions of an ARM COFF import/static library: name, relocations, listing"""
import struct, sys
from pathlib import Path
from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
b = Path(sys.argv[1]).read_bytes(); want = sys.argv[2:]
assert b[:8] == b'!<arch>\n'; o = 8; longn = b''
md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
while o < len(b):
    h = b[o:o+60]; size = int(h[48:58]); d = b[o+60:o+60+size]; nm = h[:16].decode().strip(); o += 60 + size + (size & 1)
    if nm == '//': longn = d; continue
    if nm.startswith('/') and nm[1:].isdigit(): nm = longn[int(nm[1:]):].split(b'\0')[0].decode()
    if len(d) < 20 or struct.unpack_from('<H', d)[0] != 0x1c4: continue
    _, ns, ts, sp, nsy, oh, ch = struct.unpack_from('<HHIIIHH', d); strs = sp + 18 * nsy; syms = []; i = 0
    def sname(q):
        return d[q:q+8].rstrip(b'\0').decode('latin1') if d[q:q+4] != b'\0\0\0\0' else d[strs+struct.unpack_from('<I', d, q+4)[0]:].split(b'\0')[0].decode('latin1')
    while i < nsy:
        q = sp + 18 * i; val, sec, ty, cl, aux = struct.unpack_from('<IhHBB', d, q + 8); syms.append((sname(q), val, sec, cl)); syms += [None] * aux; i += 1 + aux
    for k in range(ns):
        q = 20 + oh + 40 * k; name = d[q:q+8].rstrip(b'\0').decode(); rs, ro, rel, _, nr = struct.unpack_from('<IIIIH', d, q + 16)
        here = [(s[1], s[0]) for s in syms if s and s[2] == k + 1 and s[3] == 2]
        if not here or not name.startswith('.text'): continue
        if not want: print(nm.split('\\')[-1], name, rs, here); continue
        if not any(w in n for _, n in here for w in want): continue
        r = {struct.unpack_from('<I', d, rel + 10 * j)[0]: syms[struct.unpack_from('<I', d, rel + 10 * j + 4)[0]][0] for j in range(nr)}
        print('====', nm.split('\\')[-1], name, here, rs)
        code = d[ro:ro+rs]
        for x in md.disasm(code, 0): print(f"  {x.address:4x}  {x.mnemonic:8s} {x.op_str:30s} {r.get(x.address, '')}")
        print('  literals:', {hex(a): (r.get(a) or hex(struct.unpack_from('<I', code, a)[0])) for a in range(0, rs - 3, 4) if a in r or struct.unpack_from('<I', code, a)[0] >> 28 == 0xc})

#!/usr/bin/python3
"""反汇编 ARM32（Thumb-2）系统 DLL：armdis.py DLL 导出名或十六进制RVA [条数]"""
import struct
import sys
import capstone

d = open(sys.argv[1], 'rb').read()
pe = struct.unpack('<I', d[60:64])[0]
ns, opt = struct.unpack('<H', d[pe + 6:pe + 8])[0], struct.unpack('<H', d[pe + 20:pe + 22])[0]
secs = [struct.unpack('<8sIIII', d[pe + 24 + opt + 40 * k:pe + 48 + opt + 40 * k]) for k in range(ns)]


def off(r):
    return next(r - va + ro for _, vs, va, rs, ro in secs if va <= r < va + max(vs, rs))


def u32(r):
    return struct.unpack('<I', d[off(r):off(r) + 4])[0]


x = u32_at = struct.unpack('<I', d[pe + 24 + 96:pe + 24 + 100])[0]
nn, af, an, ao = u32(x + 24), u32(x + 28), u32(x + 32), u32(x + 36)
names = {}
for k in range(nn):
    p = off(u32(an + 4 * k))
    o = struct.unpack('<H', d[off(ao + 2 * k):off(ao + 2 * k) + 2])[0]
    names[d[p:d.index(b'\0', p)].decode()] = u32(af + 4 * o)
back = {v & ~1: k for k, v in names.items()}
r = names[sys.argv[2]] if sys.argv[2] in names else int(sys.argv[2], 16)
left = int(sys.argv[3]) if len(sys.argv) > 3 else 80
r &= ~1
for i in capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB).disasm(d[off(r):off(r) + left * 4], r):
    note = ''
    if '#0x' in i.op_str and i.mnemonic.startswith('b'):
        t = int(i.op_str.split('#')[-1], 16)
        note = '  ; ' + back.get(t, '') if t in back else ''
    elif i.mnemonic.startswith('ldr') and '[pc' in i.op_str:
        note = f'  ; ={u32((i.address + 4 & ~3) + int(i.op_str.split("#")[-1].rstrip("]"), 16)):#x}'
    print(f'{i.address:x}  {i.mnemonic} {i.op_str}{note}')
    left -= 1
    if not left:
        break

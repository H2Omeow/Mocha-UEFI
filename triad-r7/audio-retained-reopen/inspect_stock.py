#!/usr/bin/python3 -B
"""Inspect pinned, ordinary audio DLL code/data without exporting the DLLs."""
import re
import runpy
import struct
import sys
from pathlib import Path

import capstone

ABI = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'audio-host-decision/inputs.py'))


def main():
    mod, *requests = sys.argv[1:]
    m = ABI['dll']({'mm':'MMDevAPI.dll', 'builder':'AudioEndpointBuilder.dll', 'crt':'msvcrt.dll'}[mod])
    d = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
    imp = {v-m.base: k.decode() for k,v in m.imports.items()}
    exp = {v-m.base: k.decode() for k,v in m.exports.items()}
    def label(v):
        n = v-m.base
        return (hex(n)+':'+(imp.get(n) or exp.get(n) or '')) if 0 <= n < m.size else hex(v)
    for param in requests:
        op, *rest = param.split(':')
        n = int(rest[0],16)
        count = int(rest[1],16) if len(rest)>1 else 1
        if op=='x':
            print('xrefs '+hex(n),[hex(k.start()) for k in re.finditer(re.escape(struct.pack('<I',m.base+n)), m.image)])
        elif op=='w':
            for j,v in enumerate(m.words(n,count)): print(f'{n+4*j:05x} {label(v)}')
        elif op=='u':
            lo=m.image[n:n+2*count]; print(hex(n),lo.decode('utf-16-le',errors='backslashreplace').partition(chr(0))[0])
        elif op=='i': print(hex(n),imp.get(n) or exp.get(n))
        elif op=='d':
            for i in d.disasm(m.image[n:n+count],n):
                text=i.op_str
                if i.mnemonic.startswith('ldr') and (v:=re.search(r'\[pc, #(0x[\da-f]+|\d+)\]',text)):
                    addr=((i.address+4)&~3)+int(v[1],0); text+=' ; '+hex(addr)+'='+label(m.words(addr)[0])
                print(f'{i.address:05x} {i.mnemonic:8} {text}')
        else: raise ValueError(op)


if __name__ == '__main__':
    main()

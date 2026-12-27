#!/usr/bin/env python3
"""反汇编 PE 的一段：pedis.py FILE RVA [字节数] [--x86]"""
import sys
import capstone
import pefile
pe = pefile.PE(sys.argv[1], fast_load=True)
rva = int(sys.argv[2], 16)
size = int(sys.argv[3], 0) if len(sys.argv) > 3 and sys.argv[3][0] != '-' else 64
x86 = '--x86' in sys.argv or pe.FILE_HEADER.Machine == 0x14c
md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32) if x86 else capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
md.skipdata = True
base = pe.OPTIONAL_HEADER.ImageBase
for i in md.disasm(pe.get_data(rva, size), base + rva):
    print(f'{i.address - base:06x}  {i.bytes.hex():<20} {i.mnemonic} {i.op_str}')

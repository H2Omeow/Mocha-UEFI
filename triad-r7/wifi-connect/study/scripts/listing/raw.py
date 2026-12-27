"""linear listing of a range"""
from pearm import *
import sys
p = PE(B + (sys.argv[1] + '.sys')); a, n = int(sys.argv[2], 16), int(sys.argv[3], 16)
for x in p.md.disasm(p.b[p.off(a):p.off(a) + n], a):
    note = ''
    if x.id == ARM_INS_LDR and len(x.operands) == 2 and x.operands[1].type == ARM_OP_MEM and x.operands[1].mem.base == ARM_REG_PC:
        v = p.u32((x.address + 4 & ~3) + x.operands[1].mem.disp); note = '= ' + p.name(v)
    print(f'{x.address:x}  {x.mnemonic:8} {x.op_str:36} {note}')

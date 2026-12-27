#!/usr/bin/env python3
"""把 diff seq 种子 1 打印的翻译结果反汇编出来看：jitdis.py 种子 [x]（x = 带 SSE 的序列）"""
import subprocess, sys, capstone
out = subprocess.run(['qemu-arm-static', 'build/host/diff-arm', 'x' if len(sys.argv) > 2 else 'seq', sys.argv[1], '1'], capture_output=True, text=True).stdout
arm = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
x86 = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
for line in out.splitlines():
    k, _, t = line.partition(':')
    if k.isdigit():
        code = b''.join(int(h, 16).to_bytes(2, 'little') for h in t.split())
        print(f'--- {k}')
        for i in arm.disasm(code, 0):
            print('     ', i.mnemonic, i.op_str)
    else:
        print(line)
        if line.startswith('种子'):
            for h in line.split('：', 1)[1].split('|'):
                for i in x86.disasm(bytes.fromhex(h.strip()), 0):
                    print('   ', i.mnemonic, i.op_str)
        if line.startswith('后续'):
            for part in line[3:].split('|'):
                for i in x86.disasm(bytes.fromhex(part.strip()), 0):
                    if i.mnemonic == 'int3':
                        break
                    print('   ', i.mnemonic, i.op_str)

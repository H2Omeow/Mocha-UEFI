"""Which functions does the repair change? It compares the machine code of the product with that of the driver on the card.

same_code.py needs nothing but the files of build.py. control/card.sys is the driver on the card without its signature
(receipt.json). A function reaches from its name in the link map to the next name. Addresses move when code gets longer,
so every address becomes a name first: the pointers and the movw/movt pairs that the relocation table lists, and the
targets of branches. All the rest must be the same, instruction by instruction. It ends with an error when anything but
the two functions of reset-fix.patch is different.
"""
import re
import struct
import sys
from pathlib import Path

import pefile
from capstone import CS_ARCH_ARM, CS_GRP_CALL, CS_GRP_JUMP, CS_MODE_THUMB, Cs

OUT = Path(__file__).resolve().parents[2] / 'build/windows-triad-r7/sd-reset-fix-1'
CHANGED = {'MochaCompleteLocked', 'MochaReset'}
MAP_BASE = 0x400000                                             # the link maps count from here


def functions(driver, link_map):
    """{name: its code, one text per instruction or pointer}"""
    pe = pefile.PE(str(OUT / driver))
    image, base, size = pe.get_memory_mapped_image(), pe.OPTIONAL_HEADER.ImageBase, pe.OPTIONAL_HEADER.SizeOfImage
    names = {}
    for line in (OUT / link_map).read_text(errors='replace').splitlines():
        if (m := re.match(r'\s*[0-9a-f]{4}:[0-9a-f]{8}\s+(\S+)\s+([0-9a-f]{8})\s', line)) and int(m[2], 16) > MAP_BASE:
            names.setdefault((int(m[2], 16) - MAP_BASE) & ~1, m[1])
    known = sorted(names)
    moved = {r.rva: r.type for block in pe.DIRECTORY_ENTRY_BASERELOC for r in block.entries if r.type}
    assert set(moved.values()) <= {3, 7}, 'a kind of relocation that this script does not know'

    def name(rva):
        assert known[0] <= rva < size
        at = max(a for a in known if a <= rva & ~1)
        return f'{names[at]}+{rva - at:#x}'

    text = next(s for s in pe.sections if s.Name.startswith(b'.text'))
    end = text.VirtualAddress + text.Misc_VirtualSize
    starts = [a for a in known if text.VirtualAddress <= a < end] + [end]
    decode = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    decode.detail = True
    out = {}
    for start, stop in zip(starts, starts[1:]):
        rows, at = [], start
        while at < stop:
            if moved.get(at) == 3:                              # a pointer
                rows.append('pointer to ' + name(struct.unpack_from('<I', image, at)[0] - base))
                at += 4
                continue
            i = next(decode.disasm(bytes(image[at:stop]), at, 1), None)
            if i is None:                                       # a constant between the functions
                rows.append(bytes(image[at:at + 2]).hex())
                at += 2
                continue
            row = f'{i.mnemonic} {i.op_str}'
            if moved.get(at) == 7:                              # movw and movt load one address
                high = next(decode.disasm(bytes(image[at + 4:stop]), at + 4, 1))
                low, top = (int(x.op_str.split('#')[1], 0) for x in (i, high))
                assert (i.mnemonic, high.mnemonic) == ('movw', 'movt')
                row = f'{i.op_str.split(",")[0]} = {name((top << 16 | low) - base)}'
                at += 4
            elif (i.group(CS_GRP_JUMP) or i.group(CS_GRP_CALL)) and (m := re.search(r'#(0x[0-9a-f]+)$', i.op_str)):
                to = int(m[1], 16)
                row = f'{i.mnemonic} {i.op_str[:m.start()]}' + (f'here+{to - start:#x}' if start <= to < stop else name(to))
            rows.append(row)
            at += i.size
        out[names[start]] = rows
    return out


card, product = functions('control/card.sys', 'control/card.map'), functions('mochasd3.sys', 'mochasd3.map')
different = {n for n in card.keys() | product.keys() if card.get(n) != product.get(n)}
print(len(card), 'functions; the same in both drivers:', len(card.keys() & product.keys() - different))
for n in sorted(different):
    print('changed:', n, len(card.get(n, [])), '->', len(product.get(n, [])), 'instructions')
print('the same, among others:', *(n for n in card if n.startswith('Mocha') and n not in different))
if different != CHANGED:
    sys.exit('FAIL: other functions than those of the patch are different')
print('OK')

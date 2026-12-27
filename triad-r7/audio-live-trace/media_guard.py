"""Compare the ARMNT startup gate in two PE files. Never load or execute a PE.

The reference RVAs below are for the SHA-256-pinned field launcher, not a map
supplied by the replacement. Follow each actual candidate branch. Compare all
instructions including control flow, resolving relocated IAT slots and data.
"""
import capstone as cs
from capstone import arm
import pefile


OLD_MENU = '7be4019c13761a0c2940874c4a4d1ab82f2da42400df0a24e6d0af71b4a202c0'
# Half-open extents in that PE. screen and put are the entire refusal path.
ROUTINES = {0x2172: ('safe_pe', 0x2292), 0x2292: ('screen', 0x22c2),
            0x2d8e: ('same', 0x2e00), 0x2e00: ('word', 0x2e60),
            0x2e60: ('dword', 0x2eb6), 0x2eb6: ('put', 0x2efe)}
REFUSAL = b'REFUSED: expected ARM32 WindowsPE 15035 on X: RAM with offline-all and no automount. No changes.\r\n\0'


def need(test, why):
    if not test:
        raise ValueError('ARMNT entry guard: ' + why)


def opname(i, n=0):
    op = i.operands[n]
    need(op.type == arm.ARM_OP_REG, 'expected register at ' + hex(i.address))
    return i.reg_name(op.reg)


def imm(i, n=-1):
    op = i.operands[n]
    need(op.type == arm.ARM_OP_IMM, 'expected immediate at ' + hex(i.address))
    return op.imm


class Code:
    def __init__(self, pe):
        self.pe = pe
        self.base = pe.OPTIONAL_HEADER.ImageBase
        # No TLS callbacks, CLR entry, exports, delay/bound imports, or other
        # alternate startup machinery in this freestanding console program.
        dirs = {i for i, d in enumerate(pe.OPTIONAL_HEADER.DATA_DIRECTORY) if d.Size or d.VirtualAddress}
        need(dirs == {1, 5, 12}, 'unexpected PE data directories: ' + str(sorted(dirs)))
        need(all(s.Characteristics & 0xa0000000 != 0xa0000000 for s in pe.sections), 'writable executable section')
        self.iat = {}
        dlls = set()
        for d in pe.DIRECTORY_ENTRY_IMPORT:
            dll = d.dll.decode('ascii').lower()
            need(dll not in dlls, 'duplicate import descriptor: ' + dll)
            dlls.add(dll)
            for s in d.imports:
                need(s.name and s.address not in self.iat, 'ordinal import or aliased IAT slot')
                self.iat[s.address] = (dll, s.name.decode('ascii'))
        need(len(self.iat) == len(set(self.iat.values())), 'duplicate named import')
        self.relocs = {e.rva for block in pe.DIRECTORY_ENTRY_BASERELOC for e in block.entries if e.type == 7}
        self.eng = cs.Cs(cs.CS_ARCH_ARM, cs.CS_MODE_THUMB)
        self.eng.detail = True

    def section(self, rva, n=1):
        s = self.pe.get_section_by_rva(rva)
        need(s is not None and n > 0 and rva + n <= s.VirtualAddress + s.Misc_VirtualSize,
             'range outside section at ' + hex(rva))
        return s

    def code(self, rva, n):
        name = self.section(rva, n).Name.rstrip(b'\0')
        need(name == b'.text', 'code outside .text')
        return list(self.eng.disasm(self.pe.get_data(rva, n), rva))

    def ro(self, va, n):
        rva = va - self.base
        s = self.section(rva, n)
        need(s.Name.rstrip(b'\0') == b'.rdata' and not s.Characteristics & 0x80000000, 'data outside read-only section')
        b = self.pe.get_data(rva, n)
        need(len(b) == n, 'short constant')
        return b


def mov32(pair):
    low, high = pair
    reg = opname(low)
    need(low.mnemonic == 'movw' and high.mnemonic == 'movt' and opname(high) == reg, 'not a MOV32T pair')
    return reg, imm(low) | (imm(high) << 16)


def same_target(old, a, new, b):
    if a in old.iat:
        need(new.iat.get(b) == old.iat[a], 'relocated import changed: ' + str(old.iat[a]))
        return
    x, y = a - old.base, b - new.base
    s = old.section(x)
    if s.Name.rstrip(b'\0') == b'.data':  # only put's process-private good_io flag
        need(a == 0x40b008 and new.section(y).Name.rstrip(b'\0') == b'.data' and
             old.pe.get_data(x, 1) == new.pe.get_data(y, 1), 'not the private refusal I/O flag')
        return
    # All remaining relocated constants in the pinned graph are UTF-16Z.
    data = old.ro(a, min(1024, s.VirtualAddress + s.Misc_VirtualSize - x))
    end = next((i + 2 for i in range(0, len(data) - 1, 2) if data[i:i+2] == b'\0\0'), None)
    need(end and end > 2 and new.ro(b, end) == data[:end], 'gate string differs at ' + hex(a))


def compare_routine(old, new, a, b, seen):
    name, end = ROUTINES[a]
    if a in seen:
        need(seen[a] == b, 'ambiguous ' + name + ' target')
        return
    need(b not in seen.values(), 'two different routines share an entry')
    seen[a] = b
    left, right = old.code(a, end-a), new.code(b, end-a)
    need(left and right and len(left) == len(right) and left[-1].address + left[-1].size == end,
         'changed or incomplete ' + name)
    j = 0
    while j < len(left):
        x, y = left[j], right[j]
        need(x.address - a == y.address - b and x.size == y.size and x.mnemonic == y.mnemonic,
             'changed instruction in ' + name + ' at +' + hex(x.address-a))
        if x.address in old.relocs:
            need(y.address in new.relocs and j+1 < len(left), 'missing MOV32T relocation')
            r, va = mov32(left[j:j+2]); t, vb = mov32(right[j:j+2])
            need(r == t, 'changed relocated target register')
            same_target(old, va, new, vb)
            j += 2
            continue
        need(y.address not in new.relocs, 'unapproved relocated instruction')
        if (x.group(cs.CS_GRP_JUMP) or x.group(cs.CS_GRP_CALL)) and x.operands[-1].type == arm.ARM_OP_IMM:
            t, u = imm(x), imm(y)
            need(x.op_str.split(',')[:-1] == y.op_str.split(',')[:-1], 'different conditional branch operands')
            if a <= t < end:
                need(t-a == u-b, 'changed in-function branch')
            else:
                need(t in ROUTINES, 'reference branches outside reviewed graph: ' + hex(t))
                compare_routine(old, new, t, u, seen)
        else:
            need(bytes(x.bytes) == bytes(y.bytes), 'changed instruction semantics at ' + hex(y.address))
        j += 1


def entry(old, new):
    rva = new.pe.OPTIONAL_HEADER.AddressOfEntryPoint & ~1
    code = new.code(rva, 192)
    n = 0
    # No calls, import access, other branch or global write before safe_pe.
    while n < len(code) and code[n].mnemonic != 'bl':
        i = code[n]; op = i.mnemonic.removesuffix('.w')
        need(op == 'push' or (op == 'add' and i.op_str.startswith('fp, sp, #')) or
             (op == 'mov' and i.op_str == 'fp, sp') or (op == 'sub' and i.op_str.startswith('sp, sp, #')),
             'non-prologue instruction before safe_pe: ' + i.mnemonic + ' ' + i.op_str)
        n += 1
    need(n < len(code), 'missing safe_pe call')
    seen = {}; guard_call = code[n].address
    compare_routine(old, new, 0x2172, imm(code[n]), seen)
    n += 1; regs = {}; compared = False

    def move(i):
        if i.mnemonic not in ('movw', 'movt', 'movs', 'mov.w') or i.operands[-1].type != arm.ARM_OP_IMM:
            return False
        r = opname(i)
        need(r not in ('sp', 'pc'), 'unexpected control register')
        if i.mnemonic == 'movt':
            need(isinstance(regs.get(r), int), 'uninitialized movt')
            regs[r] = (regs[r] & 0xffff) | (imm(i) << 16)
        else:
            regs[r] = imm(i)
        return True

    while n < len(code):
        i = code[n]; n += 1
        if i.mnemonic == 'cbnz' and opname(i) == 'r0' or i.mnemonic == 'bne' and compared:
            passed = imm(i)
            break
        if i.mnemonic == 'cmp' and opname(i) == 'r0' and imm(i) == 0:
            compared = True
            continue
        need(i.mnemonic in ('movw','movt') and opname(i) != 'r0' and move(i), 'guard result is not the startup gate')
    else:
        raise ValueError('missing conditional after safe_pe')
    printed = exited = False
    while n < len(code) and code[n].address < passed:
        i = code[n]; n += 1
        if move(i):
            continue
        if i.mnemonic in ('ldr', 'ldr.w'):
            op = i.operands[-1]
            need(op.type == arm.ARM_OP_MEM and not op.mem.index and op.mem.disp == 0 and not i.writeback,
                 'unexpected refusal-path load')
            slot = regs.get(i.reg_name(op.mem.base))
            need(slot in new.iat and opname(i) not in ('sp', 'pc'), 'unexpected refusal-path pointer')
            regs[opname(i)] = new.iat[slot]
        elif i.mnemonic == 'bl' and not printed:
            need(new.ro(regs.get('r0', 0), len(REFUSAL)) == REFUSAL, 'wrong refusal text')
            compare_routine(old, new, 0x2292, imm(i), seen)
            printed = True
            for k in ('r0','r1','r2','r3','ip','lr'):
                regs.pop(k, None)
        else:
            need(i.mnemonic == 'blx' and printed and regs.get(opname(i)) == ('kernel32.dll','ExitProcess') and
                 regs.get('r0') == 2 and i.address+i.size == passed, 'refusal path does not terminate at ExitProcess(2)')
            exited = True
    need(printed and exited and set(seen) == set(ROUTINES) and n < len(code) and code[n].address == passed,
         'incomplete startup dominance proof')
    return dict(entry_rva=hex(rva), safe_pe_call_rva=hex(guard_call), guarded_continuation_rva=hex(passed),
                refusal_exit=2, matched_routines={ROUTINES[a][0]:hex(b) for a,b in sorted(seen.items())},
                no_alternate_pe_entry=True)


def inspect(reference, candidate):
    from hashlib import sha256
    need(sha256(reference).hexdigest() == OLD_MENU, 'wrong control launcher')
    with pefile.PE(data=reference) as a, pefile.PE(data=candidate) as b:
        return entry(Code(a), Code(b))

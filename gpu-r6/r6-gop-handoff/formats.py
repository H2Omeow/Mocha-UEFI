"""Narrow readers for known little-endian ARM ELF32 REL objects and FDT v17."""
from struct import unpack_from


def require(condition, why):
    if not condition:
        raise ValueError(why)


def span(data, pos, count):
    require(0 <= pos <= len(data) and 0 <= count <= len(data) - pos, 'span outside input')
    return data[pos:pos + count]


def cstring(data, ofs):
    require(0 <= ofs < len(data), 'string outside input')
    return data[ofs:data.index(b'\0', ofs)].decode('ascii')


def fdt_nodes(blob):
    magic, total, off, strings, _, version, compat, _, nstr, nstruct = unpack_from('>10I', blob)
    require((magic, total, version) == (0xd00dfeed, len(blob), 17) and compat <= 17, 'bad FDT header')
    names = span(blob, strings, nstr)
    data = span(blob, off, nstruct)
    ofs, stack, nodes = 0, [], {}
    while ofs < len(data):
        tag, = unpack_from('>I', data, ofs)
        ofs += 4
        if tag == 1:
            name = cstring(data, ofs)
            ofs = (ofs + len(name) + 4) & ~3
            stack.append(name)
            path = '/'.join(stack) or '/'
            require(path not in nodes, 'duplicate FDT node')
            nodes[path] = {}
        elif tag == 3:
            size, nameoff = unpack_from('>2I', data, ofs)
            label = cstring(names, nameoff)
            props = nodes['/'.join(stack) or '/']
            require(label not in props, 'duplicate FDT property')
            props[label] = span(data, ofs + 8, size)
            ofs = (ofs + 8 + size + 3) & ~3
        elif tag == 2:
            stack.pop()
        elif tag == 4:
            pass
        elif tag == 9:
            require(not stack and ofs == len(data), 'unexpected end of FDT')
            return nodes
        else:
            raise ValueError('unknown FDT token')
    raise ValueError('no end of FDT')


def arm_branch(pc, word):
    require((word >> 25) & 7 == 5, 'not ARM immediate B/BL')
    off = word & 0xffffff
    return (pc + 8 + ((off ^ 0x800000) - 0x800000) * 4) & 0xffffffff


class ArmObject:
    def __init__(self, raw):
        self.raw = raw
        require(raw[:7] == b'\x7fELF\x01\x01\x01', 'not 32-bit LE ELF')
        etype, machine, _, _, _, off, _, _, _, _, step, n, strs = unpack_from('<HHIIIIIHHHHHH', raw, 16)
        require((etype, machine, step) == (1, 40, 40), 'not ARM relocatable')
        self.sh = [unpack_from('<10I', raw, off + i * step) for i in range(n)]
        self.names = [cstring(self.section(strs), s[0]) for s in self.sh]
        syms = [i for i, s in enumerate(self.sh) if s[1] == 2]
        require(len(syms) == 1, 'need one ELF SHT_SYMTAB')
        self.symtab = syms[0]
        sh = self.sh[self.symtab]
        require(sh[9] == 16, 'bad ELF symbol size')
        names = self.section(sh[6])
        self.syms = []
        for off in range(sh[4], sh[4] + sh[5], 16):
            name, val, size, info, _, idx = unpack_from('<IIIBBH', raw, off)
            self.syms.append((cstring(names, name), val, size, info & 15, idx))

    def section(self, idx):
        s = self.sh[idx]
        return span(self.raw, s[4], s[5])

    def compare(self, name, image, nm):
        selected = [s for s in self.syms if s[0] == name and s[2] and s[3] == 2]
        require(len(selected) == 1, 'missing/ambiguous object function: ' + name)
        _, start, size, _, idx = selected[0]
        expected = bytearray(span(self.section(idx), start, size))
        address = nm[name]
        actual = image(address, size)
        branches, unresolved, resolved = [], [], 0
        for i, sh in enumerate(self.sh):
            if sh[1] != 9 or sh[7] != idx:
                continue
            require(sh[9] == 8 and sh[6] == self.symtab, 'unexpected relocation table')
            table = self.section(i)
            for pos in range(0, len(table), 8):
                ro, rinfo = unpack_from('<II', table, pos)
                if not start <= ro < start + size:
                    continue
                p = ro - start
                kind, si = rinfo & 255, rinfo >> 8
                label, val, _, typ, sidx = self.syms[si]
                section = self.names[sidx] if 0 < sidx < len(self.sh) else ''
                sym = label or section.split('.', 2)[-1]
                old, = unpack_from('<I', expected, p)
                new, = unpack_from('<I', actual, p)
                if kind in (28, 29):  # R_ARM_CALL / R_ARM_JUMP24
                    require(sym in nm, f'{name}: no final branch target {sym!r}')
                    require((old ^ new) >> 24 == 0, f'{name}: changed ARM branch opcode')
                    require(arm_branch(address + p, new) == (nm[sym] + arm_branch(0, old)) & 0xffffffff,
                            f'{name}+{p:#x}: branch not to {sym}')
                    branches.append(sym)
                elif kind == 2:  # R_ARM_ABS32; string merging can change pool addresses
                    if sym in nm:
                        require(new == (nm[sym] + old) & 0xffffffff, f'{name}+{p:#x}: pointer not to {sym}')
                        resolved += 1
                    elif 'str1.' in section:
                        text = cstring(self.section(sidx), old + val).encode('ascii') + b'\0'
                        require(image(new, len(text)) == text, f'{name}+{p:#x}: string mismatch')
                        resolved += 1
                    else:
                        unresolved.append(f'+{p:#x}:{label or section}')
                else:
                    raise ValueError(f'{name}: unsupported relocation {kind}')
                expected[p:p + 4] = actual[p:p + 4]
        require(expected == actual, name + ': mismatch outside relocation words')
        return {'link_va': hex(address), 'bytes': size, 'branch_targets': branches,
                'verified_absolute_relocations': resolved, 'unchecked_absolute_relocations': unresolved}

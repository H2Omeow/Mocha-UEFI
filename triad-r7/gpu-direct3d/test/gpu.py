"""The other end of the driver: reads its command words as the GK20A does, and complains about everything the chip would not
take. What moves memory is done as well: uploads, copies, clears, constants, fences. Nothing is drawn: that needs the chip.

The names of the commands are those of NVIDIA's own published headers, in Mesa's src/nouveau/headers/nvidia/classes."""
import re
import struct

import header

CLASSES = {0xa297: 'cla297', 0xa0c0: 'cla0c0', 0x902d: 'cl902d', 0xa040: 'cla040', 0xa0b5: 'cla0b5'}
HOST = 'cla06f'
# registers with an address in two halves whose lower half has another name, or that are more than an address
GOB = [(x // 32) * 256 + (y // 2) * 64 + (x % 32 // 16) * 32 + (y % 2) * 16 for y in range(8) for x in range(0, 64, 16)]


class Wrong(Exception):
    pass


def methods(path):
    one, many = {}, []
    for line in path.read_text(errors='replace').splitlines():
        m = re.match(r'#define NV[0-9A-F]{4}_(\w+)\s+\(?0x([0-9a-fA-F]+)\)?\s*(/\*.*)?$', line)
        if m and int(m[2], 16) < 0x4000 and not int(m[2], 16) & 3:
            # values of fields look the same but are written with eight digits, and their names go on after a method's name
            if len(m[2]) == 4 or (len(m[2]) == 8 and not any(m[1].startswith(n + '_') for n in one)):
                one.setdefault(m[1], int(m[2], 16))
            continue
        m = re.match(r'#define NV[0-9A-F]{4}_(\w+)\((\w)\)\s+\(0x([0-9a-fA-F]+)\+\(\w\)\*(\d+|0x[0-9a-fA-F]+)\)', line)
        if m:
            many.append((int(m[3], 16), int(m[4], 0), m[1]))
        m = re.match(r'#define NV[0-9A-F]{4}_(\w+)\((\w),(\w)\)\s+\(0x([0-9a-fA-F]+)\+\(\w\)\*(\d+|0x[0-9a-fA-F]+)\+\(\w\)\*(\d+|0x[0-9a-fA-F]+)\)', line)
        if m:
            many.append((int(m[4], 16), int(m[5], 0), m[1]))
            many.append((int(m[4], 16), int(m[6], 0), m[1]))
    table = {}
    for base, step, name in sorted(many, key=lambda e: (-e[1], e[0])):      # the finer ones last: they win
        for i in range(256):
            if base + i * step < 0x4000:
                table.setdefault(base + i * step, f'{name}({i})') if step >= 16 and i > 31 else table.__setitem__(base + i * step, f'{name}({i})')
    table.update({v: k for k, v in one.items()})
    return table


class Gpu:
    def __init__(self, vm, headers):
        self.vm = vm
        self.maps = []                                  # (first address, bytes, where it is for the processor, kind, name)
        self.names = {c: methods(headers / f'{f}.h') for c, f in CLASSES.items()}
        self.host = methods(headers / f'{HOST}.h')
        self.bound = {}
        self.regs = {c: {} for c in CLASSES}
        self.host_regs = {}
        self.inline = None
        self.unknown, self.used = {}, {}
        self.words = self.submissions = self.draws = self.clears = self.copies = self.uploads = self.reports = 0
        self.moved = {}
        self.clock = 1000
        self.log = []                                   # draws and what was set for them
        self.written = {}                               # uploads: address, bytes
        self.good = set()                               # programs whose heads were looked at

    # ---------------------------------------------------------------- memory
    def map(self, va, size, host, kind, name):
        for a, s, *_ in self.maps:
            if va < a + s and a < va + size:
                raise Wrong(f'address {va:#x} is given twice')
        self.maps.append((va, size, host, kind, name))

    def unmap(self, va):
        self.maps = [m for m in self.maps if m[0] != va]

    def at(self, va, size, why):
        for a, s, host, kind, name in self.maps:
            if a <= va and va + size <= a + s:
                return host + va - a
        raise Wrong(f'{why}: {va:#x}, {size:#x} bytes, is not mapped')

    def tiled(self, base, why, x, y, z, size, width, height, block):
        """Pieces (place for the processor, offset in the line, bytes) of a line of a tiled picture; width in bytes."""
        bw, bh, bd = (1 << (block >> s & 15) for s in (0, 4, 8))
        if bw != 1:
            raise Wrong(f'{why}: blocks {bw} wide')
        gobs = (width + 63) // 64
        rows = (height + 8 * bh - 1) // (8 * bh)
        gob_y, in_y = divmod(y, 8)
        start = (z // bd * rows + gob_y // bh) * gobs * bh * bd * 512 + (z % bd * bh + gob_y % bh) * 512
        host = self.at(base, start + gobs * bh * bd * 512 - (z % bd * bh + gob_y % bh) * 512, why)
        out, at = [], 0
        while at < size:
            gx, ix = divmod(x + at, 64)
            n = min(16 - ix % 16, size - at)
            out.append((host + start + gx * bh * bd * 512 + GOB[in_y * 4 + ix // 16] + ix % 16, at, n))
            at += n
        return out

    # ---------------------------------------------------------------- the words
    def run(self, va, size):
        if not size or size & 3 or va & 3 or size >= 1 << 23:
            raise Wrong(f'a submission of {size} bytes at {va:#x}')
        words = struct.unpack(f'<{size // 4}I', self.vm.read(self.at(va, size, 'command words'), size))
        self.submissions += 1
        self.words += len(words)
        i = 0
        while i < len(words):
            h = words[i]
            kind, n, sub, m = h >> 29, h >> 16 & 0x1fff, h >> 13 & 7, (h & 0x1fff) << 2
            i += 1
            if kind == 4:
                self.method(sub, m, n)
                continue
            if kind not in (1, 3, 5):
                raise Wrong(f'word {i - 1} of {len(words)} is no command: {h:#010x}')
            if i + n > len(words):
                raise Wrong(f'a command with {n} values is cut off')
            for k in range(n):
                self.method(sub, m, words[i + k], left=n - k)
                m += 4 if kind == 1 or (kind == 5 and not k) else 0
            i += n

    def method(self, sub, m, v, left=1):
        if m < 0x100:
            if m == 0:
                if v & 0xffff not in CLASSES:
                    raise Wrong(f'class {v:#x} is not in this chip')
                self.bound[sub] = v & 0xffff
                return
            if m not in self.host:
                raise Wrong(f'channel command {m:#x} is not known')
            self.host_regs[m] = v
            self.used[HOST, self.host[m]] = self.used.get((HOST, self.host[m]), 0) + 1
            if m == 0x1c:
                self.semaphore(v)
            return
        if sub not in self.bound:
            raise Wrong(f'command {m:#x} to unit {sub}, which has no class')
        c = self.bound[sub]
        name = self.names[c].get(m)
        if name is None:
            if not (c == 0xa297 and 0x3800 <= m < 0x4000):          # macros
                self.unknown[c, m] = self.unknown.get((c, m), 0) + 1
        else:
            self.used[c, name] = self.used.get((c, name), 0) + 1
        r = self.regs[c]
        r[m] = v
        if m == 0x1b4 and c in (0xa040, 0xa297, 0xa0c0):
            self.data(r, v)
        elif m == 0x1b0 and c in (0xa040, 0xa297, 0xa0c0):
            self.inline = b'', r[0x180] * r[0x184], v
        elif c == 0xa0b5 and m == 0x300:
            self.copy(r, v)
        elif c == 0xa297:
            if m == 0x1b0c:
                self.report(r, v)
            elif m == 0x19d0:
                self.clear(r, v)
            elif 0x2390 <= m < 0x23d0:
                a = (r[0x2384] << 32 | r[0x2388]) + r[0x238c]
                if r[0x238c] + 4 > r[0x2380]:
                    raise Wrong(f'constant {r[0x238c]:#x} in a buffer of {r[0x2380]:#x}')
                self.vm.write(self.at(a, 4, 'constants'), struct.pack('<I', v))
                r[0x238c] += 4
            elif m == 0x1614:
                self.draws += 1
                self.programs(r)
        elif c == 0x902d and m == 0x8dc:
            self.blit(r)

    def programs(self, r):
        """The heads of the programs that this draw runs"""
        base = self.number(r, 0x1608)
        for i in range(1, 6):
            how, start = r.get(0x2000 + 0x40 * i, 0), r.get(0x2004 + 0x40 * i, 0)
            if not how & 1:
                continue
            if how >> 4 & 15 != i:
                raise Wrong(f'the program in place {i} is set as kind {how >> 4 & 15}')
            va = base + start
            size = self.written.get(va + 80)
            if self.written.get(va) != 80 or not size:
                raise Wrong(f'there is no program at {va:#x} for place {i}')
            head, code = self.vm.read(self.at(va, 80, 'program'), 80), self.vm.read(self.at(va + 80, size, 'program'), size)
            if (i, head, code) not in self.good:
                bad = header.wrong(head, code, i)
                if bad:
                    raise Wrong('; '.join(bad))
                self.good.add((i, head, code))

    def number(self, r, m): return (r.get(m, 0) & 0xff) << 32 | r.get(m + 4, 0)

    def semaphore(self, v):
        a = self.number(self.host_regs, 0x10)
        if v & 0x1f == 2:
            if v >> 24 & 1:
                self.vm.write(self.at(a, 4, 'fence'), struct.pack('<I', self.host_regs[0x18]))
            else:
                self.vm.write(self.at(a, 16, 'fence'), struct.pack('<IIQ', self.host_regs[0x18], 0, self.tick()))
        elif v & 0x1f in (1, 4):
            have = self.vm.u32(self.at(a, 4, 'fence'))
            want = self.host_regs[0x18]
            if have != want if v & 0x1f == 1 else (have - want) & 0x80000000:
                raise Wrong(f'the channel would wait for ever for {want:#x} at {a:#x}, where {have:#x} is')
        else:
            raise Wrong(f'semaphore command {v:#x}')

    def tick(self):
        self.clock += 1000
        return self.clock

    def report(self, r, v):
        a, op, what = self.number(r, 0x1b00), v & 3, v >> 23 & 31
        self.reports += 1
        if op == 1:
            raise Wrong('a wait by the 3D unit')
        if v >> 28 & 1:
            self.vm.write(self.at(a, 4, 'report'), struct.pack('<I', r[0x1b08] if op == 0 else 0))
        else:
            self.vm.write(self.at(a, 16, 'report'), struct.pack('<IIQ', r[0x1b08] if op == 0 or what == 0 else 0, 0, self.tick())
                          if op != 2 else struct.pack('<IIQ', r[0x1b08], 0, self.tick()))

    def data(self, r, v):
        have, want, how = self.inline
        have += struct.pack('<I', v)
        self.inline = have, want, how
        lines, line = r[0x184], r[0x180]
        if len(have) < want:
            return
        if len(have) - want > 3:
            raise Wrong(f'{len(have)} bytes for an upload of {want}')
        base = self.number(r, 0x188)
        self.uploads += 1
        if how & 1 and lines == 1:
            self.written[base] = line
        for y in range(lines):
            part = have[y * line:y * line + line]
            if how & 1:
                self.vm.write(self.at(base + y * r.get(0x190, 0), line, 'upload'), part)
            else:
                for place, at, n in self.tiled(base, 'upload', r[0x1a8], r[0x1ac] + y, r[0x1a4], line, r[0x198], r[0x19c], r[0x194]):
                    self.vm.write(place, part[at:at + n])

    def lines(self, r, side, x_bytes, how):
        """side: 0 source, 1 target; gives the pieces of line y"""
        base = self.number(r, 0x400 + 8 * side)
        if how:
            pitch = r[0x410 + 4 * side]
            return lambda y: [(self.at(base + y * pitch, x_bytes, 'copy'), 0, x_bytes)]
        m = 0x728 if side == 0 else 0x70c
        origin = r[m + 20]
        return lambda y: self.tiled(base, 'copy', origin & 0xffff, (origin >> 16) + y, r[m + 16], x_bytes, r[m + 4], r[m + 8], r[m])

    def copy(self, r, v):
        size, count = r[0x418], r[0x41c] if v >> 9 & 1 else 1
        if v >> 10 & 1:                                             # the pieces of a dot are counted, not bytes; origin and width too
            k = r[0x708]
            each = (k >> 16 & 3) + 1
            source, target = ((k >> 20 & 3) + 1) * each, ((k >> 24 & 3) + 1) * each
            if source != target or k & 0xffff != sum(i << 4 * i for i in range(4)) & (1 << 16) - 1:
                raise Wrong(f'a copy that turns the parts of a dot around: {k:#x}')
            r = dict(r)
            for m in (0x710, 0x72c):
                r[m] = r.get(m, 0) * target
            for m in (0x720, 0x73c):
                r[m] = r.get(m, 0) & 0xffff0000 | (r.get(m, 0) & 0xffff) * target
            size *= target
        a, b = self.lines(r, 0, size, v >> 7 & 1), self.lines(r, 1, size, v >> 8 & 1)
        for y in range(count):
            line = bytearray(size)
            for place, at, n in a(y):
                line[at:at + n] = self.vm.read(place, n)
            for place, at, n in b(y):
                self.vm.write(place, line[at:at + n])
        self.copies += 1
        key = ('pitch' if v >> 7 & 1 else 'tiled') + ' to ' + ('pitch' if v >> 8 & 1 else 'tiled')
        self.moved[key] = self.moved.get(key, 0) + size * count

    def flat(self, r, side, x, y, count, why):
        """The pieces of count bytes from byte x of line y in a surface of the 2D unit; side: 0 source, 1 target"""
        m = 0x200 if side else 0x230
        base, height = self.number(r, m + 0x20), r[m + 0x1c]
        if y >= height or x + count > r[m + 0x18] * 4:
            raise Wrong(f'the 2D unit reads or writes beside its surface: {x}+{count}, {y}')
        if r[m + 4] & 1:
            return [(self.at(base + y * r[m + 0x14] + x, count, why), 0, count)]
        return self.tiled(base, why, x, y, 0, count, r[m + 0x18] * 4, height, r[m + 8])

    def blit(self, r):
        """Only what needs no calculation: dots of four bytes, as large as they were, in the same order."""
        order = {0xcf: 'bgra', 0xe6: 'bgra', 0xd5: 'rgba', 0xf9: 'rgba'}
        to, source = r[0x200], r[0x230]
        x, y, width, height = (r[0x8b0 + 4 * i] for i in range(4))
        step = r[0x8c0], r[0x8c4], r[0x8c8], r[0x8cc]
        if order.get(to, 1) != order.get(source, 2) or step != (0, 1, 0, 1) or r.get(0x290, 0) or r.get(0x2ac, 3) != 3:
            raise Wrong(f'a blit of the 2D unit that is not played: {source:#x} to {to:#x}, step {step}')
        sx, sy = r[0x8d4], r[0x8dc]
        for line in range(height):
            data = bytearray(width * 4)
            for place, at, n in self.flat(r, 0, sx * 4, sy + line, width * 4, 'blit'):
                data[at:at + n] = self.vm.read(place, n)
            for place, at, n in self.flat(r, 1, x * 4, y + line, width * 4, 'blit'):
                self.vm.write(place, data[at:at + n])
        self.copies += 1
        self.moved['blit'] = self.moved.get('blit', 0) + width * 4 * height

    def clear(self, r, v):
        self.clears += 1
        if v >> 2 & 15:
            t = 0x800 + 0x40 * (v >> 6 & 15)
            base, width, height, form, memory = self.number(r, t), r[t + 8], r[t + 12], r[t + 16], r[t + 20]
            colour = struct.unpack('<4f', struct.pack('<4I', *(r[0xd80 + 4 * i] for i in range(4))))
            unit = [max(0, min(255, int(c * 255 + 0.5))) for c in colour]
            dot = {0xd5: bytes(unit), 0xcf: bytes([unit[2], unit[1], unit[0], unit[3]]), 0xc0: struct.pack('<4f', *colour)}.get(form)
            if dot is None:
                raise Wrong(f'clear of format {form:#x}')
            rows = height
            if memory >> 12 & 1:
                line = dot * (width // len(dot))
                for y in range(rows):
                    self.vm.write(self.at(base + y * width, len(line), 'clear'), line)
            else:
                line = dot * width
                bh = 8 << (memory >> 4 & 15)
                size = (len(line) + 63) // 64 * 64 * ((rows + bh - 1) // bh * bh)
                self.vm.write(self.at(base, size, 'clear'), dot * (size // len(dot)))
        if v & 3:
            base = self.number(r, 0xfe0)
            bh = 8 << (r[0xfec] >> 4 & 15)
            self.at(base, (r[0x1228] * 4 + 63) // 64 * 64 * ((r[0x122c] + bh - 1) // bh * bh), 'clear of the depth buffer')

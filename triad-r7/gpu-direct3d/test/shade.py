"""Works out programs of the GPU (GK110 instructions, as Mesa's nv50_ir_emit_gk110.cpp writes them) for one dot or one corner at a time.
Only what the shaders of the test program need; anything else stops with Unknown. No neighbours: no derivatives, no automatic size of a picture."""
import math
import struct


class Unknown(Exception):
    pass


M = 0xffffffff


def f32(u):
    return struct.unpack('<f', struct.pack('<I', u & M))[0]


def u32(f):
    try:
        return struct.unpack('<I', struct.pack('<f', f))[0]
    except OverflowError:
        return 0x7f800000 if f > 0 else 0xff800000


def s32(u):
    return u - (1 << 32) if u >> 31 else u


def compare(cc, a, b):
    """bits: 1 less, 2 the same, 4 more, 8 also if one is no number"""
    if a != a or b != b:
        return bool(cc & 8)
    return bool(cc & (1 if a < b else 2 if a == b else 4))


class Thread:
    """constants(buffer, offset) -> u32; attribute(offset, vertex) -> u32; texture(dict) -> four u32"""

    def __init__(self, code, constants, attribute, texture=None, system=None):
        self.code, self.constants, self.attribute, self.texture, self.system = code, constants, attribute, texture, system or {}
        self.r = [0xdead0000 + i for i in range(256)]
        self.p = [False] * 8
        self.carry = 0
        self.stack, self.local, self.out, self.primitives = [], {}, {}, [[]]
        self.steps, self.seen = 0, set()
        self.where = {}                                                     # inputs: the part of the dot they are taken at, 0 its middle, 1 a place that is covered

    def reg(self, n):
        return 0 if n == 255 else self.r[n]

    def put(self, n, v):
        if n != 255:
            self.r[n] = v & M

    def pred(self, n):
        return True if n & 7 == 7 else self.p[n]

    def setp(self, n, v):
        if n != 7:
            self.p[n] = bool(v)

    def run(self, limit=20000):
        pc = 0
        while True:
            if pc % 64 == 0:
                pc += 8
            if pc + 8 > len(self.code):
                raise Unknown(f'the program runs over its end at {pc:#x}')
            self.steps += 1
            if self.steps > limit:
                raise Unknown('the program does not end')
            lo, hi = struct.unpack_from('<2I', self.code, pc)
            self.w = hi << 32 | lo
            self.seen.add((lo & 3, hi >> 20))
            take = self.pred(self.b(18, 3)) != bool(self.b(21, 1))
            flow = lo & 3 == 0 and hi >> 28 == 1
            after = pc + 8
            try:
                if flow:
                    after = self.flow(lo, hi, pc, take)
                    if after is None:
                        return self
                    # a join on a branch belongs to the branch, below
                elif take:
                    self.one(lo, hi)
            except Unknown as e:
                raise Unknown(f'{e} at {pc:#x}: {hi:08x} {lo:08x}') from None
            if lo >> 22 & 1 and not flow:                                   # all meet here
                kind, target = self.stack.pop()
                if kind != 'join':
                    raise Unknown(f'a join finds {kind}')
                if target != pc:
                    after = target
            pc = after

    def b(self, at, n):
        return self.w >> at & ((1 << n) - 1)

    def flow(self, lo, hi, pc, take):
        op = hi >> 23
        away = self.b(23, 24)
        away -= (away >> 23) << 24
        target = pc + 8 + away
        push = {0x29: 'join', 0x2a: 'break', 0x2b: 'cont'}.get(op)          # 148, 150, 158
        if push:
            self.stack.append((push, target))
            return pc + 8
        if op not in (0x24, 0x30, 0x33, 0x34, 0x35):
            raise Unknown('way')
        if not take:
            return pc + 8
        if op == 0x24:
            if lo >> 22 & 1:
                raise Unknown('a branch that joins')
            return target
        if op == 0x30:
            return None
        if op == 0x33:
            self.out = None
            return None
        want = 'break' if op == 0x34 else 'cont'
        while True:
            if not self.stack:
                raise Unknown(f'{want} without a place to go')
            kind, target = self.stack.pop() if self.stack[-1][0] != 'cont' or want != 'cont' else self.stack[-1]
            if kind == want:
                return target

    # ------------------------------------------------------------------ operands
    def cb(self):
        return self.constants(self.b(37, 5), self.b(23, 14) * 4)

    def three(self, lo, hi, real):
        """The operands of the usual form"""
        a, r23, r42 = self.reg(self.b(10, 8)), self.b(23, 8), self.b(42, 8)
        if lo & 3 == 1:
            v = self.b(23, 19)
            v = v << 12 | self.b(59, 1) << 31 if real else v | (0xfff80000 if self.b(59, 1) else 0)
            return a, v, r42
        kind = hi >> 30
        if kind == 3:
            return a, self.reg(r23), r42
        if kind == 1:
            return a, self.cb(), r42
        if kind == 2:
            return a, self.reg(r42), None                                   # the third is a constant
        raise Unknown('operands')

    def third(self, r):
        return self.cb() if r is None else self.reg(r)

    @staticmethod
    def mod(v, no, absolute=0):
        v = f32(v)
        v = abs(v) if absolute else v
        return -v if no else v

    def putf(self, n, v, saturate=0):
        if saturate:
            v = min(max(v, 0.0), 1.0) if v == v else 0.0
        self.put(n, u32(v))

    def both(self, v):
        """and, or, xor with a second condition"""
        other = self.pred(self.b(42, 3)) != bool(self.b(45, 1))
        return [v and other, v or other, v != other][self.b(48, 2)]

    # ------------------------------------------------------------------ instructions
    def one(self, lo, hi):
        cat, b, dst = lo & 3, self.b, self.b(2, 8)
        top = hi >> 28
        if cat == 0:
            if top == 6:                                                     # a * number + dst
                a, k = f32(self.reg(b(10, 8))), f32(b(23, 32))
                return self.putf(dst, (-a if b(59, 1) else a) * k + self.mod(self.reg(dst), b(60, 1)), b(58, 1))
            if top in (2, 3):
                return self.put(dst, self.logic(b(56, 2), self.reg(b(10, 8)) ^ (M if b(58, 1) else 0), b(23, 32)))
            if top in (4, 5):
                return self.putf(dst, self.mod(self.reg(b(10, 8)), b(59, 1), b(57, 1)) + f32(b(23, 32)))
            raise Unknown('kind 0')
        if cat == 1:
            if top == 4:
                a = self.reg(b(10, 8))
                return self.put(dst, (-a if b(59, 1) else a) + b(23, 32))
            if top in (6, 7):
                return self.tex('gather' if top == 7 else ['tex', 'zero', 'bias', 'level'][b(44, 2)], b(47, 13) if top == 6 else b(47, 8), False)
            op = hi >> 20 & ~0x80
            op = {8: 0, 9: 0x80, 0xa: 0x100, 0xb: 0x180, 0xc: 0x200}.get(op >> 8, 0x400) | op & 0x7f
        elif top in (2, 3):
            if hi >> 27 == 4:                                                # a * number
                a = f32(self.reg(b(10, 8)))
                return self.putf(dst, a * f32(b(23, 32)), b(58, 1))
            raise Unknown('kind 2')
        elif top == 7:
            return self.others(lo, hi, dst)
        elif hi >> 24 in (0x84, 0x85, 0x86):
            return self.special(lo, hi, dst)
        else:
            op = hi >> 20 & 0x3ff
        self.usual(lo, hi, dst, op)

    @staticmethod
    def logic(kind, a, k):
        return [a & k, a | k, a ^ k, k][kind]

    def usual(self, lo, hi, dst, op):
        b, small, reg = self.b, lo & 3 == 1, lo & 3 != 1
        if op >> 6 == 3:                                                     # FMAD
            a, k, r = self.three(lo, hi, True)
            v = f32(a) * f32(k)
            return self.putf(dst, (-v if reg and b(51, 1) else v) + self.mod(self.third(r), b(52, 1)), b(53, 1))
        if op >> 6 == 4:                                                     # IMAD
            a, k, r = self.three(lo, hi, False)
            if b(57, 1):
                raise Unknown('the upper half of a product')
            return self.put(dst, (-a * k if b(59, 1) and reg else a * k) + (-self.third(r) if b(58, 1) else self.third(r)))
        if op >> 7 == 0:                                                     # FSET
            a, k, _ = self.three(lo, hi, True)
            k = self.mod(k, b(56, 1), b(47, 1)) if reg else f32(k)
            v = self.both(compare(b(51, 4), self.mod(a, b(46, 1), b(57, 1)), k))
            return self.put(dst, (0x3f800000 if b(55, 1) else M) if v else 0)
        key = op >> 3
        if key == 0x34:                                                      # SLCT
            a, k, r = self.three(lo, hi, False)
            c = self.third(r)
            return self.put(dst, a if compare(b(52, 3), s32(c) if b(51, 1) else c, 0) else k)
        if key in (0x35, 0x36):                                              # ISET, ISETP
            a, k, _ = self.three(lo, hi, False)
            if b(46, 1):
                raise Unknown('a comparison with a carry')
            v = compare(b(52, 3), *([s32(a), s32(k)] if b(51, 1) else [a, k]))
            if key == 0x36:
                self.setp(b(2, 3), self.both(not v))
                return self.setp(b(5, 3), self.both(v))
            return self.put(dst, (0x3f800000 if b(47, 1) else M) if self.both(v) else 0)
        if op >> 4 == 0x1d and not b(55, 1):                                 # FSLCT
            a, k, r = self.three(lo, hi, True)
            return self.put(dst, a if compare(b(51, 4), f32(self.third(r)), 0.0) else k)
        if key == 0x3b or op >> 3 == 0x3b:                                   # FSETP
            a, k, _ = self.three(lo, hi, True)
            k = self.mod(k, b(8, 1), b(47, 1)) if reg else f32(k)
            v = compare(b(51, 4), self.mod(a, b(46, 1), b(9, 1)), k)
            self.setp(b(2, 3), self.both(not v))
            return self.setp(b(5, 3), self.both(v))
        key = op & ~3
        if key == 0x1f0:                                                     # EMIT, CUT
            stream = self.three(lo, hi, False)[1]
            if stream:
                raise Unknown('a second stream')
            if b(42, 1):
                self.primitives[-1].append(dict(self.out))
            if b(43, 1):
                self.primitives.append([])
            return self.put(dst, self.reg(b(10, 8)))
        real = key in (0x22c, 0x230, 0x234)
        a, k, r = self.three(lo, hi, real)
        if key == 0x1f8:                                                     # INSBF
            at, n = k & 255, min(k >> 8 & 255, 32)
            m = ((1 << n) - 1) << at & M
            return self.put(dst, a << at & m | self.third(r) & ~m)
        if key == 0x200:                                                     # EXTBF
            at, n = k & 255, k >> 8 & 255
            v = a >> at & ((1 << n) - 1)
            return self.put(dst, v - (1 << n) if b(51, 1) and n and v >> n - 1 else v)
        if key == 0x208:
            v = (-a if b(52, 1) else a) + (-k if b(51, 1) else k)
            if b(46, 1) or b(50, 1):
                raise Unknown('a sum with a carry')
            return self.put(dst, v)
        if key == 0x20c:
            return self.put(dst, ((-a if b(52, 1) else a) << b(42, 5)) + (-k if b(51, 1) else k))
        if key == 0x210:
            x = [s32(a), s32(k)] if b(51, 1) else [a, k]
            return self.put(dst, max(x) if self.b(45, 1) else min(x))
        if key == 0x214:
            n = k & 31 if b(42, 1) else min(k, 32)
            return self.put(dst, (s32(a) if b(51, 1) else a) >> n)
        if key == 0x224:
            return self.put(dst, a << (k & 31 if b(42, 1) else min(k, 32)))
        if key == 0x21c:
            x, y = [s32(a), s32(k)] if b(43, 1) else [a, k]
            return self.put(dst, x * y >> 32 if b(42, 1) else x * y)
        if key == 0x220:
            return self.put(dst, self.logic(b(44, 2), a ^ (M if b(42, 1) else 0), k ^ (M if b(43, 1) and reg else 0)))
        if real:
            if key == 0x234:
                n = b(44, 3)
                v = f32(a) * f32(k) * (2.0 ** (7 - n) if n > 3 else 2.0 ** -n)
                return self.putf(dst, -v if reg and b(51, 1) else v, b(53, 1))
            x, y = self.mod(a, b(51, 1), b(49, 1)), self.mod(k, b(48, 1), b(52, 1)) if reg else f32(k)
            if key == 0x22c:
                return self.putf(dst, x + y, b(53, 1))
            x, y = (y, y) if x != x else (x, x) if y != y else (x, y)
            return self.putf(dst, max(x, y) if self.b(45, 1) else min(x, y))
        if small:
            raise Unknown(f'operation {op:#x}')
        # one operand, in the place of the second
        if key == 0x24c:
            return self.put(dst, k)
        if key == 0x248:                                                     # made ready for sine or power of two: nothing to do here
            return self.putf(dst, self.mod(k, b(48, 1), b(52, 1)))
        if key == 0x250:
            return self.put(dst, a if self.pred(b(42, 3)) != bool(b(45, 1)) else k)
        if key in (0x254, 0x258, 0x25c, 0x260):
            return self.convert(dst, key, k)
        raise Unknown(f'operation {op:#x}')

    def convert(self, dst, key, k):
        b = self.b
        to, of = 8 << b(10, 2), 8 << b(12, 2)
        if key in (0x254, 0x258):
            if of != 32 or key == 0x254 and to != 32:
                raise Unknown('a number of another size')
            v = self.mod(k, b(48, 1), b(52, 1))
        else:
            k = k >> 8 * b(44, 2) & ((1 << of) - 1)
            v = k - (1 << of) if b(15, 1) and k >> of - 1 else k
            v = abs(v) if b(52, 1) else v
            v = -v if b(48, 1) else v
        way = [round, math.floor, math.ceil, math.trunc][b(42, 2)]
        if key == 0x25c:
            return self.putf(dst, float(v), b(53, 1))
        if key == 0x254:
            return self.putf(dst, float(way(v)) if b(45, 1) and math.isfinite(v) else v, b(53, 1))
        low, high = (-(1 << to - 1), (1 << to - 1) - 1) if b(14, 1) else (0, (1 << to) - 1)
        if key == 0x258:
            v = 0 if v != v else high if v == math.inf else low if v == -math.inf else way(v)
        self.put(dst, min(max(v, low), high) if key == 0x258 or b(53, 1) else v & ((1 << to) - 1))

    def special(self, lo, hi, dst):
        b, op = self.b, hi >> 22
        if op == 0x210:
            x = self.mod(self.reg(b(10, 8)), b(51, 1), b(49, 1))
            n = b(23, 4)
            try:
                v = [math.cos, math.sin, lambda x: 2.0 ** x, lambda x: math.log2(x) if x else -math.inf, lambda x: 1 / x if x else math.copysign(math.inf, x),
                     lambda x: 1 / math.sqrt(x) if x else math.inf][n](x)
            except (ValueError, IndexError):
                v = math.nan
            return self.putf(dst, v, b(53, 1))
        if op == 0x211:
            return self.put(dst, M if self.pred(b(14, 3)) != bool(b(17, 1)) else 0)
        if op == 0x212:
            x, y, z = (self.pred(b(at, 3)) != bool(b(at + 3, 1)) for at in (14, 32, 42))
            two = lambda n, x, y: [x and y, x or y, x != y][n]
            return self.setp(b(5, 3), two(b(48, 2), two(b(27, 2), x, y), z))
        if op == 0x216:
            return None
        if op == 0x219:
            if b(23, 8) not in self.system:
                raise Unknown(f'system value {b(23, 8):#x}')
            return self.put(dst, self.system[b(23, 8)])
        raise Unknown('special')

    def others(self, lo, hi, dst):
        b, op = self.b, hi >> 22
        if hi >> 23 == 0xe8:
            return self.put(dst, b(23, 32))
        if hi >> 23 == 0xe9:                                                 # a value between the corners
            v = self.attribute(b(31, 11) + self.reg(b(10, 8)), None)
            flat = b(53, 2) == 2
            if b(51, 2) > 1:
                raise Unknown('a value at a place that the program chooses')
            self.where[b(31, 11)] = b(51, 2)
            if b(53, 2) in (1, 3) and b(23, 8) != 255:
                v = u32(f32(v) * f32(self.reg(b(23, 8))))
            return self.put(dst, v) if flat or not b(50, 1) else self.putf(dst, f32(v), 1)
        if op == 0x1d5:
            what = b(25, 6)
            if what not in (1, 2):
                raise Unknown('question about a picture')
            return self.place(dst, b(34, 4), self.texture({'kind': 'size' if what == 1 else 'type', 'handle': self.handle(b(41, 8)), 'level': self.reg(b(10, 8))}))
        if op == 0x1dc:                                                      # wait for the pictures
            return None
        if hi >> 25 == 0x38:                                                 # 700: ld
            return self.tex('dot', b(45, 8), False)
        if op in (0x1da, 0x1fa):                                             # which size fits: 768, 7e8
            return self.tex('fits', b(41, 8) if op == 0x1da else None, op == 0x1fa)
        if op == 0x1f7:
            return self.tex('gather', None, True)
        if op == 0x1fd:                                                      # PIXLD: something about the dot itself
            what = 'dot', b(34, 4)
            if what not in self.system:
                raise Unknown(f'question {what[1]} about the dot')
            return self.put(dst, self.system[what])
        if op in (0x1f6, 0x1f8):
            return self.tex('slopes' if op == 0x1f8 else ['tex', 'zero', 'bias', 'level'][b(44, 2)], None, True)
        if op in (0x1e8, 0x1ea):                                             # a table of the program's own
            at = (self.reg(b(10, 8)) + b(23, 24)) & 0xffffff
            n = {4: 1, 5: 2, 6: 4}[b(51, 3)]
            for i in range(n):
                if op == 0x1ea:
                    self.local[at + 4 * i] = self.reg(dst + i)
                elif at + 4 * i not in self.local:
                    raise Unknown(f'reads {at + 4 * i:#x} of its table before it is written')
                else:
                    self.put(dst + i, self.local[at + 4 * i])
            return None
        if op == 0x1f2:
            at = self.reg(b(10, 8)) + b(23, 16)
            for i in range({4: 1, 5: 2, 6: 4}[b(51, 3)]):
                self.put(dst + i, self.constants(b(39, 5), at + 4 * i & 0xffff))
            return None
        if op == 0x1fb:
            at = self.reg(b(10, 8)) + b(23, 11)
            vertex = b(42, 8)
            for i in range(b(50, 2) + 1):
                self.put(dst + i, self.attribute(at + 4 * i, None if vertex == 255 else self.reg(vertex)))
            return None
        if op == 0x1fc:
            at = self.reg(b(10, 8)) + b(23, 11)
            for i in range(b(50, 2) + 1):
                self.out[at + 4 * i] = self.reg(dst + i)
            return None
        if op == 0x1fe:                                                      # which corner: its number is its address here
            return self.put(dst, b(23, 8) + self.reg(b(10, 8)))
        raise Unknown('other')

    # ------------------------------------------------------------------ pictures
    def handle(self, slot):
        return self.constants(15, 4 * slot)

    def place(self, dst, mask, v):
        for k in range(4):
            if mask >> k & 1:
                self.put(dst, v[k])
                dst += 1

    def tex(self, kind, slot, indirect):
        b = self.b
        if b(42, 1) or kind == 'gather' and (b(44, 1) or not indirect and b(38, 1)):
            raise Unknown('depth, or an offset for each dot')
        n, row = min(b(39, 2) + 1, 3), b(38, 1)
        # one after the other: four from the first register on, the rest from the second
        args = [self.reg(r + i if r != 255 else 255) for r in (b(10, 8), b(23, 8)) for i in range(4)]
        handle = args.pop(0) if indirect else self.handle(slot)
        q = {'kind': kind, 'handle': handle, 'offset': (0, 0, 0)}
        shifted = {'dot': b(41, 1), 'slopes': b(54, 1)}.get(kind, b(43, 1))
        if kind == 'slopes' and shifted:
            q['offset'] = args.pop(0) >> 16
        if row:
            q['row'] = args.pop(0)
        q['at'], args = args[:n], args[n:]
        if kind == 'dot' and b(43, 1):
            q['sample'] = args.pop(0)
        if kind == 'gather':
            q['part'] = b(45, 2)
            if shifted:                                                      # a byte for each way
                v = args.pop(0)
                q['offset'], shifted = tuple((v >> 8 * i & 255 ^ 128) - 128 for i in range(2)), 0
        if kind == 'slopes':
            q['slopes'] = args[:2 * n]
        elif kind == 'dot' and b(44, 1) or kind in ('bias', 'level'):
            q['level'] = args.pop(0)
        if kind != 'slopes' and shifted:
            q['offset'] = args.pop(0)
        if isinstance(q['offset'], int):
            q['offset'] = tuple((q['offset'] >> 4 * i & 15 ^ 8) - 8 for i in range(3))
        self.place(b(2, 8), b(34, 4), self.texture(q))

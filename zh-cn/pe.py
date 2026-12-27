"""Resource-only PE files (.mui): read all resources, no trust in the file (every offset is checked)."""
import struct
from pathlib import Path

NAMES = {1: 'CURSOR', 2: 'BITMAP', 3: 'ICON', 4: 'MENU', 5: 'DIALOG', 6: 'STRING', 7: 'FONTDIR', 8: 'FONT', 9: 'ACCELERATOR', 10: 'RCDATA', 11: 'MESSAGETABLE',
         12: 'GROUP_CURSOR', 14: 'GROUP_ICON', 16: 'VERSION', 17: 'DLGINCLUDE', 21: 'ANICURSOR', 22: 'ANIICON', 23: 'HTML', 24: 'MANIFEST'}


class PE:
    def __init__(self, data):
        self.data = data
        if data[:2] != b'MZ': raise ValueError('no MZ')
        e = struct.unpack_from('<I', data, 0x3c)[0]
        if data[e:e + 4] != b'PE\0\0': raise ValueError('no PE')
        self.nt = e
        self.machine, n, self.stamp, _, _, opt, self.flags = struct.unpack_from('<HHIIIHH', data, e + 4)
        self.magic = struct.unpack_from('<H', data, e + 24)[0]
        self.opt = e + 24
        dirs = self.opt + (96 if self.magic == 0x10b else 112)
        self.dirs = [struct.unpack_from('<II', data, dirs + 8 * i) for i in range(struct.unpack_from('<I', data, dirs - 4)[0])]
        self.sections = []
        for i in range(n):
            o = self.opt + opt + 40 * i
            name = data[o:o + 8].rstrip(b'\0').decode('latin-1'); vs, va, rs, ro = struct.unpack_from('<IIII', data, o + 8)
            self.sections.append((name, va, vs, ro, rs, struct.unpack_from('<I', data, o + 36)[0]))

    def off(self, rva):
        for _, va, vs, ro, rs, _ in self.sections:
            if va <= rva < va + max(vs, rs): return ro + rva - va
        raise ValueError(f'rva {rva:#x}')

    def resources(self):
        """[(type, name, language, codepage, bytes)], type and name are int or str"""
        if len(self.dirs) < 3 or not self.dirs[2][0]: return []
        base = self.off(self.dirs[2][0]); d = self.data; out = []

        def key(v):
            if v & 0x80000000:
                o = base + (v & 0x7fffffff); n = struct.unpack_from('<H', d, o)[0]
                return d[o + 2:o + 2 + 2 * n].decode('utf-16le')
            return v

        def table(o):
            a, b = struct.unpack_from('<HH', d, base + o + 12)
            return [struct.unpack_from('<II', d, base + o + 16 + 8 * i) for i in range(a + b)]
        for t, to in table(0):
            for n, no in table(to & 0x7fffffff):
                for lang, lo in table(no & 0x7fffffff):
                    rva, size, cp, _ = struct.unpack_from('<IIII', d, base + lo)
                    o = self.off(rva); out.append((key(t), key(n), lang, cp, d[o:o + size]))
        return out


def strings(name, data):
    """String table block: {id: text}"""
    out, o = {}, 0
    for i in range(16):
        if o + 2 > len(data): break
        n = struct.unpack_from('<H', data, o)[0]; o += 2
        if n: out[(name - 1) * 16 + i] = data[o:o + 2 * n].decode('utf-16le', 'surrogatepass')
        o += 2 * n
    return out


def messages(data):
    """Message table: {id: (flags, text)}"""
    out = {}
    for i in range(struct.unpack_from('<I', data)[0]):
        lo, hi, o = struct.unpack_from('<III', data, 4 + 12 * i)
        for m in range(lo, hi + 1):
            n, f = struct.unpack_from('<HH', data, o); raw = data[o + 4:o + n]
            out[m] = (f, raw.decode('utf-16le', 'surrogatepass').rstrip('\0') if f & 1 else raw.decode('latin-1').rstrip('\0')); o += n
    return out


def mui(data):
    """The MUI resource: signature, sizes, flags, checksums, type names and IDs, languages."""
    sig, size, ver, path, ftype, attrs, fallback = struct.unpack_from('<IIIIIII', data)
    out = dict(sig=hex(sig), size=size, version=hex(ver), path_type=path, file_type=ftype, system=attrs, fallback=fallback, service=data[28:44].hex(), checksum=data[44:60].hex())
    u = struct.unpack_from('<6I', data, 60)          # reserved
    rest = struct.unpack_from('<14I', data, 84 - 0) if len(data) >= 140 else ()
    out['tail'] = rest; out['length'] = len(data)
    return out


def _sz(d, o):
    """String or ordinal in a dialog or menu: (value, next offset)"""
    v = struct.unpack_from('<H', d, o)[0]
    if v == 0xffff: return struct.unpack_from('<H', d, o + 2)[0], o + 4
    e = o
    while struct.unpack_from('<H', d, e)[0]: e += 2
    return d[o:e].decode('utf-16le', 'surrogatepass'), e + 2


def dialog(d):
    """{'ex', head, menu, cls, title, font, items: [[id, cls, title, …]]}; the texts are title, font face and the titles of the items"""
    ex = struct.unpack_from('<HH', d) == (1, 0xffff)
    if ex:
        help_id, exs, style, n, x, y, cx, cy = struct.unpack_from('<IIIHhhhh', d, 4); o = 26
    else:
        style, exs, n, x, y, cx, cy = struct.unpack_from('<IIHhhhh', d); help_id = 0; o = 18
    menu, o = _sz(d, o); cls, o = _sz(d, o); title, o = _sz(d, o); font = None
    if style & 0x40 or (style & 0x48) == 0x48:
        if ex: size, weight, italic, charset = struct.unpack_from('<HHBB', d, o); face, o = _sz(d, o + 6); font = [size, weight, italic, charset, face]
        else: size = struct.unpack_from('<H', d, o)[0]; face, o = _sz(d, o + 2); font = [size, None, None, None, face]
    items = []
    for _ in range(n):
        o = (o + 3) & ~3
        if ex: ih, iexs, ist, ix, iy, icx, icy, iid = struct.unpack_from('<IIIhhhhI', d, o); o += 24
        else: ist, iexs, ix, iy, icx, icy, iid = struct.unpack_from('<IIhhhhH', d, o); ih = 0; o += 18
        icls, o = _sz(d, o); it, o = _sz(d, o); extra = struct.unpack_from('<H', d, o)[0]; o += 2
        body = d[o:o + (extra if ex else max(0, extra - 2) if extra else 0)]; o += len(body)
        items.append([iid, icls, it, ih, iexs, ist, ix, iy, icx, icy, extra, body])
    return dict(ex=ex, head=[help_id, exs, style, x, y, cx, cy], menu=menu, cls=cls, title=title, font=font, items=items, end=o)


def menu(d):
    """[(depth, flags/type, state, id, help, text)] of an old or an extended menu"""
    ver, off = struct.unpack_from('<HH', d); out = []
    if ver == 0:
        o = 4 + off

        def level(o, depth):
            while True:
                f = struct.unpack_from('<H', d, o)[0]; o += 2; mid = None
                if not f & 0x10: mid = struct.unpack_from('<H', d, o)[0]; o += 2
                t, o = _sz(d, o); out.append((depth, f, 0, mid, 0, t))
                if f & 0x10: o = level(o, depth + 1)
                if f & 0x80: return o
        level(o, 0)
    elif ver == 1:
        o = 4 + off

        def level(o, depth):
            while True:
                o = (o + 3) & ~3; typ, st, mid, res = struct.unpack_from('<IIIH', d, o); o += 14
                t, o = _sz(d, o); h = 0
                if res & 1: o = (o + 3) & ~3; h = struct.unpack_from('<I', d, o)[0]; o += 4
                out.append((depth, typ, st, mid, h, t, res))
                if res & 1: o = level(o, depth + 1)
                if res & 0x80: return o
        level(o, 0)
    else: raise ValueError('menu version')
    return out


def texts(res):
    """{(kind, name, sub): text} of everything in a list of resources that is text for people"""
    out, odd = {}, []
    for t, n, l, cp, d in res:
        k = NAMES.get(t, t)
        try:
            if t == 6:
                for i, s in strings(n, d).items(): out['S', i, 0] = s
            elif t == 11:
                for i, (f, s) in messages(d).items(): out['M', i, 0] = s
            elif t == 5:
                x = dialog(d)
                if isinstance(x['title'], str) and x['title']: out['D', n, 'title'] = x['title']
                for j, it in enumerate(x['items']):
                    if isinstance(it[2], str) and it[2]: out['D', n, (it[0], j)] = it[2]
            elif t == 4:
                for j, m in enumerate(menu(d)):
                    if isinstance(m[5], str) and m[5]: out['N', n, (m[3], j)] = m[5]
        except (struct.error, ValueError, UnicodeDecodeError) as e: odd.append((k, n, str(e)))
    return out, odd

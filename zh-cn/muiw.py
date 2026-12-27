"""Write a resource-only PE file (.mui) the way Microsoft's tools do. The frame (headers) comes from an existing file.
Proven by roundtrip.py: thousands of Microsoft's own files, taken apart and put together again, are identical byte for byte."""
import struct, hashlib


PAD = b'PADDINGXXPADDING'; ALIGN = 4


def fill(n): return (PAD * (n // 16 + 1))[:n]


def tree(res):
    """[(type, name, language, codepage, data)] in file order -> .rsrc section: (bytes, size of the directory part)"""
    types = []                                                                  # [(type, [(name, [(lang, cp, data)])])]
    for t, n, l, cp, d in res:
        if not types or types[-1][0] != t: types.append((t, []))
        if not types[-1][1] or types[-1][1][-1][0] != n: types[-1][1].append((n, []))
        types[-1][1][-1][1].append((l, cp, d))
    head = lambda ks: struct.pack('<IIHHHH', 0, 0, 4, 0, sum(isinstance(k, str) for k in ks), sum(not isinstance(k, str) for k in ks))
    size = lambda n: 16 + 8 * n
    o1 = size(len(types)); o2 = o1 + sum(size(len(ns)) for _, ns in types); o3 = o2 + sum(size(len(ls)) for _, ns in types for _, ls in ns)
    leaves = [x for _, ns in types for _, ls in ns for x in ls]; o4 = o3 + 16 * len(leaves)
    names, blob = {}, b''

    def key(k):
        nonlocal blob
        if not isinstance(k, str): return k
        if k not in names: names[k] = o4 + len(blob); blob += struct.pack('<H', len(k)) + k.encode('utf-16le')
        return names[k] | 0x80000000
    root, level2, level3, entries, data = head([t for t, _ in types]), b'', b'', b'', b''
    a, b, c = o1, o2, o3; todo = []
    for t, ns in types:                                                         # names are stored in the order of a walk down the tree
        key(t); [key(n) for n, _ in ns]
    for t, ns in types: root += struct.pack('<II', key(t), a | 0x80000000); a += size(len(ns))
    for t, ns in types:
        level2 += head([n for n, _ in ns])
        for n, ls in ns: level2 += struct.pack('<II', key(n), b | 0x80000000); b += size(len(ls))
    for t, ns in types:
        for n, ls in ns:
            level3 += head([0] * len(ls))
            for l, cp, d in ls: level3 += struct.pack('<II', l, c); c += 16
    first = (o4 + len(blob) + ALIGN - 1) & -ALIGN
    for l, cp, d in leaves:
        data += fill(-len(data) % 4); entries += struct.pack('<IIII', 0x2000 + first + len(data), len(d), cp, 0); data += d
    data += fill(-len(data) % 4); out = root + level2 + level3 + entries + blob
    return out + bytes(first - len(out)) + data, first


def checksum(d, at):
    d = d[:at] + bytes(4) + d[at + 4:]; s = 0
    n = len(d) + (-len(d) % 4); d = d + bytes(n - len(d))
    for v in struct.unpack(f'<{n // 4}I', d): s += v
    while s >> 32: s = (s & 0xffffffff) + (s >> 32)
    s = (s & 0xffff) + (s >> 16); s = (s & 0xffff) + (s >> 16); return s


def build(frame, res, mark=None):
    """frame: an existing .mui; its headers are kept, sizes, build mark and checksum are new. mark: 32 bytes, else made from the content."""
    f = bytearray(frame); nt = struct.unpack_from('<I', f, 0x3c)[0]; opt = nt + 24; sec = opt + struct.unpack_from('<H', f, nt + 20)[0]
    if f[sec:sec + 8] != b'.rdata\0\0' or f[sec + 40:sec + 48] != b'.rsrc\0\0\0' or struct.unpack_from('<IIII', f, sec + 8) != (176, 0x1000, 512, 512): raise ValueError('frame')
    rsrc, first = tree(res); raw = (len(rsrc) + 511) & ~511; virt = (len(rsrc) + 4095) & ~4095
    f = f[:0x400]; mark = mark or hashlib.sha256(rsrc).digest()
    struct.pack_into('<I', f, opt + 8, 512 + raw); struct.pack_into('<I', f, opt + 56, 0x2000 + virt); struct.pack_into('<I', f, opt + 96 + 16 + 4, len(rsrc))
    struct.pack_into('<II', f, sec + 40 + 8, virt, 0x2000); struct.pack_into('<I', f, sec + 40 + 16, raw)
    r = 0x200                                                                   # two debug entries, list of parts, 36 bytes of build mark
    p = f.index(b'.rsrc$02', r)                                                 # the sizes of parts here are those before the language tool added its own; left as they are
    m = f.index(struct.pack('<I', 32), p + 8); f[m + 4:m + 36] = mark
    for o in (r + 4, r + 28 + 4): f[o:o + 4] = mark[28:32]
    out = bytes(f) + rsrc + fill(raw - len(rsrc)); at = opt + 64
    return out[:at] + struct.pack('<I', checksum(out, at) + len(out)) + out[at + 4:]


def mark_of(d):
    p = d.find(b'.rsrc$02', 0x200); m = d.find(struct.pack('<I', 32), p + 8); return d[m + 4:m + 36]

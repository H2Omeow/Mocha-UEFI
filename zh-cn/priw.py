"""Make the .pri file of another language out of the en-US one: same names and numbers, other texts."""
import struct, sys
from pri import PRI, R, Bad


def frame(name, qual, flags, sflags, body):
    n = len(body) + 40; return name + struct.pack('<IHHII', qual, flags, sflags, n, 0) + body + struct.pack('<II', 0xDEF5FADE, n)


def raw_map(body):
    r = R(body); h = r.get('8H4I'); el, en, sch, rl, dcs, nt, n1, n2, n3, nc, dl, lt = h
    if el or en or rl or dl or lt: raise Bad('a map of another kind')
    start = r.o + 8 * nt + 4 * (n1 + n2 + n3); return h, body[:start], [struct.unpack_from('<BBHHH', body, start + 8 * i) for i in range(nc)], body[start + 8 * nc:]


def split(items):
    """Which data go into the first 32 KB (16-bit addresses): every one that still fits, in turn."""
    small, big, o = [], [], 0
    for i, d in enumerate(items):
        o = (o + 3) & ~3
        if o + len(d) <= 0x8000: small.append(i); o += len(d)
        else: big.append(i)
    return small, big


def data_section(items):
    """[bytes] in the order of their numbers (small ones first) -> body. Both parts end on a border of 8 bytes of the section."""
    small, big = split(items)
    if small + big != list(range(len(items))): raise Bad('order of the data')
    head = 12 + 4 * len(small) + 8 * len(big); blob = b''; pos = []
    for part in (small, big):
        for i in part: blob += bytes(-len(blob) % 4); pos.append((len(blob), len(items[i]))); blob += items[i]
        blob += bytes(-(head + len(blob)) % 8)
    n = len(small); return struct.pack('<IHHI', 0, n, len(big), len(blob)) + b''.join(struct.pack('<HH', *x) for x in pos[:n]) + b''.join(struct.pack('<II', *x) for x in pos[n:]) + blob


def encode(s, path=False):
    """(kind of value, bytes): ASCII where possible, else UTF-8 when shorter, else UTF-16: Microsoft's choice in all 82 files at hand. Paths have kinds of their own."""
    if s.isascii(): return (5 if path else 3), s.encode('ascii') + b'\0'
    a, b = s.encode('utf-8') + b'\0', s.encode('utf-16le') + b'\0\0'
    return ((6 if path else 4), a) if len(a) < len(b) else ((1 if path else 0), b)


def decode(kind, raw):
    s = raw.decode('utf-16le' if kind in (0, 1) else 'utf-8')
    if not s.endswith('\0') or '\0' in s[:-1]: raise Bad('end of a text')
    return s[:-1]


def language(body, old, new, fallback):
    """The section with the languages: one name for another of the same length, and its fallback score."""
    a, b = old.encode('utf-16le'), new.encode('utf-16le'); ndq, nq, nqs, nd, nidx, dl = struct.unpack_from('<6H', body); q0 = 12 + 4 * nd + 4 * nqs
    if len(a) != len(b) or body.count(a) != 1: raise Bad('language name')
    out = bytearray(body.replace(a, b)); n = 0
    for i in range(nq):
        o = q0 + 8 * i; idx, prio, fb, z = struct.unpack_from('<4H', out, o)
        if fb == 1000: struct.pack_into('<H', out, o + 4, fallback); n += 1
    if n != 1: raise Bad('fallback score')
    return bytes(out)


def write(magic, sections):
    """[(name, qual, flags, sflags, body)] -> file"""
    parts = [frame(*s) for s in sections]; start = 32 + 32 * len(parts); toc = b''; o = 0
    for s, p in zip(sections, parts): toc += s[0] + struct.pack('<HHIII', s[2], s[3], s[1], o, len(p)); o += len(p)
    total = start + o + 16; return magic + struct.pack('<HHIIIHHI', 0, 1, total, 32, start, len(parts), 0xffff, 0) + toc + b''.join(parts) + struct.pack('<II', 0xDEFFFADE, total) + magic


def make(template, value, old='EN-US', new='ZH-CN', fallback=0, order=None):
    """value(item number, position, old kind, old bytes) -> (kind, bytes). order: data in a given order (only for the check against Microsoft's files)"""
    x = PRI(template); mi, = x.desc['map']; di, = x.desc['decision']; h, head, cands, tail = raw_map(x.sections[mi]['body']); m = x.map(mi)
    who = {}                                                                    # candidate number -> (item, position)
    r = R(x.sections[mi]['body']); r.get('8H4I'); [r.get('II') for _ in range(h[5])]; g1 = [r.get('HH') for _ in range(h[6])]; g2 = [r.get('HH') for _ in range(h[7])]; it = [r.get('HH') for _ in range(h[8])]
    n1 = [len(d) for d in x.decisions(di)]
    for first, g in g1:
        size, fi = g2[g] if g < len(g2) else (1, g - len(g2))
        for k in range(size):
            d, c = it[fi + k]
            for j in range(n1[d]): who.setdefault(c + j, (first + k, j))
    if set(who) != set(range(len(cands))): raise Bad('candidates without a name')
    olddata = {s: x.data(s) for s in x.desc['data']}; stores = {s: ([], {}) for s in x.desc['data']}; out = []
    plan = []
    for c, (t, vt, src, idx, sec) in enumerate(cands):
        if t != 1 or src: raise Bad('candidate')
        kind, raw = value(*who[c], vt, olddata[sec][idx]); plan.append((kind, raw, sec))
    if order:
        for s in stores:
            for d in order[s]: stores[s][1].setdefault(d, len(stores[s][0])); stores[s][0].append(d)
    for kind, raw, sec in plan:
        items, index = stores[sec]
        if raw not in index: index[raw] = len(items); items.append(raw)
    for s, (items, index) in stores.items():                                    # numbers: those of the first part, then the others
        small, big = split(items); items[:] = [items[i] for i in small + big]; index.clear(); index.update((d, i) for i, d in reversed(list(enumerate(items))))
    for kind, raw, sec in plan: out.append(struct.pack('<BBHHH', 1, kind, 0, stores[sec][1][raw], sec))
    body = head + b''.join(out); body += bytes(-len(body) % 8); secs = []
    for i, s in enumerate(x.sections):
        b = s['body']
        if i == mi: b = body
        elif i == di: b = language(b, old, new, fallback)
        elif i in stores: b = data_section(stores[i][0])
        secs.append((s['id'], s['qual'], s['flags'], s['sflags'], b))
    return write(x.magic, secs)

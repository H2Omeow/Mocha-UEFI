"""Write string tables, message tables, dialogs and version data; each is the reverse of the reader in pe.py."""
import struct
from pe import strings, messages, dialog, _sz


def put_strings(name, texts):
    """{id: text} -> block `name` (16 strings)"""
    out = b''
    for i in range(16): s = texts.get((name - 1) * 16 + i, '').encode('utf-16le', 'surrogatepass'); out += struct.pack('<H', len(s) // 2) + s
    return out


def put_messages(data, texts):
    """The table `data` with other texts {id: text}: same numbers and blocks."""
    n = struct.unpack_from('<I', data)[0]; old = messages(data); at = 4 + 12 * n; head = struct.pack('<I', n); body = b''
    for i in range(n):
        lo, hi, _ = struct.unpack_from('<III', data, 4 + 12 * i); head += struct.pack('<III', lo, hi, at + len(body))
        for m in range(lo, hi + 1):
            f, s = old[m]; s = texts.get(m, s)
            if f & 1 or not s.isascii(): raw = s.encode('utf-16le', 'surrogatepass') + b'\0\0'; f |= 1
            else: raw = s.encode('latin-1') + b'\0'
            raw += bytes(-len(raw) % 4); body += struct.pack('<HH', len(raw) + 4, f) + raw
    return head + body


def _put(v): return struct.pack('<HH', 0xffff, v) if isinstance(v, int) else v.encode('utf-16le', 'surrogatepass') + b'\0\0'


def put_dialog(x):
    """The reverse of pe.dialog()"""
    help_id, exs, style, X, Y, cx, cy = x['head']; n = len(x['items'])
    out = struct.pack('<HHIIIHhhhh', 1, 0xffff, help_id, exs, style, n, X, Y, cx, cy) if x['ex'] else struct.pack('<IIHhhhh', style, exs, n, X, Y, cx, cy)
    out += _put(x['menu']) + _put(x['cls']) + _put(x['title'])
    if x['font']:
        size, weight, italic, charset, face = x['font']; out += (struct.pack('<HHBB', size, weight, italic, charset) if x['ex'] else struct.pack('<H', size)) + _put(face)
    for iid, icls, it, ih, iexs, ist, ix, iy, icx, icy, extra, body in x['items']:
        out += bytes(-len(out) % 4); out += struct.pack('<IIIhhhhI', ih, iexs, ist, ix, iy, icx, icy, iid) if x['ex'] else struct.pack('<IIhhhhH', ist, iexs, ix, iy, icx, icy, iid)
        out += _put(icls) + _put(it) + struct.pack('<H', extra) + body
    return out


def fixed_version(d):
    o = d.index(struct.pack('<I', 0xFEEF04BD)); return o, struct.unpack_from('<13I', d, o)


def put_version(zh, en, old, new):
    """The Chinese version data, with the build number of the English file"""
    a, b = str(old).encode('utf-16le'), str(new).encode('utf-16le')
    if len(a) != len(b): raise ValueError('length')
    o, f = fixed_version(en); p, g = fixed_version(zh); return (zh[:p] + struct.pack('<13I', *f) + zh[p + 52:]).replace(a, b)

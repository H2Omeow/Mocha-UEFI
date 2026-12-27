"""Name, version, language and key of a .NET assembly, read out of its metadata (ECMA-335, partition II). Offsets are checked by struct."""
import hashlib
import struct

from pe import PE


def assembly(data):
    """(name, version, culture, public key token)"""
    x = PE(data)
    head = x.off(x.dirs[14][0])
    root = x.off(struct.unpack_from('<I', data, head + 8)[0])
    if data[root:root + 4] != b'BSJB':
        raise ValueError('no metadata')
    p = root + 16 + struct.unpack_from('<I', data, root + 12)[0]
    count = struct.unpack_from('<H', data, p + 2)[0]
    p += 4
    streams = {}
    for _ in range(count):
        offset = struct.unpack_from('<I', data, p)[0]
        end = data.index(b'\0', p + 8)
        streams[data[p + 8:end].decode('ascii')] = root + offset
        p += 8 + ((end - p - 8) // 4 + 1) * 4
    t = streams['#~']
    heaps, valid = data[t + 6], struct.unpack_from('<Q', data, t + 8)[0]
    rows, p = {}, t + 24
    for i in range(64):
        if valid >> i & 1:
            rows[i] = struct.unpack_from('<I', data, p)[0]
            p += 4
    S, G, B = (4 if heaps & b else 2 for b in (1, 2, 4))

    def ix(bits, *tables):
        return 4 if max(rows.get(k, 0) for k in tables) >= 1 << 16 - bits else 2
    typ, one = ix(2, 2, 1, 0x1b), lambda k: ix(0, k)
    custom = ix(5, 6, 4, 1, 2, 8, 9, 10, 0, 14, 0x17, 0x14, 0x11, 0x1a, 0x1b, 0x20, 0x23, 0x26, 0x27, 0x28)
    size = {0: 2 + S + 3 * G, 1: ix(2, 0, 0x1a, 0x23, 1) + 2 * S, 2: 4 + 2 * S + typ + one(4) + one(6), 3: one(4), 4: 2 + S + B, 5: one(6),
            6: 8 + S + B + one(8), 7: one(8), 8: 4 + S, 9: one(2) + typ, 10: ix(3, 2, 1, 0x1a, 6, 0x1b) + S + B, 11: 2 + ix(2, 4, 8, 0x17) + B,
            12: custom + ix(3, 6, 10) + B, 13: ix(1, 4, 8) + B, 14: 2 + ix(2, 2, 6, 0x20) + B, 15: 6 + one(2), 16: 4 + one(4), 17: B,
            18: one(2) + one(0x14), 19: one(0x14), 20: 2 + S + typ, 21: one(2) + one(0x17), 22: one(0x17), 23: 2 + S + B,
            24: 2 + one(6) + ix(1, 0x14, 0x17), 25: one(2) + 2 * ix(1, 6, 10), 26: S, 27: B, 28: 2 + ix(1, 4, 6) + S + one(0x1a), 29: 4 + one(4), 30: 8, 31: 4}
    if rows.get(0x20) != 1:
        raise ValueError('no assembly')
    p += sum(rows[i] * size[i] for i in rows if i < 0x20)
    version = struct.unpack_from('<4H', data, p + 4)
    p += 16

    def heap(width):
        nonlocal p
        v = struct.unpack_from('<I' if width == 4 else '<H', data, p)[0]
        p += width
        return v

    def text(v):
        o = streams['#Strings'] + v
        return data[o:data.index(b'\0', o)].decode('utf-8')
    key, name, culture = heap(B), text(heap(S)), text(heap(S))
    o = streams['#Blob'] + key
    n = data[o]
    o, n = (o + 1, n) if n < 0x80 else (o + 2, (n & 0x3f) << 8 | data[o + 1])
    token = hashlib.sha1(data[o:o + n]).digest()[-8:][::-1].hex() if n else ''
    return name, '.'.join(map(str, version)), culture, token

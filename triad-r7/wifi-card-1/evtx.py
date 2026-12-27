#!/usr/bin/python3 -B
"""Read the records of a Windows .evtx copy. Read-only, host only.

  evtx.py FILE [--id 219,410] [--word mochawifi] [--from RECORD] [--last N]

One line per record: number, time (UTC+8), event ID, provider, values. SIDs of accounts are left out.
"""
import argparse
import datetime
import re
import struct

EPOCH = datetime.datetime(1601, 1, 1) + datetime.timedelta(hours=8)


def raw_records(data):
    if data[:8] != b'ElfFile\0':
        raise ValueError('not an .evtx file')
    for c in range(0x1000, len(data) - 0xffff, 0x10000):
        chunk = data[c:c + 0x10000]
        if chunk[:8] != b'ElfChnk\0':
            continue
        o = 0x200
        while o + 24 < 0x10000 and chunk[o:o + 4] == b'\x2a\x2a\0\0':
            size, number, when = struct.unpack_from('<IQQ', chunk, o + 4)
            if size < 28 or o + size > 0x10000 or struct.unpack_from('<I', chunk, o + size - 4)[0] != size:
                break
            yield number, EPOCH + datetime.timedelta(microseconds=when // 10), chunk, o
            o += size


def template_values(chunk, p):
    """[(type, bytes, offset)] of the template instance at p, or None."""
    if chunk[p] == 0x0f:
        p += 4
    if chunk[p] != 0x0c:
        return None
    where = struct.unpack_from('<I', chunk, p + 6)[0]
    p += 10
    if where == p:                                          # the template itself is stored here
        p += 24 + struct.unpack_from('<I', chunk, p + 20)[0]
    count = struct.unpack_from('<I', chunk, p)[0]
    p += 4
    if count > 200:
        return None
    table = [struct.unpack_from('<HB', chunk, p + 4 * i) for i in range(count)]
    p += 4 * count
    out = []
    for size, kind in table:
        out.append((kind, chunk[p:p + size], p))
        p += size
    return out


def show(kind, raw):
    if kind == 0x00 or not raw:
        return None
    if kind == 0x01:
        return raw.decode('utf-16le', 'replace').rstrip('\0')
    if kind == 0x81:
        return raw.decode('utf-16le', 'replace').rstrip('\0').split('\0')
    if kind in (0x03, 0x05, 0x07, 0x09):
        return int.from_bytes(raw, 'little', signed=True)
    if kind in (0x04, 0x06, 0x08, 0x0a):
        return int.from_bytes(raw, 'little')
    if kind == 0x0d:
        return bool(int.from_bytes(raw, 'little'))
    if kind in (0x14, 0x15):
        return hex(int.from_bytes(raw, 'little'))
    if kind == 0x11:
        return (EPOCH + datetime.timedelta(microseconds=int.from_bytes(raw, 'little') // 10)).strftime('%Y-%m-%d %H:%M:%S')
    if kind == 0x0f:
        a, b, c = struct.unpack_from('<IHH', raw)
        return '%08x-%04x-%04x-%s-%s' % (a, b, c, raw[8:10].hex(), raw[10:].hex())
    if kind == 0x13:
        return 'S-…' if len(raw) > 12 else 'S-1-5-%d' % int.from_bytes(raw[8:12], 'little')
    if kind == 0x0e:
        return raw[:24].hex() + ('…' if len(raw) > 24 else '')
    return '<%#x %s>' % (kind, raw[:16].hex())


def records(data):
    """dicts: number, time, id, provider, values — in record order."""
    out = []
    for number, when, chunk, o in raw_records(data):
        fixed = template_values(chunk, o + 24)
        if not fixed:
            continue
        # The System part: level, task, opcode … with the event ID as the first 16-bit value at index 3
        event = next((int.from_bytes(raw, 'little') for kind, raw, _ in fixed[3:4] if kind == 0x06), None)
        names = [show(kind, raw) for kind, raw, _ in fixed if kind == 0x01]
        inner = []
        for kind, raw, p in fixed:
            if kind == 0x21 and raw:
                try:
                    inner += [show(k, r) for k, r, _ in template_values(chunk, p) or []]
                except (struct.error, IndexError):
                    inner.append('<unreadable>')
        out.append(dict(number=number, time=when, id=event, provider=names[0] if names else '',
                        computer=None, values=inner))
    return sorted(out, key=lambda r: r['number'])


def line(r):
    text = re.sub(r'S-1-5-21[-0-9]+', '(account)', str(r['values']))
    return f"{r['number']:6d} {r['time']:%Y-%m-%d %H:%M:%S} {r['id']!s:>6} {r['provider'][:34]:34} {text}"


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument('file')
    cli.add_argument('--id', default='')
    cli.add_argument('--word', action='append', default=[])
    cli.add_argument('--from', dest='start', type=int, default=0)
    cli.add_argument('--last', type=int)
    cli.add_argument('--width', type=int, default=330)
    a = cli.parse_args()
    ids = {int(x) for x in a.id.split(',') if x}
    rows = [r for r in records(open(a.file, 'rb').read()) if r['number'] >= a.start]
    print(f"{len(rows)} records, {rows[0]['number']} to {rows[-1]['number']}" if rows else 'no records')
    pick = [r for r in rows if (not ids or r['id'] in ids) and
            (not a.word or any(w.lower() in line(r).lower() for w in a.word))]
    for r in pick[-a.last:] if a.last else pick:
        print(line(r)[:a.width])

#!/usr/bin/python3 -B
"""The deciding part of the driver, src/core.c, on the computer: which commands pass, the clock, the words of the board, and the partition table for Windows.
Every buffer that core.c gets ends at a page that cannot be read, so reading too far ends the test."""
from concurrent.futures import ProcessPoolExecutor
import ctypes as C
import json
import mmap
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / 'src'
SEND, SILENT, REFUSE, WRITE, STATUS = range(5)
OK = 0
NOT_SET = 0xffffffff
BOARD, NO_BIT, DELAYS, ANDROID = 1, 2, 4, 8
PROPERTIES = uuid.UUID('daffd814-6eba-4d8c-8a91-bc9bbf4aa301')
LINUX, RECOVERY = uuid.UUID('0FC63DAF-8483-4772-8E79-3D69D8477DE4'), uuid.UUID('DE94BBA4-06D1-4D40-A16A-BFD50179D6AC')
BASIC = uuid.UUID('EBD0A0A2-B9E5-4433-87C0-68B6B72699C7')
NO_LETTER = 1 << 63


class Chip(C.Structure): _fields_ = [('compatible', C.c_char_p), ('flags', C.c_uint)]
class Settings(C.Structure): _fields_ = [('chip', C.POINTER(Chip))] + [(n, C.c_uint) for n in ('width', 'max_khz', 'clock_hz', 'table', 'tap', 'trim')]
class Command(C.Structure): _fields_ = [(n, C.c_ubyte) for n in ('index', 'app', 'data', 'write')] + [('size', C.c_ushort), ('blocks', C.c_ushort), ('argument', C.c_uint)]
class Size(C.Structure): _fields_ = [('sectors', C.c_uint)] + [(n, C.c_ubyte) for n in ('revision', 'types', 'boot')]
class Table(C.Structure): _fields_ = [(n, C.c_uint) for n in ('entries', 'count', 'crc')] + [('disk', C.c_ubyte * 16)]
class View(C.Structure): _fields_ = [(n, C.c_uint) for n in ('sectors', 'found', 'shown', 'left_out', 'shortened')] + [(n, C.c_ubyte * 512) for n in ('first', 'front', 'back')] + [('entries', C.c_ubyte * 16384)]


def need(condition, message='wrong'):
    if not condition: raise SystemExit('FAILED: ' + str(message))


STRICT = True           # ../defects.py puts mistakes into the source, and the test has to find them, not the compiler


def library(work):
    out = work / 'core.so'
    subprocess.run(['gcc', '-std=c99', *(('-Wall', '-Wextra', '-Werror') if STRICT else ('-w',)), '-O1', '-g', '-shared', '-fPIC', '-fsanitize=undefined', '-fno-sanitize-recover=all',
                    '-fsanitize-undefined-trap-on-error', '-o', out, SRC / 'core.c'], check=True)
    core = C.CDLL(str(out))
    core.emmc_view_sector.restype = C.c_void_p
    core.emmc_view_sector.argtypes = [C.c_void_p, C.c_uint]
    for f in ('emmc_crc', 'emmc_status_errors', 'emmc_speed', 'emmc_divider', 'emmc_new_width', 'emmc_place', 'emmc_table_sectors'): getattr(core, f).restype = C.c_uint
    core.emmc_new_width.argtypes = [C.c_uint]
    core.emmc_status_errors.argtypes = [C.c_uint]
    return core


class Guard:
    """Memory whose end is the end of what may be read."""

    def __init__(self, pages):
        self.size = pages * 4096
        self.map = mmap.mmap(-1, self.size + 4096)
        self.base = C.addressof(C.c_char.from_buffer(self.map))
        need(C.CDLL(None, use_errno=True).mprotect(C.c_void_p(self.base + self.size), C.c_size_t(4096), 0) == 0, 'mprotect')

    def put(self, data):
        self.map[self.size - len(data):self.size] = data
        return C.c_void_p(self.base + self.size - len(data))

    def get(self, n): return bytes(self.map[self.size - n:self.size])


# ---- commands ----

def gate(core):
    def ask(index, argument=0, app=0, data=0, write=0, size=0, blocks=0):
        return core.emmc_gate(C.byref(Command(index, app, data, write, size, blocks, argument)))
    plain = {0: [0], 1: [0, 0x40ff8000], 2: [0], 3: [0x10000, 0xffff0000], 7: [0, 0x10000], 9: [0x10000], 10: [0x10000], 12: [0], 13: [0x10000], 16: [512]}
    arguments = [0, 1, 512, 1024, 0x7fff, 0x8000, 0xffff, 0x10000, 0x18000, 0x40ff8000, 0xffff0000, 0xffffffff]
    n = 0
    for index in range(256):
        for argument in arguments:
            n += 1
            need(ask(index, argument, app=1) == SILENT, 'app command')
            if index == 6: continue
            got = ask(index, argument)
            free = index in (1, 2, 7, 9, 10)
            allowed = free or (index in (3, 12, 13) and not argument & 0xffff) or (index == 0 and argument == 0) or (index == 16 and argument == 512)
            need((got == SEND) == allowed, f'CMD{index} {argument:#x}')
            need(got != STATUS, 'answered')
        for write in (0, 1):
            for size in (0, 1, 4, 8, 64, 511, 512, 513, 1024, 65535):
                for blocks in (0, 1, 2, 128, 65535):
                    n += 1
                    got = ask(index, 0x1234, 0, 1, write, size, blocks)
                    if write: need(got == (STATUS if index == 19 else WRITE), f'CMD{index} with data to the chip')
                    else:
                        allowed = size == 512 and (index in (8, 17) and blocks == 1 or index == 18 and blocks > 0)
                        need((got == SEND) == allowed and (got == STATUS) == (index == 14), f'CMD{index} read {size} x {blocks}: {got}')
    for a in plain:
        for argument in plain[a]: need(ask(a, argument) == SEND, f'CMD{a} is needed')
    # CMD6: what it does is in the argument. Everything that may pass, and nothing else.
    fine = {3 << 24 | i << 16 | v << 8 | s for i, vs in ((175, range(2)), (185, range(2)), (183, range(3)), (187, range(256))) for v in vs for s in range(2)}
    answered = {0} | {3 << 24 | 179 << 16 | v << 8 | s for v in range(0, 256, 8) for s in range(2)}       # nothing to change: the command set, the user area
    f, one = core.emmc_gate, Command(6, 0, 0, 0, 0, 0, 0)
    at = C.byref(one)
    for access in range(4):
        for index in range(256):
            for value in range(256):
                one.argument = v = access << 24 | index << 16 | value << 8
                got = f(at)
                n += 1
                need(got == (STATUS if v in answered else SEND if v in fine else REFUSE), f'CMD6 {v:#x}')
    for _ in range(200000):
        one.argument = v = random.getrandbits(32) if _ & 1 else random.choice(sorted(fine)[:4]) ^ 1 << random.randrange(32)
        got = f(at)
        n += 1
        need(got == (STATUS if v in answered else SEND if v in fine else REFUSE), f'CMD6 {v:#x}')
    for v in fine: need(core.emmc_new_width(v) == ({0: 1, 1: 4, 2: 8}[v >> 8 & 255] if v >> 16 & 255 == 183 else 0), 'width')
    need(core.emmc_new_width(0) == 0 and core.emmc_new_width(0x03b70300) == 0 and core.emmc_new_width(0x01b70200) == 0)
    # Status bits that belong to the command itself, and the ones that only say something about the one before or about the state.
    for bit in range(32): need(bool(core.emmc_status_errors(1 << bit)) == (bit in (31, 30, 29, 26, 21, 20, 19)), f'status bit {bit}')
    need(core.emmc_status_errors(0x900) == 0)
    g = Guard(1)
    for width, n_, want in ((8, 8, b'\xaa\x55' + bytes(6)), (4, 4, b'\xaf' + bytes(3)), (8, 1, b'\0'), (4, 1, b'\xaf'), (8, 0, b''), (4, 0, b'')):
        at_ = g.put(b'\xcc' * n_)
        core.emmc_bus_test(width, at_, n_)
        need(g.get(n_) == want, 'bus test')
    return n


# ---- clock ----

def clock(core):
    n, bits = 0, C.c_ushort()
    for hz in (1000000, 12000000, 25000000, 48000000, 50000000, 52000000, 99999999, 100000000, 200000000, 208000000, 255000000, 408000000, 416000000):
        for wide in (0, 1):
            can = [1] + list(range(2, 2047, 2)) if wide else [1 << i for i in range(9)]
            for khz in [1, 100, 399, 400, 401, 20000, 24000, 25000, 26000, 47999, 48000, 48001, 50000, 52000, 100000, 400000, *(random.randrange(100, 60000) for _ in range(60))]:
                n += 1
                got = core.emmc_divider(hz, khz, wide, C.byref(bits))
                best = next((d for d in can if hz <= d * khz * 1000), 0)        # the smallest divider that is slow enough
                if not best: need(got == 0 and bits.value == 0, f'{hz} {khz}'); continue
                need(got == hz // best // 1000 and got <= khz, f'{hz} {khz} {wide}: {got}, not / {best}')
                code = bits.value >> 8 | (bits.value >> 6 & 3) << 8
                need(not bits.value & 0x3f and (code * 2 or 1) == best, f'bits {bits.value:#x}')
    need(core.emmc_divider(0, 400, 1, C.byref(bits)) == 0 and core.emmc_divider(48000000, 0, 1, C.byref(bits)) == 0 and core.emmc_divider(48000000, 0xffffffff, 1, C.byref(bits)) == 0)
    need(core.emmc_divider(48000000, 400, 1, C.byref(bits)) == 400 and core.emmc_divider(48000000, 52000, 1, C.byref(bits)) == 48000 and bits.value == 0)
    for khz, fast, most, want in ((400, 0, 0, 400), (52000, 0, 0, 26000), (52000, 1, 0, 52000), (200000, 1, 0, 52000), (52000, 1, 24000, 24000), (400, 1, 24000, 400), (26000, 0, 200000, 26000)):
        need(core.emmc_speed(khz, fast, most) == want, 'speed')
    return n


# ---- the words of the board ----

def pack(value):
    """As acpi.sys of 15035 writes one argument: type, length, at least four bytes, the next one right behind it."""
    if isinstance(value, int): kind, data = 0, struct.pack('<I', value & 0xffffffff)
    elif isinstance(value, str): kind, data = 1, value.encode() + b'\0'
    elif isinstance(value, bytes): kind, data = 2, value
    else: kind, data = 3, b''.join(map(pack, value))
    return struct.pack('<HH', kind, len(data)) + data.ljust(4, b'\0')


def dsd(core):
    g = Guard(8)
    tegra = 'nvidia,tegra124-sdhci'

    def ask(data):
        s = Settings()
        core.emmc_defaults(C.byref(s))
        r = core.emmc_dsd(g.put(data), len(data), C.byref(s))
        return r, s

    def words(*pairs): return pack(PROPERTIES.bytes_le) + pack([list(p) for p in pairs])
    r, s = ask(b'')
    need(r == OK and s.chip.contents.flags == 0 and s.width == s.max_khz == s.clock_hz == s.table == 0 and s.tap == s.trim == NOT_SET, 'nothing said')
    full = words(('compatible', tegra), ('bus-width', 8), ('nvidia,default-tap', 4), ('nvidia,default-trim', 4), ('gpt-sector', 4095))
    r, s = ask(full)
    need(r == OK and s.chip.contents.flags == BOARD | NO_BIT | DELAYS | ANDROID and (s.width, s.tap, s.trim, s.table, s.max_khz, s.clock_hz) == (8, 4, 4, 4095, 0, 0), 'the tablet')
    r, s = ask(words(('max-frequency', 200000000), ('clock-frequency', 100000000), ('bus-width', 4), ('something-else', 7), ('a-list', [1, 'x', b'yz'])))
    need(r == OK and s.chip.contents.flags == 0 and (s.width, s.max_khz, s.clock_hz) == (4, 200000, 100000000), 'a plain controller')
    r, s = ask(words(('compatible', ['nvidia,tegra132-sdhci', tegra])))
    need(r == OK and s.chip.contents.flags & BOARD, 'a list of names')
    r, s = ask(pack(uuid.uuid4().bytes) + pack([['bus-width', 3]]) + words(('bus-width', 4)))
    need(r == OK and s.width == 4, 'words of another kind come first')
    for bad in (words(('compatible', 'nvidia,tegra124')), words(('compatible', tegra + 'x')), words(('compatible', 'NVIDIA,tegra124-sdhci')), words(('compatible', ['a', 'b'])), words(('compatible', 5)),
                words(('bus-width', 1)), words(('bus-width', 16)), words(('bus-width', '8')), words(('max-frequency', 400)), words(('clock-frequency', '1')), words(('gpt-sector', 'x')),
                words(('nvidia,default-tap', 256)), words(('nvidia,default-trim', 32)), words((5, 6)), words(('bus-width',)), words(()),
                pack(PROPERTIES.bytes_le) + pack(5), pack(PROPERTIES.bytes_le), pack('x') + pack([]), pack(PROPERTIES.bytes_le[:8]) + pack([]), pack(PROPERTIES.bytes_le) + pack(['bus-width', 8])):
        r, s = ask(bad)
        need(r != OK, f'taken although wrong: {bad!r}')
    n = 0
    for length in range(len(full)):
        r, s = ask(full[:length])
        need(r != OK or not length, f'cut off at {length}')
    for _ in range(60000):
        n += 1
        data = bytearray(random.choice((full, full * 2, words(('compatible', ['x', tegra]), ('bus-width', 4)))))
        for _ in range(random.randrange(1, 5)):
            i = random.randrange(len(data))
            how = random.randrange(4)
            if how == 0: data[i] = random.getrandbits(8)
            elif how == 1: data[i] ^= 1 << random.randrange(8)
            elif how == 2: del data[i:i + random.randrange(1, 9)]
            else: data[i:i] = random.randbytes(random.randrange(1, 9))
            if not data: data = bytearray(1)
        r, s = ask(bytes(data))
        need(s.width in (0, 4, 8) and (s.tap <= 255 or s.tap == NOT_SET) and (s.trim <= 31 or s.trim == NOT_SET) and s.chip.contents.flags in (0, 15) and (not s.max_khz or s.max_khz >= 1000), 'a value that cannot be')
    for _ in range(20000):
        n += 1
        ask(random.randbytes(random.randrange(200)))
    return n


# ---- the partition table ----

def entry(kind, ident, first, last, flags=0, name=''):
    return struct.pack('<16s16sQQQ72s', kind, ident, first, last, flags, name.encode('utf-16le'))


def head(here, other, first, last, disk, entries_at, raw, count=128, size=92, per=128):
    h = bytearray(struct.pack('<8sIIIIQQQQ16sQIII', b'EFI PART', 0x10000, size, 0, 0, here, other, first, last, disk, entries_at, count, per, zlib.crc32(raw)).ljust(size, b'\0'))
    h[16:20] = struct.pack('<I', zlib.crc32(h))
    return bytes(h).ljust(512, b'\0')


def of_tablet():
    """Names and sizes of its 29 partitions in their order, as read from Android on 2026-12-23. Where they start is not known."""
    r = json.loads((HERE.parents[1] / '2026-12-23T212557+0800-android-boot-partition.json').read_text())['partitions']
    parts = sorted(r.items(), key=lambda p: int(p[1]['device'].rpartition('p')[2]))
    need(len(parts) == 29 and all(not p['bytes'] % 512 for _, p in parts), 'the partitions of the tablet')
    return [(name, p['bytes'] // 512) for name, p in parts]


def expected(parts, sectors):
    """What the view should have, worked out again from the rules: nothing over the table, no overlap."""
    seen, out, shorter = [], 0, 0
    for kind, ident, first, last in parts:
        if kind == bytes(16): continue
        cut = sectors - 33 <= last < sectors
        if cut: last = sectors - 34
        if first < 34 or last >= sectors or first > last or any(first <= b and last >= a for a, b in seen): out += 1; continue
        seen.append((first, last))
        shorter += cut
    return seen, out, shorter


class Disk:
    def __init__(self, core, guard): self.core, self.guard, self.view = core, guard, View()

    def look(self, data, here, entries, sectors, boot=32, gpt=4095, flags=ANDROID):
        """As look() in emmc.c, with the sectors of the test."""
        core, v = self.core, self.view
        C.memset(C.byref(v), 0xee, C.sizeof(v))
        chip = Chip(b'', flags)
        s, z = Settings(C.pointer(chip), 8, 0, 0, gpt, 4, 4), Size(sectors, 7, 0x57, boot)
        for n in range(9):
            place = core.emmc_place(C.byref(s), C.byref(z), n)
            if not place: return None
            if place != here: continue
            t = Table()
            if core.emmc_table(self.guard.put(data), place, sectors, C.byref(t)): return None
            k = core.emmc_table_sectors(C.byref(t))
            need(0 < k <= 32 and 0 < t.entries and t.entries + k <= sectors, f'reads outside the chip: {t.entries} + {k} of {sectors}')
            C.memmove(v.entries, entries.ljust(16384, b'\xdd'), 16384)
            return v if core.emmc_view(C.byref(v), C.byref(t), place, sectors) else None

    def sector(self, n):
        p = self.core.emmc_view_sector(C.byref(self.view), n)
        return C.string_at(p, 512) if p else None


def check_view(d, sectors, seen, out, shorter):
    """The view must be a whole table by the UEFI rules, in front and at the end."""
    v = d.view
    got, want = (v.sectors, v.shown, v.left_out, v.shortened), (sectors, len(seen), out, shorter)
    need(got == want, f'sectors, shown, left out, shortened: {got}, not {want}')
    first = d.sector(0)
    need(first[510:] == b'\x55\xaa' and first[446:462] == struct.pack('<4B4BII', 0, 0, 2, 0, 0xee, 255, 255, 255, 1, sectors - 1) and not any(first[:446]) and not any(first[462:510]), 'MBR')
    for here, other, at in ((1, sectors - 1, 2), (sectors - 1, 1, sectors - 33)):
        h = d.sector(here)
        raw = b''.join(d.sector(at + i) for i in range(32))
        disk = h[56:72]
        need(h == head(here, other, 34, sectors - 34, disk, at, raw), 'head of the table')
        rows = [struct.unpack_from('<16s16sQQQ72s', raw, 128 * i) for i in range(128)]
        used = [r for r in rows if r[0] != bytes(16)]
        need([(r[2], r[3]) for r in used] == seen, 'partitions')
        need(all(r[0] == RECOVERY.bytes_le and r[4] == NO_LETTER | 1 for r in used) and all(not any(b''.join((r[0], r[1], r[5]))) and not r[2] and not r[3] for r in rows if r[0] == bytes(16)), 'types')
        need(len({r[1] for r in used}) == len(used) and all(any(r[1]) for r in used), 'the same name twice')
    for n in (34, 35, 4095, sectors // 2, sectors - 34, sectors, sectors + 1, 0xffffffff):
        if 34 <= n < sectors - 33 or sectors <= n < 1 << 32: need(d.sector(n) is None, f'sector {n} is not as on the chip')


def tables(core, work):
    g = Guard(1)
    d = Disk(core, g)
    kind, count = LINUX.bytes_le, 0
    need(core.emmc_crc(b'123456789', 9) == 0xcbf43926 == zlib.crc32(b'123456789'))
    sizes = of_tablet()
    names, lengths = zip(*sizes)
    need(sum(lengths) == 122134528, f'{sum(lengths)} sectors')
    # As Tegra lays it out: the table in the last of 4096 sectors, its entries in front of it. The rest of the chip is not known, so several ways.
    for start in (0, 4096, 8192):
        for sectors in (122142720, 122142720 + 16384, 122159104 + 8192):
            for entries_at in (4095 - 32, 4096 - 64, 2):
                at, parts, raw, disk = start, [], b'', uuid.uuid4().bytes
                for n, name in zip(lengths, names):
                    parts.append((uuid.uuid4().bytes, uuid.uuid4().bytes, at, at + n - 1))
                    raw += entry(*parts[-1], 0, name)
                    at += n
                raw = raw.ljust(16384, b'\0')
                h = head(4095, sectors - 1, 34, sectors - 34, disk, entries_at, raw)
                need(d.look(h, 4095, raw, sectors) is not None, f'no view: start {start}')
                seen, out, shorter = expected(parts, sectors)
                need(out == (start == 0) and shorter == (start + 122134528 == sectors) and d.view.found == 4095, f'left out {out}, shortened {shorter}')
                check_view(d, sectors, seen, out, shorter)
                ids = [d.sector(2 + i // 4)[128 * (i % 4) + 16:][:16] for i in range(29)]
                need(not {p[1] for p in parts} & set(ids), 'a name from the chip, under which Windows may have kept a letter')
                count += 1
    # The tool of Linux has to agree, on a file with the view in its place.
    small = 1 << 21
    image = work / 'view.img'
    parts = [(uuid.uuid4().bytes, uuid.uuid4().bytes, 4096 + 65536 * i, 4096 + 65536 * i + 65535) for i in range(29)]
    parts.append((uuid.uuid4().bytes, uuid.uuid4().bytes, 4096 + 65536 * 29, small - 1))       # up to the last sector
    raw = b''.join(entry(*p, 0, f'P{i}') for i, p in enumerate(parts)).ljust(16384, b'\0')
    need(d.look(head(4095, small - 1, 34, small - 34, uuid.uuid4().bytes, 4063, raw), 4095, raw, small) is not None)
    seen, out, shorter = expected(parts, small)
    check_view(d, small, seen, out, shorter)
    with open(image, 'wb') as f:
        f.truncate(small * 512)
        for n in [*range(34), *range(small - 33, small)]: f.seek(n * 512); f.write(d.sector(n))
    text = subprocess.run(['sgdisk', '-v', '-p', image], capture_output=True, text=True, env={'LC_ALL': 'C', 'PATH': '/usr/sbin:/usr/bin:/sbin:/bin'})
    need(not text.returncode and 'No problems found' in text.stdout, text.stdout + text.stderr)
    rows = [l.split() for l in text.stdout.splitlines() if l.strip() and l.split()[0].isdigit()]
    need([(int(r[1]), int(r[2])) for r in rows] == seen and all(r[5] == '2700' for r in rows), 'sgdisk sees other partitions')
    # Tables that are wrong, and tables that are only strange.
    good = head(4095, small - 1, 34, small - 34, uuid.uuid4().bytes, 4063, raw)
    for i in range(92):
        for bit in range(8):
            bad = bytearray(good); bad[i] ^= 1 << bit
            need(d.look(bytes(bad), 4095, raw, small) is None, f'a wrong head was taken, byte {i}')
    for i in range(0, len(raw), 37):
        bad = bytearray(raw); bad[i] ^= 0x10
        need(d.look(good, 4095, bytes(bad), small) is None, 'wrong entries were taken')
    for kw in (dict(per=256), dict(per=64), dict(count=0), dict(count=129), dict(count=0xffffffff), dict(size=88), dict(size=508)):
        want = kw.get('size') == 508
        at = kw.get('count', 128)
        h = head(4095, small - 1, 34, small - 34, uuid.uuid4().bytes, 4063, raw[:128 * at] if at <= 128 else raw, **kw)
        need((d.look(h, 4095, raw, small) is not None) == want, str(kw))
    for at in (0, small - 31, small, 1 << 32, (1 << 64) - 1): need(d.look(head(4095, 0, 0, 0, bytes(16), at, raw), 4095, raw, small) is None, f'entries at {at}')
    need(d.look(head(4094, 0, 0, 0, bytes(16), 4063, raw), 4095, raw, small) is None, 'a table that says that it is somewhere else')
    for _ in range(3000):
        count += 1
        sectors = random.choice((134, 200, 4096, small, 0xffffffff))
        n = random.choice((1, 3, 4, 5, 29, 127, 128))
        parts = []
        for i in range(n):
            a = random.choice((0, 1, 33, 34, 35, random.randrange(sectors), sectors - 34, sectors - 33, sectors - 1, sectors, (1 << 64) - 1))
            b = random.choice((a, a + random.randrange(1000), sectors - 34, sectors - 33, sectors - 1, sectors, random.randrange(sectors), (1 << 64) - 1)) & (1 << 64) - 1
            parts.append((random.choice((bytes(16), uuid.uuid4().bytes, kind)), random.choice((bytes(16), b'A' * 16, uuid.uuid4().bytes)), a, b))
        raw = b''.join(entry(*p, random.getrandbits(64), 'x' * random.randrange(36)) for p in parts)
        here = sectors - 1
        got = d.look(head(here, 1, 34, sectors - 34, random.choice((bytes(16), uuid.uuid4().bytes)), 2, raw, n), here, raw, sectors, 0, 0)
        seen, out, shorter = expected(parts, sectors)
        need((got is not None) == bool(seen), f'{len(seen)} partitions')
        if got: check_view(d, sectors, seen, out, shorter)
        else: need(d.view.sectors == 0 and d.sector(0) is None and d.sector(1) is None, 'half a view')
    # Where it looks, and what Windows can read without help.
    chip = Chip(b'', ANDROID)
    s, z = Settings(C.pointer(chip), 8, 0, 0, 4095, 4, 4), Size(122142720, 7, 0x57, 32)
    places = lambda: [p for p in (core.emmc_place(C.byref(s), C.byref(z), n) for n in range(9)) if p]
    need(places() == [4095, 122142720 - 32 * 512 - 1, 122142719], f'{places()}')
    s.table = 0; chip.flags = 0
    need(places() == [], 'a board that says nothing is left alone')
    s.table = 1 << 31
    need(places() == [], 'outside')
    z.sectors = 2; chip.flags = ANDROID; z.boot = 255
    need(places() == [], 'a tiny chip')
    usual = lambda zero, one, n=small: core.emmc_usual(g.put(zero + one), C.c_void_p(g.base + g.size - 512), n)
    whole = head(1, small - 1, 34, small - 34, uuid.uuid4().bytes, 2, raw)
    need(usual(bytes(512), whole) and not usual(bytes(512), bytes(512)) and not usual(bytes(512), good) and not usual(b'\xeb' * 510 + b'\x55\xaa', bytes(512)), 'usual')
    mbr = lambda *rows: bytes(446) + b''.join(struct.pack('<B3sB3sII', *r) for r in rows).ljust(64, b'\0') + b'\x55\xaa'
    need(usual(mbr((0x80, b'', 7, b'', 2048, 1000), (0, b'', 0xc, b'', 4096, 1000)), bytes(512)), 'an old table')
    for bad in ((0, b'', 0xee, b'', 1, small - 1), (0, b'', 7, b'', 0, 5), (0, b'', 7, b'', 5, 0), (0, b'', 7, b'', 5, small), (1, b'', 7, b'', 5, 5), (0, b'', 0, b'', 0, 0)):
        need(not usual(mbr(bad), bytes(512)), f'{bad}')
    for _ in range(20000): core.emmc_usual(g.put(random.randbytes(1022) + b'\x55\xaa'), C.c_void_p(g.base + g.size - 512), small)
    ext = bytearray(random.randbytes(512))
    core.emmc_size(g.put(bytes(ext)), C.byref(z))
    need((z.sectors, z.revision, z.types, z.boot) == (int.from_bytes(ext[212:216], 'little'), ext[192], ext[196], ext[226]))
    return count


PARTS = [('命令过滤', lambda core, work: gate(core), '种情况，正确'), ('时钟', lambda core, work: clock(core), '种情况，正确'),
         ('硬件描述', lambda core, work: dsd(core), '份乱数据，没有越界'), ('分区表', tables, '份，正确；sgdisk 也认')]


def part(i, seed):
    random.seed(f'{seed}-{i}')
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-emmc-core-') as tmp:
        try: return PARTS[i][1](library(Path(tmp)), Path(tmp)), None
        except SystemExit as e: return 0, str(e)


def main():
    seed = sys.argv[1] if len(sys.argv) > 1 else '1'
    bad = 0
    with ProcessPoolExecutor(4) as pool:
        for (name, _, text), (n, error) in zip(PARTS, pool.map(part, range(len(PARTS)), [seed] * len(PARTS))):
            print(name, error or f'{n} {text}')
            bad |= bool(error)
    if bad: raise SystemExit(1)
    print('OK')


if __name__ == '__main__':
    main()

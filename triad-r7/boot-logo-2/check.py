"""Start programs with the linked logo code in a processor emulator (used by build.py). Host only; nothing touches a device.

The whole of __wrap_do_bootefi_exec runs as linked. Models: the services of U-Boot that it calls (memory, protocols, table root,
console routes), the screen behind the GOP, and the started program, which only notes what it finds. The program lies in memory
as U-Boot's PE loader leaves it; reads beside it are recorded.
"""
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MEDIA = ROOT / '.deps/windows-media/15035-arm32'
OLD = ROOT / 'build/mocha15035-storage/pio-1m/boot-logo/windows-15035-logo-1536x2048.bmp'      # what the firmware had inside until now
HIGH, WIDE = 2048, 1536
HANDLE, IMAGE, SPACE, HEAP, TABLES = 0x7f000040, 0x90000000, 0x10000, 0xa0000000, 0xb0000000
BMP, PIXELS = HEAP, HEAP + 0x80000
NAMES = ('FACP', 'APIC', 'CSRT', 'SSDT')
BLACK = bytes(4)


class Failure(Exception):
    pass


def need(ok, message):
    if not ok:
        raise Failure(message)


def in_memory(data):
    """The headers and the sections, each at its address."""
    pe, = struct.unpack_from('<I', data, 60)
    count, optional = struct.unpack_from('<H', data, pe + 6)[0], struct.unpack_from('<H', data, pe + 20)[0]
    rows = [struct.unpack_from('<4I', data, pe + 24 + optional + 40 * i + 8) for i in range(count)]
    out = bytearray(max(at + size for size, at, _, _ in rows))
    head, = struct.unpack_from('<I', data, pe + 24 + 60)
    out[:head] = data[:head]
    for size, at, raw, where in rows:
        part = data[where:where + min(raw, size)]
        out[at:at + len(part)] = part
    return out


def text(name, value):
    """One string of a version resource."""
    key = name.encode('utf-16le') + b'\0\0'
    head = struct.pack('<3H', 0, len(value) + 1, 1) + key
    head += bytes(-len(head) % 4)
    out = head + value.encode('utf-16le') + b'\0\0'
    out = struct.pack('<H', len(out)) + out[2:]
    return out + bytes(-len(out) % 4)


def program(strings=(), outside=(), magic=0x10b):
    """A small made-up ARM program; strings go into its resources, outside into its code."""
    code = b'\x70\x47' * 64 + b''.join(text(*x) for x in outside)
    code += bytes(-len(code) % 512)
    data = bytes(64) + b''.join(text(*x) for x in strings) if strings else b''
    out = bytearray(0x2000 + max(len(data), 512))
    out[:2] = b'MZ'
    struct.pack_into('<I', out, 60, 0x80)
    struct.pack_into('<4s7H', out, 0x80, b'PE\0\0', 0x1c2, 2, 0, 0, 0, 0, 224)
    struct.pack_into('<H', out, 0x98, magic)
    struct.pack_into('<I', out, 0x98 + 56, len(out))
    struct.pack_into('<I', out, 0x98 + 92, 16)
    if data:
        struct.pack_into('<2I', out, 0x98 + 96 + 16, 0x2000, len(data))
    out[0x1000:0x1000 + len(code)] = code
    out[0x2000:0x2000 + len(data)] = data
    return out


class Start:
    """One start. broken: a service that fails, or the size of a smaller screen."""

    def __init__(self, hc, binary, symbols, memory, size=None, base=True, broken=None):
        vm = self.vm = hc.machine(binary, symbols)
        s, m, uc, R = vm.s, vm.uc, hc.board, hc.R
        m.mem_write(s['__bss_start'], bytes(s['__bss_end'] - s['__bss_start']))
        size = len(memory) if size is None else size
        lo, hi = IMAGE - SPACE, IMAGE + (len(memory) + 4095 & ~4095) + SPACE
        m.mem_map(lo, hi - lo)
        m.mem_write(lo, b'\xcc' * (hi - lo))
        m.mem_write(IMAGE, bytes(memory))
        m.mem_map(HEAP, 0x100000)
        m.mem_write(HEAP, b'\xa5' * 0x100000)
        m.mem_map(TABLES, 0x10000)
        self.beside, self.written = [], []
        m.hook_add(uc.UC_HOOK_MEM_READ, lambda _m, _k, at, n, _v, _: IMAGE <= at and at + n <= IMAGE + size or self.beside.append(hex(at - IMAGE)), begin=lo, end=hi - 1)
        m.hook_add(uc.UC_HOOK_MEM_WRITE, lambda _m, _k, at, n, _v, _: self.written.append(hex(at)), begin=lo, end=hi - 1)
        self.root = self.tables(m)
        self.now, self.screen = self.root, {'text': 'our own lines'}
        self.console, self.freed, self.started, self.pool, self.waits = {1: 'serial,vidconsole', 2: 'serial,vidconsole'}, [], None, [], 0
        loaded, gop, mode, info = (R + n for n in (0x4000, 0x4100, 0x4200, 0x4300))
        m.mem_write(loaded, bytes(64))
        for off, value in ((32, IMAGE if base else 0), (40, size & 0xffffffff), (44, 0)):
            vm.put(loaded + off, value)
        vm.put(gop + 12, mode)
        vm.put(mode + 8, info)
        for off, value in ((4, WIDE), (8, 400 if broken == 'screen' else HIGH)):
            vm.put(info + off, value)
        vm.put(gop + 8, R + 0x200)
        s['our_blt'] = R + 0x200
        routes = {R + 0x5000: 'serial,vidconsole', R + 0x5040: 'serial'}
        for at, name in routes.items():
            m.mem_write(at, name.encode() + b'\0')
        string = lambda at: bytes(m.mem_read(at, 64)).split(b'\0')[0].decode()
        vm.put(s['systab'] + 60, s['efi_boot_services'])

        def protocol(handle, guid, out, *_):
            need(handle == HANDLE and bytes(m.mem_read(guid, 16)) == bytes.fromhex('a131 1b5b 6295 d211 8e3f 00a0 c969 723b'), 'another protocol')
            vm.put(out, loaded)
            return 0x80000003 if broken == 'loaded image' else 0

        def locate(guid, _key, out, *_):
            need(bytes(m.mem_read(guid, 16)) == hc.GOP_GUID, 'GOP')
            vm.put(out, gop)
            return 0x8000000e if broken == 'GOP' else 0

        def pages(kind, memory_type, count, out):
            need((kind, memory_type, count) == (0, 9, 1), 'the page for the tables')
            m.mem_write(TABLES + 0x8000, b'\xa5' * 4096)
            m.mem_write(out, struct.pack('<Q', TABLES + 0x8000))
            return 0x80000009 if broken == 'pages' else 0

        def pool(kind, amount, out, *_):
            need(kind == 4 and amount <= 0x80000, 'the pool')
            self.pool.append(amount)
            vm.put(out, BMP)
            return 0x80000009 if broken == 'pool' else 0

        def install(guid, table, *_):
            need(bytes(m.mem_read(guid, 16)) == hc.ACPI_GUID, 'table GUID')
            if broken == 'install' and table != self.root:
                return 0x80000009
            self.now = table
            return 0

        def blt(this, buffer, what, sx):
            sp = m.reg_read(uc.UC_ARM_REG_SP)
            _sy, dx, dy, w, h, delta = (vm.get(sp + 4 * i) for i in range(6))
            need((this, sx, delta) == (gop, 0, 0) and dx + w <= WIDE and dy + h <= HIGH, 'blt')
            if what == 0:
                need((dx, dy, w, h) == (0, 0, WIDE, HIGH) and bytes(m.mem_read(buffer, 4)) == BLACK, 'fill')
                self.screen = {}
            else:
                need(what == 2, 'blt operation')
                self.screen['picture'] = (dx, dy, w, h, bytes(m.mem_read(buffer, 4 * w * h)))
            return 0x80000007 if broken == 'blt' else 0

        def clear(this, *_):
            need(this == s['efi_con_out'], 'console')
            self.screen = {'text': ''}
            return 0

        def run(handle, options, *_):
            need(handle == HANDLE and options == 0x1234 and self.started is None, 'the start')
            self.started = dict(screen=dict(self.screen), console=dict(self.console), root=self.now, bgrt=self.picture_for_the_next(), freed=list(self.freed))
            return 0x8000000e

        def route(file, name, *_):
            self.console[file] = string(name)
            return 0
        services = dict(efi_handle_protocol=protocol, efi_locate_protocol=locate, efi_allocate_pages=pages, efi_allocate_pool=pool, our_blt=blt,
                        efi_install_configuration_table=install, efi_get_configuration_table=lambda *_: self.now, efi_cout_clear_screen=clear,
                        do_bootefi_exec=run, console_route=lambda file, *_: next(at for at, n in routes.items() if n == self.console[file]), iomux_doenv=route,
                        malloc=lambda amount, *_: 0 if broken == 'malloc' else PIXELS, free=lambda at, *_: 0,
                        efi_free_pages=lambda at, _hi, n, *_: self.freed.append(('page', at, n)) or 0, efi_free_pool=lambda at, *_: self.freed.append(('pool', at)) or 0)
        for name, fn in {**services, **{n: lambda *_: 0 for n in ('printf', '__efi_entry_check', '__efi_exit_check')}}.items():
            vm.intercept(name, fn)
        vm.intercept('video_sync_all', lambda *_: setattr(self, 'waits', self.waits + 1) or 0)
        try:
            self.rc = vm.run(s['__wrap_do_bootefi_exec'], (HANDLE, 0x1234), count=30_000_000)
        except Failure:
            raise
        except Exception as error:                              # an unmapped address, or no end
            raise Failure(f'the code did not come back: {error}; read beside the program: {self.beside[:3]}') from None

    def tables(self, m):
        """A made-up root with four tables, valid in every sum."""
        def table(name, body):
            out = bytearray(struct.pack('<4sIBB6s8sI4sI', name.encode(), 36 + len(body), 1, 0, b'MOCHA ', b'CHECK   ', 1, b'TEST', 1) + body)
            out[9] = -sum(out) & 255
            return bytes(out)
        at = [TABLES + 0x1000 + 0x100 * i for i in range(len(NAMES))]
        for where, name in zip(at, NAMES):
            m.mem_write(where, table(name, name.encode() * 4))
        m.mem_write(TABLES + 0x100, table('RSDT', struct.pack(f'<{len(at)}I', *at)))
        m.mem_write(TABLES + 0x200, table('XSDT', struct.pack(f'<{len(at)}Q', *at)))
        root = bytearray(struct.pack('<8sB6sBIIQB3x', b'RSD PTR ', 0, b'MOCHA ', 2, TABLES + 0x100, 36, TABLES + 0x200, 0))
        root[8] = -sum(root[:20]) & 255
        root[32] = -sum(root) & 255
        m.mem_write(TABLES, bytes(root))
        return TABLES

    def picture_for_the_next(self):
        """What the started program finds in the tables: None, or the place of the picture and its bytes."""
        m, vm = self.vm.uc, self.vm
        root, lists = bytes(m.mem_read(self.now, 36)), []
        need(not sum(root[:20]) & 255 and not sum(root) & 255, 'sum of the root')
        for off, form in ((16, '<I'), (24, '<Q')):
            at = struct.unpack_from(form, root, off)[0]
            table = bytes(m.mem_read(at, vm.get(at + 4)))
            need(not sum(table) & 255, 'sum of a list')
            entries = [bytes(m.mem_read(e, vm.get(e + 4))) for e, in struct.iter_unpack(form, table[36:])]
            need(all(not sum(e) & 255 for e in entries), 'sum of a table')
            lists.append(entries)
        need(lists[0] == lists[1], 'the two lists differ')
        names = tuple(e[:4].decode() for e in lists[0])
        if names == NAMES:
            return None
        need(names == (*NAMES, 'BGRT'), f'tables {names}')
        version, status, kind, at, x, y = struct.unpack_from('<HBBQII', lists[0][-1], 36)
        need((len(lists[0][-1]), version, status, kind) == (56, 1, 1, 0), 'BGRT')
        return x, y, bytes(m.mem_read(at, vm.get(at + 2)))


def pixels(bmp):
    """(width, height, rows from the top as bytes B G R) of an uncompressed picture."""
    size, _, offset, head, w, h, planes, bits, packed = struct.unpack_from('<IIIIiiHHI', bmp, 2)
    line = w * 3 + 3 & ~3
    need(bmp[:2] == b'BM' and size == len(bmp) == offset + line * h and (offset, head, planes, bits, packed) == (54, 40, 1, 24, 0), 'BMP')
    return w, h, [bmp[offset + (h - 1 - y) * line:][:w * 3] for y in range(h)]


def afterwards(run, name):
    """The program came back: everything as before."""
    need(run.rc == 0x8000000e, f'{name}: the result of the program is lost')
    need(run.now == run.root and set(run.console.values()) == {'serial,vidconsole'}, f'{name}: tables or console afterwards')
    need(not run.beside and not run.written, f'{name}: beside the program {run.beside[:3]} {run.written[:3]}')


def windows(run, name):
    got = run.started
    need(got and got['bgrt'] and set(got['screen']) == {'picture'} and set(got['console'].values()) == {'serial'}, f'{name}: no logo')
    x, y, bmp = got['bgrt']
    w, h, rows = pixels(bmp)
    dx, dy, dw, dh, seen = got['screen']['picture']
    need((x, y, w, h) == (dx, dy, dw, dh) == (645, 640, 282, 284) and run.pool == [len(bmp)], f'{name}: place {(x, y, w, h)} {(dx, dy, dw, dh)}')
    need(seen == b''.join(r[3 * i:3 * i + 3] + b'\0' for r in rows for i in range(w)), f'{name}: screen and table differ')
    ow, oh, old = pixels(OLD.read_bytes())
    far = [abs(a - b) for p, q in zip(rows, old) for a, b in zip(p, q)]
    need((ow, oh) == (w, h) and max(far) <= 64, f'{name}: not the old picture, up to {max(far)} of 255')      # a quarter of a pixel on the edges
    need(sorted(run.freed) == [('page', TABLES + 0x8000, 1), ('pool', BMP)] and not got['freed'], f'{name}: memory {run.freed}')
    afterwards(run, name)
    return dict(place=[x, y, w, h], colour_values_that_differ_from_the_old_picture=sum(d > 0 for d in far), by_at_most=max(far))


def another(run, name):
    got = run.started
    need(got is not None and got['bgrt'] is None and got['root'] == run.root, f'{name}: gets a picture in its tables')
    need(got['screen'] == {'text': ''} and set(got['console'].values()) == {'serial,vidconsole'}, f'{name}: finds {set(got["screen"])} {got["console"]}')
    need(not run.freed and not run.pool and run.waits >= 1, f'{name}: memory')
    afterwards(run, name)


def without(run, name):
    """Windows, but a service failed: it starts all the same, without a picture."""
    got = run.started
    need(got is not None and got['bgrt'] is None and got['root'] == run.root and set(got['console'].values()) == {'serial,vidconsole'}, f'{name}: half a logo')
    afterwards(run, name)


def programs():
    """{name: (memory, is it Windows, more)}"""
    boot = in_memory((MEDIA / 'efi/boot/bootarm.efi').read_bytes())
    company, name = ('CompanyName', 'Microsoft Corporation'), ('InternalName', 'bootmgr.exe')
    out = {'Windows, efi/boot/bootarm.efi': (boot, True, {}), 'Windows, bootmgr.efi': (in_memory((MEDIA / 'bootmgr.efi').read_bytes()), True, {}),
           'made up, both strings': (program((company, name)), True, {}),
           'made up, both strings, other order': (program((name, ('FileVersion', '1'), company)), True, {}),
           'Microsoft, cdboot.efi': (in_memory((MEDIA / 'efi/microsoft/boot/cdboot.efi').read_bytes()), False, {}),
           'no resources': (program(), False, {}), 'another maker': (program((('CompanyName', 'Free Software Foundation'), ('InternalName', 'grub.efi'))), False, {}),
           'only the maker': (program((company, ('InternalName', 'memtest.exe'))), False, {}), 'only the name': (program((('CompanyName', 'Somebody'), name)), False, {}),
           'a longer name': (program((company, ('InternalName', 'bootmgr.exe.mui'))), False, {}), 'a longer maker': (program((('CompanyName', 'Microsoft Corporations'), name)), False, {}),
           'the strings in its code': (program((('FileVersion', '1'),), (company, name)), False, {}),
           'the strings in its code, no resources': (program((), (company, name)), False, {}),
           'a 64-bit program': (program((company, name), magic=0x20b), False, {})}
    return out


def damaged():
    """Both strings are there every time, the way to them is broken."""
    good = program((('CompanyName', 'Microsoft Corporation'), ('InternalName', 'bootmgr.exe')))
    size = len(good)
    # The value is the last thing in the resources, without the zeros that fill up.
    end = good.rfind('bootmgr.exe'.encode('utf-16le')) + 24 - 0x2000
    changes = {'header at %#x' % at: ((60, at),) for at in (0xffffffff, 0xfffffffc, 0xffffff80, size, size - 4, size - 200, 0x82, 0x7ffffffc)}
    changes.update({'no PE signature': ((0x80, 0),), 'two directories': ((0x98 + 92, 2),), 'no directory': ((0x98 + 92, 0),)})
    place, length = 0x98 + 96 + 16, 0x98 + 96 + 20
    changes.update({f'resources at {at:#x}': ((place, at),) for at in (0, 2, size, size + 4, 0xfffffffc, 0x1000)})
    changes.update({f'resources of {n:#x} bytes': ((length, n),) for n in (0, 1, 2, 23, size - 0x2000 + 1, 0x7fffffff, 0xffffffff, end - 1, end - 2, end - 23)})
    out = {}
    for name, edits in changes.items():
        memory = bytearray(good)
        for at, value in edits:
            struct.pack_into('<I', memory, at, value)
        out[name] = (memory, False, {})
    exact = bytearray(good[:0x2000 + end])                      # the string ends with the program, not one byte behind it
    struct.pack_into('<I', exact, length, end)
    out['the resources end with the string and the program'] = (exact, True, {})
    cut = bytearray(exact[:-2])
    struct.pack_into('<I', cut, length, end - 2)
    out['the last zero is missing at the end of the program'] = (cut, False, {})
    for n in (0, 1, 63, 64, 0x84, 0x178, 0x2001):
        out[f'a program of {n:#x} bytes'] = (good, False, dict(size=n))
    return out


SERVICES = ('GOP', 'screen', 'pool', 'pages', 'malloc', 'install', 'blt')


def everything(hc, binary, symbols, quick=False):
    """All starts; the first thing that is wrong raises Failure."""
    start = lambda memory, **more: Start(hc, binary, symbols, memory, **more)
    result = dict(windows={}, others=[], damaged=[], without_a_logo=[])
    for name, (memory, ours, more) in programs().items():
        run = start(memory, **more)
        if ours:
            result['windows'][name] = windows(run, name)
        else:
            another(run, name)
            result['others'].append(name)
    for name, (memory, ours, more) in damaged().items():
        (windows if ours else another)(start(memory, **more), name)
        result['damaged'].append(name)
    boot = program((('CompanyName', 'Microsoft Corporation'), ('InternalName', 'bootmgr.exe')))
    for name in ('loaded image',):
        another(start(boot, broken=name), name)
    another(start(boot, base=False), 'no memory address')
    for name in SERVICES:
        without(start(boot, broken=name), name)
        result['without_a_logo'].append(name)
    return result

"""The made-up WLAN chip (chip_model.c): its test on the computer, and the link with the real host driver.

Used by chain_test.py. Nothing here is part of a release.
"""
import ctypes as C
import importlib.util
import os
from pathlib import Path
import struct
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
COUNT = ('size commands direct extended blocks to_card from_card unanswered broken first_broken first_value khz four_bit boots '
         'firmware_hash nvram_bytes f2_ready requests replies resets recoveries searches longest late ticks used').split()
RULES = {1: 'partial command', 2: 'still busy', 3: 'no clock', 4: 'too fast', 5: 'bus width', 6: 'byte mode too long', 7: 'block size', 8: 'not ready',
         9: 'window', 10: 'bad frame', 11: 'data port', 12: 'other firmware', 13: 'other address', 14: 'recovery', 15: 'mode bits'}
STEP = {1: 'command sent', 2: 'status read', 3: 'status cleared', 4: 'answer read', 5: 'events changed, status', 6: 'line'}
U, Byte = C.c_uint, C.c_ubyte
P = C.POINTER(Byte)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def firmware(sys_file, map_file):
    """The two blobs inside the F1 driver; they are only measured and handed to the driver's own code, never stored."""
    import pefile
    raw, at = Path(sys_file).read_bytes(), {}
    pe = pefile.PE(data=raw, fast_load=True)
    for line in Path(map_file).read_text().splitlines():
        cols = line.split()
        if len(cols) > 2 and cols[1] in ('mw_fw_first', 'mw_fw_limit', 'mw_nvram_first', 'mw_nvram_limit'):
            at[cols[1]] = pe.get_offset_from_rva(int(cols[2], 16) - pe.OPTIONAL_HEADER.ImageBase)
    return raw[at['mw_fw_first']:at['mw_fw_limit']], raw[at['mw_nvram_first']:at['mw_nvram_limit']]


def defines(code):
    value = 2166136261
    for byte in code:
        value = (value ^ byte) * 16777619 & 0xffffffff
    return [f'-DMODEL_FW_BYTES={len(code)}u', f'-DMODEL_FW_HASH={value:#x}u']


def decode(count, journal):
    """Counters by name, and the log as [ms, text]."""
    values, lines = dict(zip(COUNT, struct.unpack_from(f'<{len(COUNT)}I', count))), []
    for i in range(min(values['used'], len(journal) // 16)):
        what, a, b, c = struct.unpack_from('<4I', journal, 16 * i)
        kind, ms = what >> 24, what & 0xffffff
        if kind == 1:
            text = f'CMD{a >> 24} {b:08x} -> ' + ('silence' if c == 0xffffffff else 'damaged data' if c == 0xfffffffe else f'{c:08x}')
        elif kind == 2:
            text = f'BROKEN {RULES.get(a, a)}: {b:#x} (argument {c:08x})'
        elif kind == 3:
            text = {1: f'clock {b} kHz', 2: f'host bus {"4" if b else "1"} bit', 3: f'reset {b}'}[a]
        elif kind == 4:
            text = {1: f'CCCR {b:#x} = {c:#04x}', 5: f'firmware starts, hash {b:08x}, {c} bytes of settings', 6: 'function 2 ready', 7: f'abort {b:#x}', 8: 'frame'}.get(a, str(a))
        elif kind == 6:                         # what the host driver did last, before Windows gave up a request
            text = f'  processor {a >> 8} at {c / (values["ticks"] or 1) * 1000:.3f} ms: {STEP[a & 255]} {b:08x}'
        else:
            name = struct.pack('<II', b, c).rstrip(b'\0').decode('ascii', 'replace') if a in (262, 263) else f'{b:#x}'
            text = ('get ' if a == 262 else 'set ' if a == 263 else f'ioctl {a} ') + name
        lines.append([ms, text])
    return values, lines


class Host:
    """A minimal SD host in Python in front of the chip, and the bus that the driver's portable code asks for."""
    def __init__(self, lib):
        self.lib, self.ms, self.clock_of_chip = lib, 0, U.in_dll(lib, 'model_ms')
        lib.model_begin()
        for name in ('model_count', 'model_journal', 'model_ram'):
            getattr(lib, name).restype = C.c_void_p
        lib.SdPortReadRegisterUlong.restype = U
        self.w8(0x29, 0x0b); self.w16(0x2c, 0x0007)     # power; 48 MHz undivided is corrected by clock()
        self.w32(0x34, 0x23ff81ff); self.w32(0x38, 0); self.clock(24000)

    def r32(self, at): return self.lib.SdPortReadRegisterUlong(None, at)
    def w32(self, at, v): self.lib.SdPortWriteRegisterUlong(None, at, U(v))
    def w16(self, at, v): self.lib.SdPortWriteRegisterUshort(None, at, C.c_ushort(v))
    def w8(self, at, v): self.lib.SdPortWriteRegisterUchar(None, at, Byte(v))
    def clock(self, khz): self.w16(0x2c, (24000 // khz) << 8 | 5 if khz <= 24000 else 5)
    def counters(self): return decode(C.string_at(self.lib.model_count(), 4 * len(COUNT)), C.string_at(self.lib.model_journal(), 896 * 16))

    def command(self, index, argument, flags=0x1a, mode=0, data=b'', size=0, blocks=1):
        """(status register, response, bytes read)"""
        self.clock_of_chip.value = self.ms
        self.w32(0x30, 0xffffffff)
        if size: self.w32(4, blocks << 16 | size); flags |= 0x20
        self.w32(8, argument); self.w32(0x0c, (index << 8 | flags) << 16 | mode)
        status, reply, got = self.r32(0x30), self.r32(0x10), bytearray()
        if status >> 16 or not size: return status, reply, b''
        for block in range(blocks):
            want = 0x20 if mode & 0x10 else 0x10
            if not self.r32(0x30) & want: return self.r32(0x30), reply, bytes(got)
            self.w32(0x30, want)
            for at in range(0, size, 4):
                if mode & 0x10: got += self.r32(0x20).to_bytes(4, 'little')
                else: self.w32(0x20, int.from_bytes(data[block * size + at:block * size + at + 4], 'little'))
        return self.r32(0x30), reply, bytes(got)

    def direct(self, fn, write, address, value=0):
        status, reply, _ = self.command(52, write << 31 | fn << 28 | address << 9 | value)
        return -1 if status >> 16 or reply & 0xcb00 else reply & 255

    def extended(self, fn, write, address, data=b'', size=0, block=None):
        """As mw_sd_extended() of the driver; block: transfer it in byte mode up to that size."""
        size, unit = size or len(data), block or {1: 64, 2: 512}[fn]
        whole = size > unit
        argument = write << 31 | fn << 28 | whole << 27 | (fn == 1 or write) << 26 | address << 9 | (size // unit if whole else size & 511)
        one, times = (unit, size // unit) if whole else (size, 1)
        status, reply, got = self.command(53, argument, mode=(0 if write else 0x10) | (0x22 if whole else 0), data=data, size=one, blocks=times)
        return None if status >> 16 or reply & 0xcb00 or not status & 2 else got

    def identify(self):
        """What sdport.sys does: identify, 4 bits on both sides, block lengths."""
        answers = [self.command(8, 0x1aa)[0] >> 16, self.command(5, 0, 2)[1], self.command(3, 0)[1], self.command(7, 1 << 16, 0x1b)[0] & 0xffff]
        self.direct(0, 1, 7, 2); self.w8(0x28, 2)
        for fn, size in ((1, 64), (2, 512)):
            self.direct(0, 1, fn * 256 + 0x10, size & 255); self.direct(0, 1, fn * 256 + 0x11, size >> 8)
        return answers


def library(work, code):
    so = work / 'chip.so'
    subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', '-Wno-parentheses', '-O2', '-fPIC', '-shared', '-fvisibility=hidden', '-DMODEL_SELFTEST', *defines(code),
                    HERE / 'chip_model.c', '-o', so], check=True)
    return so


def fresh(so, work, _count=[0]):
    """The model keeps its state in the library, so every run needs its own copy."""
    _count[0] += 1
    copy = work / f'chip{_count[0]}.so'
    copy.write_bytes(Path(so).read_bytes())
    return Host(C.CDLL(str(copy)))


def self_test(tree, sys_file, map_file, work):
    """The driver's own start code against the chip, then each rule once."""
    code, settings = firmware(sys_file, map_file)
    so = library(work, code)
    model = load('mocha_wifi_model', tree / 'wifi/model.py')
    drv = work / 'driver.so'
    subprocess.run(['cc', '-std=c11', '-O2', '-fPIC', '-shared', *[tree / f'wifi/{s}.c' for s in ('wire', 'chip', 'fullmac')], '-o', drv], check=True)
    lib, mac = C.CDLL(str(drv)), bytes.fromhex('02aabbccddee')
    h = fresh(so, work)
    assert h.identify() == [1, 0xb0ffff00, 0x10000, 3], 'identification'

    def cmd52(_, fn, write, address, p):
        value = h.direct(fn, write, address, p[0] if write else 0)
        if value < 0: return -1
        if not write: p[0] = value
        return 0

    def cmd53(_, fn, write, increment, address, p, n):
        got = h.extended(fn, write, address, C.string_at(p, n) if write else b'', n)
        if got is None: return -1
        if not write: C.memmove(p, got, n)
        return 0

    def enable(_, fn, on):
        value = h.direct(0, 0, 2); h.direct(0, 1, 2, value | 1 << fn if on else value & ~(1 << fn) & 255)
        return 0 if bool(h.direct(0, 0, 3) >> fn & 1) == bool(on) else -8
    keep = [model.CMD52(cmd52), model.CMD53(cmd53), model.Enable(enable), model.Delay(lambda _, us: setattr(h, 'ms', h.ms + us // 1000 + 1)), model.Now(lambda _: h.ms)]
    bus = model.Bus(model.Io(None, *keep[:2]), *keep[2:])
    seen, ended = [], []
    calls = model.Callbacks(None, model.OnBss(lambda _, b: seen.append(['%s' % bytes(b[0].ssid.bytes)[:b[0].ssid.length].decode(), b[0].channel, b[0].rssi])), model.OnScan(lambda _, result: ended.append(result)), model.OnLink(lambda *a: None), model.OnEth(lambda *a: None), model.OnFault(lambda *a: None))
    mine = settings.replace(b'00:90:4c:16:70:01', mac.hex(':').encode())
    fw = model.Firmware(model.array(code), model.array(mine), len(code), len(mine))
    context = C.create_string_buffer(lib.mw_fullmac_bytes())
    result = lib.mw_start(context, C.byref(bus), C.byref(calls), C.byref(fw), model.array(mac))
    status = U()
    count, lines = h.counters()
    ram = C.string_at(h.lib.model_ram(), 786432)
    assert result == 0 and lib.mw_start_step(context, C.byref(status)) == 16 and not count['broken'], (result, lib.mw_start_step(context, C.byref(status)), count, lines[-12:])
    assert ram[:len(code)] == code and ram[-len(mine):] == mine and count['boots'] == count['f2_ready'] == 1 and count['longest'] == 512, count

    lib.mw_stop(context, 0)             # radio off and on again, as a reset by Windows or a new start after a fault does it
    assert lib.mw_start(context, C.byref(bus), C.byref(calls), C.byref(fw), model.array(mac)) == 0, h.counters()[1][-12:]
    again, _ = h.counters()
    assert (again['boots'], again['f2_ready'], again['broken']) == (2, 2, 0) and again['requests'] == 2 * count['requests'], again

    networks, found = [['Mocha test 2.4', 6, -47], ['Mocha test 5', 36, -61]], {}
    for name, bands, want in (('both bands', 3, networks), ('2.4 GHz', 1, networks[:1]), ('5 GHz', 2, networks[1:])):
        seen.clear(), ended.clear()
        assert lib.mw_scan_mode(context, None, bands, 0) == 0, name
        while not ended and h.ms < 60000:
            h.ms += 10
            assert lib.mw_service(context) in (0, -5), name             # -5: nothing to read
        assert seen == want and ended == [0] and not h.counters()[0]['broken'], (name, seen, ended, h.counters()[1][-8:])
        found[name] = [n[0] for n in seen]

    def refused(rule, act):
        h = fresh(so, work); h.identify(); h.direct(0, 1, 2, 2)
        for i, v in ((0x0a, 0), (0x0b, 0), (0x0c, 0x18)): h.direct(1, 1, 0x10000 + i, v)
        assert h.extended(1, 0, 0x8000, size=4) == (0x10014354).to_bytes(4, 'little') and not h.counters()[0]['broken'], rule
        failed = act(h); count, _ = h.counters()
        assert failed and RULES[count['first_broken']] == rule, (rule, failed, count)
        return rule
    bad = lambda got: got in (None, -1)
    rules = [
        refused('byte mode too long', lambda h: [h.direct(1, 1, 0x1000b, 0x18), h.direct(1, 1, 0x1000c, 0), bad(h.extended(1, 1, 0x8000, bytes(512), block=512))][-1]),
        refused('bus width', lambda h: [h.w8(0x28, 0), bad(h.extended(1, 0, 0x8000, size=4))][-1]),
        refused('too fast', lambda h: [h.clock(48000), bad(h.extended(1, 0, 0x8000, size=4))][-1]),
        refused('no clock', lambda h: [h.w16(0x2c, 0), bad(h.direct(0, 0, 0))][-1]),
        refused('block size', lambda h: [h.direct(0, 1, 0x110, 32), h.direct(1, 1, 0x1000b, 0x18), h.direct(1, 1, 0x1000c, 0), bad(h.extended(1, 0, 0x8000, size=512))][-1]),
        refused('not ready', lambda h: bad(h.extended(2, 0, 0x8000, size=64))),
        refused('window', lambda h: bad(h.extended(1, 0, 0x0000, size=4)))]
    h = fresh(so, work); h.identify(); h.direct(0, 1, 2, 2); before = h.counters(); h.w8(0x2f, 2); after = h.counters()
    told = [text for _, text in after[1][len(before[1]):] if text.startswith('  processor')]        # a line reset while in use: the latest steps are kept
    assert (before[0]['recoveries'], after[0]['recoveries']) == (0, 1) and len(told) == 40 and STEP[1] in ''.join(told) and told[-1].endswith('line 00000002'), told
    return dict(driver_start='step 16, result 0', firmware_bytes=len(code), settings_bytes=len(mine), transfers=count['extended'], longest_transfer=count['longest'], second_start='step 16, result 0', search=found, refused=rules)


def test_host(tree, code, out, stuck=False):
    """The host driver of this tree, linked by its own build script, plus chip_model.obj; returns the unsigned file.
    stuck: a chip that takes commands but never moves a data block."""
    build = load('board_build_' + out.name, tree / 'wifi-board/build.py')
    out.mkdir(parents=True)
    build.OUT, plain, seen = out, build.run, {}

    def quiet(*args, **kw):
        try:
            return plain(*args, **dict(dict(stderr=subprocess.PIPE), **kw))
        except subprocess.CalledProcessError as e:
            raise SystemExit('FAIL: ' + e.stderr.decode(errors='replace')[-3000:])

    def run(*args, **kw):
        args = [str(a) for a in args]
        if args[0].endswith('clang-18') and any(a.endswith('mochawifi.c') for a in args):
            seen['flags'] = args[:args.index('-c')]
        if args[0].endswith('lld-link-18'):
            quiet(*seen['flags'], *defines(code), *['-DMODEL_STUCK'] * stuck, '-c', HERE / 'chip_model.c', '-o', Path(kw['cwd']) / 'chip_model.obj')
            args = ['/entry:ModelEntry' if a.startswith('/entry:') else a for a in args]
            args.insert(args.index('mochawifi.obj') + 1, 'chip_model.obj')      # before sdport.lib, so its accessors win
        return quiet(*args, **kw)
    build.run = run
    os.environ['_LINK_'] = '/tsaware:no'
    build.firmware()
    manifest = build.host()
    return (out / 'mochawifi.sys').read_bytes(), manifest

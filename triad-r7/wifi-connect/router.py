#!/usr/bin/python3 -B
"""The driver's portable code (wifi/wire.c, chip.c, fullmac.c) joins made-up networks. Host only; no guest, no tablet, no card.

Chip and router are made up (chip_model.c, access_point.c). The chip counts every rule of the public driver that is broken and answers
it with an error. The other half of the handshake, in Windows the supplicant's work, is done here with Python's own cryptography, so
the router's keys and check values are not compared with themselves. What this cannot show: the driver's NDIS side
(wifi-ndis/tests/ndis_regression.py runs that), Windows, and everything a real chip and a real router do differently.

router.py TREE MochaWlan.sys MochaWlan.map      tell every story with the sources of TREE; check.py does the same for a fresh build
"""
import ctypes as C
from concurrent.futures import ProcessPoolExecutor
import hashlib
import hmac
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

from cryptography.hazmat.primitives.keywrap import aes_key_unwrap

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('mocha_made_up_chip', HERE.parent / 'wifi-start-fix/chip.py')
chip = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(chip)

# This chip counts more and knows more rules than the one of wifi-start-fix.
LOG = 6000
chip.COUNT += 'joins short_values handshakes wrong_code keys early sent arps leases pings names blank late_clock looked4 found4 looked6 found6'.split()
chip.RULES.update({16: 'not joined', 17: 'other elements', 18: 'other key'})
ROUTER = {1: 'join: network {a}, result {b}', 2: 'join answered', 3: 'message 1 sent', 4: 'message 2: info {a:#06x}, code right {b}', 5: 'message 3 sent',
          6: 'message 4: info {a:#06x}, code right {b}', 7: 'pairwise key {a} set right, counter given {b}', 8: 'group key {a} set right, counter given {b}',
          9: 'frame {a:#010x}, {b} bytes', 10: 'address asked, kind {a}, to all {b}', 11: 'ping of {a} bytes answered', 12: 'left from state {a}, why {b}',
          13: 'command {name} refused, {signed}', 14: 'frame too early: {a:#06x}, {b} bytes', 15: 'gave up at message {a}, reason {b}',
          16: 'looks for the tablet, IPv{a}; found so far {b}', 17: 'tablet answers, IPv{a}'}

SECURED, OPEN, PASSWORD = b'Mocha test 2.4', b'Mocha test 5', b'mocha-test-only'                    # the networks of chip_model.c
ADDRESS = {SECURED: bytes.fromhex('024d4f434801'), OPEN: bytes.fromhex('024d4f434802')}
STATION, ALL = bytes.fromhex('02aabbccddee'), b'\xff' * 6
ASKED = {4: bytes([48, 20, 1, 0, 0, 15, 172, 4, 1, 0, 0, 15, 172, 4, 1, 0, 0, 15, 172, 2, 0, 0])}  # what the tablet asks for, by the group cipher
ASKED[2] = ASKED[4][:7] + b'\2' + ASKED[4][8:]
OFFERED = {4: ASKED[4], 2: bytes([48, 24, 1, 0, 0, 15, 172, 2, 2, 0, 0, 15, 172, 2, 0, 15, 172, 4, 1, 0, 0, 15, 172, 2, 0, 0])}
TKIP, NO_JOIN = '-DMODEL_GROUP_TKIP=1', '-DMODEL_NO_JOIN'
STORIES = {'WPA2 with CCMP': {}, 'WPA/WPA2 mixed mode': dict(options=[TKIP]), 'mixed mode, the driver writes the element itself': dict(options=[TKIP], element=False),
           'mixed mode, firmware without "join"': dict(options=[TKIP, NO_JOIN]), 'channel unknown': dict(channel=False),
           'channel unknown, firmware without "join"': dict(options=[NO_JOIN], channel=False), 'success told by the link event alone': dict(options=['-DMODEL_LINK_ONLY']),
           'open network on 5 GHz': dict(name=OPEN), 'another password': dict(password=b'mocha-wrong-one'), 'no such network': dict(name=b'nobody'),
           'clock 50 ms late': dict(late=50), 'clock 3 s late': dict(late=3000)}


def decode(count, journal):
    """Counters by name, and the log as [ms, text]."""
    values, lines = chip.decode(count, journal)
    for i, line in enumerate(lines):
        what, a, b, c = struct.unpack_from('<4I', journal, 16 * i)
        if what >> 24 == 7:
            line[1] = 'router: ' + ROUTER[a].format(a=b, b=c, name=struct.pack('<I', b).decode('ascii', 'replace'), signed=c - (c >> 31 << 32))
    return values, lines


class Chip(chip.Host):
    def counters(self):
        return decode(C.string_at(self.lib.model_count(), 4 * len(chip.COUNT)), C.string_at(self.lib.model_journal(), LOG * 16))


def compile_driver(tree, out):
    subprocess.run(['cc', '-std=c11', '-O2', '-fPIC', '-shared', *[tree / f'wifi/{s}.c' for s in ('wire', 'chip', 'fullmac')], '-o', out], check=True)


class World:
    """The chip with its router, and in front of it the driver's code as a library."""
    def __init__(self, tree, blobs, driver, work, options=()):
        code, settings = blobs
        key = hashlib.pbkdf2_hmac('sha1', PASSWORD, SECURED, 4096, 32)
        subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', '-Wno-parentheses', '-O2', '-fPIC', '-shared', '-fvisibility=hidden', '-DMODEL_SELFTEST', *chip.defines(code),
                        '-DAP_PMK={' + ','.join(map(str, key)) + '}', *options, HERE / 'chip_model.c', '-o', work / 'chip.so'], check=True)
        self.chip = h = Chip(C.CDLL(str(work / 'chip.so')))
        assert h.identify() == [1, 0xb0ffff00, 0x10000, 3], 'identification'
        self.model = model = chip.load('mocha_wifi_model', tree / 'wifi/model.py')
        self.driver, self.group = C.CDLL(str(driver)), 2 if TKIP in options else 4
        self.links, self.frames, self.found, self.ended, self.notes, self.mic = [], [], {}, [], [], []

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
            value = h.direct(0, 0, 2)
            h.direct(0, 1, 2, value | 1 << fn if on else value & ~(1 << fn) & 255)
            return 0 if bool(h.direct(0, 0, 3) >> fn & 1) == bool(on) else -8
        io = [model.CMD52(cmd52), model.CMD53(cmd53), model.Enable(enable), model.Delay(lambda _, us: setattr(h, 'ms', h.ms + us // 1000 + 1)), model.Now(lambda _: h.ms)]
        bus = model.Bus(model.Io(None, *io[:2]), *io[2:])
        calls = model.Callbacks(None, model.OnBss(lambda _, b: self.found.update({bytes(b[0].ssid.bytes)[:b[0].ssid.length]: (bytes(b[0].bssid), b[0].channel)})),
                                model.OnScan(lambda _, result: self.ended.append(result)), model.OnLink(lambda _, up, p, status, why: self.links.append((up, bytes(p[:6]), status, why))),
                                model.OnEth(lambda _, p, n: self.frames.append(C.string_at(p, n))), model.OnFault(lambda *a: None),
                                model.OnNote(lambda _, *a: self.notes.append(a)), model.OnMic(lambda _, everybody: self.mic.append(everybody)))
        mine = settings.replace(b'00:90:4c:16:70:01', STATION.hex(':').encode())
        self.arguments = (C.create_string_buffer(self.driver.mw_fullmac_bytes()), C.byref(bus), C.byref(calls),
                          C.byref(model.Firmware(model.array(code), model.array(mine), len(code), len(mine))), model.array(STATION))
        self.context, self.keep = self.arguments[0], (io, bus, calls)

    def start(self):
        return [self.driver.mw_start(*self.arguments), self.driver.mw_start_step(self.context, C.byref(C.c_uint()))]

    def run(self, ms):
        end = self.chip.ms + ms
        while self.chip.ms < end:
            self.chip.ms += 10
            result = self.driver.mw_service(self.context)
            assert result in (0, -5), result                                # -5: nothing to read

    def send(self, frame):
        return self.driver.mw_send_ethernet(self.context, (C.c_ubyte * len(frame))(*frame), len(frame))

    def join(self, name, address, channel, elements):
        j = self.model.Join()
        j.ssid.length, j.ssid.bytes[:len(name)], j.bssid[:], j.channel = len(name), name, address, channel
        j.security = 0 if name == OPEN else 2 if self.group == 2 else 1
        kept = (C.c_ubyte * max(1, len(elements)))(*elements)
        j.ies, j.ie_size = C.cast(kept, C.POINTER(C.c_ubyte)), len(elements)
        return self.driver.mw_join(self.context, C.byref(j))


def handshake(w, router, password):
    """The four messages after IEEE 802.11i and the two keys. Returns the message that did not come, or 0."""
    def heard():
        return [f[14:] for f in w.frames if f[12:14] == b'\x88\x8e']

    def answer(info, counter, nonce, body):
        f = bytearray(struct.pack('>BBH', 1, 3, 95 + len(body)) + struct.pack('>BHH', 2, info, 0) + counter + nonce + bytes(48) + struct.pack('>H', len(body)) + body)
        f[81:97] = hmac.digest(keys[:16], f, 'sha1')[:16]
        w.frames.clear()
        assert w.send(router + STATION + b'\x88\x8e' + bytes(f)) == 0

    w.run(400)
    if not heard(): return 1
    first = heard()[-1]
    assert first[:2] == b'\2\3' and struct.unpack('>H', first[5:7])[0] == 0x8a and not any(first[81:97]), first.hex()
    theirs, ours = first[17:49], hashlib.sha256(b'the tablet').digest()
    seed = b'Pairwise key expansion\0' + min(STATION, router) + max(STATION, router) + min(theirs, ours) + max(theirs, ours)
    master = hashlib.pbkdf2_hmac('sha1', password, SECURED, 4096, 32)
    keys = b''.join(hmac.digest(master, seed + bytes([i]), 'sha1') for i in range(3))[:48]
    answer(0x10a, first[9:17], ours, ASKED[w.group])
    w.run(400)
    if not heard(): return 3
    third = heard()[-1]
    n = struct.unpack('>H', third[97:99])[0]
    signed = third[:81] + bytes(16) + third[97:99 + n]
    assert struct.unpack('>H', third[5:7])[0] == 0x13ca and third[17:49] == theirs and hmac.digest(keys[:16], signed, 'sha1')[:16] == third[81:97], 'message 3'
    body, offer, size = aes_key_unwrap(keys[16:32], third[99:99 + n]), OFFERED[w.group], {2: 32, 4: 16}[w.group]
    at, counter = len(offer), third[65:71]
    assert body[:at] == offer and body[at:at + 6] == bytes([0xdd, 6 + size, 0, 15, 172, 1]) and body[at + 6] & 3 == 1 and any(counter), body.hex()
    answer(0x30a, third[9:17], bytes(32), b'')
    for pairwise, value in ((1, keys[32:48]), (0, body[at + 8:at + 8 + size])):
        key = w.model.Key()
        key.index, key.pairwise, key.has_pn, key.ccmp[:] = 1 - pairwise, pairwise, 1, value[:16]
        if pairwise: key.peer[:] = router
        else: key.pn[:] = counter
        if len(value) == 32: key.tkip, key.mic[:] = 1, value[16:]
        assert w.driver.mw_set_key(w.context, C.byref(key)) == 0
    assert w.driver.mw_set_port(w.context, 1) == 0
    w.run(100)
    return 0


def checksum(data):
    total = sum(struct.unpack('>%dH' % (len(data) // 2), data))
    total = (total & 0xffff) + (total >> 16)
    return (total & 0xffff) + (total >> 16)


def network(w, router):
    """An address (DHCP), the gateway's address (ARP) and an echo, as a client does it."""
    me, gate, nobody, everybody = bytes([192, 168, 49, 50]), bytes([192, 168, 49, 1]), bytes(4), b'\xff' * 4

    def packet(to_mac, source, target, protocol, body):
        head = bytearray(struct.pack('>BBHHHBBH4s4s', 0x45, 0, 20 + len(body), 1, 0, 64, protocol, 0, source, target))
        head[10:12] = struct.pack('>H', ~checksum(bytes(head)) & 0xffff)
        return ask(to_mac + STATION + b'\x08\0' + bytes(head) + body)

    def ask(frame):
        w.frames.clear()
        assert w.send(frame) == 0
        w.run(100)
        return w.frames[-1]
    for kind, answer in ((1, 2), (3, 5)):
        body = struct.pack('>BBBBIHH', 1, 1, 6, 0, 0x4d4f4348, 0, 0) + bytes(16) + STATION + bytes(202) + b'\x63\x82\x53\x63' + bytes([53, 1, kind, 50, 4]) + me + b'\xff'
        f = packet(ALL, nobody, everybody, 17, struct.pack('>HHHH', 68, 67, 8 + len(body), 0) + body)
        assert f[:6] == STATION and checksum(f[14:34]) == 0xffff and f[34:38] == b'\0C\0D' and f[58:62] == me and f[282:285] == bytes([53, 1, answer]), f.hex()
    f = ask(ALL + STATION + b'\x08\x06' + bytes([0, 1, 8, 0, 6, 4, 0, 1]) + STATION + me + bytes(6) + gate)
    assert f[12:14] == b'\x08\x06' and f[21] == 2 and f[28:32] == gate and f[32:42] == STATION + me, f.hex()
    echo = bytearray(b'\x08\0\0\0\0\1\0\2' + bytes(range(32)))
    echo[2:4] = struct.pack('>H', ~checksum(bytes(echo)) & 0xffff)
    f = packet(f[22:28], me, gate, 1, bytes(echo))
    assert f[34] == 0 and checksum(f[34:]) == 0xffff and f[38:] == bytes(echo[4:]), f.hex()
    return 'address, gateway, echo'


def story(tree, blobs, driver, work, options=(), name=SECURED, password=PASSWORD, element=True, channel=True, late=0):
    w = World(tree, blobs, driver, work, [*options, *[f'-DMODEL_SLOW_CLOCK={late}'] * bool(late)])
    try:
        told = dict(start=w.start())
        assert told['start'] == [0, 16], told
        if late:                                        # off, and on again as adapter.c tries it: at once, then after 2, 4 and 8 s
            w.driver.mw_stop(w.context, 0)
            told['again'] = [w.start()]
            while told['again'][-1][0] and len(told['again']) < 4:
                w.chip.ms += 1000 << len(told['again'])
                told['again'].append(w.start())
            assert told['again'] == [[-8, 4]] * (late > 1000) + [[0, 16]] and w.chip.counters()[0]['late_clock'], told
            return told
        assert w.driver.mw_scan_mode(w.context, None, 3, 0) == 0
        while not w.ended: w.run(50)
        assert w.ended == [0] and w.found == {SECURED: (ADDRESS[SECURED], 6), OPEN: (ADDRESS[OPEN], 36)}, w.found
        router, at = w.found.get(name, (bytes.fromhex('024d4f4348ff'), 6))
        assert w.join(name, router, at if channel else 0, ASKED[w.group] if element and name != OPEN else b'') == 0
        w.run(300)
        want = dict(boots=2, broken=0, short_values=0, early=0, blank=0, joins=1, handshakes=1, wrong_code=0, keys=2, leases=1, pings=1)
        if name not in w.found:
            assert [(up, status, why) for up, _, status, why in w.links] == [(0, 3, 0)], w.links
            told['link'] = 'refused: status 3, no such network'
            want.update(handshakes=0, keys=0, leases=0, pings=0)
        else:
            assert w.links == [(1, router, 0, 0)], w.links
            missing = 0 if name == OPEN else handshake(w, router, password)
            if password != PASSWORD:
                w.run(16000)
                assert missing == 3 and w.links[1:] == [(0, router, 0, 15)], (missing, w.links)
                told['link'] = 'up; no message 3; ended by the router, reason 15'
                want.update(handshakes=0, wrong_code=1, keys=0, leases=0, pings=0)
            else:
                assert not missing, f'message {missing} did not come'
                told.update(link='up', handshake='open network' if name == OPEN else 'complete, both keys taken', network=network(w, router))
                assert w.driver.mw_disconnect(w.context) == 0 and w.links[1:] == [(0, router, 0, 3)], w.links
                if name == OPEN: want.update(handshakes=0, keys=0)
        w.driver.mw_stop(w.context, 0)
        told['again'] = w.start()
        count = w.chip.counters()[0]
        assert told['again'] == [0, 16] and not w.mic and {k: count[k] for k in want} == want, (told, {k: count[k] for k in want})
        refused = [(command, struct.pack('>I', letters).decode(), error - (error >> 31 << 32)) for what, command, letters, error in w.notes if what == 15]
        assert refused == ([(263, 'join', -23)] if NO_JOIN in options else []), refused
        told['joined by'] = 'command 26, after "join" was refused' if refused else '"join"'
        return told
    except AssertionError as why:
        raise AssertionError(f'{why}\nlast lines of the chip:\n' + '\n'.join(f'{ms:8} {text}' for ms, text in w.chip.counters()[1][-25:])) from None


def tell(job):
    name, tree, sys_file, map_file, driver = job
    with tempfile.TemporaryDirectory(dir=Path(driver).parent) as work:
        try:
            return name, story(tree, chip.firmware(sys_file, map_file), driver, Path(work), **STORIES[name])
        except AssertionError as why:
            raise SystemExit(f'FAIL: {name}: {why}')


def as_on_the_card(tree, sys_file, map_file, patch, work):
    """The start order of the driver that was on the card on 2026-12-25: switched on again, it must fail as the tablet's registry says (step 2, result -5)."""
    old = Path(work) / 'old'
    shutil.copytree(tree / 'wifi', old / 'wifi', ignore=shutil.ignore_patterns('__pycache__'))
    subprocess.run(['git', 'apply', '-R', '--include=wifi/chip.c', patch], cwd=old, check=True)
    compile_driver(old, old / 'driver.so')
    w = World(tree, chip.firmware(sys_file, map_file), old / 'driver.so', old)
    first = w.start()
    w.driver.mw_stop(w.context, 0)
    told = dict(start=first, again=w.start(), empty_reads=w.chip.counters()[0]['blank'])
    assert told['start'] == [0, 16] and told['again'] == [-5, 2] and told['empty_reads'], told
    return told


def stories(tree, sys_file, map_file, work, jobs=4):
    driver = Path(work) / 'driver.so'
    compile_driver(tree, driver)
    with ProcessPoolExecutor(jobs) as pool:
        return dict(pool.map(tell, [(name, tree, sys_file, map_file, driver) for name in STORIES]))


if __name__ == '__main__':
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-router-') as tmp:
        for title, facts in stories(*map(Path, sys.argv[1:4]), Path(tmp)).items():
            print(title + ':', json.dumps(facts))

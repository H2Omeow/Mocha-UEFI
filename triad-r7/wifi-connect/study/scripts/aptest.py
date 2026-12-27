"""The driver's portable code of a tree against the chip with the access point; the other end of the handshake is Python's own cryptography."""
import ctypes as C, hashlib, hmac, os, struct, subprocess, sys, tempfile
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent))
import chip2; from chip2 import chip
from cryptography.hazmat.primitives.keywrap import aes_key_unwrap
R = chip2.ROOT; N = chip2.HERE.parent
def world(tree, work, extra=(), log=True):
    chip2.EXTRA[:] = extra
    F = R / 'build/windows-triad-r7/wifi-start-fix-2'
    code, settings = CODE
    so = chip.library(work, code); model = chip.load('mocha_wifi_model_' + str(abs(hash((str(tree), extra)))), tree / 'wifi/model.py')
    drv = work / 'driver.so'
    subprocess.run(['cc', '-std=c11', '-O2', '-fPIC', '-shared', *[tree / f'wifi/{s}.c' for s in ('wire', 'chip', 'fullmac')], '-o', drv], check=True)
    lib, mac = C.CDLL(str(drv)), bytes.fromhex('02aabbccddee')
    h = chip.fresh(so, work); assert h.identify() == [1, 0xb0ffff00, 0x10000, 3]
    def cmd52(_, fn, write, address, p):
        v = h.direct(fn, write, address, p[0] if write else 0)
        if v < 0: return -1
        if not write: p[0] = v
        return 0
    def cmd53(_, fn, write, inc, address, p, n):
        got = h.extended(fn, write, address, C.string_at(p, n) if write else b'', n)
        if got is None: return -1
        if not write: C.memmove(p, got, n)
        return 0
    def enable(_, fn, on):
        v = h.direct(0, 0, 2); h.direct(0, 1, 2, v | 1 << fn if on else v & ~(1 << fn) & 255)
        return 0 if bool(h.direct(0, 0, 3) >> fn & 1) == bool(on) else -8
    keep = [model.CMD52(cmd52), model.CMD53(cmd53), model.Enable(enable), model.Delay(lambda _, us: setattr(h, 'ms', h.ms + us // 1000 + 1)), model.Now(lambda _: h.ms)]
    bus = model.Bus(model.Io(None, *keep[:2]), *keep[2:]); w = type('W', (), {})()
    w.links, w.frames, w.bss, w.ended = [], [], [], []
    calls = model.Callbacks(None, model.OnBss(lambda _, b: w.bss.append((bytes(b[0].ssid.bytes)[:b[0].ssid.length], bytes(b[0].bssid)))), model.OnScan(lambda _, r: w.ended.append(r)),
                            model.OnLink(lambda _, up, p, st, why: w.links.append((up, bytes(p[:6]), st, why))), model.OnEth(lambda _, p, n: w.frames.append(C.string_at(p, n))), model.OnFault(lambda *a: None))
    mine = settings.replace(b'00:90:4c:16:70:01', mac.hex(':').encode())
    fw = model.Firmware(model.array(code), model.array(mine), len(code), len(mine)); ctx = C.create_string_buffer(lib.mw_fullmac_bytes())
    w.__dict__.update(h=h, lib=lib, model=model, mac=mac, ctx=ctx, keep=[keep, bus, calls, fw, mine])
    w.start = lambda: (lib.mw_start(ctx, C.byref(bus), C.byref(calls), C.byref(fw), model.array(mac)), lib.mw_start_step(ctx, C.byref(C.c_uint())))
    def run(ms):
        end = h.ms + ms
        while h.ms < end:
            h.ms += 10; r = lib.mw_service(ctx); assert r in (0, -5), r
    w.run = run
    return w
F = R / 'build/windows-triad-r7/wifi-start-fix-2'
def find(name):
    hits = [p for d in (N / 'wfp/stage/new', F) for p in d.rglob(name)]; assert hits, name; return hits[0]
CODE = chip.firmware(find('MochaWlan.sys'), find('MochaWlan.map'))
def join(w, name, address, security, ies=b''):
    j = w.model.Join(); j.ssid.length = len(name); j.ssid.bytes[:len(name)] = name; j.bssid[:] = address; j.security = security
    b = (C.c_ubyte * max(1, len(ies)))(*ies); j.ies, j.ie_size = C.cast(b, C.POINTER(C.c_ubyte)), len(ies)
    return w.lib.mw_join(w.ctx, C.byref(j))
def send(w, frame): b = (C.c_ubyte * len(frame))(*frame); return w.lib.mw_send_ethernet(w.ctx, b, len(frame))
RSN = bytes([48, 20, 1, 0, 0, 15, 172, 4, 1, 0, 0, 15, 172, 4, 1, 0, 0, 15, 172, 2, 0, 0])
def handshake(w, address, pmk):
    """Supplicant after IEEE 802.11i, with hashlib, hmac and the library's AES key unwrapping. Returns what went wrong, or the keys."""
    w.run(400); m1 = [f for f in w.frames if f[12:14] == b'\x88\x8e']
    if not m1: return 'no message 1'
    m1 = m1[-1]; k = m1[14:]; assert m1[:6] == w.mac and m1[6:12] == address and k[:2] == b'\2\3' and struct.unpack('>H', k[5:7])[0] == 0x8a and not any(k[81:97]), m1.hex()
    anonce, snonce = k[17:49], hashlib.sha256(b'the tablet').digest()
    data = min(w.mac, address) + max(w.mac, address) + min(anonce, snonce) + max(anonce, snonce)
    ptk = b''.join(hmac.new(pmk, b'Pairwise key expansion\0' + data + bytes([i]), 'sha1').digest() for i in range(3))[:48]
    def message(info, replay, nonce, body):
        f = bytearray(struct.pack('>BBH', 1, 3, 95 + len(body)) + struct.pack('>BHH', 2, info, 0) + replay + nonce + bytes(16 + 8 + 8 + 16) + struct.pack('>H', len(body)) + body)
        f[81:97] = hmac.new(ptk[:16], f, 'sha1').digest()[:16]; return send(w, address + w.mac + b'\x88\x8e' + bytes(f))
    w.frames.clear(); assert message(0x10a, k[9:17], snonce, RSN) == 0; w.run(400)
    m3 = [f for f in w.frames if f[12:14] == b'\x88\x8e']
    if not m3: return 'no message 3'
    k = m3[-1][14:]; n = struct.unpack('>H', k[97:99])[0]; signed = bytearray(k[:99 + n]); signed[81:97] = bytes(16)
    assert struct.unpack('>H', k[5:7])[0] == 0x13ca and k[17:49] == anonce and hmac.new(ptk[:16], signed, 'sha1').digest()[:16] == k[81:97], 'message 3'
    body = aes_key_unwrap(ptk[16:32], k[99:99 + n]); assert body[:22] == RSN and body[22:28] == b'\xdd\x16\0\x0f\xac\1' and body[28] & 3 == 1, body.hex()
    gtk = body[30:46]; w.frames.clear(); assert message(0x30a, k[9:17], bytes(32), b'') == 0
    for index, pair, value in ((0, 1, ptk[32:48]), (1, 0, gtk)):
        key = w.model.Key(); key.index, key.pairwise, key.has_pn = index, pair, 1; key.ccmp[:] = value
        if pair: key.peer[:] = address
        assert w.lib.mw_set_key(w.ctx, C.byref(key)) == 0
    assert w.lib.mw_set_port(w.ctx, 1) == 0; w.run(100); return None
def checksum(b): v = sum(struct.unpack('>%dH' % (len(b) // 2), b)); v = (v & 0xffff) + (v >> 16); return (v & 0xffff) + (v >> 16)
def packet(w, address, to_mac, src, dst, proto, body):
    h = bytearray(struct.pack('>BBHHHBBH4s4s', 0x45, 0, 20 + len(body), 1, 0, 64, proto, 0, src, dst)); h[10:12] = struct.pack('>H', ~checksum(bytes(h)) & 0xffff)
    return send(w, to_mac + w.mac + b'\x08\0' + bytes(h) + body)
def network(w, address):
    """DHCP, ARP and a ping, as a client."""
    me, ap, all4, all6 = bytes([192, 168, 49, 50]), bytes([192, 168, 49, 1]), bytes([255] * 4), bytes([255] * 6); got = []
    for kind in (1, 3):
        b = struct.pack('>BBBBIHH', 1, 1, 6, 0, 0x4d4f4348, 0, 0) + bytes(16) + w.mac + bytes(10 + 192) + b'\x63\x82\x53\x63' + bytes([53, 1, kind, 50, 4]) + me + b'\xff'
        w.frames.clear(); assert packet(w, address, all6, bytes(4), all4, 17, struct.pack('>HHHH', 68, 67, 8 + len(b), 0) + b) == 0; w.run(100)
        f = w.frames[-1]; assert f[:6] == w.mac and checksum(f[14:34]) == 0xffff and f[34:38] == b'\0C\0D' and f[58:62] == me and f[42 + 240:42 + 243] == bytes([53, 1, 2 if kind == 1 else 5]), f.hex(); got.append(f[284])
    w.frames.clear(); assert send(w, all6 + w.mac + b'\x08\x06' + bytes([0, 1, 8, 0, 6, 4, 0, 1]) + w.mac + me + bytes(6) + ap) == 0; w.run(100)
    f = w.frames[-1]; assert f[12:14] == b'\x08\x06' and f[21] == 2 and f[28:32] == ap and f[32:42] == w.mac + me; gate = f[22:28]
    echo = bytearray(b'\x08\0\0\0\0\1\0\2' + bytes(range(32))); echo[2:4] = struct.pack('>H', ~checksum(bytes(echo)) & 0xffff)
    w.frames.clear(); assert packet(w, address, gate, me, ap, 1, bytes(echo)) == 0; w.run(100)
    f = w.frames[-1]; assert f[34] == 0 and checksum(f[34:]) == 0xffff and f[38:] == bytes(echo[4:]), f.hex(); return 'address, ARP, ping'
AP1, AP2 = bytes.fromhex('024d4f434801'), bytes.fromhex('024d4f434802')
def show(w, n=14):
    c, lines = w.h.counters(); print('  counters:', {k: c[k] for k in ('boots', 'broken', 'first_broken', 'first_value', 'joins', 'short_values', 'handshakes', 'wrong_code', 'keys', 'early', 'sent', 'leases', 'pings', 'blank')})
    for x in lines[-n:]: print('   ', *x)
def story(tree, extra=(), pmk=chip2.PMK, quiet=False):
    with tempfile.TemporaryDirectory(dir=N) as t:
        w = world(tree, Path(t), extra); print(' first start:', w.start()); assert w.lib.mw_scan_mode(w.ctx, None, 3, 0) == 0
        while not w.ended: w.run(50)
        print(' search:', w.bss); r = join(w, chip2.NAME, AP1, 1, RSN); print(' join the network with a password:', r)
        if not r:
            w.run(300); print(' links:', w.links); print(' handshake:', handshake(w, AP1, pmk))
            if pmk == chip2.PMK: print(' network:', network(w, AP1)); print(' leave:', w.lib.mw_disconnect(w.ctx), w.links[-1])
        w.lib.mw_stop(w.ctx, 0); print(' off and on again:', w.start())
        if not quiet: show(w)
if __name__ == '__main__':
    for tree in sys.argv[1:]: print(tree.split('/')[-1]); story(Path(tree))

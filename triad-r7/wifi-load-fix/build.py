#!/usr/bin/python3 -B
"""Relink the three WLAN drivers so that Windows can load them. Host only: signs nothing, writes no card.

lld-link sets IMAGE_DLLCHARACTERISTICS_TERMINAL_SERVER_AWARE (0x8000) unless told otherwise. Windows 15035 takes a
native image with that bit for a session driver (like win32k) and refuses to load it any other way: status
0xC0000018, which plug and play reports as 0xC000026C. MSVC's /DRIVER leaves the bit clear.

The existing build scripts run unchanged. lld-link appends the variable _LINK_ to its command line, so
/tsaware:no reaches every link. Each driver is linked twice, without and with the option. The first link must equal
the recorded one; the second may differ from it only in the bit, the checksum and the reproducible-build stamp.

--write puts the result in build/windows-triad-r7/wifi-load-fix-1 and creates receipt.json, once each.
--verify builds again and compares with both.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / 'build/windows-triad-r7/wifi-load-fix-1'
RECEIPT = HERE / 'receipt.json'
BIT = 0x8000
# unsigned links made before this step: host 0.1.0.0, F2 0.2.0.2, F1 0.2.0.5
BEFORE = {'mochawifi.sys': '122068c10cab0b884d6ea5d79aefc91632851c6a18c16255e48d8b123d9122ed', 'MochaSdio.sys': '37709565b17547b322704e8215f662a9236cff4a14d508516f9f4c7eb6a4627d',
          'MochaWlan.sys': '7f9433ed813ee1a326ff1d403fa37f50aa8a20f902bf5d951e119e6fc50b0eff'}


def need(ok, message):
    if not ok:
        raise SystemExit('FAIL: ' + message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def link_all(out, fixed):
    """The unchanged build scripts, with a private output root."""
    env = dict(os.environ, MOCHA_WIFI_BUILD_ROOT=str(out / 'net'), PYTHONDONTWRITEBYTECODE='1')
    env.pop('LINK', None)
    env.pop('_LINK_', None)
    if fixed:
        env['_LINK_'] = '/tsaware:no'
    (out / 'host').mkdir(parents=True)
    host = ("import importlib.util, pathlib, sys; s = importlib.util.spec_from_file_location('b', sys.argv[1]); "
            "m = importlib.util.module_from_spec(s); s.loader.exec_module(m); m.OUT = pathlib.Path(sys.argv[2]); "
            "m.firmware(); m.host()")
    def go(*args):
        done = subprocess.run([sys.executable, '-B', *map(str, args)], cwd=ROOT, env=env, capture_output=True, text=True)
        need(done.returncode == 0, f'{args[0]}: {done.stderr[-1500:]}')
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(go, '-c', host, ROOT / 'wifi-board/build.py', out / 'host')
        go(ROOT / 'wifi/build.py', '--only', 'driver')
        go(ROOT / 'wifi-ndis/build.py')
        first.result()
    return {'mochawifi.sys': out / 'host/mochawifi.sys', 'mochawifi.inf': out / 'host/mochawifi.inf',
            'MochaSdio.sys': out / 'net/wifi/driver/MochaSdio.sys', 'MochaSdio.inf': out / 'net/wifi/driver/MochaSdio.inf',
            'MochaWlan.sys': out / 'net/wifi-ndis/MochaWlan.sys', 'MochaWlan.inf': out / 'net/wifi-ndis/MochaWlan.inf',
            'MochaWlan.map': out / 'net/wifi-ndis/MochaWlan.map'}


def header(raw):
    o = struct.unpack_from('<I', raw, 0x3c)[0]
    return o, struct.unpack_from('<H', raw, o + 24 + 70)[0]


def checksum(raw):
    o = struct.unpack_from('<I', raw, 0x3c)[0] + 24 + 64
    raw, total = bytearray(raw), 0
    raw[o:o + 4] = bytes(4)
    for (word,) in struct.iter_unpack('<H', bytes(raw) + bytes(len(raw) % 2)):
        total += word
        total = (total & 0xffff) + (total >> 16)
    return total + len(raw)


def compare(name, old, new):
    """Every differing byte must be one of the fields the option is allowed to change."""
    need(len(old) == len(new), name + ': size changed')
    o, flags = header(old)
    n, fixed = header(new)
    need(o == n and flags & BIT and fixed == flags & ~BIT, f'{name}: flags {flags:#x} -> {fixed:#x}')
    allowed = {'flags': range(o + 24 + 70, o + 24 + 72), 'checksum': range(o + 24 + 64, o + 24 + 68)}
    if name == 'mochawifi.sys':     # /Brepro: the stamp is a hash of the image, also kept in the debug directory
        old_stamp, new_stamp = old[o + 8:o + 12], new[o + 8:o + 12]
        allowed['stamp'] = range(o + 8, o + 12)
        for k in range(0, len(old) - 3, 4):
            if old[k:k + 4] == old_stamp and new[k:k + 4] == new_stamp and k != o + 8:
                allowed[f'debug stamp at {k:#x}'] = range(k, k + 4)
    places = set().union(*allowed.values())
    other = [i for i in range(len(old)) if old[i] != new[i] and i not in places]
    need(not other, f'{name}: {len(other)} other bytes changed, first at {other[:1]}')
    want = checksum(new)
    have = struct.unpack_from('<I', new, n + 24 + 64)[0]
    need(have in (0, want), name + ': wrong checksum')
    return dict(before_sha256=sha(old), sha256=sha(new), bytes=len(new), flags_before=hex(flags), flags=hex(fixed),
                changed_fields=sorted(allowed), pe_checksum=hex(have))


def build(work):
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.submit(link_all, work / 'before', False), pool.submit(link_all, work / 'after', True)
        before, after = a.result(), b.result()
    report = {}
    for name in ('mochawifi.sys', 'MochaSdio.sys', 'MochaWlan.sys'):
        old = before[name].read_bytes()
        need(sha(old) == BEFORE[name], f'{name}: the link without the option is not the recorded one ({sha(old)})')
        report[name] = compare(name, old, after[name].read_bytes())
    for name in ('mochawifi.inf', 'MochaSdio.inf', 'MochaWlan.inf'):
        need(before[name].read_bytes() == after[name].read_bytes(), name + ' changed')
        report[name] = dict(sha256=sha(after[name].read_bytes()))
    sources = [ROOT / 'wifi-board' / n for n in ('build.py', 'mochawifi.c', 'mochawifi.inf')]
    sources += sorted(p for d in ('wifi', 'wifi-ndis') for p in (ROOT / d).iterdir() if p.suffix in ('.c', '.h', '.py', '.inf'))
    receipt = dict(label='离线', what='unsigned relink of the three WLAN drivers with /tsaware:no; code unchanged',
                   signed=False, on_card=False, on_board=False, files=report,
                   sources_sha256={str(p.relative_to(ROOT)): sha(p.read_bytes()) for p in sources},
                   build_py_sha256=sha(Path(__file__).read_bytes()))
    return after, receipt


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    if args.write:
        need(not OUT.exists() and not RECEIPT.exists(), 'output or receipt exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-load-fix-') as tmp:
        after, receipt = build(Path(tmp))
        if args.write:
            OUT.mkdir()
            for name, path in after.items():
                (OUT / name).write_bytes(path.read_bytes())
            RECEIPT.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n')
        else:
            need(json.loads(RECEIPT.read_text()) == receipt, 'receipt.json differs from this build')
            for name, path in after.items():
                need((OUT / name).read_bytes() == path.read_bytes(), f'{name} differs from this build')
    for name, r in receipt['files'].items():
        print(name, r['sha256'], r.get('flags', ''))
    print('OK')


if __name__ == '__main__':
    main()

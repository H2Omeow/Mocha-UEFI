#!/usr/bin/python3 -B
"""Build the WLAN drivers with connect-fix.patch on top of ../wifi-start-fix/start-fix.patch. Host only: signs nothing, writes no card.

wifi/, wifi-ndis/ and wifi-board/ stay as they are; other receipts pin them. Both patches are applied to a temporary copy
and the project's own build scripts run there. The same copy without connect-fix.patch must give exactly the files of
wifi-start-fix-2, so nothing but this patch can be the difference. The host driver mochawifi.sys comes out unchanged.
MochaSdio.sys and MochaWlan.sys are new and belong together: they share a structure whose size has changed.

--write puts the result in build/windows-triad-r7/wifi-connect-1 and creates receipt.json, once each.
--verify builds again and compares with both.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
_spec = importlib.util.spec_from_file_location('mocha_wifi_start_fix', HERE.parent / 'wifi-start-fix/build.py')
start_fix = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(start_fix)

need, sha, load_fix = start_fix.need, start_fix.sha, start_fix.load_fix
OUT = ROOT / 'build/windows-triad-r7/wifi-connect-1'
RECEIPT = HERE / 'receipt.json'
PATCH = HERE / 'connect-fix.patch'
NEW, SAME = ('MochaSdio.sys', 'MochaWlan.sys'), ('mochawifi.sys', 'mochawifi.inf', 'MochaSdio.inf', 'MochaWlan.inf')
CHANGED = ['wifi-ndis/adapter.c', 'wifi-ndis/attrs.c', 'wifi-ndis/frames.c', 'wifi-ndis/frames.h', 'wifi-ndis/oids.c', 'wifi-ndis/sta.h', 'wifi-ndis/station.c',
           'wifi/chip.c', 'wifi/driver.c', 'wifi/fullmac.c', 'wifi/fullmac.h', 'wifi/sdbus_io.c', 'wifi/sdbus_io.h', 'wifi/sdbus_ops.c', 'wifi/sdbus_ops.h']
TESTS = ['wifi-ndis/model.py', 'wifi-ndis/tests/armnt.py', 'wifi-ndis/tests/ndis_regression.py', 'wifi-ndis/tests/power_15035.py', 'wifi-ndis/tests/sdbus_abort.py', 'wifi-ndis/tests/wdk_abi.py', 'wifi/model.py']


def hashes(root):
    return {str(p.relative_to(root)): sha(p.read_bytes()) for d in start_fix.COPIED for p in (root / d).rglob('*') if p.is_file() and p.suffix != '.pyc'}


def link(work, patched, change=None):
    """The tree and its linked files. change: one more edit of the patched tree, for a test without one of the repairs."""
    seen = {}

    def apply(root):
        seen['before'] = was = hashes(root)
        subprocess.run(['git', 'apply', '--whitespace=error', PATCH], cwd=root, check=True)
        seen['after'] = now = hashes(root)
        differ = sorted(p for p in was.keys() | now.keys() if was.get(p) != now.get(p))
        need(differ == sorted(CHANGED + TESTS), f'the patch changed {differ}')
        if change:
            change(root)
    root, files = start_fix.link(work, True, apply if patched else None)
    return root, files, seen


def build(work):
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.submit(link, work / 'old', False), pool.submit(link, work / 'new', True)
        (_, old, _), (_, new, seen) = a.result(), b.result()
    before = json.loads((HERE.parent / 'wifi-start-fix/receipt.json').read_text())['files']
    files = {}
    for name in NEW + SAME:
        was, now = sha(old[name].read_bytes()), new[name].read_bytes()
        need(was == before[name]['sha256'], f'{name}: without the patch it is not the file of wifi-start-fix-2 ({was})')
        need((name in NEW) == (sha(now) != was), f'{name}: ' + ('not changed' if name in NEW else 'changed'))
        files[name] = dict(sha256=sha(now), bytes=len(now), before_sha256=was)
        if name.endswith('.sys'):
            need(not load_fix.header(now)[1] & load_fix.BIT, name + ': Windows would refuse this image')
    receipt = dict(label='离线', what='unsigned WLAN drivers with connect-fix.patch; mochawifi.sys and the three INF files are those of wifi-start-fix-2',
                   signed=False, on_card=False, on_board=False, patch_sha256=sha(PATCH.read_bytes()), start_fix_patch_sha256=sha(start_fix.PATCH.read_bytes()), files=files,
                   patched_sources_sha256={p: dict(before=seen['before'][p], after=seen['after'][p]) for p in CHANGED + TESTS},
                   build_py_sha256=sha(Path(__file__).read_bytes()))
    return new, receipt


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    if args.write:
        need(not OUT.exists() and not RECEIPT.exists(), 'output or receipt exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-connect-') as tmp:
        new, receipt = build(Path(tmp))
        if args.write:
            OUT.mkdir()
            for name, path in new.items():
                (OUT / name).write_bytes(path.read_bytes())
            RECEIPT.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n')
        else:
            need(json.loads(RECEIPT.read_text()) == receipt, 'receipt.json differs from this build')
            for name, path in new.items():
                need((OUT / name).read_bytes() == path.read_bytes(), f'{name} differs from this build')
    for name, r in receipt['files'].items():
        print(name, r['sha256'], r['bytes'], 'new' if name in NEW else 'as before')
    print('OK')


if __name__ == '__main__':
    main()

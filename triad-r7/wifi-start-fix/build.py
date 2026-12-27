#!/usr/bin/python3 -B
"""Build the three WLAN drivers with start-fix.patch. Host only: signs nothing, writes no card.

wifi/, wifi-ndis/ and wifi-board/ stay as they are; other receipts pin them. The patch is applied to a temporary copy
and the project's own build scripts run there, with /tsaware:no as in wifi-load-fix. The same copy without the patch
must give exactly the files of wifi-load-fix-1, so nothing but the patch can be the difference.

--write puts the result in build/windows-triad-r7/wifi-start-fix-2 and creates receipt.json, once each.
--verify builds again and compares with both.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
_spec = importlib.util.spec_from_file_location('mocha_wifi_load_fix', HERE.parent / 'wifi-load-fix/build.py')
load_fix = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(load_fix)

need, sha = load_fix.need, load_fix.sha
OUT = ROOT / 'build/windows-triad-r7/wifi-start-fix-2'
RECEIPT = HERE / 'receipt.json'
PATCH = HERE / 'start-fix.patch'
COPIED = ('wifi', 'wifi-ndis', 'wifi-board')
CHANGED = ['wifi-board/mochawifi.c', 'wifi-ndis/adapter.c', 'wifi-ndis/attrs.c', 'wifi-ndis/frames.c', 'wifi-ndis/frames.h', 'wifi-ndis/oids.c',
           'wifi-ndis/sta.h', 'wifi-ndis/station.c', 'wifi/chip.c', 'wifi/chip.h', 'wifi/driver.c', 'wifi/fullmac.c', 'wifi/fullmac.h', 'wifi/sdbus_io.c', 'wifi/sdbus_io.h',
           'wifi/sdbus_ops.c', 'wifi/sdbus_ops.h', 'wifi/wire.c']
TESTS = ['wifi-ndis/model.py', 'wifi-ndis/tests/armnt.py', 'wifi-ndis/tests/ndis_regression.py', 'wifi-ndis/tests/power_15035.py', 'wifi-ndis/tests/sdio_startup.py', 'wifi/model.py']


def tree(work, patched):
    """The project as the build scripts see it: real copies of the three folders, links to all the rest."""
    root = work / 'tree'
    root.mkdir(parents=True)
    for entry in ROOT.iterdir():
        if entry.name in COPIED:
            shutil.copytree(entry, root / entry.name, ignore=shutil.ignore_patterns('__pycache__', 'f1-0.*'))
        else:
            (root / entry.name).symlink_to(entry)
    if patched:
        subprocess.run(['git', 'apply', '--whitespace=error', PATCH], cwd=root, check=True)
    changed = sorted(str(p.relative_to(root)) for d in COPIED for p in (root / d).rglob('*')
                     if p.is_file() and p.read_bytes() != (ROOT / p.relative_to(root)).read_bytes())
    need(changed == (sorted(CHANGED + TESTS) if patched else []), f'the patch changed {changed}')
    return root


def link(work, patched, change=None):
    load_fix.ROOT = None        # link_all() must use the tree it is given
    root = tree(work, patched)
    if change:                  # chain_test.py: a test without one of the repairs
        change(root)
    code = ("import sys, pathlib; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); import build as b; "
            "b.ROOT = pathlib.Path(sys.argv[2]); r = b.link_all(pathlib.Path(sys.argv[3]), True); "
            "print('\\n'.join(f'{k}\\t{v}' for k, v in r.items()))")
    done = subprocess.run([sys.executable, '-B', '-c', code, HERE.parent / 'wifi-load-fix', root, work / 'out'],
                          capture_output=True, text=True)
    need(done.returncode == 0, 'build: ' + done.stderr[-3000:])
    return root, {k: Path(v) for k, v in (line.split('\t') for line in done.stdout.splitlines()[-7:])}


def build(work):
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.submit(link, work / 'old', False), pool.submit(link, work / 'new', True)
        (_, old), (root, new) = a.result(), b.result()
    before = json.loads((HERE.parent / 'wifi-load-fix/receipt.json').read_text())['files']
    files = {}
    for name in ('mochawifi.sys', 'MochaSdio.sys', 'MochaWlan.sys', 'mochawifi.inf', 'MochaSdio.inf', 'MochaWlan.inf'):
        was, now = sha(old[name].read_bytes()), new[name].read_bytes()
        need(was == before[name]['sha256'], f'{name}: without the patch it is not the file of wifi-load-fix-1 ({was})')
        need(name.endswith('.sys') == (sha(now) != was), f'{name}: ' + ('not ' if name.endswith('.sys') else '') + 'changed')
        files[name] = dict(sha256=sha(now), bytes=len(now), before_sha256=was)
        if name.endswith('.sys'):
            need(not load_fix.header(now)[1] & load_fix.BIT, name + ': Windows would refuse this image')
    receipt = dict(label='离线', what='unsigned WLAN host, F2 and F1 drivers with start-fix.patch', signed=False, on_card=False,
                   on_board=False, patch_sha256=sha(PATCH.read_bytes()), files=files,
                   patched_sources_sha256={p: dict(before=sha((ROOT / p).read_bytes()), after=sha((root / p).read_bytes())) for p in CHANGED + TESTS},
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
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-start-fix-') as tmp:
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
        print(name, r['sha256'], r['bytes'])
    print('OK')


if __name__ == '__main__':
    main()

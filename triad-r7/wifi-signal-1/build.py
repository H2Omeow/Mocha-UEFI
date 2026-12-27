#!/usr/bin/python3 -B
"""Build the WLAN driver MochaWlan.sys with signal.patch on top of ../wifi-connect-2/keep-running.patch. Host only: signs nothing, writes no card.

wifi/, wifi-ndis/ and wifi-board/ stay as they are; other receipts pin them. All patches are applied to a temporary copy
and the project's own build scripts run there. The same copy without signal.patch must give exactly the files of
wifi-connect-2, which are on the card, so nothing but this patch can be the difference. Only MochaWlan.sys is new.

--write puts the result in build/windows-triad-r7/wifi-signal-1 and creates receipt.json, once each.
--verify builds again and compares with both.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
_spec = importlib.util.spec_from_file_location('mocha_wifi_connect_2', HERE.parent / 'wifi-connect-2/build.py')
before = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(before)

connect = before.connect
need, sha, load_fix = before.need, before.sha, before.load_fix
OUT = ROOT / 'build/windows-triad-r7/wifi-signal-1'
RECEIPT = HERE / 'receipt.json'
PATCH = HERE / 'signal.patch'
TMP = os.environ.get('MOCHA_TMP', '/var/tmp')
NEW, SAME = ('MochaWlan.sys',), ('MochaSdio.sys', 'mochawifi.sys', 'mochawifi.inf', 'MochaSdio.inf', 'MochaWlan.inf')
CHANGED = ['wifi-ndis/oids.c', 'wifi-ndis/sta.h', 'wifi-ndis/station.c', 'wifi/fullmac.c', 'wifi/fullmac.h']
TESTS = ['wifi-ndis/tests/armnt.py', 'wifi-ndis/tests/ndis_regression.py', 'wifi-ndis/tests/wdk_abi.py', 'wifi/model.py']


def patch(root, seen=None):
    was = connect.hashes(root)
    subprocess.run(['git', 'apply', '--whitespace=error', PATCH], cwd=root, check=True)
    now = connect.hashes(root)
    differ = sorted(p for p in was.keys() | now.keys() if was.get(p) != now.get(p))
    need(differ == sorted(CHANGED + TESTS), f'the patch changed {differ}')
    if seen is not None: seen.update(before=was, after=now)


def link(work, patched, change=None):
    """The tree and its linked files. change: one more edit of the patched tree, for a test without one of the repairs."""
    seen = {}

    def apply(root):
        if patched: patch(root, seen)
        if change: change(root)
    root, files, _ = before.link(work, True, apply)
    return root, files, seen


def both(work):
    """The tree of wifi-connect-2 and the new one, at the same time."""
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.submit(link, work / 'old', False), pool.submit(link, work / 'new', True)
        return a.result(), b.result()


def build(work):
    (_, old, _), (_, new, seen) = both(work)
    stored = json.loads(before.RECEIPT.read_text())['files']
    files = {}
    for name in NEW + SAME:
        was, now = sha(old[name].read_bytes()), new[name].read_bytes()
        need(was == stored[name]['sha256'], f'{name}: without the patch it is not the file of wifi-connect-2 ({was})')
        need((name in NEW) == (sha(now) != was), f'{name}: ' + ('not changed' if name in NEW else 'changed'))
        files[name] = dict(sha256=sha(now), bytes=len(now), before_sha256=was)
        if name.endswith('.sys'):
            need(not load_fix.header(now)[1] & load_fix.BIT, name + ': Windows would refuse this image')
    receipt = dict(label='离线', what='unsigned MochaWlan.sys with signal.patch; every other file is that of wifi-connect-2',
                   signed=False, on_card=False, on_board=False, patch_sha256=sha(PATCH.read_bytes()), keep_running_patch_sha256=sha(before.PATCH.read_bytes()),
                   connect_fix_patch_sha256=sha(connect.PATCH.read_bytes()), start_fix_patch_sha256=sha(connect.start_fix.PATCH.read_bytes()), files=files,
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
    with tempfile.TemporaryDirectory(dir=TMP, prefix='mocha-wifi-signal-1-') as tmp:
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

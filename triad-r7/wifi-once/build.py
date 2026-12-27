#!/usr/bin/python3 -B
"""Build the WLAN host driver mochawifi.sys with once.patch on top of ../wifi-start-fix/start-fix.patch. Host only: signs nothing, writes no card.

wifi-board/ stays as it is; other receipts pin it. The patches are applied to a temporary copy and the project's own build
scripts run there. The same copy without once.patch must give exactly the host driver of wifi-start-fix-2, which is the one
on the card, so nothing but this patch can be the difference. The other two WLAN drivers are not touched.

--write puts the result in build/windows-triad-r7/wifi-once-1 and creates receipt.json, once each.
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
_spec = importlib.util.spec_from_file_location('mocha_wifi_start_fix', HERE.parent / 'wifi-start-fix/build.py')
start = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(start)
need, sha, load_fix = start.need, start.sha, start.load_fix
OUT, RECEIPT, PATCH = ROOT / 'build/windows-triad-r7/wifi-once-1', HERE / 'receipt.json', HERE / 'once.patch'
SOURCE, NAME = 'wifi-board/mochawifi.c', 'mochawifi.sys'


def patch(root):
    before = {p: sha((root / p).read_bytes()) for p in start.CHANGED}
    subprocess.run(['git', 'apply', '--whitespace=error', PATCH], cwd=root, check=True)
    need([p for p in start.CHANGED if sha((root / p).read_bytes()) != before[p]] == [SOURCE], 'the patch must change one file')


def link(work, patched, change=None):
    """The tree and its linked files. change: one more edit of the patched tree, for a test of a wrong repair."""
    def apply(root):
        if patched: patch(root)
        if change: change(root)
    return start.link(work, True, apply)


def build(work):
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.submit(link, work / 'old', False), pool.submit(link, work / 'new', True)
        (was, old), (root, new) = a.result(), b.result()
    known = json.loads((HERE.parent / 'wifi-start-fix/receipt.json').read_text())['files']
    for name, r in known.items():
        need(sha(old[name].read_bytes()) == r['sha256'], f'{name}: without the patch it is not the file of wifi-start-fix-2')
        need((new[name].read_bytes() != old[name].read_bytes()) == (name == NAME), f'{name}: only {NAME} may change')
    image = new[NAME].read_bytes()
    need(not load_fix.header(image)[1] & load_fix.BIT, 'Windows would refuse this image')
    return new, dict(label='离线', what='unsigned WLAN host driver with once.patch', signed=False, on_card=False, on_board=False,
                     patch_sha256=sha(PATCH.read_bytes()), files={NAME: dict(sha256=sha(image), bytes=len(image), before_sha256=known[NAME]['sha256'])},
                     patched_sources_sha256={SOURCE: dict(before=sha((was / SOURCE).read_bytes()), after=sha((root / SOURCE).read_bytes()))},
                     build_py_sha256=sha(Path(__file__).read_bytes()))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    if args.write: need(not OUT.exists() and not RECEIPT.exists(), 'output or receipt exists already')
    with tempfile.TemporaryDirectory(dir=os.environ.get('MOCHA_TMP', '/var/tmp'), prefix='mocha-wifi-once-') as tmp:
        new, receipt = build(Path(tmp))
        if args.write:
            OUT.mkdir()
            (OUT / NAME).write_bytes(new[NAME].read_bytes())
            RECEIPT.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n')
        else:
            need(json.loads(RECEIPT.read_text()) == receipt and (OUT / NAME).read_bytes() == new[NAME].read_bytes(), 'this build differs from receipt.json')
    print(NAME, receipt['files'][NAME]['sha256'], receipt['files'][NAME]['bytes'])
    print('OK')


if __name__ == '__main__':
    main()

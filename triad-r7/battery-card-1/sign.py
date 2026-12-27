#!/usr/bin/python3 -B
"""Sign the touch driver with the battery (../battery-1) with a fresh one-release local development leaf.
Host only: writes no card, contacts no tablet. The work is done by ../wifi-card-1/sign.py, which is not changed; here are only the
other inputs. The INF is the one of release 0.2.1.0 (../../touch/package), which the card has already.

  sign.py --issue     ONLY after the owner has said "签名并写卡": sign once, write sign-receipt.json
  sign.py --verify    recheck the release and the unsigned inputs against sign-receipt.json
"""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
spec = importlib.util.spec_from_file_location('mocha_wifi_card_1_sign', TRIAD / 'wifi-card-1/sign.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
need, digest = base.need, base.digest

BASE_SHA = 'cf4d0dbe36821286f50f4226d573bfa33c4e8b2794d11af79e1e6e910e16e8db'
INPUT = TRIAD / 'battery-1/receipt.json'
RECEIPT = HERE / 'sign-receipt.json'
base.UNSIGNED = ROOT / 'build/windows-triad-r7/battery-1'
base.RELEASES = ROOT / 'build/windows-triad-r7/battery-card-1-release'
base.LABEL = 'battery-1'
FROM = {'MochaTouchVhf.inf': ROOT / 'touch/package/release-0.2.1.0/driver', 'MochaTouchVhf.sys': base.UNSIGNED}
base.PACKAGES = {
    'touch': {'MochaTouchVhf.inf': '5dfcdade4869502f549778bac1349cf8ddd39398a2b0f811e74d3cfc89fe5368',
              'MochaTouchVhf.sys': '81abe383729fac3a9d90a25c428a453cb20b7fc09e8a3576011bd000889f44cc'}}


def inputs(folder):
    for package, files in base.PACKAGES.items():
        (folder / package).mkdir(parents=True)
        for name, want in files.items():
            data = (FROM[name] / name).read_bytes()
            need(base.sha256(data).hexdigest() == want, 'unexpected input ' + name)
            (folder / package / name).write_bytes(data)
    return folder


base.inputs = inputs


def input_as_built():
    built = json.loads(INPUT.read_text())['files']['MochaTouchVhf.sys']['sha256']
    need(built == base.PACKAGES['touch']['MochaTouchVhf.sys'], 'not the file of ../battery-1')


def describe():
    input_as_built()
    return dict(base.describe(), built_by='triad-r7/battery-1/build.py', build_receipt_sha256=digest(INPUT),
                sign_py_sha256=digest(__file__), shared_sign_py_sha256=digest(base.__file__))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--issue', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = cli.parse_args()
    need(digest(base.__file__) == BASE_SHA, 'unexpected ../wifi-card-1/sign.py')
    if args.issue:
        need(not (base.RELEASES / base.LABEL).exists() and not RECEIPT.exists(), 'this release was already issued')
        input_as_built()
        with tempfile.TemporaryDirectory() as temp:
            base.packer('pack', inputs(Path(temp) / 'in'), '--release', base.LABEL, '--output-root', base.RELEASES, *base.order())
    need(args.issue or RECEIPT.exists(), 'not signed yet')
    text = json.dumps(describe(), indent=1, sort_keys=True, ensure_ascii=False) + '\n'
    if args.issue:
        RECEIPT.write_text(text)
        print('issued; sign-receipt.json', digest(RECEIPT))
    else:
        need(RECEIPT.read_text() == text, 'release differs from sign-receipt.json')
        print('verify OK:', digest(RECEIPT))
    for name, d in json.loads(text)['drivers'].items():
        print(f"  {name} {d['driver_ver'].split(',')[1]}: {d['bytes']} bytes, {d['sha256']}")

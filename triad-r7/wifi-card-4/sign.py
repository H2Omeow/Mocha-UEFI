#!/usr/bin/python3 -B
"""Sign the two WLAN drivers of ../wifi-connect-2 (function 2 and function 1) with a fresh one-release local development leaf.
Host only: writes no card, contacts no tablet. The work is done by ../wifi-card-1/sign.py, which is not changed; here are
only the other inputs. The host driver mochawifi.sys has not changed and keeps its signed file on the card.

  sign.py --issue     ONLY after the owner has said "签名并写卡": sign once, write sign-receipt.json
  sign.py --verify    recheck the release and the unsigned inputs against sign-receipt.json

The release holds the vendor's WLAN firmware inside MochaWlan.sys: it stays on this computer and on the owner's card.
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
INPUT = TRIAD / 'wifi-connect-2/receipt.json'
RECEIPT = HERE / 'sign-receipt.json'
base.UNSIGNED = ROOT / 'build/windows-triad-r7/wifi-connect-2'
base.RELEASES = ROOT / 'build/windows-triad-r7/wifi-card-4-release'
base.LABEL = 'wifi-connect-2'
# folder in the release, in installation order; the hashes are those of ../wifi-connect-2/receipt.json
base.PACKAGES = {
    'sdio-f2': {'MochaSdio.inf': '6f2219d79d43ea86aa47b9b7c9708e712fcadb65e2acfd9dedee5e6bfbf433fb',
                'MochaSdio.sys': '63a42e5be108127b2c3f0b84ae32f7db9f5b351bc4b2399d5e8a70079801a901'},
    'sdio-f1': {'MochaWlan.inf': 'e6db260705a26ca81d9db0a2cd64488dbba6124852d9b571036461aebeba7916',
                'MochaWlan.sys': 'b845934bce9249777c50b8ea913fc1effb5ecda772d3679172e93ee88782ed13'}}


def inputs_as_built():
    built = json.loads(INPUT.read_text())['files']
    need(all(built[n]['sha256'] == want for files in base.PACKAGES.values() for n, want in files.items()), 'not the files of ../wifi-connect-2')


def describe():
    inputs_as_built()
    return dict(base.describe(), built_by='triad-r7/wifi-connect-2/build.py', build_receipt_sha256=digest(INPUT),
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
        inputs_as_built()
        with tempfile.TemporaryDirectory() as temp:
            base.packer('pack', base.inputs(Path(temp) / 'in'), '--release', base.LABEL, '--output-root', base.RELEASES, *base.order())
    text = json.dumps(describe(), indent=1, sort_keys=True, ensure_ascii=False) + '\n'
    if args.issue:
        RECEIPT.write_text(text)
        print('issued; sign-receipt.json', digest(RECEIPT))
    else:
        need(RECEIPT.read_text() == text, 'release differs from sign-receipt.json')
        print('verify OK:', digest(RECEIPT))
    for name, d in json.loads(text)['drivers'].items():
        print(f"  {name} {d['driver_ver'].split(',')[1]}: {d['bytes']} bytes, {d['sha256']}")

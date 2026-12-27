#!/usr/bin/python3 -B
"""Sign the three WLAN drivers of ../wifi-start-fix (SD host, function 2, function 1) with a fresh one-release local
development leaf. Host only: writes no card, contacts no tablet. The work is done by ../wifi-card-1/sign.py, which is
not changed; here are only the other inputs.

  sign.py --issue     sign once, write sign-receipt.json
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
INPUT = TRIAD / 'wifi-start-fix/receipt.json'
RECEIPT = HERE / 'sign-receipt.json'
base.UNSIGNED = ROOT / 'build/windows-triad-r7/wifi-start-fix-2'
base.RELEASES = ROOT / 'build/windows-triad-r7/wifi-card-2-release'
base.LABEL = 'wifi-start-fix-2'
# folder in the release, in installation order; the hashes are those of ../wifi-start-fix/receipt.json
base.PACKAGES = {
    'sdmmc1-host': {'mochawifi.inf': '8cfb1cc9e718c0437adea93ce14218be690ff032d3ad63069b99639160f83c7f',
                    'mochawifi.sys': 'ac8fb7655ee10ddc3c377cc6410e04a86707cebf9efa76352d320df4dd70df17'},
    'sdio-f2': {'MochaSdio.inf': '6f2219d79d43ea86aa47b9b7c9708e712fcadb65e2acfd9dedee5e6bfbf433fb',
                'MochaSdio.sys': 'e8db6977ee8c9d77e10f1d5aadfc9ac0bf9eef9ee4ffc64d16f12b0d33433f7a'},
    'sdio-f1': {'MochaWlan.inf': 'e6db260705a26ca81d9db0a2cd64488dbba6124852d9b571036461aebeba7916',
                'MochaWlan.sys': 'bb1ee1012da97afe9a51b51f2e5188fa2084a98206d17d5b6972cc7fab46e973'}}


def describe():
    built = json.loads(INPUT.read_text())['files']
    need(all(built[n]['sha256'] == want for files in base.PACKAGES.values() for n, want in files.items()), 'not the files of ../wifi-start-fix')
    return dict(base.describe(), built_by='triad-r7/wifi-start-fix/build.py', build_receipt_sha256=digest(INPUT),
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

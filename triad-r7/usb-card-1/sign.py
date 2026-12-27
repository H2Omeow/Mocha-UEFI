#!/usr/bin/python3 -B
"""Sign the touch driver with the plug (../usb-otg-1) with a fresh one-release local development leaf.
Host only: writes no card, contacts no tablet. The work is done by ../wifi-card-1/sign.py, which is not changed; here are only the
other inputs. The INF is the one of release 0.2.1.0 (../../touch/package), which the card has already. The ACPI table needs no signature.

  sign.py --issue     ONLY after the owner has said "签名并写卡": sign once, write sign-receipt.json
  sign.py --verify    recheck the release and the unsigned inputs against sign-receipt.json
  sign.py --ready     signs nothing: is everything there that --issue needs?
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
SYS, INF, DRIVER, RECEIPT = 'MochaTouchVhf.sys', 'MochaTouchVhf.inf', TRIAD / 'usb-otg-1', HERE / 'sign-receipt.json'
base.UNSIGNED = ROOT / 'build/windows-triad-r7/usb-otg-1'
base.RELEASES = ROOT / 'build/windows-triad-r7/usb-card-1-release'
base.LABEL = 'usb-otg-1'
FROM = {INF: ROOT / 'touch/package/release-0.2.1.0/driver', SYS: base.UNSIGNED}


def checked():
    """The file of build.py --write, which check.py and defects.py were about."""
    built, checks, defects = (json.loads((DRIVER / n).read_text()) for n in ('receipt.json', 'checks.json', 'defects.json'))
    sha = built['files'][SYS]['sha256']
    need(checks['files_sha256'][SYS] == sha == digest(base.UNSIGNED / SYS), 'not the file that was checked')
    need(all(built[k] == defects[k] for k in ('src_sha256', 'patch_sha256', 'asl_sha256')), 'the defects were tried on other sources')
    return sha


def inputs(folder):
    for package, files in base.PACKAGES.items():
        (folder / package).mkdir(parents=True)
        for name, want in files.items():
            data = (FROM[name] / name).read_bytes()
            need(base.sha256(data).hexdigest() == want, 'unexpected input ' + name)
            (folder / package / name).write_bytes(data)
    return folder


base.inputs = inputs


def describe():
    return dict(base.describe(), built_by='triad-r7/usb-otg-1/build.py', build_receipt_sha256=digest(DRIVER / 'receipt.json'),
                sign_py_sha256=digest(__file__), shared_sign_py_sha256=digest(base.__file__))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = cli.add_mutually_exclusive_group(required=True)
    for m in ('--issue', '--verify', '--ready'): mode.add_argument(m, action='store_true')
    args = cli.parse_args()
    need(digest(base.__file__) == BASE_SHA, 'unexpected ../wifi-card-1/sign.py')
    base.PACKAGES = {'touch': {INF: '5dfcdade4869502f549778bac1349cf8ddd39398a2b0f811e74d3cfc89fe5368', SYS: checked()}}
    if not args.verify: need(not (base.RELEASES / base.LABEL).exists() and not RECEIPT.exists(), 'this release was already issued')
    if args.ready:
        with tempfile.TemporaryDirectory() as temp: inputs(Path(temp) / 'in')
        print('ready to sign, not signed:', SYS, base.PACKAGES['touch'][SYS])
        sys.exit()
    if args.issue:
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

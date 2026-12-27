#!/usr/bin/python3 -B
"""Sign mochagpu.sys of ../gpu-windows-driver with a fresh one-release local development leaf. Host only: writes no card.

  sign.py --issue     ONLY after the owner has said "签名并写卡": sign once, write sign-receipt.json
  sign.py --verify    check the signed file and its input against sign-receipt.json again

The key and the certificate come from the project's shared packer (windows-desktop/avwifi-package/package.py), as for every
driver on this card; the key is only in memory. Only the driver file is signed: the card gets neither the installation file nor
a catalogue, and no certificate goes into any store. Windows takes such a file only in test-signing mode, which the card has.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
for folder in ('windows-desktop/avwifi-package', 'touch/package', 'windows-desktop/sdmmc3-driver', 'windows-desktop', 'touch-platform'):
    sys.path.insert(0, str(ROOT / folder))
spec = importlib.util.spec_from_file_location('mocha_wifi_card_1_sign', TRIAD / 'wifi-card-1/sign.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
need, digest = base.need, base.digest

BASE_SHA = 'cf4d0dbe36821286f50f4226d573bfa33c4e8b2794d11af79e1e6e910e16e8db'
NAME, LABEL = 'mochagpu.sys', 'gpu-1'
DRIVER = TRIAD / 'gpu-windows-driver'
UNSIGNED = ROOT / 'build/windows-triad-r7/gpu-windows-driver-1' / NAME
RELEASE = ROOT / 'build/windows-triad-r7/gpu-card-1-release' / LABEL
CERT, RECEIPT = 'Mocha-GPU-15035-LOCAL-DEV.cer', HERE / 'sign-receipt.json'


def unsigned():
    """The file of build.py --write, which test/check.py and the virtual machines were about."""
    data = UNSIGNED.read_bytes()
    sha = digest(UNSIGNED)
    built, checks, vm = (json.loads((DRIVER / n).read_text()) for n in ('receipt.json', 'checks.json', 'vm-results.json'))
    need(built['files'][NAME]['sha256'] == checks['driver'] == vm['programs'][NAME] == sha, 'not the file that was checked')
    need(all(r['as_expected'] for r in vm['runs']), 'a virtual machine did not end as expected')
    return data, sha


def describe():
    import package
    data, sha = unsigned()
    der, signed = (RELEASE / CERT).read_bytes(), (RELEASE / NAME).read_bytes()
    pins = dict(line.split('  ')[::-1] for line in (RELEASE / 'SHA256SUMS').read_text().splitlines())
    need(pins == {n: digest(RELEASE / n) for n in (NAME, CERT)}, 'the release differs from SHA256SUMS')
    image = package.sip_hash(data, package.check_sys(NAME, data), 'sha256').hex()
    need(image == package.sip_hash(signed, package.check_sys(NAME, signed), 'sha256').hex(), 'the image changed during signing')
    with tempfile.TemporaryDirectory() as tmp:
        pem, copy = Path(tmp) / 'leaf.pem', Path(tmp) / NAME
        pem.write_bytes(package.x509.load_der_x509_certificate(der).public_bytes(package.serialization.Encoding.PEM))
        copy.write_bytes(signed)
        r = subprocess.run([package.SG, 'verify', '-ignore-cdp', '-CAfile', str(pem), '-time', str(int(package.GUEST_CLOCK.timestamp())),
                            '-require-leaf-hash', 'SHA256:' + package.sha(der), '-in', str(copy)], capture_output=True, text=True)
        need(r.returncode == 0, 'the signature does not verify: ' + (r.stdout + r.stderr)[-600:])
    certificate = package.cert_info(der, LABEL)
    certificate['file'] = CERT
    return dict(label='离线', release=LABEL, directory=RELEASE.relative_to(ROOT).as_posix(), certificate=certificate,
                drivers={NAME: dict(sha256=pins[NAME], unsigned_sha256=sha, image_hash_before_and_after_signing=image,
                                    **base.only_signed(data, signed))},
                latch=json.loads((DRIVER / 'receipt.json').read_text())['latch'],
                shared_packer_sha256=base.PACKER_SHA, shared_sign_py_sha256=BASE_SHA, sign_py_sha256=digest(__file__),
                limits='Self-signed local development leaf; the private key existed only in memory during signing. Windows accepts '
                       'the file only in test-signing mode. The certificate is not to be added to any store of the card.')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--issue', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    need(digest(base.__file__) == BASE_SHA and digest(base.PACKER) == base.PACKER_SHA, 'unexpected shared signing code')
    if args.issue:
        need(not RELEASE.exists() and not RECEIPT.exists(), 'this release was already issued')
        import package
        data, _ = unsigned()
        RELEASE.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=RELEASE.parent, prefix='.release-') as tmp:
            work, staged = Path(tmp), Path(tmp) / 'release'
            staged.mkdir()
            with package.signer(LABEL, work) as (der, sign):
                (staged / NAME).write_bytes(sign(NAME, data))
                (staged / CERT).write_bytes(der)
            (staged / 'SHA256SUMS').write_text(''.join(f'{digest(staged / n)}  {n}\n' for n in (NAME, CERT)))
            staged.rename(RELEASE)
    need(args.issue or RECEIPT.exists(), 'not signed yet')
    text = json.dumps(describe(), indent=1, sort_keys=True, ensure_ascii=False) + '\n'
    if args.issue:
        RECEIPT.write_text(text)
    else:
        need(RECEIPT.read_text() == text, 'the release differs from sign-receipt.json')
    d = json.loads(text)['drivers'][NAME]
    print('issued' if args.issue else 'verify OK', digest(RECEIPT))
    print(f"  {NAME}: {d['bytes']} bytes, {d['sha256']}; everything but the signature unchanged: {d['everything_else_unchanged']}")


if __name__ == '__main__':
    main()

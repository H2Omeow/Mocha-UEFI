#!/usr/bin/python3 -B
"""Sign the two repaired WLAN drivers (SD host and SDIO function 2) with a fresh one-release local development
leaf, through the project's shared packer. Host only: writes no card, contacts no tablet.

  sign.py --issue     sign once, write sign-receipt.json
  sign.py --verify    recheck the release and the unsigned inputs against sign-receipt.json
"""
import argparse
import json
import struct
import subprocess
import sys
import tempfile
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
UNSIGNED = ROOT / 'build/windows-triad-r7/wifi-load-fix-1'
RELEASES = ROOT / 'build/windows-triad-r7/wifi-card-1-release'
LABEL = 'wifi-43221ae0-7785d40c'
PACKER = ROOT / 'windows-desktop/avwifi-package/package.py'
PACKER_SHA = '319ccefec170938add50b401218c445e7cb3b228990fc38b420c46c555292423'
ARCHIVE, CERT = 'Mocha-AVWiFi-15035-ARM32.zip', 'Mocha-AVWiFi-15035-LOCAL-DEV.cer'
RECEIPT = HERE / 'sign-receipt.json'
# folder in the release, in installation order: files and their hashes from ../wifi-load-fix/receipt.json
PACKAGES = {
    'sdmmc1-host': {'mochawifi.inf': '8cfb1cc9e718c0437adea93ce14218be690ff032d3ad63069b99639160f83c7f',
                    'mochawifi.sys': '43221ae07af4bce453832f9dd337f3c971a3223bc1a295e9548ea33d4d588175'},
    'sdio-f2': {'MochaSdio.inf': '6f2219d79d43ea86aa47b9b7c9708e712fcadb65e2acfd9dedee5e6bfbf433fb',
                'MochaSdio.sys': '7785d40c7efe82c2f1f8271feeae602883a239aa6a3d1848363ee7568f324c63'}}


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def need(ok, message):
    if not ok:
        raise SystemExit('FAIL: ' + message)


def packer(*args):
    need(digest(PACKER) == PACKER_SHA, 'unexpected shared packer')
    done = subprocess.run(['xvfb-run', '-a', '/usr/bin/python3', '-B', str(PACKER), *map(str, args)],
                          cwd=ROOT, capture_output=True, text=True, timeout=1800)
    need(done.returncode == 0, 'packer: ' + (done.stderr or done.stdout)[-1500:])
    return json.loads(done.stdout[done.stdout.index('{'):])


def inputs(folder):
    for package, files in PACKAGES.items():
        (folder / package).mkdir(parents=True)
        for name, want in files.items():
            data = (UNSIGNED / name).read_bytes()
            need(sha256(data).hexdigest() == want, 'unexpected input ' + name)
            (folder / package / name).write_bytes(data)
    return folder


def order():
    return [x for p in PACKAGES for x in ('--package', p)]


def optional_header(data):
    pe = struct.unpack_from('<I', data, 60)[0]
    need(data[pe:pe + 4] == b'PE\0\0' and struct.unpack_from('<H', data, pe + 24)[0] == 0x10b, 'not a PE32 file')
    return pe + 24


def only_signed(unsigned, signed):
    """Every byte is the unsigned file except checksum and certificate directory; the signature follows it."""
    o = optional_header(unsigned)
    need(optional_header(signed) == o, 'headers moved')
    check, cert = o + 64, o + 96 + 8 * 4
    where, size = struct.unpack_from('<II', signed, cert)
    need(struct.unpack_from('<II', unsigned, cert) == (0, 0), 'input was already signed')
    need(where == (len(unsigned) + 7) // 8 * 8 and where + size == len(signed) and size, 'signature is not at the end')
    a, b = bytearray(unsigned), bytearray(signed[:len(unsigned)])
    for at, n in ((check, 4), (cert, 8)):
        a[at:at + n] = b[at:at + n] = bytes(n)
    need(a == b and not any(signed[len(unsigned):where]), 'bytes outside the signature changed')
    flags = struct.unpack_from('<H', signed, o + 70)[0]
    need(not flags & 0x8000, 'the terminal server flag is back')
    return dict(bytes=len(signed), signature_bytes=size, dll_characteristics=hex(flags),
                everything_else_unchanged=True)


def describe():
    release = RELEASES / LABEL
    archive = release / ARCHIVE
    pin = (release / 'SHA256SUMS').read_text().split()[0]
    need(digest(archive) == pin, 'archive differs from SHA256SUMS')
    with tempfile.TemporaryDirectory() as temp:
        result = packer('verify', archive, '--sha256', pin, '--input', inputs(Path(temp) / 'in'), *order())
    need(result['archive_sha256'] == pin and result['release'] == LABEL and
         result['install_order'] == list(PACKAGES), 'unexpected verification result')
    with ZipFile(archive) as z:
        manifest = json.loads(z.read('RELEASE.json'))
        members = {n: sha256(z.read(n)).hexdigest() for n in sorted(z.namelist())}
        drivers = {}
        for package in manifest['packages']:
            name, = [n for n in package['input_sha256'] if n.endswith('.sys')]
            path = package['path'] + '/' + name
            need(list(package['embedded_local_sys']) == [name] and
                 package['input_sha256'] == PACKAGES[package['input_directory']], 'manifest describes other files')
            drivers[name] = dict(member=path, unsigned_sha256=package['input_sha256'][name], sha256=members[path],
                                 image_hash_before_and_after_signing=package['embedded_local_sys'][name],
                                 driver_ver=[i['driver_ver'] for i in package['inf_details'].values()][0],
                                 **only_signed((UNSIGNED / name).read_bytes(), z.read(path)))
    return dict(label='离线', release=LABEL, directory=release.relative_to(ROOT).as_posix(), archive=ARCHIVE,
                archive_sha256=pin, certificate_file=CERT, certificate_der_sha256=digest(release / CERT),
                certificate=manifest['certificate'], drivers=drivers, zip_members=members,
                shared_packer_sha256=PACKER_SHA, sign_py_sha256=digest(__file__),
                limits='Self-signed local development leaf; the private key existed only in memory during signing. '
                       'Checked on the host only. Windows accepts it only in test-signing mode. The certificate is '
                       'not to be added to any store of the card.')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--issue', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = cli.parse_args()
    if args.issue:
        need(not (RELEASES / LABEL).exists() and not RECEIPT.exists(), 'this release was already issued')
        with tempfile.TemporaryDirectory() as temp:
            packer('pack', inputs(Path(temp) / 'in'), '--release', LABEL, '--output-root', RELEASES, *order())
    text = json.dumps(describe(), indent=1, sort_keys=True, ensure_ascii=False) + '\n'
    if args.issue:
        RECEIPT.write_text(text)
        print('issued; sign-receipt.json', digest(RECEIPT))
    else:
        need(RECEIPT.read_text() == text, 'release differs from sign-receipt.json')
        print('verify OK:', digest(RECEIPT))
    for name, d in json.loads(text)['drivers'].items():
        print(f"  {name} {d['driver_ver'].split(',')[1]}: {d['bytes']} bytes, {d['sha256']}")

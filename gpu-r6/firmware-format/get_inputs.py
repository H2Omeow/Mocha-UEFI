#!/usr/bin/env python3
"""Verify four Mocha graphics firmware files and their pinned Linux source definitions. No device access."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from urllib.request import urlopen
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OEM = ROOT / 'build/windows-avwifi-15035/oem'
sys.path.insert(0, str(OEM))
from inspect_miui import PublicArchive, ROMS
from verify_provenance import verify_signature, sha1_b64

PIN = '8e2ed51f321777d3e1f21d9d72effaa9420ddd4e'
REPO = 'https://raw.githubusercontent.com/MiPadLinux/android_kernel_xiaomi_mocha/' + PIN + '/'
SUB = 'drivers/gpu/nvgpu/gk20a/'
SOURCES = ('gr_ctx_gk20a.c', 'gr_ctx_gk20a.h', 'gr_gk20a.c', 'gr_gk20a.h', 'pmu_gk20a.c', 'pmu_gk20a.h', 'gk20a.c')
PINNED_STOCK = {
    'NETB_img.bin': '1bb98c2394dd2b2c8204a9355c3d7cf7bb138010a6a4a1b0b46a8b4c72ad685c',
    'fecs.bin': '0f725c03d51aa90969b1418f851f101a6f7f74201817919fd6c1fa07281dd869',
    'gpccs.bin': '5389b264d21a4025f98c8316b51ae5cd21064c205053de16465d3506ecc02623',
    'gpmu_ucode.bin': 'a247db0929105e88f2a93c959fa2e418a1bfa313f0f1f217846e3759056fe140',
}
FILES = tuple(PINNED_STOCK)
PREFIX = 'system/etc/firmware/tegra12x/'
CACHE = ROOT / '.deps/gk20a-format-8e2ed51f'
ROM_SHA256 = 'b79d2a2a6e4a514a03d3c7d1b57a2562196e7b2a5129260d11057094079cab0b'

def require(ok, message):
    if not ok:
        raise ValueError(message)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.exists():
        require(path.read_bytes() == data, 'cache conflict: ' + str(path))
    else:
        with path.open('xb') as f:
            f.write(data)

def collect(root, fetch=False, rom=None):
    tree = json.loads((HERE.parent / 'board/references/tree.json').read_bytes())
    require(tree['sha'] == PIN and not tree['truncated'], 'wrong Git tree')
    table = {e['path']: e for e in tree['tree'] if e['type'] == 'blob'}
    sources = {}
    for name in SOURCES:
        key = SUB + name
        entry = table[key]
        path = root / 'sources' / name
        if not fetch or path.exists():
            data = path.read_bytes()
        else:
            with urlopen(REPO + key, timeout=30) as response:
                data = response.read(entry['size'] + 1)
        blob = hashlib.sha1(b'blob ' + str(len(data)).encode() + bytes(1) + data).hexdigest()
        require(len(data) == entry['size'] and blob == entry['sha'], 'Git blob mismatch: ' + key)
        if fetch:
            put(path, data)
        sources[key] = dict(git_blob=blob, sha256=digest(data), bytes=len(data))

    signed, ident = verify_signature(OEM / 'signatures-cn.zip')
    require(ident['build_properties']['ro.build.version.incremental'] == 'V9.2.4.0.KXFCNEK' and ident['matches_aosp_public_test_certificate'], 'wrong stock witness')
    def from_zip(archive):
        for name in FILES:
            member = PREFIX + name
            matches = [i for i in archive.infolist() if i.filename == member]
            require(len(matches) == 1 and 0 < matches[0].file_size <= 512 * 1024, 'unexpected ZIP entry: ' + member)
            data = archive.read(matches[0])  # validates member CRC
            require(sha1_b64(data) == signed[member] and digest(data) == PINNED_STOCK[name], 'stock ZIP member digest mismatch: ' + member)
            put(root / 'stock' / name, data)
    if rom:
        with rom.open('rb') as f:
            require(hashlib.file_digest(f, 'sha256').hexdigest() == ROM_SHA256, 'wrong full ROM digest')
            with zipfile.ZipFile(f) as archive:
                from_zip(archive)
    elif fetch and not all((root / 'stock' / name).exists() for name in FILES):
        with PublicArchive(ROMS['china']) as reader, zipfile.ZipFile(reader) as archive:
            require(reader.length == 399040856, 'wrong ROM length')
            from_zip(archive)
    records = {}
    for name in FILES:
        data = (root / 'stock' / name).read_bytes()
        member = PREFIX + name
        require(sha1_b64(data) == signed[member] and digest(data) == PINNED_STOCK[name], 'stock cache does not match manifest and pin: ' + member)
        records[member] = dict(bytes=len(data), sha256=digest(data), manifest_sha1_base64=signed[member])
    return dict(commit=PIN, sources=sources, rom=ROMS['china'], stock=records,
                signer_der_sha256=ident['embedded_signer_der_sha256'],
                witness='SignApk manifest checked; public AOSP test key, not exclusive OEM authentication. No firmware executed or redistributed.')

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--cache', type=Path, default=CACHE)
    ap.add_argument('--fetch', action='store_true', help='acquire missing verified inputs; default is fully offline')
    ap.add_argument('--rom', type=Path, help='use exact local China recovery ZIP instead of remote range reads')
    args = ap.parse_args()
    print(json.dumps(collect(args.cache, args.fetch, args.rom), indent=2))

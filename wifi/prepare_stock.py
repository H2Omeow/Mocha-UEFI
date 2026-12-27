#!/usr/bin/env python3
"""Verify the Xiaomi recovery ZIP or the two extracted members, then encode SDIO NVRAM."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import tempfile
import zipfile

OUT = Path(__file__).resolve().parents[1] / 'build/windows-avwifi-15035/wifi'
ROM_SHA = 'b79d2a2a6e4a514a03d3c7d1b57a2562196e7b2a5129260d11057094079cab0b'
FILES = {'fw_bcmdhd.bin': '0e8f4f54977e993668f1011b89d1591f26d3c817b0a0f0028e31a83ff850d574',
         'nvram.txt': '9851e35538c8f96ca5d91a0d248310f46bfbd5c786c018e749d3733cc5083335'}


def store(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    os.replace(tmp.name, path)


def pack(text, factory_mac=None):
    mac = None
    if factory_mac is not None:
        if not re.fullmatch(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}', factory_mac): raise ValueError('Invalid MAC syntax')
        mac = bytes.fromhex(factory_mac.replace(':', ''))
        if mac[0] & 1 or not any(mac) or mac.hex() == '00904c167001': raise ValueError('Expected a real per-unit unicast factory MAC')
    entries = []
    for raw in text.splitlines():
        line = raw.partition(b'#')[0].strip()
        if not line: continue
        name, equals, value = line.partition(b'=')
        if not equals or not re.fullmatch(rb'[a-zA-Z0-9_.]+', name) or any(b < 32 or b > 126 for b in value):
            raise ValueError('Invalid single-board NVRAM record')
        if name == b'macaddr' and mac is not None: value = mac.hex(':').encode('ascii')
        entries.append(name + b'=' + value)
    if sum(e.startswith(b'macaddr=') for e in entries) != 1 or b'boardtype=0x06db' not in entries or b'boardrev=0x1102' not in entries:
        raise ValueError('Unexpected Mocha calibration or MAC fields')
    body = b'\0'.join(entries) + b'\0\0'
    body += bytes((-len(body)) % 4)
    words = len(body) // 4
    if words > 65535: raise ValueError('NVRAM token overflow')
    return body + struct.pack('<HH', words, words ^ 0xffff)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--rom', type=Path, help='Full Xiaomi V9.2.4.0.KXFCNEK recovery ZIP')
    ap.add_argument('--factory-mac', help='MAC of this specific unit from its factory partition')
    ap.add_argument('--output', type=Path, default=OUT / 'stock')
    args = ap.parse_args()
    if args.rom:
        with args.rom.open('rb') as f:
            if hashlib.file_digest(f, 'sha256').hexdigest() != ROM_SHA: raise ValueError('Unexpected ROM SHA-256')
            with zipfile.ZipFile(f) as z: data = {n: z.read('system/etc/firmware/' + n) for n in FILES}
    else: data = {n: (args.output / n).read_bytes() for n in FILES}
    for n, expected in FILES.items():
        if hashlib.sha256(data[n]).hexdigest() != expected: raise ValueError(f'{n}: wrong stock SHA-256')
    version = re.search(rb'4354a1-roml/[^\x00]{1,300}?FWID: 01-[0-9a-f]+', data['fw_bcmdhd.bin'])
    if not version: raise ValueError('Missing BCM4354A1 firmware version record')
    packed = pack(data['nvram.txt'], args.factory_mac)
    if args.rom:
        for n in FILES: store(args.output / n, data[n])
    suffix = 'unit' if args.factory_mac else 'reference'
    target = args.output / ('nvram-' + suffix + '.bin')
    store(target, packed)
    meta = {'firmware_identity': version[0].decode('ascii'), 'input_sha256': FILES, 'packed_nvram_bytes': len(packed),
            'packed_nvram_sha256': hashlib.sha256(packed).hexdigest(), 'factory_mac_supplied': bool(args.factory_mac)}
    store(target.with_suffix('.json'), (json.dumps(meta, indent=2) + '\n').encode())
    print(target.name, len(packed), meta['packed_nvram_sha256'])

if __name__ == '__main__': main()

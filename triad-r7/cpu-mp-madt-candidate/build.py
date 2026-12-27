#!/usr/bin/python3
"""Build a 4-CPU MADT RAM firmware candidate; host regular files only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / 'cpu-smbios-identity'))

import importlib.util
spec = importlib.util.spec_from_file_location('mocha_passive_identity',
                                                HERE.parent/'cpu-smbios-identity'/'build.py')
identity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(identity)
fw, owner = identity.fw, identity.owner
require, sha, run = fw.require, fw.sha, fw.run

R7 = ROOT / 'build/windows-triad-r7'
MADT_MODULE = HERE.parent / 'cpu-mp-madt'
BASE = R7 / 'passive-board'
SOURCE = R7 / 'ram-passive-audio-channel-1/mocha-triad-passive-audio-channel-1.img'
OUT = R7 / 'ram-passive-cpu-madt-candidate-4'
NAME = 'mocha-triad-passive-cpu-madt-candidate-4.img'
CPU4_SOURCE = MADT_MODULE / 'passive-acpi-4cpu.c'
CPU4_SHA = 'd63b28bd8deda95d9f2634a01084962ca4d4ba388a991d0a1ade24de8940429a'
RECEIPT_SHA = '3644ec9d6fc1ba51d9d6fea44f3b254aa05b9c713aa6809873bdde49c4929787'

PINS = {
    SOURCE: '3f70ded2773031a9923041cc641bd80ff58c7744745c4a49dab2678694ef6cf1',
    SOURCE.parent/'verification.json': 'a909d61af26f6d7542b4df78ec7f02614e49580e38caa40d1783d9d5ee2574f6',
    CPU4_SOURCE: CPU4_SHA,
    MADT_MODULE/'receipt.json': RECEIPT_SHA,
    BASE/'board-touch.dtb': '319a56983e1e3a3f7d1847f199becb19c38a8e78bbfda9d8d620032c69949063',
}


def sha256hex(data):
    return hashlib.sha256(data).hexdigest()

def build(work, out):
    for path, expected in PINS.items():
        actual = sha(path)
        require(actual == expected, f'{path.name} digest {actual} != {expected}')

    # Build 4-CPU firmware
    inputs, wrappers, _ = fw.inputs_for(work, 'winpe')
    dt, _ = fw.compile_efi(work, inputs)
    require(not wrappers and len(inputs) == 392, 'wrong board profile')

    # Copy passive-acpi-4cpu.c and compile it
    shutil.copyfile(CPU4_SOURCE, work/'acpi-4cpu.c')
    obj = work/'acpi-4cpu.o'
    flags = ('-DCONFIG_MOCHA_R7=1', '-I'+str(work), '-I'+str(owner.GUARD.parent),
             '-I'+str(work/'src'/fw.EFI), '-Werror')
    fw.compile_object('common/.main.o.cmd', work/'acpi-4cpu.c', obj, flags)

    # Replace acpi.o in inputs
    for i, inp in enumerate(inputs):
        if 'acpi.o' in inp:
            inputs[i] = str(obj)
            break
    else:
        require(False, 'acpi.o not found in inputs')

    # Link firmware
    sym = fw.link(work, inputs, 'firmware', wrappers)
    raw = work/'firmware.bin'
    nm = run([fw.USR/'bin'/'arm-linux-gnueabihf-nm', '-n', '--defined-only',
              work/'firmware.elf'])

    # Verify no AP symbols
    forbidden = ['mocha_ap', 'parking_v1', 'resident_', 'mocha_late']
    for s in sym:
        require(not any(f in s for f in forbidden), f'forbidden symbol: {s}')

    # Package
    prefix, suffix = fw.package_parts(BASE/'firmware-prefix.bin', raw, sym, dt, 'winpe')

    # Build image: copy source GPT, replace firmware parts
    source_data = SOURCE.read_bytes()
    source_proof = json.loads((SOURCE.parent/'verification.json').read_bytes())
    require(sha(SOURCE) == PINS[SOURCE], 'source changed')

    disk_bytes = fw.DISK_SIZE
    src_disk_off = source_proof['layout']['disk_offset']
    image = bytearray(len(prefix) + disk_bytes + len(suffix))
    image[:len(prefix)] = prefix
    image[len(prefix):len(prefix)+disk_bytes] = source_data[src_disk_off:src_disk_off+disk_bytes]
    image[len(prefix)+disk_bytes:] = suffix
    image_bytes = bytes(image)
    (out/NAME).write_bytes(image_bytes)

    result = dict(
        format='mocha-triad-r7-cpu-madt-candidate-v1',
        schema='mocha-cpu-madt-candidate/1',
        bytes=len(image_bytes),
        sha256=sha256hex(image_bytes),
        prefix_sha256=fw.digest(prefix),
        suffix_sha256=fw.digest(suffix),
        prefix_bytes=len(prefix),
        suffix_bytes=len(suffix),
        disk_bytes=disk_bytes,
        disk_offset=len(prefix),
        dtb_sha256=sha(dt),
        nm_sha256=sha256hex(nm.encode()),
        raw_sha256=sha(raw),
        source_image=SOURCE.name,
        source_sha256=PINS[SOURCE],
        source_gpt_sha256=source_proof['gpt_sha256'],
        cpu_publisher=CPU4_SOURCE.name,
        cpu_publisher_sha256=CPU4_SHA,
        receipt_sha256=RECEIPT_SHA,
        pins={str(k.relative_to(ROOT)):v for k,v in PINS.items()},
        note='4-CPU MADT publisher; passive board; no AP startup; not field-tested'
    )
    (out/'firmware-prefix.bin').write_bytes(prefix)
    (out/'firmware-suffix.bin').write_bytes(suffix)
    (out/'firmware.nm').write_text(nm)
    with (out/'verification.json').open('w') as f:
        json.dump(result, f, indent=2)
        f.write('\n')
    sums = ''.join(f'{sha(p)}  {p.name}\n' for p in sorted(out.iterdir()))
    (out/'SHA256SUMS').write_text(sums)
    return result

def tree_hashes(root):
    return {p.name:sha(p) for p in root.iterdir() if p.is_file()}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--out-dir', type=Path, help='publish to a separate candidate directory')
    parser.add_argument('--name', help='candidate image filename')
    args = parser.parse_args()
    global OUT, NAME
    if args.out_dir is not None:
        OUT = args.out_dir if args.out_dir.is_absolute() else ROOT / args.out_dir
    if args.name is not None:
        NAME = args.name
    with tempfile.TemporaryDirectory(prefix='mocha-cpu-madt-cand-', dir='/var/tmp') as tmp:
        work = Path(tmp)
        out_dir = work/'out'
        out_dir.mkdir()
        result = build(work, out_dir)
        hashes = tree_hashes(out_dir)
        require(hashes[NAME] == result['sha256'], 'readback differs')
        if args.verify:
            require(OUT.is_dir(), 'no published result')
            require(tree_hashes(OUT) == hashes, 'published differs')
            print(f"Verified {NAME}: {result['sha256']}")
        else:
            with tempfile.TemporaryDirectory(prefix='.cand-stage-', dir=OUT.parent) as s:
                dest = Path(s)/'out'
                shutil.copytree(out_dir, dest)
                require(not os.path.lexists(OUT), 'output exists')
                dest.rename(OUT)
            print(f"Built {NAME}: {result['bytes']} bytes, {result['sha256']}")

if __name__ == '__main__':
    main()

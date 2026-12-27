#!/usr/bin/python3 -B
"""Pack the GK20A priv-ring probe RAM image on this host. Never touches a device.

Same recipe as ../gpu-power-on/pack.py, which made the December 22 field
image: the same 256 MiB RAM disk taken from the same source image, the same
CPU0-only passive ACPI publisher, the physical block write and erase stubs
returning 0. The only difference is what runs before the Windows dispatch:
observe.h and gpu-ring.c, linked by build.py (pinned below). THIS PROBE
WRITES POWER STATE AND FIVE GK20A WORDS (the stock priv ring reset) and does not return, so Windows is never started.

Before packing, the link must reproduce receipt.json byte for byte and pass
build.py's linked checks. After packing: complete read-back of the image, the
passive ACPI replay equal to the identity control's, the code and data around
the RAM disk equal to the verified link, and replay.py run on the packed bytes
with every fixture, equal to receipt.json.
--publish creates build/windows-triad-r7/ram-gpu-priv-ring-1 and replay.json
here, once; it never overwrites. --verify rebuilds in scratch and compares.
"""
import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent

PINNED = {
    HERE / 'build.py': 'a8cab719a370df58a5da061884ff49b053359b5770867f0fc91afc8a56ffdf11',
    HERE / 'replay.py': '0eeb106ee7da1a943f347d68b7f1783a60d1732ccbe2ce790a9b1588b2cbb58f',
    HERE / 'receipt.json': '90b2cb2fc4a87a79df0e006ac830410f010fb0ec233206404081904a0875a942',
    TRIAD / 'cpu-mp-field/replay.py': '1b96a9cab36fd7b91e8f6786f23130128690bdd1e3a69f4cf99865b1df402891',
}
for _path, _digest in PINNED.items():
    if hashlib.sha256(_path.read_bytes()).hexdigest() != _digest:
        raise SystemExit(f'FAIL: pinned file changed: {_path}')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gb = load('mocha_gpu_ring_build', HERE / 'build.py')
mpr = load('mocha_cpu_mp_field_replay', TRIAD / 'cpu-mp-field/replay.py')
mp, fw, replay = gb.mp, gb.fw, gb.replay
require, sha, run, pfx = gb.require, gb.sha, gb.run, gb.pfx

OUT = mp.R7 / 'ram-gpu-priv-ring-1'
NAME = 'mocha-triad-gpu-priv-ring-1.img'
REPLAY = HERE / 'replay.json'


def build(work, out):
    receipt = json.loads((HERE / 'receipt.json').read_text())
    pins = {**mp.PINS, **{p: gb.owner.PINS[p] for p in (mp.BASE / 'passive-acpi.c', mp.BASE / 'board-touch.dtb',
                                                        mp.BASE / 'dsdt-1cpu.aml', gb.owner.GUARD)}}
    for path, expected in pins.items():
        mp.pin(path, expected)
    media, reference = mp.read_json(mp.RECEIPT), mp.read_json(mp.CONTROL / 'verification.json')
    require(media['sha256'] == mp.PINS[mp.SOURCE] and media['gpt_sha256'] == mp.GPT_HASH
            and reference['raw_sha256'] == mp.RAW_HASH
            and reference['map_sha256'] == mp.PINS[mp.CONTROL / 'firmware.nm'], 'input receipts disagree')
    sources = {str(p.relative_to(ROOT)): sha(p) for p in (gb.FACTS, gb.OBSERVER)}
    require(all(receipt['sources'][k] == v for k, v in sources.items()), 'sources differ from receipt.json')
    texts = {'gpu-ring.c': gb.FACTS.read_text(), 'observe.h': gb.OBSERVER.read_text()}

    inputs, wrappers, dt, control = mp.prepare_control(work)
    staged, objects, sym, nm = gb.link(work, inputs, wrappers, texts, 'firmware')
    raw = work / 'firmware.bin'
    link = receipt['link']
    require(sha(raw) == link['raw_sha256'] and hashlib.sha256(nm.encode()).hexdigest() == link['map_sha256']
            and objects['facts_object_sha256'] == link['facts_object_sha256']
            and objects['launcher_object_sha256'] == link['launcher_object_sha256']
            and len(staged) == link['inputs'], 'link does not reproduce receipt.json')
    chain, callees, reader_ops, literals = gb.linked_checks(work, sym, 'firmware')
    require({int(x, 16) for x in literals} <= gb.LITERALS | {sym['mgp_word_at']}, 'literal outside the designed set')
    literals = [x for x in literals if int(x, 16) != sym['mgp_word_at']] + ['&mgp_word_at']   # as build.py records it
    require(chain == receipt['linked_calls'] and callees == receipt['probe_callees']
            and reader_ops == receipt['soc_opcodes'] and literals == receipt['soc_literals'],
            'linked checks differ from receipt.json')
    (out / 'firmware.nm').write_text(nm)

    parts = fw.package_parts(mp.BASE / 'firmware-prefix.bin', raw, sym, dt, 'winpe')
    image_hash, layout = mp.read_back(out / NAME, control, parts, sym, dt)

    fields = work / 'field-acpi'
    fields.mkdir()
    (fields / 'firmware-prefix.bin').write_bytes(parts[0])
    (fields / 'firmware-suffix.bin').write_bytes(parts[1])
    shutil.copyfile(out / 'firmware.nm', fields / 'firmware.nm')
    for f in ('resident.nm', 'resident.bin'):
        fixture = mp.R7 / 'cpu-handoff' / f
        mp.pin(fixture, mp.identity.PINS[fixture])
        shutil.copyfile(fixture, fields / f)
    acpi = mp.identity.check_profile(fields, mp.BASE)
    require(acpi == reference['acpi'], 'passive ACPI replay differs from identity control')

    packed = mpr.Packed(out / NAME, out / 'firmware.nm')
    data = raw.read_bytes()
    start, lo, hi, end = packed.base, packed.lo, packed.hi, packed.end
    require(packed.digest == image_hash and packed.gpt_hash == mp.GPT_HASH
            and bytes(packed.head) == data[:lo - start] and bytes(packed.tail) == data[hi - start:end - start],
            'packed code and data differ from the verified link')
    head = work / 'packed-head.bin'
    head.write_bytes(bytes(packed.head))
    cases = replay.replay_all(head, nm)
    require(cases == receipt['replay'], 'replay of the packed bytes differs from receipt.json')

    names = ('_start', '_end', 'diagnostic_media', 'diagnostic_media_end', '__wrap_main_loop',
             'mocha_gpu_ring_probe', *gb.SOC, 'puts', 'printf', 'video_sync_all', 'udelay',
             'i2c_get_chip_for_busnum', 'dm_i2c_reg_read', 'dm_i2c_reg_write', 'do_bootefi_exec',
             'winprobe_install_acpi')
    result = dict(format='mocha-gpu-priv-ring-image-1',
                  scope='Host linker, complete artifact readback and synthetic ACPI checks only.',
                  physical_boot=False, physical_values=None,
                  image=NAME, bytes=layout['image_bytes'], sha256=image_hash, layout=layout,
                  gpt_sha256=mp.GPT_HASH, source_image=mp.SOURCE.name, source_image_sha256=mp.PINS[mp.SOURCE],
                  source_receipt_sha256=mp.PINS[mp.RECEIPT], identical_entire_gpt=True,
                  inherited_wim_sha256=media['wim_sha256'], inherited_boot_chain=media['boot_chain'],
                  reference_raw_sha256=mp.RAW_HASH, reference_map_sha256=mp.PINS[mp.CONTROL / 'firmware.nm'],
                  raw_sha256=sha(raw), map_sha256=sha(out / 'firmware.nm'), control_link_inputs=len(inputs),
                  link_inputs=len(staged), passive_publisher_sha256=mp.PUB_HASH, objects=objects,
                  added_link_inputs=['gpu-ring.o'], replaced_link_inputs=['diagnostic.o'],
                  link_receipt=str((HERE / 'receipt.json').relative_to(ROOT)),
                  link_receipt_sha256=PINNED[HERE / 'receipt.json'],
                  source_sha256={str(p.relative_to(ROOT)): sha(p) for p in
                                 (Path(__file__).resolve(), *PINNED, gb.FACTS, gb.OBSERVER, mp.LAUNCH)},
                  symbols={k: hex(sym[k]) for k in names}, linked_calls=chain,
                  passive_acpi_control_replay=acpi, physical_block_write_erase_return_zero=True,
                  ap_launch_linked=False, mp_query_linked=False, gpu_aperture_read='BOOT_0 once, then 19 fixed GK20A registers (up to 41 loads) if BOOT_0 selects GK20A',
                  gpu_aperture_write='five fixed stores (gpc2clk_out, mc_enable twice, ringmaster command, sys decode config), only after the gate in observe.h',
                  register_or_pmic_write='five SoC registers and PMIC 0x28, fixed values; see triad-r7/gpu-priv-ring/README.md',
                  starts_windows=False, signed_boot_manager_replaced=False)
    (out / 'verification.json').write_text(json.dumps(result, indent=2) + '\n')
    (out / 'SHA256SUMS').write_text(''.join(f'{sha(p)}  {p.name}\n' for p in sorted(out.iterdir())))
    replayed = dict(format='mocha-gpu-priv-ring-packed-replay-1',
                    scope='Unicorn replay of the probe taken from the packed image bytes, against replay.py\'s own board model; synthetic values.',
                    image=dict(path=str((OUT / NAME).relative_to(ROOT)), bytes=layout['image_bytes'],
                               sha256=image_hash),
                    map_sha256=sha(out / 'firmware.nm'), verification_sha256=sha(out / 'verification.json'),
                    head_bytes=lo - start, cases=cases, equal_to_link_receipt=True)
    return result, json.dumps(replayed, indent=2) + '\n'


def tree_hashes(folder):
    return {p.name: sha(mp.regular(p)) for p in folder.iterdir()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--publish', action='store_true', help='create the host-only bundle once; never overwrite')
    mode.add_argument('--verify', action='store_true', help='rebuild in scratch and compare every published byte')
    args = ap.parse_args()
    if args.publish:
        require(not os.path.lexists(OUT) and not os.path.lexists(REPLAY), 'already published; use --verify')
    else:
        require(OUT.is_dir() and not OUT.is_symlink() and REPLAY.is_file(), 'no safe published result to verify')
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-ring-pack-', dir='/var/tmp') as tmp, \
            contextlib.redirect_stdout(sys.stderr):           # the firmware helpers print progress
        work = Path(tmp)
        out = work / 'out'
        out.mkdir()
        result, replayed = build(work, out)
        hashes = tree_hashes(out)
        require(hashes[NAME] == result['sha256'], 'readback image hash differs')
        if args.verify:
            require(tree_hashes(OUT) == hashes, 'published results differ from clean build')
            require(REPLAY.read_text() == replayed, 'replay.json differs')
        else:
            with tempfile.TemporaryDirectory(prefix='.gpu-ring-', dir=OUT.parent) as stage:
                dest = Path(stage) / 'out'
                shutil.copytree(out, dest)
                require(not os.path.lexists(OUT) and tree_hashes(dest) == hashes, 'output exists or copy differs')
                dest.rename(OUT)
            with REPLAY.open('x') as f:
                f.write(replayed)
    print(f"PASS {NAME}: {result['bytes']} bytes, SHA-256 {result['sha256']}; entire source GPT identical; "
          f"{len(json.loads(replayed)['cases'])} replay cases from the packed bytes.")


if __name__ == '__main__':
    main()

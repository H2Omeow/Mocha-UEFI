#!/usr/bin/python3 -B
"""Pack the GK20A FIFO probe RAM image on this host. Never touches a device.

Same recipe as ../gpu-clock-init/pack.py, which made the image that ran on
2026-12-23: the same 256 MiB RAM disk taken from the same source image, the
same CPU0-only passive ACPI publisher, the physical block write and erase stubs
returning 0. The only difference is what runs before the Windows dispatch:
observe.h and gpu-fifo.c, linked by build.py (pinned below). THIS PROBE WRITES
POWER STATE, THE STOCK PRIV RING RESET, THE STOCK FIRST GPU CLOCK SETTING AND
THE STOCK FIFO RESET AND ENABLE and does not return, so Windows is never started.

Before packing, every source must be the one in receipt.json, and the link must
reproduce receipt.json byte for byte and pass build.py's linked checks. After
packing: complete read-back of the image, the passive ACPI replay equal to the
identity control's, the code and data around the RAM disk equal to the verified
link, and on the packed bytes everything build.py runs on the linked ones: every
fixture, the comparison with the stock C code, the sweep and the coverage check,
all equal to receipt.json. The mutations are not repeated.
--publish creates build/windows-triad-r7/ram-gpu-fifo-enable-1 and replay.json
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
    HERE / 'build.py': '7861540b261675057d7436781092c177bd867b8d60f118a588872d8fe612d683',
    HERE / 'replay.py': 'aef09a7a066d594853285c98006d0e00b37ffa55d06db92dd8bb09791aff3758',
    HERE / 'stock_sequence.py': '4ac2aa7c274fcbd19af2195c691972f02d1cd76af0f9a611c8f22e7bf14ec91a',
    HERE / 'stock-sequence.json': '9f683f372a3da957868a65795f8a8996bf7b71048c3c3fafa58fbf8d214f74dc',
    HERE / 'receipt.json': 'eafb9a789879d76bb53e890ac7d3cc92bbe5d60b7cfc1021be4a3e98b15b037c',
    TRIAD / 'cpu-mp-field/replay.py': '1b96a9cab36fd7b91e8f6786f23130128690bdd1e3a69f4cf99865b1df402891',
}
for _path, _digest in PINNED.items():
    if hashlib.sha256(_path.read_bytes()).hexdigest() != _digest:
        raise SystemExit(f'FAIL: pinned file changed: {_path}')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = sys.modules[name] = importlib.util.module_from_spec(spec)       # the replay processes find it by name
    spec.loader.exec_module(mod)
    return mod


gb = load('mocha_gpu_fifo_build', HERE / 'build.py')
mpr = load('mocha_cpu_mp_field_replay', TRIAD / 'cpu-mp-field/replay.py')
mp, fw = gb.mp, gb.fw
require, sha, run, pfx = gb.require, gb.sha, gb.run, gb.pfx

OUT = mp.R7 / 'ram-gpu-fifo-enable-1'
NAME = 'mocha-triad-gpu-fifo-enable-1.img'
REPLAY = HERE / 'replay.json'


def build(work, out, jobs):
    receipt = json.loads((HERE / 'receipt.json').read_text())
    pins = {**mp.PINS, **{p: gb.owner.PINS[p] for p in (mp.BASE / 'passive-acpi.c', mp.BASE / 'board-touch.dtb',
                                                        mp.BASE / 'dsdt-1cpu.aml', gb.owner.GUARD)}}
    for path, expected in pins.items():
        mp.pin(path, expected)
    media, reference = mp.read_json(mp.RECEIPT), mp.read_json(mp.CONTROL / 'verification.json')
    require(media['sha256'] == mp.PINS[mp.SOURCE] and media['gpt_sha256'] == mp.GPT_HASH
            and reference['raw_sha256'] == mp.RAW_HASH
            and reference['map_sha256'] == mp.PINS[mp.CONTROL / 'firmware.nm'], 'input receipts disagree')
    changed = [k for k, v in receipt['sources'].items() if sha(mp.regular(ROOT / k)) != v]
    require(len(receipt['sources']) == 26 and not changed, f'sources differ from receipt.json: {changed}')
    require(len(receipt['mutations']) == 319 and len(receipt['controls']) == 11, 'receipt.json is not that of a full run')
    texts = {gb.C: gb.SOC_SIDE.read_text(), gb.H: gb.OBSERVER.read_text()}

    inputs, wrappers, dt, control = mp.prepare_control(work)
    staged, objects, sym, nm = gb.link(work, inputs, wrappers, texts, 'firmware')
    raw = work / 'firmware.bin'
    link = receipt['link']
    require(sha(raw) == link['raw_sha256'] and hashlib.sha256(nm.encode()).hexdigest() == link['map_sha256']
            and all(link[k] == v for k, v in objects.items())
            and len(staged) == link['inputs'], 'link does not reproduce receipt.json')
    chain, callees, soc_ops, literals = gb.linked_checks(work, sym, 'firmware')
    require(chain == receipt['linked_calls'] and callees == receipt['probe_callees']
            and soc_ops == receipt['soc_opcodes'] and literals == receipt['soc_literals'],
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
    again = work / 'packed'
    again.mkdir()
    (again / 'firmware.bin').write_bytes(bytes(packed.head))
    (again / 'firmware.elf').symlink_to(work / 'firmware.elf')       # only the instruction addresses for the coverage check
    cases, calls, executed, checks = gb.replays(again, sym, nm, jobs)
    require(cases == receipt['replay'] and calls == receipt['sweep_calls'] and executed == receipt['instructions_all_executed']
            and all(receipt[k] == v for k, v in checks.items()), 'replay of the packed bytes differs from receipt.json')

    names = ('_start', '_end', 'diagnostic_media', 'diagnostic_media_end', '__wrap_main_loop',
             'mocha_gpu_fifo_probe', *gb.SOC, 'puts', 'printf', 'video_sync_all', 'udelay', 'timer_get_us',
             'i2c_get_chip_for_busnum', 'dm_i2c_reg_read', 'dm_i2c_reg_write', 'do_bootefi_exec',
             'winprobe_install_acpi')
    result = dict(format='mocha-gpu-fifo-enable-image-1',
                  scope='Host linker, complete artifact readback and synthetic ACPI checks only.',
                  physical_boot=False, physical_values=None,
                  image=NAME, bytes=layout['image_bytes'], sha256=image_hash, layout=layout,
                  gpt_sha256=mp.GPT_HASH, source_image=mp.SOURCE.name, source_image_sha256=mp.PINS[mp.SOURCE],
                  source_receipt_sha256=mp.PINS[mp.RECEIPT], identical_entire_gpt=True,
                  inherited_wim_sha256=media['wim_sha256'], inherited_boot_chain=media['boot_chain'],
                  reference_raw_sha256=mp.RAW_HASH, reference_map_sha256=mp.PINS[mp.CONTROL / 'firmware.nm'],
                  raw_sha256=sha(raw), map_sha256=sha(out / 'firmware.nm'), control_link_inputs=len(inputs),
                  link_inputs=len(staged), passive_publisher_sha256=mp.PUB_HASH, objects=objects,
                  added_link_inputs=['gpu-fifo.o'], replaced_link_inputs=['diagnostic.o'],
                  link_receipt=str((HERE / 'receipt.json').relative_to(ROOT)),
                  link_receipt_sha256=PINNED[HERE / 'receipt.json'],
                  source_sha256={str(p.relative_to(ROOT)): sha(p) for p in
                                 (Path(__file__).resolve(), *PINNED, gb.SOC_SIDE, gb.OBSERVER, mp.LAUNCH)},
                  symbols={k: hex(sym[k]) for k in names}, linked_calls=chain,
                  passive_acpi_control_replay=acpi, physical_block_write_erase_return_zero=True,
                  ap_launch_linked=False, mp_query_linked=False, gpu_aperture_read='BOOT_0 once, then the fixed registers of the table in gpu-fifo.c if BOOT_0 selects GK20A',
                  gpu_aperture_write='fixed stores in one fixed order: 37 in full (priv ring reset 5, clock setting 8, clock counter 2, '
                                     'access timeout and FIFO enable 17, FIFO shutdown 3, PLL off 2); 23 to 36 when a FIFO register reads '
                                     'as an error; 20 when the first look refuses; no FIFO store at all, and 17, 14, 13, 5 or 0 others, '
                                     'when an earlier gate refuses',
                  register_or_pmic_write='five SoC registers and PMIC 0x28, fixed values; see triad-r7/gpu-fifo-enable/README.md',
                  starts_windows=False, signed_boot_manager_replaced=False)
    (out / 'verification.json').write_text(json.dumps(result, indent=2) + '\n')
    (out / 'SHA256SUMS').write_text(''.join(f'{sha(p)}  {p.name}\n' for p in sorted(out.iterdir())))
    replayed = dict(format='mocha-gpu-fifo-enable-packed-replay-1',
                    scope='Unicorn replay of the probe taken from the packed image bytes, against replay.py\'s own board model and against the '
                          'stock C code; synthetic values.',
                    image=dict(path=str((OUT / NAME).relative_to(ROOT)), bytes=layout['image_bytes'],
                               sha256=image_hash),
                    map_sha256=sha(out / 'firmware.nm'), verification_sha256=sha(out / 'verification.json'),
                    head_bytes=lo - start, cases=cases, sweep_calls=calls, instructions_all_executed=executed, **checks,
                    equal_to_link_receipt=True)
    return result, json.dumps(replayed, indent=2) + '\n'


def tree_hashes(folder):
    return {p.name: sha(mp.regular(p)) for p in folder.iterdir()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--publish', action='store_true', help='create the host-only bundle once; never overwrite')
    mode.add_argument('--verify', action='store_true', help='rebuild in scratch and compare every published byte')
    ap.add_argument('--scratch', default='/var/tmp', help='where the temporary files go (about 2 GB); see build.py')
    ap.add_argument('--jobs', type=int, default=8, help='replays at the same time')
    args = ap.parse_args()
    if args.publish:
        require(not os.path.lexists(OUT) and not os.path.lexists(REPLAY), 'already published; use --verify')
    else:
        require(OUT.is_dir() and not OUT.is_symlink() and REPLAY.is_file(), 'no safe published result to verify')
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-fifo-pack-', dir=args.scratch) as tmp, \
            contextlib.redirect_stdout(sys.stderr):           # the firmware helpers print progress
        work = Path(tmp)
        out = work / 'out'
        out.mkdir()
        result, replayed = build(work, out, args.jobs)
        hashes = tree_hashes(out)
        require(hashes[NAME] == result['sha256'], 'readback image hash differs')
        if args.verify:
            require(tree_hashes(OUT) == hashes, 'published results differ from clean build')
            require(REPLAY.read_text() == replayed, 'replay.json differs')
        else:
            with tempfile.TemporaryDirectory(prefix='.gpu-fifo-', dir=OUT.parent) as stage:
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

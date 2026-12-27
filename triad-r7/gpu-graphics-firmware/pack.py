#!/usr/bin/python3 -B
"""Pack the GK20A graphics firmware probe RAM image on this host. Never touches a device.

THE IMAGE HOLDS NVIDIA'S FIRMWARE for the graphics unit, as it is in the stock file
of this tablet. It is for this tablet only and must not leave this computer.

Same recipe as ../gpu-copy-engine/pack.py, which made the image that ran on
2026-12-24: the same 256 MiB RAM disk taken from the same source image, the
same CPU0-only passive ACPI publisher, the physical block write and erase stubs
returning 0. The only difference is what runs before the Windows dispatch:
observe.h and gpu-graphics.c with that firmware, linked by build.py (pinned below).
THIS PROBE WRITES POWER STATE, THE STOCK PRIV RING RESET, THE STOCK FIRST GPU CLOCK
SETTING, THE STOCK FIFO RESET AND ENABLE AND THE STOCK SETUP OF THE WAY TO THE MEMORY,
FILLS 1 MB OF RAM, SWITCHES THE GRAPHICS UNIT ON, STORES THE FIRMWARE INTO THE MEMORIES
OF ITS TWO PROCESSORS, STARTS THEM AND ASKS THEM THREE QUESTIONS. It does not return,
so Windows is never started.

Before packing, every source must be the one in receipt.json, and the link must
reproduce receipt.json byte for byte and pass build.py's linked checks. After
packing: complete read-back of the image, the passive ACPI replay equal to the
identity control's, the code and data around the RAM disk equal to the verified
link, and on the packed bytes
  - the firmware is there once, as it was cut out of the stock file;
  - everything build.py runs on the linked ones: every fixture, the comparison
    with the stock C code, the cache setting, the sweep and the coverage check,
    all equal to receipt.json. The mutations are not repeated;
  - ram_set_aside(): the firmware of this image puts nothing of its own where the
    probe fills RAM, and its allocator gives that RAM to nobody.
Three more checks of replay.py use its board model alone and not the image: the
decoder, the waits left out one by one and the single wrong bits. They run again
beside the others and are equal to receipt.json as well. No word of NVIDIA's
firmware may stand in verification.json or replay.json.
--publish creates build/windows-triad-r7/ram-gpu-graphics-firmware-1 and replay.json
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
import struct
import sys
import tempfile

import unicorn as uc
from unicorn import arm_const as arm

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent

PINNED = {
    HERE / 'build.py': 'e5ce62c23a295ddf854d2580611970dbcd801a88fa98fd02fe95e9a7ef20dabf',
    HERE / 'replay.py': '7a004bb7755987907e482eedc468859050d07496a1eb4562a675fd94a35081fd',
    HERE / 'stock_sequence.py': '8f0c3513b5dbdbe59c7b232fd4274bb1f5992ca93ded9933cd8fd62f8584561f',
    HERE / 'stock-sequence.json': '21c2ef2b897db7f8fa31e6edaed058986a0078505f579e2f6f0644ea69cb5a5b',
    HERE / 'receipt.json': '5e3c00c5d9aa35dc901c94cbf6e17faba126556f44c2b6fdd6bf8c191527cf1e',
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


gb = load('mocha_gpu_graphics_build', HERE / 'build.py')
mpr = load('mocha_cpu_mp_field_replay', TRIAD / 'cpu-mp-field/replay.py')
mp, fw = gb.mp, gb.fw
require, sha = gb.require, gb.sha

OUT = mp.R7 / 'ram-gpu-graphics-firmware-1'
NAME = 'mocha-triad-gpu-graphics-firmware-1.img'
REPLAY = HERE / 'replay.json'
BLOCK, BLOCK_END = gb.replay.BLOCK, gb.replay.BLOCK + gb.replay.BLOCK_SIZE
RAM, RAM_END, HIDDEN = 1 << 31, 1 << 32, 225 << 20            # this tablet's RAM; what CONFIG_TEGRA_PRAM_SIZE takes off its top


def ram_set_aside(packed):
    """What the firmware of these bytes does with the RAM that the probe fills. Runs two pieces of its code in Unicorn: board_init_f from
    its question for "pram" up to the first thing it places, since everything it places goes below what it has taken off by then; and
    lmb_init, which tells the allocator (the EFI loader gets its memory there too) what is taken."""
    r, sp, lr, pc = [getattr(arm, 'UC_ARM_REG_R%d' % i) for i in range(10)], arm.UC_ARM_REG_SP, arm.UC_ARM_REG_LR, arm.UC_ARM_REG_PC
    gd, bd, stack, stop = 0x10000000, 0x10001000, 0x10008000, 0x10009000
    require(not [n for n in packed.symbols if 'memtop' in n] and b'pram=' not in bytes(packed.head) + bytes(packed.tail),
            'something can give the hidden RAM back')

    def go(first, last, words, stubs):
        """Runs [first, last) with these words of the global data and the board data; each stub gives its answer to three arguments."""
        m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
        bss = packed.sym('__bss_start') & -4096
        for start, size in ((packed.base, len(packed.head)), (bss, (packed.sym('__bss_end') + 4095 & -4096) - bss), (gd, 0xa000)):
            m.mem_map(start, size)
        m.mem_write(packed.base, bytes(packed.head))
        for name, answer in stubs.items():
            def stub(m, *_, answer=answer):
                m.reg_write(r[0], answer(m, *(m.reg_read(x) for x in r[:3])))
                m.reg_write(pc, m.reg_read(lr))
            m.hook_add(uc.UC_HOOK_CODE, stub, begin=packed.sym(name), end=packed.sym(name))
        for at, word in words.items():
            m.mem_write(at, struct.pack('<I', word))
        for reg, value in ((r[9], gd), (sp, stack), (lr, stop)):
            m.reg_write(reg, value)
        m.emu_start(first, last, count=1000)
        require(m.reg_read(pc) == last, 'the firmware went another way')
        return {4 * n: w for n, w in enumerate(struct.unpack('<64I', m.mem_read(gd, 256))) if w}

    asked, taken = [], []
    calls = list(packed.calls('board_init_f'))
    place = packed.one_call('board_init_f', 'arch_reserve_mmu')
    question = max(at for at, to in calls if to == packed.sym('env_get_ulong') and at < place)
    changed = go(question - 12, place, {}, dict(env_get_ulong=lambda m, name, radix, default: (
        asked.append((bytes(m.mem_read(name, 5)), radix, default)), default)[1]))
    # global data: 0x20 pram_size, 0x34 relocaddr. It held 0, which is the end of RAM at 4 GB in 32 bits.
    require(asked == [(b'pram\0', 10, HIDDEN >> 10)] and changed == {0x20: HIDDEN, 0x34: RAM_END - HIDDEN}, 'the hidden RAM differs')

    low = RAM_END - HIDDEN - (64 << 20)                      # a stack below all that the firmware has placed; the exact place is not known
    go(packed.sym('lmb_init'), stop,
       {gd: bd, gd + 0x24: 0x801, gd + 0x3c: low, gd + 0x4c: 0x1000, bd + 0x34: RAM, bd + 0x38: RAM_END - RAM},
       dict(alist_init=lambda *_: 1, lmb_add=lambda *_: 0, lmb_reserve=lambda m, *what: (taken.append(what), 0)[1]))
    below = low - (16 << 20)                                 # CONFIG_STACK_SIZE
    require(taken == [(below, RAM_END - below, 4), (packed.base, 0x1000, 4)], 'the allocator is told something else')
    require(RAM_END - HIDDEN <= BLOCK < BLOCK_END <= RAM_END and packed.end < below, 'the block is not in the hidden RAM')
    return dict(block=[f'{BLOCK:08x}', f'{BLOCK_END - 1:08x}'], firmware_starts_placing_below=f'{RAM_END - HIDDEN:08x}',
                allocator_keeps_all_from_the_stack_to=f'{RAM_END - 1:08x}', release_linked=False)


def stores(cases):
    """How many stores to the GK20A, and how many of them put a word of the firmware or a zero behind it into a processor, for every place
    where the probe can end."""
    ends = {}
    for c in cases:
        ends.setdefault(c['stage'] + c['phase'], []).append(c)
    span = lambda found: ' or '.join(map(str, found)) if len(found) < 3 else f'{found[0]} to {found[-1]}'
    # The first case is the run in which everything goes well. Phase 14: the list; 15: the firmware; 16 and later: both processors started.
    require((cases[0]['phase'], cases[0]['result'], cases[0]['gpu_stores'], cases[0]['firmware_words']) == (18, 'pass', 7238, 6880)
            and max(c['gpu_stores'] for c in ends[26]) == 7303
            and all((c['started'] == 1) == (end > 23) and c['started'] < 2 and (end > 22 or not c['firmware_words'])
                    and (end > 21 or not c['list_stores']) and (c['window_stores'] == 2 if end > 20 else end == 20 or not c['window_stores'])
                    for end, found in ends.items() for c in found), 'stores')
    return {('phase %d' % (end - 8) if end > 7 else '%d of 8 power-on steps' % end):
            '%s, of them to the data ports %s' % tuple(span(sorted({c[k] for c in ends[end]})) for k in ('gpu_stores', 'firmware_words'))
            for end in sorted(ends)}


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
    require(len(receipt['sources']) == 142 and not changed, f'sources differ from receipt.json: {changed}')
    require(len(receipt['mutations']) == 1277 and len(receipt['controls']) == 36, 'receipt.json is not that of a full run')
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
    at, netb = packed.sym(gb.replay.FIRMWARE_SYMBOL) - start, gb.replay.NETB
    require(hashlib.sha256(netb).hexdigest() == receipt['firmware']['words_sha256'] and bytes(packed.head[at:at + len(netb)]) == netb
            and (bytes(packed.head) + bytes(packed.tail)).count(netb[:256]) == 1, 'the firmware is not in the image once, as it is')
    aside = ram_set_aside(packed)
    again = work / 'packed'
    again.mkdir()
    (again / 'firmware.bin').write_bytes(bytes(packed.head))
    (again / 'firmware.elf').symlink_to(work / 'firmware.elf')       # only the instruction addresses for the coverage check
    cases, traces, _, calls, executed, checks = gb.replays(again, sym, nm, jobs)
    enough = gb.few({n: t[0].keys() for n, t in traces.items()})
    replayed = json.loads(json.dumps(dict(
        cases=cases, sweep_calls=calls, instructions_all_executed=executed,
        executed_by_scenarios=dict(all_of_them=len(cases), a_few_that_execute_as_much=len(enough)), **checks)))
    different = [k for k, v in replayed.items() if receipt['replay' if k == 'cases' else k] != v]
    require(not different, f'replay of the packed bytes differs from receipt.json: {different}')

    names = ('_start', '_end', 'diagnostic_media', 'diagnostic_media_end', '__wrap_main_loop', gb.replay.PROBE,
             *gb.SOC, *gb.replay.STUBS, 'do_bootefi_exec', 'winprobe_install_acpi')
    result = dict(format='mocha-gpu-graphics-firmware-image-1',
                  scope='Host linker, complete artifact readback and synthetic ACPI checks only.',
                  physical_boot=False, physical_values=None,
                  image=NAME, bytes=layout['image_bytes'], sha256=image_hash, layout=layout,
                  gpt_sha256=mp.GPT_HASH, source_image=mp.SOURCE.name, source_image_sha256=mp.PINS[mp.SOURCE],
                  source_receipt_sha256=mp.PINS[mp.RECEIPT], identical_entire_gpt=True,
                  inherited_wim_sha256=media['wim_sha256'], inherited_boot_chain=media['boot_chain'],
                  reference_raw_sha256=mp.RAW_HASH, reference_map_sha256=mp.PINS[mp.CONTROL / 'firmware.nm'],
                  raw_sha256=sha(raw), map_sha256=sha(out / 'firmware.nm'), control_link_inputs=len(inputs),
                  link_inputs=len(staged), passive_publisher_sha256=mp.PUB_HASH, objects=objects,
                  added_link_inputs=['gpu-graphics.o'], replaced_link_inputs=['diagnostic.o'],
                  link_receipt=str((HERE / 'receipt.json').relative_to(ROOT)),
                  link_receipt_sha256=PINNED[HERE / 'receipt.json'],
                  source_sha256={str(p.relative_to(ROOT)): sha(p) for p in
                                 (Path(__file__).resolve(), *PINNED, gb.SOC_SIDE, gb.OBSERVER, mp.LAUNCH)},
                  symbols={k: hex(sym[k]) for k in names}, linked_calls=chain,
                  passive_acpi_control_replay=acpi, physical_block_write_erase_return_zero=True,
                  ap_launch_linked=False, mp_query_linked=False,
                  nvidia_firmware=dict(receipt['firmware'], offset_in_code=at, note='as it is in the stock file of this tablet; an image '
                                       'with it is for this tablet only and must not leave this computer'),
                  gpu_aperture_read='BOOT_0 once; if it selects GK20A, the fixed registers of the table in gpu-graphics.c, after the gates '
                                    'one word of the second window, and the data ports of both processors to read the firmware back',
                  gpu_aperture_write='stores in one fixed order: 7173 to 7303 in full, by the sizes of the program memories; 7238 in the first '
                                     'case (priv ring reset 5, clock setting 8, clock counter 2, access timeout and FIFO enable 17, way to '
                                     'the memory 9, window test 2 through the window and 1 flush, listening to the window 1, graphics unit '
                                     'on 3, made ready 7, list of the firmware file 170, ports opened 4, block numbers 93, firmware and the '
                                     'zeros behind it 6880, ports opened to read back 4, mailbox 1, both processors started 4, watchdog 3, '
                                     'three questions 9, graphics unit off 9, L2 write-back 1, FIFO shutdown 3, PLL off 2). A part of GPCCS '
                                     'that is not right is read once more: 1 or 2 more. Without an answer 13 more to the debug port',
                  gpu_stores_by_end=stores(cases),
                  cpu_ram_write='1 MB at f4000000 before the GPU has power, then at most twice the first word of the USERD page (B2)',
                  gpu_ram_write='by design only the word of the window test, which the CPU stores through the window, twice. No address of '
                                'memory is given to the graphics unit. From "start" on FECS runs on its own and can change any register of '
                                'the GPU; no hardware limits what it does, and that was not verified',
                  ram_block=aside,
                  register_or_pmic_write='five SoC registers and PMIC 0x28, fixed values; see triad-r7/gpu-graphics-firmware/README.md',
                  starts_windows=False, signed_boot_manager_replaced=False)
    text = json.dumps(result, indent=2) + '\n'
    # suffix_bytes, a size, is by chance also a number in the firmware file; the image of ../gpu-copy-engine, without firmware, has the same size
    rest = dict(result, layout={k: v for k, v in layout.items() if k != 'suffix_bytes'})
    require(not gb.replay.tells(json.dumps(rest)), 'words of the firmware in verification.json')
    (out / 'verification.json').write_text(text)
    (out / 'SHA256SUMS').write_text(''.join(f'{sha(p)}  {p.name}\n' for p in sorted(out.iterdir())))
    record = dict(format='mocha-gpu-graphics-firmware-packed-replay-1',
                  scope='Unicorn replay of the probe taken from the packed image bytes, against replay.py\'s own board model and against the '
                        'stock C code; synthetic values. "transcription", "single_waits_missed" and "single_wrong_bits" come from the '
                        'model alone and say nothing about the image.',
                  image=dict(path=str((OUT / NAME).relative_to(ROOT)), bytes=layout['image_bytes'], sha256=image_hash),
                  map_sha256=sha(out / 'firmware.nm'), verification_sha256=sha(out / 'verification.json'),
                  head_bytes=lo - start, **replayed, equal_to_link_receipt=True)
    text = json.dumps(record, indent=2) + '\n'
    require(not gb.replay.tells(text), 'words of the firmware in replay.json')
    return result, text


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
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-graphics-pack-', dir=args.scratch) as tmp, \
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
            with tempfile.TemporaryDirectory(prefix='.gpu-graphics-', dir=OUT.parent) as stage:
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

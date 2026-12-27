#!/usr/bin/python3 -B
"""../boot-merge/check_android.py on the firmware of this directory: from its first instruction to the first instruction of
the tablet's own, unpacked Android kernel, against the start as it is today. That script is loaded unchanged.

Added: with the tablet's own device tree, where a start goes that finds a note from Windows (merge.h). A shutdown and a
restart go on to the menu code, also when a charger is plugged in, and do not look for the charger word; with volume up
held they go to Android.

Reads the copy of the boot partition (../boot-merge/layout.py), which is outside the project. Only sizes and hashes get
into the receipt.

  check_android.py             print the receipt
  check_android.py --write     write android.json (must not exist)
  check_android.py --verify    run again and compare
  --link DIR                   debugging aid: firmware.bin and firmware.elf of a kept link instead of build.py's output

Host only. Nothing is packed, nothing runs on a device.
"""
import argparse, json, sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build as b                                # noqa: E402  (ours; the script loaded next gets the same module)

BASE = b.M1DIR / 'check_android.py'
BASE_SHA = '2627facd035b0e8148b4024608d8f748f0637601bc69fa77211651750e1c9bb2'
RECEIPT = HERE / 'android.json'
layout, require = b.layout, b.require
require(b.sha(BASE) == BASE_SHA, f'pinned file changed: {BASE}')
base = b.load('mocha_merge_check_android', BASE)
require(base.b is b, 'the pinned script works with another build.py')


def windows_notes(firmware, symbols, own_tree):
    parts = layout.android()
    section, kernel_at = layout.kernel_section(firmware, own_tree, parts['kernel'])
    first = layout.FIRMWARE_AT + kernel_at
    menu = [int(x.split()[0], 16) for x in symbols.splitlines() if x.split()[-1] == 'save_boot_params_ret'][0]
    trees = {mode: base.filled(parts['tree'], mode) for mode in (b'normal', b'charger')}
    names, jobs = [], []
    for label, note in (('Windows was shut down', b.NOTE_OFF), ('Windows was restarted', b.NOTE_WINDOWS),
                        ('Windows was restarted, 2 quick restarts', b.NOTE_WINDOWS | 2)):
        for how, mode, held in (('', b'normal', ()), (', on a charger', b'charger', ()), (', volume up held', b'normal', (6,))):
            names.append((f'note: {label}{how}', 'android' if held else 'menu'))
            jobs.append(lambda note=note, tree=trees[mode], held=held: base.decide(section, first, menu, parts['ramdisk'], tree,
                                                                                 note=b.words(note), held=held))
    done = b.together(jobs)
    entry = dict(r0='0x0', r1=hex(b.R1), r2=hex(layout.TREE_AT), mode_and_masks=hex(b.CPSR), mmu=0, data_cache=0, instruction_cache=0)
    for (name, want), d in zip(names, done):
        require(d['goes_to'] == want and d['instructions'] < 2000 and (want == 'menu' or d['registers'] == entry), f'{name}: {d}')
    return {name: d for (name, _), d in zip(names, done)}


def check(firmware, symbols, own_tree):
    out = base.check(firmware, symbols, own_tree)
    out['schema'] = 'mocha-boot-merge-android/2'
    out['sources'] = {n: b.sha(HERE / n) for n in ('check_android.py', 'build.py')}
    out['pinned'] = {f'../boot-merge/{n}': b.sha(b.M1DIR / n) for n in ('check_android.py', 'layout.py')}
    out['decisions_with_the_real_tree'].update(windows_notes(firmware, symbols, own_tree))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--link', metavar='DIR')
    args = ap.parse_args()
    if args.link:
        require(not args.write and not args.verify, '--link is only for debugging')
        place = Path(args.link)
        firmware, tree = (place / 'firmware.bin').read_bytes(), (b.ROOT / 'build/windows-triad-r7/ap-desk4-freq1020-2/board-touch.dtb').read_bytes()
        symbols = b.fw.run([b.d4.pfx + 'nm', '-n', place / 'firmware.elf'])
    else:
        made = json.loads(b.RECEIPT.read_text())['outputs']
        names = ('firmware.bin', 'board-touch.dtb', 'firmware.nm')
        require({n: b.sha(b.OUT / n) for n in names} == {n: made[n] for n in names}, 'build.py output')
        firmware, tree, symbols = (b.OUT / names[0]).read_bytes(), (b.OUT / names[1]).read_bytes(), (b.OUT / names[2]).read_text()
    text = json.dumps(check(firmware, symbols, tree), indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'android.json differs')
        print('OK: the tablet\'s own kernel unpacks itself from behind this firmware; memory and registers at its start as today; '
              'the notes from Windows lead to the menu code')
    elif args.write:
        require(not RECEIPT.exists(), 'android.json exists')
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()

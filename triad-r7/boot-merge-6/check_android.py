#!/usr/bin/python3 -B
"""../boot-merge-5/check_android.py on the firmware of this directory: from its first instruction to the first instruction of
the tablet's own, unpacked Android kernel, against the start as it is today; and where a start goes that finds a note from
Windows. That script is loaded unchanged and works with this directory's firmware.

None of this runs the WLAN step, which is what this version adds: Android is started before it. It is the last way to Android that has to
stay as it was.

Reads the copy of the boot partition (../boot-merge/layout.py), which is outside the project. Only sizes and hashes get
into the receipt.

  check_android.py             print the receipt
  check_android.py --write     write android.json (must not exist)
  check_android.py --verify    run again and compare
  --link DIR                   debugging aid: firmware.bin and firmware.elf of a kept link instead of build.py's output

Host only. Nothing is packed, nothing runs on a device.
"""
import argparse, importlib.util, json, sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
_spec = importlib.util.spec_from_file_location('mocha_merge_build_6', HERE / 'build.py')          # not as `build`: a script behind ../wifi-desk4
b = importlib.util.module_from_spec(_spec)                                                        # imports another file by that name
_spec.loader.exec_module(b)

LAST = b.M5DIR / 'check_android.py'
LAST_SHA = 'a467f1561103e9b632cd6aa63d2e3ab73467d2b6e6a0416a0cdfa3a63012c8b5'
RECEIPT = HERE / 'android.json'
FIFTH_ANDROID = b.M5DIR / 'android.json'
FIFTH_ANDROID_SHA = 'cad9fba5757eb940da402fb3ec9563d75410c92291d6049357a56ed271d68ca3'
b.require(b.sha(LAST) == LAST_SHA and b.sha(FIFTH_ANDROID) == FIFTH_ANDROID_SHA, 'pinned file changed: ../boot-merge-5')
sys.modules['build'] = b.m5                      # what that script imports under this name; it puts the fourth version there for the older ones
last = b.load('mocha_merge_check_android_5', LAST)
b.require(last.b is b.m5 and last.last.b is b.m4 and last.last.last.b is b.m3 and last.last.last.base.b is b.m2, 'the pinned scripts work with another build.py')


def check(firmware, symbols, own_tree):
    out = last.check(firmware, symbols, own_tree)
    before = json.loads(FIFTH_ANDROID.read_text())
    out.pop('differs_from_the_fourth_version')
    plain = json.loads(json.dumps(out))
    out['schema'] = 'mocha-boot-merge-android/6'
    out['sources'] = {n: b.sha(HERE / n) for n in ('check_android.py', 'build.py')}
    out['pinned'] = {**out['pinned'], **{f'../boot-merge-5/{n}': b.sha(b.M5DIR / n) for n in ('check_android.py', 'build.py')}}
    out['differs_from_the_fifth_version'] = sorted(k for k in plain if k not in ('schema', 'sources', 'pinned') and plain[k] != before[k])
    b.require(out['differs_from_the_fifth_version'] == ['firmware', 'kernel_section'], f"differs: {out['differs_from_the_fifth_version']}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--link', metavar='DIR')
    args = ap.parse_args()
    if args.link:
        b.require(not args.write and not args.verify, '--link is only for debugging')
        place = Path(args.link)
        firmware, tree = (place / 'firmware.bin').read_bytes(), (b.FIFTH / 'board-touch.dtb').read_bytes()
        symbols = b.fw.run([b.d4.pfx + 'nm', '-n', place / 'firmware.elf'])
    else:
        made = json.loads(b.RECEIPT.read_text())['outputs']
        names = ('firmware.bin', 'board-touch.dtb', 'firmware.nm')
        b.require({n: b.sha(b.OUT / n) for n in names} == {n: made[n] for n in names}, 'build.py output')
        firmware, tree, symbols = (b.OUT / names[0]).read_bytes(), (b.OUT / names[1]).read_bytes(), (b.OUT / names[2]).read_text()
    text = json.dumps(check(firmware, symbols, tree), indent=2) + '\n'
    if args.verify:
        b.require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'android.json differs')
        print('OK: the tablet\'s own kernel unpacks itself from behind this firmware; memory and registers at its start as today; '
              'the notes from Windows lead to the menu code')
    elif args.write:
        b.require(not RECEIPT.exists(), 'android.json exists')
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()

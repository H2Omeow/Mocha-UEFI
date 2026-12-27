#!/usr/bin/python3 -B
"""../boot-merge-3/check_android.py on the firmware of this directory: from its first instruction to the first instruction of
the tablet's own, unpacked Android kernel, against the start as it is today; and where a start goes that finds a note from
Windows. That script is loaded unchanged and works with this directory's firmware.

None of this runs the display start-up, which is what this version changes: Android is started before it.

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
import build as b                                # noqa: E402  (ours)

LAST = b.M3DIR / 'check_android.py'
LAST_SHA = '4441e81eceb03e2c8d90c5f683f7c9830b445e2a38db0eae78b8d831d4081223'
RECEIPT = HERE / 'android.json'
THIRD_ANDROID = b.M3DIR / 'android.json'
THIRD_ANDROID_SHA = '79bc39fabfc9b3ee3576a7f49469c43d90c7dc15fc6cb41ce9587bae5f5989df'
b.require(b.sha(LAST) == LAST_SHA and b.sha(THIRD_ANDROID) == THIRD_ANDROID_SHA, 'pinned file changed: ../boot-merge-3')
sys.modules['build'] = b.m3                      # what that script imports under this name; it puts the second version there for the older two
last = b.load('mocha_merge_check_android_3', LAST)
b.require(last.b is b.m3 and last.base.b is b.m2, 'the pinned scripts work with another build.py')


def check(firmware, symbols, own_tree):
    out = last.check(firmware, symbols, own_tree)
    before = json.loads(THIRD_ANDROID.read_text())
    out.pop('differs_from_the_second_version')
    plain = json.loads(json.dumps(out))
    out['schema'] = 'mocha-boot-merge-android/4'
    out['sources'] = {n: b.sha(HERE / n) for n in ('check_android.py', 'build.py')}
    out['pinned'] = {**out['pinned'], **{f'../boot-merge-3/{n}': b.sha(b.M3DIR / n) for n in ('check_android.py', 'build.py')}}
    out['differs_from_the_third_version'] = sorted(k for k in plain if k not in ('schema', 'sources', 'pinned') and plain[k] != before[k])
    b.require(out['differs_from_the_third_version'] == ['firmware', 'kernel_section'], f"differs: {out['differs_from_the_third_version']}")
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
        firmware, tree = (place / 'firmware.bin').read_bytes(), (b.THIRD / 'board-touch.dtb').read_bytes()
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

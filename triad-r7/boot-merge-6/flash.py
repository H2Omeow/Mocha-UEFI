#!/usr/bin/python3 -B
"""Replace the fourth version of the merged boot image in the tablet's boot partition by the sixth. The only script here that installs
something.

--check    host only: the image, its proof, the four field tests it has passed, and the two images to go back to
--write    The tablet is in Android. Looks at it as boot_partition.py --look does and stops if anything is not as it should be; then the
           tablet checks for itself that the partition holds the fourth version, writes the sixth, and reads it back from the storage.
           If that differs it puts the fourth version back. The tablet is not restarted: until then nothing has changed for the owner.
           --lifted takes the owner's words from the chat that lift the rule 不刷写设备 for this image, --go the last yes right before.
--restart  Restarts the tablet, only if the partition holds the image. The first start from the partition: README.md says what to expect
           and what to do if it does not come (restore.py --start-from-ram, --write).
"""
import argparse
import json
from pathlib import Path
import sys
import tempfile

import boot_partition as bp
import restore

need = bp.need
PROOF = bp.HERE.parents[1] / 'build/windows-triad-r7/tf-ap-desk4-merge-6/verification.json'
PINS = {
    PROOF: 'ff740bf5199ecd6a399455eef744553ef52eeab9e3ec17d4b056b93f083ab3d3',
    bp.IMAGE: bp.IMAGE_SHA,
    bp.FOURTH: bp.FOURTH_SHA,
    bp.TRIAD / 'EXPERIMENT-HOLDS.md': 'e0f0b2567e7ac744abc382cc20c817c542fdb85f7905388c16ad4815b6011380',
}
TESTS = ('windows', 'restart', 'shutdown', 'volume-up')
PASSED = {test: next(iter(sorted(bp.TRIAD.glob(f'2026-*-ap-desk4-merge-6-{test}-field.json'))), bp.TRIAD / f'no record of {test}') for test in TESTS}


def host_check():
    restore.host_check()
    for path, sha in PINS.items():
        need(path.is_file() and bp.digest(path) == sha, f'missing or changed: {path}')
    proof = json.loads(PROOF.read_text())
    need(proof['sha256'] == bp.IMAGE_SHA and proof['bytes'] == bp.IMAGE.stat().st_size <= bp.SIZE and proof['not_a_held_image'] and
         proof['not_an_earlier_image'] and proof['fourth_version']['image_sha256'] == bp.FOURTH_SHA and
         proof['android']['boot_partition_copy_sha256'] == bp.BACKUP_SHA and proof['android']['all_three_unchanged'], 'the proof is of another image')
    for test, path in PASSED.items():
        need(path.is_file(), f'no field record of the test {test}')
        r = json.loads(path.read_text())
        need(r['test'] == test and r['label'] == '真机' and r['result'].startswith('PASS') and
             r['image_sha256'] == bp.IMAGE_SHA, f'the image has not passed the test {test}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    m = ap.add_mutually_exclusive_group(required=True)
    for name in ('check', 'write', 'restart'):
        m.add_argument('--' + name, action='store_true')
    ap.add_argument('--lifted', default='', help="the owner's words that lift 不刷写设备 for this image")
    ap.add_argument('--go', default='', help="the owner's last yes, right before")
    a = ap.parse_args()
    host_check()
    if a.check:
        return print(f'ready on the host: {bp.IMAGE}, sha256 {bp.IMAGE_SHA}, four tests passed; '
                     'the fourth version and the copy of Android to go back to are in order\nno device was asked')
    need(a.go.strip() and (a.lifted.strip() or a.restart), "this needs the owner's words from the chat: --lifted and --go (--restart: --go)")
    adb = bp.Adb()
    if a.write:
        ready = bp.look(adb)
        need(not ready['wrong'], 'nothing was written: ' + '; '.join(ready['wrong']))
        with tempfile.TemporaryDirectory(prefix='mocha-flash-') as tmp:
            bp.write(adb, bp.padded(bp.IMAGE, tmp), bp.FULL_SHA, bp.padded(bp.FOURTH, tmp), bp.FOURTH_FULL_SHA,
                     owner_said=dict(lifted=a.lifted, go=a.go), image_sha256=bp.IMAGE_SHA)
    after = bp.look(adb, bp.FULL_SHA, clock=False)
    need(not after['wrong'], 'not restarted: ' + '; '.join(after['wrong']))
    if a.write:
        return print('installed, not started yet. The next step is --restart')
    adb.restart()
    print('restart sent: the first start from the partition')


if __name__ == '__main__':
    sys.exit(main())

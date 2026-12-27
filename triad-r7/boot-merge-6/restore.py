#!/usr/bin/python3 -B
"""Go back from the sixth version: to the owner's own Android without a menu (the copy of 2026-12-23), or to the fourth version of the
merged image, which starts well but leaves ghosts on the screen and has no WLAN step. Needs only this file, boot_partition.py, ../boot-merge/read_android.py,
the copy, for --to fourth the fourth image, adb and fastboot (README.md has the same steps by hand).

--to android|fourth  what to go back to; android if nothing is said

--check           host only: the file to go back to is there and unchanged, and so is the copy for --start-from-ram
--start-from-ram  only if Android does not start by itself. The tablet is in fastboot; one `fastboot boot` of the copy starts the owner's
                  Android from RAM and changes nothing. The same file was started this way on this tablet on 2026-12-14 14:58.
--write           the tablet is in Android: writes it into the partition, whatever is there now, and reads it back
--restart         restarts the tablet, only if the partition holds it

--start-from-ram, --write and --restart need the owner's yes in chat; --agreed takes the owner's words.
"""
import argparse
import re
import subprocess
import sys
import tempfile

import boot_partition as bp

need = bp.need
PRODUCT, BOOTLOADER = 'Mocha', 'tegra-19r15.1-android-4.4-98-gbf89846'


def host_check(fourth=False):
    need(bp.BACKUP.is_file() and bp.BACKUP.stat().st_size == bp.SIZE and bp.digest(bp.BACKUP) == bp.BACKUP_SHA,
         f'the copy is missing or has changed: {bp.BACKUP}')
    need(not fourth or bp.FOURTH.is_file() and bp.digest(bp.FOURTH) == bp.FOURTH_SHA, f'the fourth image is missing or has changed: {bp.FOURTH}')


def fastboot(*args, wait=10):
    try:
        r = subprocess.run(['fastboot', *args], capture_output=True, text=True, timeout=wait)
    except subprocess.TimeoutExpired as e:
        return None, ((e.stdout or b'') + (e.stderr or b'')).decode(errors='replace') + f'\nno answer within {wait} s'
    return r.returncode, r.stdout + r.stderr


def start_from_ram(agreed):
    serial = bp.ra.SERIAL
    rows = [line.split() for line in fastboot('devices')[1].splitlines()]
    need([r[0] for r in rows if len(r) >= 2 and r[1] == 'fastboot'] == [serial], 'the tablet, and only the tablet, has to be in fastboot')
    for name, want in (('product', PRODUCT), ('version-bootloader', BOOTLOADER)):
        said = fastboot('-s', serial, 'getvar', name)[1]
        need(re.findall(rf'^(?:\(bootloader\)\s*)?{name}:\s*(\S+)\s*$', said, re.M) == [want], f'{name} is not {want}')
    code, said = fastboot('-s', serial, 'boot', str(bp.BACKUP), wait=90)
    now = bp.moment()
    bp.ra.save(bp.RECORDS, '-boot-partition-ram-start.json', dict(
        kind='field', label='真机', source='boot-merge-6/restore.py --start-from-ram', writes_to_tablet='none', sent_at=now.isoformat(timespec='seconds'),
        owner_said=agreed, file=dict(sha256=bp.BACKUP_SHA, what=bp.HOLDS[bp.BACKUP_SHA]), exit_code=code,
        fastboot_said=said.replace(serial, '<serial>').strip().splitlines()), now)
    print(said.replace(serial, '<serial>').strip())
    need(code == 0 and said.count('OKAY') >= 2 and 'FAILED' not in said, 'fastboot did not confirm; look at the screen')
    print('Android should start from RAM now. The partition is as it was: next is --write')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    m = ap.add_mutually_exclusive_group(required=True)
    for name in ('check', 'start-from-ram', 'write', 'restart'):
        m.add_argument('--' + name, action='store_true')
    ap.add_argument('--to', choices=('android', 'fourth'), default='android')
    ap.add_argument('--agreed', default='', help="the owner's words from the chat")
    a = ap.parse_args()
    fourth = a.to == 'fourth'
    need(not (fourth and a.start_from_ram), '--start-from-ram starts the owner\'s Android; the fourth version is only written')
    host_check(fourth)
    file, sha = (bp.FOURTH, bp.FOURTH_FULL_SHA) if fourth else (bp.BACKUP, bp.BACKUP_SHA)
    if a.check:
        return print(f'in order: {file}, in the partition sha256 {sha}: {bp.HOLDS[sha]}\nno device was asked')
    need(a.agreed.strip(), "this needs the owner's yes in chat; give the words with --agreed")
    if a.start_from_ram:
        return start_from_ram(a.agreed)
    adb = bp.Adb()
    if a.write:
        with tempfile.TemporaryDirectory(prefix='mocha-restore-') as tmp:
            bp.write(adb, bp.padded(file, tmp), sha, owner_said=dict(agreed=a.agreed))
        need(bp.look(adb, sha, clock=False)['sha256'] == sha, 'the partition does not hold ' + bp.HOLDS[sha])
        return print('restored. The next step is --restart')
    need(bp.look(adb, sha, clock=False)['sha256'] == sha, f'not restarted: the partition does not hold {bp.HOLDS[sha]}')
    adb.restart()
    print('restart sent')


if __name__ == '__main__':
    sys.exit(main())

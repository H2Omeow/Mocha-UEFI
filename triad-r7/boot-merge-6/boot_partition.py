#!/usr/bin/python3 -B
"""The tablet's boot partition, read and written from the tablet's own Android over adb (README.md).

--look   Read only. Needs the owner's consent in chat for the connection, and the tablet in Android. Shows
           1. what the partition holds: the merged image, third, fourth or sixth version, the owner's own Android as copied on 2026-12-23, or
              something else;
           2. the hashes of four neighbours that matter for starting and are never written, against the look before;
           3. whether the battery and the internal storage are fit for a write;
           4. whether the chip's seconds (RTC, 0x7000e008) advance: the firmware counts quick restarts of Windows with them. A register
              behind a clock that is off hangs the chip, so CLOCK looks at the clock first and leaves the seconds alone if it is off.
         Saved create-only as ../<time>-boot-partition-look.json. Exit code 0 only if all is as it should be. --want says what the partition
         should hold: fourth (the default, before flash.py), image (the sixth version, after flash.py) or copy (after restore.py --write).

write() is what flash.py and restore.py write with. The way is the one that put the fourth version there on 2026-12-24 22:15
(../boot-merge-4/boot_partition.py; the text that runs on the tablet is the same): the tablet checks everything itself right before it
writes with dd as root, reads back from the storage, and puts the old content back by itself if it reads back anything else.
"""
import argparse
import contextlib
import hashlib
import importlib.util
import json
from datetime import datetime
from pathlib import Path
import re
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
RECORDS = TRIAD                                  # rehearse.py puts its records elsewhere
s = importlib.util.spec_from_file_location('read_android', TRIAD / 'boot-merge/read_android.py')
ra = importlib.util.module_from_spec(s)
s.loader.exec_module(ra)
need = ra.need

# The three files are outside the project, only read, never copied into it. *FULL_SHA: the image and zeros up to the end of the partition.
IMAGE = Path.home() / 'mocha-merged-boot/mocha-tf-ap-desk4-merge-6.img'
IMAGE_SHA = 'f001dbf18b322713d11f57d32f17e8a83a72ff48753457b3bd4b5bdb723bdbab'
FULL_SHA = 'ff70e931e3d011001c277abe6b39857635330143b720dd4026581a9216fc8915'
FOURTH = Path.home() / 'mocha-merged-boot/mocha-tf-ap-desk4-merge-4.img'                  # in the partition since 2026-12-24 22:15
FOURTH_SHA = '8266664223d8269b41379493d89e23d8d308f63e3593f7dc1a81e97826a087c4'
FOURTH_FULL_SHA = '447e69673f65be222e2dd4e985695d97fc7fe69dd51ed18776908dfd2e76ae1b'
BACKUP = Path.home() / 'mocha-boot-backup/2026-12-23/boot.img'
BACKUP_SHA = '943f5224e49e96aa82941522d8b3cfbc2caa3856f0e34f4d7597eabb37569f89'

LINK, DEVICE, SIZE = '/dev/block/platform/sdhci-tegra.3/by-name/LNX', '/dev/block/mmcblk0p22', 20971520
HOLDS = {BACKUP_SHA: "the owner's own Android, as copied on 2026-12-23", FOURTH_FULL_SHA: 'the merged image, fourth version',
         FULL_SHA: 'the merged image, sixth version',
         '9f525734b9f5a9d1fb25367d06bf944c3efe21f3982685d93f3bc104640c9d41': 'the merged image, third version'}
NEIGHBOURS = ('EBT', 'RBL', 'LN1', 'SOS')
NEW, OLD, BUSYBOX = '/data/local/tmp/mocha-boot-new.img', '/data/local/tmp/mocha-boot-old.img', '/data/adb/magisk/busybox'

FACTS = ('p=/sys/class/power_supply/battery; echo power $(cat $p/capacity) $(cat $p/voltage_now) $(cat $p/status); '
         'h=$(readlink -f /sys/block/mmcblk0/device); h=${h##*/}; h=${h%%:*}; echo host $h; '
         # a mount is reported with its options, "Opts: errors=remount-ro": not an error
         'dmesg | grep -E "mmcblk0|$h:" | grep -v "Opts: " | grep -iE "error|timed out|timeout" | tail -n 5 | '
         'while read l; do echo "storage $l"; done')
CLOCK = ('b=' + BUSYBOX + '; e=$($b devmem 0x60006010 32); echo clocks $e; if [ $((e >> 4 & 1)) = 1 ]; then '
         'for i in 1 2; do read u x </proc/uptime; echo tick $u $($b devmem 0x7000e008 32); [ $i = 1 ] && sleep 5; done; fi')
# Runs on the tablet as root. Nothing is written before the line "writing"; a broken connection does not stop it halfway.
WRITE = '''trap "" HUP PIPE
d={device}; n={new}; o={old}
hash_of() {{ set -- $(sha256sum $1); echo $1; }}
put() {{ dd if=$1 of=$d bs=1048576 2>/dev/null; echo dd $?; sync; echo 3 >/proc/sys/vm/drop_caches; blockdev --flushbufs $d; }}
stop() {{ echo stop $*; rm -f $n $o; exit 1; }}
[ "$(readlink -f {link})" = $d ] || stop the name leads to another partition
[ "$(blockdev --getsize64 $d)" = {size} ] || stop the partition has another size
[ "$(hash_of $n)" = {new_sha} ] || stop the new file did not arrive as sent
was=$(hash_of $d); echo before $was
if [ -n "{old_sha}" ]; then
  [ "$(hash_of $o)" = "{old_sha}" ] || stop the old file did not arrive as sent
  [ $was = "{old_sha}" ] || stop the partition does not hold what it should
fi
echo writing
put $n; now=$(hash_of $d); echo after $now
if [ "$now" != {new_sha} ] && [ -n "{old_sha}" ]; then put $o; echo back $(hash_of $d); fi
rm -f $n $o; echo end
'''


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def padded(image, folder):
    """The image and zeros up to the end of the partition, as a file in FOLDER on this computer."""
    file = Path(folder) / f'full-{Path(image).name}'
    file.write_bytes(Path(image).read_bytes().ljust(SIZE, b'\0'))
    return file


def moment():
    """Now, in a second that no record has yet: the records are named after it, and none is ever written over."""
    while True:
        now = datetime.now().astimezone()
        if not list(RECORDS.glob(now.strftime('%Y-%m-%dT%H%M%S%z') + '*')):
            return now
        time.sleep(0.1)


class Adb(ra.Adb):
    """read_android's, but no answer in time is an ordinary stop too, and SAID keeps what came until then."""
    said = ''

    def run(self, message, *args, wait=60):
        try:
            r = subprocess.run(['adb', '-s', ra.SERIAL, *args], capture_output=True, text=True, timeout=wait)
            self.said, code, why = r.stdout, r.returncode, (r.stderr or r.stdout)[:200]
        except subprocess.TimeoutExpired as e:
            self.said, code, why = (e.stdout or b'').decode(errors='replace'), None, f'no answer within {wait} s'
        need(code is not None and (self.said if args[0] == 'shell' else code == 0), f'{message}: {why}')
        return self.said

    def text(self, script):
        return self.run('no answer from the tablet', 'shell', self.shell(script))

    def push(self, source, target):
        self.run('nothing was written: the file did not get to the tablet', 'push', str(source), target, wait=120)

    def restart(self):
        self.run('the tablet did not confirm the restart, look at the screen', 'reboot')


def look(adb, want=FOURTH_FULL_SHA, clock=True):
    """Read only. Returns the record, after saving and showing it."""
    now = moment()
    ra.ready(adb)
    out = adb.text(ra.FIND)
    need(ra.KERNEL in out, 'not the kernel recorded for this tablet')
    names = dict(re.findall(r'(\S+) -> (/dev/block/mmcblk0p\d+)\s*$', out, re.M))
    sizes = {'/dev/block/' + n: 512 * int(v) for n, v in re.findall(r'block/(mmcblk0p\d+)/size:(\d+)', out)}
    need(names.get('LNX') == DEVICE and sizes.get(DEVICE) == SIZE, 'the boot partition is not where it was, or not as big')
    need(all(n in names for n in NEIGHBOURS), 'a neighbour of the boot partition is missing')
    sums = {}
    for name in ('LNX', *NEIGHBOURS):
        sums[name] = adb.text(ra.SUM % names[name]).split()[0]
        need(re.fullmatch('[0-9a-f]{64}', sums[name]), f'no SHA-256 of {name}')
    facts = adb.text(FACTS)
    power = re.search(r'^power (\d+) (\d+) (.+?)\s*$', facts, re.M)
    need(power and re.search(r'^host mmc\d\s*$', facts, re.M), 'no answer about the battery or the storage')
    errors = re.findall(r'^storage (.+?)\s*$', facts, re.M)
    percent, volts = int(power[1]), round(int(power[2]) / 1e6, 3)
    ticks, went, passed, runs = [], None, None, None
    if clock:
        said = adb.text(CLOCK)
        ticks = [(float(u), int(v, 16)) for u, v in re.findall(r'^tick ([\d.]+) (0x[0-9A-Fa-f]{8})\s*$', said, re.M)]
        need(re.search(r'^clocks 0x[0-9A-Fa-f]{8}\s*$', said, re.M) and len(ticks) in (0, 2), 'no answer about the clock')
        if ticks:
            went, passed = (ticks[1][1] - ticks[0][1]) & 0xffffffff, round(ticks[1][0] - ticks[0][0], 2)
            runs = passed >= 4 and abs(went - passed) <= 1.5
    before = sorted(RECORDS.glob('*-boot-partition-look.json'))
    earlier = json.loads(before[-1].read_text()) if before else None
    moved = [n for n in NEIGHBOURS if earlier and earlier['neighbours'][n] != sums[n]]
    wrong = [text for bad, text in (
        (sums['LNX'] != want, 'the partition does not hold ' + HOLDS[want]),
        (percent < 50 or volts < 3.8, 'battery below 50 % or 3.8 V'), (errors, 'errors of the internal storage in the kernel\'s log'),
        (moved, 'changed since the last look: ' + ' '.join(moved)), (clock and not runs, 'the seconds of the chip do not keep time, or are not to be read'),
    ) if bad]
    record = dict(kind='field', label='真机', source='boot-merge-6/boot_partition.py', writes_to_tablet='none', read_at=now.isoformat(timespec='seconds'),
                  device=DEVICE, bytes=SIZE, sha256=sums['LNX'], holds=HOLDS.get(sums['LNX'], 'something else'), wanted=HOLDS[want],
                  neighbours={n: sums[n] for n in NEIGHBOURS}, neighbours_compared_with=before[-1].name if before else None, neighbours_changed=moved,
                  battery=dict(percent=percent, volts=volts, status=power[3]), storage_errors=errors,
                  seconds=dict(ticks=[dict(uptime=u, seconds=v) for u, v in ticks], went=went, passed=passed, advance=runs),
                  wrong=wrong)
    print('the boot partition holds:', record['holds'], '|', sums['LNX'][:16])
    print('neighbours:', 'changed: ' + ' '.join(moved) if moved else 'as in ' + before[-1].name if before else 'first look, nothing to compare with')
    print('battery:', percent, '%', volts, 'V', power[3], '| storage errors in the log:', len(errors), '| seconds:', went, 'in', passed, 's')
    print('all as it should be' if not wrong else 'NOT AS IT SHOULD BE: ' + '; '.join(wrong))
    ra.save(RECORDS, '-boot-partition-look.json', record, now)
    return record


def write(adb, new, new_sha, old=None, old_sha='', **more):
    """The file NEW, as large as the partition, into the partition. With OLD the partition has to hold OLD before, and gets it back if
    the tablet reads back anything but NEW. Saves what the tablet said, whatever it was; returns only if NEW is in the partition."""
    for path, sha in ((new, new_sha), (old, old_sha)):
        need(not path or (Path(path).stat().st_size == SIZE and digest(path) == sha), f'{path} is not the file it should be')
    ra.ready(adb)
    now, problem = moment(), None
    try:
        adb.push(new, NEW)
        if old:
            adb.push(old, OLD)
    except SystemExit:
        with contextlib.suppress(SystemExit):
            adb.text(f'rm -f {NEW} {OLD}; echo removed')
        raise
    try:
        adb.text(WRITE.format(link=LINK, device=DEVICE, size=SIZE, new=NEW, old=OLD, new_sha=new_sha, old_sha=old_sha))
    except SystemExit as e:
        problem = str(e)
    said = adb.said
    got = {k: (re.findall(rf'^{k} (.+?)\s*$', said, re.M) or [None])[-1] for k in ('stop', 'before', 'after', 'back')}
    # Only a "stop" says that nothing was written: the tablet goes on by itself if the connection breaks after its first lines.
    there = (got['before'] if got['stop'] else new_sha if got['after'] == new_sha else old_sha if old and got['back'] == old_sha else None)
    ra.save(RECORDS, '-boot-partition-write.json', dict(
        kind='field', label='真机', source='boot-merge-6/boot_partition.py write()', device=DEVICE, started=now.isoformat(timespec='seconds'), **more,
        wanted=dict(sha256=new_sha, what=HOLDS.get(new_sha)), said_by_the_tablet=said.splitlines(), connection_problem=problem,
        nothing_was_written=bool(got['stop']), holds_now=dict(sha256=there, what=HOLDS.get(there, 'something else') if there else 'not known'),
        written_and_read_back=not got['stop'] and there == new_sha), now)
    need(not got['stop'], f'nothing was written: {got["stop"]}')
    need(there, 'it is NOT KNOWN what the partition holds. Do not restart the tablet and do not switch it off, Android is still running: '
         'boot_partition.py --look, then restore.py --write')
    need(there == new_sha, 'the write failed, and the old content is back. Nothing is lost; do not try again before the cause is known')
    print('written and read back:', HOLDS[new_sha])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--look', action='store_true', required=True)
    ap.add_argument('--want', choices=('fourth', 'image', 'copy'), default='fourth')
    a = ap.parse_args()
    sys.exit(bool(look(Adb(), dict(fourth=FOURTH_FULL_SHA, image=FULL_SHA, copy=BACKUP_SHA)[a.want])['wrong']))


if __name__ == '__main__':
    main()

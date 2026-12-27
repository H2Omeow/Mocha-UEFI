#!/usr/bin/python3 -B
"""Rehearsal of flash.py and restore.py on this computer, with a made-up tablet. No USB, no device, nothing outside a temporary directory.

The scripts run unchanged; only the programs adb and fastboot are caught (Tablet.run). What they would do on the tablet is done by a shell of
this computer in a directory laid out like the tablet, with the same shell text and files of the real size. fastboot is the real program, but it
talks to a made-up tablet on 127.0.0.1. The made-up tablet starts with the fourth version in its boot partition, as the real one.

rehearse.py [--shell dash|bash] [--part I/N]
"""
import argparse
import contextlib
import importlib
import io
import json
import os
from pathlib import Path
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
real_run = subprocess.run
PARTITIONS = json.loads((HERE.parent / '2026-12-23T212557+0800-android-boot-partition.json').read_text())['partitions']
FASTBOOT = shutil.which('fastboot')
TOOLS = {
    'su': '[ "$1" = -c ] && exec @SHELL@ -c "$2"',
    'sync': 'echo sync >>@ROOT@/log',
    'dmesg': 'cat @ROOT@/dmesg',
    'blockdev': '''case $1 in
--getsize64) cat @ROOT@/size 2>/dev/null || stat -c %s "$2";;
--flushbufs) echo flush $(cat @ROOT@/proc/sys/vm/drop_caches) >>@ROOT@/log;;
*) exit 1;; esac''',
    'sleep': 'read u x <@ROOT@/proc/uptime; echo "$((${u%.*} + $1)).${u#*.} 0" >@ROOT@/proc/uptime',      # no real waiting
    # dd on a file cuts it to length first, on a partition it does not; the first line of "fault" says what goes wrong with this write
    # (short: 1 MiB)
    'dd': '''m=$(head -n 1 @ROOT@/fault); sed -i 1d @ROOT@/fault; echo "dd $*" >>@ROOT@/log; : >@ROOT@/proc/sys/vm/drop_caches
case $m in
fail) exit 1;;
short) exec /usr/bin/dd "$@" conv=notrunc count=1;;
esac
/usr/bin/dd "$@" conv=notrunc || exit 1
[ "$m" = flip ] && { for a; do case $a in of=*) f=${a#of=};; esac; done; printf '\\125' | /usr/bin/dd of=$f bs=1 seek=5000001 conv=notrunc 2>/dev/null; }
exit 0''',
    'busybox': '''case "$1 $2" in
"devmem 0x60006010") cat @ROOT@/clocks;;
"devmem 0x7000e008") read u x <@ROOT@/proc/uptime; printf "0x%08X\\n" $((${u%.*} * $(cat @ROOT@/rate) + 17));;
*) exit 1;; esac''',
}


class Tablet:
    """A directory that looks like the tablet, and what adb and fastboot would answer."""
    def __init__(self, root, shell):
        self.root, self.shell = Path(root), shell
        self.state, self.lines, self.starts, self.wire, self.pushed, self.cut, self.fails = 'device', None, [], [], [], {}, {}
        self.product, self.loader, self.others = 'Mocha', restore.BOOTLOADER, ''
        def put(name, data=b''):
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data if isinstance(data, bytes) else data.encode())
            return p
        for name, p in PARTITIONS.items():
            node = p['device'].split('/')[-1]
            put(f'sys/class/block/{node}/size', f'{p["bytes"] // 512}\n')
            link = self.root / 'dev/block/platform/sdhci-tegra.3/by-name' / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(self.root / p['device'][1:])
        rnd = random.Random(1)
        for name in bp.NEIGHBOURS:
            put(PARTITIONS[name]['device'][1:], rnd.randbytes(1 << 16))
        self.lnx = put(bp.DEVICE[1:], FOURTH)
        put('proc/version', f'Linux version {bp.ra.KERNEL} (made up)\n')
        put('proc/uptime', '100.25 0\n')
        put('proc/sys/vm/drop_caches')
        for n, v in (('start', b'\x82\0\0\0'), ('end', b'\x82\x1f\x26\x1f')):
            put('proc/device-tree/chosen/linux,initrd-' + n, v)
        for n, v in (('capacity', '87\n'), ('voltage_now', '4012000\n'), ('status', 'Charging\n')):
            put('sys/class/power_supply/battery/' + n, v)
        put('sys/devices/sdhci-tegra.3/mmc_host/mmc0/mmc0:0001/type', 'MMC\n')
        (self.root / 'sys/block/mmcblk0').mkdir(parents=True)
        (self.root / 'sys/block/mmcblk0/device').symlink_to(self.root / 'sys/devices/sdhci-tegra.3/mmc_host/mmc0/mmc0:0001')
        put('dmesg', '[ 1.0] mmc0: new HS200 MMC card at address 0001\n[ 1.1] mmcblk0: mmc0:0001 58.2 GiB\n'
                     '[ 2.0] mmc2: error -110 whilst initialising SDIO card\n'
                     '[   10.170285] EXT4-fs (mmcblk0p29): mounted filesystem with ordered data mode. Opts: errors=remount-ro,nomblk_io_submit\n')
        for n, v in (('fault', ''), ('log', ''), ('clocks', '0x80400131\n'), ('rate', '1\n'), ('data/local/tmp/keep', '')):
            put(n, v)
        for n, text in TOOLS.items():
            put('data/adb/magisk/busybox' if n == 'busybox' else 'bin/' + n,
                '#!/bin/sh\n' + text.replace('@ROOT@', str(self.root)).replace('@SHELL@', self.shell) + '\n').chmod(0o755)

    def answer(self, out='', code=0, err=''):
        return subprocess.CompletedProcess([], code, out, err)

    def failure(self, what, cmd, kw, said=''):
        """The tablet refuses, or does not answer in time, as self.fails says; the real messages have the serial number in them"""
        how = self.fails.get(what)
        if how == 'late':
            raise subprocess.TimeoutExpired(cmd, kw['timeout'], said.encode() or None)
        return self.answer('', 1, f'adb: error: {what} refused by {bp.ra.SERIAL}') if how else None

    def start(self):
        """What the boot loader finds in the partition."""
        held = bp.digest(self.lnx)
        self.starts.append({bp.FULL_SHA: 'menu', bp.FOURTH_FULL_SHA: 'fourth', bp.BACKUP_SHA: 'android'}.get(held, 'dark'))
        self.state = 'device' if held in bp.HOLDS else None

    def run(self, cmd, **kw):
        assert not set(kw) - {'capture_output', 'text', 'timeout'} and kw['timeout'], (cmd, kw)
        program, *rest = cmd
        if program == 'adb':
            if rest == ['devices']:
                return self.answer('List of devices attached\nABCDEF\tdevice\n' +
                                   (f'{bp.ra.SERIAL}\t{self.state}\n' if self.state not in (None, 'fastboot') else '\n'))
            assert rest[:2] == ['-s', bp.ra.SERIAL] and self.state == 'device', cmd
            verb, args = rest[2], rest[3:]
            if verb == 'push':
                data = Path(args[0]).read_bytes()
                (self.root / args[1][1:]).write_bytes(data[:self.cut.get(args[1])])
                self.pushed.append(args[1])
                return self.failure(args[1], cmd, kw) or self.answer('1 file pushed\n')
            if verb == 'reboot':
                return self.failure(verb, cmd, kw) or self.start() or self.answer()
            assert verb == 'shell' and len(args) == 1
            text = re.sub(r'(?<![\w./])/(dev/block|proc|sys|data)/', lambda m: f'{self.root}/{m[1]}/', args[0])
            r = real_run([self.shell, '-c', text], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                         env=dict(PATH=f'{self.root}/bin:/usr/bin:/bin', LC_ALL='C'))
            out = r.stdout.replace(str(self.root), '')
            if 'writing' in args[0] and self.lines is not None:                  # the cable was pulled; the tablet went on
                out = ''.join(out.splitlines(True)[:self.lines])
                return self.failure('shell', cmd, kw, out) or self.answer(out, 255, 'error: closed')
            return self.answer(out, r.returncode, r.stderr)
        assert program == 'fastboot', cmd
        if rest == ['devices']:
            return self.answer((f'{bp.ra.SERIAL}\tfastboot\n' if self.state == 'fastboot' else '') + self.others)
        assert rest[:2] == ['-s', bp.ra.SERIAL] and self.state == 'fastboot', cmd
        self.failure(rest[2], cmd, kw)
        server = socket.create_server(('127.0.0.1', 0))
        threading.Thread(target=self.serve, args=(server,), daemon=True).start()
        with server:
            return real_run([FASTBOOT, '-s', 'tcp:127.0.0.1:%d' % server.getsockname()[1], *rest[2:]], capture_output=True, text=True, timeout=60)

    def serve(self, server):
        known = {'product': self.product, 'version-bootloader': self.loader, 'max-download-size': '0x26800000'}
        with contextlib.suppress(OSError), server.accept()[0] as c, c.makefile('rwb') as f:
            assert f.read(4) == b'FB01'
            f.write(b'FB01')
            f.flush()
            def put(m):
                f.write(struct.pack('>Q', len(m)) + m)
                f.flush()
            def get():
                n = f.read(8)
                return f.read(struct.unpack('>Q', n)[0]) if len(n) == 8 else None
            data = b''
            while (m := get()) is not None:
                word, _, value = m.decode().partition(':')
                self.wire.append(word)
                if word == 'getvar':
                    put(b'OKAY' + known[value].encode() if value in known else b'FAILunknown variable')
                elif word == 'download':
                    data = b''
                    put(b'DATA' + value.encode())
                    while len(data) < int(value, 16):
                        data += get()
                    put(b'OKAY')
                elif word == 'boot' and self.fails.get('boot'):
                    put(b'FAILmade-up refusal')
                elif word == 'boot':
                    self.state = 'device' if data == BACKUP else None            # Android from RAM; the partition is not looked at
                    self.starts.append('ram' if data == BACKUP else 'dark')
                    put(b'OKAY')
                else:
                    put(b'FAILnot expected here')


def script(module, *args):
    """Runs a script as from the command line: (None or how it stopped, what it printed)."""
    said, sys.argv = io.StringIO(), [module.__name__ + '.py', *args]
    with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
        try:
            code = module.main()
        except SystemExit as e:
            code = e.code
    assert bp.ra.SERIAL not in f'{code} {said.getvalue()}'
    return code or None, said.getvalue()


WORDS = ('--write', '--lifted', 'made-up words', '--go', 'made-up words')
RESTART = ('--restart', '--go', 'made-up words')
COPY = ('--agreed', 'made-up words')
TO_FOURTH = ('--to', 'fourth', *COPY)


def scenarios():
    """(name, function(tablet, holds), what the partition holds at the end). Each function returns True or something that is wrong."""
    def flashed(t):
        stop, said = script(flash, *WORDS)
        steps = [line.split()[0] + line[5:] * line.startswith('flush') for line in (t.root / 'log').read_text().splitlines()]
        return stop is None and 'installed, not started yet' in said and not t.starts and steps[-3:] == ['dd', 'sync', 'flush 3'] or (stop, said, steps)
    def nothing(word, **how):
        """flash.py has to stop with this word, before any write"""
        def f(t):
            for name, value in how.items():
                if name in ('state', 'cut', 'fails'):
                    setattr(t, name, value)
                else:
                    (t.root / name.replace('__', '/')).write_text(value)
            stop, said = script(flash, *WORDS)
            return isinstance(stop, str) and word in stop and not 'dd ' in (t.root / 'log').read_text() and not t.starts or (stop, said)
        return f
    def write_goes_wrong(faults, word, **how):
        def f(t):
            (t.root / 'fault').write_text(faults)
            for name, value in how.items():
                setattr(t, name, value)
            stop, said = script(flash, *WORDS)
            t.lines, t.fails = None, {}
            return isinstance(stop, str) and word in stop and not t.starts or (stop, said)
        return f
    def then(*steps):
        def f(t):
            for n, step in enumerate(steps):
                got = step(t)
                if got is not True:
                    return n, got
            return True
        return f
    def ok(module, *args, starts=None):
        def f(t):
            stop, said = script(module, *args)
            return stop is None and (starts is None or t.starts == starts) or (stop, said, t.starts)
        return f
    def stops(module, *args, word, starts=()):
        def f(t):
            stop, said = script(module, *args)
            return isinstance(stop, str) and word in stop and t.starts == list(starts) or (stop, said, t.starts)
        return f
    def look(want, clean=True):
        def f(t):
            stop, said = script(bp, '--look', '--want', want)
            return (stop is None) is clean and ('all as it should be' in said) is clean or (stop, said)
        return f
    def state(value):
        def f(t):
            t.state = value
            return True
        return f
    def set_fails(**how):
        def f(t):
            t.fails = how
            return True
        return f
    def one_record(word):
        files = list(bp.RECORDS.iterdir())
        return len(files) == 1 and any(word in line for line in json.loads(files[0].read_text())['fastboot_said']) or files
    def set_file(name, value):
        def f(t):
            (t.root / name).write_text(value)
            return True
        return f
    def damage(t, at=6000001):
        with t.lnx.open('r+b') as f:
            f.seek(at)
            f.write(b'\x55')
        return True
    def relink(t):
        p = t.root / 'dev/block/platform/sdhci-tegra.3/by-name/LNX'
        p.unlink()
        p.symlink_to(t.root / PARTITIONS['LN1']['device'][1:])
        return True
    def relink_after_the_look(t):
        """the name changes between the look on the computer's side and the tablet's own check"""
        push = t.run
        def run(cmd, **kw):
            if 'push' in cmd:
                relink(t)
            return push(cmd, **kw)
        t.run = run
        subprocess.run = run
        return stops(flash, *WORDS, word='the name leads to another partition')(t)
    def changed_after_the_look(t):
        push = t.run
        def run(cmd, **kw):
            if 'push' in cmd:
                damage(t)
            return push(cmd, **kw)
        subprocess.run = run
        return stops(flash, *WORDS, word='the partition does not hold what it should')(t)
    def host_file(name, value, module=flash, args=WORDS):
        """a file on the computer is not what it should be; 'one byte': as large as before, one byte is another"""
        def f(t):
            old, pins, new = getattr(bp, name), flash.PINS, value
            if value == 'one byte':
                data, new = bytearray(old.read_bytes()), t.root.parent / 'changed.img'
                data[5000001] ^= 1
                new.write_bytes(data)
            setattr(bp, name, new)
            flash.PINS = {new if p == old else p: sha for p, sha in pins.items()}
            try:
                return stops(module, *args, word='missing or')(t) is True and not t.wire and not t.pushed
            finally:
                setattr(bp, name, old)
                flash.PINS = pins
        return f
    def test_not_passed(t):
        old, p = flash.PASSED['shutdown'], bp.RECORDS / 'made-up.json'
        p.write_text(old.read_text().replace('PASS: ', 'FAIL: '))
        flash.PASSED['shutdown'] = p
        try:
            return stops(flash, *WORDS, word='has not passed the test shutdown')(t)
        finally:
            flash.PASSED['shutdown'] = old
    def same_second(t):
        """the computer is fast, or its clock is slow: two records in one second must not get one name"""
        real, calls = bp.datetime, []
        class Clock:
            @staticmethod
            def now():
                calls.append(1)
                return real(2026, 1, 1, 0, 0, len(calls) // 4)
        bp.datetime = Clock
        try:
            return then(look('fourth'), look('fourth'), lambda t: len(list(bp.RECORDS.iterdir())) == 2)(t)
        finally:
            bp.datetime = real
    def one_wrong_neighbour(t):
        with (t.root / PARTITIONS['SOS']['device'][1:]).open('r+b') as f:
            f.write(b'x')
        return True
    broken = FOURTH[:6000001] + b'\x55' + FOURTH[6000002:]
    restart, back, home = ok(flash, *RESTART, starts=['menu']), ok(restore, '--write', *COPY), ok(restore, '--restart', *COPY)
    back3, home3 = ok(restore, '--write', *TO_FOURTH), ok(restore, '--restart', *TO_FOURTH)
    return [
        ('look without --want', ok(bp, '--look'), FOURTH),
        ('look, flash, restart, look', then(look('fourth'), flashed, look('fourth', False), restart, look('image')), FULL),
        ('flash, restart, restore from the running Android, restart', then(flashed, restart, back, look('copy'), home,
            lambda t: t.starts == ['menu', 'android']), BACKUP),
        ('flash, restart, back to the fourth version, restart', then(flashed, restart, back3, look('fourth'), home3,
            lambda t: t.starts == ['menu', 'fourth']), FOURTH),
        ('from the fourth version straight to Android', then(back, look('copy'), home, lambda t: t.starts == ['android']), BACKUP),
        ('flash, no start: fastboot, Android from RAM, restore, restart', then(flashed, restart, state('fastboot'), ok(restore, '--start-from-ram', *COPY),
            lambda t: t.starts == ['menu', 'ram'] and t.wire.count('download') == t.wire.count('boot') == 1 and set(t.wire) == {'getvar', 'download', 'boot'},
            back, home, lambda t: t.starts == ['menu', 'ram', 'android']), BACKUP),
        ('restore over something unknown', then(damage, back, home), BACKUP),
        ('fourth version over something unknown', then(damage, back3, home3), FOURTH),
        ('flash twice', then(flashed, stops(flash, *WORDS, word='does not hold the merged image, fourth')), FULL),
        ('two records in one second', same_second, FOURTH),
        ('no words', stops(flash, '--write', word="owner's words"), FOURTH),
        ('last yes missing', stops(flash, *WORDS[:3], word="owner's words"), FOURTH),
        ('rule not lifted', stops(flash, WORDS[0], *WORDS[3:], word="owner's words"), FOURTH),
        ('restore without a yes', stops(restore, '--write', word="owner's yes"), FOURTH),
        ('partition holds the copy already', then(back, lambda t: (t.root / 'log').write_text('') == 0, nothing('does not hold the merged image, fourth')), BACKUP),
        ('partition holds something else', then(damage, nothing('does not hold the merged image, fourth')), broken),
        ('battery 49 %', nothing('battery', sys__class__power_supply__battery__capacity='49\n'), FOURTH),
        ('battery 3.79 V', nothing('battery', sys__class__power_supply__battery__voltage_now='3790000\n'), FOURTH),
        ('storage error in the log', nothing('internal storage', dmesg='[ 9.0] mmcblk0: error -110 transferring data, sector 1, nr 8\n'), FOURTH),
        ('storage timeout in the log', nothing('internal storage', dmesg='[ 9.0] mmc0: Timeout waiting for hardware interrupt.\n'), FOURTH),
        ('file system error in the log', nothing('internal storage', dmesg='[ 9.0] EXT4-fs error (device mmcblk0p29): ext4_lookup:1044: x\n'), FOURTH),
        ('seconds stand still', nothing('seconds', rate='0\n'), FOURTH),
        ('seconds too fast', nothing('seconds', rate='3\n'), FOURTH),
        ('clock of the seconds off', nothing('seconds', clocks='0x80400121\n'), FOURTH),
        ('recovery changed since the last look', then(look('fourth'), one_wrong_neighbour, nothing('changed since the last look: SOS')), FOURTH),
        ('name leads elsewhere', then(relink, nothing('not where it was')), FOURTH),
        ('name leads elsewhere only later', relink_after_the_look, FOURTH),
        ('partition changes after the look', changed_after_the_look, broken),
        ('partition of another size', nothing('not where it was', sys__class__block__mmcblk0p22__size='8192\n'), FOURTH),
        ('file cut short on the way', nothing('the new file did not arrive', cut={bp.NEW: 20000000}), FOURTH),
        ('old file cut short on the way', nothing('the old file did not arrive', cut={bp.OLD: 20000000}), FOURTH),
        ('the tablet itself sees another size', nothing('the partition has another size', size='16777216\n'), FOURTH),
        ('another kernel', nothing('kernel', proc__version='Linux version 4.4\n'), FOURTH),
        ('tablet in fastboot', nothing('not in Android', state='fastboot'), FOURTH),
        ('tablet in the recovery system', nothing('not in Android', state='recovery'), FOURTH),
        ('not authorised', nothing('not in Android', state='unauthorized'), FOURTH),
        ('image on the computer missing', host_file('IMAGE', HERE / 'none.img'), FOURTH),
        ('image on the computer changed', host_file('IMAGE', 'one byte'), FOURTH),
        ('copy on the computer changed', host_file('BACKUP', 'one byte'), FOURTH),
        ('copy on the computer is another file', host_file('BACKUP', HERE / 'build.py'), FOURTH),
        ('fourth image on the computer changed', host_file('FOURTH', 'one byte'), FOURTH),
        ('fourth image changed, back to it', host_file('FOURTH', 'one byte', restore, ('--write', *TO_FOURTH)), FOURTH),
        ('fourth image missing, back to it', host_file('FOURTH', HERE / 'none.img', restore, ('--write', *TO_FOURTH)), FOURTH),
        ('a field test not passed', test_not_passed, FOURTH),
        ('restart without the image', stops(flash, *RESTART, word='not restarted'), FOURTH),
        ('restart after damage', then(flashed, damage, stops(flash, *RESTART, word='not restarted')), None),
        ('one byte wrong, put back', write_goes_wrong('flip\n', 'the old content is back'), FOURTH),
        ('write cut short, put back', write_goes_wrong('short\n', 'the old content is back'), FOURTH),
        ('write refused by the tablet', write_goes_wrong('fail\n', 'the old content is back'), FOURTH),
        ('both writes wrong, then restore', then(write_goes_wrong('flip\nflip\n', 'NOT KNOWN'), look('fourth', False), back, home), BACKUP),
        ('restore wrong once, then right', then(damage, set_file('fault', 'flip\n'), stops(restore, '--write', *COPY, word='NOT KNOWN'), back), BACKUP),
        ('cable pulled while writing', then(write_goes_wrong('', 'NOT KNOWN', lines=2), look('image')), FULL),
        ('cable pulled before the write', then(write_goes_wrong('', 'NOT KNOWN', lines=1), look('image')), FULL),
        ('cable pulled, write wrong', then(write_goes_wrong('flip\n', 'NOT KNOWN', lines=3), look('fourth')), FOURTH),
        ('no answer in time', then(write_goes_wrong('', 'NOT KNOWN', lines=0, fails=dict(shell='late')), look('image')), FULL),
        ('no answer in time after the reading back', then(lambda t: vars(t).update(lines=4, fails=dict(shell='late')) or True, flashed, look('image'),
            lambda t: [json.loads(p.read_text())['connection_problem'] for p in bp.RECORDS.glob('*write.json')] == ['STOP: no answer from the tablet: no answer within 60 s']), FULL),
        ('new file refused', nothing('nothing was written: the file did not get', fails={bp.NEW: 'refused'}), FOURTH),
        ('old file refused', nothing('nothing was written: the file did not get', fails={bp.OLD: 'refused'}), FOURTH),
        ('old file too slow', nothing('no answer within 120 s', fails={bp.OLD: 'late'}), FOURTH),
        ('restart refused', then(flashed, set_fails(reboot='refused'), stops(flash, *RESTART, word='did not confirm the restart')), FULL),
        ('restart without an answer', then(flashed, set_fails(reboot='late'), stops(flash, *RESTART, word='did not confirm the restart')), FULL),
        ('copy changed, start from RAM', then(state('fastboot'), host_file('BACKUP', 'one byte', restore, ('--start-from-ram', *COPY))), FOURTH),
        ('copy missing, restore', host_file('BACKUP', HERE / 'none.img', restore, ('--write', *COPY)), FOURTH),
        ('start from RAM refused', then(state('fastboot'), set_fails(boot='refused'), stops(restore, '--start-from-ram', *COPY, word='did not confirm'),
                                        lambda t: t.wire.count('boot') == 1 and one_record('FAILED (remote: \'made-up refusal\')')), FOURTH),
        ('start from RAM without an answer', then(state('fastboot'), set_fails(boot='late'), stops(restore, '--start-from-ram', *COPY, word='did not confirm'),
                                                  lambda t: one_record('no answer within 90 s')), FOURTH),
        ('start from RAM: tablet not in fastboot', stops(restore, '--start-from-ram', *COPY, word='in fastboot'), FOURTH),
        ('start from RAM: a second tablet', then(state('fastboot'), lambda t: setattr(t, 'others', 'ABCDEF\tfastboot\n') or True,
                                                stops(restore, '--start-from-ram', *COPY, word='only the tablet')), FOURTH),
        ('start from RAM: another boot loader', then(state('fastboot'), lambda t: setattr(t, 'loader', 'x') or True,
                                                    stops(restore, '--start-from-ram', *COPY, word='version-bootloader is not')), FOURTH),
        ('start from RAM without a yes', then(state('fastboot'), stops(restore, '--start-from-ram', word="owner's yes")), FOURTH),
        ('restore.py restarts only what it is to go back to', then(flashed, stops(restore, '--restart', *COPY, word='not restarted'),
            stops(restore, '--restart', *TO_FOURTH, word='not restarted')), FULL),
        ('restore.py does not take one for the other', then(stops(restore, '--restart', *COPY, word='not restarted'), back,
            stops(restore, '--restart', *TO_FOURTH, word='not restarted')), BACKUP),
        ('start from RAM is only for Android', then(state('fastboot'), stops(restore, '--start-from-ram', *TO_FOURTH, word='only written'),
            lambda t: not t.wire), FOURTH),
        ('recovery changed after the write', then(flashed, one_wrong_neighbour, stops(flash, *RESTART, word='not restarted')), FULL),
        ('start from RAM: another model', then(state('fastboot'), lambda t: setattr(t, 'product', 'flo') or True,
                                              stops(restore, '--start-from-ram', *COPY, word='product is not Mocha')), FOURTH),
    ]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--shell', choices=('dash', 'bash'), default='dash')
    ap.add_argument('--part', default='0/1')
    a = ap.parse_args()
    part, parts = map(int, a.part.split('/'))
    good, rows = 0, scenarios()[part::parts]
    records = tempfile.TemporaryDirectory(prefix='mocha-rehearse-records-')
    made_up_records(records.name)
    for name, f, end in rows:
        with tempfile.TemporaryDirectory(prefix='mocha-rehearse-') as tmp:
            t = Tablet(Path(tmp) / 'tablet', a.shell)
            bp.RECORDS = Path(tmp) / 'records'
            bp.RECORDS.mkdir()
            beside = {n: (t.root / PARTITIONS[n]['device'][1:]).read_bytes() for n in bp.NEIGHBOURS if not (n == 'SOS' and 'recovery changed' in name)}
            subprocess.run = t.run
            try:
                got = f(t)
            finally:
                subprocess.run = real_run
            left = [p.name for p in (t.root / 'data/local/tmp').iterdir() if p.name != 'keep']
            now = t.lnx.read_bytes()
            held = {n: (t.root / PARTITIONS[n]['device'][1:]).read_bytes() for n in beside} == beside
            targets = {w for line in (t.root / 'log').read_text().splitlines() for w in line.split() if w.startswith('of=')}
            right = (got is True and (end is None or now == end) and held and not left and targets <= {f'of={t.lnx}'} and
                     all(bp.ra.SERIAL not in p.read_text() for p in bp.RECORDS.iterdir()))
        good += right
        print('ok  ' if right else 'FAIL', name, '' if right else f'| {got} | end {now == end} neighbours {held} left {left} written {targets}')
    print(f'{good} of {len(rows)} as expected')
    return good != len(rows)


def made_up_records(folder):
    """Until the tests on the tablet have been passed there are no records of them: made-up ones, for this rehearsal only."""
    for test, path in flash.PASSED.items():
        if not path.is_file():
            flash.PASSED[test] = Path(folder) / f'{test}.json'
            flash.PASSED[test].write_text(json.dumps(dict(test=test, label='真机', result='PASS: made up', image_sha256=bp.IMAGE_SHA)))
            print('no field record yet, a made-up one is used:', test)


bp, restore, flash = (importlib.import_module(n) for n in ('boot_partition', 'restore', 'flash'))
BACKUP = bp.BACKUP.read_bytes()
FOURTH, FULL = (p.read_bytes().ljust(bp.SIZE, b'\0') for p in (bp.FOURTH, bp.IMAGE))

if __name__ == '__main__':
    os.environ.pop('ADB_SERVER_SOCKET', None)
    sys.exit(main())

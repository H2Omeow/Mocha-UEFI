#!/usr/bin/python3 -B
"""Read from the tablet's Android what the merged boot image needs (../handoff-probe/README.md). Read only.

Nothing is written, installed, changed or restarted on the tablet; WORDS, FIND, SUM and COPY below are all the
commands that run there. --words and --copy need the owner's consent in chat for the connection, and the tablet has
to be in Android (with --recovery in the recovery system), not in fastboot.

--words        14 PMC scratch words (the ones ../handoff-probe showed), four PMC registers and the time Android
               started; saved create-only as ../<time>-android-scratch.json
--recovery     with --words: the tablet is in the recovery system (TWRP) instead, saved as -recovery-scratch.json
--compare A B  host only: a file from Android and one from the recovery system it was restarted to. Words that are
               equal survive the reset, and nothing on the way writes them. A plain restart of Android cannot tell:
               it goes through the power chip and cuts the power (README.md)
--copy DIR     the boot partition to DIR/boot.img: create-only, outside the project, read-only afterwards. The
               partition's SHA-256 is taken on the tablet before and after and must equal the file's. Partition
               names and sizes and the RAM disk range go to ../<time>-android-boot-partition.json
--self-test    host only, with a made-up adb
"""
import argparse
import contextlib
import hashlib
import io
import json
from datetime import datetime
from pathlib import Path
import re
import shlex
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SERIAL = 'YOUR_SERIAL'
KERNEL = '3.10.108_SmokeR24.1-V3.5.3'
PMC = 0x7000e400
REGS = {'CNTRL': 0x000, 'SCRATCH0': 0x050, 'SENSOR_CTRL': 0x1b0, 'RST_STATUS': 0x1b4}
SCRATCH = {'34': 0x124, '43': 0x22c, '49': 0x244, '52': 0x250, '53': 0x254, '109': 0x6d4, '110': 0x6d8, '111': 0x6dc,
           '112': 0x6e0, '113': 0x6e4, '114': 0x6e8, '115': 0x6ec, '118': 0x6f8, '119': 0x6fc}
AT = {PMC + o: n for n, o in {**REGS, **SCRATCH}.items()}
# busybox devmem opens /dev/mem read-only when no value is given
WORDS = ('cat /proc/version; grep btime /proc/stat; for a in %s; do echo reg $a $(/data/adb/magisk/busybox devmem $a 32); done'
         % ' '.join('0x%x' % a for a in AT))
FIND = ('cat /proc/version; ls -l /dev/block/platform/*/by-name /dev/block/platform/*/*/by-name /dev/block/by-name 2>/dev/null; '
        'grep . /sys/class/block/mmcblk0p*/size; for p in start end; do echo initrd $p '
        '$(od -An -v -tx1 /proc/device-tree/chosen/linux,initrd-$p); done')
SUM = 'sha256sum %s'
COPY = 'dd if=%s bs=1048576 2>/dev/null'


def need(ok, message):
    if not ok:
        raise SystemExit('STOP: ' + message.replace(SERIAL, '<serial>'))


class Adb:
    def __init__(self, recovery=False):
        self.recovery = recovery

    def shell(self, script):
        return script if self.recovery else 'su -c ' + shlex.quote(script)      # the recovery system's shell is root

    def state(self):
        out = subprocess.run(['adb', 'devices'], capture_output=True, text=True, timeout=20).stdout
        return dict(l.split('\t')[:2] for l in out.splitlines() if '\t' in l).get(SERIAL)

    def text(self, script):
        r = subprocess.run(['adb', '-s', SERIAL, 'shell', self.shell(script)], capture_output=True, text=True, timeout=60)
        need(r.stdout, 'no answer from the tablet: ' + r.stderr[:200])
        return r.stdout

    def stream(self, script, f):
        # not exec-out: through su it has a terminal here, which turns every \n into \r\n
        return subprocess.run(['adb', '-s', SERIAL, 'shell', '-T', self.shell(script)],
                              stdin=subprocess.DEVNULL, stdout=f, timeout=60).returncode


def ready(adb):
    state = adb.state()
    if adb.recovery:
        return need(state == 'recovery', f'the tablet is not in the recovery system (adb state: {state})')
    need(state == 'device', f'the tablet is not in Android with USB debugging on (adb state: {state})')


def save(folder, suffix, record, now):
    path = folder / (now.strftime('%Y-%m-%dT%H%M%S%z') + suffix)
    with path.open('x') as f:
        f.write(json.dumps(record, ensure_ascii=False, indent=1) + '\n')
    print('saved', path.name)
    return path


def words(adb, folder, now):
    ready(adb)
    out = adb.text(WORDS)
    kernel = re.search(r'^Linux version (\S+)', out, re.M)
    need(kernel and (adb.recovery or kernel[1] == KERNEL), 'not the kernel recorded for this tablet')
    got = {AT[int(a, 16)]: int(v, 16) for a, v in re.findall(r'^reg (0x\w+) (0x[0-9A-Fa-f]{8})\s*$', out, re.M)}
    need(list(got) == list(AT.values()), f'{len(got)} of {len(AT)} registers read')
    btime = int(re.search(r'^btime (\d+)', out, re.M)[1])
    system = 'recovery' if adb.recovery else 'android'
    record = dict(kind='field', label='真机', source='boot-merge/read_android.py --words', writes_to_tablet='none',
                  system=system, kernel=kernel[1], read_at=now.isoformat(timespec='seconds'), started=datetime.fromtimestamp(btime).astimezone().isoformat(),
                  btime=btime, registers={n: '%08x' % got[n] for n in REGS}, scratch={n: '%08x' % got[n] for n in SCRATCH})
    print(system, kernel[1], 'started', record['started'], record['registers'])
    return save(folder, f'-{system}-scratch.json', record, now)


def compare(a, b):
    """The words of b that are as in a; None if the two files cannot answer the question.

    Nobody seems to write these words: they hold what the chip wakes up with, and after a power cut that is nearly the
    same again (31 of 448 bits changed between two starts on 2026-12-23, one word of 14 equal by chance). So a few
    equal words count only if RST_STATUS names a reset.
    """
    a, b = (json.loads(Path(p).read_text()) for p in (a, b))
    need(b.get('system') == 'recovery' != a.get('system') or b['btime'] > a['btime'] + 60,
         'no restart between the two files (or given in the wrong order)')
    bits = {n: bin(int(a['scratch'][n], 16) ^ int(b['scratch'][n], 16)).count('1') for n in SCRATCH}
    kept = [n for n in SCRATCH if not bits[n]]
    zero = [n for n in SCRATCH if n not in kept and not int(b['scratch'][n], 16)]
    print('kept:', ' '.join(kept) or 'none', '| cleared:', ' '.join(zero) or 'none', '| other value:',
          ' '.join(n for n in SCRATCH if n not in kept + zero) or 'none', '| bits changed:', sum(bits.values()), 'of',
          32 * len(SCRATCH), '| RST_STATUS', b['registers']['RST_STATUS'])
    if len(kept) < 10 and not int(b['registers']['RST_STATUS'], 16) & 7:
        print('no verdict: the second start looks like a power-on, not a reset')
        return None
    blank = [n for n in kept if not int(a['scratch'][n], 16)]
    if blank:
        print('no verdict on', ' '.join(blank), '(0 both times)')
    return [n for n in kept if n not in blank]


def header(data):
    need(data[:8] == b'ANDROID!', 'the partition does not start with an Android boot image')
    v = struct.unpack('<10I', data[8:48])
    h = dict(zip(('kernel_size', 'kernel_addr', 'ramdisk_size', 'ramdisk_addr', 'second_size', 'second_addr', 'tags_addr',
                  'page_size', 'tree_size', 'os_version'), v))
    page = h['page_size']
    need(page in (2048, 4096, 8192, 16384), 'page size')
    h['image_bytes'] = page + sum((h[k] + page - 1) // page * page for k in ('kernel_size', 'ramdisk_size', 'second_size', 'tree_size'))
    h['command_line'] = data[64:576].split(b'\0')[0].decode('ascii', 'replace').replace(SERIAL, '<serial>')
    return h


def copy(adb, target, folder, now):
    target = Path(target).expanduser().resolve()
    need(target != ROOT and ROOT not in target.parents, 'the copy must be outside the project')
    image, part = target / 'boot.img', target / 'boot.img.part'
    need(not image.exists() and not part.exists(), 'there is a copy already: ' + str(image))
    ready(adb)
    out = adb.text(FIND)
    need(KERNEL in out, 'not the kernel recorded for this tablet')
    names = dict(re.findall(r'(\S+) -> (/dev/block/mmcblk0p\d+)\s*$', out, re.M))
    sizes = {'/dev/block/' + n: 512 * int(s) for n, s in re.findall(r'block/(mmcblk0p\d+)/size:(\d+)', out)}
    boot = {names[n] for n in ('LNX', 'boot') if n in names}
    need(len(boot) == 1, f'boot partition not clear, names: {sorted(names)}')
    dev = boot.pop()
    need(dev in sizes and 1 << 20 <= sizes[dev] <= 64 << 20, f'size of {dev}: {sizes.get(dev)}')
    before = adb.text(SUM % dev).split()[0]
    target.mkdir(parents=True, exist_ok=True)
    try:
        with part.open('xb') as f:
            rc = adb.stream(COPY % dev, f)
        data = part.read_bytes()
        after = adb.text(SUM % dev).split()[0]
        mine = hashlib.sha256(data).hexdigest()
        need(rc == 0 and len(data) == sizes[dev] and mine == before == after,
             f'copy differs: {len(data)} of {sizes[dev]} bytes, {mine[:12]} here, {before[:12]} {after[:12]} on the tablet')
        h = header(data)
        need(h['image_bytes'] <= len(data), 'the image in the partition is longer than the partition')
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    part.chmod(0o444)
    part.rename(image)
    initrd = {k: '0x' + v.replace(' ', '') for k, v in re.findall(r'^initrd (\w+) ([0-9a-f ]+?)\s*$', out, re.M)}
    print(f'copied {dev}: {len(data)} bytes, sha256 {mine}, same on the tablet before and after')
    print('header', h)
    save(folder, '-android-boot-partition.json', dict(
        kind='field', label='真机', source='boot-merge/read_android.py --copy', writes_to_tablet='none',
        read_at=now.isoformat(timespec='seconds'), device=dev, bytes=len(data), sha256=mine, copy=str(image),
        header=h, initrd_in_running_tree=initrd, partitions={n: dict(device=d, bytes=sizes.get(d)) for n, d in sorted(names.items())}), now)
    return image


def self_test():
    page = struct.pack('<8s10I', b'ANDROID!', 5000, 1, 3000, 2, 0, 3, 4, 2048, 0, 0).ljust(64, b'\0') + b'vpr_resize'
    good = page.ljust(1 << 20, b'\0') + bytes(range(256)) * 4096
    base = {n: 0x1000 + i for i, n in enumerate(AT.values())}

    class Fake:
        mode, version, values, btime, recovery = 'device', KERNEL, base, 1000, False
        listing = 'lrwxrwxrwx root root LNX -> /dev/block/mmcblk0p2\nlrwxrwxrwx root root SOS -> /dev/block/mmcblk0p1\n'
        data, partition, rc, log = good, good, 0, []

        def state(self):
            return self.mode

        def text(self, script):
            self.log.append(script)
            if script.startswith('sha256sum'):
                return hashlib.sha256(self.partition).hexdigest() + '  x\n'
            if script == FIND:
                return (f'Linux version {self.version}\n{self.listing}/sys/class/block/mmcblk0p2/size:{len(good) // 512}\n'
                        'initrd start 82 00 00 00\ninitrd end 82 50 00 00\n')
            return f'Linux version {self.version}\nbtime {self.btime}\n' + ''.join(
                'reg 0x%x 0x%08X\n' % (a, self.values[n]) for a, n in AT.items() if n in self.values)

        def stream(self, script, f):
            self.log.append(script)
            f.write(self.data)
            return self.rc

    now, done = datetime.now().astimezone(), []

    def fake(**k):
        return type('Fake', (Fake,), dict(k, log=[]))()

    def case(name, want, f):
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                got = f()
            stop = None
        except SystemExit as e:
            got, stop = None, str(e)
        ok = want(got, stop, out.getvalue()) if callable(want) else bool(stop) and want in stop
        done.append(ok)
        print('ok  ' if ok else 'FAIL', name, '|', stop or got)

    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)

        def folder(n):
            (t / n).mkdir()
            return t / n
        a = words(fake(), folder('a'), now)

        def second(n, **k):
            return words(fake(**{'btime': 5000, **k}), folder(n), now)
        everything = list(SCRATCH)
        reset = dict(base, RST_STATUS=3)
        case('all words kept', lambda g, s, o: g == everything, lambda: compare(a, second('b', values=reset)))
        case('one word changed', lambda g, s, o: g == everything[1:], lambda: compare(a, second('c', values=dict(reset, **{'34': 9}))))
        case('all cleared', lambda g, s, o: g == [] and 'cleared: 34' in o,
             lambda: compare(a, second('d', values={**{n: 0 for n in base}, 'RST_STATUS': 3})))
        case('power was cut', lambda g, s, o: g is None and 'no verdict' in o,
             lambda: compare(a, second('e', values={**{n: v ^ 77 for n, v in base.items()}, 'RST_STATUS': 0})))
        case('power was cut, one word equal by chance', lambda g, s, o: g is None and 'kept: 34 |' in o and 'no verdict' in o,
             lambda: compare(a, second('m', values={**base, 'RST_STATUS': 0, **{n: base[n] ^ 1 << i for i, n in enumerate(SCRATCH) if i}})))
        case('all words kept, no reset named', lambda g, s, o: g == everything, lambda: compare(a, second('n', values=dict(base, RST_STATUS=0))))
        case('no restart between', 'no restart', lambda: compare(a, second('f', btime=1000)))
        case('wrong order', 'no restart', lambda: compare(second('g'), a))
        twrp = dict(mode='recovery', recovery=True, version='3.10.40-other', btime=7)
        case('recovery system, all words kept', lambda g, s, o: g == everything and '-recovery-scratch.json' in o,
             lambda: compare(a, second('o', **twrp, values=reset)))
        case('recovery system after a power cut', lambda g, s, o: g is None and 'no verdict' in o,
             lambda: compare(a, second('p', **twrp, values={**base, 'RST_STATUS': 0, **{n: base[n] ^ 1 << i for i, n in enumerate(SCRATCH) if i}})))
        case('recovery asked, tablet in Android', 'not in the recovery', lambda: words(fake(recovery=True), folder('q'), now))
        case('Android asked, tablet in recovery', 'not in Android', lambda: words(fake(mode='recovery'), folder('r'), now))
        case('root only through su in Android', lambda g, s, o: g, lambda: (Adb().shell('x y'), Adb(True).shell('x y')) == ("su -c 'x y'", 'x y'))
        case('tablet in fastboot', 'not in Android', lambda: words(fake(mode=None), folder('h'), now))
        case('not authorised', 'not in Android', lambda: words(fake(mode='unauthorized'), folder('i'), now))
        case('other kernel', 'kernel', lambda: words(fake(version='4.4'), folder('j'), now))
        case('a register missing', '17 of 18', lambda: words(fake(values={n: v for n, v in base.items() if n != '53'}), folder('k'), now))
        d = fake()
        case('copy', lambda g, s, o: g and g.read_bytes() == good and g.stat().st_mode & 0o222 == 0 and 'vpr_resize' in o,
             lambda: copy(d, t / 'out1', folder('l'), now))
        case('only the listed commands', lambda g, s, o: g, lambda: d.log == [
            FIND, SUM % '/dev/block/mmcblk0p2', COPY % '/dev/block/mmcblk0p2', SUM % '/dev/block/mmcblk0p2'])
        case('second copy to the same place', 'already', lambda: copy(fake(), t / 'out1', t, now))
        case('inside the project', 'outside the project', lambda: copy(fake(), HERE / 'x', t, now))
        for name, k in (('cut short', dict(data=good[:-512])), ('one bit wrong', dict(data=good[:-1] + b'\x7f')), ('dd failed', dict(rc=1)),
                        ('line ends rewritten', dict(data=good.replace(b'\n', b'\r\n')))):
            case(name, 'copy differs', lambda: copy(fake(**k), t / name, t, now))
        case('not a boot image', 'Android boot image', lambda: copy(fake(data=bytes(len(good)), partition=bytes(len(good))), t / 'out5', t, now))
        case('no boot partition', 'not clear', lambda: copy(fake(listing='x SOS -> /dev/block/mmcblk0p1\n'), t / 'out6', t, now))
        case('nothing left behind by failures', lambda g, s, o: g, lambda: sorted(p.name for p in t.rglob('boot.img*')) == ['boot.img'])
    print(f'{sum(done)} of {len(done)} as expected')
    return all(done)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    m = ap.add_mutually_exclusive_group(required=True)
    m.add_argument('--words', action='store_true')
    m.add_argument('--compare', nargs=2, metavar=('A', 'B'))
    m.add_argument('--copy', metavar='DIR')
    m.add_argument('--self-test', action='store_true')
    ap.add_argument('--recovery', action='store_true')
    a = ap.parse_args()
    need(a.words or not a.recovery, '--recovery goes with --words')
    now = datetime.now().astimezone()
    if a.self_test:
        sys.exit(not self_test())
    if a.compare:
        print('usable for the marker:', ' '.join(compare(*a.compare) or []) or 'none')
    elif a.words:
        words(Adb(a.recovery), HERE.parent, now)
    else:
        copy(Adb(), a.copy, HERE.parent, now)


if __name__ == '__main__':
    main()

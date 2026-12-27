#!/usr/bin/python3 -B
"""What must not go wrong when a card is written.  check.py PACKAGE [names …]

PACKAGE: 刷机包/ or a small one (mini.py). Everything happens on plain files in memory; no card, no root. The names pick single tests."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_card
w = fake_card.writer
CARD = 62_534_975_488


def expect(ok, what):
    if not ok:
        raise AssertionError(what)


@contextlib.contextmanager
def card(size=CARD, old=b'the old card'):
    with tempfile.TemporaryDirectory(prefix='mocha-flash-check-', dir='/dev/shm') as tmp:
        p = Path(tmp) / 'card.raw'
        with open(p, 'wb') as f:
            f.write(old)
            f.truncate(size)
        yield p


def fails(package, target, words, **kw):
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        try:
            w.flash(package, target, 32, kw.get('data', False))
        except w.Stop as e:
            expect(words in str(e), f'another reason: {e}')
            return [json.loads(x) for x in said.getvalue().splitlines() if x.startswith('{')]
    raise AssertionError('it did not notice: ' + words)


def no_table(p):
    r = subprocess.run(['sfdisk', '--json', str(p)], capture_output=True)
    return r.returncode != 0


# ---- refused before anything is written ------------------------------------------------------------------
def damaged_package(package):
    with tempfile.TemporaryDirectory(prefix='mocha-flash-check-', dir='/dev/shm') as tmp, card() as p:
        copy = Path(tmp) / 'package'
        for name in w.package(package)['files']:
            (copy / name).parent.mkdir(parents=True, exist_ok=True)
            os.symlink(package / name, copy / name)
        shutil.copyfile(package / '系统/package.json', copy / '系统/package.json')
        bad = copy / '系统/capture.ini'
        data = bytearray(bad.read_bytes())
        data[0] ^= 1
        bad.unlink()
        bad.write_bytes(data)
        fails(copy, fake_card.FakeCard(p), '坏了')
        bad.unlink()
        fails(copy, fake_card.FakeCard(p), '不完整')
        expect(p.read_bytes()[:12] == b'the old card' if p.stat().st_size < 1 << 20 else open(p, 'rb').read(12) == b'the old card', 'the card was touched')


# ---- noticed when the card is read back ------------------------------------------------------------------
class Bad(fake_card.FakeCard):
    """A card that keeps one byte wrong"""
    spot = None

    def forget(self):
        super().forget()
        byte = os.pread(self.fd, 1, self.spot)
        os.pwrite(self.fd, bytes([byte[0] ^ 1]), self.spot)


def bad_boot_partition(package):
    with card() as p:
        Bad.spot = w.ESP_AT + 5000
        fails(package, Bad(p), '启动分区')
        expect(no_table(p), 'there is a partition table')


def bad_file(package):
    """One bit in the middle of one file"""
    tools = package / '程序/tools'
    ask = lambda *a: subprocess.run([str(tools / 'wimlib-imagex'), *a], capture_output=True, check=True, env={'PATH': w.PATH, 'LD_LIBRARY_PATH': str(tools)}).stdout
    wim = str(package / '系统/windows.wim')
    for name in ask('dir', wim, '1').decode().splitlines()[1:]:
        r = subprocess.run([str(tools / 'wimlib-imagex'), 'extract', wim, '1', name, '--to-stdout'], capture_output=True, env={'PATH': w.PATH, 'LD_LIBRARY_PATH': str(tools)})
        if r.returncode == 0 and len(r.stdout) >= 16384 and len(set(r.stdout[8192:12288])) > 100:
            block = r.stdout[8192:12288]
            break
    else:
        raise AssertionError('no file of some size in the package')

    class Rot(fake_card.FakeCard):
        spots = 0

        def forget(self):
            super().forget()
            at = w.WINDOWS_AT
            while True:
                try:
                    at = os.lseek(self.fd, at, os.SEEK_DATA)
                except OSError:
                    break
                got = os.pread(self.fd, 4 << 20, at)
                hit = got.find(block)
                if hit >= 0:
                    os.pwrite(self.fd, bytes([block[99] ^ 1]), at + hit + 99)
                    Rot.spots += 1
                    break
                at += len(got) - 4096 if len(got) > 8192 else 4096
    with card() as p:
        said = fails(package, Rot(p), '不一样')
        expect(Rot.spots == 1, 'the test did not find the file on the card')
        expect(any(x.get('card_is_empty') for x in said), 'it does not say that the card is empty now')
        expect(no_table(p), 'there is a partition table')


def bad_index(package):
    """The list of the files is damaged (the first records of the MFT)"""
    with card() as p:
        class Rot(fake_card.FakeCard):
            def forget(self):
                super().forget()
                boot = os.pread(self.fd, 512, w.WINDOWS_AT)
                at = w.WINDOWS_AT + int.from_bytes(boot[48:56], 'little') * int.from_bytes(boot[11:13], 'little') * boot[13]
                expect(os.pread(self.fd, 4, at) == b'FILE', 'no MFT there')
                os.pwrite(self.fd, bytes(4096), at)
        fails(package, Rot(p), '请换一张卡')
        expect(no_table(p), 'there is a partition table')


def stopped(package):
    with card() as p:
        class Slow(fake_card.FakeCard):
            def part(self, *a, **kw):
                w.stopped.set()
                return super().part(*a, **kw)
        try:
            fails(package, Slow(p), '停止')
        finally:
            w.stopped.clear()
        expect(no_table(p), 'there is a partition table')


# ---- which disks ----------------------------------------------------------------------------------------
def disks(_):
    with tempfile.TemporaryDirectory(prefix='mocha-flash-check-', dir='/dev/shm') as tmp:
        tmp = Path(tmp)

        def disk(name, where, **attrs):
            real = tmp / 'devices' / where / name
            (real / 'device').mkdir(parents=True)
            (real / 'queue').mkdir()
            (real / 'holders').mkdir()
            for k, v in {**dict(size=CARD // 512, diskseq=7, removable=1, ro=0, dev='250:0'), **attrs}.items():
                k = {'type': 'device/type', 'block': 'queue/logical_block_size'}.get(k, k)
                (real / k).write_text(f'{v}\n')
            if 'block' not in attrs:
                (real / 'queue/logical_block_size').write_text('512\n')
            (tmp / 'class').mkdir(exist_ok=True)
            os.symlink(real, tmp / 'class' / name)
            return w.look(name, tmp / 'class')['why_not']
        usb = 'pci0/usb2/2-1'
        expect(disk('sdx', usb) is None, 'a card in a USB reader')
        expect(disk('mmcblk7', 'pci0/mmc0', removable=0, type='SD') is None, 'a card in a slot')
        expect(disk('mmcblk8', 'pci0/mmc1', removable=0, type='MMC'), 'soldered storage of a computer')
        expect(disk('sdy', usb, removable=0), 'a hard disk at USB')
        expect(disk('sdz', 'pci0/ata1'), 'a disk of the computer')
        expect(disk('nvme0n1', usb), 'a name that is no card')
        expect('太小' in disk('sdaa', usb, size=(8 << 30) // 512), 'a card of 8 GB')
        expect('写保护' in disk('sdab', usb, ro=1), 'a locked card')
        expect('没有卡' in disk('sdac', usb, size=0), 'an empty reader')
        expect(disk('sdad', usb, block=4096), 'big sectors')
        root = os.stat('/').st_dev
        expect('系统' in disk('sdae', usb, dev=f'{os.major(root)}:{os.minor(root)}'), 'the disk with the running system, even at USB')
        (tmp / 'devices' / usb / 'sdaf').mkdir(parents=True, exist_ok=True)
        shutil.rmtree(tmp / 'devices' / usb / 'sdaf')
        disk('sdaf', usb)
        (tmp / 'devices' / usb / 'sdaf/holders/dm-0').write_text('')
        expect('正在用' in w.look('sdaf', tmp / 'class')['why_not'], 'a disk with something on top of it')
        c = w.Card('sdx', '7', CARD)
        real = w.look
        w.look = lambda name: real(name, tmp / 'class')
        try:
            c.check()
            for seq, size in (('8', CARD), ('7', CARD - 512)):
                try:
                    w.Card('sdx', seq, size).check()
                except w.Stop as e:
                    expect('卡换过了' in str(e), str(e))
                else:
                    raise AssertionError('a card that was changed meanwhile')
        finally:
            w.look = real
    here = {os.path.basename(p) for d in ('/', '/home') for p in [subprocess.run(['findmnt', '-no', 'SOURCE', d], capture_output=True, text=True).stdout.strip().rstrip('0123456789')]}
    expect(not here & {d['name'] for d in w.cards()}, 'the disks of this computer are in the list')


def layouts(_):
    n = 0
    for size in [*range(14 * w.GIB, 20 * w.GIB, 777 << 20), *range(20 * w.GIB, 600 * w.GIB, 13 * w.GIB + 512), CARD]:
        size = size // 512 * 512
        for data in (False, True):
            for c in (13, 16, 32, 100, 512):
                try:
                    parts = list(w.layout(size, c, data).values())
                except w.Stop:
                    expect(data, f'no room on a card of {size} bytes')
                    continue
                n += 1
                end = w.MIB
                for a, b in parts:
                    expect(a == end and a % w.MIB == 0 and b > 0 and b % w.MIB == 0, 'gap, overlap or not aligned')
                    end = a + b
                expect(size - 34 * 512 >= end > size - 3 * w.MIB, 'beyond the end, or much is left')
                expect(parts[2][1] >= w.C_MIN * w.GIB - w.WINDOWS_AT, 'C: is too small')
    expect(n > 100, 'hardly anything was tried')


TESTS = dict(damaged_package=damaged_package, bad_boot_partition=bad_boot_partition, bad_file=bad_file, bad_index=bad_index, stopped=stopped, disks=disks, layouts=layouts)


def main():
    package, names = Path(sys.argv[1]).resolve(), sys.argv[2:] or list(TESTS)
    if len(names) > 1:                                                  # each in a process of its own, at the same time
        begun = time.time()
        todo = {n: subprocess.Popen([sys.executable, '-B', __file__, str(package), n], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for n in names}
        out = {n: (p.communicate()[0], p.returncode) for n, p in todo.items()}
        for n, (text, code) in out.items():
            print('FAIL' if code else 'ok  ', n, '' if not code else '\n' + text[-1500:])
        print(f'{sum(not c for _, c in out.values())} of {len(out)} in {time.time() - begun:.0f} s')
        sys.exit(any(c for _, c in out.values()))
    TESTS[names[0]](package)


main()

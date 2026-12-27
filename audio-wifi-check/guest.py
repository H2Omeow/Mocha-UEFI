#!/usr/bin/env python3
"""Boot the recovered Enterprise RAW through a fresh QCOW2. All sockets are local."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = ROOT / 'build/windows-avwifi-15035/check'
BASE = Path('/var/tmp/mocha-desktop-card-capacity-o7eqx07q/enterprise-15035-desktop-62534975488.raw')
BOARD = ROOT / 'build/mocha15035-storage/pio-1m/enterprise-fixed-driver/board-2g'
MODEL = BOARD / 'model/qemu-system-arm'
FW = BOARD / 'firmware/sd-2g-board.bin'
SYS = ROOT / '.deps/qemu/sysroot/usr'
IMG = ROOT / 'build/win15035-qemu/qcow-tools/qemu-img'
ENV = dict(os.environ, LD_LIBRARY_PATH=f'{SYS}/lib/x86_64-linux-gnu:{SYS}/lib', LC_ALL='C')
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from qemu_full_windows import Monitor, stop


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + chr(10))


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def stamp(s):
    return dict(device=s.st_dev, inode=s.st_ino, size=s.st_size, mode=oct(stat.S_IMODE(s.st_mode)),
                mtime_ns=s.st_mtime_ns, ctime_ns=s.st_ctime_ns)


def connect(path, vm):
    sock = socket.socket(socket.AF_UNIX)
    for _ in range(180):
        try:
            sock.connect(path)
            sock.settimeout(180)
            return sock
        except (FileNotFoundError, ConnectionRefusedError):
            if vm.poll() is not None:
                break
            time.sleep(0.2)
    sock.close()
    raise RuntimeError('Local QMP socket unavailable, see qemu.log')


def boot(icount, seconds, package=None, resume=None):
    OUT.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='enterprise-', dir=OUT))
    print(work, flush=True)
    os.chdir(work)
    fd = os.open(BASE, os.O_RDONLY | os.O_NOFOLLOW)
    original = os.fstat(fd)
    if not stat.S_ISREG(original.st_mode) or original.st_size != 62534975488 or original.st_mode & 0o222:
        raise ValueError('Expected the retained read-only regular Enterprise RAW')
    model_sha = digest(MODEL)
    firmware_sha = digest(FW)
    if model_sha != '1b58a3f41863d1415181059fd2117bc910d5e7c6521765f21c7049d325139d41' or firmware_sha != '95a339d104d3c2ce1902917e0b1b736c0b317ad185f0726dca8bfd0e915ca7fe':
        raise ValueError('Board model or firmware differs from the desktop boot record')
    child = work / 'guest.qcow2'
    previous_fd = None
    previous_stamp = None
    backing = BASE
    if resume:
        if resume.parent != OUT.resolve() or not resume.name.startswith('enterprise-'):
            raise ValueError('Expected a finished run created under this probe evidence directory')
        saved = json.loads((resume/'boot.json').read_bytes())
        if saved.get('base_after') != stamp(original) or saved.get('model_sha256') != model_sha or saved.get('firmware_sha256') != firmware_sha or saved.get('resume'):
            raise ValueError('Prior run is active, changed, or has a different backing chain')
        backing = resume/'guest.qcow2'
        previous_fd = os.open(backing,os.O_RDONLY|os.O_NOFOLLOW)
        previous_stamp = stamp(os.fstat(previous_fd))
        if not stat.S_ISREG(os.fstat(previous_fd).st_mode): raise ValueError('Expected ordinary previous QCOW2 file')
    subprocess.run([IMG, 'create', '-q', '-f', 'qcow2', '-F', 'qcow2' if resume else 'raw', '-b', backing, child], env=ENV, check=True)
    nodes = [dict(driver='file', filename=f'/proc/self/fd/{fd}', locking='on', **{'node-name':'base-file','read-only':True}),
             dict(driver='raw', file='base-file', **{'node-name':'base','read-only':True}),
             dict(driver='file', filename=str(child), locking='on', **{'node-name':'child-file'}),
             dict(driver='qcow2', file='child-file', backing='previous' if resume else 'base', **{'node-name':'guest'})]
    if resume:
        nodes[2:2] = [dict(driver='file',filename=f'/proc/self/fd/{previous_fd}',locking='on',**{'node-name':'previous-file','read-only':True}),
                      dict(driver='qcow2',file='previous-file',backing='base',**{'node-name':'previous','read-only':True})]
    args = [str(MODEL), '-L', str(SYS/'share/qemu'), '-name', 'Mocha-15035-AVW', '-M',
            'virt,gic-version=2,highmem=off,secure=on,lab-sdhci=on,lab-sdhci-split-ram=on',
            '-cpu','cortex-a15','-accel','tcg','-m','2048M','-smp','1','-nodefaults','-nic','none',
            '-display','none','-monitor','none','-no-reboot','-S','-qmp','unix:qmp,server=on,wait=off',
            '-serial','file:serial.log','-rtc','base=2026-11-26T22:40:13,clock=vm',
            '-global','generic-sdhci.x-wp-pin-low=on','-global','generic-sdhci.sd-spec-version=3',
            '-global','generic-sdhci.capareg=0x376cd080','-global','generic-sdhci.x-lab-tegra124-compat=on',
            '-device','bochs-display,romfile=,addr=1','-device','usb-ehci,id=ehci,addr=2',
            '-device','usb-kbd,bus=ehci.0,port=1,usb_version=2','-device',f'loader,file={FW},addr=0x40200000,cpu-num=0,force-raw=on']
    if icount is not None:
        args += ['-icount', f'shift={icount},align=off,sleep=off']
    for node in nodes:
        args += ['-blockdev', json.dumps(node)]
    args += ['-device','sd-card,id=clientcard,bus=sd-bus,drive=guest,x-exact-csd-v2-size=on']
    receipt = dict(base=str(BASE), base_before=stamp(original), model_sha256=model_sha,
                   firmware_sha256=firmware_sha, resume=str(resume) if resume else None, previous_before=previous_stamp, argv=args, started_unix=time.time())
    save(work/'boot.json', receipt)
    begin = time.monotonic()
    vm = None
    try:
        with (work/'qemu.log').open('xb') as log:
            vm = subprocess.Popen(args, env=ENV, stdin=subprocess.DEVNULL, stdout=log, stderr=log, pass_fds=(fd,previous_fd) if resume else (fd,))
            with connect('qmp', vm) as sock:
                mon = Monitor(sock)
                block = mon.call('query-named-block-nodes')
                save(work/'block-before.json', block)
                modes = {node['node-name']:node['ro'] for node in block}
                expected = {'base-file':True,'base':True,'child-file':False,'guest':False}
                if resume: expected.update({'previous-file':True,'previous':True})
                if modes != expected:
                    raise ValueError(f'Unexpected block wiring {modes}')
                # Attach the prepared USB while the virtual CPU is paused. Firmware EHCI discovery can hold the QMP loop busy during boot.
                while not ((OUT/'AvCheck.exe').is_file() and (HERE/'exercise.py').is_file()):
                    if vm.poll() is not None or time.monotonic()-begin >= seconds:
                        raise RuntimeError('Guest or build wait ended before a probe was ready')
                    time.sleep(2)
                from exercise import attach, exercise
                token = attach(mon,work,package)
                mon.call('cont')
                print('Windows cold boot running on the private child with its transfer volume attached', flush=True)
                receipt['guest'] = exercise(mon, work, begin, seconds, vm, token)
                try:
                    mon.call('quit')
                except EOFError:
                    pass
                vm.wait(timeout=20)
    finally:
        stop(vm)
        receipt.update(base_after=stamp(os.fstat(fd)), seconds=round(time.monotonic()-begin,3),
                       qemu_exit=vm.returncode if vm else None, private_allocated=child.stat().st_blocks*512)
        os.close(fd)
        if previous_fd is not None:
            receipt['previous_after']=stamp(os.fstat(previous_fd)); os.close(previous_fd)
        save(work/'boot.json', receipt)
    if receipt['base_before'] != receipt['base_after'] or receipt.get('previous_before') != receipt.get('previous_after'):
        raise RuntimeError('Base identity changed during private boot')
    from exercise import collect
    return collect(work)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--seconds', type=int, default=7200)
    p.add_argument('--icount', type=int, choices=range(0,8))
    p.add_argument('--resume-run',type=Path,help='read a stopped single-layer run from this check directory as another immutable backing')
    p.add_argument('--package',type=Path,help='signed local release ZIP to exercise on this fresh Windows child')
    p.add_argument('--package-sha256',help='expected SHA-256 of that exact ZIP')
    a = p.parse_args()
    if bool(a.package)!=bool(a.package_sha256): p.error('Supply both --package and --package-sha256')
    package=(a.package.resolve(strict=True),a.package_sha256.lower()) if a.package else None
    if package and digest(package[0])!=package[1]: p.error('Signed release ZIP hash mismatch')
    sys.exit(boot(a.icount, a.seconds, package, a.resume_run.resolve(strict=True) if a.resume_run else None))

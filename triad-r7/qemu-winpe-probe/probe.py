#!/usr/bin/python3
"""Boot a stock ARM32 15035 recovery disk in a new, disposable, isolated QEMU."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEPS = ROOT / '.deps'
FIELD = ROOT / 'build/windows-triad-r7/ram-passive-audio-trace-1/mocha-triad-passive-audio-trace-1.img'
MEDIA = DEPS / 'windows-media/15035-arm32'
USR = DEPS / 'qemu/sysroot/usr'
FW = DEPS / 'qemu-efi-arm/sysroot/usr/share/AAVMF'
MTOOLS = DEPS / 'windows-tools/sysroot/usr/bin'
WUSR = DEPS / 'windows-tools/wimlib-noble-1.14.4/sysroot/usr'
WIM = MEDIA / 'recovery/winre.wim'
QEMU = USR / 'bin/qemu-system-arm'
PINS = {
    FIELD: 'bf0fed46dcaf612733aa87ee707597b04c0d4c339d424b82d9b341f69f585390',
    WIM: '8739bb021e28e00d3069192eb37385c9475d3d9153718c187f90f3a48d3adbf1',
    MEDIA/'efi/boot/bootarm.efi': '38d4fe1e8b1824eeaee35a70fd993cefbdf1cb05ee6601a0534694544d5ac242',
    MEDIA/'efi/microsoft/boot/bcd': '8d847b9ae15582b14f307571d9509ad923127e02534f95b9ffcb6b21326e35b7',
    MEDIA/'boot/boot.sdi': 'cd2c00ce027687ce4a8bdc967f26a8ab82f651c9becd703658ba282ec49702bd',
    MEDIA/'bootmgr.efi': '507e324a66e018a4fe7862a50ca3c6c3955270b2aaa077eb056399777f79867f',
    FW/'AAVMF32_CODE.fd': '106946956c3888f49fb5fe836c8521f471a426b0b7d8be889231aec439fb6661',
    FW/'AAVMF32_VARS.fd': 'b3b855c5a80310168051164986855692d1bdb06e67619856177965cd87c6774f',
}

def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def json_out(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + '\n')


def probe(ram_mib, *, qemu=QEMU, cpu='max', deadline=75):
    if ram_mib not in (1280,2048) or cpu not in ('max', 'cortex-a15') or deadline not in (75,240):
        raise ValueError('Unsupported probe parameters')
    for p, pin in PINS.items():
        if not p.is_file() or sha(p) != pin:
            raise ValueError('Source hash mismatch: ' + str(p))
    with tempfile.TemporaryDirectory(prefix='.work-', dir=HERE) as wd:
        work = Path(wd)
        out = Path(tempfile.mkdtemp(prefix='run-', dir=HERE))
        print('Evidence:', out, flush=True)
        env = {**os.environ, 'TMPDIR': wd, 'HOME': wd, 'XDG_CACHE_HOME': wd, 'LC_ALL': 'C',
               'LD_LIBRARY_PATH': ':'.join(str(p) for p in (USR/'lib/x86_64-linux-gnu',WUSR/'lib/x86_64-linux-gnu',MTOOLS.parent/'lib/x86_64-linux-gnu'))}
        def run(cmd):
            return subprocess.run(list(map(str, cmd)), env=env, cwd=wd, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, check=True, timeout=45).stdout.decode(errors='replace')
        disk = work/'stock.img'
        with disk.open('xb') as f:
            f.truncate(320 << 20)
        run(['/usr/sbin/sgdisk', '--new=1:2048:653311', '--typecode=1:ef00', '--change-name=1:EFI', disk])
        image = str(disk) + '@@1048576'
        run([MTOOLS/'mformat','-i',image,'-T','651264','-F','-v','WINRE15035','::'])
        def mtool(cmd, *args):
            return run([MTOOLS/cmd,'-i',image,*args])
        for name in ['efi','efi/boot','efi/microsoft','efi/microsoft/boot','efi/microsoft/boot/fonts','boot','sources']:
            mtool('mmd','::/'+name)
        members = {k:MEDIA/k for k in ['boot/boot.sdi','bootmgr.efi','efi/boot/bootarm.efi','efi/microsoft/boot/bcd']}
        members['sources/boot.wim'] = WIM
        wimtool = WUSR/'bin/wimlib-imagex'
        info = run([wimtool,'info',WIM,'1']); (out/'winre-info.txt').write_text(info)
        if 'Build:                  15035' not in info or 'Architecture:           ARM' not in info:
            raise ValueError('Wrong WinRE architecture/build')
        run([wimtool,'extract',WIM,'1','/Windows/Boot/Fonts','--dest-dir='+wd,'--no-acls'])
        for path in (work/'Fonts').glob('*.ttf'):
            members['efi/microsoft/boot/fonts/'+path.name] = path
        if not any(k.endswith('wgl4_boot.ttf') for k in members):
            raise ValueError('Missing Windows boot font')
        for name, path in members.items():
            mtool('mcopy',path,'::/'+name)
        # mcopy back only the two branch-defining files; all sources remain read-only.
        for name, ref in [('sources/boot.wim',WIM),('efi/microsoft/boot/bcd',MEDIA/'efi/microsoft/boot/bcd')]:
            readback = work/('readback-'+Path(name).name)
            mtool('mcopy', '::/'+name, readback)
            if sha(readback) != PINS[ref]:
                raise ValueError('Readback mismatch: '+name)
        shutil.copyfile(FW/'AAVMF32_VARS.fd', work/'vars.fd')
        # The VM has only the disposable stock disk and its own variable store. No VNC/TCP/host devices.
        argv = list(map(str,[qemu,'-L',USR/'share/qemu','-machine','virt-8.2,gic-version=2,highmem=off',
                '-accel','tcg','-cpu',cpu,'-smp','1','-m',str(ram_mib),'-nodefaults','-nic','none',
                '-display','none','-monitor','none','-qmp','unix:qmp,server=on,wait=off','-S','-no-reboot',
                '-serial','file:'+str(out/'serial.log'),'-name','fresh-stock-arm32-15035','-device','ramfb',
                '-drive','if=pflash,unit=0,format=raw,readonly=on,file='+str(FW/'AAVMF32_CODE.fd'),
                '-drive','if=pflash,unit=1,format=raw,file=vars.fd',
                '-drive','if=none,id=stock,format=raw,readonly=on,file=stock.img',
                '-device','virtio-blk-pci,drive=stock,bootindex=1']))
        json_out(out/'manifest.json', {'schema':1, 'field_used':'hash only; never attached or launched',
                 'sha256_inputs':{str(p.relative_to(ROOT)):pin for p,pin in PINS.items()},
                 'disk_member_sha256':{n:sha(p) for n,p in members.items()},
                 'qemu_sha256':sha(qemu),'version':run([qemu,'--version']).splitlines()[0],'argv':argv,
                 'new_file_only_disk':True,'disk_writable':False,'emulated_nics':0,'host_input_events':0})
        status = {'samples':[], 'deadline_seconds':deadline, 'cleanup':'pending'}
        def save():
            json_out(out/'observations.json', status)
        with (out/'qemu.log').open('wb') as log:
            vm = subprocess.Popen(argv, env=env, cwd=wd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            try:
                start = time.monotonic()
                while not (work/'qmp').is_socket():
                    if vm.poll() is not None or time.monotonic()-start>8:
                        raise RuntimeError('QMP not ready; see qemu.log')
                    time.sleep(.05)
                with socket.socket(socket.AF_UNIX) as s:
                    s.settimeout(5)
                    # Relative sockets avoid the short sockaddr_un pathname limit.
                    oldcwd = os.getcwd(); os.chdir(work)
                    try:
                        s.connect('qmp')
                    finally:
                        os.chdir(oldcwd)
                    with s.makefile('rwb') as stream:
                        if 'QMP' not in json.loads(stream.readline()):
                            raise RuntimeError('Not QMP')
                        def call(name, **args):
                            stream.write(json.dumps({'execute': name,'arguments': args}).encode()+b'\n');stream.flush()
                            while True:
                                line=stream.readline()
                                if not line:
                                    raise EOFError('QMP connection closed')
                                reply=json.loads(line)
                                if 'error' in reply:
                                    raise RuntimeError(str(reply['error']))
                                if 'return' in reply:
                                    return reply['return']
                        call('qmp_capabilities')
                        if call('query-name')['name']!='fresh-stock-arm32-15035':
                            raise RuntimeError('Wrong VM')
                        call('cont'); started=time.monotonic()
                        for target in (t for t in (1,3,6,10,18,28,45,60,75,90,120,150,180,210,240) if t <= deadline):
                            time.sleep(max(0, started+target-time.monotonic()))
                            if vm.poll() is not None:
                                status['guest_stopped_at_or_before_s']=target; break
                            row = {'seconds':round(time.monotonic()-started,2), 'qemu_status':call('query-status')['status']}
                            for dev in call('query-blockstats'):
                                if dev['device']=='stock':
                                    row.update(disk_read_bytes=dev['stats']['rd_bytes'],disk_write_bytes=dev['stats']['wr_bytes'])
                            try:
                                call('screendump',filename='frame.ppm')
                                with Image.open(work/'frame.ppm') as frame:
                                    name=f'frame-{target:03}.png';frame.save(out/name)
                                    row.update(frame=name, size=frame.size, sha256=sha(out/name))
                            except RuntimeError as e:
                                row['display_error']=str(e)
                            status['samples'].append(row);save()
                        if vm.poll() is None:
                            call('quit')
            except (ConnectionError, EOFError) as exc:
                status['recorder_closed'] = type(exc).__name__
                # A normal shutdown can close QMP between poll and the status sample.
                if vm.wait(3) != 0:
                    raise
            finally:
                try:
                    vm.wait(3)
                except subprocess.TimeoutExpired:
                    vm.terminate()
                    try: vm.wait(3)
                    except subprocess.TimeoutExpired: vm.kill(); vm.wait(3)
                status['qemu_exit']=vm.returncode
                save()
    status['cleanup']='QEMU reaped, scratch disk and variable copy removed'
    save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ram-mib', type=int, choices=(1280,2048), default=1280)
    probe(parser.parse_args().ram_mib)

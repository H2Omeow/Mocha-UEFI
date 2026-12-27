#!/usr/bin/python3
"""在本机 QEMU 里启动原版 ARM32 Windows PE，运行一组文件并取回结果。

只用本机已有的 QEMU、固件和 Windows PE 映像；虚拟机没有网卡，不碰平板，也不碰任何真实磁盘。
第一次启动某个版本后，把“已经等在提示符”的内存状态存成快照；之后每次测试从快照恢复，
再热插一块新建的小盘，盘里放要跑的程序和 RUN.CMD。

    winvm.py snapshot 15035        # 冷启动一次并存快照
    winvm.py run 15035 DIR         # 把 DIR 里的文件放进新盘，跑 RUN.CMD，结果拷回 DIR/out-15035
"""
import argparse
import hashlib
import json
import shlex
import signal
import os
import re
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hive  # noqa: E402

ROOT = HERE.parents[1]                       # mocha-uefi
DEPS = ROOT / '.deps'
USR = DEPS / 'qemu/sysroot/usr'
QEMU = ROOT / 'build/qemu-arm32-storage/qemu-system-arm'
FIRMWARE = ROOT / 'build/win15035-qemu/firmware-usb/u-boot.bin'
WIM_USR = DEPS / 'windows-tools/wimlib-noble-1.14.4/sysroot/usr'
MTOOLS = DEPS / 'windows-tools/sysroot/usr/bin'
CACHE = Path(os.environ.get('X86RUN_VM_CACHE', ROOT / 'x86run/build/vm'))

VERSIONS = {
    '15035': dict(media=DEPS / 'windows-media/15035-arm32', index=1,
                  files=dict(boot='efi/boot/bootarm.efi', bcd='efi/microsoft/boot/bcd', sdi='boot/boot.sdi', mgr='bootmgr.efi'),
                  wim='sources/boot.wim', rtc='2017-03-01T12:00:00', ram=2048, root='X:\\', secure='on',
                  sha='88648199847b7972591d6e16e5a8d267661c056ad83f077f1f7edde89083a8ec'),
    '17763': dict(media=DEPS / 'windows-media/winpe-1809-witness/media', index=1,
                  files=dict(boot='EFI/Boot/bootarm.efi', bcd='EFI/Microsoft/Boot/BCD', sdi='Boot/boot.sdi', mgr='bootmgr.efi'),
                  wim='sources/boot.wim', rtc='2018-10-01T12:00:00', ram=1024, secure='off', sha=None),
}

LAYOUT = '-r3' + ('-ic' if os.environ.get('ICOUNT') else '')      # 虚拟硬件变了就换一个，旧快照不能混用；指令计时模式另存一份
# 15035 的内核只在安全态下能起来（和平板一样），但 QEMU 8.2 存快照时丢掉安全态那一组 CP15 寄存器：
# kvm_to_cpreg_id() 对 32 位寄存器一律或上 NS 位。patched_qemu() 在自己的副本里去掉这两条指令。


def patched_qemu():
    out = HERE.parent / 'build/tools/qemu-system-arm'
    if not out.exists():
        d = bytearray(Path(QEMU).read_bytes())
        spots = [i for i in range(len(d) - 6) if d[i:i + 6] == b'\x81\xce\x00\x00\x00\x20'] if d.count(b'\x81\xce\x00\x00\x00\x20') == 2 else []
        if len(spots) != 2:
            raise SystemExit('QEMU 换了版本，补丁位置对不上')
        for i in spots:
            d[i:i + 6] = b'\x66\x0f\x1f\x44\x00\x00'
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(d)
        out.chmod(0o755)
    return out


AGENT = r'''@echo off
setlocal EnableExtensions
wpeinit
set "SEEN="
:wait
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do (
  if exist %%d:\VMBOOT.TAG if not exist %%d:\READY.TXT ver > %%d:\READY.TXT
  if exist %%d:\X86RUN.TAG if not exist %%d:\DONE.TXT call :go %%d:
)
ping -n 2 127.0.0.1 >nul
goto :wait
:go
cd /d %1\
cmd /d /c RUN.CMD
cd /d X:\
echo finished> %1\DONE.TXT
goto :eof
'''


def env():
    e = dict(os.environ, LC_ALL='C.UTF-8', MTOOLSRC=os.devnull, MTOOLS_SKIP_CHECK='1')
    e['LD_LIBRARY_PATH'] = ':'.join(map(str, (USR / 'lib/x86_64-linux-gnu', USR / 'lib', WIM_USR / 'lib/x86_64-linux-gnu')))
    return e


def tool(name, *args, input=None, check=True):
    for d in (WIM_USR / 'bin', MTOOLS, Path('/usr/sbin'), Path('/usr/bin')):
        if (d / name).is_file():
            exe = d / name
            break
    else:
        raise SystemExit('缺少工具 ' + name)
    r = subprocess.run([str(exe), *map(str, args)], input=input, env=env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and r.returncode:
        raise SystemExit(f'{name} 失败：' + (r.stderr or r.stdout).decode(errors='replace')[-800:])
    return r


def fat_disk(path, mib, label):
    """一块带一个 FAT32 分区的新盘。"""
    with path.open('xb') as f:
        f.truncate(mib << 20)
    tool('sfdisk', '--quiet', '--no-reread', '--no-tell-kernel', path, input=b'label: dos\nstart=2048, type=c, bootable\n')
    tool('mkfs.fat', '-F', '32', '-s', '1' if mib < 300 else '4', '-h', '2048', '-n', label, '--offset', '2048', path, (mib - 1) * 1024)
    return ['-i', str(path) + '@@1048576']


class Qmp:
    def __init__(self, path, vm, log):
        until = time.monotonic() + 30
        self.s = socket.socket(socket.AF_UNIX)
        while True:
            try:
                self.s.connect(path)
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if vm.poll() is not None or time.monotonic() > until:
                    raise SystemExit('QEMU 没有启动：' + Path(log).read_text(errors='replace')[-1500:])
                time.sleep(.05)
        self.s.settimeout(120)
        self.f = self.s.makefile('rwb')
        self.f.readline()
        self('qmp_capabilities')

    def __call__(self, name, **args):
        self.f.write(json.dumps({'execute': name, 'arguments': args}).encode() + b'\n')
        self.f.flush()
        while True:
            line = self.f.readline()
            if not line:
                raise EOFError(name)
            r = json.loads(line)
            if 'error' in r:
                raise RuntimeError(f'{name}: {r["error"]}')
            if 'return' in r:
                return r['return']


def argv(version, work, disk, incoming=None):
    v = VERSIONS[version]
    a = [patched_qemu(), '-L', USR / 'share/qemu', '-name', 'x86run-' + version, '-machine', f'virt,gic-version=2,highmem=off,secure={v["secure"]}',
         '-cpu', 'cortex-a15', '-accel', 'tcg', '-m', v['ram'], '-smp', 1,          # 给 4 个核 Windows 也只认到 1 个（2026-12-26 试过）
          '-nodefaults', '-nic', 'none', '-monitor', 'none',
         '-display', 'none', '-no-reboot', '-rtc', f'base={v["rtc"]},clock=vm', '-S', '-qmp', 'unix:ctl,server=on,wait=off',
         '-serial', 'file:serial.log', '-device', 'bochs-display,romfile=,addr=1', '-device', 'usb-ehci,id=ehci,addr=2',
         '-device', 'usb-kbd,id=keyboard,bus=ehci.0,port=1,usb_version=2',
         '-device', 'usb-tablet,id=mouse,bus=ehci.0,port=2,usb_version=2',
         '-drive', f'file={disk},format=raw,id=pe,if=none,cache=writethrough' + (',snapshot=on' if incoming else ''),
         '-device', 'usb-storage,bus=ehci.0,port=3,id=peusb,drive=pe,serial=X86PE,removable=off',
         '-drive', 'if=none,id=test',                      # 空的读卡器，运行时才插入测试盘，不用重新装驱动
         '-device', 'usb-storage,bus=ehci.0,port=4,id=testusb,drive=test,serial=X86TEST,removable=on',
         '-device', f'loader,file={FIRMWARE},addr=0x40200000,cpu-num=0,force-raw=on']
    if os.environ.get('ICOUNT'):                      # 时钟按执行的指令数走，每条 1 纳秒：量出来的时间和电脑忙不忙无关
        a += ['-icount', 'shift=0,sleep=off']
    if incoming:
        a += ['-incoming', f'exec:cat {shlex.quote(str(incoming))}']
    return list(map(str, a))


def start(version, work, disk, incoming=None):
    log = work / 'qemu.log'
    vm = subprocess.Popen(argv(version, work, disk, incoming), cwd=work, env=dict(env(), TMPDIR=str(work)),
                          stdin=subprocess.DEVNULL, stdout=log.open('wb'), stderr=subprocess.STDOUT)
    here = os.getcwd()
    os.chdir(work)                                    # 套接字路径有长度限制，用相对路径
    try:
        return vm, Qmp('ctl', vm, log)
    except BaseException:
        vm.kill()
        raise
    finally:
        os.chdir(here)


def screen(q, work, out):
    from PIL import Image
    q('screendump', filename=str(work / 'screen.ppm'))
    with Image.open(work / 'screen.ppm') as im:
        im.save(out)


def act(q, work, folder, words):
    """一个动作：click X Y / rclick X Y / dclick X Y / move X Y / key 键+键 / text 文字 / shot 名字 / prof 秒数 名字"""
    def send(*ev):
        q('input-send-event', events=list(ev))

    def btn(name, down):
        send({'type': 'btn', 'data': {'button': name, 'down': down}})

    def keys(names):
        for down, seq in ((True, names), (False, names[::-1])):
            for k in seq:
                send({'type': 'key', 'data': {'key': {'type': 'qcode', 'data': k}, 'down': down}})
                time.sleep(.06)

    kind = words[0]
    if kind == 'shot':
        screen(q, work, folder / f'{words[1]}.png')
    elif kind == 'prof':                                   # prof 秒数 名字：定时读 PC，看时间花在哪
        end, out, r12 = time.monotonic() + float(words[1]), [], []
        while time.monotonic() < end:
            r = q('human-monitor-command', **{'command-line': 'info registers'})
            m = re.search(r'R12=(\w+).*?R14=(\w+) R15=(\w+)\s+PSR=(\w+)', r if isinstance(r, str) else r.get('return', ''), re.S)
            if m:
                out.append(' '.join(m.group(3, 2, 4)))
                r12.append(m.group(1))
            time.sleep(.004)
        (folder / f'{words[2]}.prof').write_text('\n'.join(out))
        (folder / f'{words[2]}.r12').write_text('\n'.join(r12))      # 翻译代码里 r12 = struct thread，用来分清是哪个进程
    elif kind == 'hmp':                                    # hmp QEMU 监视器命令
        r = q('human-monitor-command', **{'command-line': ' '.join(words[1:])})
        with open(folder / 'hmp.txt', 'a') as f:
            f.write(r if isinstance(r, str) else str(r))
    elif kind == 'key':
        keys(words[1].split('+'))
    elif kind == 'text':
        for ch in ' '.join(words[1:]):
            if ch in ':_"':
                keys(['shift', {':': 'semicolon', '_': 'minus', '"': 'apostrophe'}[ch]])
                continue
            low = {' ': 'spc', '.': 'dot', '-': 'minus', '=': 'equal', '/': 'slash', '\\': 'backslash', ',': 'comma', ';': 'semicolon'}.get(ch, ch.lower())
            keys(['shift', low] if ch.isupper() else [low])
    else:
        x, y = int(words[1]), int(words[2])
        send({'type': 'abs', 'data': {'axis': 'x', 'value': x * 32767 // 1279}}, {'type': 'abs', 'data': {'axis': 'y', 'value': y * 32767 // 1023}})
        time.sleep(.1)
        for _ in range({'move': 0, 'dclick': 2}.get(kind, 1)):
            btn('right' if kind == 'rclick' else 'left', True)
            time.sleep(.08)
            btn('right' if kind == 'rclick' else 'left', False)
            time.sleep(.08)


def quit_vm(vm, q):
    try:
        q('quit')
    except (EOFError, OSError, RuntimeError):
        pass
    try:
        vm.wait(10)
    except subprocess.TimeoutExpired:
        vm.kill()
        vm.wait()


def snapshot(version, seconds):
    v = VERSIONS[version]
    home = CACHE / (version + LAYOUT)
    if (home / 'state.bin').exists():
        print('快照已经有了：', home)
        return
    tmp = Path(tempfile.mkdtemp(prefix=f'{version}-', dir=CACHE.mkdir(parents=True, exist_ok=True) or CACHE))
    wim, boot = v['media'] / v['wim'], tmp / 'boot.wim'
    if v['sha'] and hashlib.file_digest(wim.open('rb'), 'sha256').hexdigest() != v['sha']:
        raise SystemExit('PE 映像的哈希不对：' + str(wim))
    tool('wimlib-imagex', 'export', wim, v['index'], boot, '--boot', '--threads=4')
    (tmp / 'x86agent.cmd').write_bytes(AGENT.replace('\n', '\r\n').encode())
    (tmp / 'winpeshl.ini').write_bytes(b'[LaunchApps]\r\n%SYSTEMROOT%\\System32\\cmd.exe, /d /c X:\\Windows\\System32\\x86agent.cmd\r\n')
    tool('wimlib-imagex', 'update', boot, '1', input=''.join(
        f'add "{tmp / n}" "/Windows/System32/{n}"\n' for n in ('x86agent.cmd', 'winpeshl.ini')).encode())
    if v.get('root'):                                      # 这份 PE 按安装程序的目录配置，改成普通 PE 的根
        soft = '/Windows/System32/config/SOFTWARE'
        tool('wimlib-imagex', 'extract', boot, '1', soft, f'--dest-dir={tmp}')
        hive.set_string(tmp / 'SOFTWARE', r'Microsoft\Windows NT\CurrentVersion\WinPE', 'InstRoot', v['root'])
        tool('wimlib-imagex', 'update', boot, '1', input=f'add "{tmp / "SOFTWARE"}" "{soft}"\n'.encode())
        (tmp / 'SOFTWARE').unlink()
    disk = tmp / 'pe.raw'
    opts = fat_disk(disk, (boot.stat().st_size >> 20) + 120, 'X86PE')
    for d in ('EFI', 'EFI/BOOT', 'EFI/Microsoft', 'EFI/Microsoft/Boot', 'Boot', 'sources'):
        tool('mmd', *opts, '::/' + d)
    for key, dest in (('boot', 'EFI/BOOT/BOOTARM.EFI'), ('bcd', 'EFI/Microsoft/Boot/BCD'), ('sdi', 'Boot/boot.sdi'), ('mgr', 'bootmgr.efi')):
        tool('mcopy', *opts, v['media'] / v['files'][key], '::/' + dest)
    tool('mcopy', *opts, boot, '::/sources/boot.wim')
    (tmp / 'VMBOOT.TAG').write_text('x86run test vm\n')
    tool('mcopy', *opts, tmp / 'VMBOOT.TAG', '::/')
    boot.unlink()
    vm, q = start(version, tmp, disk)
    began = time.monotonic()
    ready = b''
    try:
        q('cont')
        while time.monotonic() - began < seconds:
            time.sleep(5)
            screen(q, tmp, tmp / 'progress.png')
            if vm.poll() is not None:
                raise SystemExit('虚拟机自己退出了：' + (tmp / 'serial.log').read_text(errors='replace')[-1500:])
            if b'Status:' in (tmp / 'serial.log').read_bytes():
                raise SystemExit('启动管理器报错：' + (tmp / 'serial.log').read_text(errors='replace')[-900:])
            r = tool('mcopy', *opts, '::/READY.TXT', '-', check=False)
            if r.returncode == 0 and r.stdout.strip():
                ready = r.stdout.strip()
                break
        else:
            screen(q, tmp, tmp / 'timeout.png')
            raise SystemExit(f'{seconds} 秒内没有等到提示符，画面在 {tmp / "timeout.png"}')
        time.sleep(4)
        q('stop')
        q('migrate', uri='exec:cat > state.bin')
        while q('query-migrate').get('status') not in ('completed', 'failed'):
            time.sleep(.3)
        if q('query-migrate')['status'] != 'completed':
            raise SystemExit('存快照失败')
    finally:
        quit_vm(vm, q)
    if home.exists():
        raise SystemExit('目录已存在：' + str(home))
    tmp.rename(home)
    print(f'{version} 快照完成：{ready.decode(errors="replace")}，冷启动 {time.monotonic() - began:.0f} 秒，状态 {(home / "state.bin").stat().st_size >> 20} MiB')


def run(version, folder, seconds, shot=None, out=None, acts=''):
    home = CACHE / (version + LAYOUT)
    if not (home / 'state.bin').exists():
        raise SystemExit(f'先运行 winvm.py snapshot {version}')
    folder = Path(folder)
    out = Path(out) if out else folder / ('out-' + version)
    with tempfile.TemporaryDirectory(prefix='x86run-vm-', dir=CACHE) as t:
        work = Path(t)
        size = sum(p.stat().st_size for p in folder.rglob('*') if p.is_file())
        disk = work / 'test.raw'
        opts = fat_disk(disk, max(64, (size >> 20) * 5 // 4 + 40), 'X86TEST')
        names = [p for p in sorted(folder.iterdir()) if not p.name.startswith('out')]
        tool('mcopy', '-s', *opts, *names, '::/')
        (work / 'X86RUN.TAG').write_text('go\n')
        listing = {p.name for p in names}
        vm, q = start(version, work, home / 'pe.raw', home / 'state.bin')
        began = time.monotonic()
        try:
            while q('query-status')['status'] == 'inmigrate':
                if vm.poll() is not None or time.monotonic() - began > 60:
                    raise SystemExit('快照恢复不了：' + (work / 'qemu.log').read_text(errors='replace')[-600:])
                time.sleep(.05)
            tool('mcopy', *opts, work / 'X86RUN.TAG', '::/')
            q('blockdev-change-medium', device='test', filename=str(disk), format='raw')
            q('cont')
            done, shots = False, 0
            todo = sorted((float(a.split()[0]), a.split()[1:]) for a in acts.split(';') if a.strip())
            go = time.monotonic()                     # 动作的时间从系统恢复运行时算起
            while time.monotonic() - began < seconds:
                time.sleep(.25 if todo else 1)
                if vm.poll() is not None:
                    break
                while todo and time.monotonic() - go >= todo[0][0]:
                    act(q, work, folder, todo.pop(0)[1])
                    if todo and todo[0][0] - (time.monotonic() - go) < .3:
                        time.sleep(.2)
                if tool('mcopy', *opts, '::/DONE.TXT', '-', check=False).stdout.strip():
                    done = True
                    break
                if shot:
                    screen(q, work, f'{shot}-{shots:02}.png')
                    shots += 1
            if vm.poll() is None:                          # 测试盘总共读写了多少：比较启动时的磁盘用量
                for d in q('query-blockstats'):
                    if d.get('device') == 'test' or 'testusb' in str(d.get('qdev', '')):
                        n = d['stats']
                        (folder / 'blk.txt').write_text(f'读 {n["rd_operations"]} 次 {n["rd_bytes"] / 1048576:.1f} MB，写 {n["wr_operations"]} 次 {n["wr_bytes"] / 1048576:.1f} MB\n')
            if not done and vm.poll() is None:
                screen(q, work, folder / f'timeout-{version}.png')
            time.sleep(.5)
        finally:
            quit_vm(vm, q)
        out.mkdir(exist_ok=True)
        for line in tool('mdir', '-b', *opts, '::/').stdout.decode(errors='replace').splitlines():
            name = line.strip().removeprefix('::/')
            if name and name.rstrip('/') not in listing and name != 'X86RUN.TAG' and not name.endswith('/'):
                (out / name).write_bytes(tool('mcopy', *opts, '::/' + name, '-').stdout)
        return done, round(time.monotonic() - began, 1), out


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest='cmd', required=True)
    a = s.add_parser('snapshot')
    a.add_argument('version', choices=VERSIONS)
    a.add_argument('--seconds', type=int, default=900)
    a = s.add_parser('run')
    a.add_argument('version', choices=VERSIONS)
    a.add_argument('folder', type=Path)
    a.add_argument('--seconds', type=int, default=180)
    a.add_argument('--shot', help='每秒存一张画面，文件名前缀')
    a.add_argument('--act', default='', help='定时操作，如 "9 click 80 100; 10 shot a; 12 key alt+f4"')
    o = p.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))   # 被超时中断时也要关掉虚拟机、清掉临时目录
    if o.cmd == 'snapshot':
        snapshot(o.version, o.seconds)
    else:
        ok, took, where = run(o.version, o.folder, o.seconds, o.shot, acts=o.act)
        print(f'{o.version}: {"跑完" if ok else "没有跑完"}，{took} 秒，结果在 {where}')
        sys.exit(0 if ok else 1)

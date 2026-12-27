#!/usr/bin/python3 -B
"""Prepare a private 15035 PE with ScreenFit.exe and boot it on a 1536x2048 screen. argv: WORKDIR FIRMWARE EXE GUEST.CMD"""
import os, subprocess, sys, shutil
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path('<workspace>/mocha-uefi')
sys.path.insert(0, str(ROOT / 'triad-r7/qemu-halext-timer'))
import run as lab
work, fw, exe, cmd = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
font = Path('/tmp/claude-1000/s/559886509137/scratchpad/font/msyh.ttc')
shutil.rmtree(work, ignore_errors=True); work.mkdir()
lab.GUEST = cmd.read_text(); plain, done = lab.run, []
def run(prog, *a, **k):
    r = plain(prog, *a, **k)
    if prog == 'wimlib-imagex' and a[0] == 'update' and not done:
        done.append(1); boot, hp = a[1], work / 'SOFTWARE'
        hp.write_bytes(plain('wimlib-imagex', 'extract', boot, '1', '/Windows/System32/config/SOFTWARE', '--to-stdout').stdout)
        hive = lab.hivex_module().Hivex(str(hp), write=True)
        node = lab.hive_node(hive, 'Microsoft\\Windows NT\\CurrentVersion\\Fonts')
        hive.node_set_value(node, dict(key='Microsoft YaHei & Microsoft YaHei UI (TrueType)', t=1, value='msyh.ttc\0'.encode('utf-16le')))
        hive.commit(str(hp))
        sp = work / 'SYSTEM'
        sp.write_bytes(plain('wimlib-imagex', 'extract', boot, '1', '/Windows/System32/config/SYSTEM', '--to-stdout').stdout)
        hive = lab.hivex_module().Hivex(str(sp), write=True)
        dw = lambda v: v.to_bytes(4, 'little')
        def make(path):
            n = hive.root()
            for part in path.split('\\'): n = hive.node_get_child(n, part) or hive.node_add_child(n, part)
            return n
        hive.node_set_value(make('ControlSet001\\Services\\USB'), dict(key='DisableSelectiveSuspend', t=4, value=dw(1)))
        if len(sys.argv) > 5:                  # the display configuration from the tablet's card, with the direction argv[5]
            src = lab.hivex_module().Hivex(str(ROOT / 'build/windows-triad-r7/card-audio-level/read1/SYSTEM'))
            def find(path):
                n = src.root()
                for part in path.split('\\'): n = src.node_get_child(n, part)
                return n
            def copy(a, b):
                vals = [dict(key=src.value_key(v), t=src.value_type(v)[0], value=src.value_value(v)[1]) for v in src.node_values(a)]
                for v in vals:
                    side = int(sys.argv[5]) in (2, 4)
                    if v['key'] == 'Rotation': v['value'] = dw(int(sys.argv[5]))
                    if side and v['key'] == 'PrimSurfSize.cx': v['value'] = dw(2048)
                    if side and v['key'] == 'PrimSurfSize.cy': v['value'] = dw(1536)
                    if side and v['key'] == 'Stride': v['value'] = dw(8192)
                    if side and v['key'] == 'DwmClipBox.right': v['value'] = dw(2048)
                    if side and v['key'] == 'DwmClipBox.bottom': v['value'] = dw(1536)
                hive.node_set_values(b, vals)
                for c in src.node_children(a): copy(c, hive.node_add_child(b, src.node_name(c)))
            g = 'ControlSet001\\Control\\GraphicsDrivers\\'
            for k in ('Configuration', 'Connectivity', 'ScaleFactors'):
                top = make('ControlSet001\\Control\\GraphicsDrivers'); old = hive.node_get_child(top, k)
                if old is not None: hive.node_delete_child(old)
                copy(find(g + k), hive.node_add_child(hive.node_get_child(hive.node_get_child(hive.node_get_child(hive.root(), 'ControlSet001'), 'Control'), 'GraphicsDrivers'), k))
        hive.commit(str(sp))
        add = [(exe, 'System32/ScreenFit.exe'), (hp, 'System32/config/SOFTWARE'), (sp, 'System32/config/SYSTEM'), (font, 'Fonts/msyh.ttc'),
               (Path('/tmp/claude-1000/s/559886509137/scratchpad/probe.exe'), 'System32/probe.exe')]
        plain('wimlib-imagex', 'update', boot, '1', input=''.join(f'add "{p}" "/Windows/{t}"\n' for p, t in add).encode())
    return r
lab.run = run
image, _ = lab.prepare(work, False)
(work / 'boot.wim').unlink()
lib = ROOT / '.deps/qemu/sysroot/usr'
env = dict(os.environ, LD_LIBRARY_PATH=f'{lib}/lib/x86_64-linux-gnu:{lib}/lib', TMPDIR=str(work))
os.chdir(work)
os.execve(lab.HERE / 'qemu-system-arm', ['qemu-system-arm', '-L', str(lib / 'share/qemu'), '-machine',
    'virt,gic-version=2,highmem=off,secure=on,tegra30-timer=on', '-cpu', 'cortex-a15', '-accel', 'tcg', '-m', '2048', '-nodefaults', '-nic', 'none',
    '-monitor', 'none', '-display', 'none', '-no-reboot', '-rtc', 'base=2017-03-01T12:00:00,clock=vm', '-qmp', 'unix:ctl,server=on,wait=off',
    '-serial', 'file:serial.log', '-device', 'bochs-display,romfile=,addr=1', '-device', 'usb-ehci,id=ehci,addr=2',
    '-device', 'usb-kbd,id=keyboard,bus=ehci.0,port=1,usb_version=2', '-device', 'usb-tablet,id=pointer,bus=ehci.0,port=2,usb_version=2',
    '-drive', f'file={image},format=raw,id=ntpe,if=none,cache=writethrough',
    '-device', 'usb-storage,bus=ehci.0,port=3,id=ntpeusb,drive=ntpe,serial=NTPELOG,removable=off',
    '-device', f'loader,file={fw},addr=0x40200000,cpu-num=0,force-raw=on'], env)

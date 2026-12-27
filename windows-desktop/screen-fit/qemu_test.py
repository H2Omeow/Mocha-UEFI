#!/usr/bin/python3 -B
"""Try the folder 屏幕调整 in the Windows 15035 installation environment (PE) on a 1536x2048 QEMU screen; this computer only.

About seven minutes. Runs the commands and both scripts, works the window with a mouse, and writes qemu-test.json and
two pictures into qemu/. This is QEMU's generic machine, not a Mocha board: there is no touch, and the PE saves no
direction (Windows does not while SystemSetupInProgress is 1), so a restart is not covered here; see README.md.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time

from PIL import Image

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KIT, OUT = HERE / '屏幕调整', HERE / 'qemu'
sys.path.insert(0, str(ROOT / 'triad-r7/qemu-halext-timer'))
import run as lab                                              # noqa: E402  prepares the private PE; opens no device
from run import Monitor, hive_node, hivex_module, run          # noqa: E402

FIRMWARE = OUT / 'firmware-1536x2048.bin'                      # U-Boot for QEMU only, made by qemu/build_firmware.py
INSTALL = ROOT / '.deps/windows-media/15035-arm32/sources/install.wim'
BLUE = (0x18, 0x60, 0xb0)                                      # the button that is set, and "keep"
GUEST = r'''@echo off
wpeinit
set "D="
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do if exist %%d:\MOCHACI.TAG set "D=%%d:"
if not defined D goto :shell
cd /d "%D%\"
set S=X:\Windows\Kit\ScreenFit.exe
echo [start] > OUT.TXT
%S% info >> OUT.TXT
for %%n in (100 125 150 175 200 225 250) do (
echo [scale %%n] >> OUT.TXT
%S% scale %%n >> OUT.TXT
%S% info >> OUT.TXT
)
echo [scale 300] >> OUT.TXT
%S% scale 300 >> OUT.TXT
if errorlevel 2 if not errorlevel 3 echo exit 2 >> OUT.TXT
echo [scale 90] >> OUT.TXT
%S% scale 90 >> OUT.TXT
if errorlevel 1 if not errorlevel 2 echo exit 1 >> OUT.TXT
for %%n in (portrait2 landscape2) do (
echo [%%n] >> OUT.TXT
%S% %%n /y >> OUT.TXT
%S% info >> OUT.TXT
)
for %%f in (X:\Windows\Kit\*.cmd) do (
echo [script] >> OUT.TXT
cmd /c ""%%f" " >> OUT.TXT 2>&1
%S% info >> OUT.TXT
)
for %%w in (1 2 3) do (
echo %%w > WINDOW.TXT
%S%
echo [window %%w closed] >> OUT.TXT
%S% info >> OUT.TXT
echo closed %%w > WINDOW.TXT
ping -n 3 127.0.0.1 > nul
)
echo FINISHED > DONE.TXT
:shell
cmd /k prompt $g
'''


def need(ok, why):
    if not ok:
        raise SystemExit('FAIL: ' + why)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def private_pe(work):
    """The project's 15035 PE plus the folder, the installed system's Chinese font, and no USB sleep (QEMU's never wakes)."""
    lab.GUEST = GUEST
    image, _ = lab.prepare(work, False)
    boot = work / 'boot.wim'
    subprocess.run(['7z', 'e', '-y', '-bso0', '-bsp0', '-o' + str(work), str(INSTALL), 'Windows/Fonts/msyh.ttc'], check=True)
    for name, key, value in (
            ('SOFTWARE', 'Microsoft\\Windows NT\\CurrentVersion\\Fonts',
             dict(key='Microsoft YaHei & Microsoft YaHei UI (TrueType)', t=1, value='msyh.ttc\0'.encode('utf-16le'))),
            ('SYSTEM', 'ControlSet001\\Services\\USB', dict(key='DisableSelectiveSuspend', t=4, value=b'\1\0\0\0'))):
        path = work / name
        path.write_bytes(run('wimlib-imagex', 'extract', boot, '1', '/Windows/System32/config/' + name, '--to-stdout').stdout)
        hive = hivex_module().Hivex(str(path), write=True)
        parent, _, leaf = key.rpartition('\\')
        node = hive_node(hive, key) or hive.node_add_child(hive_node(hive, parent), leaf)
        hive.node_set_value(node, value)
        hive.commit(str(path))
    add = [(work / n, 'System32/config/' + n) for n in ('SOFTWARE', 'SYSTEM')] + [(work / 'msyh.ttc', 'Fonts/msyh.ttc')]
    add += [(f, 'Kit/' + f.name) for f in sorted(KIT.iterdir())]
    run('wimlib-imagex', 'update', boot, '1', input=''.join(f'add "{a}" "/Windows/{b}"\n' for a, b in add).encode())
    run('mcopy', '-o', '-i', f'{image}@@1048576', boot, '::/sources/boot.wim')
    boot.unlink()
    return image


def start(work, image):
    lib = ROOT / '.deps/qemu/sysroot/usr'
    return subprocess.Popen(
        [lab.HERE / 'qemu-system-arm', '-L', lib / 'share/qemu', '-machine', 'virt,gic-version=2,highmem=off,secure=on,tegra30-timer=on',
         '-cpu', 'cortex-a15', '-accel', 'tcg', '-m', '2048', '-nodefaults', '-nic', 'none', '-monitor', 'none', '-display', 'none',
         '-no-reboot', '-rtc', 'base=2017-03-01T12:00:00,clock=vm', '-qmp', 'unix:ctl,server=on,wait=off', '-serial', 'file:serial.log',
         '-device', 'bochs-display,romfile=,addr=1', '-device', 'usb-ehci,id=ehci,addr=2',
         '-device', 'usb-kbd,bus=ehci.0,port=1,usb_version=2', '-device', 'usb-tablet,bus=ehci.0,port=2,usb_version=2',
         '-drive', f'file={image},format=raw,id=pe,if=none,cache=writethrough',
         '-device', 'usb-storage,bus=ehci.0,port=3,drive=pe,removable=off',
         '-device', f'loader,file={FIRMWARE},addr=0x40200000,cpu-num=0,force-raw=on'],
        cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=(work / 'qemu.log').open('wb'),
        env=dict(os.environ, LD_LIBRARY_PATH=f'{lib}/lib/x86_64-linux-gnu:{lib}/lib', TMPDIR=str(work)))


class Screen:
    """Mouse and picture. Positions are those of the turned desktop; turn = 0..3 quarter turns, as Windows counts them."""
    def __init__(self, work, image):
        self.work, self.image, self.turn = work, image, 0
        s = socket.socket(socket.AF_UNIX)
        for _ in range(100):
            try:
                s.connect(str(work / 'ctl'))
                break
            except OSError:
                time.sleep(.1)
        s.settimeout(30)
        self.mon = Monitor(s)

    def file(self, name):
        r = run('mcopy', '-i', f'{self.image}@@1048576', '::/' + name, '-', check=False)
        return r.stdout.replace(b'\0', b'').decode('cp437') if r.returncode == 0 else ''

    def picture(self):
        self.mon.call('screendump', filename=str(self.work / 'x.ppm'))
        with Image.open(self.work / 'x.ppm') as im:
            need(im.size == (1536, 2048), 'the panel is not 1536x2048')
            return im.convert('RGB').rotate(-90 * self.turn, expand=True)

    def size(self):
        return (2048, 1536) if self.turn & 1 else (1536, 2048)

    def corner(self):
        """The window is 9/10 of the short side, in the middle: centre() in screenfit.c."""
        return tuple((n - 1382) // 2 for n in self.size())

    def spot(self, button):
        """The middle of a button: place() in screenfit.c, below a title bar of 31 pixels."""
        x, y = self.corner()
        return x + (361, 1020)[button % 2], y + ((469, 721, 973, 1225)[button // 2] if button < 8 else 847)

    def scale_line(self):
        """The picture of the line that names the scale."""
        x, y = self.corner()
        return self.picture().crop((x + 100, y + 215, x + 1280, y + 325)).tobytes()

    def click(self, x, y):
        wide, high = self.size()
        for dx in (40, 0):                     # Windows ignores a position equal to the last one, even after turning
            self.mon.call('input-send-event', events=[
                dict(type='abs', data=dict(axis=a, value=v * 32767 // (n - 1))) for a, v, n in (('x', x + dx, wide), ('y', y, high))])
            time.sleep(.3)
        for down in (True, False):
            self.mon.call('input-send-event', events=[dict(type='btn', data=dict(button='left', down=down))])
            time.sleep(.3)

    def blue(self, button):
        x, y = self.spot(button)
        return self.picture().getpixel((x - 170, y)) == BLUE

    def until(self, what, test, seconds):
        end = time.monotonic() + seconds
        while not test():
            need(time.monotonic() < end, f'{what}: not within {seconds} s')
            time.sleep(1)


UPRIGHT, SIDEWAYS, UPRIGHT2, SIDEWAYS2, SMALLER, LARGER, BACK, CLOSE, YES, NO = range(10)


def window(scr, n, steps):
    scr.until(f'window {n}', lambda: scr.file('WINDOW.TXT').strip() == str(n), 60)
    scr.until(f'window {n} drawn', lambda: scr.blue(SIDEWAYS if scr.turn & 1 else UPRIGHT), 60)
    steps()
    scr.until(f'window {n} closed', lambda: scr.file('WINDOW.TXT').strip() == f'closed {n}', 60)


def turn(scr, button, to, keep):
    """Tap a direction, wait for the question, answer it (True, False) or let the 15 seconds pass (None)."""
    was = scr.turn
    scr.click(*scr.spot(button))
    scr.turn = to
    scr.until('question after turning', lambda: scr.blue(YES), 40)
    if keep is None:
        t = time.monotonic()
        scr.turn = was
        scr.until('turned back by itself', lambda: scr.blue(SIDEWAYS if was & 1 else UPRIGHT), 60)
        return round(time.monotonic() - t)
    scr.click(*scr.spot(YES if keep else NO))
    scr.turn = to if keep else was
    scr.until('answer', lambda: scr.blue({0: UPRIGHT, 1: SIDEWAYS, 2: UPRIGHT2, 3: SIDEWAYS2}[scr.turn]), 40)


def scale(scr, button, times):
    for _ in range(times):
        before = scr.scale_line()
        scr.click(*scr.spot(button))
        scr.until('scale changed', lambda: scr.scale_line() != before, 40)
        time.sleep(4)


def sections(text):
    parts = re.split(r'^\[(.+?)\]\s*$', text, flags=re.M)[1:]
    return [(k, v.strip().replace('\r', '')) for k, v in zip(parts[::2], parts[1::2])]


def state(text):
    m = re.search(r'screen (\d+x\d+) turned (\d+)\nscale (\d+)% possible 100\.\.250', text)
    need(m, 'no state in: ' + text)
    return f'{m[1]} turned {m[2]}, {m[3]}%'


def main():
    began, seen = time.monotonic(), {}
    with tempfile.TemporaryDirectory(prefix='mocha-screen-fit-qemu-', dir='/var/tmp') as tmp:
        work = Path(tmp)
        image = private_pe(work)
        vm = start(work, image)
        try:
            scr = Screen(work, image)
            scr.until('commands and scripts', lambda: scr.file('WINDOW.TXT').strip() == '1' or vm.poll() is not None, 600)
            need(vm.poll() is None, 'QEMU ended')

            def first():
                (OUT / 'window.png').unlink(missing_ok=True)
                scr.picture().save(OUT / 'window.png')
                seen['turned back by itself after s'] = turn(scr, SIDEWAYS, 1, None)
                turn(scr, SIDEWAYS, 1, True)
                time.sleep(18)
                need(scr.blue(SIDEWAYS), 'the kept direction did not stay')
                scale(scr, SMALLER, 2)
                scr.picture().save(OUT / 'landscape.png')
                scr.click(*scr.spot(CLOSE))

            def second():
                turn(scr, UPRIGHT2, 2, True)
                scale(scr, LARGER, 1)
                scr.click(*scr.spot(BACK))
                scr.turn = 1
                scr.until('everything as before', lambda: scr.blue(SIDEWAYS), 40)
                time.sleep(4)
                turn(scr, SIDEWAYS2, 3, False)
                scr.click(*scr.spot(CLOSE))

            def third():
                scr.click(*scr.spot(UPRIGHT))
                scr.turn = 0
                scr.until('question after turning', lambda: scr.blue(YES), 40)
                x, y = scr.corner()
                scr.click(x + 1382 - 24, y + 16)                    # the X in the title bar
                scr.turn = 1

            for n, steps in enumerate((first, second, third), 1):
                window(scr, n, steps)
            out = scr.file('OUT.TXT')
        except BaseException:
            try:
                scr.picture().save(OUT / 'failed.png')
                print(scr.file('OUT.TXT'))
            except Exception as e:                                                  # noqa: BLE001
                print('no last picture:', e)
            raise
        finally:
            vm.terminate()
            vm.wait(20)
    parts = sections(out)
    got = [(k, state(v) if 'screen ' in v else ' '.join(v.split('\n')[:1] + v.split('\n')[-1:])) for k, v in parts]
    want = [('start', '1536x2048 turned 0, 100%'), *((f'scale {n}', f'1536x2048 turned 0, {n}%') for n in (100, 125, 150, 175, 200, 225, 250)),
            ('scale 300', 'not offered, highest is 250 exit 2'), ('scale 90', None), ('portrait2', '1536x2048 turned 180, 250%'),
            ('landscape2', '2048x1536 turned 270, 250%'), ('script', '2048x1536 turned 90, 150%'), ('script', '1536x2048 turned 0, 200%'),
            ('window 1 closed', '2048x1536 turned 90, 150%'), ('window 2 closed', '2048x1536 turned 90, 150%'),
            ('window 3 closed', '2048x1536 turned 90, 150%')]
    need(len(got) == len(want), f'{len(got)} parts: {got}')
    for (k, v), (name, value) in zip(got, want):
        need(k == name and (v == value if value else v.endswith('exit 1')), f'{k}: {v}, expected {name}: {value}')
    result = dict(label='离线 / QEMU', result='PASS', system='Windows 10 ARM32 15035 PE, 1536x2048, one core, mouse instead of touch',
                  files={f.name: sha(f) for f in sorted(KIT.iterdir())}, firmware=sha(FIRMWARE), test=sha(__file__), pe_wim=lab.PE_SHA,
                  states=[f'{k}: {v}' for k, v in got], **seen, seconds=round(time.monotonic() - began))
    (HERE / 'qemu-test.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()

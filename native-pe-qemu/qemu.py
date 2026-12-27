#!/usr/bin/python3
"""Boot the derived image in a fresh QEMU process and capture its own framebuffer."""
import argparse
from contextlib import ExitStack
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
from PIL import Image, ImageChops

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FIXTURE = ROOT/'build/qemu-ehci-input.a2GUyB6v'
sys.path[:0] = [str(ROOT),str(FIXTURE)]
from qemu_full_windows import sha256
from firmware import install_ssdt, virt_resources
from run import Monitor, PhysicalMemory, connection, live_dtb


def record(path,data):
    temp = path.with_suffix(path.suffix+'.writing')
    temp.write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n')
    temp.replace(path)


def snapshot(mon,work,filename):
    ppm = work/'frame.ppm'
    mon.call('screendump',filename=str(ppm))
    with Image.open(ppm) as image:
        frame = image.convert('RGB')
    temp = filename.with_suffix('.writing')
    frame.save(temp,format='PNG')
    temp.replace(filename)
    return frame


def wallpaper_score(frame,reference):
    """Examine sampled live pixels across the whole screen, including occluding windows."""
    width,height = frame.size
    scaled = reference.resize(frame.size,Image.Resampling.BILINEAR)
    points = [(x,y) for y in range(5,height,12) for x in range(5,width,12)]
    matches = [p for p in points if max(abs(a-b) for a,b in zip(frame.getpixel(p),scaled.getpixel(p)))<=9]
    return {'tested_pixels':len(points),'matching_pixels':len(matches),'fraction':round(len(matches)/len(points),4)}


def viewer(sock):
    return subprocess.Popen(['xtigervncviewer','-Shared=1','-SendClipboard=0','-AcceptClipboard=0',
                             '-SendPrimary=0','-SetPrimary=0','-RemoteResize=0','-AutoSelect=0','-FullColor=1',
                             '-PreferredEncoding=Raw','-AlertOnFatalError=0',sock],stdin=subprocess.DEVNULL)


def stop(process):
    if process is None or process.poll() is not None: return
    process.terminate()
    try: process.wait(6)
    except subprocess.TimeoutExpired:
        process.kill(); process.wait()


def boot(args):
    media = args.media.resolve(strict=True)
    manifest = json.loads((media/'manifest.json').read_text())
    firmware = media/'qemu-pe.bin'
    if sha256(firmware)!=manifest['firmware_sha256'] or sha256(media/'winpe.jpg')!=manifest['wallpaper_sha256']:
        raise ValueError('Firmware or reference wallpaper differs from the build manifest')
    if args.run_dir:
        work = args.run_dir.resolve()
        if not work.is_relative_to(ROOT/'build') or any(work.is_relative_to(ROOT/'build'/p) for p in ('winpe-live-view','winpe-native-live')):
            raise ValueError('Choose a fresh project build directory for the run')
        work.mkdir(parents=True,exist_ok=False,mode=0o700)
    else:
        work = Path(tempfile.mkdtemp(prefix='arm-pe-run-',dir=media.parent))
    print('QEMU evidence directory:',work,flush=True)
    os.chdir(work)  # Use short relative Unix socket names even with a long host project path.
    title = 'ARM32 WinPE - '+work.name+' ['+str(os.getpid())+']'
    usr = ROOT/'.deps/qemu/sysroot/usr'
    exe = ROOT/'build/qemu-full-a15/qemu-system-arm'
    argv = [str(exe),'-L',str(usr/'share/qemu'),'-name',title,'-machine','virt,gic-version=2,highmem=off',
            '-accel','tcg','-cpu','cortex-a15','-smp','1','-m','2048','-nodefaults','-nic','none','-no-reboot',
            '-no-shutdown','-display','none','-monitor','none','-S','-vnc','unix:vnc',
            '-qmp','unix:ctl,server=on,wait=off','-qtest','unix:hw,server=on,wait=off','-qtest-log','/dev/null',
            '-device','bochs-display,romfile=,addr=1','-device','usb-ehci,id=ehci,addr=2',
            '-device','usb-kbd,id=kbd,bus=ehci.0,port=1,usb_version=2',
            '-device','usb-tablet,id=mouse,bus=ehci.0,port=2,usb_version=2',
            '-device','loader,file='+str(firmware).replace(',',',,')+',addr=0x40200000,cpu-num=0,force-raw=on',
            '-serial','file:serial.log']
    env = dict(os.environ,LD_LIBRARY_PATH=f'{usr}/lib/x86_64-linux-gnu:{usr}/lib')
    started = time.monotonic()
    state = {'title':title,'media':str(media),'run':str(work),'firmware_sha256':manifest['firmware_sha256'],
             'qemu_sha256':sha256(exe),'created_at':time.strftime('%Y-%m-%dT%H:%M:%S%z'),'host_input_events':0}
    record(work/'argv.json',argv)
    with ExitStack() as stack:
        qlog = stack.enter_context((work/'qemu.log').open('wb'))
        vm = subprocess.Popen(argv,env=env,stdin=subprocess.DEVNULL,stdout=qlog,stderr=qlog)
        stack.callback(stop,vm)
        state.update(qemu_pid=vm.pid)
        record(work/'run.json',state)
        mon = Monitor(stack.enter_context(connection(Path('ctl'),vm)))
        memory = PhysicalMemory(stack.enter_context(connection(Path('hw'),vm)))
        if mon.call('query-name').get('name')!=title: raise RuntimeError('QEMU identity mismatch')
        live_dtb(memory,work/'virt.dtb')
        mon.call('cont')
        serial = work/'serial.log'
        deadline = time.monotonic()+90
        while time.monotonic()<deadline:
            msg = serial.read_bytes()
            rsdp = re.search(rb'WINPROBE ACPI RSDP=([0-9a-fA-F]+) GICD=',msg)
            if rsdp: break
            if vm.poll() is not None: raise RuntimeError('QEMU stopped before ACPI discovery')
            time.sleep(.04)
        else: raise RuntimeError('UEFI did not publish the ACPI root')
        mon.call('stop')
        if b'EFI dispatch' in serial.read_bytes(): raise RuntimeError('Missed the firmware ACPI setup window')
        with (work/'firmware.log').open('w') as log:
            def note(text): print(text,file=log)
            resources = virt_resources(memory,mon.call,work/'virt.dtb',ROOT,note)
            install_ssdt(memory,int(rsdp.group(1),16),resources,True,work,FIXTURE,ROOT,note)
        mon.call('cont')
        window = viewer('./vnc') if args.view else None
        stack.callback(stop,window)
        if window: state.update(viewer_pid=window.pid)
        record(work/'run.json',state)
        with Image.open(media/'winpe.jpg') as source:
            reference = source.convert('RGB')
        samples = []
        first_wallpaper = False
        budget = args.seconds if args.seconds is not None else (None if window else 360)
        state['state']='running'
        record(work/'run.json',state)
        try:
            while vm.poll() is None and (window is None or window.poll() is None):
                age = round(time.monotonic()-started,2)
                frame = snapshot(mon,work,work/'latest.png')
                score = wallpaper_score(frame,reference)
                samples.append(dict(elapsed=age,dimensions=frame.size,wallpaper=score))
                if score['fraction']>.06 and not first_wallpaper:
                    frame.save(work/'first-wallpaper.png'); first_wallpaper = True
                if len(samples)%4==0:
                    record(work/'frames.json',samples)
                if budget is not None and age>=budget: break
                time.sleep(3)
            if vm.poll() is None:
                frame = snapshot(mon,work,work/'final.png')
                state.update(final_wallpaper=wallpaper_score(frame,reference),final_status=mon.call('query-status'),
                             final_png_sha256=sha256(work/'final.png'))
            elif vm.returncode:
                raise RuntimeError(f'QEMU exited with {vm.returncode}')
        finally:
            record(work/'frames.json',samples)
            state.update(state='stopped',elapsed_seconds=round(time.monotonic()-started,2),
                         exit_boot_services=b'WINPROBE ExitBootServices = 0x0000000000000000' in serial.read_bytes())
            record(work/'run.json',state)


def capture(args):
    work = args.run_dir.resolve(strict=True)
    state = json.loads((work/'run.json').read_text())
    if state.get('run')!=str(work) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]*',args.name):
        raise ValueError('Requires a run created by this launcher and a simple capture name')
    os.chdir(work)
    dest = work/(args.name+'.png')
    if dest.exists(): raise FileExistsError(dest)
    with socket.socket(socket.AF_UNIX) as channel:
        channel.settimeout(8); channel.connect('ctl')
        with channel.makefile('rwb') as fp:
            mon = Monitor(fp)
            if mon.call('query-name').get('name')!=state['title']: raise RuntimeError('QEMU identity mismatch')
            snapshot(mon,work,dest)
            print(dest)


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='action',required=True)
    b = sub.add_parser('boot'); b.add_argument('media',type=Path); b.add_argument('--run-dir',type=Path)
    b.add_argument('--view',action='store_true',help='open and own a separate TigerVNC window on this host')
    b.add_argument('--seconds',type=float,help='automatically stop this instance after the specified duration')
    c = sub.add_parser('capture'); c.add_argument('run_dir',type=Path); c.add_argument('name')
    a = p.parse_args()
    if a.action == 'boot':
        if a.seconds is not None and a.seconds<=0: p.error('Use a positive duration')
        boot(a)
    else: capture(a)

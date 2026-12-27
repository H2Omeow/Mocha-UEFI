#!/usr/bin/python3 -B
"""Ask the real graphics kernel of Windows 15035, in QEMU, whether it accepts the driver. Host only.

A private copy of the original 15035 ARM32 PE boots with ../../qemu-halext-timer/run.py's machine. There is no GK20A in
that machine: the driver is either the build whose GPU is the model of ../model ("model": all of km/ and hw/ runs), or
the one with the small engine of km/soft.c ("soft"). The device is the tablet's ACPI node, put into this machine's tables
by firmware.py, because the graphics kernel refuses a display adapter that is neither on the PCI nor on the ACPI bus.
What this shows is the side towards Windows: start, page tables, paging, submission, fences, interrupts, recovery from an
error and from a hang, and that the basic display driver keeps the screen. Nothing about the real chip.
The driver is signed with one throwaway key that never leaves memory; test signing is on in that guest only.
gputest.c does the calls and counts what went wrong; record.py explains the rest. Takes three to six minutes.

--d3d lends the PE the Direct3D files of the same Windows' desktop image and shows what programs get to see (dxlook.c); with
--without the same without the driver, to compare. --inf gives mochagpu.inf to the installer of Windows (drvload): it reads
the file and stages all of it, and refuses it in the end, because there is no signed catalogue.
"""
import argparse
import json
import os
from pathlib import Path
import struct
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
for folder in ('windows-desktop/avwifi-package', 'touch/package', 'windows-desktop/sdmmc3-driver', 'windows-desktop',
               'touch-platform', 'triad-r7/qemu-halext-timer'):
    sys.path.insert(0, str(ROOT / folder))
import run as lab                                              # noqa: E402
from package import signer                                      # noqa: E402

CLASS = '{4d36e968-e325-11ce-bfc1-08002be10318}'
CLOCK = '2026-11-29T12:00:00'
need = lab.need
SERVICE = r'HKLM\SYSTEM\CurrentControlSet\Services\mochagpu'
TOOLS = 'X:\\Windows\\System32\\'
HEAD = r'''@echo off
wpeinit
set "D="
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do if exist %%d:\MOCHACI.TAG set "D=%%d:"
if not defined D goto :off
cd /d "%D%\"
reg query HKLM\SYSTEM\CurrentControlSet\Control /v SystemStartOptions > INFO.TXT
'''
TAIL = r'''echo FINISHED>DONE.TXT
:off
wpeutil shutdown
'''
NODE = r'HKLM\SYSTEM\CurrentControlSet\Enum\ACPI\MOCH0016'
RECORD = f'reg query {SERVICE}\\Record'
ALL = [f'reg query {SERVICE} /s', f'reg query {NODE} /s', TOOLS + 'gputest.exe all', RECORD]
D3D = [TOOLS + 'gputest.exe', TOOLS + 'dxlook.exe', RECORD]
INF = [TOOLS + 'gputest.exe', r'drvload X:\Windows\mocha\mochagpu.inf', TOOLS + 'gputest.exe', f'reg query {SERVICE} /s',
       f'reg query {NODE} /s', r'type X:\Windows\inf\setupapi.offline.log']
LENT = ('dxgi.dll d3d11.dll d3d10warp.dll d3d9.dll D3D12.dll D3DSCache.dll d3d10level9.dll D3DCompiler_47.dll d3d10_1core.dll '
        'd3d10core.dll dxilconv.dll').split()           # with what they need and the PE does not have


def script(commands):
    return HEAD + ''.join(c + ' >> INFO.TXT 2>&1\n' for c in commands) + TAIL


def text(value, kind=1):
    return dict(t=kind, value=(value + ('\0\0' if kind == 7 else '\0')).encode('utf-16le'))


def number(value):
    return dict(t=4, value=value.to_bytes(4, 'little'))


def values(hive, node, table):
    hive.node_set_values(node, [dict(key=k, **v) for k, v in table.items()])


def path(hive, node, *names):
    for name in names:
        node = hive.node_get_child(node, name) or hive.node_add_child(node, name)
    return node


def add_device(hive, extra=None, post=False, off=False):
    """post: leave out the value that keeps Windows from taking the device for the one that made the first picture
    off: installed, but switched off, as with "disable" in the device manager"""
    select = lab.hive_node(hive, 'Select')
    now = [hive.value_value(v)[1] for v in hive.node_values(select) if hive.value_key(v) == 'Current'][0]
    top = lab.hive_node(hive, 'ControlSet%03d' % int.from_bytes(now[:4], 'little'))
    values(hive, path(hive, top, 'Services', 'mochagpu'), {
        'Type': number(1), 'Start': number(3), 'ErrorControl': number(0), 'Group': text('Video'),
        'ImagePath': text('\\SystemRoot\\System32\\drivers\\mochagpu.sys', 2)})
    values(hive, path(hive, top, 'Control', 'Class', CLASS, '0009'), {
        'DriverDesc': text('Mocha GPU test'), 'ProviderName': text('Mocha'), 'MatchingDeviceId': text('acpi\\moch0016'),
        'InfSection': text('Mocha'), 'DriverVersion': text('0.1.0.0'), 'DriverDate': text('12-26-2026'),
        # without a name here the graphics kernel gives the adapter up; the file does not exist yet
        'UserModeDriverName': text('mochaum.dll\0mochaum.dll\0mochaum.dll', 7)})
    values(hive, path(hive, top, 'Enum', 'ACPI', 'MOCH0016', '0'), {
        'HardwareID': text('ACPI\\VEN_MOCH&DEV_0016\0ACPI\\MOCH0016\0*MOCH0016', 7), 'Service': text('mochagpu'),
        'ClassGUID': text(CLASS), 'Driver': text(CLASS + '\\0009'), 'DeviceDesc': text('Mocha GPU test'),
        'Mfg': text('Mocha'), 'ConfigFlags': number(int(off)), 'Capabilities': number(0x30)})
    if not post:
        values(hive, path(hive, top, 'Control', 'GraphicsDrivers'), {'DisableAutoAcpiPostDeivce': number(1)})
    for (where, name), value in (extra or {}).items():
        node = path(hive, top, *where.split('\\'))
        hive.node_set_value(node, dict(key=name, **value))


FIRMWARE = ROOT / '.deps/gk20a-format-8e2ed51f/stock/NETB_img.bin'      # for the graphics unit, out of the tablet's Android


def patient(connection, plain=lab.Monitor):
    """The machine answers late when this computer has much else to do."""
    connection.settimeout(120)
    return plain(connection)


def test(work, out, build, firmware, smp, timeout, commands=ALL, extra=None, files=(), post=False, off=False, engine='model',
         device=True):
    """files: (path on this computer, path below /Windows, or with a / in front the whole path)
    device: whether to enter the device in the registry, or a function that does it in another way
    engine: which build runs, or the whole path of a file that is signed already"""
    folder = work / 'drivers'
    folder.mkdir()
    with signer('QEMU-LOAD-TEST-ONLY', work) as (_, sign):
        (folder / 'mochagpu.sys').write_bytes(engine.read_bytes() if isinstance(engine, Path) else
                                              sign('mochagpu.sys', (build / f'mochagpu-{engine}.sys').read_bytes()))
    lab.CLOCK, lab.GUEST, lab.Monitor = CLOCK, script(commands), patient
    plain, done = lab.run, []

    def run(prog, *a, **k):
        r = plain(prog, *a, **k)
        if prog == 'wimlib-imagex' and a[0] == 'update' and not done:
            done.append(1)
            boot, hive_path = a[1], work / 'SYSTEM'
            hive_path.write_bytes(plain('wimlib-imagex', 'extract', boot, '1', '/Windows/System32/config/SYSTEM',
                                        '--to-stdout').stdout)
            hive = lab.hivex_module().Hivex(str(hive_path), write=True)
            if callable(device):
                device(hive)
            elif device:
                add_device(hive, extra, post, off)
            hive.commit(str(hive_path))
            add = [(build / 'gputest.exe', 'System32/gputest.exe'), (hive_path, 'System32/config/SYSTEM'),
                   (folder / 'mochagpu.sys', 'System32/drivers/mochagpu.sys'), *files]
            plain('wimlib-imagex', 'update', boot, '1',
                  input=''.join(f'add "{p}" "{t if str(t).startswith("/") else f"/Windows/{t}"}"\n' for p, t in add).encode())
        if prog == 'mcopy' and str(a[-1]).endswith('efi/microsoft/boot/bcd'):
            bcd = work / 'bcd'
            bcd.write_bytes((lab.MEDIA / 'efi/microsoft/boot/bcd').read_bytes())
            hive = lab.hivex_module().Hivex(str(bcd), write=True)
            manager = lab.hive_node(hive, 'Objects\\{9dea862c-5cdd-4e70-acc1-f32b344d4795}\\Elements\\23000003')
            loader = hive.value_value(hive.node_values(manager)[0])[1].decode('utf-16le').strip('\0')
            elements = lab.hive_node(hive, f'Objects\\{loader}\\Elements')
            node = hive.node_get_child(elements, '16000049') or hive.node_add_child(elements, '16000049')
            hive.node_set_value(node, dict(key='Element', t=3, value=b'\1'))
            hive.commit(str(bcd))
            plain('mcopy', '-o', '-i', a[1], bcd, '::/efi/microsoft/boot/bcd')
        return r
    lab.run = run
    try:
        guest_dir = work / 'guest'
        guest_dir.mkdir()
        image, _ = lab.prepare(guest_dir, False)
        image_name = firmware / ('fw-gpu4' if smp == 4 else 'fw-gpu') / 'u-boot.bin'
        return lab.guest(guest_dir, image, image_name, smp, False, timeout, out)
    finally:
        lab.run = plain


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('build', type=Path, help='a folder that build.py --out has filled')
    ap.add_argument('firmware', type=Path, help='a folder that firmware.py has filled')
    ap.add_argument('out', type=Path)
    ap.add_argument('--smp', type=int, default=1, choices=(1, 4))
    ap.add_argument('--timeout', type=int, default=420)
    ap.add_argument('--engine', choices=('model', 'soft'), default='model')
    ap.add_argument('--latched', type=int, metavar='N', help='as if N starts of this build had not come to an end: the driver '
                    'must leave the hardware alone. Only for a build of the present sources')
    ap.add_argument('--off', action='store_true', help='the device is installed switched off, and switched on when the desktop is there')
    ap.add_argument('--no-file', action='store_true', help='without the firmware file: the driver must start without 3D')
    ap.add_argument('--post', action='store_true', help='without DisableAutoAcpiPostDeivce: the start must be refused')
    ap.add_argument('--d3d', action='store_true', help='what programs get to see through Direct3D')
    ap.add_argument('--without', action='store_true', help='the device has no driver')
    ap.add_argument('--inf', action='store_true', help='the installation file instead of ready entries in the registry')
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    commands = INF if args.inf else D3D if args.d3d else ALL
    if args.off:
        commands = [TOOLS + 'gputest.exe on', *commands]
    files = [] if args.no_file else [(FIRMWARE, 'System32/drivers/NETB_img.bin')]
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-pe-') as tmp:
        if args.inf:
            files += [(HERE.parent / 'mochagpu.inf', 'mocha/mochagpu.inf'), (FIRMWARE, 'mocha/NETB_img.bin'),
                      (Path(tmp) / 'drivers/mochagpu.sys', 'mocha/mochagpu.sys')]
        if args.d3d:
            files.append((args.build.resolve() / 'dxlook.exe', 'System32/dxlook.exe'))
            for name in LENT:
                p = Path(tmp) / name
                p.write_bytes(lab.run('wimlib-imagex', 'extract', lab.MEDIA / 'sources/install.wim', '1',
                                      '/Windows/System32/' + name, '--to-stdout').stdout)
                files.append((p, 'System32/' + name))
        if args.latched is not None:
            sys.path.insert(0, str(HERE.parent))
            from build import number as build_number
            latch = Path(tmp) / 'mochagpu.dat'
            latch.write_bytes(struct.pack('<6I', 0x4b47504d, build_number(), args.latched, 7, 0, 0).ljust(4096, b'\0'))
            files.append((latch, 'System32/drivers/mochagpu.dat'))
        seen = test(Path(tmp), args.out.resolve(), args.build.resolve(), args.firmware.resolve(), args.smp, args.timeout,
                    commands, files=files, post=args.post, off=args.off, engine=args.engine,
                    device=not args.without and not args.inf)
    (args.out / 'result.json').write_text(json.dumps(seen, indent=1) + '\n')
    print(seen['end'], seen['seconds'], seen['done'])
    print('\n'.join(seen['info']))


if __name__ == '__main__':
    main()

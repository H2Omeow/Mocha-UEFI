#!/usr/bin/env python3
"""Compare Win32 input layouts from the RS5 ARM compiler/SDK and the companion."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
VERSION = '10.0.17763.0'
VC = '14.15.26726'
WINUSER_SHA256 = '11287874ade783db35a0a4e08e0aa92151762e2c85253e536d6d1d0789e461bc'
LABELS = [
    *('sizeof.' + name for name in ['pointer', 'POINT', 'RECT', 'POINTER_INFO', 'POINTER_TOUCH_INFO', 'INPUT']),
    *('POINTER_INFO.' + name for name in 'pointerType pointerId frameId pointerFlags sourceDevice hwndTarget ptPixelLocation ptHimetricLocation ptPixelLocationRaw ptHimetricLocationRaw dwTime historyCount InputData dwKeyStates PerformanceCount ButtonChangeType'.split()),
    *('POINTER_TOUCH_INFO.' + name for name in 'pointerInfo touchFlags touchMask rcContact rcContactRaw orientation pressure'.split()),
    *('INPUT.' + name for name in 'type mi.dx mi.dy mi.mouseData mi.dwFlags mi.time mi.dwExtraInfo'.split()),
    *'PT_TOUCH POINTER_FLAG_INRANGE POINTER_FLAG_INCONTACT POINTER_FLAG_CANCELED POINTER_FLAG_DOWN POINTER_FLAG_UPDATE POINTER_FLAG_UP TOUCH_MASK_CONTACTAREA TOUCH_MASK_ORIENTATION TOUCH_MASK_PRESSURE INPUT_MOUSE MOUSEEVENTF_MOVE MOUSEEVENTF_LEFTDOWN MOUSEEVENTF_LEFTUP MOUSEEVENTF_VIRTUALDESK MOUSEEVENTF_ABSOLUTE TOUCH_FEEDBACK_DEFAULT'.split(),
]


def coff_table(path):
    data = path.read_bytes()
    machine, sections = struct.unpack_from('<HH', data)
    optional_size = struct.unpack_from('<H', data, 16)[0]
    if machine != 0x1c4 or optional_size != 0:
        raise ValueError(f'{path}: expected an ARMNT COFF object')
    for i in range(sections):
        header = 20 + i * 40
        if data[header:header + 8].rstrip(bytes(1)) == b'.mtabi':
            size, pos, relocations, _, count = struct.unpack_from('<IIIIH', data, header + 16)
            if count or relocations or size != 4 * len(LABELS):
                raise ValueError(f'{path}: expected {len(LABELS)} constant integers')
            return dict(zip(LABELS, struct.unpack_from(f'<{len(LABELS)}I', data, pos)))
    raise ValueError(f'{path}: missing .mtabi section')


def win(path):
    return 'Z:' + str(path.absolute()).replace('/', chr(92))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kit', type=Path, default=ROOT.parent / '.deps/wdk-rs5', help='RS5 EWDK subset root')
    parser.add_argument('--um', type=Path, default=ROOT / '.build/reference/um', help='RS5 user-mode SDK includes')
    parser.add_argument('--ucrt', type=Path, default=ROOT / '.build/reference/ucrt', help='RS5 Universal CRT includes')
    parser.add_argument('--clang', type=Path, default=ROOT.parent / 'desktop/.build/tools/usr/bin/clang-18')
    parser.add_argument('--report', type=Path, default=ROOT / '.build/sdk-abi.json')
    args = parser.parse_args()
    winuser = next((p for p in args.um.iterdir() if p.name.lower() == 'winuser.h'), None)
    if winuser is None or digest(winuser) != WINUSER_SHA256:
        raise SystemExit('Expected the Windows SDK 10.0.17763.0 WinUser.h')
    source = ROOT / 'tests/sdk_abi.c'
    build = ROOT / '.build'
    build.mkdir(exist_ok=True)
    host = args.kit / f'VC/{VC}/bin/Hostx64'
    cl = host / 'arm/cl.exe'
    shared = args.kit / 'Include' / VERSION / 'shared'
    includes = (args.um, shared, args.ucrt, args.kit / 'VC' / VC / 'include')
    with tempfile.TemporaryDirectory(prefix='sdk-abi-', dir=build) as name:
        temp = Path(name)
        reference, companion = temp / 'sdk.obj', temp / 'companion.obj'
        env = os.environ.copy()
        env.update(WINEPREFIX=str(temp / 'wine'), WINEARCH='win64', WINEDEBUG='-all',
                   WINEPATH=win(cl.parent) + ';' + win(host / 'x64'), WINEDLLOVERRIDES='mscoree,mshtml=')
        try:
            subprocess.run(['wine', str(cl), '/nologo', '/c', '/TC', '/WX', '/D_ARM_=1',
                            '/D_MT=1', '/DWINVER=0x0A00', '/D_WIN32_WINNT=0x0A00', '/DMT_MICROSOFT_SDK=1',
                            *['/I' + win(p) for p in includes], '/Fo' + win(reference), win(source)],
                           env=env, cwd=temp, check=True, timeout=90)
        finally:
            subprocess.run(['wineserver', '-k'], env=env, check=False, timeout=15)
        subprocess.run([str(args.clang.absolute()), '--target=armv7-pc-windows-msvc', '-mthumb',
                        '-std=c11', '-ffreestanding', '-fno-builtin', '-Werror', '-c', str(source),
                        '-o', str(companion)], cwd=temp, check=True, timeout=30)
        sdk = coff_table(reference)
        app = coff_table(companion)
    if sdk != app:
        raise SystemExit(json.dumps({k: {'sdk': sdk[k], 'companion': app[k]} for k in sdk if sdk[k] != app[k]}, indent=2))
    report = {'SDK': VERSION, 'WinUser.h_sha256': WINUSER_SHA256, 'MSVC': VC,
              'cl.exe_sha256': digest(cl), 'companion_compiler': 'Clang 18 ARMNT', 'COFF_machine': '0x01c4',
              'matching_values': len(app), 'layouts_and_constants': app}
    args.report.write_text(json.dumps(report, indent=2) + chr(10))
    print(f'{len(app)} ARMNT layout/flag values agree, SDK {VERSION} + MSVC {VC} vs companion. {args.report}')


if __name__ == '__main__':
    main()

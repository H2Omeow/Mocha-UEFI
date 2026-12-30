#!/usr/bin/python3 -B
"""Build window-test.exe (see README.md). Host only.

  build.py --issue     build into build/windows-triad-r7/gpu-window-test-3, check it against the files of the 15035 image, write receipt.json
  build.py --verify    build again and compare with receipt.json and with that folder
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


direct = load('mocha_direct3d_build', TRIAD / 'gpu-direct3d/build.py')      # the compiler, and Microsoft's headers as it finds them
image = load('mocha_uac_probe_build', TRIAD / 'uac-probe-1/build.py')       # the files of the image that is installed on the card
OUT, RECEIPT = ROOT / 'build/windows-triad-r7/gpu-window-test-3', HERE / 'receipt.json'
FILES = 'window-test.exe', 'WINDOW-TEST.cmd'
SOURCES = 'window-test.c', 'WINDOW-TEST.cmd', 'build.py', 'test.py', 'on_arm.py'
# Microsoft's va_start goes on from the address of the last named argument, and clang does not keep them there: version 1 printed what lay
# around in memory and stopped on the tablet at once
ARGUMENTS = TRIAD / 'gpu-direct3d/um/compat/arguments.h'
FLAGS = ['-std=gnu11', '-O2', '-ffreestanding', '-fms-extensions', '-fms-compatibility-version=19.15', '-fno-stack-protector', '-fno-vectorize',
         '-fno-slp-vectorize', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-missing-field-initializers', '-Wno-cast-function-type',
         '-Wno-unknown-pragmas', '-Wno-ignored-pragma-intrinsic', '-Wno-missing-braces', '-D_WIN32_WINNT=0x0A00', '-DWINVER=0x0A00',
         '-DNTDDI_VERSION=0x0A000003', '-DWIN32_LEAN_AND_MEAN']
ARM = ['--target=thumbv7-pc-windows-msvc', '-D_ARM_=1', '-D_ARM_WINAPI_PARTITION_DESKTOP_SDK_AVAILABLE=1']
USED = {'kernel32.dll': 'CreateFileW ExitProcess FlushFileBuffers GetCommandLineW GetLastError GetModuleHandleW GetProcAddress GetStdHandle GetTickCount LoadLibraryW '
                        'SetThreadExecutionState Sleep WriteFile',
        'user32.dll': 'AdjustWindowRect ClientToScreen CreateWindowExW DefWindowProcW DestroyWindow DispatchMessageW FillRect GetDC GetSystemMetrics '
                      'LoadCursorW PeekMessageW RegisterClassW ReleaseDC SetProcessDPIAware SetWindowPos ValidateRect wvsprintfA',
        'gdi32.dll': 'BitBlt CreateCompatibleDC CreateDIBSection CreateSolidBrush DeleteObject GdiFlush SelectObject'}
sha = lambda b: hashlib.sha256(b).hexdigest()


def make(work, flags, machine, *more):
    """window-test.exe for one processor, and what is wrong with it"""
    libs = []
    for dll, names in USED.items():
        text = work / (dll + '.def')
        text.write_text(f'LIBRARY {dll}\nEXPORTS\n' + ''.join(f' {n}\n' for n in names.split()))
        libs.append(text.with_suffix('.lib'))
        direct.tool('lld-link-18', '/lib', '/machine:' + machine, f'/def:{text}', f'/out:{libs[-1]}')
    obj, exe = work / 'window-test.obj', work / 'window-test.exe'
    for command in (['clang-18', *flags, *FLAGS, *more, *direct.overlay(work), '-include', ARGUMENTS, '-c', HERE / 'window-test.c', '-o', obj],
                    ['lld-link-18', '/machine:' + machine, '/nodefaultlib', '/entry:start', '/subsystem:console,10.0', '/osversion:10.0', '/dynamicbase',
                     '/nxcompat', '/opt:ref', '/Brepro', '/incremental:no', f'/out:{exe}', obj, *libs]):
        done = direct.tool(*command, check=False)
        if done.returncode:
            raise SystemExit('FAIL: ' + (done.stderr or done.stdout)[:4000])
    return exe.read_bytes()


def build():
    with tempfile.TemporaryDirectory(dir='/dev/shm') as t:
        return {'window-test.exe': make(Path(t), ARM, 'arm'), 'WINDOW-TEST.cmd': (HERE / 'WINDOW-TEST.cmd').read_bytes()}


def check(data):
    """Is every function there on the tablet? user32 and gdi32 of 15035 hand some on, but they name them all."""
    for dll, there in image.stock(list(USED)).items():
        missing = set(USED[dll].split()) - there.exports
        image.need(not missing, f'{dll} has no {sorted(missing)}')
    image.need(image.Image(data).machine == 0x1c4, 'not a program for the tablet')


def main():
    if sys.argv[1:] not in (['--issue'], ['--verify']):
        raise SystemExit(__doc__)
    made = build()
    files = {n: dict(bytes=len(d), sha256=sha(d)) for n, d in made.items()}
    sources = {n: sha((HERE / n).read_bytes()) for n in SOURCES}
    if sys.argv[1] == '--issue':
        check(made['window-test.exe'])
        OUT.mkdir(parents=True, exist_ok=True)
        for n, d in made.items():
            (OUT / n).write_bytes(d)
        RECEIPT.write_text(json.dumps(dict(
            what='a test program for the tablet: does the desktop show all of what a program puts into its window', label='离线',
            files=files, sources_sha256=sources, arguments_h_sha256=sha(ARGUMENTS.read_bytes()), functions_are_in_15035=True, signed=False, board='not contacted'), indent=1, ensure_ascii=False) + '\n')
    r = json.loads(RECEIPT.read_text())
    image.need(r['files'] == files and r['sources_sha256'] == sources, 'receipt.json is about something else')
    image.need(all((OUT / n).read_bytes() == d for n, d in made.items()), f'{OUT} holds something else')
    print('OK', ' '.join(f'{n} {f["bytes"]} {f["sha256"][:16]}' for n, f in files.items()), '| receipt', sha(RECEIPT.read_bytes()))


if __name__ == '__main__':
    main()

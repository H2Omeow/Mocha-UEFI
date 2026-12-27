#!/usr/bin/python3
"""Build/audit this one ARM COFF object. No linker, image tools, or target execution."""
import argparse
import hashlib
from pathlib import Path
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CC = ROOT / 'desktop/.build/tools/usr/bin/clang-18'
INC = ROOT / 'build/windows-avwifi-15035/check/sdk/usr/share/mingw-w64/include'
FLAGS = ('--target=armv7-w64-windows-gnu', '-mthumb', '-mcpu=cortex-a15', '-std=gnu11', '-Os',
         '-fms-extensions', '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-mno-stack-arg-probe',
         '-Wall', '-Wextra', '-Werror', '-isystem', str(INC))
ETW = 'StartTraceW EnableTraceEx2 ControlTraceW OpenTraceW ProcessTrace CloseTrace'.split()
KERNEL = 'CreateFileW GetFileInformationByHandle CloseHandle GetLastError GetCurrentProcessId GetTickCount'.split()


def audit(data):
    machine, sections, timestamp, table, count, optional, _ = struct.unpack_from('<HHIIIHH', data)
    if (machine, timestamp, optional) != (0x1c4, 0, 0):
        raise ValueError('not a deterministic ARMNT COFF object')
    if any(data[20+40*j:28+40*j] == b'.drectve' for j in range(sections)):
        raise ValueError('unexpected linker directives')
    strings = table+18*count
    defs, undefs, j = set(), set(), 0
    while j < count:
        raw, _, sec, _, storage, aux = struct.unpack_from('<8sIhHBB', data, table+18*j)
        if storage == 2:
            if raw[:4] == bytes(4):
                offset = strings+struct.unpack_from('<I', raw, 4)[0]
                raw = data[offset:data.index(bytes(1), offset)]
            (defs if sec else undefs).add(raw.rstrip(bytes(1)).decode('ascii'))
        j += 1+aux
    imports = {'__imp_'+n for n in ETW+KERNEL}
    if defs != {'ml_begin', 'ml_finish'} or undefs != imports | {'ml_line'}:
        raise ValueError(f'unexpected COFF exports/imports: {sorted(defs)} / {sorted(undefs)}')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path, help='new object path (an identical existing object is accepted)')
    p.add_argument('--test', action='store_true', help='also compile/run the native mock tests with ASan and UBSan')
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-etw-unit-') as scratch:
        work = Path(scratch)
        if args.test:
            exe = work/'host-test'
            subprocess.run(['gcc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-g', '-O1', '-fshort-wchar',
                            '-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-no-pie',
                            HERE/'monitor_test.c', '-o', exe], check=True)
            subprocess.run([exe], check=True)
        copies = []
        for name in ('one.obj','two.obj'):
            obj = work/name
            subprocess.run([CC, *FLAGS, '-c', HERE/'monitor.c', '-o', obj], check=True)
            copies.append(obj.read_bytes())
        a, b = copies
        if a != b:
            raise ValueError('different ARM object bytes across identical builds')
        audit(a)
        try:
            with args.output.open('xb') as out:
                out.write(a)
        except FileExistsError:
            if args.output.is_symlink() or not args.output.is_file() or args.output.read_bytes() != a:
                raise ValueError('refusing to replace existing output') from None
    print(f'{args.output}: ARMNT COFF, {len(a)} bytes, sha256={hashlib.sha256(a).hexdigest()}')
    print('ADVAPI32:', ', '.join(ETW), '\nKERNEL32:', ', '.join(KERNEL))
    print('Launcher supplies ml_line; no CRT, compiler helpers or default-library directives.')


if __name__ == '__main__':
    main()

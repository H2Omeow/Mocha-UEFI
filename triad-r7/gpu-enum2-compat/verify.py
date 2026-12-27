#!/usr/bin/python3
"""Build an import-free ARM32 test container and replay it without Windows."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import pefile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KIT = ROOT / '.deps/wdk-rs5'
VERSION = '10.0.17763.0'
LLVM = ROOT / 'desktop/.build/tools/usr'
CC = LLVM / 'bin/clang-18'
LD = LLVM / 'lib/llvm-18/bin/lld-link'
API = 'MochaEnum2TakeDisplay'


def require(condition, why):
    if not condition:
        raise ValueError(why)


def build(work):
    inc = KIT / 'Include' / VERSION
    paths = [inc / 'km', inc / 'shared', inc / 'km/crt', KIT / 'VC/14.15.26726/include']
    # The held kit has mixed-case includes on a case-sensitive host filesystem.
    roots = [{'type': 'directory', 'name': str(p), 'contents': [
        {'type': 'file', 'name': f.name, 'external-contents': str(f)}
        for f in sorted(p.iterdir()) if f.is_file()]} for p in paths]
    (work / 'vfs.json').write_text(json.dumps({'version': 0, 'case-sensitive': False, 'roots': roots}))
    flags = ['--target=thumbv7-pc-windows-msvc', '-mcpu=cortex-a15', '-mfpu=none',
             '-mno-unaligned-access', '-ffreestanding', '-fno-vectorize', '-fno-slp-vectorize',
             '-mno-incremental-linker-compatible', '-fms-extensions', '-fms-compatibility-version=19.15',
             '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-D_ARM_=1', '-D_KERNEL_MODE=1',
             '-D_WIN32_WINNT=0x0A00', '-DNTDDI_VERSION=0x0A000003', '-DDXGKDDI_INTERFACE_VERSION=0x300e',
             '-ivfsoverlay', 'vfs.json']
    for p in paths:
        flags.extend(('-isystem', str(p)))
    # This trimmed kit lacks the user-mode umbrella. Only an unrelated palette
    # pointer needs a forward declaration. All used thunk types come from the WDK.
    (work / 'kit_types.h').write_text('#include <ntddk.h>\n#include <windef.h>\n'
                                     'typedef struct tagPALETTEENTRY PALETTEENTRY;\n#include <d3dkmthk.h>\n')
    flags.extend(('-include', 'kit_types.h'))
    subprocess.run([CC, *flags, '-c', HERE / 'selector.c', '-o', 'selector.obj'], cwd=work, check=True)
    subprocess.run([LD, '/dll', '/noentry', '/nodefaultlib', '/machine:arm', '/subsystem:console,10.00',
                    '/timestamp:0', '/export:' + API, '/out:replay.dll', 'selector.obj'], cwd=work, check=True)
    image = work / 'replay.dll'
    pe = pefile.PE(str(image))
    h = pe.OPTIONAL_HEADER
    require((pe.FILE_HEADER.Machine, h.Magic, h.AddressOfEntryPoint) == (0x1c4, 0x10b, 0), 'not a no-entry ARMNT PE32')
    require([s.name for s in pe.DIRECTORY_ENTRY_EXPORT.symbols] == [API.encode()], 'wrong test exports')
    require(not any(h.DATA_DIRECTORY[i].Size for i in (1, 4, 9, 13)), 'unexpected imports, signature, TLS or delay imports')
    require(not any(s.Characteristics & 0x80000000 for s in pe.sections), 'unexpected writable section')
    return image


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--verify', action='store_true', help='run all checks (also the default)')
    ap.parse_args()
    from replay import run
    with tempfile.TemporaryDirectory(prefix='mocha-enum2-') as tmp:
        work = Path(tmp)
        dll = build(work)
        again = work / 'again'
        again.mkdir()
        require(dll.read_bytes() == build(again).read_bytes(), 'non-reproducible replay image')
        stats = run(dll)
        print(json.dumps({'armnt_pe_sha256': hashlib.sha256(dll.read_bytes()).hexdigest(),
                          'armnt_pe_bytes': dll.stat().st_size, 'reproducible': True,
                          'imports': [], 'cpu_replay': stats, 'windows_or_hardware_run': False}, indent=2))


if __name__ == '__main__':
    main()

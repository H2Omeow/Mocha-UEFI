#!/usr/bin/python3 -B
"""Build ScreenFit.exe for Windows 10 ARM32 15035 (this computer only; no network, no device).

--write creates 屏幕调整/ScreenFit.exe and receipt.json; --verify rebuilds and compares. 屏幕调整 is the folder for the tablet. Every imported function is looked up in
the export tables of 15035's own DLLs, taken read-only from the original install.wim.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KIT = HERE / '屏幕调整'
LLVM = ROOT / 'desktop/.build/tools/usr'
WIM = ROOT / '.deps/windows-media/15035-arm32/sources/install.wim'
IMPORTS = {
    'kernel32': 'GetCommandLineW GetStdHandle WriteFile AttachConsole ExitProcess GetModuleHandleW',
    'user32': 'EnumDisplaySettingsExW ChangeDisplaySettingsExW QueryDisplayConfig DisplayConfigGetDeviceInfo '
              'DisplayConfigSetDeviceInfo SetProcessDpiAwarenessContext RegisterClassExW CreateWindowExW DefWindowProcW '
              'GetMessageW DispatchMessageW TranslateMessage PostQuitMessage ShowWindow SetWindowPos InvalidateRect '
              'GetClientRect BeginPaint EndPaint DrawTextW SetTimer KillTimer LoadCursorW SystemParametersInfoW '
              'SetForegroundWindow DestroyWindow',
    'gdi32': 'CreateFontW CreateSolidBrush SelectObject DeleteObject SetTextColor SetBkMode RoundRect GetStockObject '
             'CreateCompatibleDC CreateCompatibleBitmap PatBlt BitBlt DeleteDC',
}


def need(ok, why):
    if not ok:
        raise SystemExit('FAIL: ' + why)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def link(work):
    env = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join(
        str(LLVM / p) for p in ('lib/x86_64-linux-gnu', 'lib/llvm-18/lib')))
    go = lambda *a: subprocess.run([str(x) for x in a], env=env, cwd=work, check=True)
    go(LLVM / 'bin/clang-18', '--target=thumbv7-pc-windows-msvc', '-mcpu=cortex-a15', '-Os', '-ffreestanding', '-fno-stack-protector',
       '-Wall', '-Wextra', '-Werror', '-c', HERE / 'screenfit.c', '-o', 'screenfit.obj')
    for dll, names in IMPORTS.items():
        (work / f'{dll}.def').write_text(f'LIBRARY {dll}.dll\nEXPORTS\n' + ''.join(f' {n}\n' for n in names.split()))
        go(LLVM / 'bin/lld-link-18', '/lib', '/machine:arm', f'/def:{dll}.def', f'/out:{dll}.lib')
    go(LLVM / 'bin/lld-link-18', '/machine:arm', '/subsystem:windows,10.00', '/entry:start', '/nodefaultlib', '/dynamicbase',
       '/nxcompat', '/timestamp:0', '/out:ScreenFit.exe', 'screenfit.obj', *(d + '.lib' for d in IMPORTS))
    return (work / 'ScreenFit.exe').read_bytes()


def check(raw, work):
    """The header Windows ARM32 wants, no writable code, and every import present in 15035."""
    import pefile
    pe = pefile.PE(data=raw)
    need(pe.FILE_HEADER.Machine == 0x1c4 and pe.OPTIONAL_HEADER.Subsystem == 2, 'not an ARM32 window program')
    need(pe.OPTIONAL_HEADER.DllCharacteristics & 0x140 == 0x140, 'no ASLR or no NX')
    need(not any(s.Characteristics & 0xa0000000 == 0xa0000000 for s in pe.sections), 'writable code')
    wanted = {d.dll.decode().lower(): sorted(i.name.decode() for i in d.imports) for d in pe.DIRECTORY_ENTRY_IMPORT}
    subprocess.run(['7z', 'e', '-y', '-bso0', '-bsp0', '-o' + str(work / 'dll'), str(WIM),
                    *(f'Windows/System32/{d}' for d in wanted)], check=True)
    for dll, names in wanted.items():
        have = {e.name.decode() for e in pefile.PE(str(work / 'dll' / dll)).DIRECTORY_ENTRY_EXPORT.symbols if e.name}
        need(set(names) <= have, f'{dll} of 15035 lacks {set(names) - have}')
    return wanted


def build():
    with tempfile.TemporaryDirectory(prefix='mocha-screen-fit-', dir='/var/tmp') as tmp:
        work = Path(tmp)
        raw = link(work)
        imports = check(raw, work)
    receipt = dict(label='离线', output=dict(name='ScreenFit.exe', bytes=len(raw), sha256=sha(raw), signed=False),
                   sources={n: sha((HERE / n).read_bytes()) for n in ('win.h', 'screenfit.c', 'build.py')},
                   scripts={f.name: sha(f.read_bytes()) for f in sorted(KIT.glob('*.cmd'))},
                   imports_found_in_15035=imports)
    return raw, receipt


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    raw, receipt = build()
    if args.write:
        (KIT / 'ScreenFit.exe').write_bytes(raw)
        (HERE / 'receipt.json').write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n')
    else:
        need((KIT / 'ScreenFit.exe').read_bytes() == raw, 'ScreenFit.exe is not this build')
        need(json.loads((HERE / 'receipt.json').read_text()) == receipt, 'receipt.json differs')
    print('OK', receipt['output'])


if __name__ == '__main__':
    main()

#!/usr/bin/python3 -B
"""Build mochacpu.sys, which tells temperatures and speed of the processors and sets their speed, and cputest.exe, which tries it. Host only: signs
nothing, writes no card.

--out DIR builds into DIR only. --write puts both in build/windows-triad-r7/cpu-dvfs-2 and creates receipt.json, once each.
--verify builds again and compares with both.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KIT = ROOT / '.deps/wdk-rs5'
LLVM = ROOT / 'desktop/.build/tools/usr'
OUT = ROOT / 'build/windows-triad-r7/cpu-dvfs-2'
RECEIPT = HERE / 'receipt.json'
NAME = 'mochacpu'
DRIVER = ['driver.c', 'thermal.c', 'clock.c', 'rail.c', 'trip.c', 'level.c']
INCLUDES = [KIT / p for p in ('Include/10.0.17763.0/km', 'Include/10.0.17763.0/shared', 'Include/10.0.17763.0/km/crt',
                              'VC/14.15.26726/include')]
LIBS = KIT / 'Lib/10.0.17763.0/km/arm'
FLAGS = ['--target=thumbv7-pc-windows-msvc', '-fms-extensions', '-fms-compatibility-version=19.15', '-Os', '-ffunction-sections',
         '-fdata-sections', '-D_ARM_=1', '-D_KERNEL_MODE=1', '-D_WIN32_WINNT=0x0A00', '-DNTDDI_VERSION=0x0A000003', '-DPOOL_NX_OPTIN=1']
KERNEL = ['-fstack-protector-strong', '-Xclang', '-cfguard']
WARN = ['-Wall', '-Wextra', '-Werror', '-Wno-unknown-pragmas', '-Wno-ignored-attributes', '-Wno-ignored-pragma-intrinsic',
        '-Wno-microsoft', '-Wno-pragma-pack', '-Wno-missing-field-initializers', '-Wno-missing-braces', '-Wno-sizeof-array-div']
PROGRAM = {'kernel32': ['GetStdHandle', 'WriteFile', 'CreateFileW', 'DeviceIoControl', 'GetLastError', 'ExitProcess', 'Sleep',
                        'GetTickCount', 'SetThreadExecutionState', 'GetCommandLineW', 'CreateThread']}


def need(ok, message):
    if not ok:
        raise SystemExit('FAIL: ' + message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def tool(name, *args, cwd=None):
    env = dict(os.environ, LD_LIBRARY_PATH=f"{LLVM / 'lib/x86_64-linux-gnu'}:{LLVM / 'lib/llvm-18/lib'}")
    done = subprocess.run([str(LLVM / 'bin' / name), *map(str, args)], env=env, cwd=cwd, capture_output=True, text=True)
    need(not done.returncode, f'{name}: {done.stderr[-6000:]}{done.stdout[-3000:]}')
    return done.stdout


def overlay(work):
    """The kit's headers include each other without minding upper and lower case."""
    path = work / 'case.json'
    path.write_text(json.dumps({'version': 0, 'case-sensitive': False, 'roots': [
        {'type': 'directory', 'name': str(d), 'contents': [
            {'type': 'file', 'name': f.name, 'external-contents': str(f)} for f in sorted(d.iterdir()) if f.is_file()]}
        for d in INCLUDES]}))
    return ['-ivfsoverlay', str(path)] + [x for d in INCLUDES for x in ('-isystem', str(d))]


def driver(work, out, source=HERE / 'src', ready=None, new=None):
    """source, ready, new: for a check with one thing wrong. Another folder with the sources, one with all objects, and the only file
    that has to be compiled again."""
    folder = work / 'driver'
    folder.mkdir(parents=True)
    kit = overlay(folder)
    for name in DRIVER:                                         # relative paths: nothing of this computer gets into the image
        if ready and name != new:
            shutil.copyfile(ready / (name + '.obj'), folder / (name + '.obj'))
            continue
        tool('clang-18', *FLAGS, *KERNEL, *WARN, *kit, '-c', name, '-o', folder / (name + '.obj'), cwd=source)
    (folder / 'loadcfg.S').write_text('.globl __dynamic_value_reloc_table\n.set __dynamic_value_reloc_table, 0\n')
    tool('clang-18', FLAGS[0], '-c', folder / 'loadcfg.S', '-o', folder / 'loadcfg.obj')
    tool('lld-link-18', '/driver', '/machine:arm', '/subsystem:native,10.00', '/entry:GsDriverEntry', '/nodefaultlib', '/opt:ref',
         '/dynamicbase', '/nxcompat', '/guard:cf', '/integritycheck', '/tsaware:no', '/timestamp:0', '/release',
         f"/map:{out / (NAME + '.map')}", f"/out:{out / (NAME + '.sys')}", *(folder / (n + '.obj') for n in DRIVER),
         folder / 'loadcfg.obj', f'/libpath:{LIBS}', 'ntoskrnl.lib', 'hal.lib', 'bufferoverflowfastfailk.lib',
         'cfg_support_v1.lib', 'libcntpr.lib')
    return out / (NAME + '.sys')


def program(work, out):
    folder = work / 'program'
    folder.mkdir(parents=True)
    tool('clang-18', *FLAGS, *WARN, '-fno-stack-protector', '-ffreestanding', *overlay(folder), '-c', 'cputest.c', '-o',
         folder / 'cputest.obj', cwd=HERE / 'src')
    for dll, names in PROGRAM.items():
        (folder / f'{dll}.def').write_text(f'LIBRARY {dll}.dll\nEXPORTS\n' + ''.join(f' {n}\n' for n in names))
        tool('lld-link-18', '/lib', '/machine:arm', f'/def:{dll}.def', f'/out:{dll}.lib', cwd=folder)
    tool('lld-link-18', '/machine:arm', '/subsystem:console,10.00', '/entry:start', '/nodefaultlib', '/dynamicbase', '/nxcompat',
         '/timestamp:0', f"/map:{out / 'cputest.map'}", f"/out:{out / 'cputest.exe'}", 'cputest.obj', *(f'{dll}.lib' for dll in PROGRAM), cwd=folder)
    return out / 'cputest.exe'


def describe(path):
    import pefile
    pe = pefile.PE(str(path), fast_load=True)
    pe.parse_data_directories(directories=[1])
    imports = {e.dll.decode().lower(): sorted(i.name.decode() for i in e.imports) for e in pe.DIRECTORY_ENTRY_IMPORT}
    need(path.suffix == '.exe' or not pe.OPTIONAL_HEADER.DllCharacteristics & 0x8000, path.name + ' would be refused as a driver')
    return dict(sha256=sha(path.read_bytes()), bytes=path.stat().st_size, imports=imports)


def content(path):
    """The linker writes symbols that share an address in no fixed order."""
    return sorted(path.read_text().splitlines()) if path.suffix == '.map' else path.read_bytes()


def build(out):
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-cpu-') as tmp, ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(driver, Path(tmp), out), pool.submit(program, Path(tmp), out)]
        files = [j.result() for j in jobs]
    return {f.name: describe(f) for f in files}


def receipt(out):
    sys.path.insert(0, str(ROOT / 'touch-platform'))
    import verify_wdk
    files = build(out)
    files[NAME + '.map'] = dict(sorted_lines_sha256=sha('\n'.join(content(out / (NAME + '.map'))).encode()))
    return dict(label='离线', what='unsigned driver that reads temperatures and speed of the processors and sets their speed, and its test program', signed=False,
                on_card=False, on_board=False, files=files,
                sources_sha256={f.name: sha(f.read_bytes()) for f in [*sorted((HERE / 'src').iterdir()), HERE / 'CPU-TEST.cmd']},
                tools_sha256={n: sha((LLVM / 'bin' / n).read_bytes()) for n in ('clang-18', 'lld-link-18')},
                windows_kit_files_checked=verify_wdk.verified_inputs(), build_py_sha256=sha(Path(__file__).read_bytes()))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--out', type=Path)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        print(json.dumps(build(args.out.resolve()), indent=1))
        return
    names = [NAME + '.sys', NAME + '.map', 'cputest.exe']
    if args.write:
        need(not OUT.exists() and not RECEIPT.exists(), 'output or receipt exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-cpu-out-') as tmp:
        out = Path(tmp)
        now = receipt(out)
        if args.verify:
            need(json.loads(RECEIPT.read_text()) == now, 'receipt.json differs from this build')
            for n in names:
                need(content(OUT / n) == content(out / n), f'{n} differs from this build')
        else:
            OUT.mkdir(parents=True)
            for n in names:
                shutil.copyfile(out / n, OUT / n)
            RECEIPT.write_text(json.dumps(now, indent=1, ensure_ascii=False) + '\n')
    print(NAME + '.sys', now['files'][NAME + '.sys']['sha256'], now['files'][NAME + '.sys']['bytes'], 'bytes')
    print('OK')


if __name__ == '__main__':
    main()

#!/usr/bin/python3 -B
"""Build mochadisp.sys, the tablet's screen in several sizes for Windows. Host only: signs nothing, writes no card.

--out DIR builds into DIR only. --write puts the driver and its symbol list in build/windows-triad-r7/display-modes-2 and creates
receipt.json, once each. --verify builds again and compares with both.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KIT = ROOT / '.deps/wdk-rs5'
LLVM = ROOT / 'desktop/.build/tools/usr'
OUT = ROOT / 'build/windows-triad-r7/display-modes-2'
RECEIPT = HERE / 'receipt.json'
NAME = 'mochadisp'
SHIPPED = [NAME + '.sys', NAME + '.map']
INCLUDES = [KIT / p for p in ('Include/10.0.17763.0/km', 'Include/10.0.17763.0/shared', 'Include/10.0.17763.0/km/crt',
                              'VC/14.15.26726/include')]
LIBS = KIT / 'Lib/10.0.17763.0/km/arm'
FLAGS = ['--target=thumbv7-pc-windows-msvc', '-fms-extensions', '-fms-compatibility-version=19.15', '-O2', '-mfpu=none',
         '-ffunction-sections', '-fdata-sections', '-fstack-protector-strong', '-Xclang', '-cfguard', '-D_ARM_=1',
         '-D_KERNEL_MODE=1', '-D_WIN32_WINNT=0x0A00', '-DNTDDI_VERSION=0x0A000003', '-DDXGKDDI_INTERFACE_VERSION=0x700A',
         '-DPOOL_NX_OPTIN=1']
WARN = ['-Wall', '-Wextra', '-Werror', '-Wno-unknown-pragmas', '-Wno-ignored-attributes', '-Wno-ignored-pragma-intrinsic',
        '-Wno-microsoft', '-Wno-pragma-pack', '-Wno-missing-field-initializers', '-Wno-unused-parameter',
        '-Wno-missing-braces', '-Wno-sign-compare', '-Wno-switch', '-Wno-unused-function']


def need(ok, message):
    if not ok:
        raise SystemExit('FAIL: ' + message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def tool(name, *args, cwd=None):
    env = dict(os.environ, LD_LIBRARY_PATH=f"{LLVM / 'lib/x86_64-linux-gnu'}:{LLVM / 'lib/llvm-18/lib'}")
    done = subprocess.run([str(LLVM / 'bin' / name), *map(str, args)], env=env, cwd=cwd, capture_output=True, text=True)
    need(not done.returncode, f'{name}: {done.stderr[-6000:]}{done.stdout[-3000:]}')
    return done


def overlay(work):
    """The kit's headers include each other without minding upper and lower case."""
    path = work / 'case.json'
    path.write_text(json.dumps({'version': 0, 'case-sensitive': False, 'roots': [
        {'type': 'directory', 'name': str(d), 'contents': [
            {'type': 'file', 'name': f.name, 'external-contents': str(f)} for f in sorted(d.iterdir()) if f.is_file()]}
        for d in INCLUDES]}))
    return ['-ivfsoverlay', str(path)] + [x for d in INCLUDES for x in ('-isystem', str(d))]


def number():
    """What the latch in km/watch.c knows a build by: it changes with every source file."""
    digest = hashlib.sha256(b''.join(f.name.encode() + b'\0' + f.read_bytes() for f in sorted((HERE / 'km').iterdir()))).digest()
    return int.from_bytes(digest[:4], 'little') | 1


def compile_to(work, top=HERE, only='*'):
    """top/km, or the files of it that "only" fits, as objects in work. The compiler sees paths relative to top: nothing of this
    computer gets into the image."""
    sources = [s for s in sorted((top / 'km').glob(only)) if s.suffix in ('.c', '.S')]
    kit = overlay(work)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda s: tool('clang-18', *(FLAGS[:1] if s.suffix == '.S' else
                                                   [*FLAGS, *WARN, f'-DMDM_BUILD={number():#x}u', *kit]),
                                     '-c', s.relative_to(top), '-o', work / (s.stem + '.obj'), cwd=top), sources))
    (work / 'loadcfg.S').write_text('.globl __dynamic_value_reloc_table\n.set __dynamic_value_reloc_table, 0\n')
    tool('clang-18', FLAGS[0], '-c', work / 'loadcfg.S', '-o', work / 'loadcfg.obj')


def link(work, out):
    tool('lld-link-18', '/driver', '/machine:arm', '/subsystem:native,10.00', '/entry:GsDriverEntry', '/nodefaultlib',
         '/opt:ref', '/dynamicbase', '/nxcompat', '/guard:cf', '/integritycheck', '/tsaware:no', '/timestamp:0', '/release',
         f"/map:{out / (NAME + '.map')}", f"/out:{out / (NAME + '.sys')}", *sorted(work.glob('*.obj')),
         f'/libpath:{LIBS}', 'ntoskrnl.lib', 'hal.lib', 'bufferoverflowfastfailk.lib', 'cfg_support_v1.lib', 'libcntpr.lib')


def build(out):
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-display-') as tmp:
        compile_to(Path(tmp))
        link(Path(tmp), out)
    return describe(out / (NAME + '.sys'))


def describe(path):
    import pefile
    pe = pefile.PE(str(path), fast_load=True)
    pe.parse_data_directories(directories=[1])
    need(not pe.OPTIONAL_HEADER.DllCharacteristics & 0x8000, 'Windows would refuse it as a session driver')
    return dict(sha256=sha(path.read_bytes()), bytes=path.stat().st_size,
                imports={e.dll.decode().lower(): sorted(i.name.decode() for i in e.imports) for e in pe.DIRECTORY_ENTRY_IMPORT})


def content(path):
    """The linker writes symbols that share an address in no fixed order."""
    return sorted(path.read_text().splitlines()) if path.suffix == '.map' else path.read_bytes()


def receipt(out):
    """Everything that goes in, and what comes out."""
    sys.path.insert(0, str(ROOT / 'touch-platform'))
    import verify_wdk
    files = {NAME + '.sys': build(out)}
    files[NAME + '.map'] = dict(sorted_lines_sha256=sha('\n'.join(content(out / (NAME + '.map'))).encode()))
    ours = [f for d in ('km', 'test') for f in sorted((HERE / d).iterdir()) if f.is_file()]
    return dict(label='离线', what='unsigned Windows display driver: the panel in several sizes', signed=False, on_card=False,
                on_board=False, latch=f'{number():#010x}', files=files,
                sources_sha256={str(f.relative_to(HERE)): sha(f.read_bytes()) for f in ours},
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
        print(json.dumps(build(args.out), indent=1))
        return
    if args.write:
        need(not OUT.exists() and not RECEIPT.exists(), 'output or receipt exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-display-build-') as tmp:
        out = Path(tmp)
        now = receipt(out)
        if args.write:
            OUT.mkdir(parents=True)
            for n in SHIPPED:
                (OUT / n).write_bytes((out / n).read_bytes())
            RECEIPT.write_text(json.dumps(now, indent=1, ensure_ascii=False) + '\n')
            print('written:', now['files'][NAME + '.sys']['sha256'])
            return
        need(now == json.loads(RECEIPT.read_text()), 'the receipt does not fit any more')
        for n in SHIPPED:
            need(content(out / n) == content(OUT / n), n + ' differs')
    print('PASS: built again, same files and same receipt')


if __name__ == '__main__':
    main()

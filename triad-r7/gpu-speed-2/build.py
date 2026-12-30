#!/usr/bin/python3 -B
"""Build gpu-speed.exe (see README.md). Host only.

  build.py --out FOLDER    only there
  build.py --issue         build into build/windows-triad-r7/gpu-speed-2, check it against the files of the 15035 image, write receipt.json
  build.py --verify        build again and compare with receipt.json and with that folder
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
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
OUT, RECEIPT = ROOT / 'build/windows-triad-r7/gpu-speed-2', HERE / 'receipt.json'
FILES = 'gpu-speed.exe', 'GPU-SPEED.cmd'
SOURCES = ('gpu-speed.c', 'clock.c', 'clock.h', 'shaders.h', 'shaders.py', 'imports.txt', 'GPU-SPEED.cmd', 'played.c', 'build.py', 'test.py')
OTHERS = 'gpu-direct3d/test/runtime.c', 'gpu-direct3d/test/gfx.h', 'gpu-direct3d/test/shaders.py', 'gpu-direct3d/um/crt.c', 'gpu-windows-driver-9/include/mocha_gpu_abi.h'
ELSEWHERE = {'__chkstk': 'ntdll.dll'}
sha = lambda b: hashlib.sha256(b).hexdigest()


def compile_all(work, sources, flags):
    base = [f for f in direct.FLAGS if f != '-w'] + direct.C + ['-Wformat', '-Wuninitialized', '-Wsometimes-uninitialized', '-Werror', '-Wno-ignored-pragma-intrinsic',
                                                               '-Wno-pragma-pack', '-Wno-ignored-attributes', '-Wno-macro-redefined', '-Wno-extern-initializer',
                                                               '-Wno-unknown-argument', '-Wno-microsoft', '-Wno-nonportable-include-path', '-Wno-deprecated-declarations']
    kit = [*direct.overlay(work), '-include', str(TRIAD / 'gpu-direct3d/um/compat/arguments.h'), '-I', str(TRIAD / 'gpu-windows-driver-9/include'), '-I', str(TRIAD / 'gpu-direct3d/test')]
    objects = []
    for s in sources:
        objects.append(work / (Path(s).name + '.obj'))
        done = direct.tool('clang-18', *[f for f in base if f not in flags[1]], *flags[0], *kit, '-c', s, '-o', objects[-1], check=False)
        if done.returncode or done.stderr.strip():
            raise SystemExit('FAIL: ' + done.stderr[:4000])
    return objects


def make(work):
    """The program for the tablet"""
    objects = compile_all(work, [HERE / 'gpu-speed.c', HERE / 'clock.c', TRIAD / 'gpu-direct3d/um/crt.c'], ([], []))
    out = work / 'gpu-speed.exe'
    done = direct.tool('lld-link-18', '/machine:arm', '/nodefaultlib', '/entry:start', '/subsystem:console,10.0', '/osversion:10.0', '/dynamicbase', '/nxcompat', '/opt:ref',
                       '/Brepro', '/incremental:no', f'/out:{out}', *objects, *direct.imports(work, HERE / 'imports.txt'),
                       direct.KIT / 'Lib/10.0.17763.0/km/arm/libcntpr.lib', check=False)
    if done.returncode:
        raise SystemExit('FAIL: ' + done.stderr[:4000])
    return out


def make_played(work):
    """The same for this computer's processor, with a tablet that is played: for test.py"""
    objects = compile_all(work, [HERE / 'gpu-speed.c', HERE / 'played.c'], (['--target=x86_64-pc-windows-msvc', '-D_AMD64_=1', '-DGPU_NAME=L""'], (
        direct.TARGET, '-D_ARM_=1', '-D_ARM_WINAPI_PARTITION_DESKTOP_SDK_AVAILABLE=1')))
    (work / 'other.c').write_text('int _fltused;\n')
    objects += compile_all(work, [work / 'other.c'], (['--target=x86_64-pc-windows-msvc', '-D_AMD64_=1'], (direct.TARGET, '-D_ARM_=1', '-D_ARM_WINAPI_PARTITION_DESKTOP_SDK_AVAILABLE=1')))
    wanted, dll = {}, None
    for line in ((HERE / 'imports.txt').read_text() + '\nkernel32.dll:\nGetEnvironmentVariableW __chkstk\n').splitlines():
        line = line.split('#')[0].strip()
        if line.endswith(':'):
            dll = line[:-1]
        elif line and dll != 'gdi32.dll':
            for f in line.split():
                wanted.setdefault(ELSEWHERE.get(f, dll), set()).add(f)
    libs = []
    for name, functions in wanted.items():
        text = work / (name + '.def')
        text.write_text(f'LIBRARY {name}\nEXPORTS\n' + ''.join(f'  {f}\n' for f in sorted(functions)))
        libs.append(text.with_suffix('.lib'))
        direct.tool('lld-link-18', '/lib', '/machine:x64', f'/def:{text}', f'/out:{libs[-1]}')
    out = work / 'gpu-speed.exe'
    direct.tool('lld-link-18', '/machine:x64', '/nodefaultlib', '/entry:start', '/subsystem:console', '/opt:ref', f'/out:{out}', *objects, *libs)
    return out


def check(path):
    """Is every function there on the tablet?"""
    image = load('mocha_uac_probe_build', TRIAD / 'uac-probe-1/build.py')   # the files of the image that is installed on the card
    import pefile
    pe = pefile.PE(str(path))
    if pe.FILE_HEADER.Machine != 0x1c4:
        raise SystemExit('FAIL: not a program for the tablet')
    used = {e.dll.decode().lower(): {i.name.decode() for i in e.imports} for e in pe.DIRECTORY_ENTRY_IMPORT}
    for dll, there in image.stock(list(used)).items():
        missing = used[dll] - there.exports
        if missing:
            raise SystemExit(f'FAIL: {dll} has no {sorted(missing)}')
    return {d: len(n) for d, n in sorted(used.items())}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    how = ap.add_mutually_exclusive_group(required=True)
    how.add_argument('--out', type=Path)
    how.add_argument('--issue', action='store_true')
    how.add_argument('--verify', action='store_true')
    a = ap.parse_args()
    done = subprocess.run([sys.executable, '-B', HERE / 'shaders.py', '--check'], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(done.stderr)
    with tempfile.TemporaryDirectory(dir='/dev/shm') as t:
        files = {'gpu-speed.exe': make(Path(t)).read_bytes(), 'GPU-SPEED.cmd': (HERE / 'GPU-SPEED.cmd').read_bytes()}
        if a.out:
            a.out.mkdir(parents=True, exist_ok=True)
            for n, d in files.items():
                (a.out / n).write_bytes(d)
            print({n: (len(d), sha(d)) for n, d in files.items()})
            return
        now = dict(label='离线', what='a test program for the tablet; it changes nothing but the speed of the GPU for some minutes',
                   files={n: dict(bytes=len(d), sha256=sha(d)) for n, d in files.items()}, functions_of_windows=check(Path(t) / 'gpu-speed.exe'),
                   sources_sha256={n: sha((HERE / n).read_bytes()) for n in SOURCES}, others_sha256={n: sha((TRIAD / n).read_bytes()) for n in OTHERS})
    if a.verify:
        if json.loads(RECEIPT.read_text()) != now or any((OUT / n).read_bytes() != d for n, d in files.items()):
            raise SystemExit('FAIL: receipt.json or the files differ from this build')
    else:
        OUT.mkdir(parents=True, exist_ok=True)
        for n, d in files.items():
            (OUT / n).write_bytes(d)
        RECEIPT.write_text(json.dumps(now, indent=1, ensure_ascii=False) + '\n')
    print({n: (len(d), sha(d)) for n, d in files.items()})
    print('OK')


if __name__ == '__main__':
    main()

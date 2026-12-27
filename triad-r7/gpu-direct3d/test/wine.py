#!/usr/bin/python3 -B
"""Is the test program itself right? Its parts 2 and 3 (runtime.c: any program's way through Direct3D 11) run here on Wine's Direct3D,
which has nothing to do with our driver: every scene has to come out right. Host only, on a screen of its own that nobody sees.

  wine.py [--prefix FOLDER] [--write]    FOLDER: a wine prefix to use again; making one takes most of the time and 1.7 GB, which
                                         without --prefix are in /var/tmp for the time of the check. Never two at once with one prefix.
                                         --write stores the result in ../checks-wine.json

Part 2 stopped on the tablet on 2026-12-27 because the test program lost every object that it had made. The compiler for Windows works
out the arguments of a call from right to left, whichever processor it is for, so this check sees such a mistake too.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import build                                                    # noqa: E402

SOURCES = ['mochad3d.c', 'runtime.c']
# part 1 needs our driver
NO_PART_1 = '#include "gfx.h"\nconst GFX direct = { "driver alone" };\nvoid gpu_words(void) { }\nint _fltused;\n'
# Wine 12.0 has no triangle numbers in pixel shaders and says so ("Unhandled sysval semantic 0x7"); our GPU has shown them right
NOT_IN_WINE = {'which triangle it is', 'which triangle it is and which side of it is seen'}
ELSEWHERE = {'__chkstk': 'ntdll.dll'}                           # what Wine keeps in another place than the tablet's Windows


def make(work):
    """mochad3d.exe for this computer's processor"""
    flags = [f for f in build.FLAGS + build.C if f not in (build.TARGET, '-D_ARM_=1') and 'ARM_WINAPI' not in f]
    kit = build.overlay(work)
    (work / 'other.c').write_text(NO_PART_1)
    objects = []
    for s in [*(HERE / n for n in SOURCES), work / 'other.c']:
        objects.append(work / (s.stem + '.obj'))
        build.tool('clang-18', '--target=x86_64-pc-windows-msvc', *flags, '-D_AMD64_=1', '-DGPU_NAME=L""', '-I', HERE, *kit, '-c', s, '-o', objects[-1])
    wanted, dll = {}, None
    for line in (HERE / 'imports.txt').read_text().splitlines():
        line = line.split('#')[0].strip()
        if line.endswith(':'):
            dll = line[:-1]
        for f in line.split() if line and not line.endswith(':') else ():
            if not f.startswith('D3DKMT'):
                wanted.setdefault(ELSEWHERE.get(f, dll), set()).add(f)
    libs = []
    for name, functions in wanted.items():
        text = work / (name + '.def')
        text.write_text(f'LIBRARY {name}\nEXPORTS\n' + ''.join(f'  {f}\n' for f in sorted(functions)))
        libs.append(text.with_suffix('.lib'))
        build.tool('lld-link-18', '/lib', '/machine:x64', f'/def:{text}', f'/out:{libs[-1]}')
    out = work / 'mochad3d.exe'
    build.tool('lld-link-18', '/machine:x64', '/nodefaultlib', '/entry:start', '/subsystem:console', f'/out:{out}', *objects, *libs)
    return out


def play(program, prefix, part):
    """Into files and not into pipes: Wine's own programs in the background would hold those open."""
    env = dict(os.environ, WINEPREFIX=str(prefix), WINEDEBUG='-all,fixme+d3d_shader', WINEDLLOVERRIDES='mscoree=;mshtml=;winemenubuilder.exe=')
    said = program.parent / (part + '.txt')
    with open(said, 'wb') as f:
        code = subprocess.run(['xvfb-run', '-a', '-s', '-screen 0 1280x1024x24', 'wine', str(program), part], env=env, stdout=f,
                              stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=300).returncode
    subprocess.run(['wineserver', '-k'], env=env, timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return code, said.read_text(errors='replace').replace('\r', '')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--prefix', type=Path)
    p.add_argument('--write', action='store_true')
    a = p.parse_args()
    begin, results, wrong = time.time(), {}, 0
    place = a.prefix or Path('/var/tmp')
    if not (place / 'system.reg').exists() and shutil.disk_usage(place if place.exists() else place.resolve().parent).free < 4 << 30:
        raise SystemExit(f'not enough room for a new wine prefix at {place}: 1.7 GB and some to spare for everybody else')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-direct3d-wine-') as tmp:
        program = make(Path(tmp))
        prefix = (a.prefix or Path(tmp) / 'prefix').resolve()
        prefix.mkdir(parents=True, exist_ok=True)
        for part in ('runtime', 'window'):
            code, text = play(program, prefix, part)
            lines = text.splitlines()
            good = [l for l in lines if l.startswith('OK ')]
            bad = [l.split(': ', 1)[1] for l in lines if l.startswith(('NOT', '---'))]
            print('\n'.join(l for l in lines if 'warning' not in l and not l.startswith('X connection')), flush=True)
            missing = set(bad) & NOT_IN_WINE if 'Unhandled sysval semantic 0x7' in text else set()
            wrong += bool(set(bad) - missing or not good or f'{len(good) + len(bad)} tests, {len(bad)} wrong' not in lines)
            results[part] = dict(good=len(good), wrong=sorted(set(bad) - missing), wine_does_not_have=sorted(missing), exit=code)
    print(f'{"NOT" if wrong else "OK "} the test program on another Direct3D, {time.time() - begin:.0f} s')
    if a.write and not wrong:
        out = HERE.parent / 'checks-wine.json'
        out.write_text(json.dumps(dict(
            label='离线', what='parts 2 and 3 of the test program on the Direct3D of Wine; says nothing about our driver', results=results,
            wine=subprocess.run(['wine', '--version'], capture_output=True, text=True).stdout.strip(),
            sources_sha256={n: build.sha((HERE / n).read_bytes()) for n in (*SOURCES, 'gfx.h', 'shaders.h', 'wine.py')}), indent=1, ensure_ascii=False) + '\n')
        print(out.name, 'written')
    return bool(wrong)


if __name__ == '__main__':
    raise SystemExit(main())

#!/usr/bin/python3 -B
"""Is the test program itself right? Its parts 2 and 3 (runtime.c: any program's way through Direct3D 11) run here on Wine's Direct3D,
which has nothing to do with our driver: every scene has to come out right. Host only, on a screen of its own that nobody sees.

  wine.py [--prefix FOLDER] [--write]    FOLDER: a wine prefix to use again; making one takes most of the time and 1.7 GB, which
                                         without --prefix are in /var/tmp for the time of the check. Never two at once with one prefix.
                                         --write stores the result in ../checks-wine.json

Part 2 stopped on the tablet on 2026-12-27 because the test program lost every object that it had made. The compiler for Windows works
out the arguments of a call from right to left, whichever processor it is for, so this check sees such a mistake too.

The window is tried at 100 % and, as on the tablet, at 200 %. There a test that does not tell Windows that it knows about this reads the wrong
places of the screen: until 2026-12-30 it called one of three places wrong. That test is made here again, and has to do the same.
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
NO_PART_1 = '#include "gfx.h"\nconst GFX direct = { "driver alone" }, direct_new = { "driver alone, 10.1" };\nvoid gpu_words(void) { }\nint _fltused;\n'
# What Wine 12.0, or the OpenGL below it, does not have: only if it says so itself may the test fail
NOT_IN_WINE = {
    'Unhandled sysval semantic 0x7': {'which triangle it is', 'which triangle it is and which side of it is seen'},     # our GPU has shown them right
    "Backend can't handle opcode lod": {'which size of a picture fits'},
    "Backend can't handle opcode sample_pos": {'how many samples there are and where they lie'},
    'Unhandled interpolation mode 0x3': {'a value at a place that is covered'},
    'Unhandled interpolation mode 0x6': {'a value at the place of each sample'},
    'invalid explicit location 20 specified': {'corners with more than sixteen registers'},
    'format 28 may have 4 samples, but its support bits do not say so': {'four samples for the usual formats'},
    'format 28 is the first without 2 samples': {'a picture with two samples for each dot', 'two samples for the usual formats'},      # llvmpipe has 1 and 4
}
ELSEWHERE = {'__chkstk': 'ntdll.dll'}                           # what Wine keeps in another place than the tablet's Windows


KNOWS = '   SetProcessDPIAware();\n'


def make(work, knows=True):
    """mochad3d.exe for this computer's processor. knows: about enlarged windows"""
    sources = [HERE / n for n in SOURCES]
    if not knows:
        text = (HERE / 'runtime.c').read_text()
        if text.count(KNOWS) != 1:
            raise SystemExit('runtime.c does not say in one place that it knows about enlarged windows')
        sources[-1] = work / 'runtime.c'
        sources[-1].write_text(text.replace(KNOWS, ''))
    flags = [f for f in build.FLAGS + build.C if f not in (build.TARGET, '-D_ARM_=1') and 'ARM_WINAPI' not in f]
    kit = build.overlay(work)
    (work / 'other.c').write_text(NO_PART_1)
    objects = []
    for s in [*sources, work / 'other.c']:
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


def enlarge(prefix, percent):
    env = dict(os.environ, WINEPREFIX=str(prefix), WINEDEBUG='-all', WINEDLLOVERRIDES='mscoree=;mshtml=;winemenubuilder.exe=')
    subprocess.run(['xvfb-run', '-a', 'wine', 'reg', 'add', r'HKCU\Control Panel\Desktop', '/v', 'LogPixels', '/t', 'REG_DWORD', '/d', str(percent * 96 // 100), '/f'],
                   env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=200, check=True)
    subprocess.run(['wineserver', '-k'], env=env, timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def play(program, prefix, part):
    """Into files and not into pipes: Wine's own programs in the background would hold those open."""
    env = dict(os.environ, WINEPREFIX=str(prefix), WINEDEBUG='-all,fixme+d3d_shader', WINEDLLOVERRIDES='mscoree=;mshtml=;winemenubuilder.exe=')
    said = program.parent / (part + '.txt')
    with open(said, 'wb') as f:
        code = subprocess.run(['xvfb-run', '-a', '-s', '-screen 0 1280x1024x24', 'wine', str(program), *part.split()], env=env, stdout=f,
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
        (Path(tmp) / 'before').mkdir()
        before = make(Path(tmp) / 'before', knows=False)
        prefix = (a.prefix or Path(tmp) / 'prefix').resolve()
        prefix.mkdir(parents=True, exist_ok=True)
        for part, percent in (('runtime', 100), ('runtime old', 100), ('window', 100), ('window', 200), ('window', 200)):
            again = part + (f', {percent} %' if part == 'window' else '')
            unaware, again = again in results, again + ', as it was before' if again in results else again
            if part == 'window':
                enlarge(prefix, percent)
            code, text = play(before if unaware else program, prefix, part)
            lines = text.splitlines()
            good = [l for l in lines if l.startswith('OK ')]
            bad = [l.split(': ', 1)[1] for l in lines if l.startswith(('NOT', '---'))]
            print('\n'.join(l for l in lines if 'warning' not in l and 'dump_program_source' not in l and not l.startswith('X connection')), flush=True)
            if unaware:                                                 # the mistake of the tablet: one of three places, in the title bar
                shown = [l.split(' shows ')[1].split(';')[0] for l in lines if ' the desktop shows ' in l]
                same = bad == ['and in a window of another size'] and len(shown) == 3 and shown[0] != shown[1] == shown[2]
                wrong += not same
                results[again] = dict(finds_what_is_not_there=same, places=shown)
                continue
            missing = set(bad) & set().union(*(tests for reason, tests in NOT_IN_WINE.items() if reason in text))
            wrong += bool(set(bad) - missing or not good or f'{len(good) + len(bad)} tests, {len(bad)} wrong' not in lines)
            results[again] = dict(good=len(good), wrong=sorted(set(bad) - missing), wine_does_not_have=sorted(missing), exit=code)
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

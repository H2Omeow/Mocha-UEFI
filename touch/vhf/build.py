#!/usr/bin/env python3
"""Build the native ARM32 VHF source with the selected Microsoft KMDF client."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = HERE / '.build'
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / 'touch-platform'))
import verify_wdk as wdk
from stage_kmdf import CACHE, HEADERS, LIBRARIES

STEM = 'MochaTouchVhf'
CLIENT_MANIFEST = 'adba3c41dd120ddd193e60054b629c7a065de2e62ec9276f5d912788fabcc8c5'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_client_121():
    manifest = CACHE / 'manifest.json'
    if not manifest.is_file():
        raise SystemExit('Stage the 1.21 ARM client once with python3 touch/vhf/stage_kmdf.py')
    if digest(manifest) != CLIENT_MANIFEST:
        raise ValueError('KMDF 1.21 input manifest differs from the Microsoft EWDK extraction')
    files = json.loads(manifest.read_text())
    for relative, record in files.items():
        if digest(CACHE / relative) != record['sha256']:
            raise ValueError(f'Changed KMDF 1.21 input: {relative}')
    return len(files)


def win(path):
    return 'Z:' + str(path).replace('/', chr(92))


def compile_driver(temp, target):
    downlevel = target == '15035'
    minor = 21 if downlevel else 27
    ntddi = '0x0A000003' if downlevel else '0x0A000006'
    includes = [wdk.KIT / p for p in wdk.INCLUDES if '/wdf/' not in p]
    includes += [CACHE / HEADERS if downlevel else wdk.KIT / 'Include/wdf/kmdf/1.27']
    libraries = [wdk.KIT / wdk.LIBDIRS[0], CACHE / LIBRARIES if downlevel else wdk.KIT / wdk.LIBDIRS[1]]
    tools = wdk.KIT / 'VC/14.15.26726/bin/Hostx64'
    env = dict(os.environ, WINEPREFIX=str(temp / 'wine'), WINEARCH='win64', WINEDEBUG='-all',
               WINEPATH=win(tools / 'arm') + ';' + win(tools / 'x64'), WINEESYNC='0',
               VSCMD_SKIP_SENDTELEMETRY='1', VSLANG='1033', WINEDLLOVERRIDES='mscoree,mshtml=')
    flags = ['/nologo', '/c', '/TC', '/kernel', '/GS', '/guard:cf', '/O1', '/Gy',
             '/D_ARM_=1', '/D_WIN32_WINNT=0x0A00', '/DNTDDI_VERSION=' + ntddi,
             '/DKMDF_VERSION_MAJOR=1', f'/DKMDF_VERSION_MINOR={minor}']
    sources = [HERE / 'driver.c', HERE / 'report.c', HERE / 'poll.c', ROOT / 'touch-win32/contact.c']
    objects = []
    image = temp / (STEM + '.sys')
    map_file = temp / (STEM + '.map')
    try:
        for source in sources:
            obj = temp / (source.stem + '.obj')
            subprocess.run(['wine', tools / 'arm/cl.exe', *flags, *['/I' + win(p) for p in includes],
                            '/Fo' + win(obj), win(source)], cwd=temp, env=env, check=True, timeout=100)
            objects.append(win(obj))
        subprocess.run(['wine', tools / 'arm/link.exe', '/nologo', '/machine:arm', '/driver',
                        '/subsystem:native,10.00', '/entry:FxDriverEntry', '/nodefaultlib', '/Brepro',
                        '/opt:noref', '/dynamicbase', '/nxcompat', '/guard:cf', '/integritycheck',
                        '/out:' + win(image), '/map:' + win(map_file), *objects,
                        *['/libpath:' + win(p) for p in libraries], 'ntoskrnl.lib', 'hal.lib',
                        'wmilib.lib', 'vhfkm.lib', 'wdfdriverentry.lib', 'wdfldr.lib',
                        'bufferoverflowfastfailk.lib', 'libcntpr.lib', 'cfg_support_v1.lib'],
                       cwd=temp, env=env, check=True, timeout=60)
    finally:
        subprocess.run(['wineserver', '-k'], env=env, timeout=10, check=False)
    return image, map_file


def target_inf(target):
    text = (HERE / (STEM + '.inf')).read_text(encoding='ascii')
    if target == '15035':
        for old, new in [('KmdfLibraryVersion=1.27', 'KmdfLibraryVersion=1.21'),
                         ('Models,NTarm\n', 'Models,NTarm.10.0...15035\n'),
                         ('[Models.NTarm]', '[Models.NTarm.10.0...15035]')]:
            if text.count(old) != 1:
                raise ValueError(f'Missing source INF entry: {old}')
            text = text.replace(old, new)
    return text.replace('\n', '\r\n').encode('ascii')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', choices=['rs5', '15035'], default='rs5')
    parser.add_argument('--output', type=Path, help='override the default unsigned SYS path')
    args = parser.parse_args()
    directory = BUILD / '15035' if args.target == '15035' else BUILD
    output = (args.output or directory / (STEM + '.sys')).resolve()
    inf = target_inf(args.target)
    count = wdk.verified_inputs() + (check_client_121() if args.target == '15035' else 0)
    print(f'Verified {count} Microsoft EWDK input files for {args.target}', flush=True)
    BUILD.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='compile-', dir=BUILD) as scratch:
        image, map_file = compile_driver(Path(scratch), args.target)
        imports = wdk.inspect_image(image)
        if imports != {'ntoskrnl.exe', 'wdfldr.sys', 'hal.dll'}:
            raise ValueError(f'Unexpected ARM kernel imports: {imports}')
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(image, output)
        if not args.output:
            inf_path = directory / (STEM + '.inf')
            inf_path.write_bytes(inf)
            shutil.copyfile(map_file, BUILD / f'{STEM}-{args.target}.map')
            print(f'{digest(inf_path)}  {inf_path}')
    print(f'{digest(output)}  {output}')


if __name__ == '__main__':
    main()

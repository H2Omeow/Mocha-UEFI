#!/usr/bin/env python3
"""Build the SD function probe and desktop WLAN client for the actual ARMNT 15035 image."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
paths = runpy.run_path(str(HERE / 'build_paths.py'))
OUT = paths['OUTPUT'] / 'wifi'
INPUT = paths['INPUT']
KIT = ROOT / '.deps/wdk-rs5'
KMDF = ROOT / 'touch/vhf/.build/kmdf-1.21'
LLVM = ROOT / 'desktop/.build/tools/usr'
WIMTOOLS = ROOT / '.deps/windows-tools/wimlib-noble-1.14.4/sysroot/usr'
WIM = ROOT / '.deps/windows-media/15035-arm32/sources/install.wim'
PE = runpy.run_path(str(ROOT / 'desktop/build.py'))['PE']
SD_LIB_SHA = 'c54a4c5917761c89aa94c3da0a9bec095e8124e89a6893429583b3224fb39acf'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def witness(name, work):
    path = work / name
    if not path.exists():
        image_name = {'wdfldr.sys': 'WdfLdr.sys'}.get(name.lower(), name)
        relative = ('drivers/' if name.lower().endswith('.sys') else '') + image_name
        with path.open('wb') as target:
            subprocess.run([WIMTOOLS / 'bin/wimlib-imagex', 'extract', WIM, '1',
                            '/Windows/System32/' + relative, '--to-stdout'], stdout=target,
                           env=dict(os.environ, LD_LIBRARY_PATH=str(WIMTOOLS / 'lib/x86_64-linux-gnu')), check=True)
    pe = PE(path)
    if pe.machine != 0x1c4: raise ValueError(f'{name} is not ARMNT')
    return pe


def verify(target, subsystem, work):
    pe = PE(target)
    if (pe.machine, pe.magic, pe.subsystem, pe.entry & 1) != (0x1c4, 0x10b, subsystem, 1):
        raise ValueError(f'Unexpected PE header for {target}')
    imports = pe.imports()
    providers = {}
    for name, symbols in imports.items():
        provider = witness(name, work)
        missing = set(symbols) - provider.exports()
        if missing: raise ValueError(f'{name} lacks {sorted(missing)}')
        providers[name] = sha(work / name)
    return {'machine': 'ARMNT/PE32/Thumb', 'subsystem': subsystem, 'bytes': target.stat().st_size,
            'sha256': sha(target), 'imports': imports, 'witness_sha256': providers,
            'security_directory_bytes': pe.u32(pe.optional + 96 + 4 * 8 + 4)}


def driver(work, out):
    sdlib = INPUT / 'references/sdbus.lib'
    if sha(sdlib) != SD_LIB_SHA: raise ValueError('Different ARM EWDK sdbus.lib')
    includes = [KIT / 'Include/10.0.17763.0' / folder for folder in ('km', 'shared', 'km/crt')]
    includes += [KIT / 'VC/14.15.26726/include', KMDF / 'Include/wdf/kmdf/1.21']
    overlay = work / 'includes.json'
    roots = [{'type': 'directory', 'name': str(path), 'contents': [
        {'type': 'file', 'name': f.name, 'external-contents': str(f)} for f in sorted(path.iterdir()) if f.is_file()
    ]} for path in includes]
    overlay.write_text(json.dumps({'version': 0, 'case-sensitive': False, 'roots': roots}))
    clang = LLVM / 'bin/clang-18'
    flags = ['--target=thumbv7-pc-windows-msvc', '-fms-compatibility-version=19.15', '-fms-extensions', '-Os',
             '-ffunction-sections', '-fstack-protector-strong', '-mno-incremental-linker-compatible', '-Xclang', '-cfguard', '-D_ARM_=1', '-D_KERNEL_MODE=1',
             '-D_WIN32_WINNT=0x0A00', '-DNTDDI_VERSION=0x0A000003', '-DKMDF_VERSION_MAJOR=1', '-DKMDF_VERSION_MINOR=21',
             '-ivfsoverlay', str(overlay)]
    for path in includes: flags.extend(['-isystem', str(path)])
    objects = {}
    for name in ('wire', 'chip', 'fullmac', 'sdbus_ops', 'sdbus_io', 'stock', 'driver'):
        obj = work / (name + '.obj')
        subprocess.run([clang, *flags, '-c', HERE / (name + '.c'), '-o', obj], check=True)
        objects[name] = obj
    stock = INPUT / 'stock'
    expected = runpy.run_path(str(HERE / 'prepare_stock.py'))
    fw = stock / 'fw_bcmdhd.bin'
    nvram = stock / 'nvram-reference.bin'
    if sha(fw) != expected['FILES'][fw.name] or sha(stock / 'nvram.txt') != expected['FILES']['nvram.txt']:
        raise ValueError('Stock Xiaomi input SHA-256 mismatch')
    if nvram.read_bytes() != expected['pack']((stock / 'nvram.txt').read_bytes()):
        raise ValueError('Stock board calibration mismatch')
    asm = ['.section .rdata,"dr"']
    for name, blob in [('fw', fw), ('nvram', nvram)]:
        asm += ['.p2align 2', f'.globl mw_{name}_first', f'.globl mw_{name}_limit',
                f'mw_{name}_first:', f'.incbin "{blob}"', f'mw_{name}_limit:']
    (work / 'stock_data.S').write_text('\n'.join(asm) + '\n')
    subprocess.run([clang, '--target=thumbv7-pc-windows-msvc', '-mno-incremental-linker-compatible', '-c', work / 'stock_data.S', '-o', work / 'stock_data.obj'], check=True)
    # LINK supplies this load-config pointer as absolute zero for images without a dynamic relocation table.
    (work / 'loadcfg.S').write_text('.globl __dynamic_value_reloc_table\n.set __dynamic_value_reloc_table, 0\n')
    subprocess.run([clang, '--target=thumbv7-pc-windows-msvc', '-c', work / 'loadcfg.S', '-o', work / 'loadcfg.obj'], check=True)
    lib = KIT / 'Lib/10.0.17763.0/km/arm'
    framework = KMDF / 'Lib/wdf/kmdf/arm/1.21'
    link = LLVM / 'lib/llvm-18/bin/lld-link'
    backend = work / 'MochaFullmac.lib'
    backend_units = ('wire', 'chip', 'fullmac', 'sdbus_ops', 'sdbus_io', 'stock')
    # COFF libraries preserve input member names. Keep private temporary paths out of the archive.
    subprocess.run([link, '/lib', '/machine:arm', '/out:' + backend.name,
                    *[objects[name].name for name in backend_units], 'stock_data.obj'], cwd=work, check=True)
    subprocess.run([link, '/driver', '/machine:arm', '/subsystem:native,10.00', '/entry:FxDriverEntry', '/nodefaultlib',
                    '/opt:ref', '/dynamicbase', '/nxcompat', '/guard:cf', '/integritycheck', '/timestamp:0',
                    '/out:' + str(work / 'MochaSdio.sys'), objects['driver'], objects['sdbus_ops'], objects['wire'], work / 'loadcfg.obj', sdlib, '/libpath:' + str(lib), '/libpath:' + str(framework),
                    'ntoskrnl.lib', 'wdfdriverentry.lib', 'wdfldr.lib', 'hal.lib', 'wmilib.lib',
                    'bufferoverflowfastfailk.lib', 'cfg_support_v1.lib', 'libcntpr.lib'], check=True)
    report = verify(work / 'MochaSdio.sys', 1, work)
    (OUT / 'backend').mkdir(exist_ok=True)
    report['backend_library'] = {'name': backend.name, 'sha256': sha(backend), 'bytes': backend.stat().st_size}
    backend_sources = [name + '.c' for name in backend_units]
    backend_sources += ['wire.h', 'chip.h', 'fullmac.h', 'sdbus_ops.h', 'sdbus_io.h', 'probe_abi.h', 'prepare_stock.py', 'build.py', 'build_paths.py']
    report['backend_inputs_sha256'] = {name: sha(HERE / name) for name in sorted(backend_sources)}
    report['backend_inputs_sha256'].update({fw.name: sha(fw), nvram.name: sha(nvram)})
    os.replace(backend, OUT / 'backend' / backend.name)
    inf = (HERE / 'MochaSdio.inf').read_text()
    if 'ACPI' in inf or 'NTarm.10.0' not in inf or 'Class=System' not in inf: raise ValueError('Unexpected function INF')
    (work / 'MochaSdio.inf').write_bytes((chr(0xfeff) + inf.replace(chr(10), chr(13) + chr(10))).encode('utf-16le'))
    report.update(inf_driver_ver=next(line.split('=', 1)[1] for line in inf.splitlines() if line.startswith('DriverVer=')),
                  inf_sha256=sha(work / 'MochaSdio.inf'), signed=False, hardware_tested=False,
                  package_sources_sha256={name: sha(HERE / name) for name in ('driver.c', 'MochaSdio.inf')})
    out.mkdir(exist_ok=True)
    for name in ('MochaSdio.sys', 'MochaSdio.inf'): os.replace(work / name, out / name)
    return report


def desktop(work, out):
    link = LLVM / 'lib/llvm-18/bin/lld-link'
    libraries = []
    for name in ('kernel32', 'setupapi', 'wlanapi', 'shell32'):
        dll = name + '.dll'
        definition = work / (name + '.def')
        definition.write_text(f'LIBRARY {dll}\nEXPORTS\n' + '\n'.join(sorted(witness(dll, work).exports())) + '\n')
        library = work / (name + '.lib')
        subprocess.run([link, '/lib', '/machine:arm', '/def:' + str(definition), '/out:' + str(library)], check=True)
        libraries.append(library)
    clang = LLVM / 'bin/clang-18'
    flags = ['--target=armv7-pc-windows-msvc', '-mcpu=cortex-a15', '-mthumb', '-Os', '-std=c11', '-ffreestanding',
             '-fno-builtin', '-fno-stack-protector', '-mno-stack-arg-probe', '-Wall', '-Wextra', '-Werror']
    for name, source in [('client', HERE / 'client.c'), ('common', ROOT / 'desktop/common.c')]:
        subprocess.run([clang, *flags, '-c', source, '-o', work / (name + '.obj')], check=True)
    image = work / 'MochaWiFi.exe'
    subprocess.run([link, '/machine:arm', '/entry:mainCRTStartup', '/subsystem:console,6.02', '/timestamp:0',
                    '/dynamicbase', '/nxcompat', '/opt:ref', '/nodefaultlib', '/out:' + str(image),
                    work / 'client.obj', work / 'common.obj', *libraries], check=True)
    report = verify(image, 3, work)
    out.mkdir(exist_ok=True)
    os.replace(image, out / image.name)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--only', choices=('driver', 'desktop', 'both'), default='both')
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    for label, build in [('driver', driver), ('desktop', desktop)]:
        if args.only not in (label, 'both'): continue
        with tempfile.TemporaryDirectory(prefix=label + '-', dir=OUT) as tmp:
            report = build(Path(tmp), OUT / label)
            receipt = OUT / 'evidence' / (label + '-build.json')
            receipt.parent.mkdir(exist_ok=True)
            receipt.write_text(json.dumps(report, indent=2) + '\n')
            print(label, report['sha256'], report['bytes'], flush=True)


if __name__ == '__main__':
    main()

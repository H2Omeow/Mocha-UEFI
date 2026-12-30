#!/usr/bin/python3 -B
"""Build mochagpu.sys, the Windows driver of the Tegra K1's GK20A. Host only: signs nothing, writes no card.

The desktop itself is drawn by the GPU (km/screen.c, km/vidpn.c, km/panel.c), also turned. If the desktop does not come, the panel is
unplugged and plugged in again, and what Windows asked for is written to the card (km/history.c). Every start begins with an upright desktop
(km/upright.c). The clock follows the work and the temperature (hw/clock.c, hw/pace.c). A picture for the screen
does not say how it lies (km/object.c), so that the desktop can get another size while it lies sideways. The version before is
../gpu-windows-driver-9.

mochagpu.sys        the driver;
gputest.exe         a test program for the tablet (test/gputest.c), the one of version 1.

--out DIR builds into DIR only. --write puts the driver, its installation file and the test program in
build/windows-triad-r7/gpu-windows-driver-10 and creates receipt.json, once each. --verify builds again and compares with
both. NVIDIA's firmware file is not part of the output; the receipt names it by size and checksum only.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KIT = ROOT / '.deps/wdk-rs5'
LLVM = ROOT / 'desktop/.build/tools/usr'
OUT = ROOT / 'build/windows-triad-r7/gpu-windows-driver-10'
FIRMWARE = ROOT / '.deps/gk20a-format-8e2ed51f/stock/NETB_img.bin'
FIRMWARE_SHA = '1bb98c2394dd2b2c8204a9355c3d7cf7bb138010a6a4a1b0b46a8b4c72ad685c'
SHIPPED = ['mochagpu.sys', 'mochagpu.map', 'gputest.exe']
RECEIPT = HERE / 'receipt.json'
INCLUDES = [KIT / p for p in ('Include/10.0.17763.0/km', 'Include/10.0.17763.0/shared', 'Include/10.0.17763.0/km/crt',
                              'VC/14.15.26726/include')]
LIBS = KIT / 'Lib/10.0.17763.0/km/arm'
HEADERS = ['hw', 'reference', *(f'../gpu-{s}/reference' for s in ('first-command', 'fifo-enable', 'memory-path', 'idle-state',
                                                                 'priv-ring'))]        # the stock register headers
BUILDS = {'mochagpu': (['km', 'hw'], [])}
FLAGS = ['--target=thumbv7-pc-windows-msvc', '-fms-extensions', '-fms-compatibility-version=19.15', '-Os',
         '-ffunction-sections', '-fdata-sections', '-fstack-protector-strong', '-Xclang', '-cfguard', '-D_ARM_=1',
         '-D_KERNEL_MODE=1', '-D_WIN32_WINNT=0x0A00', '-DNTDDI_VERSION=0x0A000003', '-DDXGKDDI_INTERFACE_VERSION=0x700A',
         '-DPOOL_NX_OPTIN=1']
WARN = ['-Wall', '-Wextra', '-Werror', '-Wno-unknown-pragmas', '-Wno-ignored-attributes', '-Wno-ignored-pragma-intrinsic',
        '-Wno-microsoft', '-Wno-pragma-pack', '-Wno-missing-field-initializers', '-Wno-unused-parameter',
        '-Wno-missing-braces', '-Wno-sign-compare', '-Wno-switch', '-Wno-unused-function']
KMT = ('CloseAdapter CreateAllocation2 CreateContextVirtual CreateDevice CreatePagingQueue CreateSynchronizationObject2 '
       'DestroyAllocation2 DestroyContext DestroyDevice DestroyPagingQueue DestroySynchronizationObject EnumAdapters2 Escape Evict '
       'GetDeviceState Lock2 MakeResident MapGpuVirtualAddress QueryAdapterInfo QueryClockCalibration QueryVideoMemoryInfo '
       'SignalSynchronizationObjectFromGpu SubmitCommand Unlock2 FreeGpuVirtualAddress').split()


def need(ok, message):
    if not ok:
        raise SystemExit('FAIL: ' + message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def tool(name, *args, cwd=None, check=True):
    env = dict(os.environ, LD_LIBRARY_PATH=f"{LLVM / 'lib/x86_64-linux-gnu'}:{LLVM / 'lib/llvm-18/lib'}")
    done = subprocess.run([str(LLVM / 'bin' / name), *map(str, args)], env=env, cwd=cwd, capture_output=True, text=True)
    if check and done.returncode:
        raise SystemExit(f'FAIL: {name}: {done.stderr[-6000:]}{done.stdout[-3000:]}')
    return done


def overlay(work):
    """The kit's headers include each other without minding upper and lower case."""
    path = work / 'case.json'
    path.write_text(json.dumps({'version': 0, 'case-sensitive': False, 'roots': [
        {'type': 'directory', 'name': str(d), 'contents': [
            {'type': 'file', 'name': f.name, 'external-contents': str(f)} for f in sorted(d.iterdir()) if f.is_file()]}
        for d in INCLUDES]}))
    return ['-ivfsoverlay', str(path)] + [x for d in INCLUDES for x in ('-isystem', str(d))]


def sources_of(name):
    return [f for p in BUILDS[name][0] for f in ([HERE / p] if p.endswith('.c') else sorted((HERE / p).glob('*.c')))]


def number():
    """What the latch in km/record.c knows a build by: it changes with every source file."""
    files = [f for p in ('km', 'hw', 'include', 'model') for f in sorted((HERE / p).iterdir())]
    digest = hashlib.sha256(b''.join(f.name.encode() + b'\0' + f.read_bytes() for f in files)).digest()
    return int.from_bytes(digest[:4], 'little') | 1


def driver(work, out, name):
    folder = work / name
    folder.mkdir()
    sources, defines = sources_of(name), [f'-DMGP_BUILD={number():#x}u', *BUILDS[name][1], *('-I' + h for h in HEADERS)]
    kit = overlay(folder)
    objects = [folder / (s.parent.name + '-' + s.stem + '.obj') for s in sources]
    # paths relative to the driver's folder: nothing of this computer gets into the image
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda pair: tool('clang-18', *FLAGS, *WARN, *defines, *kit, '-c', pair[0].relative_to(HERE), '-o', pair[1],
                                        cwd=HERE), zip(sources, objects)))
    (folder / 'loadcfg.S').write_text('.globl __dynamic_value_reloc_table\n.set __dynamic_value_reloc_table, 0\n')
    tool('clang-18', FLAGS[0], '-c', folder / 'loadcfg.S', '-o', folder / 'loadcfg.obj')
    tool('lld-link-18', '/driver', '/machine:arm', '/subsystem:native,10.00', '/entry:GsDriverEntry', '/nodefaultlib',
         '/opt:ref', '/dynamicbase', '/nxcompat', '/guard:cf', '/integritycheck', '/tsaware:no', '/timestamp:0', '/release',
         f"/map:{out / (name + '.map')}", f"/out:{out / (name + '.sys')}", *objects, folder / 'loadcfg.obj',
         f'/libpath:{LIBS}', 'ntoskrnl.lib', 'hal.lib', 'bufferoverflowfastfailk.lib', 'cfg_support_v1.lib', 'libcntpr.lib')
    return out / (name + '.sys')


PROGRAMS = {
    'gputest': {'gdi32': ['D3DKMT' + n for n in KMT],
                'kernel32': ['GetStdHandle', 'WriteFile', 'ReadFile', 'CreateFileW', 'CloseHandle', 'GetLastError', 'ExitProcess',
                             'Sleep', 'GetCommandLineW', 'GetTickCount', 'QueryPerformanceFrequency', 'SetThreadExecutionState'],
                'cfgmgr32': ['CM_Locate_DevNodeW', 'CM_Get_DevNode_Status', 'CM_Get_DevNode_PropertyW', 'CM_Enable_DevNode']},
}


def program(work, out, name):
    folder = work / name
    folder.mkdir()
    kit = overlay(folder)
    tool('clang-18', *[f for f in FLAGS if f not in ('-Xclang', '-cfguard', '-fstack-protector-strong')], *WARN,
         '-fno-stack-protector', '-ffreestanding', *kit, '-c', f'test/{name}.c', '-o', folder / f'{name}.obj', cwd=HERE)
    for dll, names in PROGRAMS[name].items():
        (folder / f'{dll}.def').write_text(f'LIBRARY {dll}.dll\nEXPORTS\n' + ''.join(f' {n}\n' for n in names))
        tool('lld-link-18', '/lib', '/machine:arm', f'/def:{dll}.def', f'/out:{dll}.lib', cwd=folder)
    tool('lld-link-18', '/machine:arm', '/subsystem:console,10.00', '/entry:start', '/nodefaultlib', '/dynamicbase', '/nxcompat',
         '/timestamp:0', f"/out:{out / (name + '.exe')}", f'{name}.obj', *(f'{dll}.lib' for dll in PROGRAMS[name]), cwd=folder)
    return out / f'{name}.exe'


def imports_of(path):
    import pefile
    pe = pefile.PE(str(path), fast_load=True)
    pe.parse_data_directories(directories=[1])
    return {e.dll.decode().lower(): sorted(i.name.decode() for i in e.imports) for e in pe.DIRECTORY_ENTRY_IMPORT}


def flags_of(path):
    import pefile
    return pefile.PE(str(path), fast_load=True).OPTIONAL_HEADER.DllCharacteristics


def build(out):
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-driver-') as tmp:
        work = Path(tmp)
        with ThreadPoolExecutor(4) as pool:
            todo = [pool.submit(driver, work, out, n) for n in BUILDS] + [pool.submit(program, work, out, n) for n in PROGRAMS]
            files = [t.result() for t in todo]
    report = {}
    for f in files:
        report[f.name] = dict(sha256=sha(f.read_bytes()), bytes=f.stat().st_size, imports=imports_of(f))
        need(not flags_of(f) & 0x8000 or f.suffix == '.exe', f.name + ' would be refused as a session driver')
    return report


def content(path):
    """The linker writes symbols that share an address in no fixed order."""
    return sorted(path.read_text().splitlines()) if path.suffix == '.map' else path.read_bytes()


def receipt(out):
    """Everything that goes in, and what comes out."""
    sys.path.insert(0, str(ROOT / 'touch-platform'))
    import verify_wdk
    kit = verify_wdk.verified_inputs()
    need(sha(FIRMWARE.read_bytes()) == FIRMWARE_SHA, 'this is not the known firmware file')
    report = build(out)
    ours = [HERE / 'mochagpu.inf', *(f for d in ('km', 'hw', 'include', 'model', 'reference') for f in sorted((HERE / d).iterdir())),
            *(HERE / 'test' / n for n in ('gputest.c',))]
    stock = [f for h in HEADERS if h.startswith('..') for f in sorted((HERE / h).glob('*.h'))]
    report['mochagpu.map'] = dict(sorted_lines_sha256=sha('\n'.join(content(out / 'mochagpu.map')).encode()))
    return dict(label='离线', what='unsigned Windows driver of the GK20A, WDDM 2.2, copies pictures to windows, no screen of its own', signed=False, on_card=False,
                on_board=False, latch=f'{number():#010x}', files=dict(sorted(report.items())),
                firmware_not_included=dict(name=FIRMWARE.name, sha256=FIRMWARE_SHA, bytes=FIRMWARE.stat().st_size),
                sources_sha256={str(f.relative_to(HERE)): sha(f.read_bytes()) for f in ours},
                stock_headers_sha256={str(f.resolve().relative_to(HERE.parent)): sha(f.read_bytes()) for f in stock},
                tools_sha256={n: sha((LLVM / 'bin' / n).read_bytes()) for n in ('clang-18', 'lld-link-18')},
                windows_kit_files_checked=kit, build_py_sha256=sha(Path(__file__).read_bytes()))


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
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-build-') as tmp:
        out = Path(tmp)
        now = receipt(out)
        if args.verify:
            need(json.loads(RECEIPT.read_text()) == now, 'receipt.json differs from this build')
            for n in SHIPPED:
                need(content(OUT / n) == content(out / n), f'{n} differs from this build')
            need((OUT / 'mochagpu.inf').read_bytes() == (HERE / 'mochagpu.inf').read_bytes(), 'mochagpu.inf differs')
        else:
            OUT.mkdir(parents=True)
            for n in SHIPPED:
                shutil.copyfile(out / n, OUT / n)
            shutil.copyfile(HERE / 'mochagpu.inf', OUT / 'mochagpu.inf')
            RECEIPT.write_text(json.dumps(now, indent=1, ensure_ascii=False) + '\n')
    print('mochagpu.sys', now['files']['mochagpu.sys']['sha256'], now['files']['mochagpu.sys']['bytes'], 'bytes')
    print('OK')


if __name__ == '__main__':
    main()

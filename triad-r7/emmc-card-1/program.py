#!/usr/bin/python3 -B
"""Build and test emmctest.exe, the program for the first test of the internal storage on the tablet. Host only: no card, no tablet, no virtual machine.

  program.py --try FOLDER    build into FOLDER and run the tests
  program.py --write         the same, into build/windows-triad-r7/emmc-card-1, and program.json; once
  program.py --verify        build again, compare with both, and run the tests

The tests (test/test_program.py) run the compiled ARM file on a made-up Windows: everything in order, and every way in which it can go wrong.
The names and sizes of the partitions are those that Android showed on 2026-12-23.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
OUT, RECEIPT = ROOT / 'build/windows-triad-r7/emmc-card-1', HERE / 'program.json'
NAME = 'emmctest.exe'
SOURCE, ANDROID = HERE / 'test/emmctest.c', TRIAD / '2026-12-23T212557+0800-android-boot-partition.json'
IMPORTS = {'kernel32': ['GetStdHandle', 'WriteFile', 'ReadFile', 'SetFilePointerEx', 'DeviceIoControl', 'CreateFileW', 'GetLastError', 'ExitProcess', 'Sleep', 'SetThreadExecutionState',
                        'GetCommandLineW', 'QueryPerformanceFrequency', 'QueryPerformanceCounter', 'VirtualAlloc'],
           'cfgmgr32': ['CM_Locate_DevNodeW', 'CM_Get_DevNode_Status', 'CM_Get_DevNode_PropertyW', 'CM_Enable_DevNode', 'CM_Get_Child', 'CM_Get_Device_IDW']}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gpu = load('mocha_gpu_driver_build', TRIAD / 'gpu-windows-driver/build.py')         # the compiler and its flags, as for the test program of the graphics driver
need, sha = gpu.need, gpu.sha


def partitions():
    """(name, sectors) in the order of Android"""
    parts = sorted(json.loads(ANDROID.read_text())['partitions'].items(), key=lambda p: int(p[1]['device'].rpartition('p')[2]))
    need(len(parts) == 29 and all(n.isalnum() and not p['bytes'] % 512 for n, p in parts), 'the partitions of the tablet')
    return [(n, p['bytes'] // 512) for n, p in parts]


def build(work):
    kit, table = gpu.overlay(work), ', '.join(f'{{ "{n}", {s} }}' for n, s in partitions())
    drop = ('-Xclang', '-cfguard', '-fstack-protector-strong')
    gpu.tool('clang-18', *[f for f in gpu.FLAGS if f not in drop], *gpu.WARN, '-mcpu=cortex-a15', '-fno-stack-protector', '-ffreestanding', '-DPARTITIONS=' + table,
             *kit, '-c', SOURCE.relative_to(HERE), '-o', work / 'emmctest.obj', cwd=HERE)
    for dll, names in IMPORTS.items():
        (work / f'{dll}.def').write_text(f'LIBRARY {dll}.dll\nEXPORTS\n' + ''.join(f' {n}\n' for n in names))
        gpu.tool('lld-link-18', '/lib', '/machine:arm', f'/def:{dll}.def', f'/out:{dll}.lib', cwd=work)
    gpu.tool('lld-link-18', '/machine:arm', '/subsystem:console,10.00', '/entry:start', '/nodefaultlib', '/dynamicbase', '/nxcompat', '/timestamp:0', f'/out:{work / NAME}',
             'emmctest.obj', *(f'{dll}.lib' for dll in IMPORTS), cwd=work)
    need(gpu.imports_of(work / NAME) == {f'{d}.dll': sorted(n) for d, n in IMPORTS.items()}, 'other imports')
    return work / NAME


def exported():
    """15035 has every function that the program calls: in the file itself or passed on by it."""
    card = load('mocha_sdmmc3_build', ROOT / 'windows-desktop/sdmmc3-driver/build.py')
    import pefile
    out = {}
    for dll, names in IMPORTS.items():
        data = card.target_file(f'System32/{dll}.dll')
        pe = pefile.PE(data=data, fast_load=True)
        pe.parse_data_directories(directories=[0])
        missing = set(names) - {e.name.decode() for e in pe.DIRECTORY_ENTRY_EXPORT.symbols if e.name}
        need(not missing, f'{dll}.dll of 15035 does not have {sorted(missing)}')
        out[f'{dll}.dll'] = sha(data)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--try', dest='attempt', type=Path, metavar='FOLDER')
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    a = ap.parse_args()
    need(not a.write or not RECEIPT.exists() and not (OUT / NAME).exists(), 'output or receipt exists already')
    sys.path.insert(0, str(HERE / 'test'))
    import test_program
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-emmctest-') as tmp:
        exe = build(Path(tmp))
        receipt = dict(label='离线', what='test program for the tablet, not signed; it only reads', file=NAME, sha256=sha(exe.read_bytes()), bytes=exe.stat().st_size,
                       windows_sha256=exported(), results=test_program.run(exe, partitions()),
                       source_sha256={p.name: sha(p.read_bytes()) for p in (SOURCE, HERE / 'test/test_program.py', Path(__file__))}, partitions_from=dict(file=ANDROID.name, sha256=sha(ANDROID.read_bytes())))
        if a.verify:
            need(json.loads(RECEIPT.read_text()) == receipt and (OUT / NAME).read_bytes() == exe.read_bytes(), 'program.json or the file differs from this build')
        else:
            out = a.attempt or OUT
            out.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(exe, out / NAME)
            if a.write: RECEIPT.write_text(json.dumps(receipt, indent=1, ensure_ascii=False) + '\n')
    print(NAME, receipt['bytes'], 'bytes', receipt['sha256'], '|', len(receipt['results']), 'tests')
    print('OK')


if __name__ == '__main__':
    main()

#!/usr/bin/python3
"""Host race tests and a static ARMNT link with the original PMIC client. No boot or I/O."""
import argparse
import hashlib
import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

import pefile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRI = HERE.parent
CLIENT = TRI / 'gpu-pmic-connection'
RAIL = TRI / 'gpu-smps45-state'
sys.path.insert(0, str(CLIENT))
import pipeline

op = pipeline.op
kit = op.kit
need = kit.need
API = sorted(['MochaPmicRundownInit', 'MochaPmicPublish', 'MochaPmicSeal',
              'MochaPmicDrain', 'MochaPmicRundownSample', 'MochaPmicPinBinding', 'MochaPmicUnpinBinding'])
KERNEL = sorted(['ExAcquireFastMutex', 'ExReleaseFastMutex', 'KeClearEvent',
                 'KeInitializeEvent', 'KeSetEvent', 'KeWaitForSingleObject'])
HOST = dict(seal_points=8, read_faults=6, late_timeout=1, wakeups=14,
            opens=16, reads=81, closes=16, drops=19, exhaustion=True)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def host(w):
    exe = w / 'host-test'
    cmd = ['/usr/bin/cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pedantic',
           '-pthread', '-I', HERE/'host-fixture', HERE/'host_fixture.c', HERE/'rundown.c',
           HERE/'assigned_sample.c', CLIENT/'sample.c', RAIL/'state.c', '-o', exe]
    subprocess.run(cmd, check=True, timeout=45)
    first = None
    for _ in range(3):
        raw = subprocess.check_output([exe], cwd=w, timeout=25)
        need(json.loads(raw) == HOST, 'unexpected pthread rundown observations: '+repr(raw))
        need(first is None or raw == first, 'threaded runs disagree')
        first = raw
    return {'repetitions': 3, 'counts': json.loads(first), 'kernel_and_io_modeled': True}


def arm_build(w):
    w.mkdir()
    # Use the existing manifest-checked WDK transport, client and KMDF test globals.
    evidence = pipeline.build(w)
    inc = [r['name'] for r in json.loads((w/'vfs.json').read_bytes())['roots']]
    flags = ['--target='+evidence['target'], '-mcpu=cortex-a15', '-mfpu=none',
             '-mno-unaligned-access', '-mno-incremental-linker-compatible', '-fms-extensions',
             '-fms-compatibility-version=19.15', '-D_ARM_=1', '-D_KERNEL_MODE=1',
             '-D_WIN32_WINNT=0x0a00', '-DNTDDI_VERSION='+evidence['ntddi'], '-std=c11',
             '-O2', '-Wall', '-Wextra', '-Werror', '-ivfsoverlay', 'vfs.json',
             *[arg for path in inc for arg in ('-isystem', path)]]
    subprocess.run([kit.CC, *flags, '-MD', '-MF', 'rundown.d', '-c', HERE/'rundown.c',
                    '-o', 'rundown.obj'], cwd=w, check=True)
    deps = (w/'rundown.d').read_text().partition(':')[2].replace('\\\n', ' ')
    read = {Path(p).resolve() for p in shlex.split(deps)}
    local = {HERE/'rundown.c', HERE/'rundown.h', CLIENT/'sample.h', RAIL/'state.h'}
    need(local <= read, 'local dependencies missing')
    kitdeps = read - local
    manifest = json.loads((kit.KIT/'manifest.json').read_bytes())['files']
    for path in kitdeps:
        need(path.is_relative_to(kit.KIT) and sha(path) == manifest[path.relative_to(kit.KIT).as_posix()]['sha256'],
             'unrecognized header: '+str(path))
    need({'ntddk.h', 'wdm.h'} <= {p.name.lower() for p in kitdeps}, 'actual ARM WDK not used')
    subprocess.run([kit.CC, *flags, '-c', HERE/'assigned_sample.c', '-o', 'assigned_sample.obj'],
                   cwd=w, check=True)
    objs = ['rundown.obj', 'assigned_sample.obj', 'sample.obj', 'open.obj', 'state.obj', 'spb_read.obj',
            'open_fixture.obj', 'spb_fixture.obj']
    subprocess.run([kit.LD, '/dll', '/noentry', '/nodefaultlib', '/machine:arm', '/subsystem:native',
                    '/dynamicbase', '/nxcompat', '/timestamp:0', '/out:rundown.dll', *objs, kit.LIB,
                    *('/export:'+name for name in API)], cwd=w, check=True)
    with pefile.PE(str(w/'rundown.dll')) as pe:
        h = pe.OPTIONAL_HEADER
        need((pe.FILE_HEADER.Machine, pe.FILE_HEADER.TimeDateStamp, h.Magic, h.AddressOfEntryPoint)
             == (0x1c4, 0, 0x10b, 0), 'not a no-entry ARMNT test image')
        need(h.DllCharacteristics & 0x140 == 0x140 and all(not h.DATA_DIRECTORY[i].Size for i in (4,9,13))
             and not any(s.Characteristics & 0xa0000000 == 0xa0000000 for s in pe.sections),
             'unexpected PE properties')
        exports = pe.DIRECTORY_ENTRY_EXPORT.symbols
        need(sorted(s.name.decode() for s in exports) == API and all(s.address & 1 and not s.forwarder for s in exports),
             'wrong public Thumb functions')
        imports = {lib.dll.decode().lower(): sorted(i.name.decode() for i in lib.imports)
                   for lib in pe.DIRECTORY_ENTRY_IMPORT}
        need(imports == {'ntoskrnl.exe': KERNEL}, 'unexpected imports: '+repr(imports))
    target = kit.check_target(imports, None)
    return {'target': evidence['target'], 'wdk': evidence['wdk'], 'kmdf_test_binding': evidence['kmdf'],
            'real_headers_verified': len(kitdeps), 'windows_kernel_export_check': target,
            'exports': API, 'sha256': {name: sha(w/name) for name in ('rundown.obj', 'assigned_sample.obj', 'rundown.dll')}}


def study(w):
    race = host(w)
    left, right = w/'left', w/'right'
    a, b = arm_build(left), arm_build(right)
    need(a == b and all((left/n).read_bytes() == (right/n).read_bytes() for n in a['sha256']),
         'independent ARMNT builds disagree')
    sources = [HERE/n for n in ('rundown.c', 'rundown.h', 'assigned_sample.c', 'host_fixture.c', 'host-fixture/ntddk.h', 'check.py')]
    sources += [CLIENT/n for n in ('sample.c', 'sample.h', 'open.c', 'open.h', 'pipeline.py', 'open_check.py')]
    sources += [RAIL/n for n in ('state.c', 'state.h', 'spb_read.c', 'spb_read.h', 'spb_check.py')]
    return {'schema': 'mocha-pmic-rundown/1', 'host': race, 'armnt_builds': 2, 'armnt': a,
            'sources_sha256': {p.relative_to(TRI).as_posix(): sha(p) for p in sources},
            'limits': {'armnt_rundown_executed': False, 'windows_loaded': False,
                       'pnp_or_d0_holds_acquired': False, 'hardware_io': False, 'rail_measured': False}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true')
    with tempfile.TemporaryDirectory(prefix='mocha-pmic-rundown-') as temp:
        args = parser.parse_args()
        raw = (json.dumps(study(Path(temp)), sort_keys=True, indent=2)+'\n').encode('ascii')
    if args.verify:
        need((HERE/'receipt.json').read_bytes() == raw, 'retained rundown receipt differs')
        print('PASS: host stop/drain races, two identical ARMNT links and 15035 kernel exports')
    else:
        sys.stdout.buffer.write(raw)


if __name__ == '__main__':
    main()

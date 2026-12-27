"""Cross-build only the two resource selectors and test-only KMDF binding globals."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shlex
import struct
import subprocess

import pefile

HERE = Path(__file__).resolve().parent
kit = runpy.run_path(str(HERE.parent/'gpu-pwr-resource/framework_build.py'))
API = ('MochaI2c5CollectHost', 'MochaI2c5CollectChild')
GLOBALS = ('WdfFunctions_01021', 'WdfDriverGlobals')
require = kit['require']
digest = kit['digest']


def object_contract(path):
    data = path.read_bytes()
    machine, sections, stamp, symbols, count = struct.unpack_from('<HHIII', data)
    require((machine, stamp) == (0x1c4, 0), 'wrong COFF target or timestamp')
    for i in range(sections):
        off = 20 + i*40
        size, = struct.unpack_from('<I', data, off + 16)
        flags, = struct.unpack_from('<I', data, off + 36)
        require(not (size and flags & 0x80000000), 'writable data in resource collector')
    strings = data[symbols+count*18:]
    externs, defs, i = set(), set(), 0
    while i < count:
        raw, _, section, _, storage, aux = struct.unpack_from('<8sIhHBB', data, symbols+i*18)
        i += 1+aux
        if storage != 2:
            continue
        name = (raw if any(raw[:4]) else strings[struct.unpack_from('<I', raw, 4)[0]:]).split(bytes(1))[0].decode('ascii')
        (externs if section == 0 else defs).add(name)
    require(externs == set(GLOBALS) and defs == set(API), 'unexpected COFF symbols: '+repr((externs,defs)))
    return sorted(externs)


def build(work: Path):
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    for path, expected in kit['PINS'].items():
        require(digest(path) == expected, 'unexpected pinned compiler input: '+str(path))
    wdk, fw, ver = (kit[n] for n in ('KIT','FW','VER'))
    manifests = {wdk: json.loads((wdk/'manifest.json').read_bytes())['files'],
                 fw: json.loads((fw/'manifest.json').read_bytes())}
    inc = [wdk/'Include'/ver/s for s in ('km','shared','km/crt')]+[
        wdk/'VC/14.15.26726/include', fw/'Include/wdf/kmdf/1.21']
    roots = [dict(type='directory', name=str(d), contents=[dict(type='file', name=f.name,
              **{'external-contents': str(f)}) for f in sorted(d.iterdir()) if f.is_file()]) for d in inc]
    (work/'vfs.json').write_text(json.dumps({'version':0,'case-sensitive':False,'roots':roots}))
    target = 'thumbv7-pc-windows-msvc'
    flags = ['--target='+target, '-mcpu=cortex-a15', '-mfpu=none', '-mno-unaligned-access',
             '-mno-incremental-linker-compatible','-fms-extensions','-fms-compatibility-version=19.15',
             '-fno-vectorize','-fno-slp-vectorize','-ffreestanding','-nostdinc','-std=c11','-O2',
             '-Wall','-Wextra','-Werror','-D_ARM_=1','-D_KERNEL_MODE=1','-D_WIN32_WINNT=0x0a00',
             '-DNTDDI_VERSION=0x0a000003','-DKMDF_VERSION_MAJOR=1','-DKMDF_VERSION_MINOR=21',
             '-ivfsoverlay','vfs.json',*[a for d in inc for a in ('-isystem', str(d))]]
    env = {'PATH':'/usr/bin:/bin','LC_ALL':'C','TMPDIR':str(work),'LD_LIBRARY_PATH':
           os.pathsep.join(str(kit['LLVM']/p) for p in ('lib/x86_64-linux-gnu','lib/llvm-18/lib'))}
    def command(args):
        subprocess.run(args, cwd=work, env=env, check=True, timeout=60)
    units = ('allocation', 'framework_fixture')
    used = set()
    for n in units:
        command([kit['CC'], *flags, '-MD', '-MF', n+'.d', '-c', HERE/(n+'.c'), '-o', n+'.obj'])
        text = (work/(n+'.d')).read_text().partition(':')[2].replace('\\\n', ' ')
        for path in map(Path, shlex.split(text)):
            if path in (HERE/(n+'.c'), HERE/'allocation.h') or path in used:
                continue
            base, = [p for p in manifests if path.is_relative_to(p)]
            key = path.relative_to(base).as_posix()
            require(digest(path) == manifests[base][key]['sha256'], 'unrecognized header: '+key)
            used.add(path)
    require({'wdm.h','ntddk.h','wdffuncenum.h','wdfresource.h'} <= {p.name.lower() for p in used},
            'resource allocation ABI headers missing')
    undefined = object_contract(work/'allocation.obj')
    command([kit['LD'], '/dll', '/noentry', '/nodefaultlib', '/machine:arm', '/subsystem:native',
             '/nxcompat', '/dynamicbase', '/timestamp:0', '/out:allocation.dll', *(n+'.obj' for n in units),
             *('/export:'+s for s in API), *('/export:'+s+',DATA' for s in GLOBALS)])
    with pefile.PE(str(work/'allocation.dll')) as pe:
        h=pe.OPTIONAL_HEADER
        require((pe.FILE_HEADER.Machine,pe.FILE_HEADER.TimeDateStamp,h.Magic,h.AddressOfEntryPoint) ==
                (0x1c4,0,0x10b,0) and h.DllCharacteristics & 0x140 == 0x140 and
                not any(h.DATA_DIRECTORY[i].Size for i in (1,4,9,13)) and
                not any(s.Characteristics & 0xa0000000 == 0xa0000000 for s in pe.sections), 'unexpected linked image')
        exports = {s.name.decode(): s for s in pe.DIRECTORY_ENTRY_EXPORT.symbols}
        require(set(exports)==set(API+GLOBALS) and not any(s.forwarder for s in exports.values()) and
                all(exports[n].address & 1 for n in API), 'unexpected exports or instruction set')
    return {'target':target, 'wdk':ver, 'kmdf':'1.21', 'ntddi':'0x0a000003',
            'verified_headers':len(used), 'undefined_collector_symbols':undefined,
            'framework_slots':[304,305], 'sha256':{n:digest(work/n) for n in
            ('allocation.obj','framework_fixture.obj','allocation.dll')}}

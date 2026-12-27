"""Compile and link separate client and controller ARMNT test images; never load them."""
import json
import os
from pathlib import Path
import runpy
import shlex
import struct
import subprocess

import pefile

HERE = Path(__file__).resolve().parent
TRI = HERE.parent
OPEN = TRI / 'gpu-pmic-connection'
REF = runpy.run_path(str(TRI/'gpu-i2c5-pnp/build.py'))
KERNEL = runpy.run_path(str(TRI/'gpu-start-resources/check.py'))
need, digest = REF['require'], REF['digest']
WDF = {'WdfDriverGlobals', 'WdfFunctions_01021'}
REFS = {'ObfReferenceObject', 'ObfDereferenceObject'}
RUNDOWN = TRI / 'gpu-pmic-rundown'
POWER = {'MochaSpbAttach', 'MochaSpbConfigurePower', 'MochaSpbD0Entry', 'MochaSpbD0Exit'}
LOCK = {'__imp_KeWaitForSingleObject', '__imp_KeReleaseMutex'}
SYNC = {'ExAcquireFastMutex', 'ExReleaseFastMutex', 'KeClearEvent', 'KeSetEvent',
        'KeWaitForSingleObject', 'KeReleaseMutex'}
# Only the controller creates the shared session and its dispatcher objects.
IMPORTS = {'client': SYNC | REFS, 'controller': SYNC | REFS | {'KeInitializeEvent', 'KeInitializeMutex'}}
API = {'client': sorted(POWER | {'MochaPmicSampleRouted', 'MochaPmicSampleSession'}),
       'controller': sorted(POWER | {'MochaSpbConfigureTargets', 'MochaSpbPublish', 'MochaSpbSessionInit',
                                     'MochaI2c5DereferenceFile', 'MochaI2c5ReferenceFile'})}


def symbols(path):
    data = path.read_bytes()
    machine, nsec, stamp, offset, count, opt, _ = struct.unpack_from('<HHIIIHH', data)
    need((machine, stamp, opt) == (0x1c4, 0, 0), 'not deterministic ARMNT COFF')
    for i in range(nsec):
        base = 20 + i*40
        size, = struct.unpack_from('<I', data, base+16)
        flags, = struct.unpack_from('<I', data, base+36)
        need(not (size and flags & 0x80000000), 'unexpected mutable driver state')
    strings = data[offset+18*count:]
    defs, und, i = set(), set(), 0
    while i < count:
        raw, value, section, _, storage, aux = struct.unpack_from('<8sIhHBB', data, offset+i*18)
        i += 1+aux
        if storage != 2:
            continue
        name = (raw if any(raw[:4]) else strings[struct.unpack_from('<I',raw,4)[0]:]).split(bytes(1),1)[0].decode('ascii')
        if section == 0:
            need(value == 0, 'unexpected external common symbol: '+name)
            und.add(name)
        elif section > 0:
            defs.add(name)
    return defs, und


def build(work: Path) -> dict:
    work = work.resolve()
    need(not work.is_relative_to(TRI.parent), 'use scratch outside the project')
    work.mkdir(parents=True, exist_ok=True)
    need(not any(work.iterdir()), 'expected empty build directory')
    kit = REF['allocation_build'](work)
    wdk, fw, ver = (kit[k] for k in ('KIT','FW','VER'))
    manifests = {wdk: json.loads((wdk/'manifest.json').read_bytes())['files'],
                 fw: json.loads((fw/'manifest.json').read_bytes())}
    def verify(path):
        base, = [d for d in manifests if path.is_relative_to(d)]
        key = path.relative_to(base).as_posix()
        need(digest(path) == manifests[base][key]['sha256'], 'changed kit input: '+key)
    overlay = json.loads((work/'vfs.json').read_bytes())
    spb = wdk/'Include'/ver/'km/spb/1.0'
    overlay['roots'].append({'type':'directory', 'name':str(spb), 'contents':[
        {'type':'file','name':p.name,'external-contents':str(p)} for p in sorted(spb.iterdir()) if p.is_file()]})
    (work/'route-vfs.json').write_text(json.dumps(overlay))
    target = 'thumbv7-pc-windows-msvc'
    flags = ['--target='+target, '-mcpu=cortex-a15','-mfpu=none','-mno-unaligned-access',
             '-mno-incremental-linker-compatible','-fms-extensions','-fms-compatibility-version=19.15',
             '-Dmemset=__builtin_memset','-fno-vectorize','-fno-slp-vectorize','-ffreestanding','-nostdinc',
             '-std=c11','-O2','-Wall','-Wextra','-Werror','-D_ARM_=1','-D_KERNEL_MODE=1',
             '-D_WIN32_WINNT=0x0a00','-DNTDDI_VERSION=0x0a000003','-DKMDF_VERSION_MAJOR=1',
             '-DKMDF_VERSION_MINOR=21','-ivfsoverlay','route-vfs.json',
             *[a for r in overlay['roots'] for a in ('-isystem', r['name'])]]
    env = {'PATH':'/usr/bin:/bin','LC_ALL':'C','TMPDIR':str(work),'LD_LIBRARY_PATH':
           os.pathsep.join(str(kit['LLVM']/p) for p in ('lib/x86_64-linux-gnu','lib/llvm-18/lib'))}
    def run(args):
        subprocess.run(args, cwd=work, env=env, check=True, timeout=60)
    used = set()
    rail = TRI/'gpu-smps45-state'
    sources = [HERE/'client.c', HERE/'controller.c', HERE/'sample_route.c', HERE/'abi_fixture.c',
               HERE/'connected.c', HERE/'endpoints.c', HERE/'session.c', HERE/'session_sample.c',
               RUNDOWN/'rundown.c', OPEN/'open.c', rail/'state.c', rail/'spb_read.c']
    private = {HERE/'route.h', HERE/'sample_route.h', OPEN/'open.h', OPEN/'sample.h',
               rail/'state.h', rail/'spb_read.h', HERE/'session.h', RUNDOWN/'rundown.h'}
    for src in sources:
        dep = work/(src.stem+'.d')
        sections = ['-ffunction-sections'] if src.parent == RUNDOWN else []
        run([kit['CC'], *flags, *sections, '-MD','-MF',dep.name,'-c',src,'-o',src.stem+'.obj'])
        deps = {Path(p).resolve() for p in shlex.split(dep.read_text().partition(':')[2].replace('\\\n',' '))}
        need(src in deps, 'wrong dependency list for '+src.name)
        for path in deps - {src} - private - used:
            verify(path)
            used.add(path)
    binding_headers = {'wdm.h', 'spbfuncenum.h', 'spbcx.h', 'wdfiotarget.h', 'wdffileobject.h',
                       'wdfdevice.h', 'wdffuncenum.h', 'wdfobject.h', 'reshub.h'}
    need(binding_headers <= {p.name.lower() for p in used}, 'missing file or framework ABI headers')
    expected = {'client': WDF | {'MochaPmicOpenAssigned','MochaPmicCloseAssigned'},
                'controller': WDF | {'SpbDriverGlobals','SpbFunctions'} | {'__imp_'+n for n in REFS},
                'sample_route': {'MochaPmicUseAssignedRoute','MochaSmps45ReadByte','MochaSmps45Observe','memset'},
                'session_sample': LOCK | {'__imp_'+n for n in REFS} |
                                  {'MochaPmicPinBinding', 'MochaPmicUnpinBinding', 'MochaPmicSampleRouted'},
                'connected': LOCK | {'MochaSpbGetSession', 'MochaI2c5ReferenceFile',
                                     'MochaI2c5DereferenceFile', 'SpbDriverGlobals', 'SpbFunctions'},
                'session': LOCK | {'MochaPmicPublish', 'MochaPmicRundownInit', 'memset',
                                   '__imp_KeInitializeEvent', '__imp_KeInitializeMutex'},
                'endpoints': LOCK | WDF | {'MochaPmicDrain', 'MochaPmicSeal', '__imp_KeClearEvent', '__imp_KeSetEvent'}}
    public = {'client': {'MochaPmicUseAssignedRoute'}, 'controller': {'MochaI2c5DereferenceFile','MochaI2c5ReferenceFile'},
              'sample_route': {'MochaPmicSampleRouted'}, 'session_sample': {'MochaPmicSampleSession'},
              'connected': {'MochaSpbConfigureTargets'}, 'session': {'MochaSpbPublish', 'MochaSpbSessionInit'},
              'endpoints': POWER | {'MochaSpbGetSession', '_WDF_MOCHA_SPB_ENDPOINT_TYPE_INFO'}}
    audited = {}
    for name, expected_undefined in expected.items():
        defs, und = symbols(work/(name+'.obj'))
        if name == 'endpoints':  # The WDF context declaration also emits its type name as a string literal.
            defs = {s for s in defs if not s.startswith('??_C@')}
        need(und == expected_undefined and defs == public[name],
             name+' unexpected dependencies/exports: '+repr((sorted(und),sorted(defs))))
        audited[name] = sorted(und)
    lib = KERNEL['LIB']
    verify(lib)
    domains = {}
    for domain in ('client','controller'):
        extra = ['endpoints.obj', 'rundown.obj']
        extra += (['open.obj','sample_route.obj','session_sample.obj','spb_read.obj','state.obj']
                  if domain == 'client' else ['abi_fixture.obj','connected.obj','session.obj'])
        objects = [domain+'.obj', 'framework_fixture.obj', *extra]
        run([kit['LD'],'/dll','/noentry','/nodefaultlib','/machine:arm','/subsystem:native',
             '/dynamicbase','/nxcompat','/opt:ref','/timestamp:0','/out:'+domain+'.dll',
             *objects, lib, *('/export:'+s for s in API[domain])])
        with pefile.PE(str(work/(domain+'.dll'))) as pe:
            h = pe.OPTIONAL_HEADER
            need((pe.FILE_HEADER.Machine,pe.FILE_HEADER.TimeDateStamp,h.Magic,h.AddressOfEntryPoint,h.Subsystem) ==
                 (0x1c4,0,0x10b,0,1) and pe.FILE_HEADER.Characteristics & 0x2002 == 0x2002
                 and h.DllCharacteristics & 0x140 == 0x140 and not any(h.DATA_DIRECTORY[i].Size for i in (4,9,13))
                 and not any(s.Characteristics & 0xa0000000 == 0xa0000000 for s in pe.sections), 'unexpected test PE')
            exports = pe.DIRECTORY_ENTRY_EXPORT.symbols
            need(sorted(s.name.decode() for s in exports)==API[domain] and all(not s.forwarder and s.address & 1
                 and pe.get_section_by_rva(s.address & ~1).Characteristics & 0x20000000 for s in exports), 'wrong exports')
            imports = {t.dll.decode().lower(): sorted(i.name.decode() for i in t.imports)
                       for t in getattr(pe,'DIRECTORY_ENTRY_IMPORT', [])}
            need(imports == {'ntoskrnl.exe': sorted(IMPORTS[domain])}, 'unexpected '+domain+' imports: '+repr(imports))
        domains[domain] = {'object_undefined':audited[domain], 'exports':API[domain], 'imports':imports,
                           'linked_objects':objects, 'session_object_undefined': {
                               n: deps for n, deps in audited.items()
                               if n in ('endpoints', 'connected', 'session', 'session_sample') and n+'.obj' in objects}}
        if domain == 'client':
            domains[domain]['sample_object_undefined'] = audited['sample_route']
    imports = sorted({n for row in domains.values() for n in row['imports'].get('ntoskrnl.exe', [])})
    return {'target':target,'wdk':ver,'kmdf':'1.21','spbcx':'1.0','ntddi':'0x0a000003',
            'verified_headers':len(used),'domains':domains,
            'binding_headers_sha256': {p.relative_to(TRI.parent).as_posix(): digest(p)
                                       for p in used if p.name.lower() in binding_headers},
            'toolchain_sha256': {p.relative_to(TRI.parent).as_posix(): digest(p) for p in (*kit['PINS'], lib)},
            'target_kernel':KERNEL['check_target']({'ntoskrnl.exe':imports},None),
            'sha256':{n:digest(work/n) for n in (*[s.stem+'.obj' for s in sources], 'framework_fixture.obj',
                                                  'client.dll','controller.dll')}}

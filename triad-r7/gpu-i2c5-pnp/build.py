"""Build a no-entry ARMNT lifecycle test image; never load it as a driver."""
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shlex
import struct
import subprocess

import pefile

HERE = Path(__file__).resolve().parent
ALLOCATION = HERE.parent / 'gpu-i2c5-allocation'
RECEIPT = '8c43bac8aa96a59f68e44ae4dc67c4303d705f716a55980dfc858847bb0bd422'
KIT_SCRIPT = HERE.parent / 'gpu-pwr-resource/framework_build.py'
KIT_SCRIPT_SHA256 = 'c7dd3a38329aee34564f316fd09be92905f804067bb82e6d70da91a568c5250a'
API = ('MochaI2c5ConfigureHost', 'MochaI2c5ConfigureChild', 'MochaI2c5InitRecord',
       'MochaI2c5GetCycle', 'MochaI2c5DescribeHost', 'MochaI2c5DescribeChild')
GLOBALS = ('WdfFunctions_01021', 'WdfDriverGlobals')
COLLECTORS = ('MochaI2c5CollectHost', 'MochaI2c5CollectChild')
OBJECTS = ('lifecycle.obj', 'allocation.obj', 'framework_fixture.obj')


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def allocation_build(work):
    receipt = ALLOCATION / 'receipt.json'
    require(digest(receipt) == RECEIPT, 'changed allocation receipt')
    prior = json.loads(receipt.read_bytes())
    for name in ('build.py', 'allocation.h', 'allocation.c', 'framework_fixture.c'):
        require(digest(ALLOCATION / name) == prior['sources_sha256'][name],
                'changed allocation input: ' + name)
    require(digest(KIT_SCRIPT) == KIT_SCRIPT_SHA256, 'changed WDK build reference')
    reference = runpy.run_path(str(ALLOCATION / 'build.py'))
    require(reference['build'](work) == prior['build'], 'rebuilt allocation differs from receipt')
    return reference['kit']


def coff_contract(path):
    """Check the candidate before linking hides its direct dependencies."""
    data = path.read_bytes()
    machine, nsec, stamp, symtab, count, opt, _ = struct.unpack_from('<HHIIIHH', data)
    require((machine, stamp, opt) == (0x1c4, 0, 0), 'not deterministic ARMNT COFF')
    sections = {}
    for n in range(1, nsec + 1):
        header = 20 + (n - 1) * 40
        size, raw = struct.unpack_from('<II', data, header + 16)
        flags, = struct.unpack_from('<I', data, header + 36)
        sections[n] = size, raw, flags
    strings = data[symtab + count * 18:]
    undefined, functions, types = set(), set(), {}
    i = 0
    while i < count:
        raw, value, section, _, storage, aux = struct.unpack_from('<8sIhHBB', data, symtab + i * 18)
        i += 1 + aux
        if storage != 2:
            continue
        if raw[:4] == bytes(4):
            raw = strings[struct.unpack_from('<I', raw, 4)[0]:]
        name = raw.split(bytes(1), 1)[0].decode('ascii')
        if section == 0:
            require(value == 0, 'unexpected common symbol: ' + name)
            undefined.add(name)
        elif section > 0:
            size, ptr, flags = sections[section]
            if flags & 0x20000000:
                functions.add(name)
            elif name.startswith('_WDF_') and name.endswith('_TYPE_INFO'):
                # A WDF type descriptor, not writable storage for a device's runtime state.
                length, _, ctx_size, _, init = struct.unpack_from('<5I', data, ptr + value)
                require((size, value, length, init) == (20, 0, 20, 0), 'unexpected context type info')
                types[section] = ctx_size
    require(undefined == set(GLOBALS + COLLECTORS), 'unexpected lifecycle dependencies: ' + repr(sorted(undefined)))
    require(functions == set(API), 'unexpected lifecycle definitions: ' + repr(sorted(functions)))
    require(sorted(types.values()) == [28, 32], 'expected distinct child and host context types')
    require(all(not (size and flags & 0x80000000) or n in types
                for n, (size, _, flags) in sections.items()), 'unexpected writable lifecycle storage')
    return sorted(undefined)


def image_contract(path):
    with pefile.PE(str(path)) as pe:
        f, h = pe.FILE_HEADER, pe.OPTIONAL_HEADER
        require((f.Machine, f.TimeDateStamp, h.Magic, h.AddressOfEntryPoint, h.Subsystem) ==
                (0x1c4, 0, 0x10b, 0, 1) and f.Characteristics & 0x2002 == 0x2002,
                'expected a native, no-entry ARMNT DLL')
        require(h.DllCharacteristics & 0x140 == 0x140 and h.DATA_DIRECTORY[5].Size and
                not any(s.Characteristics & 0xa0000000 == 0xa0000000 for s in pe.sections),
                'expected NX, relocations, and non-writable code')
        require(not any(h.DATA_DIRECTORY[i].Size or h.DATA_DIRECTORY[i].VirtualAddress
                        for i in (1, 4, 9, 11, 12, 13, 14)), 'unexpected imports, certificate, TLS or CLR')
        symbols = pe.DIRECTORY_ENTRY_EXPORT.symbols
        exports = {s.name.decode('ascii'): s for s in symbols if s.name}
        require(set(exports) == set(API + GLOBALS) and len(exports) == len(symbols) and
                all(not s.forwarder for s in symbols), 'unexpected or forwarded exports')
        for name, symbol in exports.items():
            addr = symbol.address
            flags = pe.get_section_by_rva(addr & ~1).Characteristics
            if name in API:
                require(addr & 1 and flags & 0x20000000, 'not Thumb code: ' + name)
            else:
                require(not (addr & 3) and flags & 0xa0000000 == 0x80000000,
                        'not an aligned writable binding global: ' + name)
        return sorted(exports)


def build(work: Path) -> dict:
    work = work.resolve()
    require(not work.is_relative_to(HERE.parents[1]), 'use a scratch directory outside the project')
    work.mkdir(parents=True, exist_ok=True)
    require(not any(work.iterdir()), 'expected an empty scratch directory')
    kit = allocation_build(work)  # Also emits the exact case-insensitive WDK/KMDF VFS.
    wdk, fw, ver = (kit[k] for k in ('KIT', 'FW', 'VER'))
    manifests = {wdk: json.loads((wdk / 'manifest.json').read_bytes())['files'],
                 fw: json.loads((fw / 'manifest.json').read_bytes())}
    inc = [r['name'] for r in json.loads((work / 'vfs.json').read_bytes())['roots']]
    target = 'thumbv7-pc-windows-msvc'
    flags = ['--target=' + target, '-mcpu=cortex-a15', '-mfpu=none', '-mno-unaligned-access',
             '-mno-incremental-linker-compatible', '-fms-extensions', '-fms-compatibility-version=19.15',
             # KMDF's WDF_OBJECT_ATTRIBUTES_INIT uses RtlZeroMemory; clang -ffreestanding
             # otherwise emits a CRT memset import even for this fixed 32-byte record.
             '-Dmemset=__builtin_memset', '-fno-vectorize', '-fno-slp-vectorize',
             '-ffreestanding', '-nostdinc', '-std=c11', '-O2',
             '-Wall', '-Wextra', '-Werror', '-D_ARM_=1', '-D_KERNEL_MODE=1', '-D_WIN32_WINNT=0x0a00',
             '-DNTDDI_VERSION=0x0a000003', '-DKMDF_VERSION_MAJOR=1', '-DKMDF_VERSION_MINOR=21',
             '-ivfsoverlay', 'vfs.json', '-I', ALLOCATION, *[x for d in inc for x in ('-isystem', d)]]
    env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'TMPDIR': str(work), 'LD_LIBRARY_PATH':
           os.pathsep.join(str(kit['LLVM'] / p) for p in ('lib/x86_64-linux-gnu', 'lib/llvm-18/lib'))}

    def command(args):
        subprocess.run(args, cwd=work, env=env, timeout=60, check=True)

    used = set()
    for unit, output in [('lifecycle', ['-c', '-o', 'lifecycle.obj']), ('abi_fixture', ['-fsyntax-only'])]:
        source = HERE / (unit + '.c')
        deps = work / (unit + '.d')
        command([kit['CC'], *flags, '-MD', '-MF', deps.name, *output, source])
        text = deps.read_text().partition(':')[2].replace('\\\n', ' ')
        files = {Path(p).resolve() for p in shlex.split(text)}
        private = {source, HERE / 'lifecycle.h', ALLOCATION / 'allocation.h'}
        require(private <= files, 'missing project header for ' + unit)
        for path in files - private - used:
            base = next((d for d in manifests if path.is_relative_to(d)), None)
            require(base is not None, 'unexpected build dependency: ' + str(path))
            key = path.relative_to(base).as_posix()
            require(digest(path) == manifests[base][key]['sha256'], 'changed WDK/KMDF header: ' + key)
            used.add(path)
    require({'wdm.h', 'ntddk.h', 'wdfdevice.h', 'wdfobject.h', 'wdfsync.h', 'wdffuncenum.h'} <=
            {p.name.lower() for p in used}, 'missing PnP, context or lock ABI headers')
    undefined = coff_contract(work / 'lifecycle.obj')
    command([kit['LD'], '/dll', '/noentry', '/nodefaultlib', '/machine:arm', '/subsystem:native',
             '/nxcompat', '/dynamicbase', '/timestamp:0', '/out:pnp.dll', *OBJECTS,
             *('/export:' + n for n in API), *('/export:' + n + ',DATA' for n in GLOBALS)])
    exports = image_contract(work / 'pnp.dll')
    return {'target': target, 'wdk': ver, 'kmdf': '1.21', 'ntddi': '0x0a000003',
            'allocation_receipt_sha256': RECEIPT, 'verified_headers': len(used),
            'undefined_lifecycle_symbols': undefined, 'exports': exports,
            'sha256': {n: digest(work / n) for n in (*OBJECTS, 'pnp.dll')}}

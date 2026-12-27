#!/usr/bin/python3 -B
"""Replay MochaPwrSelect on synthetic ARM32 start descriptors, not a PnP start.

Run: /usr/bin/python3 -B replay.py   (prints JSON; all build products are temporary)
Or: runpy.run_path(str(path_to_replay))['run'](existing_scratch_directory)
"""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shlex
import struct
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pefile
import unicorn as uc

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
API = 'MochaPwrSelect'
WDK_VERSION = '10.0.17763.0'
HELPERS = {
    'touch-platform/verify_wdk.py': '8b8be851ad704b83261268f10671982306084d1caa8a120ac1e6d9d2363ff9e0',
    'triad-r7/gpu-clock-owner/check.py': 'a2cd4f7c9d578795fdbc05f842922a698e91765b7442c7ef4c833523ca4e6b6d',
    'triad-r7/gpu-start-resources/replay.py': '27124cd33846f7737aaac397049a6b1f0f1d053678b00e158a3af8bb9a6dfd08',
}
MANIFEST = 'f50c9fdf176e25570b0ef351a6f14d74f4beeaec692c966f02cd13740d46d28f'
CLANG = '8ef402d453d1ba4902e4ee0f0f847f6cfa01400c95aa43c24e97818b9c0e3f45'
LLD = '7ad9a0e8fe6d0e79b71172d731e33872c0274e49fceb7b516d774876d5a58ade'
TARGET = 'thumbv7-pc-windows-msvc'
DESCRIPTOR = struct.Struct('<BBHQI')  # independently asserted in the WDK translation unit
RESULT = struct.Struct('<III')
RAW = 0x6000667c
MAXLL = (1 << 63) - 1


def need(condition, why):
    if not condition:
        raise ValueError(why)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def pinned(path, expected):
    need(digest(path) == expected, 'changed offline input: ' + str(path))


def helpers():
    loaded = []
    for name, expected in HELPERS.items():
        path = ROOT / name
        pinned(path, expected)
        loaded.append(SimpleNamespace(**runpy.run_path(str(path))))
    return loaded


def build(folder, wdk, arm, manifest):
    folder.mkdir()
    vfs = wdk.header_overlay(wdk.KIT, folder)
    env = {'LC_ALL': 'C', 'PATH': '/usr/bin:/bin', 'TMPDIR': str(folder),
           'LD_LIBRARY_PATH': ':'.join(str(wdk.LLVM / d) for d in ('lib/x86_64-linux-gnu', 'lib/llvm-18/lib'))}
    # Unicorn 2.1.4 memory hooks lose Thumb IT state on some multi-slot blocks. Keep the
    # guards, but emit only single-slot IT instructions; this is a replay build, not the driver.
    flags = ['--target=' + TARGET, '-mcpu=cortex-a15', '-mrestrict-it', '-mfpu=none', '-mno-unaligned-access',
             '-mno-incremental-linker-compatible', '-fno-vectorize', '-fno-slp-vectorize',
             '-fms-extensions', '-fms-compatibility-version=19.15', '-std=c11', '-ffreestanding',
             '-nostdinc', '-O2', '-Wall', '-Wextra', '-Werror', '-D_ARM_=1', '-D_KERNEL_MODE=1',
             '-D_WIN32_WINNT=0x0a00', '-DNTDDI_VERSION=0x0a000003', '-ivfsoverlay', str(vfs),
             *[arg for inc in wdk.INCLUDES for arg in ('-isystem', str(wdk.KIT / inc))]]
    used = {}
    for stem in ('resource', 'test_abi'):
        source = HERE / (stem + '.c')
        subprocess.run([arm.CC, *flags, '-MD', '-MF', stem + '.d', '-c', source, '-o', stem + '.obj'],
                       cwd=folder, env=env, timeout=60, check=True)
        depfile = (folder / (stem + '.d')).read_text().partition(':')[2].replace('\\\n', ' ')
        deps = {(folder / f).resolve() for f in shlex.split(depfile)}
        local = {source, HERE / 'resource.h'}
        required = {wdk.KIT / 'Include' / WDK_VERSION / 'km' / f for f in ('ntddk.h', 'wdm.h')}
        need(local | required <= deps, 'missing real WDK or project declaration for ' + stem)
        for p in sorted(deps - local):
            key = p.relative_to(wdk.KIT).as_posix()
            if key not in used:
                used[key] = digest(p)
                need(used[key] == manifest[key]['sha256'], 'changed WDK dependency: ' + key)
        machine, _, stamp = struct.unpack_from('<HHI', (folder / (stem + '.obj')).read_bytes())
        need((machine, stamp) == (0x1c4, 0), 'not a timestamp-zero ARMNT object: ' + stem)
    # No fixture code, import library, WDF, CRT, entry point or operating system comes into the image.
    subprocess.run([arm.LD, '/dll', '/noentry', '/nodefaultlib', '/machine:arm', '/subsystem:console,10.00',
                    '/nxcompat', '/dynamicbase', '/timestamp:0', '/base:' + hex(arm.BASE), '/export:' + API,
                    'resource.obj', '/out:replay.dll'], cwd=folder, env=env, timeout=30, check=True)
    return used


class Machine:
    def __init__(self, path, arm, rt):
        self.rt = rt
        self.u = u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB | uc.UC_MODE_LITTLE_ENDIAN)
        with pefile.PE(str(path)) as pe:
            self.sym = arm.image(pe, {API})  # machine, PE32, no entry/imports/TLS/signature, Thumb code export
            h = pe.OPTIONAL_HEADER
            need(pe.FILE_HEADER.TimeDateStamp == 0 and pe.FILE_HEADER.Characteristics & 0x2000 and
                 (h.DllCharacteristics & 0x140) == 0x140 and not any(s.Characteristics & 0x80000000 for s in pe.sections),
                 'expected a timestamp-zero NX/DYNAMICBASE DLL with no writable sections')
            n = h.SizeOfImage
            need(0 < n <= 0x100000 and n % rt.PAGE == 0, 'invalid ARM replay image size')
            u.mem_map(arm.BASE, n, uc.UC_PROT_READ)
            u.mem_write(arm.BASE, pe.get_memory_mapped_image(max_virtual_address=n))
            for s in pe.sections:
                if s.Characteristics & 0x20000000:
                    extent = (max(s.Misc_VirtualSize, s.SizeOfRawData) + rt.PAGE - 1) & -rt.PAGE
                    need(s.VirtualAddress % rt.PAGE == 0 and 0 < extent <= n - s.VirtualAddress, 'code extent')
                    u.mem_protect(arm.BASE + s.VirtualAddress, extent, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        self.allowed = []
        self.slot = None
        self.label = ''
        for p in (rt.DATA, rt.IFR):
            u.mem_map(p, rt.PAGE, uc.UC_PROT_READ)
            u.hook_add(uc.UC_HOOK_MEM_READ, self.input_read, begin=p, end=p + rt.PAGE - 1)
        for p in (rt.OUT, rt.STACK):
            u.mem_map(p, rt.PAGE, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        u.mem_map(rt.STOP, rt.PAGE, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        u.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, self.output_access,
                   begin=rt.OUT, end=rt.OUT + rt.PAGE - 1)
        self.canary = bytes((i * 73 + 19) & 255 for i in range(rt.PAGE))
        self.calls = 0
        self.groups = Counter()
        self.accepted = 0

    def input_read(self, _, access, addr, size, value, data):
        need(any(p <= addr and addr + size <= p + DESCRIPTOR.size for p in self.allowed),
             self.label + ': descriptor read outside a live record or before both counts were accepted')

    def output_access(self, _, access, addr, size, value, data):
        need(self.slot is not None and self.slot <= addr and addr + size <= self.slot + RESULT.size,
             self.label + ': access outside output record')

    def check(self, group, name, raw, translated, *, counts=(1, 1), want=None, null_out=False, reuse=False):
        rt, u = self.rt, self.u
        self.label = group + '/' + str(name)
        # Rotate independently between true page boundaries and 4-but-not-8-aligned ARM objects.
        offsets = (0, 4, rt.PAGE - DESCRIPTOR.size)
        a = rt.DATA + offsets[self.calls % 3] if raw is not None else 0
        b = rt.IFR + offsets[(self.calls + 1) % 3] if translated is not None else 0
        if a:
            u.mem_write(a, raw)
        if b:
            u.mem_write(b, translated)
        self.allowed = [p for p in (a, b) if p] if counts == (1, 1) else []
        if not reuse:
            u.mem_write(rt.OUT, self.canary)
            self.slot = rt.OUT + (0, 4, rt.PAGE - RESULT.size)[self.calls % 3]
        if null_out:
            self.slot = None
        dst = self.slot or 0
        before = bytes(u.mem_read(rt.OUT, rt.PAGE))
        expected = bytearray(before)
        if dst:
            words = (want & 0xffffffff, want >> 32, 4) if want is not None else (0, 0, 0)
            start = dst - rt.OUT
            expected[start:start + RESULT.size] = RESULT.pack(*words)
        try:
            # Four register arguments and the fifth at incoming [SP], with 8-byte aligned SP.
            # This pinned caller checks the return PC, SP and r4..r11 after each call.
            status = rt.Thumb.call(self, API, [a, counts[0], b, counts[1], dst])
        except (uc.UcError, AssertionError) as exc:
            raise ValueError(self.label + ': ARM call failed: ' + str(exc)) from exc
        need(status == 0 if want is not None else status >= 0x80000000,
             f'{self.label}: unexpected NTSTATUS {status:#010x}')
        need(u.mem_read(rt.OUT, rt.PAGE) == expected, self.label + ': wrong result, stale output or guard bytes')
        self.calls += 1
        self.accepted += want is not None
        self.groups[group] += 1


def descriptor(address, *, typ=3, share=1, flags=1, length=4):
    return DESCRIPTOR.pack(typ, share, flags, address, length)


def exercise(machine):
    check = machine.check
    raw = descriptor(RAW)
    relocated = 0x123456789abcdef0
    translated = descriptor(relocated)
    # Include identity, a different offset, low-word-zero translations and both sides of 4 GiB.
    good = (RAW, 4, RAW + 4, 0xa000067c, 0xfffffffc, 0x100000000, 0x100000004,
            0x16000667c, relocated, 0x12345678fffffffc, 0x7fffffff00000000, MAXLL - 7, MAXLL - 3)
    for address in good:
        check('accepted_translation', hex(address), raw, descriptor(address), want=address)
    counts = (0, 1, 2, 3, 0x101, 0x10001, 0x80000001, 0xffffffff)
    for x in counts:
        for y in counts:
            if (x, y) != (1, 1):
                check('count_before_read', (x, y), raw, translated, counts=(x, y))
    for a, b in ((None, translated), (raw, None), (None, None)):
        check('null_descriptor', (a is None, b is None), a, b)
    check('null_output', 'valid_inputs', raw, translated, null_out=True)
    check('null_output', 'invalid_counts', raw, translated, counts=(0, 1), null_out=True)

    for side in ('raw', 'translated'):
        for name, values in (
            ('typ', (i for i in range(256) if i != 3)),
            ('share', (i for i in range(256) if i != 1)),
            ('flags', sorted({0, 3, 7, 0xff, 0xfffe, 0xffff} |
                             {k for i in range(1, 16) for k in (1 << i, 1 | (1 << i))})),
            ('length', (0, 1, 2, 3, 5, 8, 0x100, 0x1000, 0x10004, 0xfffffffc, 0xffffffff)),
        ):
            for val in values:
                changed = descriptor(RAW if side == 'raw' else relocated, **{name: val})
                a, b = (changed, translated) if side == 'raw' else (raw, changed)
                check(side + '_' + name, hex(val), a, b)
    # Exact raw Start, including every bit in HighPart. One matching LowPart alone grants nothing.
    for address in sorted({0, RAW - 4, RAW + 4, MAXLL, (1 << 64) - 1} | {RAW ^ (1 << i) for i in range(64)}):
        check('raw_address', hex(address), descriptor(address), translated)
    bad = {0, MAXLL + 1, MAXLL + 5, 0x800000006000667c, 0xfffffffffffffffc, (1 << 64) - 1}
    for address in sorted(bad | {a + d for a in good for d in (1, 2, 3)}):
        check('translated_address', hex(address), raw, descriptor(address))

    # Keep the exact successfully written nonzero Low, High, Length in place before each rejection.
    for label, a, b, counts in (('raw_count', raw, translated, (2, 1)), ('translated_count', raw, translated, (1, 0)),
                                ('raw_null', None, translated, (1, 1)), ('translated_null', raw, None, (1, 1)),
                                ('raw_word', descriptor(RAW + 4), translated, (1, 1)),
                                ('translated_end', raw, descriptor(MAXLL), (1, 1))):
        check('stale_seed', label, raw, translated, want=relocated)
        check('stale_clear', label, a, b, counts=counts, reuse=True)
    return {'calls': machine.calls, 'accepted': machine.accepted, 'rejected': machine.calls - machine.accepted,
            'by_case': dict(machine.groups), 'accepted_translation_starts': [f'0x{n:016x}' for n in good],
            'max_accepted_last_byte': hex(good[-1] + 3)}


def run(work: Path) -> dict:
    """Build twice, inspect, then execute the selector; leave the supplied scratch directory unchanged."""
    wdk, arm, rt = helpers()
    pinned(arm.CC, CLANG)
    pinned(arm.LD, LLD)
    pinned(wdk.KIT / 'manifest.json', MANIFEST)
    manifest = json.loads((wdk.KIT / 'manifest.json').read_bytes())['files']
    with TemporaryDirectory(prefix='pwr-resource-', dir=Path(work).resolve()) as tmp:
        first, repeat = Path(tmp) / 'first', Path(tmp) / 'repeat'
        used = build(first, wdk, arm, manifest)
        need(build(repeat, wdk, arm, manifest) == used, 'inconsistent WDK input set')
        products = {}
        for name in ('resource.obj', 'test_abi.obj', 'replay.dll'):
            blob = (first / name).read_bytes()
            need(blob == (repeat / name).read_bytes(), 'non-reproducible ARM build: ' + name)
            products[name] = {'bytes': len(blob), 'sha256': sha256(blob).hexdigest()}
        tests = exercise(Machine(first / 'replay.dll', arm, rt))
    return {'exports': [API], 'imports': [], 'image': 'no-entry ARMNT PE32 DLL', 'target': TARGET,
            'wdk_version': WDK_VERSION, 'ntddi_version': '0x0a000003', 'wdk_manifest_sha256': MANIFEST,
            'verified_wdk_headers': len(used), 'clang_sha256': CLANG, 'lld_sha256': LLD,
            'helper_sha256': dict(HELPERS), 'source_sha256': {n: digest(HERE / n) for n in
                ('resource.c', 'resource.h', 'test_abi.c', 'replay.py')},
            'descriptor_bytes': DESCRIPTOR.size, 'output_bytes': RESULT.size, 'builds_identical': True,
            'products': products, 'arm_replay': tests,
            'scope': 'Synthetic paired descriptors only. Same FDO and start assumed, not authenticated. '
                     'No address mapping, OS, device, package or signing.'}


if __name__ == '__main__':
    with TemporaryDirectory(prefix='mocha-select-') as scratch:
        print(json.dumps(run(Path(scratch)), indent=2, sort_keys=True))

#!/usr/bin/python3
"""Replay just the CPU paths of the exact, unmodified ARMNT console binary.

From mocha-uefi: /usr/bin/python3 -B triad-r7/cpu-identity-console/reader_test.py --verify
An optional positional build.json reuses a separately prepared clean build.
No Windows boot, driver, hardware or display path is exercised.
"""
import argparse
from collections import Counter
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SRC = ROOT / 'cpu-gpu-check'
sys.path.insert(0, str(SRC))
import test_arm as arm

# Never import the identically named neighbouring console builder by accident.
spec = importlib.util.spec_from_file_location('reader_compute_build', SRC / 'build.py')
compute = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compute)
SHA = '39af2b1162b5c6f3e272338210de8d7ec304b55402118152b9f29d5b9b057a4d'
OLD = 'ac779bf1893ae88cd05f648a7386c276ce006e12220e94fb38a4c89e33f46687'
OLD_V1 = '2fc03bb1d79222086f1b1a517dfcab4866cc2c55c76931c811b7baa234202c64'
FIELD_WIM = ROOT / 'build/windows-triad-r7/media/pe1/boot.wim'
FIELD_SHA = '51d4b423ac29b2a128248dee001813e587df6607d237d3339d335934d679e561'
PROOF = HERE / 'reader-proof.json'
CPU_APIS = ('RegGetValueW', 'GetNativeSystemInfo', 'GetActiveProcessorCount',
            'GetActiveProcessorGroupCount', 'GetLogicalProcessorInformationEx',
            'GetProcessAffinityMask', 'GetSystemFirmwareTable', 'SetThreadAffinityMask',
            'GetCurrentProcessorNumberEx')
KEY = r'HARDWARE\DESCRIPTION\System\CentralProcessor\0'
check = arm.check


class Trace(arm.Machine):
    def __init__(self, binary):
        self.calls = Counter()
        super().__init__(binary)

    def dispatch(self, uc, pc, size, user):
        self.calls[self.names[pc]] += 1
        super().dispatch(uc, pc, size, user)


def inventory(binary, *, active=1, native=1, masks=(1,), declared=4, name='Test registry name',
              status=0, level=7, revision=0x1234, bad_record=False):
    m = Trace(binary)
    records = bytearray()
    for mask in masks:
        record = bytearray(44)  # ARM32 SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX(GroupCount=1)
        struct.pack_into('<II', record, 0, 0, 0 if bad_record else len(record))
        struct.pack_into('<HI', record, 30, 1, mask)
        records += record
    madt = arm.apic(*(arm.gicc(i) for i in range(declared)))
    system_mask = (1 << active) - 1
    # No scheduling APIs or display APIs are provided: an unexpected call fails the case.
    def sysinfo(ptr):
        raw = bytearray(36)
        struct.pack_into('<H', raw, 0, 5)
        struct.pack_into('<I', raw, 20, native)
        struct.pack_into('<HH', raw, 32, level, revision)
        m.write(ptr, raw)

    def registry(root, key, value, flags, kind, buf, size):
        check((root, m.string(key, True), m.string(value, True), flags, kind, m.word(size)) ==
              (0x80000002, KEY, 'ProcessorNameString', 2, 0, 256), 'wrong registry source or contract')
        # Even if bytes remain on failure, they must not be interpreted as a processor name.
        raw = (('INVALID stale contents' if status else name) + '\0').encode('utf-16-le')
        check(len(raw) <= m.word(size), 'oversize fixture')
        m.write(buf, raw)
        m.setword(size, 512 if status == 234 else len(raw))
        return status

    def active_count(group):
        check(group == 0xffff, 'not ALL_PROCESSOR_GROUPS')
        return active

    def affinity(proc, allowed, system):
        check(proc == 0xffffffff, 'non-current process')
        m.setword(allowed, system_mask)
        m.setword(system, system_mask)
        return 1

    allocated = set()
    def alloc(heap, flags, size):
        check((heap, flags) == (0xa00, 0) and size in (len(records), len(madt)), 'unexpected allocation')
        ptr = m.alloc(size)
        allocated.add(ptr)
        return ptr

    def free(heap, flags, ptr):
        check((heap, flags) == (0xa00, 0) and ptr in allocated, 'unexpected free')
        allocated.remove(ptr)
        return 1

    def core_records(relation, ptr, size):
        check(relation == 0, 'not RelationProcessorCore')
        if not ptr:
            check(m.word(size) == 0, 'nonzero initial size')
            m.setword(size, len(records))
            return 0
        check(ptr in allocated and m.word(size) == len(records), 'wrong records buffer')
        m.write(ptr, records)
        return 1

    def firmware(provider, table, ptr, length):
        check((provider, table) == (0x41435049, 0x43495041), 'not ACPI/APIC')
        if ptr:
            check(ptr in allocated and length == len(madt), 'wrong MADT buffer')
            m.write(ptr, madt)
        else:
            check(length == 0, 'unexpected MADT size query')
        return len(madt)

    for symbol, argc, fn in (
        ('GetNativeSystemInfo', 1, sysinfo), ('RegGetValueW', 7, registry),
        ('GetActiveProcessorGroupCount', 0, lambda: 1), ('GetActiveProcessorCount', 1, active_count),
        ('GetCurrentProcess', 0, lambda: 0xffffffff), ('GetProcessAffinityMask', 3, affinity),
        ('GetProcessHeap', 0, lambda: 0xa00), ('HeapAlloc', 3, alloc), ('HeapFree', 3, free),
        ('GetLastError', 0, lambda: 122), ('GetLogicalProcessorInformationEx', 3, core_records),
        ('GetSystemFirmwareTable', 4, firmware)):
        m.api(symbol, argc, fn)
    rc = m.call('inspect_cpu', 0)
    check(rc == (4 if bad_record or not active else 0) and not allocated, 'CPU return or heap mismatch')
    check(m.calls['RegGetValueW'] == m.calls['GetActiveProcessorCount'] == m.calls['GetNativeSystemInfo'] == 1,
          'unexpected observation count')
    check(m.calls['GetLogicalProcessorInformationEx'] == 2 and m.calls['GetSystemFirmwareTable'] == 2,
          'unpaired data query')
    safe_name = ''.join(' ' if ord(c) < 32 or ord(c) == 127 else c for c in name)
    identity = f'cpu.windows_name_status={status}' if status else 'cpu.windows_name=' + safe_name
    expected = [f'cpu.arch=5 active_logical={active} groups=1 native_count={native}', identity,
                f'cpu.native_level={level} native_revision=0x{revision:04x}',
                f'cpu.process_mask=0x{system_mask:08x} system_mask=0x{system_mask:08x}']
    if not bad_record:
        expected.extend(f'cpu.core[{i}].group=0 mask=0x{mask:08x}' for i, mask in enumerate(masks))
        expected.append(f'cpu.windows_core_records={len(masks)} logical_in_records={sum(x.bit_count() for x in masks)}')
    check([s for s in m.lines if s.startswith('cpu.')] == expected, 'incorrect CPU rows: ' + repr(m.lines))
    declared_line = f'madt.gicc_count={declared} enabled={declared}'
    check(declared_line in m.lines, 'wrong firmware count')
    return {'inspect_cpu_return': rc, 'cpu_rows': expected, 'madt_count_row': declared_line,
            'registry_calls': m.calls['RegGetValueW'], 'affinity_writes': m.calls['SetThreadAffinityMask']}


def frozen_inputs():
    rows = {}
    for rel, digest in (
            ('build/windows-cpu-gpu-15035-r6/check/MochaCompute.exe', OLD_V1),
            ('build/windows-cpu-gpu-15035-r6/check-v2/MochaCompute.exe', OLD),
            ('build/windows-cpu-gpu-15035-r7-kb2/pe-kernel/MochaCompute.exe', OLD)):
        raw = (ROOT / rel).read_bytes()
        check(hashlib.sha256(raw).hexdigest() == digest, 'frozen reader hash: ' + rel)
        with arm.pefile.PE(data=raw) as pe:
            names = [s.name for d in pe.DIRECTORY_ENTRY_IMPORT for s in d.imports]
            check(b'RegGetValueW' not in names and all(needle not in raw for needle in (
                'ProcessorNameString'.encode('utf-16-le'), b'cpu.windows_name', b'cpu.native_level')),
                'unexpected identity import/strings: ' + rel)
        rows[rel] = {'sha256': digest, 'bytes': len(raw), 'registry_import_or_identity_literals': False}
    return rows


def verify(path):
    meta = json.loads(path.read_bytes())
    check(meta['executable'] == 'MochaCompute.exe' and meta['sha256'] == SHA, 'not the current reader')
    check(meta['original_image']['sha256'] == compute.WIM_SHA and meta['sdk_deb_sha256'] == compute.SDK_SHA,
          'unexpected build inputs')
    check(all(compute.sha(SRC / n) == v for n, v in meta['sources_sha256'].items()), 'source snapshot mismatch')
    raw = path.with_name('MochaCompute.exe').read_bytes()
    binary = arm.Binary(raw, meta)
    check(set(CPU_APIS) <= {n for n, _ in binary.imports}, 'missing PE imports')
    resolutions = {n: meta['resolutions']['kernel32.dll'][n] for n in CPU_APIS}
    check(all(int(row['thumb_export_rva'], 16) & 1 for row in resolutions.values()), 'not Thumb exports')

    check(compute.sha(FIELD_WIM) == FIELD_SHA, 'archived WinPE WIM mismatch')
    field_dlls = {}
    for dll in ('apisetschema.dll', 'kernel32.dll', 'kernelbase.dll', 'ntdll.dll'):
        data = compute.wim('extract', FIELD_WIM, '1', '/Windows/System32/' + dll,
                           '--to-stdout', stdout=subprocess.PIPE).stdout
        digest = hashlib.sha256(data).hexdigest()
        check(digest == meta['provider_sha256'][dll], 'field CPU provider mismatch: ' + dll)
        field_dlls[dll] = digest

    cases = {
        'single_active_four_declared': {'name': 'Test\r\nCaf\u00e9\x7fX', 'level': 12, 'revision': 0xab01},
        'four_active_two_core_records_one_declared': {'active': 4, 'native': 4, 'masks': (3, 12), 'declared': 1},
        'missing_value': {'status': 2}, 'access_denied': {'status': 5}, 'buffer_too_small': {'status': 234},
        'empty_value': {'name': ''}, 'literal_placeholder': {'name': 'Not Available'},
        'zero_active_no_fallback': {'active': 0, 'native': 4}, 'malformed_core_record': {'bad_record': True}}
    return {
        'scope': 'Cortex-A15 Thumb-2 instructions from exact PE; modeled API returns, not a VM, OS or device. '
                 'inspect_cpu(0) is the CPU part of inventory; not a claim about the full CLI or a tablet name/count.',
        'exe_sha256': SHA, 'bytes': len(raw), 'clean_link_sha256': meta['reproducible_build_sha256'],
        'compiler': meta['clang'], 'linker': meta['linker'], 'pe': meta['pe'], 'inspect_cpu_rva': meta['symbols_rva']['inspect_cpu'],
        'sdk_sha256': meta['sdk_deb_sha256'], 'enterprise_wim': meta['original_image'],
        'sources_sha256': meta['sources_sha256'], 'test_inputs_sha256': {n: compute.sha(SRC / n) for n in ('test_arm.py', 'test_cpu.py')},
        'api_fixture_versions': {'unicorn': arm.unicorn.__version__, 'pefile': arm.pefile.__version__},
        'field_wim': {'path': FIELD_WIM.relative_to(ROOT).as_posix(), 'sha256': FIELD_SHA, 'index': 1,
                      'byte_identical_cpu_providers_and_api_set_schema': field_dlls},
        'cpu_import_resolution': resolutions, 'frozen_non_identity_readers': frozen_inputs(),
        'existing_linked_cpu_cases': arm.cpu(binary),
        'focused_inventory_cases': {k: inventory(binary, **v) for k, v in cases.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build_receipt', nargs='?', type=Path)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--verify', action='store_true', help='compare to the checked-in proof (read-only)')
    actions.add_argument('--record', action='store_true', help='create a new proof; refuse to replace any file')
    args = parser.parse_args()
    if args.build_receipt:
        proof = verify(args.build_receipt.resolve())
    else:
        with tempfile.TemporaryDirectory(prefix='mocha-compute-reader-') as tmp:
            subprocess.run([sys.executable, '-B', str(SRC / 'build.py'), '--out', tmp], check=True)
            proof = verify(Path(tmp) / 'build.json')
    if args.record:
        with PROOF.open('x', encoding='utf-8') as f:
            f.write(json.dumps(proof, sort_keys=True, indent=2) + '\n')
    elif args.verify:
        check(json.loads(PROOF.read_bytes()) == proof, 'reader proof differs')
    print(f'{SHA}: {len(proof["existing_linked_cpu_cases"])} existing CPU cases, '
          f'{len(proof["focused_inventory_cases"])} focused read-only inventory cases passed')


if __name__ == '__main__':
    main()

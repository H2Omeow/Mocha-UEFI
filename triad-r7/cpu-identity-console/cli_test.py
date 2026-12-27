#!/usr/bin/python3
"""Replay the exact CPU reader process entry, to ExitProcess, with CPU0 API fixtures.

From mocha-uefi: /usr/bin/python3 -B triad-r7/cpu-identity-console/cli_test.py --verify
Pass an optional build.json to reuse a clean reader build. No Windows or menu is run.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import reader_test as reader

arm = reader.arm
check = arm.check
PROOF = Path(__file__).with_name('cli-proof.json')
NAME = 'CLI fixture processor'
MAILBOX = 0x80800000  # Synthetic firmware declaration; no memory access at this address.


class ProcessExit(Exception):
    pass


def run_cli(binary, mode, status, *, query=None, expected_name=NAME):
    """Optional query returns (Win32 status, raw REG_SZ bytes or None) for the actual lookup."""
    m = reader.Trace(binary)
    invoked = []
    def entry(uc, pc, size, symbol):
        invoked.append([symbol, None if symbol == 'mainCRTStartup' else uc.reg_read(arm.R[0])])
    for symbol in ('mainCRTStartup', 'inspect_cpu', 'inspect_display'):
        va = binary.symbols[symbol]
        m.u.hook_add(arm.UC_HOOK_CODE, entry, user_data=symbol, begin=va, end=va)

    def wide(s):
        data = (s + '\0').encode('utf-16-le')
        return m.alloc(len(data), data)
    cmd = wide('MochaCompute.exe ' + mode)
    argv = m.alloc(12, struct.pack('<III', wide('MochaCompute.exe'), wide(mode), 0))
    def split(ptr, argc):
        check(ptr == cmd, 'wrong command line')
        m.setword(argc, 2)
        return argv
    def free_argv(ptr):
        check(ptr == argv, 'wrong argv')
        return 0
    def version(ptr):
        check(m.word(ptr) == 276, 'bad ARM32 RTL_OSVERSIONINFOW size')
        for off, value in ((4, 10), (8, 0), (12, 15035)):
            m.setword(ptr + off, value)
        return 0
    def native(ptr):
        data = bytearray(36)
        struct.pack_into('<H', data, 0, 5)
        struct.pack_into('<I', data, 20, 1)
        struct.pack_into('<HH', data, 32, 7, 0x1234)
        m.write(ptr, data)
    def registry(root, key, which, flags, kind, buf, size):
        check(mode == 'inventory' and (root, m.string(key, True), m.string(which, True), flags, kind, m.word(size)) ==
              (0x80000002, reader.KEY, 'ProcessorNameString', 2, 0, 256), 'unexpected registry call')
        if query is None:
            rc, data = status, (NAME + '\0').encode('utf-16-le') if not status else None
        else:
            rc, data = query(root, m.string(key, True), m.string(which, True))
        check((rc == 0) == (data is not None), 'inconsistent modeled registry reply')
        if rc:
            data = 'INVALID stale contents\0'.encode('utf-16-le')
        check(isinstance(data, bytes) and len(data) <= m.word(size), 'bad registry fixture buffer')
        m.write(buf, data)
        m.setword(size, len(data))
        return rc

    rec = bytearray(44)
    struct.pack_into('<II', rec, 0, 0, len(rec))
    struct.pack_into('<HI', rec, 30, 1, 1)
    gicc = bytearray(arm.gicc(0))
    struct.pack_into('<Q', gicc, 24, MAILBOX)
    madt = arm.apic(gicc)
    allocations = {}
    last_error = 0
    def alloc(heap, flags, n):
        check((heap, flags) == (7, 0) and n in (len(madt), len(rec)), 'wrong allocation')
        ptr = m.alloc(n)
        allocations[ptr] = n
        return ptr
    def free(heap, flags, ptr):
        check((heap, flags) == (7, 0) and ptr in allocations, 'wrong free')
        del allocations[ptr]
        return 1
    def topology(relation, ptr, n):
        nonlocal last_error
        check(relation == 0, 'expected RelationProcessorCore')
        if not ptr:
            check(m.word(n) == 0, 'initial topology capacity')
            m.setword(n, len(rec))
            last_error = 122
            return 0
        check(m.word(n) == allocations.get(ptr) == len(rec), 'wrong topology capacity')
        m.write(ptr, rec)
        return 1
    def firmware(provider, table, ptr, n):
        check((provider, table) == (0x41435049, 0x43495041), 'expected ACPI/APIC')
        if ptr:
            check(n == allocations.get(ptr) == len(madt), 'wrong MADT capacity')
            m.write(ptr, madt)
        else:
            check(n == 0, 'unexpected MADT size query')
        return len(madt)
    def active(group):
        check(group == 0xffff, 'wrong processor-group selector')
        return 1
    def masks(process, allowed, system):
        check(process == 0xffffffff, 'non-current process')
        m.setword(allowed, 1)
        m.setword(system, 1)
        return 1
    schedule = []
    def pin(thread, mask):
        check(mode == 'cores' and (thread, mask) == (0xfffffffe, 1), 'pin outside modeled CPU0 thread')
        schedule.append(['SetThreadAffinityMask', mask])
        return 1  # Previous and selected masks are both 1 on the CPU0-only fixture.
    def number(ptr):
        check(mode == 'cores', 'unexpected inventory scheduling')
        schedule.append(['GetCurrentProcessorNumberEx', 0])
        m.write(ptr, struct.pack('<HBB', 0, 0, 0))
    loads = []
    def load(ptr, file, flags):
        nonlocal last_error
        dll = m.string(ptr, True)
        check(mode == 'inventory' and (dll, file, flags) == ('dxgi.dll', 0, 0x800), 'unexpected DLL load')
        loads.append(dll)
        last_error = 126  # ERROR_MOD_NOT_FOUND
        return 0
    output = bytearray()
    def capture(handle, ptr, n, written, overlapped):
        output.extend(m.read(ptr, n))
        return m.write_file(handle, ptr, n, written, overlapped)
    def exit_process(code):
        raise ProcessExit(code)

    for sym, argc, fn in (
            ('GetCommandLineW', 0, lambda: cmd), ('CommandLineToArgvW', 2, split), ('LocalFree', 1, free_argv),
            ('lstrcmpW', 2, lambda a, b: int(m.string(a, True) != m.string(b, True))), ('RtlGetVersion', 1, version),
            ('GetNativeSystemInfo', 1, native), ('RegGetValueW', 7, registry), ('GetActiveProcessorGroupCount', 0, lambda: 1),
            ('GetActiveProcessorCount', 1, active), ('GetCurrentProcess', 0, lambda: 0xffffffff),
            ('GetProcessAffinityMask', 3, masks), ('GetLogicalProcessorInformationEx', 3, topology),
            ('GetSystemFirmwareTable', 4, firmware), ('GetLastError', 0, lambda: last_error),
            ('GetProcessHeap', 0, lambda: 7), ('HeapAlloc', 3, alloc), ('HeapFree', 3, free),
            ('GetCurrentThread', 0, lambda: 0xfffffffe), ('SetThreadAffinityMask', 2, pin),
            ('GetCurrentProcessorNumberEx', 1, number), ('LoadLibraryExW', 3, load),
            ('WriteFile', 5, capture), ('ExitProcess', 1, exit_process)):
        m.api(sym, argc, fn)
    try:
        m.call('mainCRTStartup')
    except ProcessExit as exited:
        code, = exited.args
    else:
        raise AssertionError('process entry did not call ExitProcess')

    inv = mode == 'inventory'
    expected = [f'probe=MochaCompute/2 build=15035 arch=5 mode={mode}',
                'cpu.arch=5 active_logical=1 groups=1 native_count=1']
    if inv:
        expected += [f'cpu.windows_name_status={status}' if status else 'cpu.windows_name=' + expected_name,
                     'cpu.native_level=7 native_revision=0x1234']
    expected += ['cpu.process_mask=0x00000001 system_mask=0x00000001', 'cpu.core[0].group=0 mask=0x00000001',
                 'cpu.windows_core_records=1 logical_in_records=1', 'madt.gicc_count=1 enabled=1',
                 f'madt.gicc[0].uid=0 flags=0x00000001 park_version=1 mailbox=0x{MAILBOX:016x}']
    expected += (['dxgi.unavailable=1', 'inventory.cpu=0 display=2', 'probe.exit=2'] if inv else
                 ['cpu.schedule.request=0 before=0:0 after=0:0 checksum=0x9c693a41 ok=1',
                  'cpu.scheduled_logical=1 all_windows_active=yes', 'probe.exit=0'])
    check(code == (2 if inv else 0), 'incorrect native ExitProcess code')
    check(output == ('\r\n'.join(expected) + '\r\n').encode('utf-8'), 'incorrect stdout bytes: ' + repr(output))
    check(not allocations and m.calls['LocalFree'] == m.calls['ExitProcess'] == m.calls['RtlGetVersion'] == 1,
          'CLI cleanup, target guard or exit not reached')
    check(m.calls['GetNativeSystemInfo'] == 2 and m.calls['RegGetValueW'] == int(inv), 'wrong identity calls')
    check(loads == (['dxgi.dll'] if inv else []), 'wrong DLL path')
    check(schedule == ([] if inv else [['SetThreadAffinityMask', 1], ['GetCurrentProcessorNumberEx', 0],
                                       ['GetCurrentProcessorNumberEx', 0], ['SetThreadAffinityMask', 1]]),
          'wrong CPU0 scheduling sequence')
    check(invoked == [['mainCRTStartup', None], ['inspect_cpu', int(not inv)]] +
          ([['inspect_display', 0]] if inv else []), 'wrong linked CLI path: ' + repr(invoked))
    rows = bytes(output[:-2]).decode('utf-8').split('\r\n')
    return {'command_line': m.string(cmd, True), 'linked_entries_and_arg0': invoked, 'exit_process_arg': code,
            'registry_calls': m.calls['RegGetValueW'], 'modeled_system32_loads': loads, 'thread_affinity_calls': schedule,
            'stdout_bytes': len(output), 'stdout_sha256': hashlib.sha256(output).hexdigest(),
            'first_seven_stdout_rows': rows[:7], 'remaining_stdout_rows': rows[7:]}


def verify(path):
    info = json.loads(path.read_bytes())
    check(info['executable'] == 'MochaCompute.exe' and info['sha256'] == reader.SHA, 'wrong reader')
    raw = path.with_name(info['executable']).read_bytes()
    binary = arm.Binary(raw, info)
    with arm.pefile.PE(data=raw) as pe:
        entry = pe.OPTIONAL_HEADER.AddressOfEntryPoint
        check((pe.OPTIONAL_HEADER.ImageBase + entry) == (binary.symbols['mainCRTStartup'] | 1),
              'link map does not identify the PE process entry')
    check(reader.compute.sha(reader.FIELD_WIM) == reader.FIELD_SHA, 'wrong PE1 WIM')
    paths = reader.compute.wim('dir', reader.FIELD_WIM, '1', '--path=/Windows/System32', stdout=subprocess.PIPE)
    paths = {p.replace('\\', '/').casefold() for p in paths.stdout.decode('utf-8').splitlines()}
    check('/windows/system32/kernel32.dll' in paths and '/windows/system32/dxgi.dll' not in paths,
          'PE1 System32 field directory inconsistent with fixture')
    cases = {label: run_cli(binary, mode, status) for label, mode, status in (
        ('inventory_name', 'inventory', 0), ('inventory_absent', 'inventory', 2),
        ('inventory_denied', 'inventory', 5), ('cores_cpu0', 'cores', None))}
    return {'exe_sha256': binary.sha, 'bytes': len(raw), 'thumb_process_entry_rva': hex(entry),
            'field_pe1_wim': {'sha256': reader.FIELD_SHA, 'index': 1, 'system32_kernel32_present': True,
                              'system32_dxgi_present': False}, 'cases': cases,
            'scope': 'Unicorn executed the linked Thumb process entry and its CPU/display dispatch. Win32 APIs, '
                     'CPU0, registry values, native level/revision, GICC and System32 load failure are modeled. '
                     'Rows are the exact UTF-8 stdout writes split at CRLF, with a final CRLF. No outer wrapper, '
                     'pagination, screen display, actual scheduler/firmware I/O, hardware or Windows boot was exercised.'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('build_receipt', type=Path, nargs='?')
    modes = p.add_mutually_exclusive_group()
    modes.add_argument('--record', action='store_true', help='create a new proof; never replace an existing one')
    modes.add_argument('--verify', action='store_true', help='compare the proof without writing')
    args = p.parse_args()
    if args.build_receipt:
        proof = verify(args.build_receipt.resolve())
    else:
        with tempfile.TemporaryDirectory(prefix='mocha-reader-cli-') as tmp:
            subprocess.run([sys.executable, '-B', str(reader.SRC / 'build.py'), '--out', tmp], check=True)
            proof = verify(Path(tmp) / 'build.json')
    if args.record:
        with PROOF.open('x', encoding='utf-8') as f:
            f.write(json.dumps(proof, sort_keys=True, indent=2) + '\n')
    elif args.verify:
        check(json.loads(PROOF.read_bytes()) == proof, 'CLI proof differs')
    print(proof['exe_sha256'], {k: v['exit_process_arg'] for k, v in proof['cases'].items()})


if __name__ == '__main__':
    main()

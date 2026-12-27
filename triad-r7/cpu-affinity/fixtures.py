"""Synthetic Win32 API inputs, not a boot, hardware capture or scheduler emulator."""
import json
import struct
import subprocess
import sys
from unicorn import UC_HOOK_MEM_WRITE


RESULT = 'candidate.result=four_target_specific_workloads'
RUN_ID = (0x12345678, 0x9abcdef0)
OTHER_RUN = (0x12345679, 0x9abcdef1)  # Same XOR; individual rows must still carry the full run ID.


def work_values(seed):
    values = [seed]
    for _ in range(64):
        values.append((1664525 * values[-1] + 1013904223) & 0xffffffff)
    return values


DEFAULT_BASE = 0xa2480000
PARKING_MAPS = {
    'same-low': (0x80000000, 0x80000000),
    'same-high': (0xf1efc000, 0xf1efc000),
    'one-page-up': (DEFAULT_BASE, DEFAULT_BASE + 4096),
    'one-page-down': (DEFAULT_BASE + 4096, DEFAULT_BASE),
    'low-to-high': (0x80000000, 0xf1efc000),
    'high-to-low': (0xf1efc000, 0x80000000),
}


GIC_FAULTS = ('missing-gicd', 'duplicate-gicd', 'short-gicd', 'wrong-gicd-id', 'wrong-gicd-base',
              'gicd-base-high', 'wrong-gicd-vector', 'wrong-gicd-version', 'wrong-gicc-base', 'gicc-base-high')
LATE_GIC = {'late-' + fault: fault for fault in GIC_FAULTS}
NATIVE_MASK_FAULTS = {'native-mask-empty': 0, 'native-mask-cpu0': 1,
                      'native-mask-wrong-four': 0x17, 'native-mask-extra': 0x1f}
LATE_NATIVE = {'late-' + name: mask for name, mask in NATIVE_MASK_FAULTS.items()}


def table(arm, case, count, base=DEFAULT_BASE, board=None):
    if case == 'held-board':
        arm.check(board is not None and count == 4, 'Expected the complete four-CPU board fixture')
        return board
    entries = []
    for i in range(count):
        g = bytearray(arm.gicc(i) if board is None else board[44+76*i:44+76*(i+1)])
        struct.pack_into('<I', g, 4, 0 if case == 'aliased-ifnum' else i)
        struct.pack_into('<Q', g, 24, base + 4096*i)
        struct.pack_into('<Q', g, 68, 0 if case == 'aliased-mpidr' else i)
        changes = {'swapped-ifnum': (4, 2), 'uid-alias': (8, 0), 'disabled': (12, 0), 'wrong-park': (16, 0),
                   'mailbox-alias': (24, base), 'mailbox-high': (28, 1), 'mpidr-high': (72, 1),
                   'wrong-cluster': (68, 0x101), 'mpidr-permuted': (68, 2)}
        if i == 1 and case in changes:
            off, value = changes[case]; struct.pack_into('<I', g, off, value)
        if case == 'swapped-ifnum' and i == 2: struct.pack_into('<I', g, 4, 1)
        if case == 'mpidr-permuted' and i == 2: struct.pack_into('<I', g, 68, 1)
        if i == 2 and case in ('wrong-gicc-base', 'gicc-base-high'):
            struct.pack_into('<Q', g, 32, 0x50041000 if case == 'wrong-gicc-base' else 0x150042000)
        if case == 'short-gicc' and i == 3: g = g[:-1]; g[1] = len(g)
        entries.append(g)
    if case == 'missing-gicc': entries.pop()
    if case == 'extra-gicc': entries.append(entries[-1])
    if board is None:  # Keep the frozen field executable's four original control inputs.
        data = bytearray(arm.apic(*entries))
    else:
        dist = bytearray(board[44+4*76:])
        changes = {'wrong-gicd-id': (4, 1), 'wrong-gicd-base': (8, 0x50043000),
                   'gicd-base-high': (12, 1), 'wrong-gicd-vector': (16, 32)}
        if case in changes:
            off, value = changes[case]; struct.pack_into('<I', dist, off, value)
        if case == 'wrong-gicd-version': dist[20] = 3
        if case == 'short-gicd': dist = dist[:-1]; dist[1] = len(dist)
        if case != 'missing-gicd': entries.append(dist)
        if case == 'duplicate-gicd': entries.append(dist)
        data = bytearray(board[:44]) + b''.join(entries)
        struct.pack_into('<I', data, 4, len(data)); data[9] = 0; data[9] = -sum(data) & 255
    if case == 'bad-checksum': data[9] ^= 0x80
    return bytes(data)


def run_case(binary, arm, case, old=False, *, board=None):
    arm.check(old == (board is None), 'Candidate inputs must derive from the held four-CPU table')
    m = arm.Machine(binary); api = m.api
    n = 1 if case == 'cpu0' else 4
    allowed = 5 if case == 'restricted' else (1 << n)-1
    original = 5 if case == 'prior-subset' else allowed
    state = original; calls = []; reads = []; stores = {}; intervals = []
    run_id = {'other-run': OTHER_RUN, 'seed-wrap': (0xfffffffe, 0)}.get(case, RUN_ID)
    samples_per_pin = 2 if old else 66
    first_result = None
    base = DEFAULT_BASE if board is None else struct.unpack_from('<Q', board, 44 + 24)[0]
    first, last = PARKING_MAPS.get(case, (base, base))
    madt = table(arm, case, n, first, board)
    late_madt = madt
    if case == 'late-madt-alias': late_madt = table(arm, 'aliased-mpidr', n, last, board)
    elif case in LATE_GIC: late_madt = table(arm, LATE_GIC[case], n, last, board)
    elif first != last: late_madt = table(arm, case, n, last, board)
    if case in GIC_FAULTS or case in LATE_GIC:
        fault = late_madt if case in LATE_GIC else madt
        arm.check(fault != board and len(fault) == struct.unpack_from('<I', fault, 4)[0] and sum(fault) % 256 == 0,
                  case + ': controller variant must change the board table but preserve length and checksum')
        if case in LATE_GIC:
            arm.check(madt == board, case + ': first snapshot differs from the pinned reference')
    if case in NATIVE_MASK_FAULTS or case in LATE_NATIVE:
        arm.check(madt == late_madt == board, case + ': mask fixture changed the board table')
    records = bytearray()
    for i in range(n):
        b = bytearray(44); struct.pack_into('<II', b, 0, 0, len(b)); struct.pack_into('<H', b, 30, 1)
        mask = 1 << (n-i-1 if case == 'order-reversed' else i)
        if i == 1:
            mask = {'core-mask-alias': 1, 'core-mask-multi': 3, 'core-mask-zero': 0, 'core-mask-foreign': 16}.get(case, mask)
            if case == 'core-smt': b[8] = 1
            if case == 'core-group': struct.pack_into('<H', b, 36, 1)
            if case == 'bad-size': struct.pack_into('<I', b, 4, 0x1000)
        struct.pack_into('<I', b, 32, mask); records.extend(b)
    if case == 'core-missing': records = records[:-44]

    def native(addr):
        info = bytearray(36); struct.pack_into('<H', info, 0, 9 if case == 'wrong-arch' else 5)
        if not old:  # Keep the archived field controls unchanged.
            mask = NATIVE_MASK_FAULTS.get(case, (1 << n) - 1)
            if reads: mask = LATE_NATIVE.get(case, mask)
            struct.pack_into('<I', info, 16, mask)  # SYSTEM_INFO.dwActiveProcessorMask on ARM32
        struct.pack_into('<I', info, 20, 1 if case == 'native-mismatch' else n); m.write(addr, info)
    api('GetNativeSystemInfo', 1, native)
    def version(addr):
        arm.check(m.word(addr) >= 276, 'Bad version struct')
        for off, val in [(4, 10), (8, 0), (12, 15036 if case == 'wrong-build' else 15035)]: m.setword(addr+off, val)
        return -1 if case == 'no-version' else 0
    api('RtlGetVersion', 1, version)
    api('GetActiveProcessorGroupCount', 0, lambda: 2 if case == 'multiple-groups' else 1)
    def active(group):
        arm.check(group == 65535, 'Wrong active-count group')
        return 1 if case == 'coverage-changed' and reads else n
    api('GetActiveProcessorCount', 1, active)
    api('GetCurrentProcess', 0, lambda: 0xffffffff); api('GetCurrentThread', 0, lambda: 0xfffffffe)
    api('GetLastError', 0, lambda: 122)
    def masks(process, pa, sa):
        arm.check(process == 0xffffffff, 'Wrong process'); m.setword(pa, allowed); m.setword(sa, (1 << n)-1)
        return int(case != 'mask-query-error')
    api('GetProcessAffinityMask', 3, masks)
    def cores(rel, ptr, size):
        arm.check(rel == 0, 'Wrong relationship')
        if not ptr: m.setword(size, 4097 if case == 'oversize-cores' else len(records)); return 0
        arm.check(m.word(size) == len(records), 'Bad records capacity'); m.write(ptr, records)
        if case == 'late-core-alias' and reads:
            m.setword(ptr + 44 + 32, 1)
        return 1
    api('GetLogicalProcessorInformationEx', 3, cores)
    def fw(provider, sig, ptr, cap):
        arm.check((provider, sig) == (0x41435049, 0x43495041), 'Wrong table')
        if not old and reads and not ptr:
            # Unicorn 2.1.4 can misexecute a cached Thumb return on the second snapshot.
            # Discard translations only; keep all guest registers, memory, and API state.
            m.u.ctl_flush_tb()
        data = late_madt if reads else madt
        if ptr:
            arm.check(cap == len(data), 'Bad MADT capacity'); m.write(ptr, data)
        return 0 if case == 'no-madt' else 4097 if case == 'oversize-madt' else len(data)
    api('GetSystemFirmwareTable', 4, fw)
    if not old:
        def random_id(handle, buf, count, flags):
            arm.check((handle, count, flags) == (0, 8, 2), 'Wrong run ID request')
            if case == 'no-run-id': return 0xc0000001
            m.write(buf, struct.pack('<II', *run_id))
            return 0
        api('BCryptGenRandom', 4, random_id)
    if old:
        api('GetProcessHeap', 0, lambda: 0xabc); api('HeapAlloc', 3, lambda heap, flags, size: m.alloc(size))
        api('HeapFree', 3, lambda heap, flags, ptr: 1)
    def affinity(thread, bit):
        nonlocal state
        arm.check(thread == 0xfffffffe and bit and not bit & ~allowed, 'Touched foreign/disallowed CPU')
        prev = state; calls.append(bit)
        if case == 'pin-fails' and len(calls) == 5 or case == 'restore-fails' and len(calls) == 6: return 0
        state = bit
        return 3 if case == 'restore-unexpected' and len(calls) == 6 else prev
    api('SetThreadAffinityMask', 2, affinity)
    def write_hook(uc, access, addr, size, value, user):
        if len(reads) % samples_per_pin and size == 4:
            stores.setdefault(addr, []).append((len(reads) % samples_per_pin, value & 0xffffffff))
    if not old:
        m.u.hook_add(UC_HOOK_MEM_WRITE, write_hook, begin=arm.STACK, end=arm.STACK+8*arm.PAGE-1)
    def number(ptr):
        nonlocal first_result
        arm.check(state and state & (state-1) == 0, 'Number sampled without one-bit pin')
        i = state.bit_length()-1
        position = len(reads) % samples_per_pin
        at_end = position == samples_per_pin - 1
        in_work = 0 < position < samples_per_pin - 1
        if position == 0:
            stores.clear()
        if at_end and not old:
            seed = ((run_id[0] ^ run_id[1]) + i + 1) & 0xffffffff
            expected = work_values(seed)
            # Seed follows the initial sample; each update follows its own in-work sample.
            observed_sequence = list(enumerate(expected, start=1))
            slot, = [addr for addr, writes in stores.items() if writes == observed_sequence]
            intervals.append(i)
            if i == 0: first_result = m.word(slot)
            if case == 'bad-work' and i == 2: m.setword(slot, expected[-1] ^ 1)
            if case == 'cpu0-result' and i > 0: m.setword(slot, first_result)
        reads.append(i)
        if case == 'number-unwritten' and i == 0 or case == 'step-unwritten' and i == 2 and position == 33: return
        group = int(i == 2 and (case == 'wrong-number-group' or case == 'wrong-step-group' and position == 33))
        cpu = i
        if case == 'all-os-cpu0' or (case == 'migrated' and i == 2 and at_end): cpu = 0
        if case == 'work-on-cpu0' and in_work or case == 'one-step-on-cpu0' and i == 3 and position == 32: cpu = 0
        m.write(ptr, struct.pack('<HBB', group, cpu, 0))
    api('GetCurrentProcessorNumberEx', 1, number)
    if case == 'short-report': api('WriteFile', 5, lambda out, buf, size, actual, async_: m.setword(actual, size-1) or 1)
    if old:
        # Use the actual field CLI (including its own version/architecture guard and result writer).
        def wide(s):
            raw = (s + '\0').encode('utf-16-le'); return m.alloc(len(raw), raw)
        cmd = wide('MochaCompute.exe cores')
        argv = m.alloc(12, struct.pack('<III', wide('MochaCompute.exe'), wide('cores'), 0))
        api('GetCommandLineW', 0, lambda: cmd)
        def split(p, argc):
            arm.check(p == cmd, 'Unexpected command line'); m.setword(argc, 2); return argv
        api('CommandLineToArgvW', 2, split)
        api('lstrcmpW', 2, lambda a, b: int(m.string(a, True) != m.string(b, True)))
        api('LocalFree', 1, lambda p: arm.check(p == argv, 'Wrong argv free') or 0)
    class Exit(Exception): pass
    def exit_process(code): raise Exit(code)
    api('ExitProcess', 1, exit_process)
    try: m.call('mainCRTStartup')
    except Exit as exited: rc, = exited.args
    else: raise AssertionError('Process entry did not exit')
    return rc, m.lines, calls, state, intervals, original


def report_bytes(rows):
    return ('\r\n'.join(rows) + '\r\n').encode('ascii')


def check_cli(parser, arm, workdir, good, other, legacy):
    path = workdir / 'CORES.TXT'
    samples = [i for i, row in enumerate(good) if row.startswith('sample=')]
    first, second, _, _ = samples
    mixed = good.copy()
    mixed[second] = other[second]
    wrong_result = good.copy()
    def checksum_token(row):
        return next(word for word in row.split() if word.startswith('checksum='))
    wrong_result[second] = good[second].replace(checksum_token(good[second]), checksum_token(good[first]))
    short_work = good.copy()
    short_work[second] = good[second].replace('on_target_steps=64', 'on_target_steps=63')
    wrong_restore = good.copy()
    wrong_restore[second] = good[second].replace('restore_replaced=0x00000002', 'restore_replaced=0x00000001')
    missing = good[:second] + good[second+1:]
    aggregate = [row for index, row in enumerate(good) if index not in samples]
    pins_only = good.copy()
    for index in samples:
        pins_only[index] = ' '.join(word for word in good[index].split() if word.startswith(('sample=', 'run=', 'restore_')))
    name_only = ['probe=MochaCompute/2 build=15035 arch=5 mode=inventory',
                 'cpu.windows_name=NVIDIA Tegra K1 (ARM Cortex-A15)', 'inventory.cpu=0 display=0']
    trailer = ['', '[triad] native_exit=0']
    wrong_build = [good[0].replace('build=15035', 'build=15036'), *good[1:]]
    wrong_arch = [good[0].replace('arch=5', 'arch=9'), *good[1:]]
    changed_park = good.copy()
    changed_block = good.copy()
    final_giccs = [i for i, row in enumerate(good) if i > samples[-1] and row.startswith('gicc[')]
    arm.check(len(final_giccs) == 4, 'Expected four final GICC records')
    changed_park[final_giccs[1]] = good[final_giccs[1]].replace('park=1', 'park=0')
    for index in final_giccs:
        prefix, address = good[index].rsplit(' mailbox=', 1)
        changed_block[index] = f'{prefix} mailbox=0x{int(address, 16) + 4096:016x}'
    controls = (
        ('wrong_build', wrong_build, 0, 2, parser.INVALID), ('wrong_arch', wrong_arch, 0, 2, parser.INVALID),
        ('changed_parking_protocol', changed_park, 0, 2, parser.INVALID),
        ('shifted_final_parking_block', changed_block, 0, 2, parser.INVALID),
        ('standalone', good, 0, 0, parser.WORK), ('framed', good + trailer, None, 0, parser.WORK),
        ('missing_exit', good, None, 2, parser.INCOMPLETE), ('exit_failed', good, 4, 2, parser.INVALID),
        ('disagreeing_exit', good + trailer, 4, 2, parser.INVALID), ('mixed_runs', mixed, 0, 2, parser.INVALID),
        ('same_cpu0_result', wrong_result, 0, 2, parser.INVALID), ('missing_cpu1', missing, 0, 2, parser.INVALID),
        ('short_work', short_work, 0, 2, parser.INVALID), ('wrong_restore', wrong_restore, 0, 2, parser.INVALID),
        ('aggregate_only', aggregate, 0, 2, parser.INVALID), ('pins_only', pins_only, 0, 2, parser.INVALID),
        ('inventory_only', name_only, 0, 2, parser.INVALID),
        ('trailing_run', good + other, 0, 2, parser.INVALID), ('repeated_run', good + good, 0, 2, parser.INVALID),
        ('frozen_four', legacy, None, 1, parser.FOUR))
    results = {}
    for name, rows, observed_exit, expected_exit, status in controls:
        path.write_bytes(report_bytes(rows))
        command = [sys.executable, '-B', parser.__file__, str(path)]
        if observed_exit is not None: command += ['--native-exit', str(observed_exit)]
        completed = subprocess.run(command, capture_output=True, text=True)
        data = json.loads(completed.stdout)
        arm.check(completed.returncode == expected_exit and data['status'] == status, f'{name}: {data}')
        arm.check(('per_cpu_work' in data) == (expected_exit == 0), f'{name}: unexpected workload evidence')
        results[name] = completed.returncode
    return results


def exercise(old, packed, candidate, arm, parser, board, workdir):
    cases = {
        0: 'valid order-reversed prior-subset held-board other-run seed-wrap',
        2: 'cpu0 multiple-groups restricted native-mismatch mask-query-error',
        3: 'wrong-arch wrong-build no-version',
        4: ('core-mask-alias core-mask-multi core-mask-zero core-mask-foreign core-smt core-group bad-size core-missing '
            'oversize-cores aliased-mpidr aliased-ifnum swapped-ifnum uid-alias disabled wrong-park mailbox-alias '
            'mailbox-high mpidr-high wrong-cluster mpidr-permuted short-gicc missing-gicc extra-gicc bad-checksum '
            'no-madt oversize-madt pin-fails restore-fails restore-unexpected wrong-number-group migrated all-os-cpu0 '
            'number-unwritten bad-work coverage-changed late-core-alias late-madt-alias short-report '
            'no-run-id cpu0-result work-on-cpu0 one-step-on-cpu0 step-unwritten wrong-step-group')}
    cases[2] += ' ' + ' '.join(NATIVE_MASK_FAULTS)
    cases[4] += ' ' + ' '.join((*GIC_FAULTS, *LATE_GIC, *LATE_NATIVE))
    for name, (first, last) in PARKING_MAPS.items():
        cases[0 if first == last else 4] += ' ' + name
    maps, native_masks = {}, {}
    complete = {}
    work_faults = {'cpu0-result': (1, 64), 'work-on-cpu0': (1, 0), 'one-step-on-cpu0': (3, 63),
                   'step-unwritten': (2, 63), 'wrong-step-group': (2, 63)}
    failed_work = {}
    total = accepted = 0
    for want, labels in cases.items():
        for case in labels.split():
            rc, rows, calls, state, work, original = run_case(candidate, arm, case, board=board)
            arm.check(rc == want and (RESULT in rows) == (want == 0), f'{case}: rc={rc} {rows}')
            evidence = parser.parse_cores(report_bytes(rows), native_exit=rc)
            arm.check((evidence['status'] == parser.WORK) == (want == 0), f'{case}: {evidence}')
            if want == 0:
                arm.check([s['cpu'] for s in evidence['per_cpu_work']] == [0, 1, 2, 3], 'Missing results')
                arm.check(len({s['checksum'] for s in evidence['per_cpu_work']}) == 4, 'Aliased results')
                if case in ('held-board', 'other-run'): complete[case] = rows
            full_calls = [value for bit in (1, 2, 4, 8) for value in (bit, original)]
            if case in work_faults:
                cpu, steps = work_faults[case]
                arm.check(work == list(range(cpu+1)) and calls == full_calls[:2*(cpu+1)] and state == original,
                          case + ': did not restore immediately after the faulty workload')
                arm.check(rows[-1] == 'refused=affinity_workload_or_io' and
                          rows[-2].startswith(f'sample={cpu} ') and f' on_target_steps={steps} ' in rows[-2],
                          case + ': wrong per-target work evidence')
                failed_work[case] = dict(exit=rc, last_sample=rows[-2])
            if case == 'no-run-id':
                arm.check(not calls and not work and 'work_error=run_id' in rows, 'Missing run ID fell through')
            if want == 0 or case in PARKING_MAPS:
                arm.check(calls == full_calls and
                          state == original and work == [0, 1, 2, 3], case + ': incomplete work/affinity lifecycle')
            elif case in NATIVE_MASK_FAULTS:
                arm.check(not calls and not work and state == original and rows[-1] == 'refused=not_four_visible',
                          case + ': initial mask must refuse before pinning')
            elif case in LATE_NATIVE:
                arm.check(calls == full_calls and work == [0, 1, 2, 3] and state == original and
                          rows[-1] == 'refused=coverage_changed_or_io', case + ': final mask gate')
            elif case in GIC_FAULTS:
                arm.check(not calls and not work and state == original and rows[-1] == 'refused=gicc_declarations',
                          case + ': controller fault must refuse before pinning')
            elif case.startswith('late-'):
                arm.check(calls == full_calls and work == [0, 1, 2, 3] and state == original and
                          rows[-1] == 'refused=topology_after_workload', case + ': final topology gate')
            elif calls:
                arm.check(want == 4 and (case == 'restore-fails' or state == original), case + ': lost thread mask')
            elif case.startswith('aliased-'):
                arm.check(rows[-1] == 'refused=gicc_declarations' and not work, 'Alias failed for wrong reason')
            if case == 'held-board' or case in NATIVE_MASK_FAULTS or case in LATE_NATIVE:
                expected = ([NATIVE_MASK_FAULTS[case]] if case in NATIVE_MASK_FAULTS else [15, LATE_NATIVE.get(case, 15)])
                coverage = [r for r in rows if r.startswith('windows.native=')]
                arm.check(coverage == [f'windows.native=4 native_mask=0x{mask:08x} active=4 groups=1 '
                                       'process=0x0000000f system=0x0000000f' for mask in expected],
                          case + ': wrong reported masks or unchanged controls')
                native_masks[case] = dict(coverage=coverage, exit=rc, workload_cpus=work)
            if case == 'held-board':
                arm.check(rows.count('gicd id=0 version=2 base=0x0000000050041000 vector_base=0') == 2 and
                          sum(' gicc_base=0x0000000050042000 ' in r for r in rows) == 8,
                          'Missing one of the two complete board controller observations')
            if case in PARKING_MAPS:
                first, last = PARKING_MAPS[case]
                seen = [int(row.split(' mailbox=')[1], 16) for row in rows if row.startswith('gicc[')]
                arm.check(seen == [base + 4096*i for base in (first, last) for i in range(4)],
                          case + ': did not consume both complete maps')
                arm.check(rows[-1] == (RESULT if first == last else 'refused=parking_map_changed'),
                          case + ': wrong final result')
                maps[case] = dict(before=hex(first), after=hex(last), exit=rc)
            total += 1
            accepted += rc == 0
    readers = {}
    for binary in (old, packed):
        results = {}
        for case in ('valid', 'aliased-mpidr', 'aliased-ifnum', 'cpu0', 'all-os-cpu0', 'migrated',
                     'number-unwritten', 'restore-unexpected'):
            rc, rows, _, _, _, _ = run_case(binary, arm, case, old=True)
            # Only the triad trailer is modeled. The PE supplied every other row and the exit.
            framed = [*rows, '', f'[triad] native_exit={rc}']
            if case == 'valid':
                control = framed
            if case in ('aliased-mpidr', 'aliased-ifnum', 'number-unwritten', 'restore-unexpected'):
                arm.check(framed == control, case + ': expected to reproduce indistinguishable frozen output')
            refused = case in ('all-os-cpu0', 'migrated')
            status = parser.parse_cores(report_bytes(framed))['status']
            expected = parser.INVALID if refused else parser.ONE if case == 'cpu0' else parser.FOUR
            arm.check(status == expected and rc == (4 if refused else 0), f'{case}: {status} exit={rc}')
            results[case] = status
        readers[binary.sha] = results
    cli = check_cli(parser, arm, workdir, complete['held-board'], complete['other-run'], control)
    verified = parser.parse_cores(report_bytes(complete['held-board']), native_exit=0)
    return {'candidate_cases': total, 'candidate_accepted': accepted, 'candidate_refused': total - accepted,
            'controller_faults_before': list(GIC_FAULTS), 'controller_faults_after': list(LATE_GIC),
            'old_controls': readers[old.sha], 'packed_controls': readers[packed.sha], 'cli_exits': cli,
            'positive_per_cpu_work': verified['per_cpu_work'], 'failed_work': failed_work,
            'parking_maps': maps, 'native_mask_cases': native_masks,
            'work_check': 'Per pin: linked-PE seed store after the initial sample, 64 updates each after its corresponding Windows number sample, then the final sample'}

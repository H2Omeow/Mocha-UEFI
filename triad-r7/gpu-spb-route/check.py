#!/usr/bin/python3
"""Reproduce the route/sampler receipts in private scratch; never load a driver."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
import build
import field

HERE = Path(__file__).resolve().parent
TRI = HERE.parent
RAIL = TRI/'gpu-smps45-state'
ARCHIVE_SHA = '133642107499f4af5c27c9a8d57a5232e312019f536fa1116db0beadb2e7b7fa'
COUNTERS = {
    'route': dict(controller_cases=11, client_cases=38, open_attempts=27, opens=23, closes=23,
                  pin_attempts=19, leases=10, unpins=10, uses=8, references=23, dereferences=23),
    'sample': dict(cases=79, observed=2, route_rejected=11, outer_pins=67, outer_grants=64,
                   outer_unpins=64, open_attempts=24, opens=21, closes=21, inner_pins=19,
                   leases=15, unpins=15, reads=58, read_faults=6),
    'session': dict(attach_cases=4, dual_exit_races=3, forced_wait_timeouts=3, old_close_during_new_read=1,
                    connect_across_epoch=1, read_faults=6, opens=15, closes=15,
                    references=29, dereferences=29, disconnects=18, reads=57, drops=6),
}


def wire_input():
    path = build.REF['ALLOCATION']/'receipt.json'
    build.need(build.digest(path) == build.REF['RECEIPT'], 'unexpected allocation receipt')
    item = json.loads(path.read_bytes())['declarations']['pmic']['i2c']
    wire = bytes.fromhex(item['descriptor_hex'])
    build.need(len(wire) == 28 and (item['address_bits'], item['slave_address'], item['speed_hz']) ==
               (7, 0x58, 400000), 'invalid candidate connection fixture')
    return wire


def host(work, wire):
    targets = {'route': [HERE/'host_fixture.c', HERE/'controller.c', HERE/'client.c'],
               'sample': [HERE/'sample_fixture.c', HERE/'sample_route.c', HERE/'client.c', RAIL/'state.c'],
               'session': [HERE/n for n in ('session_fixture.c', 'connected.c', 'endpoints.c', 'session.c',
                                             'session_sample.c', 'controller.c', 'client.c', 'sample_route.c')] +
                          [build.RUNDOWN/'rundown.c', RAIL/'state.c']}
    rows = {}
    for name, sources in targets.items():
        macro = ['-DMOCHA_TEST_CRS_BYTES='+','.join(map(str, wire))] if name in ('sample', 'session') else []
        if name == 'session':
            macro.append('-pthread')
        for mode, flags in [('strict', ['-O2']), ('sanitized', ['-O1', '-fsanitize=address,undefined',
                             '-fno-sanitize-recover=all', '-fno-omit-frame-pointer', '-no-pie'])]:
            exe = work/(name+'-'+mode)
            subprocess.run(['/usr/bin/cc', '-std=c11', '-Wall', '-Wextra', '-Werror', *flags,
                            '-I', HERE/'host-fixture', *macro, *sources, '-o', exe],
                           cwd=work, check=True, timeout=60)
            env = dict(os.environ, LC_ALL='C', ASAN_OPTIONS='detect_leaks=1:halt_on_error=1',
                       UBSAN_OPTIONS='halt_on_error=1')
            runs = [subprocess.check_output([exe], cwd=work, env=env, timeout=30) for _ in range(2)]
            row = json.loads(runs[0])
            build.need(runs[0] == runs[1] and row == COUNTERS[name], 'unexpected '+name+' '+mode+' replay: '+repr(row))
            rows[name] = row
    return {'build_modes': ['strict', 'address+undefined'], 'runs_per_executable': 2,
            'candidate_descriptor_from_allocation_receipt': wire.hex(), **rows}


def study(work):
    archive = HERE/'receipt-v1.json'
    build.need(build.digest(archive) == ARCHIVE_SHA, 'changed original route receipt')
    replay = host(work, wire_input())
    left, right = work/'first', work/'second'
    a, b = build.build(left), build.build(right)
    build.need(a == b and all((left/n).read_bytes() == (right/n).read_bytes() for n in a['sha256']),
               'independent ARMNT builds differ')
    # Zeroing may be inlined during the link; independently check its target
    # availability as well as each domain's actual kernel import list.
    zeroing = build.KERNEL['check_target']({'ntoskrnl.exe': ['memset']}, None)
    media = field.measure(work)
    local = ('check.py','build.py','field.py','abi_fixture.c','route.h','client.c','controller.c',
             'sample_route.h','sample_route.c','sample_fixture.c','host_fixture.c',
             'session.h','session.c','session_sample.c','connected.c','endpoints.c','session_fixture.c',
             'host-fixture/ntddk.h','host-fixture/wdf.h','host-fixture/spbcx.h')
    deps = ('gpu-pmic-connection/open.c','gpu-pmic-connection/open.h','gpu-pmic-connection/sample.h',
            'gpu-smps45-state/spb_read.c','gpu-smps45-state/spb_read.h','gpu-smps45-state/state.c',
            'gpu-smps45-state/state.h','gpu-start-resources/check.py','gpu-i2c5-pnp/build.py',
            'gpu-i2c5-allocation/receipt.json','gpu-pmic-rundown/rundown.h','gpu-pmic-rundown/rundown.c')
    sources = [HERE/n for n in local] + [TRI/n for n in deps]
    return {'schema': 'mocha-spb-route/2', 'previous_receipt_sha256': ARCHIVE_SHA,
            'host': replay, 'armnt_builds': 2, 'build': a,
            'kernel_zero_helper': zeroing, 'frozen_provider': media,
            'sources_sha256': {p.relative_to(TRI).as_posix(): build.digest(p) for p in sources},
            'limits': {'hardware_binding_observed': False, 'same_file_on_windows_observed': False,
                       'pnp_d0_holds_acquired': False, 'firmware_dfll_handoff': False,
                       'hardware_transfer': False, 'rail_measured': False, 'hardware_rendering': False,
                       'windows_pnp_power_scheduling_observed': False,
                       'board_owner_must_hold_both_device_lifetimes_and_serialize_lifecycle': True,
                       'session_attach_power_and_register_values_are_fixtures': True}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--verify', action='store_true', help='require exact agreement with the saved receipt')
    mode.add_argument('--record', action='store_true', help='create the receipt only if absent')
    mode.add_argument('--out', type=Path, help='create a new report without replacing an existing file')
    args = parser.parse_args()
    with TemporaryDirectory(prefix='mocha-spb-route-') as tmp:
        report = study(Path(tmp))
    raw = (json.dumps(report, sort_keys=True, indent=2)+'\n').encode('ascii')
    receipt = HERE/'receipt.json'
    if args.verify:
        build.need(receipt.read_bytes() == raw, 'retained route evidence differs')
        print('PASS: 49 route and 79 sampler cases, session interleavings, independent ARMNT links, frozen ARM 15035 SPB callbacks')
    elif args.record or args.out:
        target = args.out if args.out else receipt
        with target.open('xb') as out:
            out.write(raw)
        print('Created route receipt: '+hashlib.sha256(raw).hexdigest())
    else:
        sys.stdout.buffer.write(raw)


if __name__ == '__main__':
    main()

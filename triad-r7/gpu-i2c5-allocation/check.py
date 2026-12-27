#!/usr/bin/python3
"""Rebuild both allocation callbacks, evaluate test AML, and replay ARM32 in scratch."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def study(work):
    import build
    import replay
    import wire

    a, b = work/'one', work/'two'
    first, second = build.build(a), build.build(b)
    if first != second or any((a/n).read_bytes() != (b/n).read_bytes() for n in first['sha256']):
        raise ValueError('independent ARMNT collector builds differ')
    board_work = work/'board'
    board_work.mkdir()
    declarations = wire.measure(board_work)
    results = replay.measure(a/'allocation.dll')
    if not isinstance(results, dict) or not results:
        raise ValueError('empty ARMNT replay evidence')
    return {'schema': 'mocha-i2c5-allocation/1',
            'armnt_builds': 2, 'build': first, 'declarations': declarations, 'replay': results,
            'sources_sha256': {n: sha256((HERE/n).read_bytes()).hexdigest() for n in (
                'allocation.h', 'allocation.c', 'framework_fixture.c', 'wire.asl', 'wire.py',
                'replay.py', 'build.py', 'check.py')},
            'limits': {'test_ssdt_installed': False, 'windows_driver_loaded': False,
                       'windows_pnp_allocation_observed': False, 'firmware_dfll_handoff_observed': False,
                       'devices_joined_or_pinned': False, 'mmio_or_i2c_access': False,
                       'hardware_rendering_observed': False}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true', help='require the retained record to match')
    args = parser.parse_args()
    with TemporaryDirectory(prefix='mocha-i2c5-allocation-') as temp:
        report = study(Path(temp))
    raw = (json.dumps(report, sort_keys=True, indent=2, ensure_ascii=True)+'\n').encode('ascii')
    if args.verify:
        if (HERE/'receipt.json').read_bytes() != raw:
            raise ValueError('retained allocation evidence differs')
        print('PASS: field and test declarations, two ARMNT builds, host and child allocation replay')
    else:
        sys.stdout.buffer.write(raw)


if __name__ == '__main__':
    main()

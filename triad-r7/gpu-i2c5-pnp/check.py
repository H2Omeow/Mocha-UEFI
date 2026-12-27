#!/usr/bin/python3
"""Verify I2C5/TPS65913 per-device resource lifetimes without installing a driver."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
SOURCES = ('lifecycle.h', 'lifecycle.c', 'abi_fixture.c', 'build.py', 'replay.py', 'check.py')


def study(work):
    import build
    import replay

    a, b = work/'first', work/'second'
    a.mkdir()
    b.mkdir()
    first, second = build.build(a), build.build(b)
    if (first != second or 'pnp.dll' not in first['sha256'] or any(
            (a/n).read_bytes() != (b/n).read_bytes() for n in first['sha256'])):
        raise ValueError('independent ARMNT lifecycle builds differ')
    observations = replay.measure(a/'pnp.dll')
    if not isinstance(observations, dict) or not observations:
        raise ValueError('missing lifecycle callback observations')
    return {'schema': 'mocha-i2c5-pnp/1', 'armnt_builds': 2, 'build': first,
            'replay': observations, 'sources_sha256': {
                n: hashlib.sha256((HERE/n).read_bytes()).hexdigest() for n in SOURCES},
            'limits': {'windows_driver_loaded': False, 'windows_pnp_delivery_observed': False,
                       'hardware_d0_verified': False, 'resource_reference_transferred': False,
                       'firmware_dfll_handoff': False, 'pmic_or_mmio_access': False,
                       'on_device_rendering': False}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--verify', action='store_true', help='require an exact match with the retained report')
    mode.add_argument('--record', action='store_true', help='create the report only if none exists')
    args = parser.parse_args()
    with TemporaryDirectory(prefix='mocha-i2c5-pnp-') as tmp:
        report = study(Path(tmp))
    raw = (json.dumps(report, sort_keys=True, indent=2, ensure_ascii=True)+'\n').encode('ascii')
    receipt = HERE/'receipt.json'
    if args.verify:
        if receipt.read_bytes() != raw:
            raise ValueError('retained power-cycle report differs')
        print('PASS: matching ARMNT builds and recorded per-device PnP/D0 replay')
    elif args.record:
        with receipt.open('xb') as stream:
            stream.write(raw)
        print('Created lifecycle verification report')
    else:
        sys.stdout.buffer.write(raw)


if __name__ == '__main__':
    main()

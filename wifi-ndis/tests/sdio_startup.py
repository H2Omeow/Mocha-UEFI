#!/usr/bin/env python3
"""Compare ARMNT F1 startup on identical synthetic SDIO cores; never open a device."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
sys.dont_write_bytecode = True
from armnt import Miniport, model
from wdk_abi import OUT, PACKAGE, load


def observe(abi, linked, rev, legacy):
    m = Miniport(abi, linked=linked)
    m.card.reg.update(model.Card(rev).reg)
    sleep, wm, dev, mes = 0x1001f, 0x10008, 0x10009, 0x1001d
    m.card.f1.update({sleep: 0xa0, wm: 0x31, dev: 0x42, mes: 0x27})
    m.initialize()
    assert m.card.enabled == {1, 2} and m.card.commands
    expected = [('enable', 1, 1), ('enable', 2, 0)]
    if legacy:
        expected += [('enable', 2, 1), ('write', wm, 64), ('read', dev, 0x42), ('write', dev, 0x52), ('write', mes, 0xc0)]
    else:
        if rev >= 12:
            expected += [('read', sleep, 0xa0), ('write', sleep, 0xa1)]
        if rev >= 15:
            expected += [('write', wm, 96), ('read', dev, 0x42), ('write', dev, 0x52), ('write', mes, 0xd0)]
        expected.append(('enable', 2, 1))
        if rev < 15:
            expected.append(('write', wm, 8))
    assert m.card.startup == expected, (rev, m.digest, m.card.startup, expected)
    return dict(sys_sha256=m.digest, map_sha256=m.map_digest, backend_sha256=m.backend_digest,
                synthetic_sdio_core_revision=rev, register_trace=m.card.startup)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--r2b', type=Path, help='optional original *linked*, unsigned SYS, MAP and receipt directory (read-only)')
    args = parser.parse_args()
    if not __debug__:
        parser.error('Python assertions must be enabled')
    abi = load()
    result = dict(boundary='real ARMNT F1 instructions, simulated kernel, SDIO and firmware responses; F2 enable callback modeled',
                  hardware_tested=False, rf_tested=False, windows_executed=False,
                  runner_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in
                                 [Path(__file__), Path(__file__).with_name('armnt.py'), Path(model.__file__)]},
                  candidate=[observe(abi, PACKAGE, r, False) for r in (11, 14, 15)])
    if args.r2b:
        r2b = json.loads((args.r2b / 'build.json').read_text())
        assert (r2b['inf_driver_ver'], r2b['sha256']) == ('03/01/2017,0.2.0.1', 'ca4aa5e3e576df26adad82e0b4c5159b6c5aefc74e6925719119156d42194033')
        result['r2b'] = [observe(abi, args.r2b, r, True) for r in (11, 14, 15)]
    result['result'] = 'pass'
    (OUT / 'sdio-startup-armnt.json').write_text(json.dumps(result, indent=2) + '\n')
    print('PASS: candidate register sequences on 3 synthetic cores' + ('; R2b discrepancy reproduced on all 3' if args.r2b else ''))


if __name__ == '__main__':
    main()

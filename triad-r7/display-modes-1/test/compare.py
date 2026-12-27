#!/usr/bin/python3 -B
"""The same questions to Microsoft's BasicDisplay.sys of build 15035 and to this driver, in the order in which Windows starts a
display driver, and the same pictures: in the panel's own size both have to leave the same bytes in the frame buffer. What else is
different has to be in DIFFERENT.

compare.py BASICDISPLAY.SYS MOCHADISP.SYS"""
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from multiprocessing import get_context
from pathlib import Path
import random
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from dxgk import PATH, ROTATIONS, Dxgk, L, V, VidPn, get       # noqa: E402
from panel import H, W, Hardware                                # noqa: E402
from scenes import new_card                                     # noqa: E402
from stock import Stock, StockDxgk                              # noqa: E402
from world import Machine, Wrong                                # noqa: E402

DIFFERENT = {
    'capabilities': 'Microsoft\'s draws a pointer of its own; here Windows draws it into the picture',
    'sizes of the desktop': 'more than one: the purpose of this driver',
    'scaling': 'this driver can enlarge',
}


def answers(which, path):
    machine, dxgk, service = {'stock': (Stock, StockDxgk, 'BasicDisplay'), 'ours': (Machine, Dxgk, 'mochadisp')}[which]
    hw = Hardware()
    m = machine(path, new_card(), hw)
    d = dxgk(m)
    a = {'DriverEntry': d.load(service=service)}
    a['AddDevice'] = d.add()
    guid = bytes(range(16))
    a['private interface'] = [d.interface(guid)[0], d.interface(size=0x1b)[0], d.interface(version=0)[0], d.interface(size=0x40)[0]]
    d.meet()
    a['StartDevice'] = [d.start(), d.sources, d.children]
    a['child'] = [str(x) for x in d.children_say()]             # dxgkrnl asks for the list now, and not again (a5430, a3448)
    d.take()
    a['child, afterwards'] = d.children_say()[1:]
    a['told'] = list(d.told)
    a['descriptor'] = d.descriptor()
    status, caps = d.adapter_info(V['DXGKQAITYPE_DRIVERCAPS'], L['DXGK_DRIVERCAPS'][''])
    a['capabilities'] = [status, {i: get(caps, i) for i in range(0, len(caps), 4) if get(caps, i)}]
    kind = V['DXGKQAITYPE_DISPLAY_DRIVERCAPS_EXTENSION']
    a['more capabilities'] = [str(d.adapter_info(kind, n)) for n in (4, 3, 8)]
    a['too little room'] = [d.adapter_info(V['DXGKQAITYPE_DRIVERCAPS'], n)[0] for n in (4, 0x100, 0x238, 0x23c)]
    a['other questions'] = [d.adapter_info(n, 64)[0] for n in range(40) if n not in (V['DXGKQAITYPE_DRIVERCAPS'], kind)]
    n = VidPn()
    a['network'] = [d.supported(None), d.supported(n), d.enumerate(n), d.supported(VidPn(()))]
    a['sizes of the desktop'], a['sizes of the panel'] = n.lists()
    a['first size of the desktop'] = n.sets['source', 0].modes[0][4:].hex()
    a['the panel\'s own'] = n.sets['target', 0].modes[0][4:].hex()
    a['scaling'] = get(n.paths[0], PATH['ContentTransformation.ScalingSupport'])
    a['rotation'] = get(n.paths[0], PATH['ContentTransformation.RotationSupport'])
    status, s = d.monitor_modes()
    a['monitor'] = [status, [x[4:].hex() for x in s.modes]]
    a['recommendation'] = d.recommend()
    rng = random.Random(4)
    for rotation in ROTATIONS:
        a[rotation] = [d.choose((W, H), rotation)]
        w, h = (H, W) if rotation in ('ROTATE90', 'ROTATE270') else (W, H)
        a[rotation].append(d.hardware_can())
        for dirty in ([(0, 0, w, h)], [(5, 9, 700, 1000), (w - 33, h - 7, w, h)]):
            at = d.picture(rng.randbytes(w * h * 4))
            d.present(at, w * 4, dirty)
            m.unblock(at)
            a[rotation].append(hashlib.sha256(hw.picture()).hexdigest()[:16])
    a['given back'] = [str(d.let_go()), d.told[1:]]
    d.take(0, 0)
    a['taken again'] = [d.children_say()[1:], d.told[2:], len(m.sleep_blocks)]
    d.let_go()                                                  # Microsoft's does not allow sleep again if it is stopped before
    a['stop'] = [d.stop(), d.ddi('RemoveDevice', d.context), len(m.sleep_blocks)]
    d.unload()
    return a


def compare(a, b):
    different = [k for k in a if a[k] != b[k]]
    if different != list(DIFFERENT):
        raise Wrong('\n'.join(f'{k}: {a[k]}\n{" " * len(k)}  {b[k]}' for k in a if (a[k] != b[k]) != (k in DIFFERENT)))
    return dict(same=len(a) - len(different), different={k: [a[k], b[k]] for k in different})


if __name__ == '__main__':
    try:
        with ProcessPoolExecutor(2, get_context('fork')) as pool:
            print(json.dumps(compare(*pool.map(answers, ('stock', 'ours'), sys.argv[1:3])), indent=1))
    except Wrong as e:
        raise SystemExit(f'FAIL: {e}')

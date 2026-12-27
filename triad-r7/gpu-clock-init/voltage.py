#!/usr/bin/python3 -B
"""Which rail voltage the stock kernel asks for at the GPU clock of step 4.

Host only. Recomputes, with the integer arithmetic of set_gpu_dvfs_data() in
tegra12_dvfs.c, the voltage for GPU 252 MHz (gpc2clk 504 MHz) over a range of
chip speedo values and the thermal trip points of the stock table. The speedo
of this tablet's chip is not known, hence the range.

The rows below are copies. If a kernel tree is present the script also checks
that each row still occurs in it, word for word. No device is touched.
"""
import hashlib
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
TREES = [Path('/var/tmp/kernel-mocha-src'), ROOT / '.deps/mocha-touch-kernel-temp']
REL = 'arch/arm/mach-tegra/tegra12_dvfs.c'

# speedo_id -1 (every SKU without its own entry): c0, c1, c2, c3, c4, c5
F252 = (1220458, -28654, 247, 179, -10376, 298)
VMIN = (1180000, -18900, 0, 0, -6110, 0)
TRIPS = (-10, 10, 30, 50, 70)      # vts_trips_table
COLD_FLOOR_MV = 900                # therm_floors_table, below 15 C
MAX_MV = 1200                      # max_mv of the same entry: 1200 in one tree, 1260 in the other; the lower one
S_SCALE, T_SCALE, V_SCALE, STEP_UV = 100, 10, 1000, 10000
SUPPLY_MV = 1100                   # SMPS45 selector 0x42, nominal, not measured


def closest(x, d):
    """Kernel DIV_ROUND_CLOSEST for signed x, positive d (C division truncates)."""
    return (x + d // 2) // d if x > 0 else -((-x + d // 2) // d)


def cvb(speedo, c):
    return closest((closest(c[2] * speedo, S_SCALE) + c[1]) * speedo, S_SCALE) + c[0]


def cvb_t(speedo, t, c):
    mv = closest(c[3] * speedo, S_SCALE) + c[4] + closest(c[5] * t, T_SCALE)
    return closest(mv * t, T_SCALE)


def round_up_mv(value):
    return math.ceil(max(value * 1000, 0) / (STEP_UV * V_SCALE)) * STEP_UV // 1000


def need(speedo):
    volts = lambda c: max(round_up_mv(cvb(speedo, c) + cvb_t(speedo, t, c)) for t in TRIPS)
    f, v = volts(F252), volts(VMIN)
    return dict(speedo=speedo, at_252_mhz=f, vmin=v, with_cold_floor=max(f, v, COLD_FLOOR_MV))


def check_trees():
    seen = []
    flat = lambda s: re.sub(r'\s+', '', s)
    rows = ['{252000,{},{%s},},' % ','.join(map(str, F252)), '.cvb_vmin={0,{},{%s},},' % ','.join(map(str, VMIN)),
            '.vmin_trips_table={15,},.therm_floors_table={%d,},' % COLD_FLOOR_MV,
            '.vts_trips_table={%s,},' % ','.join(map(str, TRIPS))]
    for tree in TREES:
        path = tree / REL
        if not path.is_file():
            continue
        data = path.read_bytes()
        table = flat(data.decode(errors='replace'))
        table = table[table.index('gpu_cvb_dvfs_table[]='):]
        entry = table[table.index('.speedo_id=-1,'):table.index('};')]
        missing = [r for r in rows if r not in entry]
        if missing:
            sys.exit(f'STOP: rows differ in {path}: {missing}')
        top = int(re.search(r'\.max_mv=(\d+),', entry)[1])
        if top < MAX_MV:
            sys.exit(f'STOP: {path} allows only {top} mV')
        seen.append(dict(max_mv=top, path=str(path).replace(str(ROOT) + '/', ''), sha256=hashlib.sha256(data).hexdigest()))
    return seen


def main():
    table = [need(s) for s in range(1000, 2600, 100)]
    worst = max(r['with_cold_floor'] for r in table)
    typical = max(r['with_cold_floor'] for r in table if r['speedo'] >= 1600)
    print(json.dumps(dict(gpu_mhz=252, gpc2clk_mhz=504, supply_mv_nominal=SUPPLY_MV, max_mv=MAX_MV,
                          worst_need_mv_speedo_1000_up=worst, worst_need_mv_speedo_1600_up=typical,
                          supply_covers_need=SUPPLY_MV >= worst, supply_below_max=SUPPLY_MV <= MAX_MV,
                          sources=check_trees(), table=table), indent=1))


if __name__ == '__main__':
    main()

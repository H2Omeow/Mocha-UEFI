#!/usr/bin/python3 -B
"""The clock, ours against NVIDIA's: the same numbers for each speed, the same writes on the way from each speed to each other one,
and the same voltage for each chip? Host only. A few seconds.

  numbers    clk_config_pll() of the stock kernel chooses the factor and the divider that stand in ../hw/clock.c
  changes    every write of clk_program_gpc_pll(), in its order, and what clk_disable_gpcpll() does before the units are switched off
  voltage    the rows are those of tegra12_dvfs.c, and the result is that of ../../gpu-clock-init/voltage.py, for 1,101 kinds of chips
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stock                                                    # noqa: E402

CLOCK = stock.R7 / 'gpu-idle-state/reference/clk_gk20a.c'
CLOCK_SHA = 'c830de033be4ee3a81f30d54d006ffb8870eef33ab336059c53b6fc7920a6147'
DVFS = [Path('/var/tmp/kernel-mocha-src/arch/arm/mach-tegra/tegra12_dvfs.c'),
        stock.ROOT / '.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/tegra12_dvfs.c']
SOURCES = [stock.DRIVER / 'hw/clock.c', stock.DRIVER / 'hw/common.c']

BEFORE = r'''
/* The PLL of the played registers: it always locks, and every slide is done at once. */
static void pll(u32 n, u32 halved)
{
	registers[0x137000 / 4] = (registers[0x137000 / 4] & ~0x13u) | 0x20001;
	registers[0x137004 / 4] = halved << 16 | n << 8 | 1;
	registers[0x137100 / 4] |= 1;
	registers[0x137250 / 4] &= ~0x3f00u;
	registers[0x13701c / 4] &= ~0x80400000u;
	registers[0x1328a0 / 4] |= 1u << 24;
}
'''

STOCK = r'''
#include "world.h"
@LINUX@
#include "hw_trim_gk20a.h"
#define gk20a_dbg_clk(...) do { } while (0)
#define gk20a_readl(g, r) ((void)(g), load(r))
#define gk20a_writel(g, r, v) ((void)(g), store(r, v))
#define BUG() exit(6)
struct pll { u32 id, clk_in, M, N, PL, freq; bool enabled; };		/* clk_gk20a.h */
struct pll_parms { u32 min_freq, max_freq, min_vco, max_vco, min_u, max_u, min_M, max_M, min_N, max_N, min_PL, max_PL; };
struct clk_gk20a { struct pll gpc_pll; u32 pll_delay; };
struct gk20a { struct clk_gk20a clk; };
static void *memory_at(unsigned long long va) { return 0; }
@CODE@
@BEFORE@
int main(int argc, char **argv)
{
	static struct gk20a g;
	struct pll at[10];
	int i, k;
	u32 f;

	world();
	g.clk.pll_delay = 300;
	g.clk.gpc_pll.clk_in = 12;
	for (i = 0; i < argc - 1; ++i) {
		f = 2 * atoi(argv[i + 1]);
		if (clk_config_pll(&g.clk, &g.clk.gpc_pll, &gpc_pll_params, &f, true))
			return 7;
		at[i] = g.clk.gpc_pll;
		printf("N %u %u %u %u\n", f / 2, at[i].M, at[i].N, at[i].PL);
	}
	for (i = 0; i < argc - 1; ++i)
		for (k = 0; k < argc - 1; ++k) {
			printf("# %d to %d\n", i, k);
			pll(at[i].N, at[i].PL);
			g.clk.gpc_pll = at[k];
			if (clk_program_gpc_pll(&g, &g.clk, 1))
				return 8;
		}
	for (i = 0; i < argc - 1; ++i) {
		printf("# off from %d\n", i);
		pll(at[i].N, at[i].PL);
		g.clk.gpc_pll = at[i];
		clk_disable_gpcpll(&g, 1);
	}
	return 0;
}
'''

OURS = r'''
#include "world.h"
#include "../hw/regs.h"
static void *memory_at(unsigned long long va) { return 0; }
@BEFORE@
static u32 os_read(void *c, u32 block, u32 offset) { return block == GK_BAR0 ? load(offset) : 0; }
static void os_write(void *c, u32 block, u32 offset, u32 v) { if (block == GK_BAR0) store(offset, v); }
static void os_wait(void *c, u32 us) { slept += us; }
static u64 os_time(void *c) { return slept++; }
static int os_stop(void *c) { return 0; }
static void os_quiet(void *c, int on) { }
static u32 speedo;
static u32 fuses(void *c, u32 block, u32 offset) { return block == GK_FUSE ? offset == 0x910 ? 0x27 : speedo : 0; }
int main(void)
{
	static struct gk20a g;
	int i, k;

	world();
	g.os.read = fuses;
	g.os.write = os_write;
	g.os.wait = os_wait;
	g.os.time = os_time;
	g.os.stop = os_stop;
	g.os.quiet = os_quiet;
	for (speedo = 1500; speedo <= 2600; ++speedo) {
		gk_chip(&g);
		printf("V %u %u", speedo, gk_mhz(g.pace.chip));
		for (i = 0; i < GK_LEVELS; ++i)
			printf(" %u", g.pace.needs[i]);
		printf("\n");
	}
	g.os.read = os_read;
	g.on = 1;
	g.pace.chip = GK_LEVELS - 1;
	for (i = 0; i < GK_LEVELS; ++i) {
		pll(84, 1);
		gk_first_level(&g);
		if (gk_set_level(&g, i))
			return 7;
		k = registers[0x137004 / 4];
		printf("N %u %u %u %u\n", gk_mhz(i), k & 0xff, k >> 8 & 0xff, k >> 16);
	}
	for (i = 0; i < GK_LEVELS; ++i)
		for (k = 0; k < GK_LEVELS; ++k) {
			pll(84, 1);
			gk_first_level(&g);
			if (gk_set_level(&g, i))
				return 8;
			g.pace.count_at = 0;
			printf("# %d to %d\n", i, k);
			if (gk_set_level(&g, k))
				return 8;
			printf("# -\n");
		}
	for (i = 0; i < GK_LEVELS; ++i) {
		pll(84, 1);
		gk_first_level(&g);
		if (gk_set_level(&g, i))
			return 9;
		printf("# off from %d\n", i);
		gk_slow_down(&g);
		printf("# -\n");
	}
	return 0;
}
'''


def output(exe, *args):
    done = subprocess.run([str(exe), *map(str, args)], capture_output=True, text=True, timeout=60)
    if done.returncode:
        stock.fail(f'{exe.name} ended with {done.returncode}: {done.stdout[-500:]}')
    parts, now = {}, None
    rows = [l.split() for l in done.stdout.splitlines()]
    for r, line in zip(rows, done.stdout.splitlines()):
        if r[0] == '#':
            now = parts.setdefault(line[2:], []) if r[1] != '-' else None
        elif r[0] == 'W' and now is not None and r[1] not in ('134124',):      # the count of the clock is ours
            now.append((r[1], r[2]))
    return [tuple(map(int, r[1:])) for r in rows if r[0] == 'N'], parts, [tuple(map(int, r[1:])) for r in rows if r[0] == 'V']


def compare(work):
    if hashlib.sha256(CLOCK.read_bytes()).hexdigest() != CLOCK_SHA:
        stock.fail('not the known clk_gk20a.c')
    text = CLOCK.read_text()
    limits = stock.once(re.findall(r'^struct pll_parms gpc_pll_params = \{\n.*?^\};\n', text, re.M | re.S), 'gpc_pll_params')
    table = stock.once(re.findall(r'^static u8 pl_to_div\[\] = \{\n.*?\};\n', text, re.M | re.S), 'pl_to_div')
    code = limits + table + '\n'.join(stock.cut(text, n) for n in ('clk_config_pll', 'clk_slide_gpc_pll', 'clk_program_gpc_pll', 'clk_disable_gpcpll'))
    linux = stock.LINUX[:stock.LINUX.index('/* Memory: every piece')]
    out = STOCK
    for k, v in dict(LINUX=linux, CODE=code, BEFORE=BEFORE).items():
        out = out.replace(f'@{k}@', v)
    (work / 'theirs.c').write_text(out)
    (work / 'ours.c').write_text(OURS.replace('@BEFORE@', BEFORE).replace('"../hw/regs.h"', '"regs.h"'))
    stock.compile_([work / 'theirs.c'], work / 'theirs')
    stock.compile_([work / 'ours.c', *SOURCES], work / 'ours')
    numbers, ways, chips = output(work / 'ours')
    wanted, theirs, _ = output(work / 'theirs', *(n[0] for n in numbers))
    if numbers != wanted:
        stock.fail(f'numbers: ours {numbers}, stock {wanted}')
    if ways.keys() != theirs.keys() or len(ways) != len(numbers) * (len(numbers) + 1):
        stock.fail('not the same changes')
    count = 0
    for name, a in ways.items():
        b = theirs[name]
        if name.startswith('off'):                              # start.c goes on from here; stock slides first, too
            b = b[:len(a)]
            if a and a[-1][0] != '13701c' or (not a) != (theirs[name][0][0] == '137100'):
                stock.fail(f'{name}: {a}')
        count += stock.same(name, a, b)

    voltage = importlib.util.module_from_spec(spec := importlib.util.spec_from_file_location('voltage', stock.R7 / 'gpu-clock-init/voltage.py'))
    spec.loader.exec_module(voltage)
    trees = [p for p in DVFS if p.is_file()]
    if not trees:
        stock.fail('no kernel source with the voltages')
    rows = re.findall(r'^\t\{ (\d+), +(\d+), (\d), \{ ([^}]*) \} \}', SOURCES[0].read_text(), re.M)
    for p in trees:
        flat = re.sub(r'\s+', '', p.read_text(errors='replace'))
        flat = flat[flat.index('gpu_cvb_dvfs_table[]='):]
        flat = flat[flat.index('.speedo_id=-1,'):]
        for mhz, _, _, c in rows:
            if '{%s000,{},{%s},}' % (mhz, re.sub(r'\s+', '', c)) not in flat[:flat.index('};')]:
                stock.fail(f'{mhz} MHz: not the row of {p}')
    volts = lambda s, c: max(voltage.round_up_mv(voltage.cvb(s, c) + voltage.cvb_t(s, t, c)) for t in voltage.TRIPS)
    for speedo, top, *mv in chips:
        want = [max(volts(speedo, tuple(int(x) for x in c.split(','))), volts(speedo, voltage.VMIN)) for *_, c in rows]
        most = [int(r[0]) for i, r in enumerate(rows) if max(want[:i + 1]) + 20 <= voltage.SUPPLY_MV][-1]
        if mv != want or top != most:
            stock.fail(f'speedo {speedo}: ours {mv} and {top} MHz, stock {want} and {most} MHz')
    ours = next(c for c in chips if c[0] == 1991)
    return dict(speeds=[n[0] for n in numbers], changes=len(ways), writes=count, chips=len(chips), kernel_trees=len(trees),
                the_tablet=dict(speedo=1991, mhz=ours[1], millivolts=list(ours[2:])))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-speeds-') as tmp:
        report = compare(Path(tmp))
    print(json.dumps(report, indent=1) if args.json else '\n'.join(f'{k}: {v}' for k, v in report.items()) + '\nOK')


if __name__ == '__main__':
    main()

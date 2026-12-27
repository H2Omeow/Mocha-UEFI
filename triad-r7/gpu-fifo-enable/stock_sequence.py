#!/usr/bin/python3 -B
"""What the stock kernel writes in step 5, taken from the stock code itself.

Host only. The functions are cut out of the pinned kernel sources word for word,
compiled with the host compiler against registers that only record, and run from the
words read on this tablet. Every load and store is logged. No device is touched.

A register the stock code loads and nobody has read on this tablet has no value here;
the run stops there. Those registers are listed in UNKNOWN and tried with several
patterns, which shows what the store keeps and what it sets.

Control: gk20a_reset_priv_ring() is run the same way and must give the five stores
that ran on the tablet in step 3 and step 4 (the constants in gpu-clock.c).

  stock_sequence.py            the sequence, for reading
  stock_sequence.py --table    the README table
  stock_sequence.py --json     the same as data; stock-sequence.json is this output, and replay.py reads that file
  stock_sequence.py --check    all of the above, and compare the table with README.md and the data with the file
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
R7 = HERE.parent
GK20A = R7.parent / '.deps/gk20a-format-8e2ed51f/sources/gk20a.c'
IDLE, RING, REF = R7 / 'gpu-idle-state/reference', R7 / 'gpu-priv-ring/reference', HERE / 'reference'
SOURCES = {
    GK20A: 'e04e7602cd9a1e4f92820e4ee8a502f638f88a2fdcf4fddcb9b55b0856ad95b5',
    REF / 'fifo_gk20a.c': None, REF / 'fb_gk20a.c': None, REF / 'gk20a.h': None,
    REF / 'hw_fifo_gk20a.h': None, REF / 'hw_pbdma_gk20a.h': None,
    IDLE / 'hw_mc_gk20a.h': None, IDLE / 'hw_timer_gk20a.h': None, IDLE / 'hw_proj_gk20a.h': None,
    IDLE / 'hw_trim_gk20a.h': None, RING / 'priv_ring_gk20a.c': None,
    RING / 'hw_pri_ringmaster_gk20a.h': None, RING / 'hw_pri_ringstation_sys_gk20a.h': None,
}
TREE = REF / 'git-tree-8e2ed51f.json'
DATA = HERE / 'stock-sequence.json'
IDLE_FIELD = R7 / '2026-12-22-gpu-idle-state-1-field.json'
CLOCK_FIELD = R7 / '2026-12-23-gpu-clock-init-1-field.json'

# Words read on this tablet: mc_enable after the clock step (2026-12-23), gpc2clk_out before the ring reset.
READ = {0x000200: 0xc0010020, 0x137250: 0x8110003c}
UNKNOWN = {0x04013c: 'pbdma_intr_stall', 0x002a04: 'fifo_fb_timeout', 0x04012c: 'pbdma_timeout', 0x002a08: 'fifo_pb_timeout'}
PATTERNS = (0x00000000, 0xffffffff, 0x5a5a5a5a, 0xa5a5a5a5, 0x00010000, 0x80000100)

HARNESS = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t u32;
struct gk20a { int mc_enable_lock; };
static struct { u32 at, v; } reg[64];
static int regs;
static u32 gk20a_readl(struct gk20a *g, u32 r)
{
	(void)g;
	for (int i = 0; i < regs; ++i)
		if (reg[i].at == r) {
			printf("R %06x %08x\n", r, reg[i].v);
			return reg[i].v;
		}
	printf("? %06x\n", r);
	exit(3);
}
static void gk20a_writel(struct gk20a *g, u32 r, u32 v)
{
	int i;
	(void)g;
	printf("W %06x %08x\n", r, v);
	for (i = 0; i < regs && reg[i].at != r; ++i)
		;
	if (i == 64)
		exit(4);
	if (i == regs)
		reg[regs++].at = r;
	reg[i].v = v;
}
static void udelay(unsigned int us) { printf("D %u\n", us); }
#define spin_lock(x) ((void)(x))
#define spin_unlock(x) ((void)(x))
#define gk20a_dbg(...) do { } while (0)
#define gk20a_dbg_fn(...) do { } while (0)
#define gk20a_dbg_info(...) do { } while (0)
#define tegra_platform_is_silicon() 1
#define tegra_platform_is_linsim() 0
@INCLUDES@
@CODE@
static void stock_pri_timeout(struct gk20a *g)
{
@TIMEOUT@
}
int main(int argc, char **argv)
{
	struct gk20a g = { 0 };
	for (int i = 1; i < argc; ++i) {
		unsigned int at, v;
		if (sscanf(argv[i], "%x=%x", &at, &v) == 2) {
			reg[regs].at = at;
			reg[regs++].v = v;
			continue;
		}
		printf("# %s\n", argv[i]);
		if (!strcmp(argv[i], "ring"))
			gk20a_reset_priv_ring(&g);
		else if (!strcmp(argv[i], "timeout"))
			stock_pri_timeout(&g);
		else if (!strcmp(argv[i], "fifo"))
			gk20a_init_fifo_reset_enable_hw(&g);
		else if (!strcmp(argv[i], "suspend"))
			gk20a_fifo_suspend(&g);
		else if (!strcmp(argv[i], "fb"))
			fb_gk20a_reset(&g);
		else
			return 5;
	}
	return 0;
}
'''


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_sources():
    """Every source must be the file of the pinned commit, by its Git object number."""
    tree = json.loads(TREE.read_text())['files']
    text = {}
    for path, want in SOURCES.items():
        data = path.read_bytes()
        blob = hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()
        if tree[path.name]['blob'] != blob or (want and sha(data) != want):
            raise SystemExit(f'{path.name}: not the file of the pinned commit')
        text[path.name] = data.decode()
    return text


def cut(text, name):
    """The definition of one function, word for word."""
    found = re.findall(r'^(?:static )?(?:void|int) %s\([^;{]*\)\n\{\n.*?^\}\n' % re.escape(name), text, re.M | re.S)
    if len(found) != 1:
        raise SystemExit(f'{name}: {len(found)} definitions')
    return found[0]


def between(text, start, end):
    """The statements from the line with start up to the line with end, word for word."""
    i = text.index(start)
    j = text.index(end, i)
    if text.count(start) != 1:
        raise SystemExit(f'{start}: not unique')
    return text[text.rindex('\n', 0, i) + 1:text.rindex('\n', 0, j) + 1]


def build(folder, text):
    gk, fifo = text['gk20a.c'], text['fifo_gk20a.c']
    define = re.findall(r'^#define GRFIFO_TIMEOUT_CHECK_PERIOD_US .*\n', fifo, re.M)
    field = re.findall(r'^static inline u32 set_field\(.*?^\}\n', text['gk20a.h'], re.M | re.S)
    if len(define) != 1 or len(field) != 1:
        raise SystemExit('define or set_field not found once')
    code = field + define + [cut(gk, n) for n in ('gk20a_disable', 'gk20a_enable', 'gk20a_reset')] + [
        cut(text['priv_ring_gk20a.c'], 'gk20a_reset_priv_ring'), cut(fifo, 'gk20a_init_fifo_reset_enable_hw'),
        cut(fifo, 'gk20a_fifo_suspend'), cut(text['fb_gk20a.c'], 'fb_gk20a_reset')]
    timeout = between(gk, '/* enable pri timeout only on silicon */', 'err = gk20a_init_fifo_reset_enable_hw(g);')
    headers = [p for p in SOURCES if p.name.startswith('hw_')]
    source = HARNESS.replace('@INCLUDES@', '\n'.join(f'#include "{p}"' for p in headers))
    source = source.replace('@CODE@', '\n'.join(code)).replace('@TIMEOUT@', timeout)
    c, exe = Path(folder) / 'stock.c', Path(folder) / 'stock'
    c.write_text(source)
    subprocess.run(['gcc', '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-Wno-sign-compare', '-o', exe, c], check=True)
    return exe


def run(exe, regs, *parts):
    """[(part, 'R'|'W'|'D', offset or microseconds, value)]"""
    done = subprocess.run([exe, *(f'{a:x}={v:x}' for a, v in regs.items()), *parts], capture_output=True, text=True)
    log, part = [], None
    for line in done.stdout.splitlines():
        f = line.split()
        if f[0] == '#':
            part = f[1]
        elif f[0] == 'D':
            log.append((part, 'D', int(f[1]), None))
        elif f[0] == '?':
            raise SystemExit(f'the stock code loads 0x{f[1]}, which has no value here')
        else:
            log.append((part, f[0], int(f[1], 16), int(f[2], 16)))
    if done.returncode:
        raise SystemExit(f'stock code ended with {done.returncode}')
    return log


def names(text):
    out = {}
    for name in text:
        if name.startswith('hw_'):
            for reg, body in re.findall(r'static inline u32 (\w+)_r\((?:void|u32 i)\)\s*\{\s*return (0x[0-9a-f]+)U?(?: \+ i\*\d+)?;', text[name]):
                out.setdefault(int(body, 16), reg)
    return out


def constants(text, *wanted):
    flat = '\n'.join(v for k, v in text.items() if k.startswith('hw_'))
    out = []
    for w in wanted:
        out.append(int(re.search(r'static inline u32 %s\(void\)\s*\{\s*return (0x[0-9a-f]+)' % w, flat)[1], 16))
    return out


def tablet_ring_stores():
    """The five ring stores as they ran on the tablet: the constants of ops 0..4 in gpu-clock.c."""
    code = (R7 / 'gpu-clock-init/gpu-clock.c').read_text()
    body = code[code.index('void mocha_gpu_poke('):]
    found = re.findall(r'case (\d+):[^\n]*\n\t\tMGP_REG\(0x57([0-9a-f]{6})\) = (0x[0-9a-f]+|\d+);', body)
    return [(int(a, 16), int(v, 0)) for op, a, v in found if int(op) < 5]


def tablet_words(text):
    """Words read on the tablet, split at the places given by nouveau v4.9 and by the GV100 manual."""
    idle = {k: int(v, 16) for k, v in json.loads(IDLE_FIELD.read_text())['decode']['values'].items()}
    clock = {k: int(v, 16) for k, v in json.loads(CLOCK_FIELD.read_text())['decode']['values'].items()}
    if clock['POST_mc_enable'] != READ[0x200] or clock['PRE_gpc2clk_out'] != READ[0x137250]:
        raise SystemExit('READ is not what the tablet gave')
    top = (REF / 'nouveau-v4.9/subdev_top_gk104.c').read_text()
    place = {}
    for field in ('engine', 'runlist', 'intr', 'reset'):
        mask, shift = re.search(r'info->%s\s*= \(data & (0x[0-9a-f]+)\) >> (\d+);' % field, top).groups()
        place[field] = lambda d, m=int(mask, 16), s=int(shift): (d & m) >> s
    out = []
    pgraph, ce2, pfifo = constants(text, 'mc_enable_pgraph_enabled_f', 'mc_enable_ce2_enabled_f', 'mc_enable_pfifo_enabled_f')
    for n, kind, unit in ((0, 0, pgraph), (6, 3, ce2)):
        entry, second = idle[f'top_device_info_{n}'], idle[f'top_device_info_{n + 1}']
        e = {k: f(entry) for k, f in place.items()}
        if entry & 3 != 2 or second & 3 != 3 or (second & 0x7ffffffc) >> 2 != kind or 1 << e['reset'] != unit or e['runlist']:
            raise SystemExit(f'device info {n} does not agree with the stock unit bits')
        out.append(f'device info {entry:08x} {second:08x}: engine {e["engine"]}, type {kind}, runlist {e["runlist"]}, '
                   f'interrupt bit {e["intr"]}, unit bit {unit:08x}')
    timer = (REF / 'open-gpu-doc-gv100/dev_timer.ref.txt').read_text()
    bits = {f: tuple(map(int, re.search(r'#define NV_PTIMER_PRI_TIMEOUT_SAVE_0_%s +(\d+):(\d+) ' % f, timer).groups()))
            for f in ('TO', 'WRITE', 'ADDR', 'FECS_TGT')}
    save = idle['C_save_0']
    got = {f: save >> lo & (1 << hi - lo + 1) - 1 for f, (hi, lo) in bits.items()}
    if got != dict(TO=1, WRITE=0, ADDR=0x137000 >> 2, FECS_TGT=1):
        raise SystemExit(f'save_0: {got}')
    out.append(f'save_0 {save:08x}: error, a load, address 0x{got["ADDR"] << 2:06x}')
    period, enabled = (int(re.search(r'#define NV_PTIMER_PRI_TIMEOUT_%s +(0x[0-9a-f]+) /\* RWI-V \*/' % f, timer)[1], 16)
                       for f in ('PERIOD_INIT', 'EN_ENABLED'))
    if idle['timer_pri_timeout'] != enabled << 31 | period or idle['mc_enable_pb'] != 1 or idle['mc_intr_en_0'] or idle['mc_intr_en_1']:
        raise SystemExit('the words read in step 2 are not as described')
    if READ[0x200] & (pfifo | ce2 | pgraph):
        raise SystemExit('a unit of this step is already on')
    out.append(f'timer_pri_timeout {idle["timer_pri_timeout"]:08x} is the power-on value of the GV100 manual')
    return out


def side_sources(rows):
    """The same registers in nouveau v4.9 and in the GV100 manual: what README.md says about them, checked."""
    stock = {r['at']: r for r in rows if r['kind'] == 'W' and r['part'] == 'fifo'}
    body = (REF / 'nouveau-v4.9/engine_fifo_gk104.c').read_text()
    body = re.search(r'^gk104_fifo_init\(.*?^\}\n', body, re.M | re.S)[0]
    unit = r'(0x[0-9a-f]+)(?: \+ \(i \* 0x2000\))?'
    plain = {int(a, 16): int(v, 16) for a, v in re.findall(r'nvkm_wr32\(device, %s, (0x[0-9a-f]+)\);' % unit, body)}
    masked = {int(a, 16): (int(m, 16), int(v, 16)) for a, m, v in re.findall(r'nvkm_mask\(device, %s, (\w+), (\w+)\);' % unit, body)}
    same = {at for at, v in plain.items() if at in stock and not stock[at]['keep'] and stock[at]['set'] == v}
    if (same != {0x2100, 0x2140, 0x40108, 0x4010c, 0x40148} or {at: plain[at] for at in plain.keys() - same} != {0x4014c: 0xffffffff}
            or masked != {0x4013c: (0x10000100, 0)} or 'nvkm_wr32(device, 0x000204, (1 << fifo->pbdma_nr) - 1);' not in body
            or {at for at in stock if f'{at:06x}' not in body} != {0x200, 0x2528, 0x2a00, 0x2a04, 0x4012c, 0x2a08, 0x2a0c}):
        raise SystemExit('nouveau differs from what README.md says')
    manual = ''.join(p.read_text() for p in sorted((REF / 'open-gpu-doc-gv100').iterdir())).lower()
    loaded = {0x2390, 0x2284}
    missing = sorted(at for at in {r['at'] for r in rows if r['kind'] != 'D'} | loaded if f'0x{at:08x}' not in manual)
    if missing != [0x2254, 0x2a04, 0x2a08]:
        raise SystemExit(f'GV100 manual: no entry for {[hex(x) for x in missing]}')
    return ['nouveau v4.9: five stores the same, two different, six not made at init; GV100 manual: no entry for '
            + ', '.join(f'0x{x:04x}' for x in missing)]


def sequence(exe):
    """Step 5 for every pattern; returns the common shape with keep/set masks."""
    parts = ('timeout', 'fifo', 'suspend')
    logs = {p: run(exe, {**READ, **dict.fromkeys(UNKNOWN, p)}, *parts) for p in PATTERNS}
    first = logs[PATTERNS[0]]
    if any([x[:3] for x in log] != [x[:3] for x in first] for log in logs.values()):
        raise SystemExit('the order of accesses depends on an unknown value')
    out = []
    for n, (part, kind, at, value) in enumerate(first):
        row = dict(part=part, kind=kind, at=at)
        if kind == 'W':
            values = {p: logs[p][n][3] for p in PATTERNS}
            row['set'], row['keep'] = values[0], values[0] ^ values[0xffffffff]
            if any(v != (p & row['keep'] | row['set']) for p, v in values.items()):
                raise SystemExit(f'store {n} is not a plain mask of what was loaded')
            if row['keep'] and at not in UNKNOWN:
                raise SystemExit(f'store {n} depends on another register')
        out.append(row)
    return out


def labels(rows):
    """T1, F1..F16, S1..S3 for the stores, in order; None for loads and waits."""
    out, n = [], dict(timeout=0, fifo=0, suspend=0)
    for r in rows:
        if r['kind'] == 'W':
            n[r['part']] += 1
        out.append(dict(timeout='T', fifo='F', suspend='S')[r['part']] + str(n[r['part']]) if r['kind'] == 'W' else None)
    return out


def as_json(rows, name):
    out = []
    for label, r in zip(labels(rows), rows):
        if r['kind'] == 'D':
            out.append(dict(kind='wait', us=r['at']))
        elif r['kind'] == 'R':
            out.append(dict(kind='load', offset='%06x' % r['at'], register=name[r['at']]))
        else:
            out.append(dict(kind='store', label=label, offset='%06x' % r['at'], register=name[r['at']],
                            keep='%08x' % r['keep'], set='%08x' % r['set']))
    return json.dumps(dict(format='mocha-gpu-fifo-stock-sequence-1',
                           meaning='every load, store and wait of the stock code; a store writes (loaded word & keep) | set',
                           commit='8e2ed51f321777d3e1f21d9d72effaa9420ddd4e', accesses=out), indent=1) + '\n'


def table(rows, name):
    lines = []
    for label, r in zip(labels(rows), rows):
        if label is None:
            continue
        value = f'`{r["set"]:08x}`'
        if r['keep']:
            value = f'读到的值与 `{r["keep"]:08x}`' + (f'，再或 `{r["set"]:08x}`' if r['set'] else '')
        lines.append(f'| {label} | `{name[r["at"]]}` | `0x{r["at"]:06x}` | {value} |')
    return lines


def fresh():
    """The stock code run now: (rows, register names). build.py compares this with stock-sequence.json."""
    text = load_sources()
    with tempfile.TemporaryDirectory() as folder:
        return sequence(build(folder, text)), names(text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--table', action='store_true')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    text = load_sources()
    name = names(text)
    with tempfile.TemporaryDirectory() as folder:
        exe = build(folder, text)
        ring = [(at, v) for _, k, at, v in run(exe, READ, 'ring') if k == 'W']
        if ring != tablet_ring_stores() or len(ring) != 5:
            raise SystemExit(f'control failed: {ring}')
        rows = sequence(exe)
        everything = run(exe, {**READ, **dict.fromkeys(UNKNOWN, 0)}, 'timeout', 'fifo', 'fb')
    lines = table(rows, name)
    if a.table or a.json:
        print('\n'.join(lines) if a.table else as_json(rows, name), end='\n' if a.table else '')
        return
    # The units between the GPU and the memory: all off in this step, first switched on by the stock step after it.
    path = sum(constants(text, *(f'mc_enable_{u}_enabled_f' for u in ('pfb', 'l2', 'xbar', 'hub'))))
    enable = [(p, v) for p, k, at, v in everything if k == 'W' and at == 0x200]
    if any(v & path for p, v in enable if p != 'fb') or READ[0x200] & path or enable[-1][1] & path != path:
        raise SystemExit('memory path bits are not as described')
    if not a.check:
        for r in rows:
            what = f'等 {r["at"]} 微秒' if r['kind'] == 'D' else f'{dict(R="读", W="写")[r["kind"]]} 0x{r["at"]:06x} {name[r["at"]]}'
            if r['kind'] == 'W':
                what += f' = {r["set"]:08x}' + (f' | (读到的值 & {r["keep"]:08x})' if r['keep'] else '')
            print(f'{r["part"]:8}{what}')
        print('之后的一步（fb）写 mc_enable：', ', '.join(f'{v:08x}' for p, v in enable if p == 'fb'))
    else:
        if DATA.read_text() != as_json(rows, name):
            raise SystemExit('stock-sequence.json differs')
        readme = (HERE / 'README.md').read_text()
        missing = [line for line in lines if readme.count(line) != 1]
        extra = [x for x in re.findall(r'^\| [TFS]\d+ \|.*$', readme, re.M) if not any(x.startswith(y) for y in lines)]
        if missing or extra:
            raise SystemExit('README table differs:\n' + '\n'.join(missing + extra))
        hashes = re.findall(r'^\| `([^`]+)` \| `([0-9a-f]{64})` \|$', readme, re.M)
        wrong = [f for f, want in hashes if sha((HERE / f).read_bytes()) != want]
        listed = [(HERE / f).resolve() for f, _ in hashes]
        used = [Path(__file__), DATA, IDLE_FIELD, CLOCK_FIELD, *(p for p in REF.rglob('*') if p.is_file()),
                *(p for p in SOURCES if RING not in p.parents and p.name != 'hw_trim_gk20a.h')]       # those two sets: ../gpu-clock-init
        missing = sorted(str(p) for p in {p.resolve() for p in used} - set(listed))
        if wrong or missing or len(set(listed)) != len(hashes):
            raise SystemExit(f'README hashes: wrong {wrong}, missing {missing}')
    print('\n'.join(tablet_words(text) + side_sources(rows)))
    print('control OK: gk20a_reset_priv_ring() gives the five stores that ran on the tablet')
    print(f'OK: {len(lines)} stores, {sum(r["kind"] == "R" for r in rows)} loads; memory path bits {path:08x} stay 0')


if __name__ == '__main__':
    main()

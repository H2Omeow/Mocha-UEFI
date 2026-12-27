#!/usr/bin/python3 -B
"""What the stock kernel writes in step 9, when it gives the GK20A's graphics unit its firmware, taken from the stock code itself.

Host only. The functions are cut out of the pinned kernel sources word for word and compiled
with the host compiler against registers that only record. The stock code reads the firmware
from the tablet's own file (NETB_img.bin), and every word it stores is logged. No device is
touched. Nothing of the firmware is taken apart: it is counted, hashed and compared. No word
of it is printed or stored in this folder.

Two small processors ("Falcon") of the graphics unit get a program: FECS, one for the whole
unit, and GPCCS, one for each GPC; this GPU has one GPC. The stock code knows two ways to do
it. Taken here is the one without a boot loader: the CPU stores every word through registers.
The kernel configuration of this tablet picks the other one, in which the processors fetch
the same words from memory themselves; see README.md.

Checked besides:
  - a small model of the memory ports of a Falcon must hold the file's words afterwards;
  - nouveau v4.9, compiled the same way and given the same file, must leave the same words in
    both processors, start them the same way and ask the same questions;
  - the newer nvgpu drivers have the same functions for this; from the latest one comes the
    way to read the words back before the start;
  - the list of register values in the file against nouveau's own lists for GPUs of the same
    generation.

  stock_sequence.py            the sequence, for reading
  stock_sequence.py --json     the same as data; stock-sequence.json is this output
  stock_sequence.py --check    all of the above, and compare with README.md and the file
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
R7 = HERE.parent
REF, FIRST = HERE / 'reference', R7 / 'gpu-first-command'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    sys.modules[name] = module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


step7 = load('gpu_command_stock_sequence', FIRST / 'stock_sequence.py')
step6, fail, once, between, cut, sha, no_includes = step7.step6, step7.fail, step7.once, step7.between, step7.cut, step7.sha, step7.no_includes

DEPS = R7.parent / '.deps/gk20a-format-8e2ed51f'
STOCK, FIRMWARE = DEPS / 'sources', DEPS / 'stock/NETB_img.bin'
FIRMWARE_SHA = '1bb98c2394dd2b2c8204a9355c3d7cf7bb138010a6a4a1b0b46a8b4c72ad685c'
SOURCES = [STOCK / n for n in ('gk20a.c', 'gr_gk20a.c', 'gr_gk20a.h', 'gr_ctx_gk20a.c', 'gr_ctx_gk20a.h', 'pmu_gk20a.h')]
SOURCES += [step7.FIFO / 'gk20a.h', step7.FIFO / 'hw_fifo_gk20a.h', step7.IDLE / 'hw_mc_gk20a.h', step7.IDLE / 'hw_proj_gk20a.h', step7.REF / 'hw_gr_gk20a.h', step7.REF / 'fifo_gk20a.h']
NOUVEAU, NEWER, LATEST = REF / 'nouveau-v4.9', REF / 'nvgpu-0bcf5904', REF / 'linux-nvgpu-21d92882'
NOUVEAU_GK20A = step7.NOUVEAU / 'engine_gr_gk20a.c'
BLOBS = {                               # Git object numbers in the trees of the pinned commits
    NOUVEAU / 'engine_gr_gf100.c': '157919c788e6f72261d6989a352c4f6fddf3a014', NOUVEAU / 'engine_gr_gf100.h': '268b8d60ff73c286215e541be987c204e16a3469',
    NOUVEAU / 'engine_gr_gf108.c': '2f0d24498427b779fc17e6f7ea23b04ef29fd901', NOUVEAU / 'engine_gr_gf117.c': '70335f65c51efbe7d4b1293e9ef2ec2dd67e3279',
    NOUVEAU / 'engine_gr_gf119.c': '8d8e4cafe28f8c0bead7f64bfc10ab115a776d6b', NOUVEAU / 'engine_gr_gk104.c': 'ec22da6c99fc4863efbc8364749801338e383f6d',
    NOUVEAU / 'engine_gr_gk110.c': 'f31b171a4102d00db49b38a9e3db12cdc43295da', NOUVEAU / 'subdev_mc_base.c': '6b25e25f9ebaeef8f5609ff635fb41cb77f9b2df',
    NOUVEAU / 'subdev_mc_gk20a.c': 'ca1bf3279dbe9a046c958cfe744e7f60fd07cfa8', NOUVEAU / 'subdev_pmu_gk20a.c': 'f996d90c9f0dc260821d6208c36c91ea7d7177de',
    LATEST / 'falcon_gk20a.c': '532bbfb2076ec13602a3ee36aff36b669b7c1604', LATEST / 'falcon_gk20a_fusa.c': 'c9e6e9f708d06ba24628916aba451f20841634bb',
    LATEST / 'hw_falcon_gk20a.h': '34c39621b2ea556e678e0eea6ead2e47c1f6ed6e'}
DATA, STEP7_DATA = HERE / 'stock-sequence.json', FIRST / 'stock-sequence.json'
CONFIG = step7.MEMORY / 'reference/kernel-config/mocha_android_defconfig'
CITED = {                               # the lines README.md names, and what stands there
    STOCK / 'gr_gk20a.c': {356: 'gr_gk20a_ctx_reset(', 1774: 'gr_gk20a_start_falcon_ucode(', 1963: 'g->gr.ctx_vars.ucode.fecs.inst.l,', 2025: 'gr_fecs_new_ctx_r(),',
                           2125: 'gr_fecs_dmatrfcmd_r(),', 2161: 'gr_gk20a_load_ctxsw_ucode(', 2178: 'if (!support_gk20a_pmu()) {', 2211: 'gr_gk20a_init_ctx_state(',
                           4237: 'gr_fecs_host_int_enable_watchdog_enable_f()', 4373: 'gr_gpccs_dmactl_imem_scrubbing_m()', 4387: 'gk20a_init_gr_reset_enable_hw(',
                           4425: 'this appears query for sw states but fecs actually init', 4437: 'return 0;', 5643: 'gk20a_gr_suspend('},
    CONFIG: {535: 'CONFIG_GK20A_PMU=y'}, NEWER / 'gr_ctx_gk20a.c': {348: 'use_dma_for_fw_bootstrap = true;'},
    NOUVEAU / 'engine_gr_gf100.c': {1251: '0x502000 + (gpc * 0x8000)', 1259: '0x409c18', 1282: 'FECS watchdog timeout', 1388: 'gf100_gr_init_fw(', 1453: 'gf100_gr_init_ctxctl(',
                                    1787: 'func->fecs.ucode == NULL'},
    NOUVEAU_GK20A: {219: 'gk20a_gr_init('}, NOUVEAU / 'subdev_pmu_gk20a.c': {184: 'gk20a_pmu_init('},
    LATEST / 'falcon_gk20a.c': {53: 'gk20a_falcon_copy_from_imem('}, LATEST / 'falcon_gk20a_fusa.c': {57: 'gk20a_is_falcon_cpu_halted(', 401: 'gk20a_falcon_copy_from_dmem('},
    STOCK / 'pmu_gk20a.c': {629: 'pmu_copy_from_dmem('}}

FECS, GPCCS, GPCCS_ALONE = 0x409000, 0x41a000, 0x502000        # the last one is the GPCCS of GPC 0, the one before all of them at once
# region of the file, what it is, processor, port (control register), Chinese; in the order of the stock code
PARTS = ((2, 'data', GPCCS, 0x1c0, 'GPCCS 的数据'), (0, 'data', FECS, 0x1c0, 'FECS 的数据'), (3, 'code', GPCCS, 0x180, 'GPCCS 的程序'), (1, 'code', FECS, 0x180, 'FECS 的程序'))
LIST = 6                                # region with the register values
SAVED = {'graphics': (8, 9, 10, 19), 'zcull': (11,), 'counters': (12, 13, 14, 20)}      # regions that list the registers a context keeps, 12 bytes each; one GPC, one TPC
SIZES = {'fecs': 0x40, 'gpccs': 0x20}   # code memory in units of 256 bytes; not known for this tablet, so others are tried too
OTHER_SIZES = ((0x3c, 0x20), (0x3d, 0x21), (0x80, 0x40), (0x3c, 0x40))

HARNESS = r'''
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;

/* The registers that answer. The answers are made up; only what the driver does with them is of interest. */
static const char *stuck = "";		/* the wait that never ends */
static int late;			/* how often every other wait finds nothing */
static u32 mc_enable = 0xe031012c, gpfifo, power, reset_ctl, mailbox, answer, fecs_size, gpccs_size;
static int power_left, scrub_left, idle_left, mail_left;
static const char *expected;		/* what the mailbox is waited for */
static bool pending(int *left, const char *what)
{
	return !strcmp(stuck, what) || (*left)-- > 0;
}
static u32 load(u32 r)
{
	u32 v = 0;

	switch (r) {
	case 0x000200:
		v = mc_enable;
		break;
	case 0x400500:
		v = gpfifo;
		break;
	case 0x404170:
		if (power & 0x10 && !pending(&power_left, "power"))
			power &= ~0x10u;
		v = power;
		break;
	case 0x409614:
		v = reset_ctl;
		break;
	case 0x40910c:
	case 0x41a10c:
		v = pending(&scrub_left, "scrub") ? 6 : 0;
		break;
	case 0x409620:
		v = fecs_size;
		break;
	case 0x502620:
		v = gpccs_size;
		break;
	case 0x40060c:
		v = pending(&idle_left, "idle");
		break;
	case 0x409800:
		if (expected && !pending(&mail_left, expected)) {
			mailbox |= answer;
			expected = NULL;
		}
		v = mailbox;
		break;
	}
	printf("R %06x %08x\n", r, v);
	return v;
}
static void store(u32 r, u32 v)
{
	printf("W %06x %08x\n", r, v);
	switch (r) {
	case 0x000200:
		if (!(mc_enable & 0x1000) && v & 0x1000)
			scrub_left = idle_left = late;
		mc_enable = v;
		break;
	case 0x400500:
		gpfifo = v;
		break;
	case 0x404170:
		power = v;
		power_left = late;
		break;
	case 0x409614:
		reset_ctl = v;
		break;
	case 0x409840:
		mailbox &= ~v;
		break;
	case 0x409100:
		expected = "ready";
		answer = 1;
		mail_left = late;
		break;
	case 0x409504:
		if (v == 0x21)			/* the watchdog is set without an answer */
			break;
		expected = "question";
		answer = 0x1000 * v;
		mail_left = late;
		break;
	}
}
#define PART(name, call) do { int result; printf("# %s\n", name); result = call; printf("= %d\n", result); } while (0)
static u8 *whole_file(const char *name)
{
	FILE *f = fopen(name, "rb");
	u8 *file = calloc(1, 1 << 20);

	if (!f || !fread(file, 1, 1 << 20, f))
		exit(5);
	fclose(f);
	return file;
}
'''

STOCK_C = r'''
/* The little of Linux the stock code needs. */
#define GFP_KERNEL 0
#define kzalloc(n, f) calloc(1, (n))
#define kfree(p) free(p)
struct mutex { int unused; };
#define mutex_init(m) ((void)(m))
#define mutex_lock(m) ((void)(m))
#define mutex_unlock(m) ((void)(m))
#define spin_lock(x) ((void)(x))
#define spin_unlock(x) ((void)(x))
#define min_t(t, a, b) ((t)(a) < (t)(b) ? (t)(a) : (t)(b))
#define BUG_ON(x) do { if (x) exit(6); } while (0)
#define WARN_ON(x) ((void)(x))
#define MAX_SCHEDULE_TIMEOUT LONG_MAX
#define msecs_to_jiffies(n) (n)
#define jiffies (slept / 1000)
#define time_before(a, b) ((long)((a) - (b)) < 0)
#define tegra_platform_is_silicon() 1
#define tegra_platform_is_linsim() 0
#define gk20a_dbg(...) do { } while (0)
#define gk20a_dbg_fn(...) do { } while (0)
#define gk20a_dbg_info(...) do { } while (0)
#define dev_from_gk20a(g) NULL
#define gk20a_err(d, ...) complain(__VA_ARGS__)
#define gk20a_warn(d, ...) complain(__VA_ARGS__)
static unsigned long slept;			/* microseconds */
static void complain(const char *what, ...)	/* what it prints is evaluated: registers are read for it */
{
	printf("E %.*s\n", (int)strcspn(what, "\n"), what);
}
static void usleep_range(unsigned long a, unsigned long b)
{
	printf("U %lu %lu\n", a, b);
	slept += a;
}
#define udelay(n) usleep_range(n, n)
struct device;
struct firmware { const u8 *data; };
#define release_firmware(f) ((void)(f))
@TYPES@
struct gr_gk20a {
@VARS@	struct mutex fecs_mutex;
	bool initialized, skip_ucode_init;
	int netlist;
};
struct gk20a {
	int mc_enable_lock;
	bool timeouts_enabled;
	u32 gr_idle_timeout_default;
	struct { struct { bool (*is_fw_defined)(void); int (*get_netlist_name)(int index, char *name); } gr_ctx; } ops;
	struct gr_gk20a gr;
};
#define gk20a_readl(g, r) ((void)(g), load(r))
#define gk20a_writel(g, r, v) ((void)(g), store(r, v))
static struct firmware netlist;
static const struct firmware *gk20a_request_firmware(struct gk20a *g, const char *name)
{
	(void)g;
	printf("F %s\n", name);
	return strcmp(name, "NETB_img.bin") ? NULL : &netlist;
}
#define gk20a_gr_flush_channel_tlb(gr) ((void)(gr))	/* a table of the kernel, gk20a.h:517 */
#define gr_gk20a_init_ctx_vars_sim(g, gr) (exit(20), 0)
#define gr_gk20a_init_ctxsw_ucode(g) exit(21)		/* the other way, with a boot loader */
#define gr_gk20a_load_falcon_with_bootloader(g) exit(22)
@CODE@
int main(int argc, char **argv)
{
	static struct gk20a g;

	if (argc != 6)
		return 5;
	netlist.data = whole_file(argv[1]);
	fecs_size = strtoul(argv[2], NULL, 16);
	gpccs_size = strtoul(argv[3], NULL, 16);
	late = atoi(argv[4]);
	stuck = argv[5];
	g.timeouts_enabled = true;
	g.gr_idle_timeout_default = @TIMEOUT@;
	g.ops.gr_ctx.is_fw_defined = gr_gk20a_is_firmware_defined;
	g.ops.gr_ctx.get_netlist_name = gr_gk20a_get_netlist_name;
	PART("prepare", gk20a_init_gr_prepare(&g));
	PART("load", gk20a_init_gr_reset_enable_hw(&g));
	printf("S %x %x\n", g.gr.ctx_vars.golden_image_size, g.gr.ctx_vars.zcull_ctxsw_image_size);
	stuck = "";
	PART("leave", gk20a_gr_suspend(&g));
	return 0;
}
'''

# nouveau v4.9: the same work, up to where it goes on with a unit of its own
NOUVEAU_C = r'''
#define DIV_ROUND_UP(n, d) (((n) + (d) - 1) / (d))
#define vzalloc(n) calloc(1, (n))
#define vfree(p) free(p)
#define msecs_to_jiffies(n) (n)
#define jiffies (turns++)
#define time_before(a, b) ((long)((a) - (b)) < 0)
#define nvkm_error(...) printf("E error\n")
static unsigned long turns;
struct nvkm_secboot;
struct nvkm_device { struct nvkm_secboot *secboot; int chipset; };
struct nvkm_subdev { struct nvkm_device *device; };
#define nvkm_rd32(d, r) ((void)(d), load(r))
#define nvkm_wr32(d, r, v) ((void)(d), store(r, v))
#define nvkm_msec(d, ms, ...) ({ int n; printf("L %d\n", ms); for (n = 0; n < 1000; ++n) { __VA_ARGS__ } n < 1000 ? n : -ETIMEDOUT; })
#define nvkm_mc_unk260(d, v) ((void)(d))		/* does nothing on GK20A: subdev_mc_gk20a.c has no such function */
#define nvkm_secboot_is_managed(sb, falcon) ((void)(sb), 0)	/* no such unit in this GPU */
#define nvkm_secboot_reset(sb, falcon) (exit(23), 0)
#define nvkm_secboot_start(sb, falcon) exit(24)
@TYPES@
struct gf100_gr {
	struct { struct { struct nvkm_subdev subdev; } engine; } base;
	struct gf100_gr_fuc fuc409c, fuc409d, fuc41ac, fuc41ad;
	struct gf100_gr_pack *fuc_sw_nonctx;
	u32 size;
};
static u8 *file;
static struct gf100_gr_fuc part[5];	/* rounded up to whole words, as the stock code does it */
static int gf100_gr_ctor_fw(struct gf100_gr *gr, const char *name, struct gf100_gr_fuc *fuc)
{
	(void)gr;
	*fuc = part[atoi(name)];
	return 0;
}
#define gf100_gr_dtor_fw(fuc) ((void)(fuc))
@CODE@
static int begin(struct gf100_gr *gr)
{
	struct nvkm_device *device = gr->base.engine.subdev.device;
	int ret;

@BEGIN@	return 0;
}
static int load_and_start(struct gf100_gr *gr)
{
	struct nvkm_device *device = gr->base.engine.subdev.device;
	struct nvkm_secboot *sb = device->secboot;
	int ret = 0;

@LOAD@	return ret;
}
int main(int argc, char **argv)
{
	static struct nvkm_device device = { NULL, 0xea };
	static struct gf100_gr gr;

	if (argc != 13)
		return 5;
	file = whole_file(argv[1]);
	late = atoi(argv[2]);
	for (int i = 0; i < 5; ++i) {
		u32 at = strtoul(argv[3 + 2 * i], NULL, 10), size = strtoul(argv[4 + 2 * i], NULL, 10);

		part[i].data = calloc(1, size + 4);
		memcpy(part[i].data, file + at, size);
		part[i].size = (size + 3) & ~3u;
	}
	gr.base.engine.subdev.device = &device;
	gf100_gr_ctor_fw(&gr, "0", &gr.fuc409c);
	gf100_gr_ctor_fw(&gr, "1", &gr.fuc409d);
	gf100_gr_ctor_fw(&gr, "2", &gr.fuc41ac);
	gf100_gr_ctor_fw(&gr, "3", &gr.fuc41ad);
	if (gk20a_gr_av_to_init(&gr, "4", &gr.fuc_sw_nonctx))
		return 6;
	PART("begin", begin(&gr));
	PART("load", load_and_start(&gr));
	printf("# table\n");
	gf100_gr_mmio(&gr, gk110_gr_pack_mmio);
	return 0;
}
'''

# The latest nvgpu: how the words are read back.
READ_C = r'''
#define U32(x) ((u32)(x))
#define nvgpu_safe_add_u32(a, b) ((a) + (b))
#define nvgpu_safe_mult_u32(a, b) ((a) * (b))
#define nvgpu_log_fn(...) do { } while (0)
#define nvgpu_log_info(...) do { } while (0)
#define nvgpu_memcpy(to, from, n) memcpy(to, from, n)
#define nvgpu_readl(g, r) ((void)(g), load(r))
#define nvgpu_writel(g, r, v) ((void)(g), store(r, v))
struct gk20a { struct { struct { u32 (*imemc_blk_field)(u32 blk); u32 (*dmemc_blk_mask)(void); } falcon; } ops; };
struct nvgpu_falcon { struct gk20a *g; u32 flcn_base; };
@CODE@
int main(int argc, char **argv)
{
	static struct gk20a g = { { { gk20a_falcon_imemc_blk_field, gk20a_falcon_dmemc_blk_mask } } };
	static u8 to[1 << 16];

	for (int i = 1; i + 2 < argc; i += 3) {
		struct nvgpu_falcon f = { &g, strtoul(argv[i + 1], NULL, 16) };

		printf("# %s\n", argv[i]);
		if ((!strcmp(argv[i], "code") ? gk20a_falcon_copy_from_imem : gk20a_falcon_copy_from_dmem)(&f, 0, to, strtoul(argv[i + 2], NULL, 10), 0))
			return 6;
	}
	return 0;
}
'''


def blob(data):
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def load_sources():
    """Every source must be the file of its pinned commit, by its Git object number."""
    text = {}
    for tree, paths, prefix in ((step6.TREE, SOURCES, ''), (step7.NEWER_TREE, sorted(NEWER.iterdir()), 'newer/')):
        files = json.loads(tree.read_text())['files']
        for path in paths:
            data = path.read_bytes()
            if files[path.name]['blob'] != blob(data):
                fail(f'{path}: not the file of the pinned commit')
            text[prefix + path.name] = data.decode()
    if set(BLOBS) != set(NOUVEAU.iterdir()) | set(LATEST.iterdir()):
        fail('reference: other files than BLOBS names')
    for path, want in BLOBS.items():
        if blob(path.read_bytes()) != want:
            fail(f'{path}: not the file of the pinned commit')
        text[f'{path.parent.name}/{path.name}'] = path.read_text()
    text['nouveau-v4.9/' + NOUVEAU_GK20A.name] = NOUVEAU_GK20A.read_text()        # checked by ../gpu-first-command
    return text


def regions(raw):
    """{number: (offset, bytes)} of the firmware file, taken apart here and not by the stock code."""
    version, count = struct.unpack_from('<2I', raw)
    out = {}
    for i in range(count):
        number, size, offset = struct.unpack_from('<3I', raw, 8 + 12 * i)
        if number in out or offset + size > len(raw):
            fail(f'firmware file: region {number}')
        out[number] = offset, raw[offset:offset + size]
    if version or len(out) != 21:
        fail('firmware file: other header')
    return out


def words(data):
    data += bytes(-len(data) % 4)
    return [x for x, in struct.iter_unpack('<I', data)]


def stock_source(text):
    gr, grh, gk, gkh = (text[n] for n in ('gr_gk20a.c', 'gr_gk20a.h', 'gk20a.c', 'gk20a.h'))
    choice = once(re.findall(r'^#if defined\(CONFIG_GK20A_PMU\)\nstatic inline int support_gk20a_pmu\(void\)\n.*?^#endif\n', gkh, re.M | re.S), 'support_gk20a_pmu')
    engines = once(re.findall(r'^enum \{\n\tENGINE_GR_GK20A.*?^\};\n', text['fifo_gk20a.h'], re.M | re.S), 'engines')
    falcon = ''.join(re.findall(r'^#define PMU_FALCON_REG_\w+\s+\(\d+\)\n', text['pmu_gk20a.h'], re.M))
    enums = between(grh, 'WAIT_UCODE_LOOP,', '\tELCG_RUN,').rsplit('enum {', 1)[0]
    types = [*(no_includes(text[n]) for n in ('hw_mc_gk20a.h', 'hw_fifo_gk20a.h', 'hw_gr_gk20a.h')), engines, falcon,
             ''.join(re.findall(r'^#define GR_IDLE_CHECK_\w+\s.*\n', grh, re.M)), 'enum {\n' + enums, 'struct gk20a;\nstruct gr_gk20a;\n', no_includes(text['gr_ctx_gk20a.h'])]
    variables = once(re.findall(r'^\tstruct \{\n\t\tbool dynamic;\n.*?^\t\} ctx_vars;\n', grh, re.M | re.S), 'ctx_vars')
    code = [once(re.findall(r'^static inline unsigned long gk20a_get_gr_idle_timeout\(.*?^\}\n', gkh, re.M | re.S), 'gk20a_get_gr_idle_timeout'), choice,
            *(cut(gk, n) for n in ('gk20a_disable', 'gk20a_enable', 'gk20a_reset')),
            *(cut(text['gr_ctx_gk20a.c'], n) for n in ('gr_gk20a_alloc_load_netlist_u32', 'gr_gk20a_alloc_load_netlist_av', 'gr_gk20a_alloc_load_netlist_aiv',
                                                      'gr_gk20a_get_netlist_name', 'gr_gk20a_is_firmware_defined', 'gr_gk20a_init_ctx_vars_fw',
                                                      'gr_gk20a_init_ctx_vars')),
            *(cut(gr, n) for n in ('gk20a_fecs_dump_falcon_stats', 'gr_gk20a_load_falcon_dmem', 'gr_gk20a_load_falcon_imem', 'gr_gk20a_wait_idle',
                                   'gr_gk20a_ctx_reset', 'gr_gk20a_ctx_wait_ucode')),
            step7.struct(gr, 'fecs_method_op_gk20a'),
            *(cut(gr, n) for n in ('gr_gk20a_submit_fecs_method_op', 'gr_gk20a_start_falcon_ucode', 'gr_gk20a_load_ctxsw_ucode', 'gr_gk20a_init_ctx_state',
                                   'gk20a_init_gr_prepare', 'gr_gk20a_wait_mem_scrubbing', 'gk20a_init_gr_reset_enable_hw', 'gk20a_gr_suspend'))]
    out = HARNESS + STOCK_C
    for k, v in dict(TYPES='\n'.join(types), VARS=variables, CODE='\n'.join(code), TIMEOUT=str(step7.timeout())).items():
        out = out.replace(f'@{k}@', v)
    return out


def theirs(text, name):
    """The definition of one function of nouveau, whose return type stands on a line of its own."""
    return once(re.findall(r'^(?:static )?(?:void|int)\n%s\([^;{]*\)\n\{\n.*?^\}\n' % name, text, re.M | re.S), name)


def nouveau_source(text):
    gf, h, gk = (text['nouveau-v4.9/' + n] for n in ('engine_gr_gf100.c', 'engine_gr_gf100.h', 'engine_gr_gk20a.c'))
    tables = {}
    for file in sorted(text):
        if file.startswith('nouveau-v4.9/engine_gr_g'):
            for whole, name in re.findall(r'^((?:static )?const struct gf100_gr_init\n(\w+)\[\] = \{\n.*?^\};\n)', text[file], re.M | re.S):
                tables.setdefault(name, []).append(whole)
    pack = once(re.findall(r'^static const struct gf100_gr_pack\ngk110_gr_pack_mmio\[\] = \{\n.*?^\};\n', text['nouveau-v4.9/engine_gr_gk110.c'], re.M | re.S), 'gk110 pack')
    needed = list(dict.fromkeys(re.findall(r'\{ (\w+)', pack)))
    if 'unk260' in text['nouveau-v4.9/subdev_mc_gk20a.c'] or 'mc->func->unk260' not in text['nouveau-v4.9/subdev_mc_base.c']:
        fail('nouveau: nvkm_mc_unk260 does something here')
    if 'firmware' in text['nouveau-v4.9/subdev_pmu_gk20a.c']:
        fail('nouveau: the PMU of GK20A gets firmware')
    types = [*(step7.struct(h, n) for n in ('gf100_gr_fuc', 'gf100_gr_init', 'gf100_gr_pack')),
             once(re.findall(r'^#define pack_for_each_init\(.*\\\n.*\\\n.*\n', h, re.M), 'pack_for_each_init'), step7.struct(gk.replace('\nstruct gk20a_fw_av\n{', '\nstruct gk20a_fw_av {'), 'gk20a_fw_av')]
    code = [*(once(tables[n], n) for n in needed), pack, theirs(gf, 'gf100_gr_init_fw'), theirs(gf, 'gf100_gr_mmio'), theirs(gf, 'gf100_gr_wait_idle'),
            theirs(gk, 'gk20a_gr_av_to_init'), theirs(gk, 'gk20a_gr_wait_mem_scrubbing')]
    out = HARNESS + NOUVEAU_C
    for k, v in dict(TYPES='\n'.join(types), CODE='\n'.join(code), BEGIN=between(gk, '/* Clear SCC RAM */', '/* MMU debug buffer */'),
                     LOAD=between(theirs(gf, 'gf100_gr_init_ctxctl'), '/* load fuc microcode */', 'if (device->chipset >= 0xe0) {')).items():
        out = out.replace(f'@{k}@', v)
    return out


def read_source(text):
    latest = {n: text['linux-nvgpu-21d92882/' + n] for n in ('falcon_gk20a.c', 'falcon_gk20a_fusa.c', 'hw_falcon_gk20a.h')}
    fusa = latest['falcon_gk20a_fusa.c']
    code = [no_includes(latest['hw_falcon_gk20a.h']), cut(fusa, 'gk20a_falcon_dmemc_blk_mask'), cut(fusa, 'gk20a_falcon_imemc_blk_field'),
            cut(fusa, 'gk20a_falcon_copy_from_dmem'), cut(latest['falcon_gk20a.c'], 'gk20a_falcon_copy_from_imem')]
    return HARNESS + READ_C.replace('@CODE@', '\n'.join(code))


def compile_all(folder, text):
    """{'stock', 'with PMU', 'nouveau', 'read'}: programs."""
    folder = Path(folder)
    for name, source in (('stock', stock_source), ('nouveau', nouveau_source), ('read', read_source)):
        (folder / f'{name}.c').write_text(source(text))
    flags = ['gcc', '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-Wno-sign-compare', '-Wno-unused-parameter',
             '-Wno-unused-variable', '-Wno-unused-but-set-variable', '-Wno-missing-field-initializers']
    jobs = {name: [*flags, '-o', folder / name, folder / f'{name}.c'] for name in ('stock', 'nouveau', 'read')}
    jobs['with PMU'] = [*flags, '-DCONFIG_GK20A_PMU', '-o', folder / 'with PMU', folder / 'stock.c']
    running = {name: subprocess.Popen(job, stderr=subprocess.PIPE, text=True) for name, job in jobs.items()}
    for name, p in running.items():
        errors = p.communicate()[1]
        if p.returncode:
            fail(f'{name}: {errors[:3000]}')
    return {name: folder / name for name in jobs}


def run(exe, *args, code=0):
    """[(part, kind, ...)]: R and W with register and value, U with the shortest and longest wait, = with what the part returned, the rest as text."""
    p = subprocess.run([exe, *map(str, args)], capture_output=True, text=True, timeout=60)
    if p.returncode != code:
        fail(f'{exe.name} {args[1:]}: ended with {p.returncode}')
    rows, part = [], None
    for line in p.stdout.splitlines():
        kind, rest = line[0], line[2:]
        if kind == '#':
            part = rest
        elif kind in 'RW':
            rows.append((part, kind, *(int(x, 16) for x in rest.split())))
        elif kind in 'U=L':
            rows.append((part, kind, *map(int, rest.split())))
        else:
            rows.append((part, kind, rest))
    return rows


def expected(part, raw, blocks):
    """The stores of the stock code for one part of the firmware: port, words of the file, zeros; code gets a tag in front of every 64 words."""
    region, kind, base, port, _ = part
    data, out = words(raw[region][1]), [(base + port, 0x01000000)]
    if kind == 'data':
        return out + [(base + port + 4, w) for w in data]
    end = 4 * len(data)
    end += 256 - end % 256 + 256                    # to the end of the block, and one block more, but not past the end of the memory
    data += [0] * (min(blocks * 256, end) // 4 - len(data))
    for i, w in enumerate(data):
        if i % 64 == 0:
            out.append((base + port + 8, i // 64))
        out.append((base + port + 4, w))
    return out


NAMES = [*(f'A{n}' for n in range(1, 9)), *(f'D{n}' for n in range(1, 5)), *(f'V{n}' for n in range(1, 6)), *(f'W{n}' for n in range(1, 4)),
         *(f'X{n}' for n in range(1, 10))]


def labelled(rows, raw, sizes):
    """The loading in the order of the stock code: [(label or None, row)]; A8, the list, and D1 to D4, the firmware, are one entry each."""
    rows = [r for r in rows if r[0] == 'load' and r[1] in 'RWU']
    pairs = list(struct.iter_unpack('<2I', raw[LIST][1]))
    bulk = {'A8': pairs, **{f'D{n}': expected(p, raw, sizes['fecs' if p[2] == FECS else 'gpccs']) for n, p in enumerate(PARTS, 1)}}
    out, i, names = [], 0, iter(NAMES)
    while i < len(rows):
        if rows[i][1] != 'W':
            out.append((None, rows[i]))
            i += 1
            continue
        label = next(names)
        want = bulk.get(label, [rows[i][2:]])
        got = rows[i:i + len(want)]
        if any(r[1] != 'W' for r in got) or [r[2:] for r in got] != want:
            fail(f'{label}: the stock code stores something else')
        out.append((label, ('load', 'bulk', want) if label in bulk else rows[i]))
        i += len(want)
    if next(names, None):
        fail('fewer stores than expected')
    return out


def memories(stores):
    """What the memories of the two processors hold after these stores, by the meaning of their ports: {(processor, 'data' | 'code' | 'tag'): {offset or block: word}}."""
    at, held = {}, {}
    for reg, v in stores:
        for base in (FECS, GPCCS):
            port = reg - base
            if port in (0x180, 0x1c0):              # offset in bits 15:2, bit 24: go on by itself after every store
                if v & ~0x0100fffc:
                    fail(f'port {reg:06x}: {v:08x}')
                at[base, port] = [v & 0xfffc, v >> 24 & 1]
            elif port in (0x184, 0x1c4):
                where = at[base, port - 4]
                held.setdefault((base, 'code' if port == 0x184 else 'data'), {})[where[0]] = v
                where[0] += 4 * where[1]
            elif port == 0x188:
                held.setdefault((base, 'tag'), {})[at[base, 0x180][0] >> 8] = v
    return held


def firmware_arguments(raw):
    """Offsets and sizes for the nouveau program: code and data of FECS, code and data of GPCCS, the list."""
    return [x for n in (1, 0, 3, 2, LIST) for x in (raw[n][0], len(raw[n][1]))]


def against_nouveau(exe, raw, stock):
    rows = run(exe, FIRMWARE, 0, *firmware_arguments(raw))
    stores = {p: [r[2:] for r in rows if r[0] == p and r[1] == 'W'] for p in ('begin', 'load', 'table')}
    pairs = next(r[2] for label, r in stock if label == 'A8')
    single = {label: r[2:] for label, r in stock if label and r[1] == 'W'}
    if stores['begin'] != [single['A7'], *pairs]:
        fail('nouveau: other stores before the firmware')
    loads = lambda part, rs: [r[2] for r in rs if r[0] == part and r[1] == 'R']
    if loads('begin', rows) != [0x40910c, 0x41a10c, 0x400700, 0x000200, 0x002640, 0x40060c]:
        fail('nouveau: other loads before the firmware')
    start = stores['load'].index(single['V1'])
    if stores['load'][start:] != [single[n] for n in NAMES if n[0] in 'VWX']:
        fail('nouveau: starts the processors or asks in another way')
    mine = memories([s for label, r in stock if label and label[0] == 'D' for s in r[2]])
    other = memories(stores['load'][:start])
    if set(mine) != set(other) or len(mine) != 6:
        fail('nouveau: other memories')
    more = {}
    for k in mine:
        if any(mine[k].get(at) != v for at, v in other[k].items()):
            fail(f'nouveau: other contents in {k}')
        extra = {at: v for at, v in mine[k].items() if at not in other[k]}
        if k[1] == 'data' and extra or k[1] == 'code' and any(extra.values()):
            fail(f'nouveau: the stock code stores more in {k}')
        more[k] = len(extra)
    if [r[2] for r in rows if r[1] == 'L'] != [2000] * 6:
        fail('nouveau: other limits')
    # its own list for GK110
    table = stores['table']
    if len({a for a, _ in table}) != len(table) or len({a for a, _ in pairs}) != len(pairs):
        fail('a register comes twice in a list')
    table = dict(table)
    same, differ = (sum(1 for a, v in pairs if a in table and (table[a] == v) is want) for want in (True, False))
    return dict(first='FECS', limit_ms=2000, zero_words_less=dict(fecs=more[FECS, 'code'], gpccs=more[GPCCS, 'code']),
                gk110=dict(stores=len(table), same=same, other_value=differ, not_there=len(pairs) - same - differ))


def read_back(exe, raw):
    """How the latest nvgpu reads the four memories: one store to the port, then one load a word."""
    sizes = [('data', GPCCS_ALONE, len(words(raw[2][1]))), ('data', FECS, len(words(raw[0][1]))), ('code', GPCCS_ALONE, len(words(raw[3][1]))), ('code', FECS, len(words(raw[1][1])))]
    rows, out = run(exe, *(x for kind, base, n in sizes for x in (kind, f'{base:x}', 4 * n))), []
    for n, (kind, base, count) in enumerate(sizes, 1):
        control = base + (0x1c0 if kind == 'data' else 0x180)
        want = [('W', control, 0x02000000), *[('R', control + 4, 0)] * count]
        got, rows = rows[:len(want)], rows[len(want):]
        if [r[1:] for r in got] != want:
            fail(f'read back of D{n}: other accesses')
        out.append(dict(label=f'D{n}', control='%06x' % control, value='02000000', port='%06x' % (control + 4)))
    if rows:
        fail('read back: more accesses')
    return out


def waits(exe, sizes, normal):
    """The longest wait of the stock code in each place, and what it does when the answer never comes."""
    out, dump = {}, None
    stores = lambda rs, part='load': [r[2:] for r in rs if r[0] == part and r[1] == 'W']
    debug = lambda s: s[0] == 0x409200
    for what, register in (('power', 0x404170), ('scrub', 0x40910c), ('idle', 0x40060c), ('ready', 0x409800), ('question', 0x409800)):
        rows = run(exe, FIRMWARE, f'{sizes["fecs"]:x}', f'{sizes["gpccs"]:x}', 0, what)
        slept, at = 0, None
        for i, r in enumerate(rows):
            if r[0] != 'load':
                continue
            if r[1] == 'W':
                slept = 0
            elif r[1] == 'U':
                slept += r[2]
            elif r[1] == 'E':
                at = i
                break
        after = [r for r in rows[at + 1:] if r[0] == 'load']
        done = stores(rows)
        goes_on = [s for s in done if not debug(s)] == stores(normal)
        if not goes_on and [s for s in stores(after) if not debug(s)]:
            fail(f'{what}: the stock code goes on somewhere else')
        if [r[2] for r in rows if r[1] == '='] != [0, 0, 0] or stores(rows, 'leave') != stores(normal, 'leave'):
            fail(f'{what}: the stock code reports the error, or leaves in another way')
        us = slept // 10000000 * 10000000 or slept                  # the last wait ends a little after the limit
        out[what] = dict(register='%06x' % register, us=us, message=rows[at][2], then='goes on' if goes_on else 'gives up', stores_before=len([s for s in done if not debug(s)]))
        if what == 'ready':                                         # what it records then
            dump, seen = [], None
            for r in after:
                if r[1] == 'W':
                    seen = r[3]
                elif r[1] == 'R':
                    dump.append(dict(register='%06x' % r[2], **(dict(after='%08x' % seen) if r[2] == 0x40920c else {})))
    return out, dump


def same_functions(text):
    """The newer nvgpu for the same GPU still has these functions of the stock code, word for word."""
    names = ('gr_gk20a_load_falcon_dmem', 'gr_gk20a_load_falcon_imem', 'gr_gk20a_start_falcon_ucode', 'gr_gk20a_wait_mem_scrubbing')
    for n in names:
        if cut(text['gr_gk20a.c'], n) != cut(text['newer/gr_gk20a.c'], n):
            fail(f'{n}: the newer driver has another one')
    if 'g->gr.ctx_vars.regs_base_index' not in text['newer/gr_ctx_gk20a.c'] or 'use_dma_for_fw_bootstrap = true;' not in text['newer/gr_ctx_gk20a.c']:
        fail('newer driver: the other way is not its own choice')
    return names


def against_step_7(rows):
    """P1 to P3 and Q1 to Q9 are those of step 7, with the loads and waits between them."""
    seven = json.loads(STEP7_DATA.read_text())['accesses']
    letter = dict(store='W', load='R', wait='U')
    for part, there in (('prepare', 'graphics'), ('leave', 'leave')):
        want = [(letter[r['kind']], int(r['offset'], 16) if 'offset' in r else r['us'], int(r['set'], 16) if 'set' in r else None) for r in seven if r['part'] == there]
        got = [(r[1], r[2], r[3] if r[1] == 'W' else None) for r in rows if r[0] == part and r[1] in 'RWU']
        if want != got:
            fail(f'{part}: not the accesses of step 7')


def step_7_files():
    """The files step 7 is derived from are the ones its README lists."""
    rows = re.findall(r'^\| `([^`]+)` \| `([0-9a-f]{64})` \|$', (FIRST / 'README.md').read_text(), re.M)
    wrong = [f for f, want in rows if sha((FIRST / f).read_bytes()) != want]
    if wrong or len(rows) < 60:
        fail(f'files of step 7 changed: {wrong}')
    return {(FIRST / f).resolve() for f, _ in rows}


def fresh():
    """The stock code run now: (labelled loading, all rows, regions of the file, names of the registers, what is found besides, lines to print)."""
    text = load_sources()
    if sha(FIRMWARE.read_bytes()) != FIRMWARE_SHA:
        fail('not the firmware file of this tablet')
    raw = regions(FIRMWARE.read_bytes())
    if '\nCONFIG_GK20A_PMU=y\n' not in CONFIG.read_text():
        fail('kernel configuration')
    hw = text['hw_proj_gk20a.h']
    shared, alone = (int(once(re.findall(r'%s\(void\)\s*\{\s*return (0x[0-9a-f]+);' % n, hw), n), 16) for n in ('proj_gpc_shared_base_v', 'proj_gpc_base_v'))
    if GPCCS - shared + alone != GPCCS_ALONE or 'gf100_gr_ctxctl_debug_unit(gr, 0x502000 + (gpc * 0x8000));' not in text['nouveau-v4.9/engine_gr_gf100.c']:
        fail('address of the GPCCS of GPC 0')
    with tempfile.TemporaryDirectory() as folder:
        exe = compile_all(folder, text)
        go = lambda fecs, gpccs, late=0, stuck='', program='stock', code=0: run(exe[program], FIRMWARE, f'{fecs:x}', f'{gpccs:x}', late, stuck, code=code)
        rows = go(*SIZES.values())
        stock = labelled(rows, raw, SIZES)
        count = lambda labels: sum(len(r[2]) if r[1] == 'bulk' else 1 for label, r in labels if label)
        stores = {tuple(SIZES.values()): count(stock)}
        for fecs, gpccs in OTHER_SIZES:                             # the sizes of the code memories decide only how many zeros follow
            stores[fecs, gpccs] = count(labelled(go(fecs, gpccs), raw, dict(fecs=fecs, gpccs=gpccs)))
        only = lambda rs: [r for r in rs if r[1] == 'W']
        if only(go(*SIZES.values(), late=3)) != only(rows):
            fail('the stores depend on how long an answer takes')
        go(*SIZES.values(), program='with PMU', code=21)            # what the configuration of this tablet does: it takes the other way
        found = dict(stores=[dict(fecs_blocks=f, gpccs_blocks=g, stores=n) for (f, g), n in sorted(stores.items())], nouveau=against_nouveau(exe['nouveau'], raw, stock), read_back=read_back(exe['read'], raw))
        found['longest_waits'], found['timeout_dump'] = waits(exe['stock'], SIZES, rows)
    against_step_7(rows)
    used = {r[2] for _, r in stock if r[1] in 'RW'} | {int(d['register'], 16) for d in found['timeout_dump']} | {0x409200}
    name = step7.register(text, sorted(used))
    pairs = next(r[2] for label, r in stock if label == 'A8')
    if any(not 0x400000 <= a < 0x420000 for a, _ in pairs):
        fail('the list leaves the graphics unit')
    n = found['nouveau']['gk110']
    held = memories([s for label, r in stock if label and label[0] == 'D' for s in r[2]])
    for region, kind, base, _, chinese in PARTS:
        data = words(raw[region][1])
        got = held[base, 'code' if kind == 'code' else 'data']
        if [got.get(4 * i) for i in range(len(data))] != data or any(v for at, v in got.items() if at >= 4 * len(data)) or sorted(got) != [4 * i for i in range(len(got))]:
            fail(f'{chinese}: the memory does not hold the words of the file')
        if kind == 'code' and held[base, 'tag'] != {i: i for i in range(len(got) // 64)}:
            fail(f'{chinese}: tags')
    notes = [f'firmware: {len(raw)} regions; {sum(len(words(raw[p[0]][1])) for p in PARTS)} words of code and data end up where they belong, in both processors, with {len(OTHER_SIZES) + 1} pairs of memory sizes',
             'before the firmware and at the end: the accesses of step 7, P1 to P3 and Q1 to Q9',
             f'nouveau v4.9 leaves the same words in both processors, starts them and asks in the same way; it stores {found["nouveau"]["zero_words_less"]["fecs"]} zeros less behind the code of FECS',
             f'the list: {len(pairs)} registers, all in the graphics unit; nouveau\'s list for GK110 has {n["same"]} of them with the same value, {n["other_value"]} with another, {n["not_there"]} not',
             f'the newer nvgpu has the same {len(same_functions(text))} functions, word for word; the latest one shows how to read the memories back',
             'with the kernel configuration of this tablet the stock code takes the other way, with a boot loader',
             f'{len(step_7_files())} files step 7 is derived from are unchanged']
    return stock, rows, raw, name, found, notes


def blocks_of(part, raw):
    """How many blocks of 256 bytes the code takes, and at most, with the block of zeros behind it."""
    n = -(-len(raw[part[0]][1]) // 256)
    return n, n + 1


def tables(stock, raw, name, found):
    out = [f'| {label} | `{name[r[2]]}` | `0x{r[2]:06x}` | `{r[3]:08x}` |' for label, r in stock if label and r[1] == 'W']
    offset, data = raw[LIST]
    out += ['', f'| A8 | 寄存器初值 | {offset} | {len(data)} | {len(data) // 8} 对 | `{sha(data)}` |']
    for n, part in enumerate(PARTS, 1):
        offset, data = raw[part[0]]
        out.append(f'| D{n} | {part[4]} | {offset} | {len(data)} | {len(words(data))} 字 | `{sha(data)}` |')
    out.append('')
    for n, part in enumerate(PARTS, 1):
        base, port = part[2], part[3]
        count, zeros = len(words(raw[part[0]][1])), '无'
        tag = '无'
        if part[1] == 'code':
            few, many = blocks_of(part, raw)
            zeros, tag = f'{64 * few - count} 或 {64 * many - count}', f'`0x{base + port + 8:06x}`'
        out.append(f'| D{n} | `0x{base + port:06x}` | `01000000` | {tag} | `0x{base + port + 4:06x}` | {count} | {zeros} |')
    out.append('')
    out += [f'| {r["label"]} | `0x{r["control"]}` | `{r["value"]}` | `0x{r["port"]}` |' for r in found['read_back']]
    out.append('')
    chinese = dict(power='GPU 答应改时钟的方式', scrub='处理器的内存清零', idle='图形单元空闲', ready='固件说"准备好了"', question='固件回答一个问题')
    then = {'goes on': '报错，接着做', 'gives up': '报错，不再往下写'}
    for what, w in found['longest_waits'].items():
        limit = f'{w["us"] // 1000000} 秒' if w['us'] >= 1000000 else f'{w["us"]} 微秒'
        out.append(f'| {chinese[what]} | `0x{w["register"]}` | {limit} | {then[w["then"]]} |')
    out.append('')
    seen = dict.fromkeys(d['register'] for d in found['timeout_dump'] if 'after' not in d)
    out.append('、'.join(f'`0x{r}`' for r in seen))
    return out


def least(raw):
    """Bytes the listed registers alone need in each kind of context: an answer below that cannot be a size."""
    return {what: 4 * sum(len(raw[n][1]) // 12 for n in numbers) for what, numbers in SAVED.items()}


def phrases(raw, found):
    """Numbers README.md gives in its text."""
    pairs = [a for a, _ in struct.iter_unpack('<2I', raw[LIST][1])]
    counts, n = [d['stores'] for d in found['stores']], found['nouveau']['gk110']
    data = sum(len(words(raw[p[0]][1])) for p in PARTS if p[1] == 'data')
    few, many = (data + 64 * sum(blocks_of(p, raw)[i] for p in PARTS if p[1] == 'code') for i in (0, 1))
    fecs, gpccs = (next(blocks_of(p, raw)[0] for p in PARTS if p[1] == 'code' and p[2] == base) for base in (FECS, GPCCS))
    leave = [int(r['offset'], 16) for r in json.loads(STEP7_DATA.read_text())['accesses'] if r['part'] == 'leave' and r['kind'] == 'store']
    before = [f'Q{i}' for i, a in enumerate(leave, 1) if a in pairs]
    return [f'{FIRMWARE.stat().st_size:,} 字节', f'{len(raw)} 段', f'{sum(len(words(raw[p[0]][1])) for p in PARTS):,} 个字',
            f'{sum(len(raw[p[0]][1]) for p in PARTS) + len(raw[LIST][1]):,} 字节', f'{min(counts):,} 到 {max(counts):,} 次', f'{few:,} 到 {many:,} 个字',
            f'{len(pairs)} 条', f'{len(before)} 个以前写过（第七步的 {"、".join(before)}）', f'{len(pairs) - len(before)} 个从来没有写过',
            f'{n["same"]} 条', f'{n["other_value"]} 条', f'{n["not_there"]} 条',
            ' / '.join(f'{n:,}' for n in least(raw).values()) + ' 字节', f'FECS 至少 {fecs} 块，GPCCS 至少 {gpccs} 块', f'{sum("after" not in d for d in found["timeout_dump"])} 个寄存器']


def as_json(stock, rows, raw, name, found):
    out = []
    for label, r in [*((None, r) for r in rows if r[0] == 'prepare'), *stock, *((None, r) for r in rows if r[0] == 'leave')]:
        d = dict(part=r[0])
        if r[1] == 'bulk':
            d.update(kind='list' if label == 'A8' else 'block', label=label, stores=len(r[2]))
        elif r[1] == 'W':
            d.update(kind='store', **(dict(label=label) if label else {}), offset='%06x' % r[2], register=name.get(r[2]), value='%08x' % r[3])
        elif r[1] == 'R':
            d.update(kind='load', offset='%06x' % r[2], register=name.get(r[2]))
        elif r[1] == 'U':
            d.update(kind='wait', us=r[2])
        else:
            continue
        if 'register' in d and d['register'] is None:
            del d['register']                                       # P and Q are named in ../gpu-first-command/stock-sequence.json
        out.append(d)
    pairs = [a for a, _ in struct.iter_unpack('<2I', raw[LIST][1])]
    parts = [dict(label='A8', region=LIST, offset=raw[LIST][0], bytes=len(raw[LIST][1]), stores=len(pairs), sha256=sha(raw[LIST][1]))]
    for n, part in enumerate(PARTS, 1):
        region, kind, base, port, _ = part
        d = dict(label=f'D{n}', region=region, offset=raw[region][0], bytes=len(raw[region][1]), words=len(words(raw[region][1])), processor='FECS' if base == FECS else 'GPCCS',
                 memory=kind, control='%06x' % (base + port), value='01000000', port='%06x' % (base + port + 4), sha256=sha(raw[region][1]))
        if kind == 'code':
            few, many = blocks_of(part, raw)
            d.update(tag='%06x' % (base + port + 8), tag_every=64, blocks=few, blocks_if_there_is_room=many)
        parts.append(d)
    return json.dumps(dict(
        format='mocha-gpu-graphics-firmware-stock-sequence-1',
        meaning='every access of the stock code from the switch-on of the graphics unit to its switch-off, on the way without a boot loader, with answers that come at once; '
                'the firmware itself is not in here: only where it stands in the file, where it goes, its size and its hash',
        commit='8e2ed51f321777d3e1f21d9d72effaa9420ddd4e', firmware=dict(file=FIRMWARE.name, bytes=FIRMWARE.stat().st_size, sha256=FIRMWARE_SHA),
        code_memory_blocks=dict(assumed=SIZES), least_context_bytes=least(raw), parts=parts, accesses=out, **found), indent=1) + '\n'


def cited(readme):
    """Every line README.md names is there and holds what CITED says."""
    wrong = [f'{p.name}:{n}' for p, lines in CITED.items() for n, what in lines.items() if what not in p.read_text().split('\n')[n - 1]]
    names, known = set(re.findall(r'\b([\w.]+(?:\.(?:c|h|txt)|_defconfig)):(\d+)', readme)), {(p.name, str(n)) for p, lines in CITED.items() for n in lines}
    if wrong or names != known:
        fail(f'lines named in README.md: wrong {wrong}, not known {sorted(names - known)}, not named {sorted(known - names)}')
    return len(known)


def readme_check(lines, numbers):
    readme = (HERE / 'README.md').read_text()
    lines = [x for x in lines if x]
    missing = [x for x in lines if sum(row.startswith(x) for row in readme.splitlines()) != 1] + [x for x in numbers if x not in readme]
    extra = [x for x in re.findall(r'^\| [ADVWX]\d \| .*$', readme, re.M) if not any(x.startswith(y) for y in lines)]
    if missing or extra:
        fail('README tables differ:\n' + '\n'.join(missing + extra))
    hashes = re.findall(r'^\| `([^`]+)` \| `([0-9a-f]{64})` \|$', readme, re.M)
    wrong = [f for f, want in hashes if sha((HERE / f).read_bytes()) != want]
    listed = {(HERE / f).resolve() for f, _ in hashes}
    used = {p.resolve() for p in (Path(__file__), DATA, STEP7_DATA, FIRST / 'stock_sequence.py', FIRST / 'README.md', FIRMWARE, CONFIG, *SOURCES, step6.TREE, step7.NEWER_TREE,
                                  NOUVEAU_GK20A, *(p for p in REF.rglob('*') if p.is_file()), *CITED)} - step_7_files()
    if wrong or used - listed or len(listed) != len(hashes):
        fail(f'README hashes: wrong {wrong}, missing {sorted(map(str, used - listed))}, {len(hashes) - len(listed)} twice')
    return len(hashes)


def main():
    ap = argparse.ArgumentParser()
    for option in ('--json', '--check'):
        ap.add_argument(option, action='store_true')
    a = ap.parse_args()
    stock, rows, raw, name, found, notes = fresh()
    lines, data = tables(stock, raw, name, found), as_json(stock, rows, raw, name, found)
    if a.json:
        print(data, end='')
        return
    if a.check:
        if DATA.read_text() != data:
            fail('stock-sequence.json differs')
        notes.append(f'README.md: tables, {readme_check(lines, phrases(raw, found))} hashes and {cited((HERE / "README.md").read_text())} named lines agree')
    else:
        print('\n'.join([*lines, '', *phrases(raw, found), '']))
    print('\n'.join(notes))
    print(f'OK: {sum(len(r[2]) if r[1] == "bulk" else 1 for label, r in stock if label)} register stores for the loading, {sum(len(words(raw[p[0]][1])) for p in PARTS)} words of firmware')


if __name__ == '__main__':
    main()

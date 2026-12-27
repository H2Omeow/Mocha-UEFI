#!/usr/bin/python3 -B
"""The graphics unit's setup, ours against NVIDIA's: does ../hw write what the stock kernel writes?

Host only. The stock functions are cut out of the pinned kernel sources word for word (MiPadLinux/android_kernel_xiaomi_mocha
at 8e2ed51f) and compiled with the host compiler; so is ../hw. Both run against registers that only record (world.h), with the
tablet's own firmware file and the same places in memory. Then every register write is compared, in its order, and every word
of the memory that the graphics unit reads: the context image, the patch buffer, the instance block, the access map. Last, the
layouts of pages that ../km/memory.c puts in the place of compressed ones, against the stock table.

Nothing of the firmware is printed: a difference in it shows as a place and two hashes.

  stock.py            what was compared, and OK or the first difference
  stock.py --json     the same as data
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
DRIVER = HERE.parent
R7 = DRIVER.parent
ROOT = R7.parent
SOURCES = ROOT / '.deps/gk20a-format-8e2ed51f/sources'
FIRMWARE = ROOT / '.deps/gk20a-format-8e2ed51f/stock/NETB_img.bin'
CC = 'cc'
FOLDERS = [R7 / f / 'reference' for f in ('gpu-first-command', 'gpu-fifo-enable', 'gpu-memory-path', 'gpu-idle-state', 'gpu-priv-ring')]
INCLUDES = [DRIVER / 'reference', *FOLDERS]
PINS = {        # SHA-256 of everything that stock functions are cut from
    SOURCES / 'gr_gk20a.c':
        'c5edd46b19d8e43ebd83bfa633283ae903665e724e135727398630732c77c006',
    SOURCES / 'gr_gk20a.h':
        '8a79bb2b090204c7878057fb11724e9a1f8b4e522f254c5b77b74f082b5ae150',
    SOURCES / 'gr_ctx_gk20a.c':
        '534ca18de571a5e34c172173f0d2de35746bc19b01dd02bc61268a17968e272d',
    SOURCES / 'gr_ctx_gk20a.h':
        'c4637d3c0531fe4c5f96fcf97672de8b41074f7e2edc674b3514187ab60f4d2e',
    SOURCES / 'gk20a.c':
        'e04e7602cd9a1e4f92820e4ee8a502f638f88a2fdcf4fddcb9b55b0856ad95b5',
    SOURCES / 'pmu_gk20a.h':
        '36bbccd18a0bff154d2b24b6943634de704f20150c51e992b0731fffd930beb5',
    R7 / 'gpu-memory-path/reference/ltc_common.c':
        '64f4c54e2e230a7d7bb8323ccc7414565385ff6bb4a11433c4adee990c2df2c4',
    R7 / 'gpu-memory-path/reference/ltc_gk20a.c':
        '0ac625e1e88ec3290f072fea21034382c35283ca72d0296752378beac02a66f6',
    R7 / 'gpu-memory-path/reference/gk20a_gating_reglist.c':
        '6dd8f9e157662e291611fbc0d0df95dab819154e0f7cbc6f1974b5f87c5e0f53',
    R7 / 'gpu-memory-path/reference/kind_gk20a.c':
        '5c9392210b3579aebeef75eb55432c2dd4563cf46d3bc1ee7dff15d94dc5f2ed',
    R7 / 'gpu-memory-path/reference/kind_gk20a.h':
        'a040605f5b2001ea46f48314a5e24d53875cbc8cd08117815c47d6b37f728b2e',
    R7 / 'gpu-fifo-enable/reference/mm_gk20a.c':
        'fd350fd569304921b5ac1c467af5e9b822451d1aa1af91b7c6d8bc966c146572',
    R7 / 'gpu-fifo-enable/reference/gk20a.h':
        '2fda74dcbca50a9d5c11d70bc41719f228a94bd42a05215d7bf13ba97a7d09fd',
}
FROM_GR = '''gk20a_fecs_dump_falcon_stats gr_gk20a_load_falcon_dmem gr_gk20a_load_falcon_imem gr_gk20a_wait_idle gr_gk20a_wait_fe_idle
gr_gk20a_ctx_reset gr_gk20a_ctx_wait_ucode gr_gk20a_submit_fecs_method_op gr_gk20a_start_falcon_ucode gr_gk20a_load_ctxsw_ucode
gr_gk20a_init_ctx_state gk20a_init_gr_prepare gr_gk20a_wait_mem_scrubbing gk20a_init_gr_reset_enable_hw gr_gk20a_ctx_patch_write_begin
gr_gk20a_ctx_patch_write_end gr_gk20a_ctx_patch_write gr_gk20a_fecs_ctx_bind_channel gr_gk20a_commit_inst
gr_gk20a_commit_global_ctx_buffers gr_gk20a_commit_global_attrib_cb gr_gk20a_commit_global_bundle_cb gr_gk20a_commit_global_cb_manager
gr_gk20a_commit_global_pagepool gr_gk20a_commit_global_timeslice gr_gk20a_setup_rop_mapping count_bits clear_count_bits
gr_gk20a_setup_alpha_beta_tables gr_gk20a_ctx_state_floorsweep gr_gk20a_fecs_ctx_image_save gk20a_init_sw_bundle
gr_gk20a_init_golden_ctx_image gr_gk20a_load_golden_ctx_image gr_gk20a_alloc_global_ctx_buffers gr_gk20a_map_global_ctx_buffers
gr_gk20a_alloc_channel_gr_ctx gr_gk20a_alloc_channel_patch_ctx gr_gk20a_is_valid_class gk20a_alloc_obj_ctx gr_gk20a_init_gr_config
gr_gk20a_init_mmu_sw gr_gk20a_init_map_tiles gr_gk20a_init_zcull gr_gk20a_bundle_cb_defaults gr_gk20a_cb_size_default
gr_gk20a_calc_global_ctx_buffer_size gr_gk20a_add_zbc_color gr_gk20a_add_zbc_depth gr_gk20a_add_zbc
gr_gk20a_load_zbc_table gr_gk20a_load_zbc_default_table gr_gk20a_init_elcg_mode gr_gk20a_zcull_init_hw gk20a_gr_enable_gpc_exceptions
gr_gk20a_enable_hww_exceptions gr_gk20a_set_hww_esr_report_mask gr_gk20a_init_access_map gk20a_init_gr_setup_sw gk20a_init_gr_setup_hw
gk20a_gr_set_shader_exceptions gk20a_gr_set_circular_buffer_size gk20a_gr_set_alpha_circular_buffer_size gr_gk20a_handle_sw_method
gk20a_gr_suspend'''.split()
FROM_LTC = 'gk20a_ltc_set_max_ways_evict_last gk20a_ltc_set_zbc_color_entry gk20a_ltc_set_zbc_depth_entry'.split()
FROM_CTX = '''gr_gk20a_alloc_load_netlist_u32 gr_gk20a_alloc_load_netlist_av gr_gk20a_alloc_load_netlist_aiv gr_gk20a_get_netlist_name
gr_gk20a_is_firmware_defined gr_gk20a_init_ctx_vars_fw gr_gk20a_init_ctx_vars'''.split()
OPS = '''gr.bundle_cb_defaults gr.cb_size_default gr.calc_global_ctx_buffer_size gr.commit_global_attrib_cb gr.commit_global_bundle_cb
gr.commit_global_cb_manager gr.commit_global_pagepool gr.set_alpha_circular_buffer_size gr.set_circular_buffer_size
gr.enable_hww_exceptions gr.is_valid_class gr.init_fs_state gr.set_hww_esr_report_mask gr.setup_alpha_beta_tables'''.split()

LINUX = r'''
#include <errno.h>
#include <limits.h>
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int32_t s32;
typedef u64 dma_addr_t, phys_addr_t;
/* The little of Linux that the stock code needs. */
#define GFP_KERNEL 0
#define kzalloc(n, f) calloc(1, (n) + 256)	/* the stock code reads the counts of GPCs that there are not */
#define kfree(p) free((void *)(p))
struct mutex { int unused; };
#define mutex_init(m) ((void)(m))
#define mutex_lock(m) ((void)(m))
#define mutex_unlock(m) ((void)(m))
#define spin_lock(x) ((void)(x))
#define spin_unlock(x) ((void)(x))
#define spin_lock_init(x) ((void)(x))
#define min_t(t, a, b) ((t)(a) < (t)(b) ? (t)(a) : (t)(b))
#define max_t(t, a, b) ((t)(a) > (t)(b) ? (t)(a) : (t)(b))
#define max(a, b) ((a) > (b) ? (a) : (b))
#define min(a, b) ((a) < (b) ? (a) : (b))
#define roundup(x, y) ((((x) + ((y) - 1)) / (y)) * (y))
#define DIV_ROUND_UP(n, d) (((n) + (d) - 1) / (d))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define BUG_ON(x) do { if (x) exit(6); } while (0)
#define WARN_ON(x) ((x) ? (printf("E warning\n"), 1) : 0)
#define MAX_SCHEDULE_TIMEOUT LONG_MAX
#define PAGE_SIZE 4096
#define PAGE_SHIFT 12
#define PAGE_ALIGN(n) (((n) + 4095ul) & ~4095ul)
#define PAGE_KERNEL 0
#define pgprot_dmacoherent(x) (x)
#define u64_lo32(x) ((u32)(x))
#define u64_hi32(x) ((u32)((u64)(x) >> 32))
#define msecs_to_jiffies(n) (n)
#define jiffies (slept / 1000)
#define time_before(a, b) ((long)((a) - (b)) < 0)
#define totalram_pages 0x7f000ul
#define tegra_cpu_is_asim() 0
#define tegra_platform_is_silicon() 1
#define tegra_platform_is_linsim() 0
#define gk20a_dbg(...) do { } while (0)
#define gk20a_dbg_fn(...) do { } while (0)
#define gk20a_dbg_info(...) do { } while (0)
#define dev_from_gk20a(g) NULL
#define gk20a_err(d, ...) complain(__VA_ARGS__)
#define gk20a_warn(d, ...) complain(__VA_ARGS__)
static void complain(const char *what, ...)
{
	printf("E %.*s\n", (int)strcspn(what, "\n"), what);
}
static void usleep_range(unsigned long a, unsigned long b)
{
	slept += a;
}
#define udelay(n) usleep_range(n, n)
struct device;
struct page;
struct firmware { const u8 *data; };
#define release_firmware(f) ((void)(f))
#define NV_MC_SMMU_VADDR_TRANSLATE(x) (x)
#define set_field(val, mask, field) (((val) & ~(mask)) | (field))	/* gk20a.h */
typedef int wait_queue_head_t, spinlock_t;
#define wake_up(q) ((void)(q))

/* Memory: every piece is where our side has it. */
static struct { const char *name; u64 pa, va; u32 bytes; void *cpu; u32 asked, flags; } places[] = { @PLACES@ };
enum { P_BUNDLE, P_POOL, P_ATTRIBUTE, P_GOLDEN, P_ACCESS_MAP, P_IMAGE, P_PATCH, P_INSTANCE, P_DEBUG, PLACES };
static void *memory_at(unsigned long long va)
{
	int i;

	for (i = 0; i < PLACES; ++i)
		if (places[i].va == va)
			return places[i].cpu;
	return NULL;
}
static void *give(int i, size_t size, u64 *iova)
{
	places[i].cpu = calloc(1, places[i].bytes + 65536);
	places[i].asked = size;
	*iova = places[i].pa;
	return places[i].cpu;
}
struct sg_table { void *pages; };
struct vm_gk20a;
struct platform_device;
#define NVHOST_MAP_BUFFER_FLAGS_CACHEABLE_TRUE 4
enum { gk20a_mem_flag_none, gk20a_mem_flag_read_only, gk20a_mem_flag_write_only };
static u64 gk20a_gmmu_map(struct vm_gk20a *vm, struct sg_table **sgt, u64 size, u32 flags, int rw)
{
	int i;

	for (i = 0; i < PLACES; ++i)
		if (places[i].cpu == (*sgt)->pages) {
			places[i].flags = flags;
			return places[i].va;
		}
	exit(7);
}
#define gk20a_gmmu_unmap(vm, va, size, rw) ((void)(va))
static int gk20a_get_sgtable_from_pages(struct device *d, struct sg_table **sgt, struct page **pages, u64 iova, size_t size)
{
	*sgt = calloc(1, sizeof(**sgt));
	(*sgt)->pages = pages;
	return 0;
}
#define gk20a_free_sgtable(sgt) ((void)(sgt))
#define DEFINE_DMA_ATTRS(a) int a = 0
#define dma_set_attr(n, a) ((void)(a))
static struct page **dma_alloc_attrs(struct device *d, size_t size, u64 *iova, int how, int *attrs)
{
	static int next = P_IMAGE;		/* first the context image, then the patch buffer */

	return give(next++, size, iova);
}
#define dma_free_attrs(d, size, pages, iova, attrs) ((void)(attrs))
static void *dma_zalloc_coherent(struct device *d, size_t size, u64 *iova, int how)
{
	static int second;			/* the two pages of the MMU, which lie side by side here */
	void *p = give(P_DEBUG, size, iova);

	*iova += 4096 * second++;
	return p;
}
#define dma_free_coherent(d, size, p, iova) ((void)(p))
#define vmap(pages, n, a, b) ((void *)(pages))
#define vunmap(p) ((void)(p))
#define gk20a_mem_rd32(p, w) (((u32 *)(p))[w])
#define gk20a_mem_wr32(p, w, v) ((void)(((u32 *)(p))[w] = (v)))
'''

STOCK = r'''
struct gr_ctx_buffer_desc {
	void (*destroy)(struct platform_device *, struct gr_ctx_buffer_desc *);
	struct page **pages;
	struct sg_table *sgt;
	size_t size;
	u64 iova;
};
struct mmu_desc { void *cpuva; u64 iova; size_t size; };
struct inst_desc { u64 iova; void *cpuva; phys_addr_t cpu_pa; size_t size; };
struct gr_ctx_desc { struct page **pages; u64 iova; size_t size; u64 gpu_va; };
struct patch_desc { struct page **pages; u64 iova; size_t size; void *cpu_va; u64 gpu_va; u32 data_count; };
struct pm_ctx_desc { u32 ctx_sw_mode; };
struct compbit_store_desc { int unused; };
struct gk20a_allocator { int unused; };
struct gk20a;
struct gr_gk20a;
@TYPES@
struct channel_ctx_gk20a {
	struct gr_ctx_desc gr_ctx;
	struct patch_desc patch_ctx;
	struct pm_ctx_desc pm_ctx;
	u64 global_ctx_buffer_va[NR_GLOBAL_CTX_BUF_VA], global_ctx_buffer_size[NR_GLOBAL_CTX_BUF_VA];
	bool global_ctx_buffer_mapped;
};
struct channel_gk20a {
	struct gk20a *g;
	struct vm_gk20a *vm;
	bool vpr, first_init;
	struct inst_desc inst_block;
	struct channel_ctx_gk20a ch_ctx;
	int hw_chid, num_objects;
	u32 obj_class;
};
#define gk20a_channel_as_bound(c) 1
struct nvhost_alloc_obj_ctx_args { u32 class_num; };
struct fifo_engine_info_gk20a { int unused; };
struct mm_gk20a { struct mutex l2_op_lock; };
@GR@
struct gk20a {
	int mc_enable_lock;
	bool timeouts_enabled, slcg_enabled, blcg_enabled, elcg_enabled;
	u32 gr_idle_timeout_default;
	struct platform_device *dev;
	struct mm_gk20a mm;
	struct fifo_gk20a { struct fifo_engine_info_gk20a engine_info[2]; } fifo;
	struct {
		struct { bool (*is_fw_defined)(void); int (*get_netlist_name)(int index, char *name); } gr_ctx;
		struct {
			void (*bundle_cb_defaults)(struct gk20a *), (*cb_size_default)(struct gk20a *);
			int (*calc_global_ctx_buffer_size)(struct gk20a *);
			void (*commit_global_attrib_cb)(struct gk20a *, struct channel_ctx_gk20a *, u64, bool);
			void (*commit_global_bundle_cb)(struct gk20a *, struct channel_ctx_gk20a *, u64, u64, bool);
			int (*commit_global_cb_manager)(struct gk20a *, struct channel_gk20a *, bool);
			void (*commit_global_pagepool)(struct gk20a *, struct channel_ctx_gk20a *, u64, u32, bool);
			void (*set_alpha_circular_buffer_size)(struct gk20a *, u32), (*set_circular_buffer_size)(struct gk20a *, u32);
			void (*enable_hww_exceptions)(struct gk20a *), (*set_hww_esr_report_mask)(struct gk20a *);
			bool (*is_valid_class)(struct gk20a *, u32);
			int (*init_fs_state)(struct gk20a *);
			int (*setup_alpha_beta_tables)(struct gk20a *, struct gr_gk20a *);
		} gr;
		struct {
			void (*set_max_ways_evict_last)(struct gk20a *, u32);
			void (*set_zbc_color_entry)(struct gk20a *, struct zbc_entry *, u32);
			void (*set_zbc_depth_entry)(struct gk20a *, struct zbc_entry *, u32);
			void (*init_cbc)(struct gk20a *, struct gr_gk20a *);
			int (*init_comptags)(struct gk20a *, struct gr_gk20a *);
		} ltc;
		struct { void (*slcg_gr_load_gating_prod)(struct gk20a *, bool), (*slcg_perf_load_gating_prod)(struct gk20a *, bool),
			 (*blcg_gr_load_gating_prod)(struct gk20a *, bool), (*pg_gr_load_gating_prod)(struct gk20a *, bool); } clock_gating;
	} ops;
	struct gr_gk20a gr;
};
#define gk20a_readl(g, r) ((void)(g), load(r))
#define gk20a_writel(g, r, v) ((void)(g), store(r, v))
static struct firmware netlist;
static const struct firmware *gk20a_request_firmware(struct gk20a *g, const char *name)
{
	return strcmp(name, "NETB_img.bin") ? NULL : &netlist;
}
struct gk20a_platform {
	int (*secure_alloc)(struct platform_device *, struct gr_ctx_buffer_desc *, size_t);
	struct { void (*destroy)(struct platform_device *, void *); } secure_buffer;
};
static struct gk20a_platform the_platform;
#define platform_get_drvdata(d) (&the_platform)
static int gk20a_gr_alloc_ctx_buffer(struct platform_device *pdev, struct gr_ctx_buffer_desc *desc, size_t size)
{
	static int next = P_BUNDLE;		/* bundle, page pool, attributes, golden image, access map */

	desc->pages = give(next++, size, &desc->iova);
	desc->size = size;
	return gk20a_get_sgtable_from_pages(NULL, &desc->sgt, desc->pages, desc->iova, size);
}
static void gk20a_remove_gr_support(struct gr_gk20a *gr) { exit(10); }
static void no_cbc(struct gk20a *g, struct gr_gk20a *gr) { printf("C\n"); }	/* the store for compression: not used by us */
static int no_comptags(struct gk20a *g, struct gr_gk20a *gr) { return 0; }
#define gr_gk20a_elpg_protected_call(g, f) ({ int e_ = f; e_; })	/* gk20a.h, without the PMU's power gating */
#define gr_gk20a_pmu_save_zbc(g, n) ((void)(n))	/* another processor of the GPU, which we leave alone */
#define gk20a_fifo_disable_engine_activity(g, e, w) ((void)(e), 0)
#define gk20a_fifo_enable_engine_activity(g, e) ((void)(e), 0)
#define gk20a_gr_flush_channel_tlb(gr) ((void)(gr))
#define gr_gk20a_init_ctx_vars_sim(g, gr) (exit(20), 0)
#define gr_gk20a_init_ctxsw_ucode(g) exit(21)		/* the other way, with a boot loader */
#define gr_gk20a_load_falcon_with_bootloader(g) exit(22)
static int gk20a_init_gr_setup_sw(struct gk20a *g);
@CODE@
int main(int argc, char **argv)
{
	static struct gk20a g;
	static struct channel_gk20a c;
	struct nvhost_alloc_obj_ctx_args args = { KEPLER_C };
	u32 bytes, i;
	int e;

	if (argc != 2)
		return 5;
	world();
	netlist.data = whole_file(argv[1], &bytes);
	g.timeouts_enabled = true;
	g.gr_idle_timeout_default = 3000;
	g.slcg_enabled = g.blcg_enabled = g.elcg_enabled = true;	/* platform_gk20a_tegra.c */
	g.ops.gr_ctx.is_fw_defined = gr_gk20a_is_firmware_defined;
	g.ops.gr_ctx.get_netlist_name = gr_gk20a_get_netlist_name;
@OPS@	g.ops.ltc.set_max_ways_evict_last = gk20a_ltc_set_max_ways_evict_last;
	g.ops.ltc.set_zbc_color_entry = gk20a_ltc_set_zbc_color_entry;
	g.ops.ltc.set_zbc_depth_entry = gk20a_ltc_set_zbc_depth_entry;
	g.ops.ltc.init_cbc = no_cbc;
	g.ops.ltc.init_comptags = no_comptags;
	g.ops.clock_gating.slcg_gr_load_gating_prod = gr_gk20a_slcg_gr_load_gating_prod;
	g.ops.clock_gating.slcg_perf_load_gating_prod = gr_gk20a_slcg_perf_load_gating_prod;
	g.ops.clock_gating.blcg_gr_load_gating_prod = gr_gk20a_blcg_gr_load_gating_prod;
	g.ops.clock_gating.pg_gr_load_gating_prod = gr_gk20a_pg_gr_load_gating_prod;
	PART("unit");
	e = gk20a_init_gr_prepare(&g);
	printf("= %d\n", e);
	PART("start");
	e = gk20a_init_gr_reset_enable_hw(&g);
	e |= gk20a_init_gr_setup_sw(&g);
	e |= gk20a_init_gr_setup_hw(&g);
	printf("= %d at 0\n", e);
	c.g = &g;
	c.inst_block.cpuva = instance_words = give(P_INSTANCE, 4096, &c.inst_block.iova);
	c.inst_block.cpu_pa = c.inst_block.iova;
	g.gr.ctx_vars.buffer_size = g.gr.ctx_vars.golden_image_size;
	PART("context");
	e = gk20a_alloc_obj_ctx(&c, &args);
	printf("= %d\n", e);
	for (i = 0; i < PLACES; ++i)
		printf("A %s %x %u\n", places[i].name, places[i].asked, places[i].flags);
	words("golden", places[P_GOLDEN].cpu, g.gr.ctx_vars.golden_image_size);
	words("image", places[P_IMAGE].cpu, g.gr.ctx_vars.golden_image_size);
	words("patch", places[P_PATCH].cpu, 4096);
	words("access_map", places[P_ACCESS_MAP].cpu, places[P_ACCESS_MAP].bytes);
	printf("M instance 210 %08x\nM instance 214 %08x\n", instance_words[132], instance_words[133]);
	for (i = 0; i < ARRAY_SIZE(methods); ++i) {
		PART("method");
		e = gr_gk20a_handle_sw_method(&g, 0, methods[i][0], methods[i][1] >> 2, methods[i][2]);
		printf("= %d\n", e);
	}
	PART("leave");
	e = gk20a_gr_suspend(&g);
	printf("= %d\n", e);
	return 0;
}
'''


def fail(message):
    raise SystemExit('FAIL: ' + message)


def once(found, what):
    if len(found) != 1:
        fail(f'{what}: found {len(found)} times')
    return found[0]


def cut(text, name):
    """The definition of one function, word for word."""
    kinds = r'(?:static |inline )*(?:void|int|u32|u64|bool|unsigned long)'
    return once(re.findall(r'^%s\s+%s\([^;{]*\)\n+\{\n.*?^\}\n' % (kinds, re.escape(name)), text, re.M | re.S), name)


def no_includes(text):
    return re.sub(r'^\s*#\s*include.*\n', '', text, flags=re.M)


def stock_source(places):
    read = lambda p: Path(p).read_text(errors='replace')
    gr, grh, ctx, gk = (read(SOURCES / n) for n in ('gr_gk20a.c', 'gr_gk20a.h', 'gr_ctx_gk20a.c', 'gk20a.c'))
    gate = no_includes(read(R7 / 'gpu-memory-path/reference/gk20a_gating_reglist.c'))
    ltc = read(R7 / 'gpu-memory-path/reference/ltc_common.c')
    mm = read(R7 / 'gpu-fifo-enable/reference/mm_gk20a.c')
    headers = ['hw_%s_gk20a.h' % n for n in ('mc', 'fifo', 'gr', 'proj', 'fb', 'flush', 'therm', 'ltc', 'top', 'ram', 'ctxsw_prog',
                                              'pri_ringmaster', 'pri_ringstation_sys', 'pri_ringstation_gpc', 'pri_ringstation_fbp')]
    kernel = read(R7 / 'gpu-fifo-enable/reference/gk20a.h')
    before = grh[grh.index('#define GR_IDLE_CHECK_DEFAULT'):grh.index('struct gr_gk20a {')]
    vars_ = once(re.findall(r'^struct gr_gk20a \{\n.*?^\};\n', grh, re.M | re.S), 'gr_gk20a')
    falcon = ''.join(re.findall(r'^#define PMU_FALCON_REG_\w+\s+\(\d+\)\n', read(SOURCES / 'pmu_gk20a.h'), re.M))
    engines = 'enum { ENGINE_GR_GK20A, ENGINE_CE2_GK20A, ENGINE_INVAL_GK20A };\n'
    classes = once(re.findall(r'^enum \{\n[^}]*KEPLER_C  [^}]*\};\n', kernel, re.M), 'classes')
    methods = ''.join(re.findall(r'^#define NVA(?:297|0C0)_SET_\w+\s+\w+\n', gr + grh, re.M))
    types = ''.join(f'#include "{h}"\n' for h in headers) + engines + classes + falcon + methods + \
        no_includes(read(SOURCES / 'gr_ctx_gk20a.h')) + before
    timeout = '''static inline unsigned long gk20a_get_gr_idle_timeout(struct gk20a *g)
{
	return g->timeouts_enabled ? g->gr_idle_timeout_default : MAX_SCHEDULE_TIMEOUT;
}
static inline int support_gk20a_pmu(void) { return 0; }
'''
    method_type = once(re.findall(r'^struct fecs_method_op_gk20a \{\n.*?^\};\n', gr, re.M | re.S), 'fecs_method_op_gk20a')
    allowed = once(re.findall(r'^static u32 wl_addr_gk20a\[\] = \{\n.*?^\};\n', gr, re.M | re.S), 'wl_addr')
    primes = once(re.findall(r'^static u32 prime_set\[\d+\] = \{.*?\};\n', gr, re.M | re.S), 'prime_set')
    pieces = {n: cut(gr, n) for n in FROM_GR}
    heads = ''.join(re.sub(r'\n+\{\n.*', ';\n', p, flags=re.S) for p in pieces.values())
    code = [timeout, *(cut(gk, n) for n in ('gk20a_disable', 'gk20a_enable', 'gk20a_reset')),
            *(cut(mm, n) for n in ('gk20a_mm_l2_invalidate_locked', 'gk20a_mm_l2_flush')), *(cut(ctx, n) for n in FROM_CTX),
            *(cut(ltc, n) for n in FROM_LTC), gate, method_type, allowed, primes, heads, *pieces.values()]
    ops = ''
    for op in OPS:
        name = once(re.findall(r'^\tgops->%s =\s*(\w+);' % re.escape(op), gr, re.M), op)
        ops += f'\tg.ops.{op} = {name};\n'
    out = '#include "world.h"\n' + LINUX + STOCK
    for k, v in dict(PLACES=places, TYPES=types, GR=vars_, OPS=ops, CODE='\n'.join(code)).items():
        out = out.replace(f'@{k}@', v)
    return out


def compile_(sources, exe, *flags):
    done = subprocess.run([CC, '-std=gnu11', '-O1', '-g', '-w', *(f'-I{p}' for p in [HERE, DRIVER / 'hw', *INCLUDES]), *flags,
                           *map(str, sources), '-o', str(exe)], capture_output=True, text=True)
    if done.returncode:
        fail(done.stderr[:6000])


def run(exe):
    done = subprocess.run([str(exe), str(FIRMWARE)], capture_output=True, text=True, timeout=60)
    if done.returncode:         # what it stored is not shown: the firmware is in it
        last = [l for l in done.stdout.splitlines() if l[:1] in '#=EG']
        fail(f'{exe.name} ended with {done.returncode} after {last[-4:]}')
    parts, now = [], None
    for line in done.stdout.splitlines():
        if line.startswith('# '):
            now = (line[2:], [])
            parts.append(now)
        else:
            now[1].append(line)
    return parts


def writes(lines):
    return [tuple(l.split()[1:]) for l in lines if l.startswith('W ')]


def shown(pair):
    """A register is no secret, what is written into the firmware's ports is."""
    if not pair:
        return 'nothing'
    if pair[0] in ('409184', '4091c4', '41a184', '41a1c4'):
        return f"{pair[0]} #{hashlib.sha256(pair[1].encode()).hexdigest()[:8]}"
    return ' '.join(pair)


READ_BACK = {('409180', '02000000'), ('4091c0', '02000000'), ('502180', '02000000'), ('5021c0', '02000000')}


def same(name, ours, stock):
    for i, (a, b) in enumerate(zip(ours + [()] * len(stock), stock + [()] * len(ours))):
        if a != b:
            fail(f'{name}: write {i}: ours {shown(a)}, stock {shown(b)}; before it {[shown(x) for x in ours[max(0, i - 3):i]]}')
    return len(ours)


KINDS = r'''
#include <stdio.h>
#include <stdbool.h>
#define BIT(n) (1u << (n))
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32, ULONG;
typedef unsigned long long u64, UINT64;
#include "hw_gmmu_gk20a.h"
#include "kind_gk20a.h"
%s
%s
int main(void)
{
	int k;

	gk20a_init_uncompressed_kind_map();
	gk20a_init_kind_attr();
	for (k = 0; k < 256; ++k)
		printf("%%x %%d %%d %%x %%x\n", k, gk20a_kind_is_supported(k), gk20a_kind_is_compressible(k),
		       gk20a_get_uncompressed_kind(k), Kind((UINT64)k << 32));
	return 0;
}
'''


def layouts(work):
    """Every layout that stock takes becomes what stock makes of it without compression; those that need none stay as they
    are. Two stand for lines, as 0 does: fd is lines for the display, ff none. The others must not need compression."""
    ours = once(re.findall(r'^static ULONG Kind\(.*?^\}\n', (DRIVER / 'km/memory.c').read_text(), re.M | re.S), 'Kind')
    stock = no_includes((R7 / 'gpu-memory-path/reference/kind_gk20a.c').read_text())
    (work / 'kinds.c').write_text(KINDS % (stock, ours))
    compile_([work / 'kinds.c'], work / 'kinds')
    table = [[int(x, 16) for x in l.split()] for l in subprocess.run([str(work / 'kinds')], capture_output=True, text=True,
                                                                     check=True).stdout.splitlines()]
    squeezed = {k for k, _, compressible, _, _ in table if compressible}
    count = 0
    for k, supported, compressible, plain, have in table:
        if supported:
            count += 1
            want = plain if plain != 0xff else 0 if k in (0xfd, 0xff) else k
            if have != want:
                fail(f'kind {k:02x}: ours {have:02x}, stock {want:02x}')
        if have in squeezed:
            fail(f'kind {k:02x} becomes {have:02x}, which needs compression')
    return count


def compare(work):
    for p, digest in PINS.items():
        if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            fail(f'missing or not the known file: {p}')
    compile_([HERE / 'mine.c', *sorted((DRIVER / 'hw').glob('*.c'))], work / 'mine')
    ours = run(work / 'mine')
    spots = [l.split()[1:] for _, lines in ours for l in lines if l.startswith('A ')]
    (work / 'stock.c').write_text(stock_source(', '.join('{ "%s", 0x%s, 0x%s, 0x%s }' % tuple(s[:4]) for s in spots)))
    compile_([work / 'stock.c'], work / 'stock')
    stock = run(work / 'stock')
    report = {}
    mine, theirs = dict(ours[:5]), dict(stock[:3])
    for name, lines in (*mine.items(), *theirs.items()):
        for l in lines:
            if l.startswith('E '):
                fail(f'{name}: {l}')
            if l.startswith('= ') and l.split()[1] != '0':
                fail(f'{name} ended with {l}')

    report['unit'] = same('unit', writes(mine['unit']), writes(theirs['unit']))
    a = [w for w in writes(mine['start']) if w not in READ_BACK]
    b = writes(theirs['start'])
    # the one place where we differ on purpose: where the MMU sends what it refuses
    debug = next(int(s[1], 16) for s in spots if s[0] == 'debug')
    for r, page in (('100cc8', debug), ('100ccc', debug + 4096)):
        i, j = [w[0] for w in a].index(r), [w[0] for w in b].index(r)
        if int(a[i][1], 16) != page >> 8 or int(b[j][1], 16) != page >> 16:
            fail(f'{r}: ours {a[i][1]}, stock {b[j][1]}, page {page:x}')
        a[i] = b[j]
    report['start'] = same('start', a, b)
    report['registers in start'] = len({w[0] for w in a})

    a, b = writes(mine['context']), writes(theirs['context'])
    # ours flushes once more, after the golden image was saved
    extra = [('070010', '00000001'), ('070004', '00000001')]
    at = [w[0] for w in a].index('409b00') + 1
    if a[at:at + 4] != extra + extra:
        fail(f'context: {a[at:at + 6]}')
    del a[at:at + 2]
    report['context'] = same('context', a, b)
    if [l for l in mine['context'] if l[0] == 'G'] != [l for l in theirs['context'] if l[0] == 'G']:
        fail('the golden image is not saved at the same place')

    memory = lambda lines: {tuple(l.split()[1:3]): l.split()[3] for l in lines if l.startswith('M ')}
    a, b = memory(mine['context']), memory(theirs['context'])
    # the patch buffer of the stock driver has 128 words, ours a page; what is in it has to agree
    for k in sorted(a.keys() | b.keys()):
        if a.get(k) != b.get(k):
            fail(f'memory {k}: ours {a.get(k)}, stock {b.get(k)}')
    report['words of memory'] = {n: sum(k[0] == n for k in a) for n in sorted({k[0] for k in a})}
    kinds = {}
    for (name, _, _, size, how), l in zip(spots, [l.split()[1:] for l in theirs['context'] if l.startswith('A ')]):
        asked, flags = int(l[1], 16), int(l[2])
        if l[0] != name or asked > int(size, 16) or (name not in ('instance', 'debug') and (flags == 4) != (how == '3')):
            fail(f'{name}: ours {size} kind {how}, stock {l}')
        kinds[name] = [asked, 'cached' if flags == 4 else '-']
    report['bytes that stock asks for, and how it maps them'] = kinds

    count = 0
    for (n, a), (m, b) in zip([p for p in ours if p[0] == 'method'], [p for p in stock if p[0] == 'method']):
        good = [l for l in b if l.startswith('= ')][0] == '= 0'
        if good != ([l for l in a if l.startswith('= ')][0] == '= 0'):
            fail(f'method {count}: {a[-1]} against {b[-1]}')
        w = writes(a)
        need = w[0] == ('400500', f"{int(w[0][1], 16) & ~0x10001:08x}") and (not good or (w[-2] == ('400100', '00000010') and w[-1][0] == '400500' and int(w[-1][1], 16) & 0x10001 == 0x10001))
        if not need:
            fail(f'method {count}: the unit is not stopped and let go: {w[:1]} {w[-2:]}')
        same(f'method {count}', w[1:-2] if good else w[1:], writes(b))
        count += 1
    report['software methods'] = count
    report['leave'] = same('leave', writes(ours[-1][1]), writes(stock[-1][1]))
    report['layouts of pages'] = layouts(work)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--keep', type=Path, help='leave the two programs and their sources in this folder')
    args = ap.parse_args()
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=True)
        report = compare(args.keep)
    else:
        with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-stock-') as tmp:
            report = compare(Path(tmp))
    if args.json:
        print(json.dumps(report, indent=1))
    else:
        for k, v in report.items():
            print(f'{k}: {v}')
        print('OK: the same writes in the same order, the same words in memory')


if __name__ == '__main__':
    main()

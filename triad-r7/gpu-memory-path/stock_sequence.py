#!/usr/bin/python3 -B
"""What the stock kernel writes in step 6, to the GK20A and to memory, taken from the stock code itself.

Host only. The functions are cut out of the pinned kernel sources word for word and
compiled with the host compiler against registers that only record and against host
memory that stands for the tablet's. Every register access, every word the code puts
into a table and every access through BAR1 is logged. No device is touched.

Four pieces of memory take part: the page directory, the instance block, the data and
the page table. Their addresses are chosen here, at random and many times over; which
address a value holds, and how it is shifted, is found by comparing the runs. Nothing
about the format is assumed, except in walk() below: that is my own reading of the
format, used only to answer the BAR1 accesses of the stock self-test.

The code is built three ways: as this tablet's kernel is configured (SMMU addresses),
with the stock option for physical page tables, and without an SMMU, which is how
this firmware has to do it. The three may differ only in bit 34 of an address.

nouveau v4.9 is compiled the same way and must give the same words, except for the
differences README.md names.

  stock_sequence.py            the sequence and the tables, for reading
  stock_sequence.py --table    the README tables
  stock_sequence.py --json     the same as data; stock-sequence.json is this output
  stock_sequence.py --check    all of the above, and compare with README.md and the file
"""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import random
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
R7 = HERE.parent
ROOT = R7.parent
IDLE, FIFO, REF = R7 / 'gpu-idle-state/reference', R7 / 'gpu-fifo-enable/reference', HERE / 'reference'
SOURCES = [
    ROOT / '.deps/gk20a-format-8e2ed51f/sources/gk20a.c', FIFO / 'mm_gk20a.c', FIFO / 'fb_gk20a.c', FIFO / 'fifo_gk20a.c',
    FIFO / 'gk20a.h', FIFO / 'hw_fifo_gk20a.h', IDLE / 'hw_mc_gk20a.h', IDLE / 'hw_bus_gk20a.h', IDLE / 'hw_proj_gk20a.h',
    REF / 'mm_gk20a.h', REF / 'ltc_common.c', REF / 'gk20a_allocator.c', REF / 'gk20a_allocator.h', REF / 'hw_fb_gk20a.h',
    REF / 'hw_flush_gk20a.h', REF / 'hw_gmmu_gk20a.h', REF / 'hw_ram_gk20a.h', REF / 'hw_ltc_gk20a.h', REF / 'hw_ccsr_gk20a.h',
]
TREE = FIFO / 'git-tree-8e2ed51f.json'
NOUVEAU = REF / 'nouveau-v4.9'
MANUAL = REF / 'open-gpu-doc-gv100'
DATA = HERE / 'stock-sequence.json'
IDLE_FIELD = R7 / '2026-12-22-gpu-idle-state-1-field.json'
FIFO_FIELD = R7 / '2026-12-23-gpu-fifo-enable-1-field.json'
UBOOT_CONFIG = ROOT / 'build/mocha/.config'

READ = {0x000200: 0xc0210120}           # mc_enable after step 5, read on this tablet on 2026-12-23
UNKNOWN = {0x100c80: 'fb_mmu_ctrl'}     # loaded by the stock code, never read on this tablet
PATTERNS = (0x00000000, 0xffffffff, 0x5a5a5a5a, 0xa5a5a5a5, 0x00010000, 0x80000100)
BUILDS = {'tablet': ['-DCONFIG_TEGRA_IOMMU_SMMU'], 'tables': ['-DCONFIG_TEGRA_IOMMU_SMMU', '-DCONFIG_GK20A_PHYS_PAGE_TABLES'], 'physical': []}

# The pieces, in the order the stock code allocates them, and where this plan puts them.
PIECES = ('pd', 'inst', 'data', 'pt')
CHINESE = dict(pd='页目录', inst='实例块', data='数据页', pt='页表')
BLOCK, BLOCK_SIZE = 0xf4000000, 0x100000
PLACE = dict(inst=BLOCK + 0x10000, pd=BLOCK + 0x20000, data=BLOCK + 0x30000, pt=BLOCK + 0x40000)
RAM_LIMIT = 0xfd300000                  # first byte the stock Android kernel does not use
BAR1 = 0x58000000

HARNESS = r'''
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint8_t u8;
typedef uint32_t u32;
typedef int32_t s32;
typedef uint64_t u64;
typedef u64 dma_addr_t, phys_addr_t;	/* the tablet's kernel has LPAE */

/* The little of Linux the stock code needs. */
#define GFP_KERNEL 0
#define PAGE_SHIFT 12
#define PAGE_SIZE 4096
#define PAGE_ALIGN(x) (((x) + 4095ul) & ~4095ul)
#define SZ_4K 0x1000
#define SZ_128K 0x20000
#define ARRAY_SIZE(x) ((int)(sizeof(x) / sizeof((x)[0])))
#define ALIGN(x, a) (((x) + (a) - 1) & ~((a) - 1))
#define roundup(x, y) ((((x) + (y) - 1) / (y)) * (y))
#define is_power_of_2(n) ((n) && !((n) & ((n) - 1)))
#define ilog2(n) (31 - __builtin_clz(n))
#define likely(x) (x)
#define IS_ENABLED(x) 0			/* asked only about CONFIG_ARM64 */
#define BUG_ON(x) do { if (x) { printf("E BUG_ON\n"); exit(6); } } while (0)
#define container_of(p, t, m) ((t *)((char *)(p) - offsetof(t, m)))
#define smp_mb() ((void)0)
#define kzalloc(n, f) calloc(1, (n))
#define kfree(p) free(p)
#define tegra_platform_is_silicon() 1
#define usleep_range(a, b) printf("U %d %d\n", a, b)
#define udelay(n) printf("D %d\n", n)
#define spin_lock(x) ((void)(x))
#define spin_unlock(x) ((void)(x))
#define gk20a_dbg(...) do { } while (0)
#define gk20a_dbg_fn(...) do { } while (0)
#define gk20a_dbg_info(...) do { } while (0)
#define gk20a_err(d, ...) printf("E error\n")
#define gk20a_warn(d, ...) printf("E warning\n")
#define dev_err(d, ...) printf("E error\n")
#define dev_warn(d, ...) printf("E warning\n")
struct device { int unused; };
struct mutex { int unused; };
#define mutex_init(m) ((void)(m))
#define mutex_lock(m) ((void)(m))
#define mutex_unlock(m) ((void)(m))
#define DEFINE_MUTEX(m) struct mutex m
struct kref { int unused; };
#define kref_init(k) ((void)(k))
struct list_head { int unused; };
#define INIT_LIST_HEAD(l) ((void)(l))
struct rw_semaphore { int unused; };
#define init_rwsem(s) ((void)(s))
#define down_write(s) ((void)(s))
#define up_write(s) ((void)(s))
struct rb_node { struct rb_node *rb_left, *rb_right; };
struct rb_root { struct rb_node *rb_node; };
#define RB_ROOT (struct rb_root){ NULL }
#define rb_entry(p, t, m) container_of(p, t, m)
#define rb_link_node(n, parent, link) ((void)(parent), (n)->rb_left = (n)->rb_right = NULL, *(link) = (n))
#define rb_insert_color(n, root) ((void)(n))	/* balancing changes no result */
#define rb_erase(n, root) exit(7)		/* nothing is ever freed here */
struct kmem_cache { size_t size; };
#define SLAB_RECLAIM_ACCOUNT 0
#define SLAB_MEM_SPREAD 0
static struct kmem_cache *kmem_cache_create(const char *n, size_t size, size_t a, int f, void *c)
{
	struct kmem_cache *k = malloc(sizeof(*k));

	(void)n, (void)a, (void)f, (void)c;
	k->size = size;
	return k;
}
#define kmem_cache_alloc(k, f) calloc(1, (k)->size)
#define kmem_cache_zalloc(k, f) calloc(1, (k)->size)
#define kmem_cache_free(k, p) free(p)
#define kmem_cache_destroy(k) free(k)

/* The four pieces of memory: each has a physical address, an SMMU address, and host memory behind it. */
static struct piece { u64 phys, iova; u32 size; u8 *host; } piece[4];
static int pieces;
static struct piece *grab(size_t size)
{
	struct piece *p = &piece[pieces];

	if (pieces == 4 || !p->phys)
		exit(8);
	p->size = size;
	p->host = calloc(1, size);		/* the kernel clears DMA memory */
	printf("A %d %x\n", pieces++, p->size);
	return p;
}
static struct piece *owner(const void *host)
{
	for (int i = 0; i < pieces; ++i)
		if ((const u8 *)host >= piece[i].host && (const u8 *)host < piece[i].host + piece[i].size)
			return &piece[i];
	exit(9);
}
struct page { int unused; };
struct dma_attrs { int unused; };
#define DEFINE_DMA_ATTRS(a) struct dma_attrs a
#define dma_set_attr(x, a) ((void)(a))
static void *dma_alloc_coherent(struct device *d, size_t size, dma_addr_t *iova, int f)
{
	struct piece *p = grab(size);

	(void)d, (void)f;
	*iova = p->iova;
	return p->host;
}
#define dma_zalloc_coherent dma_alloc_coherent
#define dma_free_coherent(d, s, p, i) ((void)(p), (void)(i))
static struct page **dma_alloc_attrs(struct device *d, size_t size, dma_addr_t *iova, int f, struct dma_attrs *a)
{
	struct page **pages = malloc(sizeof(*pages));

	(void)a;
	pages[0] = dma_alloc_coherent(d, size, iova, f);
	return pages;
}
#define dma_free_attrs(d, s, p, i, a) ((void)(p), (void)(i))
#define PAGE_KERNEL 0
#define pgprot_dmacoherent(x) (x)
#define vmap(pages, count, flags, prot) ((void)(count), (void *)(pages)[0])
#define vunmap(p) ((void)(p))
#define alloc_pages(f, order) ((struct page *)grab(4096u << (order))->host)
#define __free_pages(p, o) ((void)(p))
#define free_pages(p, o) ((void)(p))
#define page_address(p) ((void *)(p))
#define __cpuc_flush_dcache_area(p, n) ((void)(p))
#define outer_flush_range(a, b) ((void)(a))
struct scatterlist { phys_addr_t phys; dma_addr_t dma; unsigned int length; };
struct sg_table { struct scatterlist *sgl; };
#define sg_phys(s) ((s)->phys)
#define sg_dma_address(s) ((s)->dma)
#define sg_next(s) ((void)(s), (struct scatterlist *)NULL)
#define DMA_ERROR_CODE (~(dma_addr_t)0)
#define NVHOST_MAP_BUFFER_FLAGS_CACHEABLE_TRUE 4	/* the flags are 0 in every call here */
#define ENGINE_INVAL_GK20A 2	/* only stored */
static int sg_alloc_table(struct sg_table *t, int n, int f)
{
	(void)f;
	t->sgl = calloc(n, sizeof(*t->sgl));
	return 0;
}
#define sg_free_table(t) ((void)(t))
static void sg_set_page(struct scatterlist *s, struct page *p, unsigned int len, int offset)
{
	(void)offset;
	s->phys = owner(p)->phys;
	s->length = len;
}
static int one_sg(struct sg_table **t, const void *host, dma_addr_t iova, size_t size)
{
	*t = malloc(sizeof(**t));
	sg_alloc_table(*t, 1, 0);
	*(*t)->sgl = (struct scatterlist){ owner(host)->phys, iova, size };
	return 0;
}
#define gk20a_get_sgtable(d, t, cpuva, iova, size) one_sg(t, cpuva, iova, size)
#define gk20a_get_sgtable_from_pages(d, t, pages, iova, size) one_sg(t, (pages)[0], iova, size)
#define gk20a_free_sgtable(t) ((void)(t))
static phys_addr_t gk20a_get_phys_from_iova(struct device *d, u64 iova)
{
	(void)d;
	for (int i = 0; i < pieces; ++i)
		if (piece[i].iova == iova)
			return piece[i].phys;
	return 0;
}

@HEADERS@
@TYPES@
struct fifo_gk20a {
	u32 num_channels, num_pbdma, max_engines, userd_entry_size, userd_total_size;
	struct { void *cpuva; u64 iova, gpu_va; struct sg_table *sgt; u32 size; } userd;
};
struct gk20a {
	int mc_enable_lock;
	bool power_on;
	struct gpu_ops {
		struct { void (*reset)(struct gk20a *); void (*init_fs_state)(struct gk20a *); } fb;
		struct { void (*elpg_flush)(struct gk20a *); } ltc;
	} ops;
	struct mm_gk20a mm;
	struct fifo_gk20a fifo;
	struct device dev;
};
#define dev_from_gk20a(g) (&(g)->dev)

/* Registers that only record. The five waits the stock code makes can be given a length, or never end. */
static struct { u32 at, v; } reg[64];
static int regs, busy, stuck, left[6], ctrl_stored;
enum { NONE, FB_FLUSH, L2_INVALIDATE, MMU_SPACE, MMU_EMPTY, ELPG };
static int waiting(int which)
{
	return stuck == which || left[which]-- > 0;
}
static u32 gk20a_readl(struct gk20a *g, u32 r)
{
	int i;
	u32 v;

	(void)g;
	for (i = 0; i < regs && reg[i].at != r; ++i)
		;
	if (i == regs && r != 0x140828) {
		printf("? %06x\n", r);
		exit(3);
	}
	v = i == regs ? 0 : reg[i].v;
	if (r == 0x070000)
		v = waiting(FB_FLUSH) ? 3 : 0;
	else if (r == 0x070004)
		v = waiting(L2_INVALIDATE) ? 3 : 0;
	else if (r == 0x140828)
		v = waiting(ELPG);
	else if (r == 0x100c80 && ctrl_stored)
		v = (v & 0xff007fff) | (waiting(MMU_SPACE) ? 0 : 0x00100000) | (waiting(MMU_EMPTY) ? 0 : 0x8000);
	printf("R %06x %08x\n", r, v);
	return v;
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
	left[FB_FLUSH] = r == 0x070000 ? busy : left[FB_FLUSH];
	left[L2_INVALIDATE] = r == 0x070004 ? busy : left[L2_INVALIDATE];
	left[ELPG] = r == 0x17e828 ? busy : left[ELPG];
	left[MMU_SPACE] = r == 0x100c80 ? busy : left[MMU_SPACE];
	left[MMU_EMPTY] = r == 0x100cbc ? busy : left[MMU_EMPTY];
	ctrl_stored |= r == 0x100c80;
}
static void gk20a_mem_wr32(void *ptr, int w, u32 data)
{
	struct piece *p = owner(ptr);

	printf("P %d %05x %08x\n", (int)(p - piece), (u32)((u8 *)ptr - p->host) + 4 * w, data);
	((u32 *)ptr)[w] = data;
}

/* My reading of the format, for the BAR1 accesses only. */
static u32 *at(u64 addr)
{
	bool smmu = addr >> 34 & 1;

	addr &= ~(1ull << 34);
	for (int i = 0; i < pieces; ++i) {
		u64 base = smmu ? piece[i].iova : piece[i].phys;

		if (addr >= base && addr < base + piece[i].size)
			return (u32 *)(piece[i].host + (addr - base));
	}
	exit(10);
}
static u32 *walk(u32 va)
{
	u32 block = 0, *inst, *pde, *pte;

	for (int i = 0; i < regs; ++i)
		if (reg[i].at == 0x001704)
			block = reg[i].v;
	if (block >> 28 != 8)
		exit(11);
	inst = at((u64)(block & 0x0fffffff) << 12);
	if (inst[0x200 / 4] & 3 || (inst[0x208 / 4] | (u64)inst[0x20c / 4] << 32) < va)
		exit(12);
	pde = at((inst[0x200 / 4] & 0xfffff000) | (u64)inst[0x204 / 4] << 32) + (va >> 27) * 2;
	if ((pde[1] & 3) != 1)
		exit(13);
	pte = at((u64)(pde[1] >> 4) << 12) + (va >> 12 & 0x7fff) * 2;
	if (!(pte[0] & 1))
		exit(14);
	return at(((u64)(pte[0] >> 4) << 12) + (va & 0xfff));
}
static u32 gk20a_bar1_readl(struct gk20a *g, u32 va)
{
	u32 v = *walk(va);

	(void)g;
	printf("r %08x %08x\n", va, v);
	return v;
}
static void gk20a_bar1_writel(struct gk20a *g, u32 va, u32 v)
{
	(void)g;
	printf("w %08x %08x\n", va, v);
	*walk(va) = v;
}

@CODE@
static int stock_userd(struct gk20a *g)
{
	struct fifo_gk20a *f = &g->fifo;
	struct device *d = dev_from_gk20a(g);
	dma_addr_t iova;
	int err = 0;

@USERD@
clean_up:
	return err;
}
/* The same calls for one page. */
static int one_page(struct gk20a *g)
{
	struct fifo_gk20a *f = &g->fifo;
	dma_addr_t iova;

	f->userd.cpuva = dma_alloc_coherent(dev_from_gk20a(g), 4096, &iova, GFP_KERNEL);
	gk20a_get_sgtable(d, &f->userd.sgt, f->userd.cpuva, iova, 4096);
	f->userd.gpu_va = gk20a_gmmu_map(&g->mm.bar1.vm, &f->userd.sgt, 4096, 0, gk20a_mem_flag_none);
	return !f->userd.gpu_va;
}
int main(int argc, char **argv)
{
	static struct gk20a g;
	int set = 0;

	g.power_on = true;			/* gk20a_pm_finalize_poweron() sets it first */
	g.ops.fb.reset = fb_gk20a_reset;	/* gk20a_init_fb(), gk20a_init_ltc() */
	g.ops.ltc.elpg_flush = gk20a_mm_g_elpg_flush_locked;
	for (int i = 1; i < argc; ++i) {
		unsigned long long a, b;
		int ret;

		if (sscanf(argv[i], "%llx=%llx", &a, &b) == 2) {
			reg[regs].at = a;
			reg[regs++].v = b;
			continue;
		}
		if (sscanf(argv[i], "%llx:%llx", &a, &b) == 2) {
			piece[set].phys = a;
			piece[set++].iova = b;
			continue;
		}
		if (sscanf(argv[i], "busy%d", &busy) == 1 || sscanf(argv[i], "stuck%d", &stuck) == 1)
			continue;
		printf("# %s\n", argv[i]);
		if (!strcmp(argv[i], "mm"))
			ret = gk20a_init_mm_support(&g);
		else if (!strcmp(argv[i], "userd"))
			ret = stock_userd(&g);
		else if (!strcmp(argv[i], "page"))
			ret = one_page(&g);
		else if (!strcmp(argv[i], "test"))
			ret = gk20a_init_fifo_setup_hw(&g);
		else if (!strcmp(argv[i], "suspend"))
			ret = gk20a_mm_suspend(&g);
		else if (!strcmp(argv[i], "fill")) {
			for (u32 n = 0; n < piece[2].size / 4; ++n)
				((u32 *)piece[2].host)[n] = 0x5a17c3e9 ^ n;
			ret = 0;
		} else
			return 5;
		printf("= %d\n", ret);
	}
	for (int i = 0; i < pieces; ++i)
		for (u32 n = 0; n < piece[i].size / 4; ++n) {
			u32 v = ((u32 *)piece[i].host)[n];

			if (i == 2 ? v != (0x5a17c3e9 ^ n) : v)
				printf("M %d %05x %08x\n", i, 4 * n, v);
		}
	return 0;
}
'''

# nouveau v4.9, the same way: its own functions, words logged.
OTHER = r'''
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef uint32_t u32;
typedef uint64_t u64;
typedef u64 dma_addr_t;
#define lower_32_bits(x) ((u32)(x))
#define upper_32_bits(x) ((u32)((u64)(x) >> 32))
#define mutex_lock(m) ((void)(m))
#define mutex_unlock(m) ((void)(m))
#define spin_lock_irqsave(l, f) ((void)(l), (void)(f = 0))
#define spin_unlock_irqrestore(l, f) ((void)(l), (void)(f))
#define atomic_read(p) (*(p))
#define list_for_each_entry(p, head, m) for (p = *(head); p; p = NULL)
enum { NV_MEM_ACCESS_SYS = 4, NV_MEM_ACCESS_NOSNOOP = 8, NVKM_SUBDEV_BAR = 0 };
struct nvkm_memory { int id; u64 addr; };
struct nvkm_gpuobj { int id; u64 addr; };
struct nvkm_ltc { int unused; };
struct nvkm_device { struct nvkm_ltc *ltc; };
struct nvkm_subdev { struct nvkm_device *device; int mutex; };
struct nvkm_mmu { struct nvkm_subdev subdev; };
struct nvkm_vm_pgd { struct nvkm_gpuobj *obj; };
struct nvkm_vm { struct nvkm_mmu *mmu; int engref[1]; struct nvkm_vm_pgd *pgd_list; };
struct nvkm_mm_node { int type, offset; };
struct nvkm_vma { struct nvkm_vm *vm; struct nvkm_mm_node *node; int access; };
struct nvkm_mem { struct nvkm_mm_node *tag; u32 memtype; };
struct nvkm_bar { struct nvkm_subdev subdev; int lock; };
struct gf100_bar_vm { struct nvkm_memory *mem; struct nvkm_gpuobj *pgd; };
struct gf100_bar { struct nvkm_bar base; struct gf100_bar_vm bar[2]; };
#define gf100_bar(p) ((struct gf100_bar *)(p))
#define nvkm_ltc_tags_clear(l, t, c) ((void)(l), (void)(t), (void)(c))
#define nvkm_kmap(o) ((void)(o))
#define nvkm_done(o) ((void)(o))
#define nvkm_memory_addr(m) ((m)->addr)
#define nvkm_wo32(o, a, d) printf("P %d %05x %08x\n", (o)->id, (u32)(a), (u32)(d))
#define nvkm_wr32(dev, r, v) ((void)(dev), printf("W %06x %08x\n", r, (u32)(v)))
#define nvkm_mask(dev, r, m, v) ((void)(dev), printf("K %06x %08x %08x\n", r, m, v))
#define nvkm_msec(dev, ms, ...) do { __VA_ARGS__ } while (0)
static u32 nvkm_rd32(struct nvkm_device *d, u32 r)
{
	(void)d;
	printf("R %06x\n", r);
	return r == 0x100c80 ? 0x00108000 : 0;
}
static const unsigned char gf100_pte_storage_type_map[256];
@CODE@
static void ctor(struct gf100_bar_vm *bar_vm, u64 bar_len)
{
@INST@
}
int main(int argc, char **argv)
{
	u64 a[4];
	static struct nvkm_ltc ltc;
	struct nvkm_device dev = { &ltc };
	struct nvkm_mmu mmu = { { &dev, 0 } };

	if (argc != 5)
		return 5;
	for (int i = 0; i < 4; ++i)
		a[i] = strtoull(argv[i + 1], NULL, 16);
	struct nvkm_gpuobj pgd = { 0, a[0] };
	struct nvkm_memory inst = { 1, a[1] }, pt = { 3, a[3] }, *pgt[2] = { &pt, NULL };
	struct nvkm_vm_pgd vpgd = { &pgd };
	struct nvkm_vm vm = { &mmu, { 1 }, &vpgd };
	struct nvkm_mm_node node = { 12, 0 };
	struct nvkm_vma vma = { &vm, &node, 0 };
	struct nvkm_mem mem = { NULL, 0 };
	struct gf100_bar bar = { { { &dev, 0 }, 0 }, { { NULL, NULL }, { &inst, &pgd } } };
	dma_addr_t list[1] = { a[2] };

	printf("# inst\n");
	ctor(&bar.bar[1], 0x1000000);
	printf("# init\n");
	gf100_bar_init(&bar.base);
	printf("# pde\n");
	gf100_vm_map_pgt(&pgd, 0, pgt);
	printf("# map\n");
	gf100_vm_map(&vma, &pt, &mem, 1, 1, a[2], 0);
	printf("# list\n");
	gf100_vm_map_sg(&vma, &pt, &mem, 1, 1, list);
	vma.access = NV_MEM_ACCESS_NOSNOOP;
	gf100_vm_map_sg(&vma, &pt, &mem, 1, 1, list);
	printf("# flush\n");
	g84_bar_flush(&bar.base);
	gf100_vm_flush(&vm);
	return 0;
}
'''


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fail(what):
    raise SystemExit(what)


def load_sources():
    """Every source must be the file of the pinned commit, by its Git object number."""
    tree = json.loads(TREE.read_text())['files']
    text = {}
    for path in SOURCES:
        data = path.read_bytes()
        if tree[path.name]['blob'] != hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest():
            fail(f'{path.name}: not the file of the pinned commit')
        text[path.name] = data.decode()
    return text


def once(found, what):
    if len(found) != 1:
        fail(f'{what}: found {len(found)} times')
    return found[0]


def cut(text, name):
    """The definition of one function, word for word."""
    return once(re.findall(r'^(?:static |inline )*(?:void|int|u32|u64|u32 \*|u64 \*) ?%s\([^;{]*\)\n+\{\n.*?^\}\n' % re.escape(name),
                           text, re.M | re.S), name)


def between(text, start, end):
    """From the line with start up to the line with end, word for word."""
    if text.count(start) != 1:
        fail(f'{start}: not unique')
    i = text.index(start)
    return text[text.rindex('\n', 0, i) + 1:text.rindex('\n', 0, text.index(end, i)) + 1]


def no_includes(text):
    return re.sub(r'^#include .*\n', '', text, flags=re.M)


def stock_source(text):
    gk, mm, fifo, mmh, gkh = (text[n] for n in ('gk20a.c', 'mm_gk20a.c', 'fifo_gk20a.c', 'mm_gk20a.h', 'gk20a.h'))
    if '((u32 *)ptr)[w] = data;' not in cut(gkh, 'gk20a_mem_wr32'):
        fail('gk20a_mem_wr32 is not a plain store')
    struct = lambda name: once(re.findall(r'^struct %s \{\n.*?^\};\n' % name, mmh, re.M | re.S), name)
    types = [no_includes(text['gk20a_allocator.h']),
             *re.findall(r'^#define (?:NV_MC_SMMU_VADDR_TRANSLATION_BIT|NV_GMMU_VA_RANGE|(?:gk20a|dev)_from_\w+\(\w+\))[ \t].*\n', mmh, re.M),
             between(mmh, 'enum gk20a_mem_rw_flag {', '#endif'), between(mmh, 'enum gmmu_pgsz_gk20a {', 'struct page_directory_gk20a {'),
             *map(struct, ('inst_desc', 'page_table_gk20a', 'page_directory_gk20a', 'vm_gk20a', 'mm_gk20a')),
             'struct gk20a;', cut(mmh, 'bar1_aperture_size_mb_gk20a'),
             '#define bar1_instance_block_shift_gk20a() bus_bar1_block_ptr_shift_v()\n']
    if types[-1] not in mmh or len([t for t in types if t.startswith('#define')]) != 6:
        fail('a definition of mm_gk20a.h is missing')
    prototypes = [re.sub(r'\n\{.*', ';\n', cut(mm, n), flags=re.S) for n in ('__gk20a_mm_tlb_invalidate', 'gk20a_mm_tlb_invalidate', 'gk20a_mm_l2_invalidate', 'gk20a_mm_fb_flush', 'gk20a_mm_iova_addr')]
    code = [*(cut(gkh, n) for n in ('u64_hi32', 'u64_lo32')),
            no_includes(text['gk20a_allocator.c']),
            *(cut(gk, n) for n in ('gk20a_disable', 'gk20a_enable', 'gk20a_reset')), cut(text['fb_gk20a.c'], 'fb_gk20a_reset'),
            cut(text['ltc_common.c'], 'gk20a_mm_g_elpg_flush_locked'),
            between(mm, '#define FLUSH_CPU_DCACHE(', 'static void gk20a_vm_unmap_locked('),
            between(mm, 'static const u32 gmmu_page_sizes[', 'struct gk20a_comptags {'),
            'static void update_gmmu_pde_locked(struct vm_gk20a *vm, u32 i);\n', *prototypes,
            'static inline ' + cut(mm, 'pde_range_from_vaddr_range').split('inline ')[1],
            between(mm, '#ifdef CONFIG_GK20A_PHYS_PAGE_TABLES', '/* allocate a phys contig region big enough'),
            *(cut(mm, n) for n in ('zalloc_gmmu_page_table_gk20a', 'pde_from_index', 'pte_index_from_vaddr',
                                   'validate_gmmu_page_table_gk20a_locked', 'gk20a_vm_alloc_va', 'gk20a_vm_free_va', 'gk20a_mm_iova_addr',
                                   'update_gmmu_ptes_locked', 'big_valid_pde0_bits', 'small_valid_pde1_bits', 'update_gmmu_pde_locked',
                                   '__locked_gmmu_map', 'gk20a_gmmu_map', 'gk20a_init_bar1_vm', 'gk20a_mm_fb_flush',
                                   'gk20a_mm_l2_invalidate_locked', 'gk20a_mm_l2_invalidate', '__gk20a_mm_tlb_invalidate',
                                   'gk20a_mm_tlb_invalidate', 'gk20a_mm_suspend', 'gk20a_init_mm_reset_enable_hw')),
            '#define gk20a_remove_mm_support NULL\n',
            *(cut(mm, n) for n in ('gk20a_init_mm_setup_sw', 'gk20a_init_mm_setup_hw', 'gk20a_init_mm_support')),
            cut(fifo, 'gk20a_init_fifo_setup_hw')]
    headers = [text[p.name] for p in SOURCES if p.name.startswith('hw_')]
    userd = between(fifo, 'f->num_channels = ccsr_channel__size_1_v();', 'gk20a_dbg(gpu_dbg_map, "userd bar1 va')
    if not all(x in once(re.findall(r'^void %s\(.*?^\}\n' % n, src, re.M | re.S), n) for n, src, x in (
            ('gk20a_init_fb', text['fb_gk20a.c'], 'gops->fb.reset = fb_gk20a_reset;'),)) or 'init_fs_state' in text['fb_gk20a.c']:
        fail('gk20a_init_fb is not as described')
    return (HARNESS.replace('@HEADERS@', '\n'.join(headers)).replace('@TYPES@', '\n'.join(types))
            .replace('@CODE@', '\n'.join(code)).replace('@USERD@', userd))


def other_source():
    mmu, bar, flush = ((NOUVEAU / f'subdev_{n}.c').read_text() for n in ('mmu_gf100', 'bar_gf100', 'bar_g84'))
    grab = lambda text, name: once(re.findall(r'^(?:static )?(?:inline )?(?:void|int|u64)\n%s\([^;{]*\)\n\{\n.*?^\}\n' % name, text, re.M | re.S), name)
    code = [grab(mmu, n) for n in ('gf100_vm_map_pgt', 'gf100_vm_addr', 'gf100_vm_map', 'gf100_vm_map_sg', 'gf100_vm_flush')]
    code += [grab(bar, 'gf100_bar_init'), grab(flush, 'g84_bar_flush')]
    return OTHER.replace('@CODE@', '\n'.join(code)).replace('@INST@', between(bar, 'nvkm_kmap(bar_vm->mem);', 'return 0;'))


def compile_all(folder, text):
    """{'tablet', 'tables', 'physical', 'nouveau'}: programs."""
    folder = Path(folder)
    (folder / 'stock.c').write_text(stock_source(text))
    (folder / 'nouveau.c').write_text(other_source())
    flags = ['gcc', '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-Wno-sign-compare', '-Wno-unused-parameter',
             '-Wno-unused-variable', '-Wno-unused-but-set-variable', '-Wno-stringop-truncation', '-Wno-empty-body']
    jobs = {name: [*flags, *more, '-o', folder / name, folder / 'stock.c'] for name, more in BUILDS.items()}
    jobs['nouveau'] = [*flags, '-o', folder / 'nouveau', folder / 'nouveau.c']
    running = {name: subprocess.Popen(job, stderr=subprocess.PIPE, text=True) for name, job in jobs.items()}
    for name, p in running.items():
        errors = p.communicate()[1]
        if p.returncode:
            fail(f'{name}: {errors[:3000]}')
    return {name: folder / name for name in jobs}


def run(exe, places, *parts, regs=None):
    """[(part, kind, a, b)], and what the four pieces hold at the end: {(piece, offset): word}."""
    args = [f'{a:x}={v:x}' for a, v in {**READ, **(regs or {0x100c80: 0})}.items()] + [f'{p:x}:{i:x}' for p, i in places]
    done = subprocess.run([exe, *args, *parts], capture_output=True, text=True)
    if done.returncode:
        fail(f'stock code ended with {done.returncode}: {done.stdout[-300:]}')
    log, memory, part = [], {}, None
    for line in done.stdout.splitlines():
        f = line.split()
        if f[0] == '#':
            part = f[1]
        elif f[0] == 'M':
            memory[PIECES[int(f[1])], int(f[2], 16)] = int(f[3], 16)
        elif f[0] == 'P':
            log.append((part, 'P', (PIECES[int(f[1])], int(f[2], 16)), int(f[3], 16)))
        elif f[0] in 'UD=':
            log.append((part, f[0], *(int(x) for x in f[1:]), *([None] * (3 - len(f)))))
        elif f[0] == 'E':
            log.append((part, 'E', f[1], None))
        else:
            log.append((part, f[0], int(f[1], 16), int(f[2], 16)))
    return log, memory


def places(pick, smmu):
    """Four pieces that do not overlap, each on a 1 MB boundary plus some pages; below 4 GB, like the tablet's RAM."""
    megabytes = pick.sample(range(0x801, 0xfd2), 8)
    where = [(m << 20) + pick.randrange(0x80) * 0x1000 for m in megabytes]
    return [(p, i if smmu else p) for p, i in zip(where[:4], where[4:])]


def express(values, where):
    """A word as a constant, or a constant joined with the shifted address of one piece: whatever fits all runs."""
    if len(set(values)) == 1:
        return dict(set=values[0])
    hits = []
    for n, name in enumerate(PIECES):
        for kind in (0, 1):
            for down, up in ((12, 0), (12, 4), (0, 0)):
                base = [w[n][kind] >> down << up & 0xffffffff for w in where]
                rest = {v ^ b for v, b in zip(values, base)}
                if len(rest) == 1 and not any(b & r for b in base for r in rest):
                    hits.append(dict(set=rest.pop(), piece=name, address=('physical', 'smmu')[kind], down=down, up=up))
    if all(p == i for w in where for p, i in w):
        hits = [h for h in hits if h['address'] == 'physical']
    return once(hits, 'address in a word')


def value(e, place=PLACE):
    return e['set'] | (place[e['piece']] >> e['down'] << e['up'] & 0xffffffff if 'piece' in e else 0)


PARTS = ('mm', 'page', 'fill', 'test', 'suspend')


def derive(exe, build, rounds=24):
    """The stock sequence of one build, with every word expressed by the pieces: (accesses, contents)."""
    pick = random.Random(f'{build} {rounds}')
    where = [places(pick, build != 'physical') for _ in range(rounds)]
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda w: run(exe, w, *PARTS), where))
        masks = list(pool.map(lambda p: run(exe, where[0], *PARTS, regs={0x100c80: p})[0], PATTERNS))
    shape = lambda log: [(part, kind, a) for part, kind, a, _ in log]
    first = got[0][0]
    if any(shape(log) != shape(first) for log, _ in got) or any(shape(log) != shape(first) for log in masks):
        fail('the order of accesses depends on an address or on an unknown word')
    if any(k == 'E' or k == '=' and a for _, k, a, _ in first):
        fail('the stock code reports an error')
    rows = []
    for n, (part, kind, a, b) in enumerate(first):
        row = dict(part=part, kind=kind, at=a)
        if kind == 'W' and a in UNKNOWN:
            seen = [log[n][3] for log in masks]
            row.update(set=seen[0], keep=seen[0] ^ seen[1])
            if any(v != (p & row['keep'] | row['set']) for p, v in zip(PATTERNS, seen)):
                fail('fb_mmu_ctrl: not a plain mask')
        elif kind in 'WP':
            row.update(express([log[n][3] for log, _ in got], where))
        elif kind == 'U':
            row['to'] = b
        elif kind in 'rw':
            row['value'] = b
        rows.append(row)
    if any(m.keys() != got[0][1].keys() for _, m in got):
        fail('contents depend on the addresses')
    return rows, {k: express([m[k] for _, m in got], where) for k in got[0][1]}


def longest(exe):
    """How often the stock code loads a register that never gets ready, and what it does then."""
    where, out = places(random.Random(6), False), {}
    for n, (name, at, parts) in enumerate((('fb_flush', 0x070000, ('mm',)), ('l2_system_invalidate', 0x070004, ('mm', 'page')),
                                           ('space', 0x100c80, ('mm', 'page')), ('empty', 0x100c80, ('mm', 'page')),
                                           ('elpg', 0x140828, ('mm', 'suspend'))), 1):
        log, _ = run(exe, where, f'stuck{n}', *parts)
        loads, best = 0, 0
        for _, kind, a, _ in log:                       # the longest run of loads of this register, waits between
            loads = loads + 1 if kind == 'R' and a == at else loads if kind == 'U' else 0
            best = max(best, loads)
        after = [(k, a) for _, k, a, _ in log[max(i for i, e in enumerate(log) if e[1] == 'E'):]]
        result = [a for _, k, a, _ in log if k == '=']
        pauses = {(a, b) for _, k, a, b in log if k == 'U'}
        out[name] = dict(register='%06x' % at, loads=best, pause_us=list(once(list(pauses), 'pause')),
                         then='error' if any(result) else 'goes on, invalidation not made' if name == 'space' and ('W', 0x100cbc) not in after
                         else 'goes on')
    return out


def names(text):
    out = {}
    for name in text:
        if name.startswith('hw_'):
            for reg, body in re.findall(r'static inline u32 (\w+)_r\((?:void|u32 i)\)\s*\{\s*return (0x[0-9a-f]+)U?(?: \+ i\*\d+)?;', text[name]):
                out.setdefault(int(body, 16), reg)
    return out


def bit_34(derived):
    """The three builds: the same accesses, and words that differ only in bit 34 of an address, never for the instance block."""
    base, contents = derived['physical']
    seen = {}
    for build in ('tablet', 'tables'):
        rows, other = derived[build]
        if [(r['part'], r['kind'], r['at']) for r in rows] != [(r['part'], r['kind'], r['at']) for r in base]:
            fail(f'{build}: another order')
        pairs = [((r['kind'], r['at']), r, q) for r, q in zip(rows, base) if r['kind'] in 'WP'] + [
            (('M', k), other.get(k, dict(set=0)), contents.get(k, dict(set=0))) for k in other.keys() | contents.keys()]
        for key, r, q in pairs:
            if {k: r.get(k) for k in ('piece', 'down', 'up', 'keep')} != {k: q.get(k) for k in ('piece', 'down', 'up', 'keep')}:
                fail(f'{build}: {key} is built another way')
            extra = r['set'] ^ q['set']
            if extra:
                hi = key[1] == ('inst', 0x204)              # the high word of the directory address
                if extra != (1 << 34 - 32 if hi else 1 << 34 >> r['down'] << r['up']) or not hi and r['address'] != 'smmu':
                    fail(f'{build}: {key} differs by {extra:08x}')
            elif r.get('address') == 'smmu' and key[1] != ('inst', 0x200):
                fail(f'{build}: {key} has an SMMU address without bit 34')
            if key[0] != 'P':
                seen.setdefault(build, {})[key[1]] = (r.get('address'), extra)
    if seen['tablet'][0x001704] != ('physical', 0) or {k for k, v in seen['tables'].items() if v[1]} != {('pt', 8)}:
        fail('which addresses are physical is not as described')
    return len([v for v in seen['tablet'].values() if v[1]])


def nouveau(exe, derived):
    """The same words from nouveau v4.9, except for the named differences."""
    rows, contents = derived
    store = {r['at']: r for r in rows if r['kind'] == 'W'}
    pick = random.Random(49)
    for _ in range(24):
        where = places(pick, False)
        place = {n: w[0] for n, w in zip(PIECES, where)}
        out = subprocess.run([exe, *(f'{w[0]:x}' for w in where)], capture_output=True, text=True, check=True).stdout
        part, got, listed = None, {}, []
        for line in out.splitlines():
            f = line.split()
            if f[0] == '#':
                part = f[1]
            elif f[0] == 'P':
                key = PIECES[int(f[1])], int(f[2], 16)
                (listed.append(int(f[3], 16)) if part == 'list' else got.update({key: int(f[3], 16)}))
            elif f[0] in 'WK':
                got[int(f[1], 16)] = tuple(int(x, 16) for x in f[2:])
        ours = lambda k: value(contents[k], place) if k in contents else 0
        same = {k: got[k] ^ ours(k) for k in (('inst', 0x200), ('inst', 0x204), ('pd', 0), ('pd', 4), ('pt', 8), ('pt', 12))}
        if same != {('inst', 0x200): 4, ('inst', 0x204): 0, ('pd', 0): 0, ('pd', 4): 4, ('pt', 8): 0, ('pt', 12): 1}:
            fail(f'nouveau differs in {same}')
        if (got['inst', 0x208], got['inst', 0x20c]) != (0x00ffffff, 0) or listed != [ours(('pt', 8)), 5, ours(('pt', 8)), 7]:
            fail('nouveau: limit or list entries')
        if got[0x001704] != (value(store[0x001704], place),) or got[0x100cb8] != (value(store[0x100cb8], place),):
            fail('nouveau: BAR1 or directory address')
        if got[0x100cbc] != (0x80000005,) or got[0x070000] != (1,) or got[0x000200] != (0x100, 0x100):
            fail('nouveau: invalidate, flush or PFIFO reset')
    if value(store[0x100cbc]) != 0x80000001 or value(store[0x070000]) != 1:
        fail('the stock values are not as described')
    if '->iomap_uncached = true;' not in (NOUVEAU / 'subdev_bar_gk20a.c').read_text():
        fail('nouveau maps BAR1 another way')
    return ('nouveau v4.9: the same BAR1 block, directory address, page table entry address and flush; it sets no "volatile" bit in the '
            'instance block and the directory, limits BAR1 to its real 16 MB, and adds "hub only" to the invalidation')


def manual():
    """The GV100 manual puts the same fields at the same places."""
    bus, ram, mmu, fault = ((MANUAL / f'{n}.ref.txt').read_text() for n in ('dev_bus', 'dev_ram', 'pri_mmu_hub', 'dev_fault'))
    want = [(bus, r'NV_PBUS_BAR1_BLOCK +0x00001704 '), (bus, r'NV_PBUS_BAR1_BLOCK_PTR +27:0 '), (bus, r'NV_PBUS_BAR1_BLOCK_MODE +31:31 '),
            (bus, r'NV_PBUS_BAR1_BLOCK_MODE_VIRTUAL +0x00000001 '), (bus, r'NV_PBUS_BAR1_BLOCK_TARGET_VID_MEM +0x00000000 '),
            (ram, r'NV_RAMIN_PAGE_DIR_BASE_TARGET +\(128\*32\+1\):\(128\*32\+0\) '), (ram, r'NV_RAMIN_PAGE_DIR_BASE_VOL +\(128\*32\+2\):\(128\*32\+2\) '),
            (ram, r'NV_RAMIN_PAGE_DIR_BASE_LO +\(128\*32\+31\):\(128\*32\+12\) '), (ram, r'NV_RAMIN_PAGE_DIR_BASE_HI +\(129\*32\+31\):\(129\*32\+0\) '),
            (mmu, r'NV_PFB_PRI_MMU_INVALIDATE_PDB +0x00100CB8 '), (mmu, r'NV_PFB_PRI_MMU_INVALIDATE +0x00100CBC '),
            (mmu, r'NV_PFB_PRI_MMU_INVALIDATE_ALL_VA +0:0 '), (mmu, r'NV_PFB_PRI_MMU_INVALIDATE_HUBTLB_ONLY +2:2 '),
            (mmu, r'NV_PFB_PRI_MMU_INVALIDATE_TRIGGER +31:31 '), (mmu, r'NV_PFB_PRI_MMU_DEBUG_CTRL +0x00100CC4 '),
            (fault, r'NV_PFAULT_FAULT_TYPE_PDE +0x00000000 '), (fault, r'NV_PFAULT_FAULT_TYPE_PTE +0x00000002 ')]
    missing = [w for t, w in want if not re.search('^#define ' + w, t, re.M)]
    if missing:
        fail(f'GV100 manual: {missing}')
    return f'GV100 manual: {len(want)} fields at the same places'


def block():
    """The memory this plan uses: inside what this firmware hides and Android uses as ordinary RAM; pieces apart, on their own pages."""
    config = UBOOT_CONFIG.read_text()
    start = (1 << 32) - (int(re.search(r'^CONFIG_TEGRA_PRAM_SIZE=(0x[0-9a-f]+)$', config, re.M)[1], 16) << 10)
    if start != 0xf1f00000 or 'CONFIG_TEGRA_PRAM=y' not in config or '# CONFIG_ARMV7_LPAE is not set' not in config:
        fail('the firmware configuration is not as described')
    if not start <= BLOCK or BLOCK + BLOCK_SIZE > RAM_LIMIT or BLOCK % BLOCK_SIZE:
        fail('the block is not inside the hidden range')
    size = dict(inst=0x1000, pd=0x1000, data=0x1000, pt=0x40000)
    edges = sorted((PLACE[n], PLACE[n] + size[n]) for n in PIECES)
    if edges[0][0] < BLOCK + 0x10000 or edges[-1][1] > BLOCK + BLOCK_SIZE - 0x10000 or any(a[1] > b[0] for a, b in zip(edges, edges[1:])):
        fail('the pieces overlap or touch the edge of the block')
    return (f'block {BLOCK:08x}..{BLOCK + BLOCK_SIZE - 1:08x}: {BLOCK - start >> 20} MB above the start of the hidden range, '
            f'{RAM_LIMIT - BLOCK - BLOCK_SIZE >> 20} MB below its end')


def tablet_words():
    fifo = json.loads(FIFO_FIELD.read_text())['decode']['values']
    idle = json.loads(IDLE_FIELD.read_text())['decode']['values']
    last = [v for k, v in fifo.items() if k.endswith('mc_enable')][-1]
    if int(last, 16) != READ[0x200] or idle['bus_bar1_block'] != '00000000' or idle['top_num_fbps'] != '00000001':
        fail('the words read on the tablet are not as described')
    return f'tablet: mc_enable {last} after step 5; BAR1 not bound and one memory partition in step 2'


ORDER = dict(mm='M', page='M', test='N', suspend='L')


def labels(rows):
    """M1..M9 for the setup, N1 for the store after the self-test, L1 for the shutdown; B1..B6 for BAR1; None for the rest."""
    out, n = [], {}
    for r in rows:
        letter = ORDER[r['part']] if r['kind'] == 'W' else 'B' if r['kind'] in 'rw' else None
        if letter:
            n[letter] = n.get(letter, 0) + 1
        out.append(f'{letter}{n[letter]}' if letter else None)
    return out


def tables(derived, name):
    rows, contents = derived
    out = []
    for label, r in zip(labels(rows), rows):
        if r['kind'] == 'W':
            v = f'`{value(r):08x}`' + (f'（{CHINESE[r["piece"]]}的地址）' if 'piece' in r else '')
            if r.get('keep'):
                v = f'读到的值与 `{r["keep"]:08x}`'
            out.append(f'| {label} | `{name[r["at"]]}` | `0x{r["at"]:06x}` | {v} |')
    out.append('')
    for (piece, off), e in sorted(contents.items(), key=lambda x: (('inst', 'pd', 'pt').index(x[0][0]), x[0][1])):
        out.append(f'| {CHINESE[piece]} | `0x{PLACE[piece] + off:08x}` | `{value(e):08x}` |')
    out.append('')
    for label, r in zip(labels(rows), rows):
        if r['kind'] in 'rw':
            out.append(f'| {label} | {"读" if r["kind"] == "r" else "写"} | `0x{BAR1 + r["at"]:08x}` | ' +
                       {0x5a17c3e9: '原值', 0x33: '`00000033`', 0x55: '`00000055`'}[r['value']] + ' |')
    return out


def as_json(derived, name, limits):
    rows, contents = derived
    def word(e):
        d = dict(set='%08x' % e['set'])
        if 'piece' in e:
            d.update(piece=e['piece'], shift_down=e['down'], shift_up=e['up'])
        if e.get('keep'):
            d['keep'] = '%08x' % e['keep']
        return d
    out = []
    for label, r in zip(labels(rows), rows):
        if r['kind'] == 'W':
            out.append(dict(kind='store', label=label, offset='%06x' % r['at'], register=name[r['at']], **word(r)))
        elif r['kind'] == 'R':
            out.append(dict(kind='load', offset='%06x' % r['at'], register=name[r['at']]))
        elif r['kind'] == 'P':
            out.append(dict(kind='memory', table=r['at'][0], offset='%05x' % r['at'][1], **word(r)))
        elif r['kind'] in 'rw':
            out.append(dict(kind='bar1 load' if r['kind'] == 'r' else 'bar1 store', label=label, address='%08x' % r['at'],
                            value={0x5a17c3e9: 'found', 0x33: '00000033', 0x55: '00000055'}[r['value']]))
        elif r['kind'] == 'D':
            out.append(dict(kind='wait', us=r['at']))
        elif r['kind'] == 'A':
            out.append(dict(kind='allocate', piece=PIECES[r['at']]))
    return json.dumps(dict(
        format='mocha-gpu-memory-stock-sequence-1',
        meaning='every access of the stock code, built without an SMMU, for one data page and flushes that end at once; a store writes '
                '(loaded word & keep) | set | (address of piece >> shift_down << shift_up)',
        commit='8e2ed51f321777d3e1f21d9d72effaa9420ddd4e', accesses=out, longest_waits=limits,
        contents=[dict(table=p, offset='%05x' % o, **word(e)) for (p, o), e in sorted(contents.items())]), indent=1) + '\n'


def userd(exe):
    """What the stock code itself maps: 64 KB from BAR1 address 0x1000 on, one entry for each page."""
    where = places(random.Random(9), False)
    log, memory = run(exe, where, 'mm', 'userd')
    entries = {o: v for (p, o), v in memory.items() if p == 'pt'}
    want = {}
    for n in range(16):
        want.update({8 + 8 * n: where[2][0] + 0x1000 * n >> 12 << 4 | 1, 12 + 8 * n: 1})
    sizes = {PIECES[a]: b for _, k, a, b in log if k == 'A'}
    if entries != want or sizes != dict(pd=0x1000, inst=0x1000, data=0x10000, pt=0x40000):
        fail('the stock mapping is not as described')


def fresh():
    """The stock code run now: ({build: (rows, contents)}, names, longest waits, lines to print)."""
    text = load_sources()
    with tempfile.TemporaryDirectory() as folder:
        exe = compile_all(folder, text)
        derived = {b: derive(exe[b], b) for b in BUILDS}
        limits = longest(exe['physical'])
        userd(exe['physical'])
        notes = [tablet_words(), block(), nouveau(exe['nouveau'], derived['physical']), manual(),
                 f'three builds: the same order; {bit_34(derived)} words differ, all by bit 34 of an address; the instance block is physical in every build']
    return derived, names(text), limits, notes


def readme_check(lines, limits):
    readme = (HERE / 'README.md').read_text()
    lines = [x for x in lines if x]
    missing = [x for x in lines if readme.count(x) != 1]
    extra = [x for x in re.findall(r'^\| (?:[MNLB]\d+|实例块|页目录|页表) \|.*$', readme, re.M) if not any(x.startswith(y) for y in lines)]
    if missing or extra:
        fail('README tables differ:\n' + '\n'.join(missing + extra))
    waits = [(w['register'], w['loads']) for w in limits.values()]
    for w in set(waits):                                   # 0x100c80 has two waits: both rows must be right
        if len(re.findall(r'^\| .*`0x%s`.* \| %d \|' % w, readme, re.M)) != waits.count(w):
            fail(f'README: longest wait {w}')
    hashes = re.findall(r'^\| `([^`]+)` \| `([0-9a-f]{64})` \|$', readme, re.M)
    wrong = [f for f, want in hashes if sha((HERE / f).read_bytes()) != want]
    listed = {(HERE / f).resolve() for f, _ in hashes}
    used = {p.resolve() for p in (Path(__file__), DATA, IDLE_FIELD, FIFO_FIELD, TREE, *SOURCES, *(p for p in REF.rglob('*') if p.is_file()))}
    if wrong or used - listed or len(listed) != len(hashes):
        fail(f'README hashes: wrong {wrong}, missing {sorted(map(str, used - listed))}, {len(hashes) - len(listed)} twice')
    return len(hashes)


def main():
    ap = argparse.ArgumentParser()
    for option in ('--table', '--json', '--check'):
        ap.add_argument(option, action='store_true')
    a = ap.parse_args()
    derived, name, limits, notes = fresh()
    lines = tables(derived['physical'], name)
    data = as_json(derived['physical'], name, limits)
    if a.json:
        print(data, end='')
    elif a.table:
        print('\n'.join(lines))
    else:
        if a.check:
            if DATA.read_text() != data:
                fail('stock-sequence.json differs')
            notes.append(f'README.md: tables and {readme_check(lines, limits)} hashes agree')
        else:
            print('\n'.join(lines + ['']))
            for w in limits.items():
                print(*w)
        print('\n'.join(notes))
        rows = derived['physical'][0]
        print(f'OK: {sum(r["kind"] == "W" for r in rows)} register stores, {len(derived["physical"][1])} words in the tables, '
              f'{sum(r["kind"] in "rw" for r in rows)} BAR1 accesses')


if __name__ == '__main__':
    main()

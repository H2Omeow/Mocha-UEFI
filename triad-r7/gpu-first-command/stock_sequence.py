#!/usr/bin/python3 -B
"""What the stock kernel writes in step 7, to the GK20A and to memory, taken from the stock code itself.

Host only. As in step 6 the functions are cut out of the pinned kernel sources word for
word and compiled with the host compiler against registers that only record and against
host memory that stands for the tablet's. This script starts from the C text that step 6
builds (../gpu-memory-path/stock_sequence.py) and adds what comes after it: the graphics
unit switched on, the channel, the runlist, the command ring, the submission and the way
back. No device is touched.

Four things are chosen here, not by the stock code:
  - the channel uses the page tables of the BAR1 window (the stock kernel makes new ones);
  - channel 5 is taken, not channel 0, whose runlist entry would be all zeros;
  - where the stock kernel puts its own "job done" command, which raises a host1x counter,
    stands NVIDIA's memory semaphore release, by the function of a newer nvgpu driver for
    the same GPU, cut out word for word as well;
  - the graphics unit gets no firmware: its set-up ends where the stock code would load it.

Ten pieces of memory take part. Their addresses are chosen at random, many times over;
which address a value holds, and how it is shifted, is found by comparing the runs.

The code is built three ways, as in step 6; the three may differ only in bit 34 of an
address. One word keeps that bit even in the build without an SMMU, because the stock
code sets it there by hand: OWN below lists it, with the value this plan uses.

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
import importlib.util
import json
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
R7 = HERE.parent
REF, FIFO, IDLE, MEMORY = HERE / 'reference', R7 / 'gpu-fifo-enable/reference', R7 / 'gpu-idle-state/reference', R7 / 'gpu-memory-path'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    sys.modules[name] = module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


step6 = load('gpu_memory_stock_sequence', MEMORY / 'stock_sequence.py')
fail, once, between, no_includes, sha = step6.fail, step6.once, step6.between, step6.no_includes, step6.sha

SOURCES = [REF / n for n in ('channel_gk20a.c', 'channel_gk20a.h', 'channel_sync_gk20a.c', 'channel_sync_gk20a.h', 'fifo_gk20a.h', 'pmu_gk20a.c')]
SOURCES += [REF / 'hw_gr_gk20a.h', FIFO / 'hw_pbdma_gk20a.h', IDLE / 'hw_top_gk20a.h', step6.ROOT / '.deps/gk20a-format-8e2ed51f/sources/gr_gk20a.c']
NEWER, NOUVEAU = REF / 'nvgpu-0bcf5904', REF / 'nouveau-v4.9'
NEWER_TREE = NEWER / 'git-tree-0bcf5904.json'
OLD_NOUVEAU = FIFO / 'nouveau-v4.9/engine_fifo_gk104.c'
CLASSES = {REF / 'open-gpu-doc/cla06f.h': 'c9c1660161ffe13f120c1359893432a99ed0bf2b',        # NVIDIA/open-gpu-doc, Git object numbers
           REF / 'open-gpu-doc/cla26f.h': '8ab8373051a7ed65bd3e4d953fa390dc3f63db4e'}
MANUAL = [FIFO / 'open-gpu-doc-gv100/dev_fifo.ref.txt', FIFO / 'open-gpu-doc-gv100/dev_pbdma.ref.txt', MEMORY / 'reference/open-gpu-doc-gv100/dev_ram.ref.txt']
KCONFIG = MEMORY / 'reference/kernel-config/nvgpu-Kconfig'
DATA = HERE / 'stock-sequence.json'
STEP6_DATA = MEMORY / 'stock-sequence.json'
IDLE_FIELD = R7 / '2026-12-22-gpu-idle-state-1-field.json'
FIFO_FIELD = R7 / '2026-12-23-gpu-fifo-enable-1-field.json'
MEMORY_FIELD = R7 / '2026-12-23-gpu-memory-path-1-field.json'

CHANNEL, PAYLOAD, SLOT, ENTRIES = 5, 0x600dc0de, 0x100, 32
BUILDS = step6.BUILDS

# The pieces in the order the stock code allocates them, and where this plan puts them.
PIECES = ('pd', 'inst', 'userd', 'pt', 'runlist', 'spare', 'channel', 'ring', 'commands', 'result')
SIZES = dict(pd=0x1000, inst=0x1000, userd=0x10000, pt=0x40000, runlist=0x400, spare=0x400, channel=0x1000, ring=0x400, commands=0x1000, result=0x1000)
CHINESE = dict(pd='页目录', inst='窗口实例块', userd='USERD', pt='页表', runlist='运行列表', channel='通道实例块', ring='命令环', commands='命令',
               result='结果页')
BLOCK, BLOCK_SIZE = step6.BLOCK, step6.BLOCK_SIZE
PLACE = dict(inst=BLOCK + 0x10000, pd=BLOCK + 0x20000, userd=BLOCK + 0x30000, pt=BLOCK + 0x40000, channel=BLOCK + 0x80000,
             runlist=BLOCK + 0x90000, ring=BLOCK + 0xa0000, commands=BLOCK + 0xb0000, result=BLOCK + 0xc0000)
BAR1 = step6.BAR1
BUSY = 0x800004 + 8 * CHANNEL           # ccsr_channel: loaded and stored back; a new value at every load
OWN = {('channel', 0x00c): (4, 0)}      # high word of the USERD address: the stock code always sets bit 34, here there is no SMMU

LINUX = r'''
/* What the channel code needs of Linux, on top of step 6. */
#include <limits.h>
typedef uint16_t u16;
typedef int pid_t;
typedef struct { int unused; } wait_queue_head_t;
struct work_struct { int unused; };
struct dma_buf;
struct nvhost_notification;
struct platform_device;
struct gk20a_as_share { struct vm_gk20a *vm; };
#define gk20a_vm_get(vm) ((void)(vm))
#define init_waitqueue_head(w) ((void)(w))
#define wake_up(w) ((void)(w))
#define INIT_WORK(w, f) ((void)(w))
#define BITS_PER_BYTE 8
#define DIV_ROUND_UP(n, d) (((n) + (d) - 1) / (d))
#define BIT(n) (1UL << (n))
#define min_t(t, a, b) ((t)(a) < (t)(b) ? (t)(a) : (t)(b))
#define unlikely(x) (x)
#define WARN_ON(x) ({ int bad = !!(x); if (bad) printf("E warn\n"); bad; })
#define MAX_SCHEDULE_TIMEOUT LONG_MAX
#define msecs_to_jiffies(n) (n)
#define jiffies (slept / 1000)
#define time_before(a, b) ((long)((a) - (b)) < 0)
#define current (&(struct { int pid; }){ 1 })
#define gk20a_busy(d) 0
#define gk20a_idle(d) ((void)0)
#define trace_gk20a_channel_submit_gpfifo(...) ((void)0)
#define trace_gk20a_channel_submitted_gpfifo(...) ((void)0)
#define trace_gk20a_push_cmdbuf(...) ((void)0)
#define trace_write_pushbuffer(c, g) ((void)0)
static unsigned long slept;
static int roundup_pow_of_two(int n)
{
	return n < 2 ? 1 : 1 << (32 - __builtin_clz(n - 1));
}
static int test_and_set_bit(int n, unsigned long *a)
{
	int old = a[n / 64] >> n % 64 & 1;

	a[n / 64] |= 1UL << n % 64;
	return old;
}
static int test_and_clear_bit(int n, unsigned long *a)
{
	int old = a[n / 64] >> n % 64 & 1;

	a[n / 64] &= ~(1UL << n % 64);
	return old;
}
#define for_each_set_bit(b, a, n) for (b = 0; b < (n); ++b) if ((a)[b / 64] >> b % 64 & 1)
/* The kernel sleeps until an interrupt thread wakes it, or the time is up. */
#define wait_event_timeout(wq, cond, t) ({ long togo = (t); \
	while (!(cond) && togo > 0) { interrupts(g); usleep_range(1000, 1000); --togo; } \
	togo > 0 ? togo : !!(cond); })
#define wait_event_interruptible(wq, cond) ((cond) ? 0 : (exit(15), 0))
/* include/linux/nvhost_ioctl.h; every flag is 0 in the calls below */
struct nvhost_alloc_gpfifo_args { u32 num_entries, flags; };
struct nvhost_gpfifo { u32 entry0, entry1; };
struct nvhost_fence { u32 syncpt_id, value; };
enum { NVHOST_ALLOC_GPFIFO_FLAGS_VPR_ENABLED = 1, NVHOST_SUBMIT_GPFIFO_FLAGS_FENCE_WAIT = 1, NVHOST_SUBMIT_GPFIFO_FLAGS_FENCE_GET = 2,
       NVHOST_SUBMIT_GPFIFO_FLAGS_SYNC_FENCE = 8, NVHOST_SUBMIT_GPFIFO_FLAGS_SUPPRESS_WFI = 16, NVHOST_CHANNEL_FIFO_ERROR_IDLE_TIMEOUT = 8 };
#define gk20a_set_error_notifier(c, e) printf("E notifier\n")
#define gk20a_fifo_recover_ch(g, c, v) printf("E recover\n")
#define gk20a_fifo_runlist_reset_engines(g, r) printf("E reset engines\n")
#define gk20a_channel_semaphore_wakeup(g) ((void)(g))
#define GR_IDLE_CHECK_DEFAULT 10
#define GR_IDLE_CHECK_MAX 200
#define PMU_INVALID_MUTEX_OWNER_ID 0
#define PMU_MUTEX_ID_FIFO 0
struct pmu_gk20a { bool initialized; };
'''

LISTS = r'''struct list_head { struct list_head *next, *prev; };
static void INIT_LIST_HEAD(struct list_head *l)
{
	l->next = l->prev = l;
}
static void list_add(struct list_head *e, struct list_head *h)
{
	e->next = h->next;
	e->prev = h;
	h->next->prev = e;
	h->next = e;
}
static void list_del(struct list_head *e)
{
	e->prev->next = e->next;
	e->next->prev = e->prev;
}
#define list_empty(l) ((l)->next == (l))
#define list_for_each_entry(p, head, m) for (p = container_of((head)->next, typeof(*p), m); &p->m != (head); p = container_of(p->m.next, typeof(*p), m))
#define list_for_each_entry_safe_continue(p, n, head, m) for (p = container_of(p->m.next, typeof(*p), m), n = container_of(p->m.next, typeof(*p), m); \
	&p->m != (head); p = n, n = container_of(n->m.next, typeof(*n), m))
#define list_for_each_safe(p, n, head) for (p = (head)->next, n = p->next; p != (head); p = n, n = p->next)'''

GPU = r'''struct channel_ctx_gk20a { int unused; };	/* contexts of the graphics engine */
struct gr_gk20a { struct { bool valid; } ctx_vars; bool initialized; };
@TYPES7@
struct gk20a {
	int mc_enable_lock;
	bool power_on, timeouts_enabled;
	u32 gr_idle_timeout_default;
	struct gpu_ops {
		struct { void (*reset)(struct gk20a *); void (*init_fs_state)(struct gk20a *); } fb;
		struct { void (*elpg_flush)(struct gk20a *); } ltc;
		struct { void (*bind_channel)(struct channel_gk20a *); } fifo;
	} ops;
	struct mm_gk20a mm;
	struct fifo_gk20a fifo;
	struct gr_gk20a gr;
	struct pmu_gk20a pmu;
	struct device dev;
};'''

REGISTERS = r'''
/* The registers of this step that answer: interrupt bits, the runlist, the preemption. */
static const char *part = "";
static u32 intr, runlist_event;
static int runlist_left, preempt_left, forever;
static u64 noise = 0x9e3779b97f4a7c15;
static void usleep_range(unsigned long a, unsigned long b)
{
	printf("U %lu %lu\n", a, b);
	slept += a;
}
static u32 gk20a_readl(struct gk20a *g, u32 r)
{
	u32 v;

	if (r == 0x002100)
		v = intr;
	else if (r == 0x002a00)
		v = runlist_event;
	else if (r == 0x002284)
		v = forever == 1 || runlist_left-- > 0 ? 0x00100000 : 0;
	else if (r == 0x002634)
		v = forever == 2 || preempt_left-- > 0 ? 0x00100000 : 0;
	else if (r == 0x002640 || r == 0x002648)
		v = forever == 3 && !strcmp(part, "close") ? 0x80000000 : 0;
	else if (r == 0x400700 || r == 0x40060c)		/* the graphics unit has nothing to do */
		v = forever == 4 && r == 0x40060c ? 1 : 0;
	else if (r == @BUSY@) {			/* never read on this tablet: another word at every load */
		noise ^= noise << 13;
		noise ^= noise >> 7;
		noise ^= noise << 17;
		v = noise >> 20;
	} else
		return base_readl(g, r);
	printf("R %06x %08x\n", r, v);
	return v;
}
static void gk20a_writel(struct gk20a *g, u32 r, u32 v)
{
	base_writel(g, r, v);
	if (r == 0x002100)
		intr &= ~v;
	if (r == 0x002a00)
		runlist_event &= ~v;
	if (r == 0x002274) {
		runlist_left = busy;
		runlist_event |= 1 << (v >> 20 & 15);
		intr |= 1 << 30;
	}
	if (r == 0x002634)
		preempt_left = busy;
}
static void interrupts(struct gk20a *g);
'''

STUBS = r'''
#define gk20a_fifo_handle_mmu_fault_thread NULL
static u32 fifo_pbdma_isr(struct gk20a *g, u32 v)
{
	(void)g, (void)v;
	printf("E pbdma\n");
	return 0;
}
static u32 fifo_error_isr(struct gk20a *g, u32 v)
{
	(void)g, (void)v;
	printf("E fifo\n");
	return 0;
}
static int pmu_mutex_acquire(struct pmu_gk20a *pmu, u32 id, u32 *token)
{
	(void)id, (void)token;
	if (pmu->initialized)
		exit(16);
@PMU@	exit(16);
}
#define pmu_mutex_release(p, i, t) exit(17)
#define gk20a_gmmu_unmap(...) exit(19)		/* only when an allocation fails */
#define gr_gk20a_init_ctx_vars(g, gr) (exit(20), 0)	/* reads the firmware from a file */
#define gk20a_gr_flush_channel_tlb(gr) ((void)(gr))	/* a table of the kernel, gk20a.h:517 */
static int gk20a_channel_add_job(struct channel_gk20a *c, struct gk20a_channel_fence *f)
{
	(void)c, (void)f;				/* bookkeeping of the kernel */
	return 0;
}
static int channel_gk20a_commit_userd(struct channel_gk20a *c);
static int channel_gk20a_setup_userd(struct channel_gk20a *c);
static int channel_gk20a_setup_ramfc(struct channel_gk20a *c, u64 gpfifo_base, u32 gpfifo_entries);
static void channel_gk20a_bind(struct channel_gk20a *ch_gk20a);
static void channel_gk20a_free_inst(struct gk20a *g, struct channel_gk20a *ch);
static void channel_gk20a_free_priv_cmdbuf(struct channel_gk20a *c);
static void free_priv_cmdbuf(struct channel_gk20a *c, struct priv_cmd_entry *e);
static void recycle_priv_cmdbuf(struct channel_gk20a *c);
static struct gk20a_channel_sync *gk20a_channel_sync_create(struct channel_gk20a *c);
static int gk20a_fifo_update_runlist_locked(struct gk20a *g, u32 runlist_id, u32 hw_chid, bool add, bool wait_for_finish);
'''

MAIN = r'''
/* Not stock: where the kernel puts its own "job done" command, the newer driver's memory release. */
static struct channel_gk20a *ours;
static u64 result_va;
static int release(struct gk20a_channel_sync *s, struct priv_cmd_entry **entry, struct gk20a_channel_fence *fence)
{
	int err = gk20a_channel_alloc_priv_cmdbuf(ours, 10, entry);

	(void)s, (void)fence;
	if (!err && add_sema_cmd((*entry)->ptr, result_va + @SLOT@, @PAYLOAD@, false, false) != 10)
		exit(18);
	return err;
}
static struct gk20a_channel_sync *gk20a_channel_sync_create(struct channel_gk20a *c)
{
	static struct gk20a_channel_sync sync = { .incr = release };

	ours = c;
	return &sync;
}
/* One more page for the result, by the same call the stock code uses for the ring. */
static int result_page(struct gk20a *g, struct channel_gk20a *c)
{
	struct sg_table *sgt;
	dma_addr_t iova;
	void *cpu = dma_alloc_coherent(dev_from_gk20a(g), 4096, &iova, GFP_KERNEL);

	gk20a_get_sgtable(d, &sgt, cpu, iova, 4096);
	result_va = gk20a_gmmu_map(c->vm, &sgt, 4096, 0, gk20a_mem_flag_none);
	return !result_va;
}
static void interrupts(struct gk20a *g)
{
	if (!intr)
		return;
	printf("# isr\n");
	if (intr & 0x7fffffff)
		gk20a_fifo_isr(g);
	if (intr & 0x80000000)
		gk20a_fifo_nonstall_isr(g);
	printf("# %s\n", part);
}
int main(int argc, char **argv)
{
	static struct gk20a g;
	static struct gk20a_as_share share;
	struct channel_gk20a *c = NULL;
	int set = 0;

	g.power_on = g.timeouts_enabled = true;
	g.gr.ctx_vars.valid = true;				/* no firmware here: see README.md */
	g.gr_idle_timeout_default = @TIMEOUT@;
	g.ops.fb.reset = fb_gk20a_reset;
	g.ops.ltc.elpg_flush = gk20a_mm_g_elpg_flush_locked;
	g.ops.fifo.bind_channel = channel_gk20a_bind;
	for (int i = 1; i < argc; ++i) {
		unsigned long long a, b;
		int ret = 0;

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
		if (sscanf(argv[i], "noise%llx", &a) == 1) {
			noise ^= a * 0x2545f4914f6cdd1dull;
			continue;
		}
		if (sscanf(argv[i], "busy%d", &busy) == 1 || sscanf(argv[i], "forever%d", &forever) == 1)
			continue;
		part = argv[i];
		printf("# %s\n", part);
		if (!strcmp(part, "mm"))
			ret = gk20a_init_mm_support(&g);
		else if (!strcmp(part, "fifo"))
			ret = gk20a_init_fifo_setup_sw(&g);
		else if (!strcmp(part, "test"))
			ret = gk20a_init_fifo_setup_hw(&g);
		else if (!strcmp(part, "graphics"))
			ret = gk20a_init_gr_prepare(&g);
		else if (!strcmp(part, "open")) {
			for (int n = 0; n < @CHANNEL@; ++n)
				g.fifo.channel[n].in_use = true;	/* somebody else's */
			c = gk20a_open_new_channel(&g);
			for (int n = 0; n < @CHANNEL@; ++n)
				g.fifo.channel[n].in_use = false;
			ret = !c;
		} else if (!strcmp(part, "space")) {
			share.vm = &g.mm.bar1.vm;
			ret = gk20a_vm_bind_channel(&share, c);
		} else if (!strcmp(part, "ring")) {
			struct nvhost_alloc_gpfifo_args args = { @ENTRIES@, 0 };

			ret = gk20a_alloc_channel_gpfifo(c, &args);
		} else if (!strcmp(part, "result"))
			ret = result_page(&g, c);
		else if (!strcmp(part, "submit")) {
			struct nvhost_fence fence = { 0, 0 };

			ret = gk20a_submit_channel_gpfifo(c, NULL, 0, &fence, 0);
		} else if (!strcmp(part, "dump")) {
			for (int p = 0; p < pieces; ++p)
				for (u32 n = 0; n < piece[p].size / 4; ++n)
					if (((u32 *)piece[p].host)[n])
						printf("M %d %05x %08x\n", p, 4 * n, ((u32 *)piece[p].host)[n]);
		} else if (!strcmp(part, "done"))
			intr |= 1u << 31;			/* the command's own interrupt */
		else if (!strcmp(part, "close"))
			ret = gk20a_channel_suspend(&g);
		else if (!strcmp(part, "leave"))
			ret = gk20a_gr_suspend(&g);
		else if (!strcmp(part, "suspend"))
			ret = gk20a_mm_suspend(&g) | gk20a_fifo_suspend(&g);
		else
			return 5;
		interrupts(&g);
		printf("= %d\n", ret);
	}
	return 0;
}
'''

# nouveau v4.9: the functions for the same steps, words logged.
OTHER = r'''
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef uint32_t u32;
typedef uint64_t u64;
#define EBUSY 16
#define lower_32_bits(x) ((u32)(x))
#define upper_32_bits(x) ((u32)((u64)(x) >> 32))
#define container_of(p, t, m) ((t *)((char *)(p) - offsetof(t, m)))
#define mutex_lock(m) ((void)(m))
#define mutex_unlock(m) ((void)(m))
#define msecs_to_jiffies(n) (n)
#define BUG_ON(x) do { if (x) exit(6); } while (0)
#define mb() ((void)0)
#define nvkm_error(...) do { printf("E\n"); } while (0)
struct list_head { struct list_head *next, *prev; };
#define INIT_LIST_HEAD(l) ((l)->next = (l)->prev = (l))
#define list_empty(l) ((l)->next == (l))
#define list_for_each_entry(p, head, m) for (p = container_of((head)->next, typeof(*p), m); &p->m != (head); p = container_of(p->m.next, typeof(*p), m))
static void list_add_tail(struct list_head *e, struct list_head *h)
{
	e->prev = h->prev, e->next = h, h->prev->next = e, h->prev = e;
}
static void list_del_init(struct list_head *e)
{
	e->prev->next = e->next, e->next->prev = e->prev;
	INIT_LIST_HEAD(e);
}
enum { NVKM_MEM_TARGET_VRAM = 1, NVKM_MEM_TARGET_HOST = 3 };
struct nvkm_memory { int id; u64 addr; };
struct nvkm_gpuobj { int id; u64 addr; };
struct nvkm_device { int unused; };
struct nvkm_subdev { struct nvkm_device *device; int mutex; };
struct nvkm_client { const char *name; };
struct nvkm_object { struct nvkm_client *client; };
struct nvkm_fifo { struct { struct nvkm_subdev subdev; } engine; };
struct nvkm_fifo_chan { struct nvkm_object object; struct nvkm_gpuobj *inst; int chid; };
struct gk104_fifo {
	struct nvkm_fifo base;
	struct { struct nvkm_memory *mem[2]; int next; int wait; struct list_head chan; } runlist[1];
	struct { struct nvkm_memory *mem; } user;
};
struct gk104_fifo_chan { struct nvkm_fifo_chan base; struct gk104_fifo *fifo; int runl; struct list_head head; bool killed; struct nvkm_gpuobj *pgd; };
#define gk104_fifo_chan(p) container_of((p), struct gk104_fifo_chan, base)
#define nvkm_kmap(o) ((void)(o))
#define nvkm_done(o) ((void)(o))
#define nvkm_memory_addr(m) ((m)->addr)
#define nvkm_memory_target(m) ((void)(m), NVKM_MEM_TARGET_HOST)	/* gk20a_instobj_target() */
#define nvkm_wo32(o, a, d) printf("P %d %05x %08x\n", (o)->id, (u32)(a), (u32)(d))
#define nvkm_wr32(dev, r, v) ((void)(dev), printf("W %06x %08x\n", (u32)(r), (u32)(v)))
#define nvkm_mask(dev, r, m, v) ((void)(dev), printf("K %06x %08x %08x\n", (u32)(r), (u32)(m), (u32)(v)))
#define nvkm_msec(dev, ms, ...) ({ do { __VA_ARGS__ } while (0); 1; })
#define wait_event_timeout(wq, cond, t) ((void)(t), (cond) ? 1 : 0)
static u32 nvkm_rd32(struct nvkm_device *d, u32 r)
{
	(void)d;
	printf("R %06x\n", r);
	return 0;
}
static int order_base_2(u64 n)
{
	return n < 2 ? 0 : 64 - __builtin_clzll(n - 1);
}
struct nouveau_bo { int id; };
struct nvkm_vma { u64 offset; };
struct nouveau_cli { int vm; };
struct nouveau_channel {
	struct { void *client; } user;
	struct { struct nouveau_bo *buffer; } push;
	struct { int ib_put, ib_base, ib_free, ib_max; } dma;
};
static struct nvkm_vma commands_vma;
#define nouveau_bo_vma_find(bo, vm) ((void)(bo), (void)(vm), &commands_vma)
#define nouveau_bo_wr32(bo, i, v) printf("P %d %05x %08x\n", (bo)->id, 4 * (i), (u32)(v))
#define nouveau_bo_rd32(bo, i) ((void)(bo))
#define nvif_wr32(o, r, v) ((void)(o), printf("w %08x %08x\n", (u32)(r), (u32)(v)))
#define RING_SPACE(c, n) ((void)(c), 0)
#define FIRE_RING(c) ((void)(c))
#define OUT_RING(c, v) ((void)(c), printf("O %08x\n", (u32)(v)))
@CODE@
static int build(struct gk104_fifo *fifo, struct gk104_fifo_chan *chan, u64 ioffset, u64 ilength)
{
	u64 usermem;
	int i;

@INST@
@RAMFC@
	return 0;
}
int main(int argc, char **argv)
{
	u64 a[5];

	if (argc != 6)
		return 5;
	for (int i = 0; i < 5; ++i)
		a[i] = strtoull(argv[i + 1], NULL, 16);		/* directory, USERD, runlist, instance block, result VA */
	static struct nvkm_device dev;
	struct nvkm_client client = { "x" };
	struct nvkm_gpuobj pgd = { 0, a[0] }, inst = { 6, a[3] };
	struct nvkm_memory user = { 2, a[1] }, list = { 4, a[2] };
	struct gk104_fifo fifo = { { { { &dev, 0 } } }, { { { &list, &list }, 0, 0, { NULL, NULL } } }, { &user } };
	struct gk104_fifo_chan chan = { { { &client }, &inst, @CHANNEL@ }, &fifo, 0, { NULL, NULL }, false, &pgd };
	struct nouveau_cli cli = { 0 };
	struct nouveau_bo ring = { 7 }, commands = { 8 };
	struct nouveau_channel user_chan = { { &cli }, { &ring }, { 0, 0, 1, 127 } };

	INIT_LIST_HEAD(&fifo.runlist[0].chan);
	INIT_LIST_HEAD(&chan.head);
	printf("# build\n");
	build(&fifo, &chan, 0x11000, 128 * 8);
	printf("# init\n");
	gk104_fifo_gpfifo_init(&chan.base);
	printf("# emit\n");
	nvc0_fence_emit32(&user_chan, a[4], @PAYLOAD@);
	printf("# push\n");
	commands_vma.offset = 0x12000;
	nv50_dma_push(&user_chan, &commands, 0, 10 * 4);
	printf("# fini\n");
	gk104_fifo_gpfifo_fini(&chan.base);
	return 0;
}
'''


def cut(text, name):
    """The definition of one function, word for word."""
    kinds = r'(?:void|int|u32|u64|bool|struct channel_gk20a \*)'
    return once(re.findall(r'^(?:static |inline )*%s ?%s\([^;{]*\)\n+\{\n.*?^\}\n' % (kinds, re.escape(name)), text, re.M | re.S), name)


def struct(text, name):
    return once(re.findall(r'^struct %s \{\n.*?^\};\n' % name, text, re.M | re.S), name)


def swap(text, old, new):
    if text.count(old) != 1:
        fail(f'step 6 text: {old[:60]!r} found {text.count(old)} times')
    return text.replace(old, new)


def load_sources():
    """Every source must be the file of its pinned commit, by its Git object number."""
    text = {}
    for tree, paths in ((step6.TREE, SOURCES), (NEWER_TREE, sorted(p for p in NEWER.iterdir() if p != NEWER_TREE))):
        files = json.loads(tree.read_text())['files']
        for path in paths:
            data = path.read_bytes()
            if files[path.name]['blob'] != hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest():
                fail(f'{path}: not the file of the pinned commit')
            text[('newer/' if tree == NEWER_TREE else '') + path.name] = data.decode()
    return text


def timeout():
    return int(re.search(r'config GK20A_DEFAULT_TIMEOUT\n.*?\tdefault (\d+)\n\thelp\n\t  Default timeout for jobs in milliseconds', KCONFIG.read_text(), re.S)[1])


def stock_source(base_text, text):
    """Step 6's C text, with the channel code added."""
    c = step6.stock_source(base_text)
    ch, chh, sync, fh, pmu = (text[n] for n in ('channel_gk20a.c', 'channel_gk20a.h', 'channel_sync_gk20a.h', 'fifo_gk20a.h', 'pmu_gk20a.c'))
    fifo, mm, mmh, gkh = (base_text[n] for n in ('fifo_gk20a.c', 'mm_gk20a.c', 'mm_gk20a.h', 'gk20a.h'))

    refuse = '\tif (!pmu->initialized)\n\t\treturn -EINVAL;\n'
    if refuse not in cut(pmu, 'pmu_mutex_acquire') or cut(pmu, 'pmu_mutex_acquire').index(refuse) > cut(pmu, 'pmu_mutex_acquire').index('gk20a_readl'):
        fail('pmu_mutex_acquire does not refuse before the PMU runs')
    translate = once(re.findall(r'^#define NV_MC_SMMU_VADDR_TRANSLATE\(x\) .*\\\n.*\n', mmh, re.M), 'NV_MC_SMMU_VADDR_TRANSLATE')
    types = [no_includes(text['hw_top_gk20a.h']), no_includes(text['hw_pbdma_gk20a.h']), no_includes(text['hw_gr_gk20a.h']), translate,
             *(struct(mmh, n) for n in ('mem_desc_sub', 'gpfifo_desc', 'userd_desc', 'runlist_mem_desc', 'priv_cmd_queue_mem_desc', 'priv_cmd_queue',
                                        'priv_cmd_entry')),
             'struct gk20a_channel_sync;\n', *(struct(sync, n) for n in ('gk20a_channel_fence', 'gk20a_channel_sync')),
             *(struct(chh, n) for n in ('gpfifo', 'channel_gk20a')),
             between(fh, '#define MAX_RUNLIST_BUFFERS', 'int gk20a_init_fifo_support(')]
    # The harness of step 6 names one constant that this header brings itself.
    c = swap(c, '#define ENGINE_INVAL_GK20A 2	/* only stored */\n', '')
    c = swap(c, '} piece[4];', '} piece[12];')
    c = swap(c, 'if (pieces == 4 || !p->phys)', 'if (pieces == 12 || !p->phys)')
    c = swap(c, 'struct list_head { int unused; };\n#define INIT_LIST_HEAD(l) ((void)(l))', LISTS)
    c = swap(c, '#define usleep_range(a, b) printf("U %d %d\\n", a, b)\n', LINUX + 'static void usleep_range(unsigned long a, unsigned long b);\n')
    c = swap(c, once(re.findall(r'^struct fifo_gk20a \{\n.*?^\};\nstruct gk20a \{\n.*?^\};', c, re.M | re.S), 'structures of step 6'),
             GPU.replace('@TYPES7@', '\n'.join(types)))
    c = swap(c, ' reg[64];', ' reg[256];')
    c = swap(c, '	if (i == 64)\n', '	if (i == 256)\n')
    c = swap(c, 'static u32 gk20a_readl(struct gk20a *g, u32 r)\n{', 'static u32 base_readl(struct gk20a *g, u32 r)\n{')
    c = swap(c, 'static void gk20a_writel(struct gk20a *g, u32 r, u32 v)\n{', 'static void base_writel(struct gk20a *g, u32 r, u32 v)\n{')
    c = swap(c, 'static void gk20a_mem_wr32(void *ptr, int w, u32 data)\n', REGISTERS.replace('@BUSY@', f'{BUSY:#x}') + 'static void gk20a_mem_wr32(void *ptr, int w, u32 data)\n')
    c = swap(c, 'int main(int argc, char **argv)\n', 'int memory_main(int argc, char **argv)\n')
    code = [once(re.findall(r'^static inline unsigned long gk20a_get_gr_idle_timeout\(.*?^\}\n', gkh, re.M | re.S), 'gk20a_get_gr_idle_timeout'),
            once(re.findall(r'^static inline bool gk20a_channel_as_bound\(.*?^\}\n', chh, re.M | re.S), 'gk20a_channel_as_bound'),
            STUBS.replace('@PMU@', refuse),
            *(cut(fifo, n) for n in ('gk20a_engine_id_to_mmu_id', 'init_engine_info', 'init_runlist', 'gk20a_init_fifo_pbdma_intr_descs')),
            '#define gk20a_remove_fifo_support NULL\n#define gk20a_remove_channel_support NULL\n', cut(ch, 'gk20a_init_channel_support'),
            *(cut(fifo, n) for n in ('gk20a_init_fifo_setup_sw', 'gk20a_fifo_handle_runlist_event', 'fifo_channel_isr', 'gk20a_fifo_isr',
                                     'gk20a_fifo_nonstall_isr', 'gk20a_fifo_preempt_channel', 'gk20a_fifo_runlist_wait_pending',
                                     'gk20a_fifo_update_runlist_locked', 'gk20a_fifo_update_runlist', 'gk20a_fifo_suspend', 'gk20a_fifo_wait_engine_idle')),
            *(cut(ch, n) for n in ('acquire_unused_channel', 'channel_gk20a_commit_va')), cut(mm, 'gk20a_vm_bind_channel'),
            *(cut(ch, n) for n in ('channel_gk20a_commit_userd', 'channel_gk20a_setup_ramfc', 'channel_gk20a_setup_userd', 'channel_gk20a_bind',
                                   'channel_gk20a_unbind', 'channel_gk20a_alloc_inst', 'channel_gk20a_free_inst', 'channel_gk20a_update_runlist',
                                   'gk20a_open_new_channel', 'channel_gk20a_alloc_priv_cmdbuf', 'channel_gk20a_free_priv_cmdbuf',
                                   'gk20a_channel_alloc_priv_cmdbuf', 'free_priv_cmdbuf', 'recycle_priv_cmdbuf', 'gk20a_alloc_channel_gpfifo',
                                   'check_gp_put', 'update_gp_get', 'gp_free_count', 'get_gp_free_count', 'gk20a_submit_channel_gpfifo',
                                   'gk20a_channel_suspend')),
            *(cut(text['gr_gk20a.c'], n) for n in ('gr_gk20a_wait_idle', 'gk20a_init_gr_prepare', 'gk20a_gr_suspend')),
            cut(text['newer/channel_sync_gk20a.c'], 'add_sema_cmd')]
    main = MAIN
    for k, v in dict(SLOT=f'{SLOT:#x}', PAYLOAD=f'{PAYLOAD:#x}', TIMEOUT=str(timeout()), CHANNEL=str(CHANNEL), ENTRIES=str(ENTRIES)).items():
        main = main.replace(f'@{k}@', v)
    return c + '\n'.join(code) + main


def other_source():
    chan, fifo = (NOUVEAU / 'engine_fifo_gpfifogk104.c').read_text(), OLD_NOUVEAU.read_text()
    fence, dma, push = ((NOUVEAU / n).read_text() for n in ('nvc0_fence.c', 'nouveau_dma.h', 'nouveau_dma.c'))
    grab = lambda text, name: once(re.findall(r'^(?:static )?(?:inline )?(?:void|int|u32|u64)\n%s\([^;{]*\)\n\{\n.*?^\}\n' % name, text, re.M | re.S), name)
    defines = ''.join(re.findall(r'^#define N(?:V84|VC0)_SUBCHAN_SEMAPHORE_\w+ .*\n', dma, re.M))
    code = [grab(fifo, 'gk104_fifo_runlist_commit'), grab(fifo, 'gk104_fifo_runlist_remove'), grab(fifo, 'gk104_fifo_runlist_insert'),
            grab(chan, 'gk104_fifo_gpfifo_kick'), grab(chan, 'gk104_fifo_gpfifo_fini'), grab(chan, 'gk104_fifo_gpfifo_init'),
            defines, grab(dma, 'BEGIN_NVC0'), grab(fence, 'nvc0_fence_emit32'), grab(push, 'nv50_dma_push')]
    text = OTHER.replace('@CODE@', '\n'.join(code)).replace('@INST@', between(chan, 'nvkm_wo32(chan->base.inst, 0x0200,', 'nvkm_done(chan->base.inst);'))
    text = text.replace('@RAMFC@', between(chan, 'usermem = chan->base.chid * 0x200;', 'return 0;'))
    return text.replace('@CHANNEL@', str(CHANNEL)).replace('@PAYLOAD@', f'{PAYLOAD:#x}')


def compile_all(folder, text):
    """{'tablet', 'tables', 'physical', 'nouveau'}: programs."""
    folder = Path(folder)
    (folder / 'stock.c').write_text(stock_source(step6.load_sources(), text))
    (folder / 'nouveau.c').write_text(other_source())
    flags = ['gcc', '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-Wno-sign-compare', '-Wno-unused-parameter',
             '-Wno-unused-variable', '-Wno-unused-but-set-variable', '-Wno-stringop-truncation', '-Wno-empty-body', '-Wno-pointer-arith', '-Wno-pointer-sign']
    jobs = {name: [*flags, *more, '-o', folder / name, folder / 'stock.c'] for name, more in BUILDS.items()}
    jobs['nouveau'] = [*flags, '-o', folder / 'nouveau', folder / 'nouveau.c']
    running = {name: subprocess.Popen(job, stderr=subprocess.PIPE, text=True) for name, job in jobs.items()}
    for name, p in running.items():
        errors = p.communicate()[1]
        if p.returncode:
            fail(f'{name}: {errors[:4000]}')
    return {name: folder / name for name in jobs}


PARTS = ('mm', 'fifo', 'test', 'graphics', 'open', 'space', 'ring', 'result', 'submit', 'dump', 'done', 'close', 'leave', 'suspend')


def tablet():
    """Words read on the tablet that the stock code loads here."""
    idle, fifo, memory = (json.loads(p.read_text())['decode']['values'] for p in (IDLE_FIELD, FIFO_FIELD, MEMORY_FIELD))
    if memory['PHASE'] != '0000000d' or memory['RAM_DIFFER'] != '00000000' or fifo['LOOK_pbdma_map_0'] != '00000001':
        fail('steps 5 and 6 are not as described')
    regs = {0x000200: int(fifo['F2_mc_enable'], 16), 0x100c80: int(memory['OPEN_fb_mmu_ctrl'], 16), 0x002390: int(fifo['LOOK_pbdma_map_0'], 16)}
    regs.update({0x022700 + 4 * n: 0 for n in range(64)})
    regs.update({0x022700 + 4 * n: int(idle[f'top_device_info_{n}'], 16) for n in range(8)})
    return regs


def run(exe, places, *parts, allow=(), regs={}):
    """[(part, kind, a, b)], and what the pieces hold at 'dump': {(piece, offset): word}. regs: registers that hold something else than on the tablet."""
    args = [f'{a:x}={v:x}' for a, v in {**tablet(), **regs}.items()] + [f'{p:x}:{i:x}' for p, i in places]
    done = subprocess.run([exe, *args, *parts], capture_output=True, text=True)
    if done.returncode and done.returncode not in allow:
        fail(f'stock code ended with {done.returncode}: {done.stdout[-400:]}')
    log, memory, part = [], {}, None
    for line in done.stdout.splitlines():
        f = line.split()
        if f[0] == '#':
            part = f[1]
        elif f[0] == 'M':
            memory[PIECES[int(f[1])], int(f[2], 16)] = int(f[3], 16)
        elif f[0] == 'P':
            log.append((part, 'P', (PIECES[int(f[1])], int(f[2], 16)), int(f[3], 16)))
        elif f[0] == 'A':
            log.append((part, 'A', PIECES[int(f[1])], int(f[2], 16)))
        elif f[0] in 'UD=':
            log.append((part, f[0], *(int(x) for x in f[1:]), *([None] * (3 - len(f)))))
        elif f[0] == 'E':
            log.append((part, 'E', f[1], None))
        else:
            log.append((part, f[0], int(f[1], 16), int(f[2], 16)))
    return log, memory


def places(pick, smmu):
    """Pieces that do not overlap, each on a 1 MB boundary plus some pages; below 4 GB, like the tablet's RAM."""
    megabytes = pick.sample(range(0x801, 0xfd2), 2 * len(PIECES))
    where = [(m << 20) + pick.randrange(0x80) * 0x1000 for m in megabytes]
    return [(p, i if smmu else p) for p, i in zip(where[:len(PIECES)], where[len(PIECES):])]


def express(values, where):
    """A word as a constant, or as constant bits joined with the shifted address of one piece, or of a place inside the USERD: whatever fits all runs."""
    if len(set(values)) == 1:
        return dict(set=values[0])
    hits = []
    for n, name in enumerate(PIECES):
        for kind in (0, 1):
            for down, up in ((12, 0), (12, 4), (0, 0)):
                base = [w[n][kind] >> down << up & 0xffffffff for w in where]
                rest = {v - b for v, b in zip(values, base)}
                if len(rest) == 1 and min(rest) >= 0:
                    rest = rest.pop()
                    add = rest & (SIZES[name] - 1 >> down << up) if name == 'userd' else 0
                    if not any(b & rest - add for b in base):
                        hits.append(dict(set=rest - add, add=add, piece=name, address=('physical', 'smmu')[kind], down=down, up=up))
    if all(p == i for w in where for p, i in w):
        hits = [h for h in hits if h['address'] == 'physical']
    return once(hits, 'address in a word')


def value(e, place=PLACE):
    return e['set'] + e.get('add', 0) + (place[e['piece']] >> e['down'] << e['up'] & 0xffffffff if 'piece' in e else 0)


def shape(log):
    return [(part, kind, a) for part, kind, a, _ in log]


def derive(exe, build, rounds=24):
    """The stock sequence of one build, with every word expressed by the pieces: (accesses, contents before the command runs)."""
    pick = random.Random(f'{build} {rounds}')
    where = [places(pick, build != 'physical') for _ in range(rounds)]
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda n: run(exe, where[n], f'noise{n + 1:x}', *PARTS), range(rounds)))
    first = got[0][0]
    if any(shape(log) != shape(first) for log, _ in got):
        fail('the order of accesses depends on an address or on an unknown word')
    if any(k == 'E' or k == '=' and a for _, k, a, _ in first):
        fail('the stock code reports an error')
    rows = []
    for n, (part, kind, a, b) in enumerate(first):
        row = dict(part=part, kind=kind, at=a)
        if kind == 'W' and a == BUSY:                       # the word loaded just before, with some bits forced
            if first[n - 1][1:3] != ('R', a):
                fail('ccsr_channel is not loaded before it is stored')
            pairs = [(log[n - 1][3], log[n][3]) for log, _ in got]
            keep, ones, zeros = 0xffffffff, 0xffffffff, 0
            for loaded, stored in pairs:
                keep, ones, zeros = keep & ~(loaded ^ stored), ones & loaded, zeros | loaded
            row.update(set=~keep & pairs[0][1] & 0xffffffff, keep=keep)
            if ones or zeros != 0xffffffff or any(stored != (loaded & keep | row['set']) for loaded, stored in pairs):
                fail('ccsr_channel: not a plain mask')
        elif kind in 'WP':
            row.update(express([log[n][3] for log, _ in got], where))
        elif kind == 'U':
            row['to'] = b
        elif kind == 'A':
            row['size'] = b
        elif kind in 'rw':
            row['value'] = b
        rows.append(row)
    if any(m.keys() != got[0][1].keys() for _, m in got):
        fail('contents depend on the addresses')
    return rows, {k: express([m[k] for _, m in got], where) for k in got[0][1]}


def plan(derived):
    """The contents this plan writes: the stock ones, except for the words in OWN."""
    contents = dict(derived[1])
    for key, (stock, ours) in OWN.items():
        if value(contents[key]) != stock:
            fail(f'{key}: the stock value is not as described')
        contents[key] = dict(set=ours)
    return contents


def waits(exe):
    """The stock limit of every wait of this step, and what the stock code does then."""
    where, limit, out = places(random.Random(7), False), timeout(), {}
    cases = (('runlist', 1, ('W', 0x002274), 0x002284, ['error', 'reset', 'error'], 'resets the engines, waits once more, then reports an error'),
             ('preempt', 2, ('W', 0x002634), 0x002634, ['error', 'notifier', 'recover'], 'resets the engine of the channel and goes on'),
             ('idle', 3, ('R', 0x002640), 0x002640, ['error'], 'reports an error and leaves the channel as it is'),
             ('graphics', 4, ('R', 0x400700), 0x40060c, ['error'], 'reports an error and leaves the graphics unit as it is'))
    for name, forever, begin, at, reports, then in cases:
        log, _ = run(exe, where, f'forever{forever}', *PARTS, allow=(19,))      # 19: the harness ends where a failed set-up is taken down
        log = log[next(n for n, e in enumerate(log) if e[1:3] == begin):]
        first = next(n for n, e in enumerate(log) if e[1] == 'E')
        end = next((n for n, e in enumerate(log) if e[1] == '='), len(log))
        slept = sum(e[2] for e in log[:first] if e[1] == 'U')
        if not limit * 1000 <= slept < limit * 1000 + 1000 or [e[2] for e in log[:end] if e[1] == 'E'] != reports:
            fail(f'{name}: waited {slept} us, then {[e[2] for e in log[:end] if e[1] == "E"]}')
        after = [e[2] for e in log[:end] if e[1] == 'W' and e[0] != 'isr']
        if name == 'preempt' and after[-2:] != [0x002274, 0x800000 + 8 * CHANNEL] or name in ('idle', 'graphics') and (after or log[end][2] == 0):
            fail(f'{name}: ends another way')
        out[name] = dict(register='%06x' % at, ms=limit, then=then)
    # with answers that come late the same words are stored, and the interrupt code runs inside the waits
    prompt, late = run(exe, where, *PARTS)[0], run(exe, where, 'busy3', *PARTS)[0]
    words = lambda log: sorted((k, a, b) for _, k, a, b in log if k in 'WPw')
    if words(prompt) != words(late) or late[[(k, a) for _, k, a, _ in late].index(('W', 0x002274)) + 1][2] != 0x002284:
        fail('late answers change what is stored')
    return out


def register(text, used):
    """offset -> name, or name(index) for a register that comes several times; from the pinned headers."""
    out = {}
    for file in text:
        if file.startswith('hw_'):
            size = {reg: int(n, 16) for reg, n in re.findall(r'static inline u32 (\w+)__size_1_v\(void\)\s*\{\s*return (0x[0-9a-f]+)U?;', text[file])}
            for reg, base, step in re.findall(r'static inline u32 (\w+)_r\((?:void|u32 i)\)\s*\{\s*return (0x[0-9a-f]+)U?(?: \+ i\*(\d+))?;', text[file]):
                for at in used:
                    index, rest = divmod(at - int(base, 16), int(step or 1) or 1)
                    if not rest and (0 <= index < size.get(reg, 1) if step else index == 0):
                        out.setdefault(at, set()).add(f'{reg}({index})' if step else reg)
    return {at: once(list(out.get(at, ())), f'name of {at:06x}') for at in used}


def bit_34(derived):
    """The three builds: the same accesses, and words that differ only in bit 34 of an address."""
    base, contents = derived['physical']
    physical = {0x001704, 0x800000 + 8 * CHANNEL, 0x002270}     # both instance blocks and the runlist: physical in every build
    count = {}
    for build in ('tablet', 'tables'):
        rows, other = derived[build]
        if shape([(r['part'], r['kind'], r['at'], 0) for r in rows]) != shape([(r['part'], r['kind'], r['at'], 0) for r in base]) or other.keys() - {
                (p, 0x204) for p in ('inst', 'channel')} != contents.keys():
            fail(f'{build}: another order, or other words')
        pairs = [((r['kind'], r['at']), r, q) for r, q in zip(rows, base) if r['kind'] in 'WP'] + [
            (('M', k), other[k], contents.get(k, dict(set=0))) for k in other]
        for key, r, q in pairs:
            same = ('piece', 'add', 'down', 'up', 'keep')
            if [r.get(k) for k in same] != [q.get(k) for k in same]:
                fail(f'{build}: {key} is built another way')
            extra, high = r['set'] ^ q['set'], key[1] in (('inst', 0x204), ('channel', 0x204))
            if extra and extra != (4 if high else 1 << 34 >> r['down'] << r['up']) or extra and not high and r['address'] != 'smmu':
                fail(f'{build}: {key} differs by {extra:08x}')
            low = key[1] in (('inst', 0x200), ('channel', 0x200), ('channel', 0x008))       # bit 34 is in the word after it
            if r.get('address') == 'smmu' and not extra and not low:
                fail(f'{build}: {key} has an SMMU address without bit 34')
            if key[0] == 'W' and key[1] in physical and r.get('address', 'physical') != 'physical':
                fail(f'{build}: {key[1]:06x} is not a physical address')
            if key[0] != 'P' and extra:
                count.setdefault(build, set()).add(key[1])
        for key, (stock, _) in OWN.items():
            if other[key] != dict(set=stock):
                fail(f'{build}: {key}')
    if once(re.findall(r'NV_MC_SMMU_VADDR_TRANSLATE\((.*?)\)', (FIFO / 'fifo_gk20a.c').read_text()), 'use of the macro') != 'f->userd.iova':
        fail('the stock code sets bit 34 by hand elsewhere')
    return len(count['tablet'])


def step_6(derived):
    """What step 6 did is unchanged: the same stores, self-test and table words, with the USERD where the data page was."""
    data = json.loads(STEP6_DATA.read_text())
    field = json.loads(MEMORY_FIELD.read_text())['decode']['values']
    place = {('data' if k == 'userd' else k): v for k, v in PLACE.items()}
    old = [a for a in data['accesses'] if a['kind'] == 'store']
    new = [r for r in derived[0] if r['kind'] == 'W' and r['part'] in ('mm', 'fifo', 'test')] + [
        next(r for r in derived[0] if r['kind'] == 'W' and r['part'] == 'suspend')]
    if [a['label'] for a in old] != [*(f'M{n}' for n in range(1, 10)), 'N1', 'L1'] or len(new) != len(old):
        fail('step 6 has other stores')
    known = {'fb_mmu_ctrl': int(field['OPEN_fb_mmu_ctrl'], 16)}
    for a, r in zip(old, new):
        want = int(a['set'], 16) | known.get(a['register'], 0) & int(a.get('keep', '0'), 16)
        if 'piece' in a:
            want |= place[a['piece']] >> a['shift_down'] << a['shift_up'] & 0xffffffff
        if (int(a['offset'], 16), want) != (r['at'], value(r)):
            fail(f'step 6: {a["label"]} is {value(r):08x}, not {want:08x}')
        back = field.get(f'{a["label"]}_{a["register"]}')
        if back and int(back, 16) != want:
            fail(f'step 6: the tablet read {back} after {a["label"]}')
    contents = plan(derived)
    for w in data['contents']:
        key = ('userd' if w['table'] == 'data' else w['table']), int(w['offset'], 16)
        want = int(w['set'], 16) | (place[w['piece']] >> w['shift_down'] << w['shift_up'] & 0xffffffff if 'piece' in w else 0)
        if value(contents[key]) != want:
            fail(f'step 6: {key}')
    tests = [(a['kind'][-5:].strip(), int(a['address'], 16)) for a in data['accesses'] if a['kind'].startswith('bar1')]
    mine = [({'r': 'load', 'w': 'store'}[r['kind']], r['at']) for r in derived[0] if r['kind'] in 'rw' and r['part'] == 'test']
    if tests != mine:
        fail('step 6: another self-test')
    return 'step 6: M1-M9, N1, L1, the self-test and the table words are the same; the words read back on the tablet too'


def nouveau(exe, derived):
    """The same words from nouveau v4.9, except for the named differences."""
    rows, contents = derived[0], plan(derived)
    pick = random.Random(49)
    store = {}
    for r in rows:
        if r['kind'] == 'W':
            store.setdefault((r['part'], r['at']), []).append(r)
    here, enable = 0x800000 + 8 * CHANNEL, BUSY
    for _ in range(24):
        where = places(pick, False)
        place = {n: w[0] for n, w in zip(PIECES, where)}
        order = [place[n] for n in ('pd', 'userd', 'runlist', 'channel')]
        out = subprocess.run([exe, *(f'{x:x}' for x in order), f'{0x13000 + SLOT:x}'], capture_output=True, text=True, check=True).stdout
        part, got = None, {}
        for line in out.splitlines():
            f = line.split()
            if f[0] == '#':
                part = f[1]
            else:
                got.setdefault(part, []).append((f[0], *(int(x, 16) for x in f[1:])))
        ours = lambda *k: value(contents[k], place) if k in contents else 0
        word = lambda p, at, n=0: value(store[p, at][n], place)
        words = {(PIECES[p], o): v for _, p, o, v in (w for w in got['build'] if w[0] == 'P')}
        channel = {o: v for (p, o), v in words.items() if p == 'channel'}
        differ = {o: (channel.get(o, 0), ours('channel', o)) for o in channel.keys() | {o for p, o in contents if p == 'channel'}
                  if channel.get(o, 0) != ours('channel', o)}
        directory = place['pd'] & 0xffffffff
        if differ != {0x030: (0xfffff902, 0x7ffff902), 0x0b8: (0xf8000000, 0), 0x200: (directory, directory | 4), 0x208: (0xffffffff, 0x08000fff), 0x20c: (0xff, 0)}:
            fail(f'nouveau: the instance block differs in {differ}')
        if {o for p, o in words if p == 'userd'} != set(range(0x200 * CHANNEL, 0x200 * CHANNEL + 0x200, 4)) or any(v for (p, _), v in words.items() if p == 'userd'):
            fail('nouveau: USERD')
        target = 3 << 28
        if got['init'] != [('K', enable, 0x000f0000, 0), ('W', here, word('open', here)), ('K', enable, 0x400, 0x400),
                           ('P', 4, 0, ours('runlist', 0)), ('P', 4, 4, 0), ('W', 0x2270, word('ring', 0x2270) | target), ('W', 0x2274, word('ring', 0x2274)),
                           ('R', 0x2284), ('K', enable, 0x400, 0x400)]:
            fail('nouveau: bind or runlist')
        if [('W', here, 0), ('W', 0x2634, word('close', 0x2634)), ('K', enable, 0x800, 0x800)] != [w for w in got['fini'] if w[1] in (here, 0x2634, enable) and w[0] != 'R'][::-1] or [
                w for w in got['fini'] if w[1] == 0x2274] != [('W', 0x2274, word('close', 0x2274))]:
            fail('nouveau: the way back')
        if got['push'] != [('P', 7, 0, ours('ring', 0)), ('P', 7, 4, ours('ring', 4)), ('w', 0x8c, 1)]:
            fail('nouveau: ring entry')
    if '.init = nv50_mc_init,' not in (MEMORY / 'reference/nouveau-v4.9/subdev_mc_gk20a.c').read_text() or (
            'nvkm_wr32(device, 0x000200, 0xffffffff); /* everything on */' not in (NOUVEAU / 'subdev_mc_nv50.c').read_text()):
        fail('nouveau does not switch every unit on')
    unit = once(re.findall(r'^gk20a_gr_init\(struct gf100_gr \*gr\)\n\{\n(.*?)^\}', (NOUVEAU / 'engine_gr_gk20a.c').read_text(), re.S | re.M), 'gk20a_gr_init')
    if f'nvkm_wr32(device, 0x400500, 0x{value(store["graphics", 0x400500][0]):08x});' not in unit:
        fail('nouveau opens the graphics unit in another way')
    mine, theirs = methods([ours('commands', 4 * n) for n in range(10)]), methods([w[1] for w in got['emit']])
    if [m for m, _ in mine] != [m for m, _ in theirs] or [(a, b) for a, b in zip(mine, theirs) if a != b] != [((0x1c, 0x00100002), (0x1c, 0x00000002))]:
        fail(f'nouveau: another command: {theirs}')
    return ('nouveau v4.9: the same channel set-up, bind, runlist, ring entry, preemption and unbind; the named differences are in the instance block '
            '(5 words), the runlist target and the "no wait for idle" bit of the command; it switches every unit on before any channel')


def methods(words):
    """[(method, data)] of a list of command words, by the format in cla06f.h: incrementing headers only."""
    out, n = [], 0
    while n < len(words):
        head = words[n]
        if head >> 29 != 1 or head & 0x0000f000:
            fail(f'command header {head:08x}')
        for k in range(head >> 16 & 0x1fff):
            out.append((((head & 0xfff) + k) * 4, words[n + 1 + k]))
        n += 1 + (head >> 16 & 0x1fff)
    return out


def command(contents):
    """The ring entry and the command, read by NVIDIA's class header."""
    for path, blob in CLASSES.items():
        data = path.read_bytes()
        if hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest() != blob:
            fail(f'{path.name}: not the pinned file')
    text = {p.name: p.read_text() for p in CLASSES}
    sizes = {}
    for name, body in text.items():
        c = name[:-2].upper().replace('CLA', 'NVA')
        define = lambda key: once(re.findall(rf'^#define {c}_{key}\s+\(?(\S+?)\)?$', body, re.M), f'{name}: {key}')
        want = {'SEMAPHOREA': '0x00000010', 'SEMAPHOREB': '0x00000014', 'SEMAPHOREC': '0x00000018', 'SEMAPHORED': '0x0000001C',
                'NON_STALL_INTERRUPT': '0x00000020', 'SEMAPHOREA_OFFSET_UPPER': '7:0', 'SEMAPHOREB_OFFSET_LOWER': '31:2',
                'SEMAPHORED_OPERATION_RELEASE': '0x00000002', 'SEMAPHORED_RELEASE_WFI': '20:20', 'SEMAPHORED_RELEASE_WFI_DIS': '0x00000001',
                'SEMAPHORED_RELEASE_SIZE': '24:24', 'SEMAPHORED_RELEASE_SIZE_16BYTE': '0x00000000', 'GP_ENTRY0_GET': '31:2', 'GP_ENTRY1_GET_HI': '7:0',
                'GP_ENTRY1_LENGTH': '30:10', 'DMA_INCR_ADDRESS': '11:0', 'DMA_INCR_SUBCHANNEL': '15:13', 'DMA_INCR_COUNT': '28:16',
                'DMA_INCR_OPCODE': '31:29', 'DMA_INCR_OPCODE_VALUE': '0x00000001'}
        wrong = {k: define(k) for k, v in want.items() if define(k) != v}
        if wrong:
            fail(f'{name}: {wrong}')
        sizes[name] = len(want)
    word = lambda p, o: value(contents[p, o]) if (p, o) in contents else 0
    entry = word('ring', 0) | (word('ring', 4) & 0xff) << 32, word('ring', 4) >> 10 & 0x1fffff
    page = {word('pt', 8 * n) >> 4 << 12: n << 12 for n in range(1, 64) if word('pt', 8 * n) & 1}
    if entry != (page[PLACE['commands']], 10) or [o for p, o in contents if p == 'commands' and o >= 40] or [o for p, o in contents if p == 'ring'] != [0, 4]:
        fail('the ring entry does not name the ten words')
    got = methods([word('commands', 4 * n) for n in range(10)])
    if got != [(0x10, 0), (0x14, page[PLACE['result']] + SLOT), (0x18, PAYLOAD), (0x1c, 1 << 20 | 2), (0x20, 0)] or SLOT % 16:
        fail(f'the command is {got}')
    if any(m >= 0x100 for m, _ in got):
        fail('a method for an engine')
    if page != {PLACE['userd'] + 0x1000 * n: 0x1000 * (n + 1) for n in range(16)} | {PLACE[p]: 0x11000 + 0x1000 * n for n, p in enumerate(('ring', 'commands', 'result'))}:
        fail('the window shows other pages')
    return f'command: 5 methods, all below 0x100, by {sum(sizes.values())} definitions in {len(sizes)} class headers of NVIDIA; the ring entry names its 10 words'


def manual():
    """The GV100 manual puts the same fields at the same places."""
    fifo, pbdma, ram = (p.read_text() for p in MANUAL)
    want = [(fifo, r'NV_PCCSR_CHANNEL_INST\(i\) +\(0x00800000\+\(i\)\*8\) '), (fifo, r'NV_PCCSR_CHANNEL_INST_PTR +27:0 '),
            (fifo, r'NV_PCCSR_CHANNEL_INST_TARGET_VID_MEM +0x00000000 '), (fifo, r'NV_PCCSR_CHANNEL_INST_BIND +31:31 '),
            (fifo, r'NV_PCCSR_CHANNEL\(i\) +\(0x00800004\+\(i\)\*8\) '), (fifo, r'NV_PCCSR_CHANNEL_ENABLE +0:0 '),
            (fifo, r'NV_PCCSR_CHANNEL_ENABLE_SET +10:10 '), (fifo, r'NV_PCCSR_CHANNEL_ENABLE_CLR +11:11 '), (fifo, r'NV_PCCSR_CHANNEL_STATUS +27:24 '),
            (fifo, r'NV_PCCSR_CHANNEL_BUSY +28:28 '), (fifo, r'NV_PFIFO_RUNLIST_BASE +0x00002270 '), (fifo, r'NV_PFIFO_RUNLIST_BASE_PTR +27:0 '),
            (fifo, r'NV_PFIFO_RUNLIST +0x00002274 '), (fifo, r'NV_PFIFO_RUNLIST_LENGTH +15:0 '), (fifo, r'NV_PFIFO_RUNLIST_ID +23:20 '),
            (fifo, r'NV_PFIFO_ENG_RUNLIST_BASE\(i\) +\(0x00002280\+\(i\)\*8\) '), (fifo, r'NV_PFIFO_ENG_RUNLIST_PENDING +20:20 '),
            (fifo, r'NV_PFIFO_INTR_0_RUNLIST_EVENT +30:30 '), (fifo, r'NV_PFIFO_INTR_0_CHANNEL_INTR +31:31 '), (fifo, r'NV_PFIFO_INTR_RUNLIST +0x00002A00 '),
            (ram, r'NV_RAMFC_USERD +\(2\*32\+31\):\(2\*32\+0\) '), (ram, r'NV_RAMFC_USERD_HI +\(3\*32\+31\):\(3\*32\+0\) '),
            (ram, r'NV_RAMFC_SIGNATURE +\(4\*32\+31\):\(4\*32\+0\) '), (ram, r'NV_RAMFC_GP_GET +\(5\*32\+31\):\(5\*32\+0\) '),
            (ram, r'NV_RAMFC_GP_BASE +\(18\*32\+31\):\(18\*32\+0\) '), (ram, r'NV_RAMFC_GP_BASE_HI +\(19\*32\+31\):\(19\*32\+0\) '),
            (ram, r'NV_RAMFC_TARGET +\(43\*32\+31\):\(43\*32\+0\) '), (ram, r'NV_RAMFC_SIZE_VAL +0x00000200 '),
            (ram, r'NV_RAMUSERD_GP_GET +\(34\*32\+31\):\(34\*32\+0\) '), (ram, r'NV_RAMUSERD_GP_PUT +\(35\*32\+31\):\(35\*32\+0\) '),
            (ram, r'NV_RAMUSERD_CHAN_SIZE +512 '), (pbdma, r'NV_PPBDMA_GP_ENTRY1_LENGTH +30:10 '), (pbdma, r'NV_PPBDMA_TARGET_ENGINE +4:0 '),
            (pbdma, r'NV_PPBDMA_TARGET_ENGINE_SW +31 ')]
    missing = [w for t, w in want if not re.search('^#define ' + w, t, re.M)]
    says = ['Host method - the methods listed here, below (left-shifted) address 0x100', 'Methods executed\nby Host (not by an engine), regardless of their subchannel',
            'If the engine remains in reset, when the PBDMA continues,\nthe interrupt will be fired.', 'SW needs to enable the engine',
            'the\nsemaphore timestamp will be written before the semaphore payload']
    tells = ['The RAMUSERD data structure is updated at regular intervals', 'When Host saves a GPU context\'s state to NV_RAMFC, it also writes to\nNV_RAMUSERD the values of the entries other than GP_PUT.']
    if missing or any(s not in pbdma for s in says) or any(s not in ram for s in tells):
        fail(f'GV100 manual: {missing}')
    if 'NV_PPBDMA_INTR_0_ENG_RESET ' not in pbdma or re.search(r'return 0x1000000U?;', (FIFO / 'hw_pbdma_gk20a.h').read_text()):
        fail('bit 24 of pbdma_intr_0 is not as described')
    return (f'GV100 manual: {len(want)} fields at the same places; methods below 0x100 are executed by the command unit itself; '
            'an engine of the runlist that stays in reset stalls it')


def layout():
    """Pieces apart, on their own pages, inside the megabyte of step 6."""
    edges = sorted((PLACE[n], PLACE[n] + SIZES[n]) for n in PLACE)
    if edges[0][0] < BLOCK + 0x10000 or edges[-1][1] > BLOCK + BLOCK_SIZE - 0x10000 or any(a[1] > b[0] for a, b in zip(edges, edges[1:])) or any(
            at & 0xffff for at in PLACE.values()):
        fail('the pieces overlap or touch the edge of the block')
    return step6.block()


def labels(rows):
    """M, N, L, S as in the steps before; P graphics unit, C bind, R runlist, E interrupt bits, G ring, K and Q way back; None for a repeated invalidation."""
    first = {r['at']: value(r) for r in rows if r['kind'] == 'W' and r['part'] in ('mm', 'fifo')}
    letter = dict(mm='M', fifo='M', test='N', graphics='P', open='C', ring='R', close='K', leave='Q')
    interrupts = {(0x002a00, 0x00000001): 'E1', (0x002100, 0x40000000): 'E2', (0x002100, 0x80000000): 'E3'}
    out, n = [], {}
    for r in rows:
        label = None
        if r['kind'] in 'rw':
            label = 'B' if r['part'] == 'test' else 'G'
        elif r['kind'] == 'W' and r['part'] == 'isr':
            out.append(interrupts[r['at'], value(r)])
            continue
        elif r['kind'] == 'W' and r['part'] == 'suspend':
            out.append({0x17e828: 'L1', 0x002254: 'S1', 0x002140: 'S2', 0x002528: 'S3'}[r['at']])
            continue
        elif r['kind'] == 'W' and r['part'] in ('ring', 'result') and r['at'] in (0x100cb8, 0x100cbc):
            if first[r['at']] != value(r):
                fail('a repeated invalidation has other words')
        elif r['kind'] == 'W':
            label = letter[r['part']]
        if label:
            n[label] = n.get(label, 0) + 1
        out.append(f'{label}{n[label]}' if label else None)
    return out


def tables(derived, name):
    rows, contents = derived[0], plan(derived)
    out, seen = [], set()
    for label, r in zip(labels(rows), rows):
        if r['kind'] == 'W' and label and label[0] in 'NPCREKQ' and label not in seen:
            seen.add(label)
            v = f'`{value(r):08x}`' + (f'（{CHINESE[r["piece"]]}的地址）' if 'piece' in r else '')
            if r.get('keep'):
                v = f'读到的值与 `{r["keep"]:08x}`' if not r['set'] else f'读到的值或 `{r["set"]:08x}`'
            out.append(f'| {label} | `{name[r["at"]]}` | `0x{r["at"]:06x}` | {v} |')
    out.append('')
    order = ('inst', 'pd', 'pt', 'channel', 'runlist', 'ring', 'commands')
    if {p for p, _ in contents} != {*order, 'userd'} or [k for k in contents if k[0] == 'userd'] != [('userd', 0x200 * CHANNEL + 0x8c)]:
        fail('other pieces hold something')
    for n in range(1, 17):                                  # one entry for each page of the USERD: the first and the last are printed
        if (value(contents['pt', 8 * n]), value(contents['pt', 8 * n + 4])) != ((PLACE['userd'] >> 8) + 0x10 * (n - 1) | 1, 1):
            fail('page table entries of the USERD')
    if any(value(contents['pt', 8 * n + 4]) != 1 for n in (17, 18, 19)):
        fail('page table entries')
    shown = [*(k for k in contents if k[0] not in ('userd', 'pt', 'commands')), *(('pt', 8 * n) for n in (1, 16, 17, 18, 19)), *(('commands', 4 * n) for n in range(10)),
             *OWN]
    for piece, off in sorted(set(shown), key=lambda x: (order.index(x[0]), x[1])):
        out.append(f'| {CHINESE[piece]} | `0x{PLACE[piece] + off:08x}` | `{value(contents.get((piece, off), dict(set=0))):08x}` |')
    out.append('')
    for label, r in zip(labels(rows), rows):
        if r['kind'] in 'rw' and label[0] == 'G':
            out.append(f'| {label} | {"读" if r["kind"] == "r" else "写"} | `0x{BAR1 + r["at"]:08x}` | `{r["value"]:08x}` |')
    return out


def as_json(derived, name, limits):
    rows, contents = derived[0], plan(derived)

    def word(e):
        d = dict(set='%08x' % e['set'])
        if 'piece' in e:
            d.update(piece=e['piece'], shift_down=e['down'], shift_up=e['up'])
            if e['add']:
                d['add'] = '%08x' % e['add']
        if e.get('keep'):
            d['keep'] = '%08x' % e['keep']
        return d
    out = []
    for label, r in zip(labels(rows), rows):
        d = dict(part=r['part'])
        if r['kind'] == 'W':
            d.update(kind='store', label=label or 'as before', offset='%06x' % r['at'], register=name[r['at']], **word(r))
        elif r['kind'] == 'R':
            d.update(kind='load', offset='%06x' % r['at'], register=name[r['at']])
        elif r['kind'] == 'P':
            d.update(kind='memory', table=r['at'][0], offset='%05x' % r['at'][1], **word(r))
        elif r['kind'] in 'rw':
            d.update(kind='bar1 load' if r['kind'] == 'r' else 'bar1 store', label=label, address='%08x' % r['at'], value='%08x' % r['value'])
        elif r['kind'] == 'D':
            d.update(kind='wait', us=r['at'])
        elif r['kind'] == 'A':
            d.update(kind='allocate', piece=r['at'], size='%05x' % r['size'])
        else:
            continue
        out.append(d)
    return json.dumps(dict(
        format='mocha-gpu-first-command-stock-sequence-1',
        meaning='every access of the stock code, built without an SMMU, for channel 5 in the page tables of the window, with answers that come at once; '
                'a store writes (loaded word & keep) | set | (address of piece >> shift_down << shift_up) + add',
        commit='8e2ed51f321777d3e1f21d9d72effaa9420ddd4e', command_commit='0bcf59047e84853a250cf1bb421a07ee1b230b70', accesses=out, longest_waits=limits,
        own=[dict(table=p, offset='%05x' % o, stock='%08x' % a, here='%08x' % b) for (p, o), (a, b) in OWN.items()],
        contents=[dict(table=p, offset='%05x' % o, **word(e)) for (p, o), e in sorted(contents.items()) if p != 'userd']), indent=1) + '\n'


def fresh():
    """The stock code run now: ({build: (rows, contents)}, names, longest waits, lines to print)."""
    text = load_sources()
    with tempfile.TemporaryDirectory() as folder:
        exe = compile_all(folder, text)
        derived = {b: derive(exe[b], b) for b in BUILDS}
        limits = waits(exe['physical'])
        base = derived['physical']
        name = register({**step6.load_sources(), **text}, sorted({r['at'] for r in base[0] if r['kind'] in 'RW'}))
        notes = [layout(), step_6(base), nouveau(exe['nouveau'], base), command(plan(base)), manual(),
                 f'three builds: the same order; {bit_34(derived)} words differ, all by bit 34 of an address; both instance blocks and the runlist are '
                 'physical in every build']
    if any(r.get('piece') == 'spare' for r in base[0]) or any(e.get('piece') == 'spare' for e in base[1].values()):
        fail('the spare runlist is used')
    return derived, name, limits, notes


def readme_check(lines, limits):
    readme = (HERE / 'README.md').read_text()
    lines = [x for x in lines if x]
    missing = [x for x in lines if readme.count(x) != 1]
    first = '|'.join(['[NPCREKQG]\\d', *(CHINESE[p] for p in ('inst', 'pd', 'pt', 'channel', 'runlist', 'ring', 'commands'))])
    extra = [x for x in re.findall(rf'^\| (?:{first}) \| (?:`|读 \||写 \|).*$', readme, re.M) if not any(x.startswith(y) for y in lines)]
    if missing or extra:
        fail('README tables differ:\n' + '\n'.join(missing + extra))
    for w in limits.values():
        if not re.search(r'^\| .*`0x%s`.* \| %d 秒 \|' % (w['register'], w['ms'] // 1000), readme, re.M):
            fail(f'README: longest wait {w}')
    hashes = re.findall(r'^\| `([^`]+)` \| `([0-9a-f]{64})` \|$', readme, re.M)
    wrong = [f for f, want in hashes if sha((HERE / f).read_bytes()) != want]
    listed = {(HERE / f).resolve() for f, _ in hashes}
    used = {p.resolve() for p in (Path(__file__), DATA, STEP6_DATA, MEMORY / 'stock_sequence.py', IDLE_FIELD, FIFO_FIELD, MEMORY_FIELD, KCONFIG, OLD_NOUVEAU,
                                  MEMORY / 'reference/nouveau-v4.9/subdev_mc_gk20a.c',
                                  *SOURCES, *step6.SOURCES, step6.TREE, *MANUAL, *(p for p in REF.rglob('*') if p.is_file()))}
    if wrong or used - listed or len(listed) != len(hashes):
        fail(f'README hashes: wrong {wrong}, missing {sorted(map(str, used - listed))}, {len(hashes) - len(listed)} twice')
    return len(hashes)


def main():
    ap = argparse.ArgumentParser()
    for option in ('--table', '--json', '--check'):
        ap.add_argument(option, action='store_true')
    a = ap.parse_args()
    derived, name, limits, notes = fresh()
    base = derived['physical']
    lines, data = tables(base, name), as_json(base, name, limits)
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
        rows = base[0]
        print(f'OK: {sum(r["kind"] == "W" for r in rows)} register stores, {len(base[1])} words in memory, {sum(r["kind"] in "rw" for r in rows)} window accesses')


if __name__ == '__main__':
    main()

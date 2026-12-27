/* SPDX-License-Identifier: GPL-2.0 */
/* All of ../hw against the GPU in ../model: starts, work of several address spaces, every way in which it can go wrong, and
 * what is left behind each time. Virtual time; no device is touched. host.py builds and runs it. */
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../model/model.h"
#include "../hw/regs.h"
#include "blocks.h"

#define BASE	0x90000000ull
#define BYTES	(96u << 20)

static struct gk20a g;
static struct gk_model m;
static u8 *memory;
static u32 used;				/* pages */
static u64 *kernel;				/* the leaf table that all have in common */
static u32 kernel_used;
static u64 now;

/* what goes wrong */
static u32 reads, bad_read, bad_rest;		/* the n-th load from the GPU gives an error word; and all after it */
static u32 soc_reads, bad_soc, bad_value;	/* the n-th load from a unit around it gives this */
static u32 stops, stop_at;
static u32 takes, refuse_take, maps, refuse_map;
static int quiet;				/* the model's complaints are part of the test */
static u32 bus_taken, buses, refuse_bus;		/* the power chip's bus; from the n-th time on somebody else keeps it */

static u32 troubles, interrupts, checks, failed;
static const char *part = "";

#define CHECK(c) do { ++checks; if (!(c)) { ++failed; printf("NOT TRUE: %s, line %d: %s\n", part, __LINE__, #c); } } while (0)

/* ------------------------------------------------------------------ the world */

static void *page_of(void *c, u64 pa)
{
	(void)c;
	return pa >= BASE && pa < BASE + BYTES ? memory + (pa - BASE) : 0;
}

static void leave(void *c, void *p) { (void)c; (void)p; }
static u64 clock_of(void *c) { (void)c; return now; }

static void trouble(void *c, const char *what, u32 a, u32 b)
{
	(void)c;
	if (quiet)
		return;
	++troubles;
	printf("TROUBLE: %s: %s %x %x\n", part, what, a, b);
}

static u32 os_read(void *c, u32 block, u32 offset)
{
	u32 v = gk_model_read(&m, block, offset);

	(void)c;
	CHECK(block != GK_I2C || bus_taken);
	if (block == GK_BAR0 && ++reads >= bad_read && bad_read && (bad_rest || reads == bad_read))
		return 0xbadf1100;
	if (block != GK_BAR0 && block != GK_BAR1 && ++soc_reads == bad_soc)
		return bad_value;
	return v;
}

static void os_write(void *c, u32 block, u32 offset, u32 v)
{
	(void)c;
	CHECK(block != GK_I2C || bus_taken);
	gk_model_write(&m, block, offset, v);
}

static void os_wait(void *c, u32 us)
{
	(void)c;
	now += us;
	gk_model_step(&m);
	if (gk_model_line(&m)) {
		++interrupts;
		CHECK(gk_interrupt(&g));
		CHECK(!gk_model_line(&m));	/* shut until somebody has looked */
	}
}

/* Up to that long: an interrupt ends it. */
static void os_rest(void *c, u32 us)
{
	u32 step;

	for (; us && !g.pending; us -= step) {
		step = us < 8 ? us : 8;
		os_wait(c, step);
	}
}

static u64 os_time(void *c) { (void)c; return now++; }
static void os_barrier(void *c) { (void)c; }
static int os_stop(void *c) { (void)c; return stop_at && ++stops >= stop_at; }
static void os_settle(void *c) { (void)c; }
static void os_stage(void *c, u32 at) { (void)c; CHECK(at == g.at); }

static int os_bus(void *c, int take)
{
	(void)c;
	if (take) {
		CHECK(!bus_taken);
		if (++buses >= refuse_bus && refuse_bus)
			return 0;
	} else {
		/* whoever comes next must find empty queues */
		CHECK(bus_taken && ((gk_model_read(&m, GK_I2C, 0x60) & 0xff) == 0x80 || bad_soc));
	}
	bus_taken = (u32)take;
	return 1;
}

static u64 pages(u32 count)
{
	u64 pa = BASE + ((u64)used << 12);

	if (used + count > BYTES >> 12)
		return 0;
	used += count;
	return pa;
}

static void *os_take(void *c, u32 bytes, u64 *pa)
{
	(void)c;
	if (++takes == refuse_take)
		return 0;
	*pa = pages(bytes >> 12);
	return *pa ? page_of(0, *pa) : 0;
}

static u64 os_map(void *c, u64 pa, u32 count, u32 how)
{
	u32 first = kernel_used, i;

	(void)c;
	if (++maps == refuse_map)
		return 0;
	for (i = 0; i < count; ++i)
		kernel[first + i] = (pa + ((u64)i << 12)) >> 8 | 1 | (how == GK_READ_ONLY ? 4 : 0) | (how == GK_CACHED ? 0 : 1ull << 32);
	kernel_used += count + 1;
	return 0xff8000000ull + ((u64)first << 12);
}

/* ------------------------------------------------------------------ address spaces of programs */

struct space { u64 *root, *leaf; u64 pa; };

static struct space space(void)
{
	struct space s;
	u64 leaf = pages(64);

	s.pa = pages(1);
	s.root = page_of(0, s.pa);
	s.leaf = page_of(0, leaf);
	s.root[0] = (leaf >> 8 | 5) << 32;
	s.root[GK_KERNEL_ENTRY] = ((u64)(BASE + ((u8 *)kernel - memory)) >> 8 | 5) << 32;
	return s;
}

static void map_page(struct space *s, u64 va, u64 pa, int read_only)
{
	s->leaf[va >> 12 & 0x7fff] = pa ? pa >> 8 | 1 | (read_only ? 4 : 0) | 1ull << 32 : 0;
}

static u32 *at(u64 pa) { return page_of(0, pa); }

/* ------------------------------------------------------------------ parts of the test */

static u8 *file;
static u32 file_bytes;

static void world(void)
{
	used = 1;
	memset(memory, 0, BYTES);
	kernel = page_of(0, pages(64));
	kernel_used = 1;
	memset(&g, 0, sizeof(g));
	free(m.log);
	free(m.bar0);
	memset(&m, 0, sizeof(m));
	m.bar0 = calloc(1, 0x1000000);
	m.io = (struct gk_model_io){ 0, page_of, leave, trouble, clock_of };
	gk_model_reset(&m);
	g.os = (struct gk_os){ 0, os_read, os_write, os_wait, os_rest, os_time, os_barrier, os_take, os_map, os_stop, os_settle, os_stage,
				os_bus };
	g.firmware = file;
	g.firmware_bytes = file_bytes;
	g.kernel_leaf = BASE + (u64)((u8 *)kernel - memory);
	soc_reads = bad_soc = 0;
	reads = bad_read = bad_rest = stops = stop_at = takes = refuse_take = maps = refuse_map = 0;
	bus_taken = buses = refuse_bus = 0;
	quiet = 0;
}

static void notes(void)
{
	u32 i;

	for (i = g.notes > GK_NOTES ? g.notes - GK_NOTES : 0; i < g.notes; ++i)
		printf("  %.4s %08x %08x %u\n", (char *)&g.note[i % GK_NOTES].what, g.note[i % GK_NOTES].a, g.note[i % GK_NOTES].b,
		       g.note[i % GK_NOTES].us);
}

static void whole_start(void)
{
	part = "start";
	CHECK(!gk_prepare(&g));
	CHECK(!gk_start(&g, 1));
	if (g.error) {
		notes();
		exit(1);
	}
	CHECK(g.at == GK_AT_DONE && g.graphics && g.irq && g.on && g.remap);
	CHECK(m.clears == 1 && m.jobs >= 6);
	CHECK(g.image_bytes == 60160 && g.zcull_bytes == 67840 && g.counter_bytes == 2048);
	printf("start with graphics: %u us of virtual time, PLL %u, firmware %u\n", g.start_us, g.pll_us, g.ready_us);
	gk_stop(&g);
	CHECK(gk_model_off(&m));
	CHECK(gk_service(&g) == GK_STOPPED);
	CHECK(!gk_interrupt(&g));
	CHECK(!gk_start(&g, 0));
	CHECK(g.at == GK_AT_DONE && !g.graphics && m.clears == 1);
	printf("start without graphics: %u us\n", g.start_us);
}

/* Several address spaces, the same addresses in all, different memory behind them. */
static void work(void)
{
	struct space s[5];
	struct gk_channel *c[5];
	u64 pa[5][8];
	u32 i, k, n, wrong = 0;

	part = "work";
	CHECK(!gk_prepare(&g));
	CHECK(!gk_start(&g, 1));
	for (i = 0; i < 5; ++i) {
		s[i] = space();
		for (k = 0; k < 8; ++k) {
			pa[i][k] = pages(1);
			map_page(&s[i], 0x100000 + k * 0x1000, pa[i][k], 0);
			for (n = 0; n < 1024; ++n)
				at(pa[i][k])[n] = i << 24 | k << 16 | n;
		}
		c[i] = gk_open(&g, i & 1 ? 0 : s[i].pa);
		CHECK(c[i] && c[i] != g.own);
		if (i & 1) {
			CHECK(!c[i]->bound);			/* no address space yet */
			CHECK(!gk_set_root(&g, c[i], s[i].pa));
		}
		CHECK(c[i]->bound && c[i]->graphics);
	}
	for (i = 0; i < 5; ++i) {
		CHECK(!gk_copy(&g, c[i], 0x104010, 0x100020, 0x2ff0, 100000));
		CHECK(!gk_fill(&g, c[i], 0x103100, 0xabcd0000 + i, 0x200, 100000));
	}
	for (i = 0; i < 5; ++i)
		for (n = 0; n < 8 * 1024; ++n) {
			u32 is = at(pa[i][n / 1024])[n % 1024], was = i << 24 | n / 1024 << 16 | n % 1024;

			if (4 * n >= 0x4010 && 4 * n < 0x4010 + 0x2ff0)
				was = i << 24 | (n - 0x3ff0 / 4) / 1024 << 16 | (n - 0x3ff0 / 4) % 1024;
			if (4 * n >= 0x3100 && 4 * n < 0x3300)
				was = 0xabcd0000 + i;
			wrong += is != was;
		}
	CHECK(!wrong);

	/* another directory for the same channel, and none */
	part = "another directory";
	CHECK(!gk_set_root(&g, c[0], s[1].pa));
	CHECK(!gk_fill(&g, c[0], 0x100000, 0x11111111, 64, 100000));
	CHECK(at(pa[1][0])[0] == 0x11111111 && at(pa[0][0])[0] == 0 && at(pa[1][0])[16] == (1 << 24 | 16));
	CHECK(!gk_set_root(&g, c[0], 0));
	CHECK(gk_fill(&g, c[0], 0x100000, 0x22222222, 64, 100000) == GK_STOPPED);
	CHECK(!gk_set_root(&g, c[0], s[0].pa));
	CHECK(!gk_fill(&g, c[0], 0x100000, 0x33333333, 64, 100000));
	CHECK(at(pa[0][0])[0] == 0x33333333 && at(pa[1][0])[0] == 0x11111111);

	/* a page moves: the old place is used until the TLB is told */
	part = "TLB";
	k = 0x100000 >> 12;
	(void)k;
	map_page(&s[2], 0x100000, pa[3][7], 0);
	CHECK(!gk_flush_tlb(&g, s[2].pa));
	CHECK(!gk_fill(&g, c[2], 0x100000, 0x44444444, 4096, 100000));
	CHECK(at(pa[3][7])[1023] == 0x44444444 && at(pa[2][0])[1023] == (2 << 24 | 1023));

	/* everything again after a new start: the channels are still there */
	part = "work after a new start";
	CHECK(!gk_start(&g, 1));
	for (i = 0; i < 5; ++i) {
		CHECK(c[i]->bound && c[i]->graphics);
		CHECK(!gk_fill(&g, c[i], 0x101000, 0x55550000 + i, 4096, 100000));
		CHECK(at(pa[i][1])[0] == 0x55550000 + i && at(pa[i][1])[1023] == 0x55550000 + i);
	}
	for (i = 0; i < 5; ++i)
		gk_close(&g, c[i]);
	CHECK(!troubles);
}

/* Buffers as programs hand them over: words in their own memory. */
static struct gk_channel *program(struct space *s, u64 *buffer, u64 *data)
{
	struct gk_channel *c;

	*s = space();
	*buffer = pages(4);
	*data = pages(1);
	map_page(s, 0x200000, *buffer, 0);
	map_page(s, 0x201000, *buffer + 0x1000, 0);
	map_page(s, 0x202000, *buffer + 0x2000, 0);
	map_page(s, 0x203000, *buffer + 0x3000, 0);
	map_page(s, 0x300000, *data, 0);
	map_page(s, 0x301000, *data, 1);
	c = gk_open(&g, s->pa);
	CHECK(c != 0);
	return c;
}

static u32 store(u32 *w, u64 va, u32 value)
{
	w[0] = 0x20040004;			/* a semaphore: address, value, "release" without waiting */
	w[1] = (u32)(va >> 32);
	w[2] = (u32)va;
	w[3] = value;
	w[4] = 0x01100002;
	return 5;
}

static u32 wait_for(u32 *w, u64 va, u32 value)
{
	w[0] = 0x20040004;
	w[1] = (u32)(va >> 32);
	w[2] = (u32)va;
	w[3] = value;
	w[4] = 0x00001001;
	return 5;
}

static u32 d3(u32 *w, u32 method, u32 value)
{
	w[0] = 0x20010000;
	w[1] = 0xa297;
	w[2] = 0x20010000 | method >> 2;
	w[3] = value;
	return 4;
}

static void submissions(void)
{
	struct space s;
	struct gk_channel *c;
	struct gk_segment seg[3];
	u64 buffer, data;
	u32 *w, i, n, e, most, came;

	part = "submissions";
	c = program(&s, &buffer, &data);
	w = at(buffer);
	n = store(w, 0x300000, 0x1001);
	store(at(buffer + 0x1000), 0x300010, 0x1002);
	store(at(buffer + 0x2000), 0x300020, 0x1003);
	for (i = 0; i < 3; ++i) {
		seg[i].va = 0x200000 + i * 0x1000;
		seg[i].bytes = 4 * n;
	}
	os_wait(0, 1);
	CHECK(!gk_service(&g));
	came = interrupts;
	for (i = 0; i < 500; ++i) {		/* many times around the ring and the fences */
		at(data)[0] = at(data)[4] = at(data)[8] = 0;
		CHECK(!gk_submit(&g, c, seg, 1 + i % 3));
		CHECK(!gk_finish(&g, c, 100000));
		os_wait(0, 1);
		CHECK(!gk_service(&g) && interrupts == came + i + 1);	/* one for each, and the line is open again */
		CHECK(at(data)[0] == 0x1001 && at(data)[4] == (i % 3 > 0 ? 0x1002 : 0) && at(data)[8] == (i % 3 > 1 ? 0x1003 : 0));
	}
	/* a job that waits; those behind it wait with it, until there is no more room */
	part = "a job that waits";
	n = wait_for(w, 0x300030, 7);
	n += store(w + n, 0x300000, 0x2001);
	seg[0].bytes = 4 * n;
	at(data)[0] = 0;
	most = 0;
	while (!(e = (u32)gk_submit(&g, c, seg, 1)))
		++most;
	CHECK(e == GK_TIMEOUT && most == 63);	/* 127 entries, two for each */
	CHECK(!gk_done(&g, c) && !at(data)[0]);
	CHECK(gk_finish(&g, c, 5000) == GK_TIMEOUT);
	at(data)[12] = 7;
	CHECK(!gk_finish(&g, c, 5000));
	CHECK(at(data)[0] == 0x2001);
	CHECK(!gk_submit(&g, c, seg, 1) && !gk_finish(&g, c, 5000));
	/* what may not even be tried */
	part = "wrong pieces";
	i = c->put;
	seg[1].bytes = 0;
	CHECK(gk_submit(&g, c, seg, 2) == GK_FAULT && c->put == i);
	seg[1].bytes = 20;
	seg[1].va = 1ull << 36;
	CHECK(gk_submit(&g, c, seg, 2) == GK_FAULT && c->put == i);
	seg[1].va = 0x200002;
	CHECK(gk_submit(&g, c, seg, 2) == GK_FAULT && c->put == i);
	CHECK(!gk_submit(&g, c, seg, 0) && !gk_finish(&g, c, 5000));	/* only a fence */

	part = "methods for the driver";
	i = g.methods_done;
	n = d3(w, 0x1528, 1);
	n += d3(w + n, 0x1280, 0x100);
	n += d3(w + n, 0x02dc, 0x80);
	n += store(w + n, 0x300000, 0x3001);
	seg[0].bytes = 4 * n;
	CHECK(!gk_submit(&g, c, seg, 1) && !gk_finish(&g, c, 100000));
	CHECK(at(data)[0] == 0x3001 && g.methods_done == i + 3);
	gk_close(&g, c);
	CHECK(!troubles);
}

/* Each of these ends the work of all; a new start brings everything back. */
static void faults(void)
{
	static const char *const name[] = { "a page that is not there", "a store to a read-only page", "past the end of the memory",
		"words that are not there", "a method that nobody knows", "a job that never ends", "someone wants to stop" };
	struct space s;
	struct gk_channel *c, *other;
	struct gk_segment seg;
	u64 buffer, data, buffer2, data2;
	u32 *w, i, n;
	int e;

	c = program(&s, &buffer, &data);
	other = program(&s, &buffer2, &data2);
	gk_set_root(&g, other, s.pa);
	w = at(buffer);
	for (i = 0; i < 7; ++i) {
		part = name[i];
		seg.va = 0x200000;
		n = i == 0 ? store(w, 0x500000, 1) : i == 1 ? store(w, 0x301000, 1) : i == 2 ? store(w, 0xf00000000ull, 1) :
		    i == 4 ? d3(w, 0xfb8, 1) : wait_for(w, 0x300030, 99);
		if (i == 3)
			seg.va = 0x600000;
		seg.bytes = 4 * n;
		stops = 0;
		stop_at = i == 6 ? 20 : 0;
		CHECK(!gk_submit(&g, c, &seg, 1));
		e = gk_finish(&g, c, 100000);
		CHECK(e == (i < 5 ? GK_FAULT : i == 5 ? GK_TIMEOUT : GK_STOPPED));
		stop_at = 0;
		if (i < 4)
			CHECK(g.fault[0] >> 28 & 1 && g.fault[1] == 1 << 7 &&
			      (((u64)g.fault[4] << 32 | g.fault[3]) == (i == 0 ? 0x500000 : i == 1 ? 0x301000 : i == 2 ? 0xf00000000ull : 0x600000)));
		if (i == 4)
			CHECK(g.fault[0] == 0x10 && g.fault[1] == 0xa2970fb8 && g.fault[2] == 1);
		CHECK(!gk_start(&g, 1));
		CHECK(c->bound && c->graphics && other->bound && other->graphics);
		n = store(w, 0x300000, 0x4000 + i);
		seg.va = 0x200000;
		seg.bytes = 4 * n;
		CHECK(!gk_submit(&g, c, &seg, 1) && !gk_finish(&g, c, 100000) && at(data)[0] == 0x4000 + i);
		CHECK(!gk_fill(&g, other, 0x300000, 0x5000 + i, 4096, 100000) && at(data2)[1023] == 0x5000 + i);
	}
	part = "ends of faults";
	gk_close(&g, c);
	gk_close(&g, other);
	gk_stop(&g);
	CHECK(gk_model_off(&m));
	CHECK(!troubles);
}

/* A GPU that does not do what it should: which reason comes back, and what still works. */
static void broken(void)
{
	static const struct { const char *name; u32 off; int error, at, without; } way[] = {
		{ "no lock", offsetof(struct gk_model, no_lock), GK_CLOCK, GK_AT_CLOCK, 0 },
		{ "no window", offsetof(struct gk_model, no_window), GK_WINDOW, GK_AT_WINDOW, 0 },
		{ "firmware that does not start", offsetof(struct gk_model, no_firmware), GK_FIRMWARE, GK_AT_FIRMWARE, 1 },
		{ "no clear", offsetof(struct gk_model, no_clear), GK_PIXELS, GK_AT_GRAPHICS_TEST, 1 },
		{ "no remap", offsetof(struct gk_model, no_remap), GK_OK, GK_AT_DONE, 1 },
		{ "remap that is refused", offsetof(struct gk_model, fault_remap), GK_OK, GK_AT_DONE, 1 },
	};
	u64 begin;
	u32 i;
	int e;

	for (i = 0; i < sizeof(way) / sizeof(way[0]); ++i) {
		world();
		part = way[i].name;
		quiet = 1;
		*(int *)((char *)&m + way[i].off) = 1;
		CHECK(!gk_prepare(&g));
		e = gk_start(&g, 1);
		CHECK(e == way[i].error && g.at == (u32)way[i].at);
		if (e)
			CHECK(gk_model_off(&m) && !g.on);
		else
			CHECK(g.no_remap && !g.remap);
		if (i == 5)
			CHECK(m.switched_on == 2);
		if (e == GK_FIRMWARE)
			CHECK(g.dumped == 35);
		e = gk_start(&g, 0);
		CHECK((e == 0) == way[i].without);
		if (e)
			CHECK(gk_model_off(&m));
		*(int *)((char *)&m + way[i].off) = 0;
		CHECK(!gk_start(&g, 1) && g.graphics);
		gk_stop(&g);
		CHECK(gk_model_off(&m));
	}
	world();
	part = "a wish to stop while the firmware does not answer";
	quiet = 1;
	m.no_firmware = 1;
	CHECK(!gk_prepare(&g));
	begin = now;
	stop_at = 60;						/* a start asks 44 times, the wait for the firmware goes on for 3 s */
	CHECK(gk_start(&g, 1) == GK_STOPPED && now - begin < 100000);
	CHECK(gk_model_off(&m) && g.at == GK_AT_FIRMWARE);

	world();
	part = "another file";
	file[1000] ^= 1;
	CHECK(!gk_prepare(&g) && !g.firmware);
	CHECK(!gk_start(&g, 1) && !g.graphics);
	file[1000] ^= 1;

	world();
	part = "left on";
	CHECK(!gk_prepare(&g) && !gk_start(&g, 1));
	gk_model_write(&m, GK_BAR0, 0x140, 0);
	g.on = g.irq = g.graphics = 0;				/* a new driver knows nothing of the old one */
	CHECK(!gk_start(&g, 1));
	CHECK(m.switched_on == 2);
	gk_stop(&g);

	world();
	part = "a state that nobody knows";
	m.clock = 0x01000000;					/* the clock's source: ours never sets that */
	CHECK(!gk_prepare(&g));
	e = gk_start(&g, 1);
	CHECK(!e);						/* switched off properly it is the known state again */
	gk_stop(&g);
	CHECK(gk_model_off(&m));

	world();
	part = "no memory";
	for (i = 1;; ++i) {
		takes = 0;
		refuse_take = i;
		e = gk_prepare(&g);
		if (!e)
			break;
		CHECK(e == GK_NO_MEMORY);
		world();
	}
	refuse_take = 0;
	CHECK(i > 15 && !gk_start(&g, 1));
	world();
	for (i = 1; maps = 0, refuse_map = i, (e = gk_prepare(&g)) != 0; ++i)	/* goes on where it stopped */
		CHECK(e == GK_NO_MEMORY);
	refuse_map = 0;
	CHECK(!gk_start(&g, 1));

	world();
	part = "somebody keeps the power chip's bus";
	quiet = 1;
	refuse_bus = 1;
	CHECK(!gk_prepare(&g));
	CHECK(gk_start(&g, 1) == GK_BUS && !m.switched_on && !bus_taken);
	refuse_bus = 0;
	CHECK(!gk_start(&g, 1) && g.graphics && !bus_taken);
	refuse_bus = 1;
	gk_stop(&g);						/* all but the rail */
	CHECK(!g.on && !gk_model_off(&m) && m.clamp == 1 && !bus_taken);
	refuse_bus = 0;
	CHECK(!gk_start(&g, 1) && g.graphics);
	gk_stop(&g);
	CHECK(gk_model_off(&m) && !bus_taken);
}

/* ------------------------------------------------------------------ pictures */

#define ART	0x1000000ull				/* where the first one lies; each has 4 MiB */
#define ART_PAGES 1024

static const struct { u32 id, bytes; } kinds[] = {
	{ GK_BGRA8, 4 }, { GK_BGRX8, 4 }, { GK_RGBA8, 4 }, { GK_RGBX8, 4 }, { GK_RGB10A2, 4 }, { GK_BGR10A2, 4 }, { GK_B5G6R5, 2 },
	{ GK_RGBA16F, 8 },
};
#define KINDS (sizeof(kinds) / sizeof(kinds[0]))

static u64 art_pa[3];
static u32 luck = 4711;
static u32 any(u32 n) { return ((luck = luck * 1103515245u + 12345u) >> 8 & 0xffffff) % n; }

static u32 bytes_of(const struct gk_surface *s)
{
	u32 i;

	for (i = 0; kinds[i].id != s->format; ++i)
		;
	return kinds[i].bytes;
}

static u8 *pixel_at(const struct gk_surface *s, u32 x, u32 y)
{
	return (u8 *)page_of(0, art_pa[(s->va - ART) >> 22]) + pixel_offset(s, bytes_of(s), x, y);
}

static struct gk_surface art(u32 which, u32 width, u32 height, u32 kind, int blocks)
{
	struct gk_surface s = { ART + ((u64)which << 22), width, height, 0, 0, kinds[kind].id };

	if (blocks)
		s.blocks = any(6) << 4;
	else
		s.pitch = ((width * kinds[kind].bytes + 63) & ~63u) + 64 * any(3);
	CHECK(gk_surface_bytes(&s) && gk_surface_bytes(&s) <= ART_PAGES * 4096);
	return s;
}

static void noise(u32 which, u32 mask)
{
	u32 *w = at(art_pa[which]), i;

	for (i = 0; i < ART_PAGES * 1024; ++i)
		w[i] = mask & (luck = luck * 1103515245u + 12345u);
}

/* A color in 256 levels; ~0: it has none */
static void levels(const struct gk_surface *s, u32 x, u32 y, int out[4])
{
	const u8 *p = pixel_at(s, x, y);
	u32 v = 0;

	memcpy(&v, p, bytes_of(s) == 2 ? 2 : 4);
	out[3] = -1;
	switch (s->format) {
	case GK_BGRA8:
		out[3] = p[3];			/* fall through */
	case GK_BGRX8:
		out[0] = p[2], out[1] = p[1], out[2] = p[0];
		break;
	case GK_RGBA8:
		out[3] = p[3];			/* fall through */
	case GK_RGBX8:
		out[0] = p[0], out[1] = p[1], out[2] = p[2];
		break;
	case GK_RGB10A2:
	case GK_BGR10A2:
		out[s->format == GK_RGB10A2 ? 0 : 2] = (int)((v & 1023) * 255 / 1023);
		out[1] = (int)((v >> 10 & 1023) * 255 / 1023);
		out[s->format == GK_RGB10A2 ? 2 : 0] = (int)((v >> 20 & 1023) * 255 / 1023);
		break;
	case GK_B5G6R5:
		out[0] = (int)((v >> 11) * 255 / 31);
		out[1] = (int)((v >> 5 & 63) * 255 / 63);
		out[2] = (int)((v & 31) * 255 / 31);
		break;
	default:
		CHECK(0);
	}
}

static int same(const struct gk_surface *a, u32 ax, u32 ay, const struct gk_surface *b, u32 bx, u32 by)
{
	int p[4], q[4], i, coarse = a->format == GK_B5G6R5 || b->format == GK_B5G6R5 ? 5 : 1;

	if (a->format == GK_RGBA16F || b->format == GK_RGBA16F)
		return a->format != b->format || !memcmp(pixel_at(a, ax, ay), pixel_at(b, bx, by), 8);
	levels(a, ax, ay, p);
	levels(b, bx, by, q);
	for (i = 0; i < 4; ++i)
		if (abs(p[i] - q[i]) > coarse && p[i] >= 0 && q[i] >= 0)
			return 0;
	return 1;
}

static int covered(const struct gk_blit *b, const struct gk_rect *r, u32 count, int x, int y)
{
	u32 i;

	if (x < b->dst.left || x >= b->dst.right || y < b->dst.top || y >= b->dst.bottom)
		return 0;
	for (i = 0; i < count; ++i)
		if (x >= r[i].left && x < r[i].right && y >= r[i].top && y < r[i].bottom)
			return 1;
	return 0;
}

static struct gk_rect rect(int left, int top, int right, int bottom)
{
	return (struct gk_rect){ left, top, right, bottom };
}

static void pictures(void)
{
	static struct gk_rect r[400];
	static u8 *before;
	struct space s;
	struct gk_channel *c;
	struct gk_blit b;
	struct gk_surface half;
	u64 va = 0;
	u32 i, k, x, y, n, w, h, jobs, wrong, done = 0;
	int write = 0, dx, dy, color[4];

	before = malloc(ART_PAGES * 4096);
	world();
	part = "pictures";
	CHECK(!gk_prepare(&g) && !gk_start(&g, 1));
	s = space();
	for (i = 0; i < 3; ++i) {
		art_pa[i] = pages(ART_PAGES);
		for (k = 0; k < ART_PAGES; ++k)
			map_page(&s, ART + ((u64)i << 22) + k * 4096, art_pa[i] + k * 4096, 0);
	}
	c = gk_open(&g, s.pa);
	CHECK(c != 0);

	/* as large as it was: every pair of formats, every way to store them, any parts of it */
	for (i = 0; i < 4 * KINDS * KINDS; ++i) {
		memset(&b, 0, sizeof(b));
		w = 1 + any(90), h = 1 + any(70);
		b.from = art(0, w + any(20), h + any(20), i / 4 % KINDS, i & 1);
		b.to = art(1, w + any(20), h + any(20), i / 4 / KINDS, i & 2);
		noise(0, b.from.format == GK_RGBA16F ? 0xbfffbfff : ~0u);	/* numbers, not infinities */
		noise(1, ~0u);
		memcpy(before, at(art_pa[1]), ART_PAGES * 4096);
		x = any(b.from.width - w + 1), y = any(b.from.height - h + 1);
		dx = (int)any(b.to.width - w + 1), dy = (int)any(b.to.height - h + 1);
		if (i % 16 == 7)
			dx -= 9, dy -= 5;			/* the window lies partly outside */
		if (i % 16 == 11)
			dx += 9, dy += 25;
		b.src = rect((int)x, (int)y, (int)(x + w), (int)(y + h));
		b.dst = rect(dx, dy, dx + (int)w, dy + (int)h);
		n = 1 + any(6);
		for (k = 0; k < n; ++k) {
			r[k].left = dx - 3 + (int)any(w + 3), r[k].top = dy - 3 + (int)any(h + 3);
			r[k].right = r[k].left + (int)any(w), r[k].bottom = r[k].top + (int)any(h);
		}
		if (i % 3 == 0)
			r[0] = b.dst, n = 1;
		CHECK(gk_blit_ok(&b));
		CHECK(!gk_blit(&g, c, &b, r, n, 1000000));
		wrong = 0;
		for (dy = 0; dy < (int)b.to.height; ++dy)
			for (dx = 0; dx < (int)b.to.width; ++dx)
				if (covered(&b, r, n, dx, dy))
					wrong += !same(&b.from, (u32)(dx - b.dst.left) + x, (u32)(dy - b.dst.top) + y, &b.to, (u32)dx,
						       (u32)dy), ++done;
				else
					wrong += memcmp(pixel_at(&b.to, (u32)dx, (u32)dy), before + (pixel_at(&b.to, (u32)dx, (u32)dy) -
							(u8 *)at(art_pa[1])), bytes_of(&b.to)) != 0;
		CHECK(!wrong);
	}

	/* larger and smaller: in parts it must look as in one piece, and like the source */
	for (i = 0; i < 40; ++i) {
		memset(&b, 0, sizeof(b));
		b.from = art(0, 20 + any(100), 20 + any(100), i % 6, i & 1);
		for (y = 0; y < b.from.height; ++y)		/* brighter from left to right, and from top to bottom */
			for (x = 0; x < b.from.width; ++x) {
				u32 p = 0x01010101u * (x * 100 / b.from.width + y * 100 / b.from.height);

				if (b.from.format == GK_RGB10A2 || b.from.format == GK_BGR10A2)
					p = (p & 255) * 4 * (1 | 1 << 10 | 1 << 20);
				memcpy(pixel_at(&b.from, x, y), &p, 4);
			}
		b.to = art(1, 20 + any(150), 20 + any(150), any(6), i & 2);
		noise(1, ~0u);
		noise(2, ~0u);
		b.src = rect(0, 0, (int)b.from.width, (int)b.from.height);
		b.dst = rect(0, 0, (int)b.to.width, (int)b.to.height);
		if (i % 5 == 4)
			b.dst = rect(-7, -3, (int)b.to.width + 11, (int)b.to.height + 2);
		CHECK(!gk_blit(&g, c, &b, &b.dst, 1, 1000000));
		for (y = 0, wrong = 0; y < b.to.height; y += 3)
			for (x = 0; x < b.to.width; x += 3) {
				w = (u32)(b.dst.right - b.dst.left), h = (u32)(b.dst.bottom - b.dst.top);
				n = (u32)((int)x - b.dst.left) * 100 / w + (u32)((int)y - b.dst.top) * 100 / h;
				levels(&b.to, x, y, color);
				wrong += abs(color[1] - (int)n) > 14 || abs(color[0] - color[2]) > 1;
			}
		CHECK(!wrong);
		half = b.to;
		b.to.va += 1 << 22;
		for (n = 0, y = 0; y < 20; ++y)
			for (x = 0; x < 20; ++x, ++n) {
				w = (u32)(b.dst.right - b.dst.left), h = (u32)(b.dst.bottom - b.dst.top);
				r[n] = rect(b.dst.left + (int)(x * w / 20), b.dst.top + (int)(y * h / 20),
					    b.dst.left + (int)((x + 1) * w / 20), b.dst.top + (int)((y + 1) * h / 20));
			}
		jobs = m.blits;
		CHECK(!gk_blit(&g, c, &b, r, n, 1000000));
		CHECK(m.blits - jobs > 200);
		for (y = 0, wrong = 0; y < b.to.height; ++y)
			for (x = 0; x < b.to.width; ++x)
				wrong += !same(&half, x, y, &b.to, x, y);
		CHECK(!wrong);
	}

	/* twice as large: between two columns lie two that are a quarter and three quarters of the way, not two pairs of equals */
	memset(&b, 0, sizeof(b));
	b.from = art(0, 64, 64, 0, 1);
	b.to = art(1, 128, 128, 0, 0);
	for (y = 0; y < 64; ++y)
		for (x = 0; x < 64; ++x)
			memset(pixel_at(&b.from, x, y), x & 1 ? 200 : 0, 4);
	b.src = rect(0, 0, 64, 64);
	b.dst = rect(0, 0, 128, 128);
	CHECK(!gk_blit(&g, c, &b, &b.dst, 1, 1000000));
	for (y = 0, wrong = 0; y < 128; ++y)
		for (x = 1; x < 127; ++x) {
			levels(&b.to, x, y, color);
			wrong += abs(color[1] - ((x - 1) % 4 == 0 || (x - 1) % 4 == 3 ? 50 : 150)) > 3;
		}
	CHECK(!wrong);

	/* one color */
	for (i = 0; i < 2 * KINDS; ++i) {
		memset(&b, 0, sizeof(b));
		b.to = art(1, 300, 200, i / 2, i & 1);
		noise(1, ~0u);
		b.fill = 1;
		b.color = 0xff8000ff;
		b.dst = rect(10, 20, 290, 190);
		r[0] = rect(0, 0, 100, 100);
		r[1] = rect(200, 100, 300, 200);
		CHECK(!gk_blit(&g, c, &b, r, 2, 1000000));
		for (y = 20, wrong = 0; y < 190; ++y)
			for (x = 10; x < 290; ++x) {
				if (!covered(&b, r, 2, (int)x, (int)y))
					continue;
				if (b.to.format == GK_RGBA16F) {	/* 128 of 255 is not quite a half */
					u32 v[2];

					memcpy(v, pixel_at(&b.to, x, y), 8);
					wrong += v[0] - 0x3800 > 8 || v[1] != 0x3c003c00;
					continue;
				}
				levels(&b.to, x, y, color);
				wrong += abs(color[0] - 128) > 5 || color[1] || color[2] != 255 || (color[3] >= 0 && color[3] != 255);
			}
		CHECK(!wrong);
	}
	CHECK(!troubles && !m.wrong_blits);

	/* what must never reach the engine */
	b.fill = 0;
	b.to = art(1, 64, 64, 0, 0);
	b.from = art(0, 64, 64, 0, 1);
	b.src = b.dst = rect(0, 0, 64, 64);
	CHECK(gk_blit_ok(&b));
#define NOT(what) do { struct gk_blit good = b; what; CHECK(!gk_blit_ok(&b)); b = good; } while (0)
	NOT(b.to.va = 0);
	NOT(b.to.va += 4);
	NOT(b.to.va = 0xff8000000ull);				/* the driver's own memory */
	NOT(b.to.va = 0xff8000000ull - 4096);
	NOT(b.from.va = ~0ull << 8);
	NOT(b.to.pitch = 192);
	NOT(b.to.pitch += 4);
	NOT(b.to.pitch = 0xffffffc0);
	NOT(b.to.width = 0);
	NOT(b.to.width = 0x40000001);				/* times 4 it is 4 again */
	NOT(b.to.height = 100000);
	NOT(b.from.blocks = 0x60);
	NOT(b.from.blocks = 0x11);
	NOT(b.from.blocks = 0x110);
	NOT(b.to.format = 0xc0);
	NOT(b.to.format = 0);
	NOT(b.src.right = 65);
	NOT(b.src.left = -1);
	NOT(b.src.left = 64);
	NOT(b.src.bottom = 65);
	NOT(b.dst.right = 0);
	NOT(b.dst.right = 0x7fffffff);
	NOT(b.dst.left = -0x7fffffff - 1);
	NOT(b.dst.bottom = -5);
#undef NOT
	jobs = m.jobs;
	CHECK(!gk_blit(&g, c, &b, r, 0, 1000000) && m.jobs == jobs);

	/* no memory behind it */
	quiet = 1;
	map_page(&s, b.to.va + 0x2000, 0, 0);
	CHECK(!gk_flush_tlb(&g, s.pa));
	CHECK(gk_blit(&g, c, &b, &b.dst, 1, 1000000) == GK_FAULT);
	CHECK(gk_page_fault(&g, &va, &write) && va == b.to.va + 0x2000 && write);
	gk_stop(&g);
	CHECK(gk_model_off(&m));
	quiet = 0;
	free(before);
	printf("pictures: %u copies by the 2D engine, %u pixels compared one by one\n", m.blits, done);
}

/* The n-th load reads as an error word, alone or with all after it; or someone wants to stop at the n-th question. The
 * start gives up or gets over it, in bounded time, the GPU is off or works, and the next start is as good as the first. */
static void anywhere(u32 kind, u32 part_of, u32 parts)
{
	u32 n, step, whole, count = 0, errors = 0, starts = 0;
	u64 begin, longest = 0;
	int e;

	world();
	part = "anywhere";
	CHECK(!gk_prepare(&g));
	reads = stops = 0;
	stop_at = ~0u;
	CHECK(!gk_start(&g, 1));
	whole = reads;
	printf("one start: %u loads, %u times asked whether to stop\n", reads, stops);
	step = stops;
	quiet = 1;
	for (n = 1; n < (kind == 2 ? step : whole); n += n < 400 || n + 1500 > whole ? 1 : 13) {
		if (count++ % parts != part_of)
			continue;
		gk_stop(&g);
		CHECK(gk_model_off(&m));
		reads = stops = 0;
		bad_read = kind == 2 ? 0 : n;
		bad_rest = kind == 1;
		stop_at = kind == 2 ? n : 0;
		begin = now;
		e = gk_start(&g, 1);
		if (now - begin > longest)
			longest = now - begin;
		++starts;
		errors += e != 0;
		if (e)
			CHECK(gk_model_off(&m) && !g.on && !g.irq);
		if (kind == 1)
			CHECK(e);
		if (kind == 2)
			CHECK(e == GK_STOPPED);
		bad_read = bad_rest = stop_at = 0;
		if (!(n % 7)) {
			e = gk_start(&g, 1);
			CHECK(!e && g.graphics);
		}
	}
	printf("%u starts with %s: %u gave up; the longest took %llu us\n", starts, kind == 0 ? "one wrong answer" : kind == 1 ?
	       "nothing but wrong answers from there on" : "a wish to stop", errors, longest);
	CHECK(longest < 10000000);
	gk_stop(&g);
	CHECK(gk_model_off(&m));
	quiet = 0;
}

/* The same for the loads from clocks, power controller, memory controller and power chip: the GPU is off or works. */
static void around(void)
{
	static const u32 value[] = { 0, 0xffffffff, 0x00000001, 0x08000000 };
	u32 n, k, whole, errors = 0, starts = 0;
	int e;

	world();
	part = "around";
	CHECK(!gk_prepare(&g));
	soc_reads = 0;
	CHECK(!gk_start(&g, 0));
	whole = soc_reads;
	printf("one start: %u loads from the units around the GPU\n", whole);
	quiet = 1;
	for (k = 0; k < 4; ++k)
		for (n = 1; n <= whole; ++n) {
			gk_stop(&g);
			CHECK(gk_model_off(&m));
			soc_reads = 0;
			bad_soc = n;
			bad_value = value[k];
			e = gk_start(&g, 0);
			bad_soc = 0;
			++starts;
			errors += e != 0;
			CHECK(e ? gk_model_off(&m) && !g.on && !g.irq : g.on && g.irq);
			if (e)
				CHECK(!gk_start(&g, 0));
		}
	printf("%u starts with one wrong answer: %u gave up\n", starts, errors);
	gk_stop(&g);
	CHECK(gk_model_off(&m));
	quiet = 0;
}

/* Any order of everything, against a plain copy of the memory. */
#define SPACES	6
#define EACH	16
static void any_order(void)
{
	static u32 truth[SPACES][EACH * 1024];
	static struct space s[SPACES];
	static u64 pa[SPACES][EACH];
	struct gk_channel *c[SPACES] = { 0 };
	u32 round, i, k, n, seed = 12345, a, b, count, did[6] = { 0 }, wrong = 0;

#define ANY(n) ((seed = seed * 1103515245u + 12345u) >> 8 & 0xffffff) % (n)
	world();
	part = "any order";
	CHECK(!gk_prepare(&g) && !gk_start(&g, 1));
	for (i = 0; i < SPACES; ++i) {
		s[i] = space();
		for (k = 0; k < EACH; ++k) {
			pa[i][k] = pages(1);
			map_page(&s[i], 0x100000 + k * 0x1000, pa[i][k], 0);
		}
	}
	memset(truth, 0, sizeof(truth));
	for (round = 0; round < 4000; ++round) {
		i = ANY(SPACES);
		switch (ANY(20)) {
		case 0:
			if (c[i])
				gk_close(&g, c[i]);
			c[i] = 0;
			++did[0];
			break;
		case 1:						/* a page of one goes to the other end */
			a = ANY(EACH);
			b = ANY(EACH);
			{ u64 t = pa[i][a]; pa[i][a] = pa[i][b]; pa[i][b] = t; }
			map_page(&s[i], 0x100000 + a * 0x1000, pa[i][a], 0);
			map_page(&s[i], 0x100000 + b * 0x1000, pa[i][b], 0);
			for (n = 0; n < 1024; ++n) {
				u32 t = truth[i][a * 1024 + n];

				truth[i][a * 1024 + n] = truth[i][b * 1024 + n];
				truth[i][b * 1024 + n] = t;
			}
			CHECK(!gk_flush_tlb(&g, s[i].pa));
			++did[1];
			break;
		case 2:
			if (ANY(8))
				break;
			CHECK(!gk_start(&g, ANY(4) != 0));
			++did[2];
			break;
		default:
			if (!c[i]) {
				c[i] = gk_open(&g, s[i].pa);
				CHECK(c[i] != 0);
				++did[3];
			}
			count = 1 + ANY(EACH * 512);
			a = ANY(EACH * 1024 - count + 1);
			if (ANY(2)) {
				n = seed;
				CHECK(!gk_fill(&g, c[i], 0x100000 + 4 * a, n, 4 * count, 100000));
				for (k = 0; k < count; ++k)
					truth[i][a + k] = n;
				++did[4];
			} else {
				b = ANY(EACH * 1024 - count + 1);
				if (a < b + count && b < a + count)
					break;			/* they may not overlap */
				CHECK(!gk_copy(&g, c[i], 0x100000 + 4 * a, 0x100000 + 4 * b, 4 * count, 100000));
				memcpy(&truth[i][a], &truth[i][b], 4 * count);
				++did[5];
			}
		}
	}
	for (i = 0; i < SPACES; ++i)
		for (n = 0; n < EACH * 1024; ++n)
			wrong += at(pa[i][n / 1024])[n % 1024] != truth[i][n];
	CHECK(!wrong && !troubles);
	printf("any order: %u closed, %u pages exchanged, %u new starts, %u opened, %u fills, %u copies, all words right\n", did[0], did[1],
	       did[2], did[3], did[4], did[5]);
	gk_stop(&g);
	CHECK(gk_model_off(&m));
}

static void all_channels(void)
{
	struct gk_channel *c[GK_CHANNELS];
	struct space s = space();
	u64 pa = pages(1), t;
	u32 i;

	part = "all channels";
	map_page(&s, 0x100000, pa, 0);
	for (i = 0; i < GK_CHANNELS - 1; ++i) {
		c[i] = gk_open(&g, s.pa);
		CHECK(c[i] && c[i]->graphics);
		CHECK(!gk_fill(&g, c[i], 0x100000 + 4 * i, 0x7000 + i, 4, 100000));
	}
	CHECK(!gk_open(&g, s.pa));
	for (i = 0; i < GK_CHANNELS - 1; ++i)
		CHECK(at(pa)[i] == 0x7000 + i);
	CHECK(!gk_start(&g, 1));
	printf("start with all %u channels: %u us, memory of the driver %u KiB\n", GK_CHANNELS, g.start_us, (used * 4));
	for (i = 0; i < GK_CHANNELS - 1; ++i) {
		CHECK(!gk_fill(&g, c[i], 0x100000 + 4 * i, 0x8000 + i, 4, 100000));
		gk_close(&g, c[i]);
	}
	for (i = 0; i < GK_CHANNELS - 1; ++i)
		CHECK(at(pa)[i] == 0x8000 + i);
	t = gk_clock(&g);
	now += 1000;
	t = gk_clock(&g) - t;
	CHECK(t >= 12000 && t < 12200);
	gk_stop(&g);
	CHECK(gk_model_off(&m));
}

/* For board.py: every store to a register of the GPU in one start without graphics, the memory that goes with it, and the
 * words of one copy. */
static void words(const char *name, const struct gk_memory *w)
{
	u32 i;

	printf("A %s %llx %llx\n", name, w->pa, w->va);
	for (i = 0; i < w->bytes / 4; ++i)
		if (w->cpu[i])
			printf("M %s %x %08x\n", name, 4 * i, w->cpu[i]);
}

static void list(u32 found)
{
	u32 i;

	m.found = found;
	m.clean = 0;
	gk_model_reset(&m);
	m.room = 1 << 20;
	m.log = calloc(m.room, 8);
	gk_prepare(&g);
	gk_start(&g, 0);
	memset(g.own->job.cpu, 0, g.own->job.bytes);
	gk_copy(&g, g.own, g.scratch.va + 0x3000, g.scratch.va + 0x1000, 0x1000, 1000);
	words("bar1_instance", &g.bar1_instance);
	words("bar1_root", &g.bar1_root);
	words("bar1_leaf", &g.bar1_leaf);
	words("runlist", &g.runlist[g.runlist_now]);
	words("instance", &g.own->instance);
	words("job", &g.own->job);
	words("methods", &g.own->methods);
	printf("A userd %llx 0\nA ring %llx %llx\nA fence %llx %llx\nA root %llx 0\nA scratch %llx %llx\nA sequence %x 0\nA id %x 0\n",
	       g.userd.pa, g.own->ring.pa, g.own->ring.va, g.own->fence.pa, g.own->fence.va, g.root.pa, g.scratch.pa, g.scratch.va,
	       g.own->sequence, g.own->id);
	gk_stop(&g);
	for (i = 0; i < m.logged; ++i)
		printf("W %06x %08x\n", m.log[2 * i], m.log[2 * i + 1]);
}

int main(int argc, char **argv)
{
	FILE *f = argc > 1 ? fopen(argv[1], "rb") : 0;

	setvbuf(stdout, 0, _IOLBF, 0);
	file = calloc(1, 1 << 20);
	memory = aligned_alloc(4096, BYTES);
	if (!f || !(file_bytes = (u32)fread(file, 1, 1 << 20, f)) || !memory)
		return 5;
	world();
	switch (argc > 2 ? argv[2][0] : 0) {			/* the parts do not need each other */
	case 'l':
		list(argc > 3 ? (u32)strtoul(argv[3], 0, 16) : 0);
		return 0;
	case 'w':
		whole_start();
		world();
		work();
		submissions();
		faults();
		world();
		CHECK(!gk_prepare(&g) && !gk_start(&g, 1));
		all_channels();
		break;
	case 'b':
		broken();
		break;
	case '0':
	case '1':
	case '2':
		anywhere((u32)argv[2][0] - '0', argc > 4 ? (u32)atoi(argv[3]) : 0, argc > 4 ? (u32)atoi(argv[4]) : 1);
		break;
	case 'p':
		pictures();
		break;
	case 'o':
		any_order();
		break;
	case 's':
		around();
		break;
	default:
		return 5;
	}
	printf("%u checks, %u not true, %u interrupts, %u unexpected things in the model\n", checks, failed, interrupts,
	       troubles);
	return failed != 0;
}

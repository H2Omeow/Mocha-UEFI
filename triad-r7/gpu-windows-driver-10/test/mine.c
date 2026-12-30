/* SPDX-License-Identifier: GPL-2.0 */
/* Our side of stock.py: ../hw against the recording registers. */
#include "world.h"
#include "../hw/regs.h"

static struct gk20a g;
static struct { u32 *cpu; u64 pa, va; u32 bytes, how; } taken[64];
static u32 count;

static void *memory_at(unsigned long long va)
{
	u32 i;

	for (i = 0; i < count; ++i)
		if (taken[i].va && va >= taken[i].va && va < taken[i].va + taken[i].bytes)
			return taken[i].cpu + (va - taken[i].va) / 4;
	return 0;
}

static u32 os_read(void *c, u32 block, u32 offset)
{
	return block == GK_BAR0 ? load(offset) : 0;
}

static void os_write(void *c, u32 block, u32 offset, u32 v)
{
	if (block == GK_BAR0)
		store(offset, v);
}

static void os_wait(void *c, u32 us) { slept += us; }
static u64 os_time(void *c) { return slept++; }
static void os_barrier(void *c) { }
static int os_stop(void *c) { return 0; }
static void os_settle(void *c) { }
static void os_stage(void *c, u32 at) { }
static int os_bus(void *c, int take) { return 1; }
static void os_quiet(void *c, int on) { }

static void *os_take(void *c, u32 bytes, u64 *pa)
{
	static u64 next = 0x9ab00000;

	taken[count].cpu = calloc(1, bytes);
	taken[count].pa = *pa = next;
	taken[count].bytes = bytes;
	next += bytes + 0x3000;
	return taken[count++].cpu;
}

static u64 os_map(void *c, u64 pa, u32 pages, u32 how)
{
	static u64 next = 0xff8123000;
	u32 i;

	for (i = 0; i < count; ++i)
		if (taken[i].pa == pa) {
			taken[i].va = next;
			taken[i].how = how;
			next += ((u64)pages << 12) + 0x5000;
			return taken[i].va;
		}
	exit(8);
}

static void place_of(const char *name, const struct gk_memory *m)
{
	u32 i;

	for (i = 0; i < count; ++i)
		if (taken[i].pa == m->pa)
			printf("A %s %llx %llx %x %u\n", name, m->pa, m->va, m->bytes, taken[i].how);
}

int main(int argc, char **argv)
{
	struct gk_channel *c;
	u32 i, e;

	if (argc != 2)
		return 5;
	world();
	g.os = (struct gk_os){ 0, os_read, os_write, os_wait, os_wait, os_time, os_barrier, os_take, os_map, os_stop, os_settle,
			      os_stage, os_bus, os_quiet };
	g.firmware = whole_file(argv[1], &g.firmware_bytes);
	g.kernel_leaf = 0x9f000000;
	PART("prepare");
	if (gk_prepare(&g) || !g.firmware)
		return 6;
	c = g.own;
	instance_words = c->instance.cpu;
	g.on = 1;
	PART("unit");
	e = gk_gr_unit(&g);
	printf("= %u\n", e);
	PART("start");
	e = gk_gr_start(&g);
	printf("= %u at %u\n", e, g.at);
	g.graphics = 1;
	PART("bind");
	e = gk_bind(&g, c);
	printf("= %u\n", e);
	words("before", c->instance.cpu, 4096);
	PART("context");
	e = gk_context_start(&g, c);
	printf("= %u\n", e);
	place_of("bundle", &g.bundle);
	place_of("pool", &g.pool);
	place_of("attribute", &g.attribute);
	place_of("golden", &g.golden);
	place_of("access_map", &g.access_map);
	place_of("image", &c->image);
	place_of("patch", &c->patch);
	place_of("instance", &c->instance);
	place_of("debug", &g.debug);
	words("golden", g.golden.cpu, g.image_bytes);
	words("image", c->image.cpu, g.image_bytes);
	words("patch", c->patch.cpu, c->patch.bytes);
	words("access_map", g.access_map.cpu, g.access_map.bytes);
	printf("M instance 210 %08x\nM instance 214 %08x\n", instance_words[132], instance_words[133]);
	for (i = 0; i < sizeof(methods) / sizeof(methods[0]); ++i) {
		PART("method");
		registers[0x400100 / 4] = 0x10;			/* an illegal method, from subchannel 3 */
		registers[0x400108 / 4] = registers[0x400110 / 4] = 0;
		registers[0x400704 / 4] = 3 << 16 | methods[i][1];
		registers[0x400708 / 4] = methods[i][2];
		registers[0x40420c / 4] = 0xabcd0000 | methods[i][0];
		e = gk_gr_service(&g);
		printf("= %u\n", e);
	}
	PART("leave");
	gk_gr_stop(&g);
	printf("= 0\n");
	return 0;
}

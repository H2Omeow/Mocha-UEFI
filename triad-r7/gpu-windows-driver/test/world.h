/* SPDX-License-Identifier: GPL-2.0 */
/* What both sides of stock.py run against: registers that only record. The answers are made up, but the same for both;
 * every register that nothing is said about reads as some number of its own, so that whoever changes a part of a register
 * has to leave the rest alone. No device is touched. */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint32_t registers[0x1000000 / 4];
static uint32_t mailbox, *instance_words;
static unsigned long long slept;		/* microseconds */
static void *memory_at(unsigned long long va);	/* each side knows its own */

static void world(void)
{
	static const uint32_t known[][2] = {
		{ 0x000200, 0xe031012c }, { 0x002284, 0 }, { 0x002640, 0 }, { 0x400500, 0 }, { 0x400700, 0 }, { 0x40060c, 0 }, { 0x404170, 0 },
		{ 0x409614, 0 }, { 0x40910c, 0 }, { 0x41a10c, 0 }, { 0x409620, 0x40 }, { 0x502620, 0x20 },
		{ 0x120074, 1 }, { 0x120078, 1 }, { 0x022430, 1 }, { 0x022434, 1 }, { 0x022438, 1 },
		{ 0x502608, 0x00040001 }, { 0x500c30, 1 }, { 0x070004, 0 }, { 0x070010, 0 },
	};
	uint32_t i;

	for (i = 0; i < sizeof(registers) / 4; ++i)
		registers[i] = (i * 0x9e3779b1u ^ 0x5bd1e995u) >> 1 & 0x3fffffff;
	for (i = 0; i < sizeof(known) / sizeof(known[0]); ++i)
		registers[known[i][0] / 4] = known[i][1];
}

/* FECS saves the image where the instance block points: all of it new, but for what the driver put into the header. */
static void save(void)
{
	unsigned long long va = (instance_words[132] & 0xfffff000u) | (unsigned long long)(instance_words[133] & 0xff) << 32;
	uint32_t *w = memory_at(va), i;

	printf("G %llx %x\n", va, instance_words[132] & 0xfff);
	if (!w)
		exit(9);
	for (i = 64; i < 60160 / 4; ++i)
		w[i] = i * 0x01000193u;
	w[0x08 / 4] = 1;
	w[0x28 / 4] = 0x12345677;
	w[0x3c / 4] = 0xffffffff;
	w[0xfc / 4] = 0x600dc0de;
}

static uint32_t load(uint32_t r)
{
	static uint32_t port;
	uint32_t v = registers[r / 4];

	if (r == 0x409800)
		v = mailbox;
	if (r == 0x404170)
		v &= ~0x10u;
	/* reading back what was loaded: out of the copy that store() keeps */
	if (r == 0x409184 || r == 0x4091c4 || r == 0x502184 || r == 0x5021c4) {
		extern uint32_t ports[4][0x10000];
		extern uint32_t place[4];

		port = (r == 0x409184) + 2 * (r == 0x502184) + 3 * (r == 0x5021c4);
		v = ports[port][place[port]++];
	}
	printf("R %06x\n", r);
	return v;
}

uint32_t ports[4][0x10000], place[4];		/* data and code of FECS, code and data of GPCCS */

static void store(uint32_t r, uint32_t v)
{
	static const uint32_t to[4] = { 0x4091c4, 0x409184, 0x41a184, 0x41a1c4 };
	uint32_t i;

	printf("W %06x %08x\n", r, v);
	registers[r / 4] = v;
	if (r == 0x070004 || r == 0x070010)
		registers[r / 4] = 0;
	for (i = 0; i < 4; ++i) {
		if (r == to[i])
			ports[i][place[i]++] = v;
		if (r == to[i] - 4 || r == (to[i] - 4 >= 0x41a000 ? to[i] - 4 - 0x418000 + 0x500000 : 0))
			place[i] = 0;
	}
	if (r == 0x409840)
		mailbox &= ~v;
	if (r == 0x409100)
		mailbox |= 1;
	if (r == 0x409504)
		switch (v) {
		case 0x03:
			mailbox |= 0x10;
			break;
		case 0x09:
			save();
			mailbox |= 1;
			break;
		case 0x10:
			mailbox |= 60160;
			break;
		case 0x16:
			mailbox |= 67840;
			break;
		case 0x25:
			mailbox |= 2048;
			break;
		}
}

static uint8_t *whole_file(const char *name, uint32_t *bytes)
{
	FILE *f = fopen(name, "rb");
	uint8_t *file = calloc(1, 1 << 20);

	if (!f || !(*bytes = (uint32_t)fread(file, 1, 1 << 20, f)))
		exit(5);
	fclose(f);
	return file;
}

static void words(const char *name, const uint32_t *w, uint32_t bytes)
{
	uint32_t i;

	for (i = 0; i < bytes / 4; ++i)
		if (w[i])
			printf("M %s %x %08x\n", name, 4 * i, w[i]);
}

#define PART(name) printf("# %s\n", name)

/* class, method, data of the methods that a program's driver sends and the chip hands on */
static const uint32_t methods[][3] = {
	{ 0xa297, 0x1528, 0 }, { 0xa297, 0x1528, 1 }, { 0xa0c0, 0x1528, 0 }, { 0xa0c0, 0x1528, 1 }, { 0xa297, 0x1280, 0x100 },
	{ 0xa297, 0x1280, 0xffff }, { 0xa297, 0x02dc, 0x80 }, { 0xa297, 0x02dc, 0x7777 }, { 0xa297, 0x02e0, 1 }, { 0xa0c0, 0x1280, 1 },
	{ 0x902d, 0x1528, 1 },
};

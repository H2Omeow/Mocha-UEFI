/* SPDX-License-Identifier: GPL-2.0 */
/* ../model as a library of this computer, for whole.py: one GPU, and its memory is the caller's. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../model/model.h"

static struct gk_model m;
static u8 *memory;
static u64 base, bytes;
u64 now;				/* microseconds */
u32 troubles;
char trouble[200];

static void *page_of(void *c, u64 pa) { (void)c; return pa >= base && pa < base + bytes ? memory + (pa - base) : 0; }
static void leave(void *c, void *p) { (void)c; (void)p; }
static u64 clock_of(void *c) { (void)c; return now; }

static void say(void *c, const char *what, u32 a, u32 b)
{
	(void)c;
	if (!troubles++)
		snprintf(trouble, sizeof(trouble), "%s %x %x", what, a, b);
}

int model_new(void *ram, u64 at, u64 count)
{
	memory = ram;
	base = at;
	bytes = count;
	free(m.bar0);				/* of the last start of Windows */
	memset(&m, 0, sizeof(m));
	m.bar0 = calloc(1, 0x1000000);
	m.io = (struct gk_model_io){ 0, page_of, leave, say, clock_of };
	if (m.bar0)
		gk_model_reset(&m);
	return m.bar0 != 0;
}

u32 model_read(u32 block, u32 offset) { return gk_model_read(&m, block, offset); }
void model_write(u32 block, u32 offset, u32 v) { gk_model_write(&m, block, offset, v); }
void model_step(void) { gk_model_step(&m); }
int model_line(void) { return gk_model_line(&m); }
int model_off(void) { return gk_model_off(&m); }
u32 model_blits(void) { return m.blits; }
u32 model_on(void) { return m.switched_on; }
u64 model_blit_to(void) { return m.blit_to; }
u32 model_mhz(void) { return gk_model_mhz(&m); }
u32 model_fastest(void) { return m.fastest; }
void model_heat(int measured, int armed, int heat) { m.measured = measured; m.armed = armed; m.heat = heat; }
void model_complain(void) { m.bar0[0x2100 / 4] |= 0x10000; }		/* the FIFO: a switch of channels has gone wrong */

/* ------------------------------------------------------------------ pictures of Windows, page by page anywhere in memory */
#include "blocks.h"

static u32 *place(const u32 *pfn, const struct gk_surface *s, u32 x, u32 y)
{
	u32 at = pixel_offset(s, 4, x, y);

	return (u32 *)(memory + (((u64)pfn[at >> 12] << 12) - base) + (at & 4095));
}

void model_paint(const u32 *pfn, u32 w, u32 h, u32 pitch, u32 blocks, u32 seed)
{
	struct gk_surface s = { 0, w, h, pitch, blocks, 0 };
	u32 x, y;

	for (y = 0; y < h; ++y)
		for (x = 0; x < w; ++x)
			*place(pfn, &s, x, y) = 0xff000000 | ((x * 0x10301 ^ y * 0x5077 ^ seed * 0x9e3779) & 0xffffff);
}

static int turned(u32 turn, int w, int h, int x, int y, int *dx, int *dy)	/* from the panel, w by h, to the desktop */
{
	*dx = turn == 0 ? x : turn == 1 ? h - 1 - y : turn == 2 ? w - 1 - x : y;
	*dy = turn == 0 ? y : turn == 1 ? x : turn == 2 ? h - 1 - y : w - 1 - x;
	return 1;
}

void model_wipe(const u32 *pfn, u32 w, u32 h, u32 pitch, u32 blocks)
{
	struct gk_surface s = { 0, w, h, pitch, blocks, 0 };
	u32 x, y;

	for (y = 0; y < h; ++y)
		for (x = 0; x < w; ++x)
			*place(pfn, &s, x, y) = 0x12345678;
}

/* A turned copy into a picture of the panel: is every pixel in those rectangles (of the desktop) that of the source, whose corner
 * lies at left, top, and every other one what it was? */
u32 model_turned(const u32 *pfn, u32 w, u32 h, u32 pitch, u64 from, u32 fw, u32 fh, u32 fblocks, u32 turn, int left, int top,
		 const int *r, u32 count)
{
	struct gk_surface to = { 0, w, h, pitch, 0, 0 }, s = { 0, fw, fh, 0, fblocks, 0 };
	int x, y, dx, dy;
	u32 i, v, wrong = 0;

	for (y = 0; y < (int)h; ++y)
		for (x = 0; x < (int)w; ++x) {
			turned(turn, (int)w, (int)h, x, y, &dx, &dy);
			for (i = 0; i < count; ++i)
				if (dx >= r[4 * i] && dy >= r[4 * i + 1] && dx < r[4 * i + 2] && dy < r[4 * i + 3])
					break;
			v = 0x12345678;
			if (i < count)
				v = *(u32 *)(memory + (from - base) + pixel_offset(&s, 4, (u32)(dx - left), (u32)(dy - top)));
			wrong += ((v ^ *place(pfn, &to, (u32)x, (u32)y)) & 0xffffff) != 0;
		}
	return wrong;
}

/* The panel shows a picture that is as large as the desktop held sideways. */
u32 model_wrong_turned(u64 shown, const u32 *pfn, u32 w, u32 h, u32 blocks, u32 turn)
{
	struct gk_surface s = { 0, turn & 1 ? h : w, turn & 1 ? w : h, 0, blocks, 0 };
	int x, y, dx, dy;
	u32 wrong = 0;

	for (y = 0; y < (int)h; ++y)
		for (x = 0; x < (int)w; ++x) {
			turned(turn, (int)w, (int)h, x, y, &dx, &dy);
			wrong += ((*(u32 *)(memory + (shown - base) + y * 6144 + 4 * x) ^ *place(pfn, &s, (u32)dx, (u32)dy)) & 0xffffff) != 0;
		}
	return wrong;
}

/* How many pixels on the panel are not those of the picture; without a picture: not black. */
u32 model_wrong(u64 shown, const u32 *pfn, u32 w, u32 h, u32 pitch, u32 blocks)
{
	struct gk_surface s = { 0, w, h, pitch, blocks, 0 };
	u32 x, y, wrong = 0;

	for (y = 0; y < h; ++y)
		for (x = 0; x < w; ++x)
			wrong += ((*(u32 *)(memory + (shown - base) + y * 6144 + 4 * x) ^ (pfn ? *place(pfn, &s, x, y) : 0)) & 0xffffff) != 0;
	return wrong;
}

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

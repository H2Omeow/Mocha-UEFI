/* SPDX-License-Identifier: GPL-2.0 */
/*
 * Rectangles from picture to picture by the 2D engine, class 902D on subchannel 3: any of the usual pixel formats, larger
 * or smaller, stored in lines or in the GPU's own blocks.
 *
 * The methods are those of nouveau (Mesa, nv50_2d.xml.h; nvc0_surface.c, nvc0_blit_eng2d) and so are their values; this
 * way mochaum.dll has copied on the tablet since version 1. The engine's state belongs to the program's channel, so every
 * job sets all that it needs and leaves behind what nouveau sets once at its start and relies on.
 */
#include "regs.h"

#define CLASS		0x902d
#define INC(m, n)	(0x20000000u | (u32)(n) << 16 | 3u << 13 | (m) >> 2)	/* n words from method m on, subchannel 3 */
#define IMM(m, v)	(0x80000000u | (u32)(v) << 16 | 3u << 13 | (m) >> 2)	/* a 13 bit value in the header itself */
#define B_TO		0x200
#define B_FROM		0x230
#define   S_FORMAT	0x00			/* then: in lines?, block size, depth, layer */
#define   S_PITCH	0x14
#define   S_WIDTH	0x18			/* then: height, address high, low */
#define B_SINGLE_GPC	0x260
#define B_CONDITION	0x26c
#define   ALWAYS	1
#define B_CLIP		0x290
#define B_COLOR_KEY	0x29c
#define B_OPERATION	0x2ac
#define   SRCCOPY	3
#define B_TO_DEPTH	0x2b8
#define B_CONTROL	0x88c
#define   SMOOTH	0x10
#define B_TARGET	0x8b0			/* x, y, width, height */
#define B_STEP		0x8c0			/* source pixels for each target pixel, x and y: 32 bit fraction, integer */
#define B_SOURCE	0x8d0			/* the first one, the same way; the last word starts the engine */

#define MOST		16384u			/* pixels in a line */
#define FAR		32768			/* a rectangle's corners: windows may lie partly outside */
#define ONE		10u			/* words of a rectangle */
#define TILE		32			/* the page that fills are made from, as a picture of 32 by 32 */

static u32 pixel(u32 format)
{
	switch (format) {
	case GK_BGRA8: case GK_BGRX8: case GK_RGBA8: case GK_RGBX8: case GK_RGB10A2: case GK_BGR10A2:
		return 4;
	case GK_RGBA16F:
		return 8;
	case GK_B5G6R5:
		return 2;
	default:
		return 0;
	}
}

/* How much memory it takes; 0: nothing that this code can use. */
u64 gk_surface_bytes(const struct gk_surface *s)
{
	u32 bytes = pixel(s->format), high = s->blocks >> 4;

	if (!bytes || !s->width || !s->height || s->width > MOST || s->height > MOST || (s->va & 0xff))
		return 0;
	if (s->pitch)
		return s->blocks || (s->pitch & 63) || s->pitch < s->width * bytes || s->pitch > MOST * 8 ? 0 :
		       (u64)s->pitch * s->height;
	if ((s->blocks & 15) || high > 5)
		return 0;
	return (u64)((s->width * bytes + 63) & ~63u) * ((s->height + (8u << high) - 1) & ~((8u << high) - 1));
}

static int inside(const struct gk_surface *s)
{
	u64 bytes = gk_surface_bytes(s);

	return bytes && s->va && s->va < (u64)GK_KERNEL_ENTRY << 27 && bytes <= ((u64)GK_KERNEL_ENTRY << 27) - s->va;
}

/* May the engine be asked for this? It comes from a program, more or less, and the answer decides whether the GPU has to
 * be started anew. That memory is there behind the addresses is not known here. */
int gk_blit_ok(const struct gk_blit *b)
{
	const struct gk_rect *d = &b->dst, *s = &b->src;

	if (!inside(&b->to) || d->left < -FAR || d->top < -FAR || d->right > FAR || d->bottom > FAR || d->left >= d->right ||
	    d->top >= d->bottom)
		return 0;
	if (b->fill)
		return 1;
	return inside(&b->from) && s->left >= 0 && s->top >= 0 && s->left < s->right && s->top < s->bottom &&
	       s->right <= (int)b->from.width && s->bottom <= (int)b->from.height;
}

static u32 surface(u32 *w, u32 at, const struct gk_surface *s)
{
	u32 n = 0;

	if (s->pitch) {
		w[n++] = INC(at + S_FORMAT, 2);
		w[n++] = s->format;
		w[n++] = 1;
		w[n++] = INC(at + S_PITCH, 5);
		w[n++] = s->pitch;
	} else {
		w[n++] = INC(at + S_FORMAT, 5);
		w[n++] = s->format;
		w[n++] = 0;
		w[n++] = s->blocks;
		w[n++] = 1;
		w[n++] = 0;
		w[n++] = INC(at + S_WIDTH, 4);
	}
	w[n++] = s->width;
	w[n++] = s->height;
	w[n++] = (u32)(s->va >> 32);
	w[n++] = (u32)s->va;
	return n;
}

static u32 pair(u32 *w, u32 at, s64 x, s64 y)
{
	w[0] = INC(at, 4);
	w[1] = (u32)x;
	w[2] = (u32)((u64)x >> 32);
	w[3] = (u32)y;
	w[4] = (u32)((u64)y >> 32);
	return 5;
}

/* All of b->src goes to all of b->dst, but only those parts of b->dst are written that are named. Complete on return. */
int gk_blit(struct gk20a *g, struct gk_channel *c, const struct gk_blit *b, const struct gk_rect *part, u32 count, u32 us)
{
	struct gk_surface from = b->from;
	struct gk_rect src = b->src;
	u32 *w = g->words, n, i = 0, smooth;
	int e = GK_OK, x0, y0, x1, y1, wide = b->dst.right - b->dst.left, high = b->dst.bottom - b->dst.top;
	s64 dx, dy;

	if (!gk_blit_ok(b))
		return GK_OK;			/* whoever cares has asked before */
	if (b->fill) {
		if (!gk_done(g, c)) {		/* another fill of this channel may still read the page */
			e = gk_finish(g, c, us);
			if (e)
				return e;
		}
		for (n = 0; n < TILE * TILE; ++n)
			((volatile u32 *)g->pattern.cpu)[n] = b->color;
		gk_barrier(g);
		from.va = g->pattern.va;
		from.width = from.height = TILE;
		from.pitch = TILE * 4;
		from.blocks = 0;
		from.format = GK_BGRA8;
		src.left = src.top = 0;
		src.right = src.bottom = TILE;
	}
	dx = ((s64)(src.right - src.left) << 32) / wide;
	dy = ((s64)(src.bottom - src.top) << 32) / high;
	smooth = !b->fill && (dx != 1ll << 32 || dy != 1ll << 32) ? SMOOTH : 0;
	while (i < count && !e) {
		n = 0;
		w[n++] = INC(0, 1);
		w[n++] = CLASS;
		w[n++] = IMM(B_SINGLE_GPC, 0);
		w[n++] = IMM(B_CONDITION, ALWAYS);
		w[n++] = IMM(B_CLIP, 0);
		w[n++] = IMM(B_COLOR_KEY, 0);
		w[n++] = IMM(B_OPERATION, SRCCOPY);
		n += surface(w + n, B_TO, &b->to);
		w[n++] = IMM(B_TO_DEPTH, 0);
		n += surface(w + n, B_FROM, &from);
		w[n++] = IMM(B_CONTROL, smooth);
		n += pair(w + n, B_STEP, dx, dy);
		for (; i < count && n + ONE <= GK_WORDS; ++i) {
			x0 = part[i].left > b->dst.left ? part[i].left : b->dst.left;
			y0 = part[i].top > b->dst.top ? part[i].top : b->dst.top;
			x1 = part[i].right < b->dst.right ? part[i].right : b->dst.right;
			y1 = part[i].bottom < b->dst.bottom ? part[i].bottom : b->dst.bottom;
			x0 = x0 > 0 ? x0 : 0;
			y0 = y0 > 0 ? y0 : 0;
			x1 = x1 < (int)b->to.width ? x1 : (int)b->to.width;
			y1 = y1 < (int)b->to.height ? y1 : (int)b->to.height;
			if (x0 >= x1 || y0 >= y1)
				continue;
			w[n++] = INC(B_TARGET, 4);
			w[n++] = (u32)x0;
			w[n++] = (u32)y0;
			w[n++] = (u32)(x1 - x0);
			w[n++] = (u32)(y1 - y0);
			n += pair(w + n, B_SOURCE, ((s64)src.left << 32) + dx * (x0 - b->dst.left),
				  ((s64)src.top << 32) + dy * (y0 - b->dst.top));
		}
		e = gk_run(g, c, w, n, us);
	}
	return e;
}

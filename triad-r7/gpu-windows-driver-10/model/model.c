/* SPDX-License-Identifier: GPL-2.0 */
/* See model.h. */
#include "model.h"

#define R(m, r) ((m)->bar0[(r) / 4])

/* mc_enable */
#define U_XBAR	(1u << 2)
#define U_L2	(1u << 3)
#define U_RING	(1u << 5)
#define U_FIFO	(1u << 8)
#define U_GR	(1u << 12)
#define U_FB	(1u << 20)
#define U_CE2	(1u << 21)
#define U_HUB	(1u << 29)

static void trouble(struct gk_model *m, const char *what, u32 a, u32 b)
{
	m->io.trouble(m->io.context, what, a, b);
}

/* ------------------------------------------------------------------ memory */

static int word(struct gk_model *m, u64 pa, u32 *v, int store)
{
	u32 *p = m->io.page(m->io.context, pa & ~0xfffull);

	if (!p || (pa & 3)) {
		trouble(m, "memory that is not there", (u32)pa, (u32)(pa >> 32));
		if (!store)
			*v = 0xffffffff;
		return 0;
	}
	if (store)
		p[(pa & 0xfff) / 4] = *v;
	else
		*v = p[(pa & 0xfff) / 4];
	m->io.leave(m->io.context, p);
	return 1;
}

static u32 get(struct gk_model *m, u64 pa)
{
	u32 v = 0;

	word(m, pa, &v, 0);
	return v;
}

/* The L2 keeps pages that are mapped without "volatile", until it is told to forget them. */
static void write_back(struct gk_model *m, u32 i)
{
	u32 *p, k;

	if (!m->l2[i].valid || !m->l2[i].dirty)
		return;
	p = m->io.page(m->io.context, m->l2[i].pa);
	if (p) {
		for (k = 0; k < 1024; ++k)
			p[k] = m->l2[i].data[k];
		m->io.leave(m->io.context, p);
	}
	m->l2[i].dirty = 0;
}

static u32 *line(struct gk_model *m, u64 pa, int store)
{
	u32 i, k, *p;

	for (i = 0; i < GK_MODEL_LINES && !(m->l2[i].valid && m->l2[i].pa == pa); ++i)
		;
	if (i == GK_MODEL_LINES) {
		p = m->io.page(m->io.context, pa);
		if (!p)
			return 0;
		i = m->l2_next++ % GK_MODEL_LINES;
		write_back(m, i);
		for (k = 0; k < 1024; ++k)
			m->l2[i].data[k] = p[k];
		m->io.leave(m->io.context, p);
		m->l2[i].pa = pa;
		m->l2[i].valid = 1;
		m->l2[i].dirty = 0;
	}
	m->l2[i].dirty |= store;
	return m->l2[i].data;
}

/* A word of an instance block. The units reach it through the L2, too: what the processor has changed there shows only when
 * the old lines are gone, and what a channel has left there may still be on its way to memory. */
static u32 block(struct gk_model *m, u32 instance, u32 at)
{
	u32 *p = line(m, (u64)instance << 12, 0);

	if (!p)
		trouble(m, "instance block that is not there", instance, at);
	return p ? p[at / 4] : 0xffffffff;
}

/* An address space, as a unit reads it when it is given an instance block. */
static void take(struct gk_model *m, u32 instance, u32 *held)
{
	held[0] = block(m, instance, 0x200);
	held[1] = block(m, instance, 0x208);
	held[2] = block(m, instance, 0x20c);
	if ((held[0] & 0xfff) != 4 || block(m, instance, 0x204))
		trouble(m, "directory without 'volatile', or not in memory", instance, held[0]);
}

static u32 table_word(struct gk_model *m, u64 pa)
{
	u32 *p = line(m, pa & ~0xfffull, 0);

	if (!p)
		trouble(m, "page table that is not there", (u32)pa, (u32)(pa >> 32));
	return p ? p[(pa & 0xfff) / 4] : 0;
}

/* Sixteen entries are read at a time, 128 bytes, and kept whether there is a page behind them or not. The tables come
 * through the L2. Both is the worst that the chip could do: the stock driver and nouveau act as if it did. */
static void translate(struct gk_model *m, u32 i, u32 directory, u32 first)
{
	u32 pde = table_word(m, directory + 8 * (first >> 15) + 4), k;
	u64 at = ((u64)(pde & 0xfffffff0u) << 8) + 8 * (first & 0x7fff);

	m->tlb[i].directory = directory;
	m->tlb[i].first = first;
	m->tlb[i].table = (pde & 3) == 1;
	m->tlb[i].valid = 1;
	for (k = 0; k < 16; ++k) {
		m->tlb[i].entry[k][0] = m->tlb[i].table ? table_word(m, at + 8 * k) : 0;
		m->tlb[i].entry[k][1] = m->tlb[i].table ? table_word(m, at + 8 * k + 4) : 0;
	}
}

/* The page behind a GPU address, or 0 and a reason if there is none. *l2: it goes through the L2. */
static u64 page(struct gk_model *m, const u32 *held, u64 va, int store, u32 *why, int *l2)
{
	u32 directory = held[0] & ~0xfffu, number = (u32)(va >> 12), first = number & ~15u, *entry, i;

	*why = 0;
	if (va > ((u64)held[2] << 32 | held[1])) {
		*why = 4;				/* past the limit */
		return 0;
	}
	i = (number >> 4 ^ number >> 10 ^ directory >> 12) % GK_MODEL_TLB;
	if (!m->tlb[i].valid || m->tlb[i].directory != directory || m->tlb[i].first != first)
		translate(m, i, directory, first);
	entry = m->tlb[i].entry[number & 15];
	if (!(entry[0] & 1)) {
		*why = m->tlb[i].table ? 2 : 1;
		return 0;
	}
	if (store && (entry[0] & 4 || entry[1] >> 31)) {
		*why = 6;
		return 0;
	}
	if (entry[1] & 6)
		trouble(m, "page in another kind of memory", number, entry[1]);
	if (l2)
		*l2 = !(entry[1] & 1);
	return (u64)(entry[0] & 0xfffffff0u) << 8;
}

/* Putting a channel on: its state comes out of the instance block, and stays with the units until it is taken off. */
static const u32 *space(struct gk_model *m, u32 id)
{
	struct gk_model_channel *c = &m->channel[id];

	if (!c->holds) {
		take(m, c->instance, c->held);
		c->get = block(m, c->instance, 0x14);
		c->words = block(m, c->instance, 0x18);
		c->holds = 1;
	}
	return c->held;
}

/* Taking it off: the state goes back, as far as the L2. */
static void put_away(struct gk_model *m, u32 id)
{
	struct gk_model_channel *c = &m->channel[id];
	u32 *p;

	if (c->holds && c->instance) {
		p = line(m, (u64)c->instance << 12, 1);
		if (p) {
			p[0x14 / 4] = c->get;
			p[0x18 / 4] = c->words;
		}
	}
	c->holds = c->loaded = 0;
}

/* A refused access: the unit that made it stands still until the GPU is started again. */
static void refuse(struct gk_model *m, u32 id, u32 unit, u64 va, int store, u32 why)
{
	struct gk_model_channel *c = &m->channel[id];

	++m->faults;
	c->stuck = 3;
	R(m, 0x259c) |= 1u << unit;
	R(m, 0x2800 + 16 * unit) = c->instance;
	R(m, 0x2804 + 16 * unit) = (u32)va & ~0xfffu;
	R(m, 0x2808 + 16 * unit) = (u32)(va >> 32);
	R(m, 0x280c + 16 * unit) = why | (u32)(store != 0) << 7;
	R(m, 0x2100) |= 1u << 28;
}

/* One word through the channel's page tables. */
static int through(struct gk_model *m, u32 id, u32 unit, u64 va, u32 *v, int store)
{
	u32 why, *p;
	int l2 = 0;
	u64 pa = page(m, space(m, id), va, store, &why, &l2);

	if (why) {
		refuse(m, id, unit, va, store, why);
		return 0;
	}
	if (!l2)
		return word(m, pa + (va & 0xfff), v, store);
	p = line(m, pa, store);
	if (!p || (va & 3))
		return 0;
	if (store)
		p[(va & 0xfff) / 4] = *v;
	else
		*v = p[(va & 0xfff) / 4];
	return 1;
}

/* ------------------------------------------------------------------ the copy engine, class A0B5 */

/* Bytes, page by page. "from" 0: the four bytes of "fill" over and over. */
static int bytes(struct gk_model *m, u32 id, u64 to, u64 from, int fill, u32 value, u32 count)
{
	u32 part, why, i;
	u64 a, b = 0;
	u8 *d, *s;

	while (count) {
		part = 0x1000 - (u32)(to & 0xfff);
		if (!fill && 0x1000 - (u32)(from & 0xfff) < part)
			part = 0x1000 - (u32)(from & 0xfff);
		if (part > count)
			part = count;
		a = page(m, space(m, id), to, 1, &why, 0);
		if (why) {
			refuse(m, id, 0x1b, to, 1, why);
			return 0;
		}
		if (!fill) {
			b = page(m, space(m, id), from, 0, &why, 0);
			if (why) {
				refuse(m, id, 0x1b, from, 0, why);
				return 0;
			}
		}
		d = m->io.page(m->io.context, a);
		s = fill ? d : m->io.page(m->io.context, b);
		if (!d || !s) {
			trouble(m, "copy into nothing", (u32)a, (u32)b);
			return 0;
		}
		for (i = 0; i < part; ++i)
			d[(to & 0xfff) + i] = fill ? (u8)(value >> 8 * (((u32)to + i) & 3)) : s[(from & 0xfff) + i];
		if (!fill)
			m->io.leave(m->io.context, s);
		m->io.leave(m->io.context, d);
		to += part;
		from += part;
		count -= part;
	}
	return 1;
}

static void copy(struct gk_model *m, u32 id, u32 launch)
{
	struct gk_model_channel *c = &m->channel[id];
	u64 from = (u64)c->copy[0] << 32 | c->copy[1], to = (u64)c->copy[2] << 32 | c->copy[3];
	u32 lines = launch & 1 << 9 ? c->copy[7] : 1, length = c->copy[6], i;
	int fill = (launch & 1 << 10) != 0;

	if (c->class[4] != 0xa0b5 || (launch & ~0x600u) != 0x186 || !length || !lines)
		trouble(m, "copy that nobody meant", launch, c->class[4]);
	if (fill) {
		if (c->remap[2] != 0x00030004)
			trouble(m, "remap that nobody meant", c->remap[2], 0);
		if (m->fault_remap) {
			refuse(m, id, 0x1b, to, 1, 0xf);
			return;
		}
		if (m->no_remap)
			return;
		length *= 4;
	}
	++m->copies;
	for (i = 0; i < lines; ++i)
		if (!bytes(m, id, to + (u64)i * c->copy[5], from + (u64)i * c->copy[4], fill, c->remap[0], length))
			return;
}

/* ------------------------------------------------------------------ the graphics unit, class A297 */

static u32 level(struct gk_model *m, u32 number)
{
	if (number && number != 0x3f800000)
		trouble(m, "color that the model cannot do", number, 0);
	return number ? 255 : 0;
}

/* The first work of a channel loads its image and then its patch buffer. */
static int load_context(struct gk_model *m, u32 id)
{
	struct gk_model_channel *c = &m->channel[id];
	u64 image, patch;
	u32 low, v = 0, count = 0, lo = 0, hi = 0, r = 0, i;

	if (c->loaded)
		return 1;
	low = block(m, c->instance, 0x210);
	image = (u64)(block(m, c->instance, 0x214) & 0xff) << 32 | (low & 0xfffff000u);
	if (!m->ready || (low & 7) != 4 || !through(m, id, 0, image + 0xfc, &v, 0) || v != 0x600dc0de) {
		trouble(m, "graphics without a context", id, v);
		c->stuck = 3;
		return 0;
	}
	if (!through(m, id, 0, image + 0x10, &count, 0) || !through(m, id, 0, image + 0x14, &lo, 0) ||
	    !through(m, id, 0, image + 0x18, &hi, 0))
		return 0;
	patch = (u64)hi << 32 | lo;
	for (i = 0; i < count; ++i)
		if (!through(m, id, 0, patch + 8 * i, &r, 0) || r < 0x400000 || r >= 0x600000)
			trouble(m, "patch of something else", r, i);
	if (count != 12)
		trouble(m, "patch buffer", count, 0);
	c->loaded = 1;
	return 1;
}

static void clear(struct gk_model *m, u32 id)
{
	struct gk_model_channel *c = &m->channel[id];
	u64 at = (u64)c->target[0] << 32 | c->target[1];
	u32 x, y, color = level(m, c->color[3]) << 24 | level(m, c->color[0]) << 16 | level(m, c->color[1]) << 8 | level(m, c->color[2]);

	if (c->target[4] != 0xcf || c->target[5] != 1 << 12 || c->target[6] != 1 || (c->target[2] & 127))
		trouble(m, "surface that nobody meant", c->target[4], c->target[5]);
	++m->clears;
	if (m->no_clear)
		return;
	for (y = c->clip[1] & 0xffff; y < (c->clip[1] & 0xffff) + (c->clip[1] >> 16) && y < c->target[3]; ++y)
		for (x = c->clip[0] & 0xffff; x < (c->clip[0] & 0xffff) + (c->clip[0] >> 16) && 4 * x < c->target[2]; ++x)
			if (!through(m, id, 0, at + (u64)y * c->target[2] + 4 * x, &color, 1))
				return;
}

static void illegal(struct gk_model *m, u32 id, u32 method, u32 v)
{
	m->channel[id].stuck = 2;
	R(m, 0x400704) = method;			/* subchannel 0 */
	R(m, 0x400708) = v;
	R(m, 0x404200) = m->channel[id].class[0];
	R(m, 0x400100) |= 0x10;
}

static void graphics(struct gk_model *m, u32 id, u32 method, u32 v)
{
	struct gk_model_channel *c = &m->channel[id];

	if (!(R(m, 0x200) & U_GR) || c->class[0] != 0xa297 || !load_context(m, id)) {
		c->stuck = 3;
		return;
	}
	if (method >= 0x800 && method < 0x824)
		c->target[(method - 0x800) / 4] = v;
	if (method == 0xff4 || method == 0xff8)
		c->clip[(method - 0xff4) / 4] = v;
	if (method >= 0xd80 && method < 0xd90)
		c->color[(method - 0xd80) / 4] = v;
	if (method == 0x19d0 && v == 0x3c)
		clear(m, id);
	if (method == 0x1528 || method == 0x1280 || method == 0x2dc || method == 0xfb8)
		illegal(m, id, method, v);
}

/* ------------------------------------------------------------------ the 2D engine, class 902D */

struct pixel { float c[4]; };				/* red, green, blue, alpha */

static float from_half(u32 h)
{
	float f = (float)(h & 0x3ff) / 1024;
	int e = (int)(h >> 10 & 31);

	f = e ? 1 + f : f;
	for (e = e ? e - 15 : -14; e > 0; --e)
		f *= 2;
	for (; e < 0; ++e)
		f /= 2;
	return h & 0x8000 ? -f : f;
}

static u32 to_half(float f)
{
	u32 sign = f < 0 ? 0x8000 : 0;
	int e = 15;

	f = f < 0 ? -f : f;
	if (f < 1.0f / 16384 / 2048)
		return sign;
	for (; f >= 2 && e < 30; ++e)
		f /= 2;
	for (; f < 1 && e > 1; --e)
		f *= 2;
	return sign | (f >= 1 ? (u32)e << 10 | ((u32)((f - 1) * 1024 + 0.5f) & 0x3ff) : (u32)(f * 1024 + 0.5f));
}

static u32 to_level(float f, u32 most)
{
	return f <= 0 ? 0 : f >= 1 ? most : (u32)(f * (float)most + 0.5f);
}

/* how the four parts lie in a word: bits, first the one that starts at 0 */
static const struct { u32 id, bytes; u8 bits[4], part[4]; } formats[] = {
	{ 0xcf, 4, { 8, 8, 8, 8 }, { 2, 1, 0, 3 } }, { 0xe6, 4, { 8, 8, 8, 0 }, { 2, 1, 0, 3 } },
	{ 0xd5, 4, { 8, 8, 8, 8 }, { 0, 1, 2, 3 } }, { 0xf9, 4, { 8, 8, 8, 0 }, { 0, 1, 2, 3 } },
	{ 0xd1, 4, { 10, 10, 10, 2 }, { 0, 1, 2, 3 } }, { 0xdf, 4, { 10, 10, 10, 2 }, { 2, 1, 0, 3 } },
	{ 0xe8, 2, { 5, 6, 5, 0 }, { 2, 1, 0, 3 } }, { 0xca, 8, { 16, 16, 16, 16 }, { 0, 1, 2, 3 } },
};

/* The surface whose methods begin at s: where a byte of it is. */
static u64 place(const u32 *s, u32 bytes, u32 x, u32 y)
{
	u64 at = (u64)s[8] << 32 | s[9];
	u32 rows = s[2] >> 4 & 15, across = (s[6] * bytes + 63) / 64;

	x *= bytes;
	if (s[1])
		return at + (u64)y * s[5] + x;
	return at + (((u64)(y >> (3 + rows)) * across + x / 64) << (9 + rows)) + ((y >> 3 & ((1u << rows) - 1)) << 9) +
	       (x % 64 / 32 << 8) + (y % 8 / 2 << 6) + (x % 32 / 16 << 5) + (y % 2 << 4) + x % 16;
}

static int one_pixel(struct gk_model *m, u32 id, const u32 *s, u32 f, u32 x, u32 y, struct pixel *p, int store)
{
	u64 va = place(s, formats[f].bytes, x, y);
	u32 w[2] = { 0, 0 }, old, i, at = 0, bits, v, words = formats[f].bytes == 8 ? 2 : 1;

	if (!store) {
		for (i = 0; i < words; ++i)
			if (!through(m, id, 0, (va & ~3ull) + 4 * i, &w[i], 0))
				return 0;
		if (formats[f].bytes == 2)
			w[0] >>= 8 * (va & 2);
	}
	if (!store)
		p->c[3] = 1;
	for (i = 0; i < 4; ++i, at += bits) {
		bits = formats[f].bits[i];
		if (!bits)
			continue;
		if (store) {
			v = bits == 16 ? to_half(p->c[formats[f].part[i]]) : to_level(p->c[formats[f].part[i]], (1u << bits) - 1);
			w[at / 32] |= v << at % 32;
		} else {
			v = w[at / 32] >> at % 32 & ((1u << bits) - 1);
			p->c[formats[f].part[i]] = bits == 16 ? from_half(v) : (float)v / (float)((1u << bits) - 1);
		}
	}
	if (!store)
		return 1;
	if (formats[f].bytes == 2) {
		if (!through(m, id, 0, va & ~3ull, &old, 0))
			return 0;
		w[0] = va & 2 ? (old & 0xffff) | w[0] << 16 : (old & 0xffff0000) | (w[0] & 0xffff);
	}
	for (i = 0; i < words; ++i)
		if (!through(m, id, 0, (va & ~3ull) + 4 * i, &w[i], 1))
			return 0;
	return 1;
}

static u32 format_of(struct gk_model *m, const u32 *s)
{
	u32 f;

	for (f = 0; f < sizeof(formats) / sizeof(formats[0]) && formats[f].id != s[0]; ++f)
		;
	if (f == sizeof(formats) / sizeof(formats[0]) || s[1] > 1 || (s[1] ? s[5] & 63 || s[5] < s[6] * formats[f].bytes : s[2] & ~0xf0u) ||
	    (!s[1] && (s[3] != 1 || s[4])) || (s[9] & 0xff) || !s[6] || !s[7]) {
		trouble(m, "2D surface that nobody meant", s[0], s[1] ? s[5] : s[2]);
		return ~0u;
	}
	return f;
}

/* Blocks and lines lie in pages of different kinds: the chip turns the bytes of a block round by the kind of its page. Whoever
 * reads with another kind than the picture was written with sees it in pieces. */
static void right_kind(struct gk_model *m, u32 id, const u32 *s)
{
	const u32 *held = space(m, id);
	u64 va = (u64)s[8] << 32 | s[9];
	u32 number = (u32)(va >> 12), why, kind;

	if (!page(m, held, va, 0, &why, 0))
		return;
	kind = m->tlb[(number >> 4 ^ number >> 10 ^ held[0] >> 12) % GK_MODEL_TLB].entry[number & 15][1] >> 4 & 0xff;
	if (kind != (s[1] ? 0 : 0xfe))
		trouble(m, "picture in pages of the wrong kind", number, kind);
}

/* The middle of each target pixel is looked up in the source; between the middles of four of its pixels, if so wished. */
static void blit(struct gk_model *m, u32 id)
{
	const u32 *r = m->channel[id].flat;
	const u32 *to = r + 0x200 / 4, *from = r + 0x230 / 4, *t = r + 0x8b0 / 4;
	long long dx = (long long)((u64)r[0x8c4 / 4] << 32 | r[0x8c0 / 4]), dy = (long long)((u64)r[0x8cc / 4] << 32 | r[0x8c8 / 4]);
	long long sx = (long long)((u64)r[0x8d4 / 4] << 32 | r[0x8d0 / 4]), sy = (long long)((u64)r[0x8dc / 4] << 32 | r[0x8d8 / 4]);
	long long u, v, w = from[6], h = from[7];
	u32 a = format_of(m, to), b = format_of(m, from), x, y, i, k, smooth = r[0x88c / 4] == 0x10;
	struct pixel p, q;
	float fu, fv, part;

	++m->blits;
	m->blit_to = (u64)to[8] << 32 | to[9];
	if (a == ~0u || b == ~0u || r[0x260 / 4] || r[0x26c / 4] != 1 || r[0x290 / 4] || r[0x29c / 4] || r[0x2ac / 4] != 3 ||
	    r[0x2b8 / 4] || (r[0x88c / 4] & ~0x10u) || !t[2] || !t[3] || t[0] + t[2] > to[6] || t[1] + t[3] > to[7]) {
		++m->wrong_blits;
		trouble(m, "2D copy that nobody meant", t[0] << 16 | t[1], t[2] << 16 | t[3]);
		return;
	}
	right_kind(m, id, to);
	right_kind(m, id, from);
	for (y = 0; y < t[3]; ++y)
		for (x = 0; x < t[2]; ++x) {
			u = sx + dx * x + dx / 2 - (smooth ? 1ll << 31 : 0);
			v = sy + dy * y + dy / 2 - (smooth ? 1ll << 31 : 0);
			fu = smooth ? (float)(u & 0xffffffff) / 4294967296.0f : 0;
			fv = smooth ? (float)(v & 0xffffffff) / 4294967296.0f : 0;
			p = (struct pixel){ { 0 } };
			for (k = 0; k < (smooth ? 4u : 1u); ++k) {
				long long cu = (u >> 32) + (k & 1), cv = (v >> 32) + (k >> 1);

				part = (k & 1 ? fu : 1 - fu) * (k & 2 ? fv : 1 - fv);
				cu = cu < 0 ? 0 : cu >= w ? w - 1 : cu;
				cv = cv < 0 ? 0 : cv >= h ? h - 1 : cv;
				if (!one_pixel(m, id, from, b, (u32)cu, (u32)cv, &q, 0))
					return;
				for (i = 0; i < 4; ++i)
					p.c[i] += q.c[i] * part;
			}
			if (!one_pixel(m, id, to, a, t[0] + x, t[1] + y, &p, 1))
				return;
		}
}

static void flat(struct gk_model *m, u32 id, u32 method, u32 v)
{
	struct gk_model_channel *c = &m->channel[id];

	if (!(R(m, 0x200) & U_GR) || c->class[3] != 0x902d || !load_context(m, id)) {
		c->stuck = 3;
		return;
	}
	if (method / 4 >= sizeof(c->flat) / sizeof(c->flat[0])) {
		trouble(m, "2D method that nobody meant", method, v);
		return;
	}
	c->flat[method / 4] = v;
	if (method == 0x8dc)
		blit(m, id);
}

/* ------------------------------------------------------------------ the command unit */

static void semaphore(struct gk_model *m, u32 id, u32 what)
{
	struct gk_model_channel *c = &m->channel[id];
	u64 va = (u64)c->semaphore[0] << 32 | c->semaphore[1], t = m->io.time(m->io.context) * 384;
	u32 v = 0, zero = 0, low = (u32)t, high = (u32)(t >> 32);

	switch (what & 0x1f) {
	case 1:						/* wait until it is equal */
	case 4:						/* or greater */
		if (through(m, id, 7, va, &v, 0) && ((what & 0x1f) == 1 ? v != c->semaphore[2] : (int)(v - c->semaphore[2]) < 0))
			c->stuck = 1;
		break;
	case 2:
		if (what & ~0x01100002u)
			trouble(m, "semaphore that nobody meant", what, 0);
		if (through(m, id, 7, va, &c->semaphore[2], 1) && !(what & 1 << 24)) {
			through(m, id, 7, va + 4, &zero, 1);
			through(m, id, 7, va + 8, &low, 1);
			through(m, id, 7, va + 12, &high, 1);
		}
		break;
	default:
		trouble(m, "semaphore that nobody meant", what, 0);
	}
}

static void method(struct gk_model *m, u32 id, u32 sub, u32 at, u32 v)
{
	struct gk_model_channel *c = &m->channel[id];

	if (!at)
		c->class[sub] = v;
	else if (at >= 0x10 && at < 0x1c)
		c->semaphore[(at - 0x10) / 4] = v;
	else if (at == 0x1c)
		semaphore(m, id, v);
	else if (at == 0x20)
		R(m, 0x2100) |= 1u << 31;
	else if (at < 0x100)
		;
	else if (sub == 4 && at >= 0x400 && at < 0x420)
		c->copy[(at - 0x400) / 4] = v;
	else if (sub == 4 && at >= 0x700 && at < 0x70c)
		c->remap[(at - 0x700) / 4] = v;
	else if (sub == 4 && at == 0x300)
		copy(m, id, v);
	else if (!sub)
		graphics(m, id, at, v);
	else if (sub == 3)
		flat(m, id, at, v);
	else
		trouble(m, "method that nobody meant", sub << 16 | at, v);
}

/* One entry of the ring from the word where it stopped. */
static int entry(struct gk_model *m, u32 id, u64 va, u32 count, u32 *done)
{
	struct gk_model_channel *c = &m->channel[id];
	u32 h, v, n, i, at;

	while (*done < count) {
		if (!through(m, id, 7, va + 4 * *done, &h, 0))
			return 0;
		n = h >> 16 & 0x1fff;
		at = (h & 0x1fff) << 2;
		if (h >> 29 == 4) {
			method(m, id, h >> 13 & 7, at, n);
			*done += c->stuck != 1;
		} else {
			if ((h >> 29 != 1 && h >> 29 != 3 && h >> 29 != 5) || *done + 1 + n > count) {
				trouble(m, "word that is no header", h, *done);
				c->stuck = 3;
				return 0;
			}
			for (i = 0; i < n && !c->stuck; ++i) {
				if (!through(m, id, 7, va + 4 * (*done + 1 + i), &v, 0))
					return 0;
				method(m, id, h >> 13 & 7, h >> 29 == 1 ? at + 4 * i : h >> 29 == 5 && i ? at + 4 : at, v);
			}
			if (c->stuck == 1)		/* the wait is tried again from its header */
				return 0;
			*done += 1 + n;
		}
		if (c->stuck)
			return 0;
	}
	return 1;
}

/* A channel is put on when its bell has rung, and as long as something is left to do. */
static void run(struct gk_model *m, u32 id)
{
	struct gk_model_channel *c = &m->channel[id];
	u64 userd, ring;
	u32 put, size, low, high;

	if (!c->pending || !c->enabled || !c->listed || !c->instance || c->stuck > 1 || !(R(m, 0x200) & U_FIFO) || m->within)
		return;
	space(m, id);
	if ((block(m, c->instance, 0x10) & 0xffff) != 0xface || block(m, c->instance, 0xe8) != id) {
		trouble(m, "instance block", id, block(m, c->instance, 0x10));
		c->stuck = 3;
		return;
	}
	m->within = 1;
	c->stuck = 0;
	userd = (u64)block(m, c->instance, 0xc) << 32 & 0xff00000000ull;
	userd |= block(m, c->instance, 8) & ~0x1ffu;
	ring = (u64)(block(m, c->instance, 0x4c) & 0xff) << 32 | block(m, c->instance, 0x48);
	size = 1u << (block(m, c->instance, 0x4c) >> 16 & 31);
	put = get(m, userd + 0x8c);
	if (put >= size)
		trouble(m, "put past the end", put, size);
	while (c->get != put % size && !c->stuck) {
		if (!through(m, id, 7, ring + 8 * c->get, &low, 0) || !through(m, id, 7, ring + 8 * c->get + 4, &high, 0))
			break;
		if (!entry(m, id, (u64)(high & 0xff) << 32 | (low & ~3u), high >> 10 & 0x1fffff, &c->words))
			break;
		c->words = 0;
		c->get = (c->get + 1) % size;
		word(m, userd + 0x88, &c->get, 1);
		++m->jobs;
	}
	c->pending = c->get != put % size;
	m->within = 0;
}

void gk_model_step(struct gk_model *m)
{
	u32 i;

	if (m->alive)
		for (i = 0; i < GK_CHANNELS; ++i)
			run(m, i);
}

/* ------------------------------------------------------------------ the firmware's side */

static void firmware(struct gk_model *m, u32 what)
{
	u32 data = R(m, 0x409500), instance = data & 0xfffffff, held[3], why, i, v;
	u64 image, pa;
	int l2;

	if (!m->ready)
		return;
	switch (what) {
	case 0x21:
		break;
	case 0x10:
		m->mailbox |= 60160;
		break;
	case 0x16:
		m->mailbox |= 67840;
		break;
	case 0x25:
		m->mailbox |= 2048;
		break;
	case 0x03:
		if (data >> 31 && instance)
			take(m, instance, held);	/* and so it is in the L2 */
		m->mailbox |= data >> 31 && instance ? 0x10 : 0x20;
		break;
	case 0x09:
		take(m, instance, held);
		image = (u64)(block(m, instance, 0x214) & 0xff) << 32 | (block(m, instance, 0x210) & 0xfffff000u);
		for (i = 0; i < 60160; i += 4) {
			pa = page(m, held, image + i, 1, &why, &l2);
			if (why || l2) {		/* the driver reads it with the processor afterwards */
				m->mailbox |= 2;
				return;
			}
			v = i < 0x100 ? get(m, pa + (i & 0xfff)) : i * 0x01000193u;
			if (i == 8)
				v = 1;
			if (i == 0xfc)
				v = 0x600dc0de;
			word(m, pa + (i & 0xfff), &v, 1);
		}
		m->mailbox |= 1;
		break;
	default:
		trouble(m, "question to the firmware", what, data);
	}
}

/* The ports of the two small processors: 0 FECS, 1 GPCCS. */
static u32 *port(struct gk_model *m, u32 r, int *which, u32 *at)
{
	u32 base = r & ~0xfffu, o = r & 0xfff;

	if (base != 0x409000 && base != 0x41a000 && base != 0x502000)
		return 0;
	*which = base != 0x409000;
	if (o < 0x180 || o >= 0x1c8 || (o >= 0x18c && o < 0x1c0))
		return 0;
	*at = o & 0xf;
	return o < 0x1c0 ? m->code[*which] : m->data[*which];
}

/* ------------------------------------------------------------------ registers */

static const struct { u32 from, to, unit; } range[] = {
	{ 0x002000, 0x004000, U_FIFO }, { 0x040000, 0x060000, U_FIFO }, { 0x800000, 0x810000, U_FIFO },
	{ 0x070000, 0x071000, U_HUB }, { 0x100000, 0x101000, U_FB }, { 0x140000, 0x180000, U_L2 },
	{ 0x400000, 0x420000, U_GR }, { 0x500000, 0x600000, U_GR },
};

static u32 owner(u32 r)
{
	u32 i;

	for (i = 0; i < sizeof(range) / sizeof(range[0]); ++i)
		if (r >= range[i].from && r < range[i].to)
			return range[i].unit;
	return 0;
}

/* Is somebody there who answers? */
static int answers(struct gk_model *m, u32 r, int store)
{
	u32 unit = owner(r);

	if (!m->alive) {
		trouble(m, store ? "store while the GPU is off" : "load while the GPU is off", r, 0);
		return 0;
	}
	if (r >= 0x1000000 || (r & 3)) {
		trouble(m, "no register", r, 0);
		return 0;
	}
	if (unit && (!(R(m, 0x200) & unit) || !(R(m, 0x120050) & 1))) {
		trouble(m, "unit is not on", r, R(m, 0x200));
		return 0;
	}
	return 1;
}

static u32 interrupts(struct gk_model *m)
{
	return (R(m, 0x2100) & R(m, 0x2140) ? 0x100 : 0) | (R(m, 0x400100) & R(m, 0x40013c) ? 0x1000 : 0) |
	       (R(m, 0x1100) & R(m, 0x1140) ? 0x10000000 : 0) | (R(m, 0x120058) || R(m, 0x12005c) ? 0x40000000 : 0);
}

int gk_model_line(struct gk_model *m)
{
	return m->alive && (R(m, 0x140) & 1) && (interrupts(m) & R(m, 0x640));
}

/* ------------------------------------------------------------------ the clock of the units */

static const u8 divider[] = { 1, 2, 3, 4, 5, 6, 8, 10, 12, 16 };	/* clk_gk20a.c, pl_to_div */

u32 gk_model_mhz(struct gk_model *m)
{
	const u32 c = R(m, 0x137004), by = c >> 16 & 0x3f;

	if (!(R(m, 0x137100) & 1) || !(R(m, 0x137000) & 1) || !(c & 0xff) || by >= sizeof(divider))
		return 0;
	return 12 * m->n / (c & 0xff) / divider[by] / 2 / ((R(m, 0x137250) >> 8 & 0x3f) == 2 ? 2 : 1);
}

/* A slide goes on while nobody looks. */
static void sliding(struct gk_model *m)
{
	if (m->ramp && m->io.time(m->io.context) >= m->ramp && !m->no_ramp) {
		m->ramp = 0;
		m->n = R(m, 0x137004) >> 8 & 0xff;
		++m->slides;
	}
}

static void faster(struct gk_model *m)
{
	const u32 vco = 12 * m->n / (R(m, 0x137004) & 0xff ? R(m, 0x137004) & 0xff : 1), mhz = gk_model_mhz(m);

	if ((R(m, 0x137000) & 1) && (vco < 1000 || vco > 2064))
		trouble(m, "PLL out of its range", vco, m->n);
	if (mhz > m->fastest)
		m->fastest = mhz;
	if (mhz > 852)
		trouble(m, "faster than the chip may be", mhz, 0);
}

/* What may be done to the clock, and when: clk_gk20a.c. */
static void clock_write(struct gk_model *m, u32 r, u32 v)
{
	const u32 old = R(m, r), on = R(m, 0x137000) & 1, used = R(m, 0x137100) & 1;
	const u32 slow = R(m, 0x13701c);

	sliding(m);
	switch (r) {
	case 0x137000:
		if ((v ^ old) & 1) {
			if (used)
				trouble(m, "PLL switched under the units", v, old);
			m->n = R(m, 0x137004) >> 8 & 0xff;
			m->relocks += v & 1;
		}
		break;
	case 0x137004:
		if (on && (v ^ old) & 0x3f00ff)
			trouble(m, "divider changed while the PLL runs", v, old);
		if (on && !(slow >> 22 & 1))
			trouble(m, "the factor jumps", v, old);
		break;
	case 0x13701c:
		if (v >> 31 && !(slow >> 31)) {
			if (!(slow >> 22 & 1) || R(m, 0x13700c) >> 24 != 0x2b || (R(m, 0x137018) >> 16 & 0xff) != 0xb)
				trouble(m, "slide without its settings", v, slow);
			m->ramp = m->io.time(m->io.context) + 40;
		}
		if (!(v >> 31) && m->ramp && !m->no_ramp)
			trouble(m, "slide broken off", v, slow);
		if (!(v >> 31))
			m->ramp = 0;
		break;
	case 0x137100:
		if ((v & 1) && !(old & 1) && !(on && !m->no_lock))
			trouble(m, "units on a PLL that is not locked", v, 0);
		if ((v ^ old) & 1 && (R(m, 0x137250) >> 8 & 0x3f) != 2 && !(v & 1 ? 0 : m->n == 84))
			trouble(m, "from one clock to the other in one jump", v, R(m, 0x137250));
		break;
	}
	R(m, r) = r == 0x137000 ? v & ~0x20000u : v;	/* whether it is locked is not to be written */
	faster(m);
}

static u32 bar0_read(struct gk_model *m, u32 r)
{
	u64 t = m->io.time(m->io.context) * 384;
	u32 v, *p, at;
	int which;

	if (!answers(m, r, 0))
		return 0xbadf1100;
	v = R(m, r);
	p = port(m, r, &which, &at);
	if (p && at == 4) {
		u32 *to = &m->port[which][p == m->data[which]];

		if (r - 4 == 0x41a180 || r - 4 == 0x41a1c0)
			trouble(m, "reading from all GPCs at once", r, 0);
		return *to < (p == m->data[which] ? 2048u : 80u * 64) ? p[(*to)++] : 0;
	}
	switch (r) {
	case 0x000100:
		return interrupts(m);
	case 0x009400:
		return (u32)t & ~31u;
	case 0x009410:
		return (u32)(t >> 32);
	case 0x070000:
	case 0x070004:
	case 0x070010:
	case 0x140828:
	case 0x002284:
		if (m->busy) {
			--m->busy;
			return r == 0x2284 ? 1u << 20 : r == 0x140828 ? 1 : 3;
		}
		return 0;
	case 0x100c80:
		return (v & 0xfc007fff) | 0x00208000;
	case 0x137000:
		return v | (v & 1 && !m->no_lock ? 0x20000 : 0);
	case 0x1328a0:
		sliding(m);
		return R(m, 0x13701c) >> 31 && !m->ramp ? 1u << 24 : 0;
	case 0x134128:
		sliding(m);
		return m->counted && m->io.time(m->io.context) >= m->counted + 2000 ? gk_model_mhz(m) * 100 / 12 : 0x55;
	case 0x404170:
		return v & ~0x10u;
	case 0x40910c:
	case 0x41a10c:
		return m->busy ? --m->busy, 6 : 0;
	case 0x409620:
		return 80;
	case 0x502620:
		return 40;
	case 0x409800:
		if (m->ready && !m->no_firmware && m->io.time(m->io.context) >= m->ready && !(m->port[0][0] & 1u << 31)) {
			m->mailbox |= 1;
			m->port[0][0] |= 1u << 31;	/* "ready" is said once */
		}
		return m->mailbox;
	case 0x400108:
	case 0x400118:
	case 0x400144:
	case 0x400110:
	case 0x400700:
	case 0x40060c:
	case 0x002640:
		return 0;
	case 0x120074:
	case 0x120078:
	case 0x022430:
	case 0x022434:
	case 0x022438:
	case 0x500c30:
		return 1;
	case 0x502608:
		return 0x00040001;
	}
	return v;
}

static void units(struct gk_model *m, u32 v)
{
	u32 off = R(m, 0x200) & ~v, r, i;

	R(m, 0x200) = v;
	for (r = 0; off && r < sizeof(range) / sizeof(range[0]); ++r)
		for (i = range[r].from; range[r].unit & off && i < range[r].to; i += 4)
			R(m, i) = 0;
	if (off & U_GR) {
		m->ready = 0;
		m->mailbox = 0;
		m->port[0][0] = m->port[0][1] = m->port[1][0] = m->port[1][1] = 0;
		for (i = 0; i < GK_CHANNELS; ++i)
			m->channel[i].loaded = 0;
	}
	if (off & U_RING)
		R(m, 0x120050) = 0;
	if (off & (U_FIFO | U_FB))
		R(m, 0x04013c) = R(m, 0x002a04) = R(m, 0x002a08) = R(m, 0x100c80) = R(m, 0x800004) = m->found;
	if (v & (U_GR | U_FB))
		m->busy = 3;
}

static void bar0_write(struct gk_model *m, u32 r, u32 v)
{
	struct gk_model_channel *c;
	u32 *p, at, i;
	int which;

	if (!answers(m, r, 1))
		return;
	if (m->log && m->logged < m->room) {
		m->log[2 * m->logged] = r;
		m->log[2 * m->logged++ + 1] = v;
	}
	p = port(m, r, &which, &at);
	if (p) {
		u32 *to = &m->port[which][p == m->data[which]];

		if (!at)
			*to = (v & 0xffffff) / 4;
		else if (at == 4 && *to < (p == m->data[which] ? 2048u : 80u * 64))
			p[(*to)++] = v;
		return;
	}
	if (r >= 0x800000 && r < 0x800000 + 8 * GK_CHANNELS) {
		c = &m->channel[(r - 0x800000) / 8];
		if (!(r & 4)) {
			at = c->instance;
			c->instance = v >> 31 ? v & 0xfffffff : 0;
			if (c->instance != at || v >> 31)
				c->get = c->words = c->stuck = 0, c->loaded = c->holds = c->pending = 0;
			for (i = 0; v >> 31 && i < GK_CHANNELS; ++i)
				if (&m->channel[i] != c && m->channel[i].instance == c->instance)
					trouble(m, "one instance block for two channels", i, c->instance);
			R(m, r) = v;
		} else {
			if (v & 1 << 10)
				c->enabled = 1;
			if (v & 1 << 11)
				c->enabled = 0;
			R(m, r) = (v & 0xf0000) | (u32)c->enabled;
			run(m, (r - 0x800000) / 8);
		}
		return;
	}
	switch (r) {
	case 0x137000:
	case 0x137004:
	case 0x13701c:
	case 0x137100:
	case 0x137250:
		clock_write(m, r, v);
		return;
	case 0x134124:
		m->counted = v == 0x00110064 ? m->io.time(m->io.context) : 0;
		return;
	case 0x000200:
		units(m, v);
		return;
	case 0x001100:
	case 0x002a00:
	case 0x040108:
	case 0x040148:
	case 0x400108:
	case 0x400144:
	case 0x140820:
		R(m, r) &= ~v;
		return;
	case 0x002100:
		if (v & 1u << 28 && R(m, 0x259c))
			v &= ~(1u << 28);		/* goes with the units' own words */
		R(m, r) &= ~v;
		return;
	case 0x259c:
		R(m, r) &= ~v;
		return;
	case 0x400100:
		R(m, r) &= ~v;
		return;
	case 0x400500:
		R(m, r) = v;
		if ((v & 0x10001) == 0x10001 && !R(m, 0x400100))
			for (i = 0; i < GK_CHANNELS; ++i)
				if (m->channel[i].stuck == 2) {
					m->channel[i].stuck = 0;
					run(m, i);
				}
		return;
	case 0x002274:
		for (i = 0; i < GK_CHANNELS; ++i)
			m->channel[i].listed = 0;
		for (i = 0; i < (v & 0xffff); ++i) {
			at = get(m, ((u64)(R(m, 0x2270) & 0xfffffff) << 12) + 8 * i);
			if (at >= GK_CHANNELS || !m->channel[at].instance || get(m, ((u64)(R(m, 0x2270) & 0xfffffff) << 12) + 8 * i + 4))
				trouble(m, "runlist", at, i);
			else
				m->channel[at].listed = 1;
		}
		m->busy = 2;
		R(m, 0x2a00) |= 1;
		R(m, 0x2100) |= 1u << 30;
		gk_model_step(m);
		return;
	case 0x002634:						/* a preempted channel loads its instance block again */
		R(m, r) = v & ~(1u << 20);
		if ((v & 0xfff) < GK_CHANNELS)
			put_away(m, v & 0xfff);
		++m->preempted;
		return;
	case 0x070004:						/* clean lines only */
		for (i = 0; i < GK_MODEL_LINES; ++i)
			if (!m->l2[i].dirty)
				m->l2[i].valid = 0;
		m->busy = 2;
		return;
	case 0x070010:
		for (i = 0; i < GK_MODEL_LINES; ++i)
			write_back(m, i);
		m->busy = 2;
		return;
	case 0x070000:
	case 0x17e828:
		m->busy = 2;
		return;
	case 0x100cbc:
		if (v >> 31)
			for (i = 0; i < GK_MODEL_TLB; ++i)
				if (v & 2 || m->tlb[i].directory == R(m, 0x100cb8) << 8)
					m->tlb[i].valid = 0;
		return;
	case 0x12004c:
		if (v == 4)
			R(m, 0x120050) = 1;
		if ((v & 0x3f) == 2)
			R(m, 0x120058) = R(m, 0x12005c) = 0;
		R(m, r) = 0;
		return;
	case 0x409840:
		m->mailbox &= ~v;
		return;
	case 0x409100:
	case 0x41a100:
		R(m, r) = v;
		if (R(m, 0x409100) & 2 && R(m, 0x41a100) & 2) {
			m->ready = m->io.time(m->io.context) + 300;
			m->port[0][0] = 0;
		}
		return;
	case 0x409504:
		firmware(m, v);
		return;
	}
	R(m, r) = v;
}

/* The window: USERD, and the bell that a store to a channel's GP_PUT rings. */
static u32 bar1(struct gk_model *m, u32 at, u32 v, int store)
{
	u32 block, why, base, held[3];
	u64 pa = 0;

	if (!answers(m, 0x1704, store) || !(R(m, 0x200) & U_FB))
		return 0xbad0ac00;
	block = R(m, 0x1704);
	if (block >> 31 && !m->no_window) {
		take(m, block & 0xfffffff, held);
		pa = page(m, held, at, store, &why, 0);
	}
	if (!pa) {
		trouble(m, "window onto nothing", at, block);
		return 0xbad0ac00;
	}
	word(m, pa + (at & 0xfff), &v, store);
	base = R(m, 0x2254);
	if (store && base & 1u << 28) {
		base = (base & 0xfffffff) << 12;
		if (at >= base && at < base + 512 * GK_CHANNELS && (at & 511) == 0x8c) {
			m->channel[(at - base) / 512].pending = 1;
			run(m, (at - base) / 512);
		}
	}
	return v;
}

/* ------------------------------------------------------------------ around the GPU */

/* The power chip's bus in packet mode: three words, then what is to be sent. */
static void i2c_word(struct gk_model *m, u32 v)
{
	u32 *w = m->i2c_sent, bytes;

	w[m->i2c_count++] = v;
	if (m->i2c_count < 3)
		return;
	bytes = (w[1] & 0xfff) + 1;
	if (w[0] != 0x10010 || (w[2] & 0xfe) != 0x58 << 1 || bytes > 2)
		trouble(m, "power chip packet", w[0], w[2]);
	if (!(w[2] & 1 << 19) && m->i2c_count == 3)
		return;
	if (w[2] & 1 << 19) {
		m->i2c_received = m->i2c_register == 0x28 ? m->rail ? 0x11 : 0 : m->i2c_register == 0x2b ? 0x42 : 0;
		m->i2c_have = 1;
	} else {
		m->i2c_register = v & 0xff;
		if (bytes == 2 && m->i2c_register == 0x28)
			m->rail = v >> 8 & 1;
		else if (bytes == 2)
			trouble(m, "store to the power chip", v & 0xff, v >> 8 & 0xff);
	}
	m->i2c_count = 0;
	m->i2c_status |= 1u << 7;
}

static void look(struct gk_model *m)
{
	int alive = m->rail && !m->clamp && !m->reset && m->clock == 0x02030000;
	u32 i;

	if (!alive && !m->clean) {			/* it forgets everything */
		m->clean = 1;
		for (i = 0; i < 0x1000000 / 4; ++i)
			m->bar0[i] = 0;
		R(m, 0x000) = 0x0ea000a1;
		R(m, 0x200) = 0xc0010020;
		R(m, 0x137250) = 0x8110003c;
		R(m, 0x137004) = 0x00014201;
		R(m, 0x04013c) = R(m, 0x002a04) = R(m, 0x002a08) = R(m, 0x100c80) = R(m, 0x800004) = m->found;
		for (i = 0; i < sizeof(m->channel); ++i)
			((u8 *)m->channel)[i] = 0;
		for (i = 0; i < GK_MODEL_TLB; ++i)
			m->tlb[i].valid = 0;
		for (i = 0; i < GK_MODEL_LINES; ++i)
			m->l2[i].valid = m->l2[i].dirty = 0;
		m->ready = 0;
		m->mailbox = m->busy = 0;
		m->ramp = m->counted = 0;
		m->n = 0x42;
	}
	if (alive && !m->alive) {
		++m->switched_on;
		m->clean = 0;
	}
	m->alive = alive;
}

u32 gk_model_read(struct gk_model *m, u32 block, u32 offset)
{
	u32 v;

	switch (block) {
	case GK_BAR0:
		return bar0_read(m, offset);
	case GK_BAR1:
		return bar1(m, offset, 0, 0);
	case GK_CAR:
		return offset == 0x008 ? 0 : offset == 0x014 ? 1u << 15 | m->fuse_clock << 7 : offset == 0x018 ? (u32)m->measured << 14 :
		       offset == 0x048 ? (u32)!m->fuses_hidden << 28 | 0x20 : offset == 0x050 ? 0x80000000 : offset == 0x280 ? 0x01020000 :
		       offset == 0x28c ? (u32)m->reset << 24 : offset == 0x67c ? m->clock : 0;
	case GK_FUSE:
		if (!m->fuse_clock || m->fuses_hidden)
			trouble(m, "fuses read without clock, or hidden", offset, 0);
		return offset == 0x910 ? m->sku : offset == 0x930 ? m->speedo : offset == 0xa28 ? 811 : 0;
	case GK_THERMAL:
		if (!m->measured)
			trouble(m, "a processor stands still for good: temperatures without clock", offset, 0);
		if (offset == 0x80)
			return m->armed == 1 ? 0x0f616161 : m->armed ? 0x0f7f7f7f : 0x00616161;
		v = (u32)(m->heat < 0 ? -m->heat : m->heat) - (offset == 0x0d0 + 6 * 0x20 ? 0 : 2000);	/* the GPU is the warmest */
		return 1u << 31 | (v / 1000) << 8 | (v % 1000 >= 500 ? 0x80 : 0) | (m->heat < 0);
	case GK_PMC:
		return offset == 0x6d4 ? m->clamp : 0;
	case GK_MC:
		return offset == 0x970 ? m->hold : offset == 0x974 ? m->hold : 0;
	case GK_I2C:
		if (offset == 0x54 && m->i2c_have) {
			m->i2c_have = 0;
			return m->i2c_received;
		}
		v = m->i2c_status;
		return offset == 0x00 ? 0xc00 : offset == 0x60 ? 8u << 4 | m->i2c_have : offset == 0x68 ? v : 0;
	}
	return 0;
}

void gk_model_write(struct gk_model *m, u32 block, u32 offset, u32 v)
{
	switch (block) {
	case GK_BAR0:
		bar0_write(m, offset, v);
		return;
	case GK_BAR1:
		bar1(m, offset, v, 1);
		return;
	case GK_CAR:
		if (offset == 0x290 && v == 1u << 24)
			m->reset = 1;
		else if (offset == 0x294 && v == 1u << 24)
			m->reset = 0;
		else if (offset == 0x67c)
			m->clock = v;
		else if (offset == 0x328 && v == 1u << 7)
			m->fuse_clock = 1;
		else if (offset == 0x048 && (v & ~(1u << 28)) == 0x20)
			m->fuses_hidden = !(v >> 28);
		else
			trouble(m, "store to the clocks", offset, v);
		break;
	case GK_PMC:
		if (offset != 0x6d4 || v > 1)
			trouble(m, "store to the power controller", offset, v);
		else if (!v && (!m->rail || !m->reset || !m->hold))
			trouble(m, "clamp taken off too early", m->rail, m->reset);
		m->clamp = v;
		break;
	case GK_MC:
		if (offset != 0x970)
			trouble(m, "store to the memory controller", offset, v);
		m->hold = v & 4;
		break;
	case GK_I2C:
		if (offset == 0x50)
			i2c_word(m, v);
		else if (offset == 0x68)
			m->i2c_status &= ~v;
		else if (offset == 0x5c)
			m->i2c_count = m->i2c_have = 0;
		else
			trouble(m, "store to the power chip's bus", offset, v);
		break;
	}
	look(m);
}

void gk_model_reset(struct gk_model *m)
{
	m->clamp = 1;
	m->reset = m->hold = m->rail = 0;
	m->clock = 0x00030000;
	m->i2c_count = m->i2c_status = m->i2c_have = 0;
	m->alive = m->clean = 0;
	m->fuses_hidden = 1;
	m->fuse_clock = 0;
	m->sku = 0x27;
	m->speedo = 1991;				/* as the tablet's */
	m->ramp = m->counted = 0;
	look(m);
}

int gk_model_off(const struct gk_model *m)
{
	return m->clamp == 1 && !m->reset && !m->hold && !m->rail && m->clock == 0x00030000 && !m->i2c_count && !m->i2c_have && m->fuses_hidden;
}

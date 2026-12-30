/* SPDX-License-Identifier: GPL-2.0 */
/*
 * Which speed is right for the work and for the temperature.
 *
 * The voltage is always the same, so a piece of work costs nearly the same energy at every speed, and faster means sooner done. But an
 * idle clock costs a little, and much work at a high speed makes the chip warm. So: slow without work, at once fast with much of it, and
 * in between the speed at which the work takes half of the time.
 *
 * Android's driver for this chip looks at the load the same way (gk20a_scale.c with its governor), and slows down from 73 degrees on
 * (board-ardbeg-power.c, "gpu-balanced"). Here the driver knows its work exactly: it hands over one buffer after the other and waits for
 * each. The speed changes only between two of them.
 */
#include "regs.h"

#define LAST		(GK_LEVELS - 1)
#define WINDOW_US	50000			/* so long is looked at the work */
#define FULL		900			/* 1/1000: then the highest speed at once */
#define HALF		500
#define HOLD_US		500000			/* so long less has to be enough, before it gets slower */
#define HEAT_US		100000
#define COOLER_US	1000000			/* after the heat: one step up in that time */
#define HOT		73000			/* 1/1000 degree: where it begins to slow down */
#define TOO_HOT		82000			/* the first level from here on; at 97 the chip switches the tablet off by itself */
#define CALM		1500			/* that much cooler than necessary before a step up */
#define ERRORS		2

/* The highest level for that temperature: nine steps in nine degrees. */
static u32 for_heat(int t)
{
	return t < HOT ? LAST : t >= TOO_HOT ? 0 : (u32)((TOO_HOT - t) * LAST + TOO_HOT - HOT - 1) / (TOO_HOT - HOT);
}

static void feel(struct gk20a *g, u64 now)
{
	struct gk_pace *p = &g->pace;
	const int fresh = !p->heat_known || now - p->heat_at > 2 * COOLER_US;
	int t = 0;

	p->heat_at = now;
	p->heat_known = gk_heat(g, &t);
	if (!p->heat_known) {
		p->cool = 0;
		return;
	}
	p->heat = t;
	if (t > p->hottest)
		p->hottest = t;
	if (fresh || for_heat(t) < p->cool) {
		p->cool = for_heat(fresh ? t + CALM : t);
		p->cool_at = now;
	} else if (for_heat(t + CALM) > p->cool && now - p->cool_at >= COOLER_US) {
		++p->cool;
		p->cool_at = now;
	}
}

/* The highest level that nothing is against, and what is against more. */
static u32 ceiling(struct gk_pace *p)
{
	u32 top = p->chip;

	p->why = top < LAST ? GK_HELD_CHIP : 0;
	if (p->most && gk_mhz(top) > p->most) {
		while (top && gk_mhz(top) > p->most)
			--top;
		p->why |= GK_HELD_SETTING;
	}
	if (p->hold) {
		top = 0;
		p->why |= GK_HELD_SESSION;
	}
	if (p->errors >= ERRORS) {
		top = 0;
		p->why |= GK_HELD_ERRORS;
	}
	if (!p->heat_known)
		p->why |= GK_HELD_NO_HEAT;
	else if (p->cool < top)
		p->why |= GK_HELD_HOT;
	if (p->cool < top)
		top = p->cool;
	p->top = top;
	return top;
}

static u32 bottom(const struct gk_pace *p)
{
	u32 low = 0;

	while (low < LAST && gk_mhz(low + 1) <= p->least)
		++low;
	return low;
}

/* The slowest level that is enough for that much work. */
static u32 for_load(const struct gk_pace *p)
{
	const u32 mhz = gk_mhz(p->level) * p->load / HALF;
	u32 to = 0;

	if (p->load >= FULL)
		return LAST;
	while (to < LAST && gk_mhz(to) < mhz)
		++to;
	return to;
}

static void look(struct gk_pace *p, u64 now)
{
	const u64 span = now - p->since;
	u32 to;

	if (span < WINDOW_US)
		return;
	p->load = p->busy >= span ? 1000 : (u32)(p->busy * 1000 / span);
	p->since = now;
	p->busy = 0;
	to = for_load(p);
	if (to >= p->want) {
		p->want = to;
		p->lower_since = 0;
	} else {
		if (!p->lower_since) {
			p->lower_since = now;
			p->lower = 0;
		}
		if (to > p->lower)
			p->lower = to;
		if (now - p->lower_since >= HOLD_US) {
			p->want = p->lower;
			p->lower_since = 0;
		}
	}
}

/* Before a piece of work, while the GPU has nothing to do. */
int gk_pace(struct gk20a *g)
{
	struct gk_pace *p = &g->pace;
	const u64 now = gk_now(g);
	u32 to, top;

	if (!g->on)
		return GK_OK;
	gk_counted(g);
	if (!p->heat_at || now - p->heat_at >= HEAT_US)
		feel(g, now);
	look(p, now);
	top = ceiling(p);
	to = p->wish && now < p->wish_until ? p->wish - 1 : p->want;
	if (to < bottom(p) && !p->wish)
		to = bottom(p);
	if (now >= p->wish_until)
		p->wish = 0;
	if (to > top)
		to = top;
	return gk_set_level(g, to);
}

void gk_worked(struct gk20a *g, u64 us)
{
	g->pace.busy += us;
}

/* There has been no work for a while. */
int gk_pace_idle(struct gk20a *g)
{
	struct gk_pace *p = &g->pace;
	const u64 now = gk_now(g);

	if (!g->on)
		return GK_OK;
	gk_counted(g);
	p->want = 0;
	p->lower_since = p->busy = p->load = 0;
	p->since = now;
	if (p->wish && now < p->wish_until)
		return GK_OK;
	return gk_set_level(g, 0);
}

/* A program wants to measure at that speed: the highest one that is not above it. It has to say so again and again. */
void gk_wish(struct gk20a *g, u32 mhz, u32 us)
{
	u32 to = 0;

	while (to < LAST && gk_mhz(to + 1) <= mhz)
		++to;
	g->pace.wish = mhz ? to + 1 : 0;
	g->pace.wish_until = gk_now(g) + us;
}

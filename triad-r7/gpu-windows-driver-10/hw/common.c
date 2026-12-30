/* SPDX-License-Identifier: GPL-2.0 */
/* Registers, waiting, notes, memory. */
#include "regs.h"

/* With the GPU's power off its registers do not answer and the processor would hang on them: then nothing is read. */
u32 gk_rd(struct gk20a *g, u32 r)
{
	return g->on ? g->os.read(g->os.context, GK_BAR0, r) : 0xffffffff;
}

void gk_wr(struct gk20a *g, u32 r, u32 v)
{
	if (g->on)
		g->os.write(g->os.context, GK_BAR0, r, v);
}

/* What nobody answered for is not written back. */
void gk_mask(struct gk20a *g, u32 r, u32 clear, u32 set)
{
	u32 v = gk_rd(g, r);

	if (v >> 20 != 0xbad)
		gk_wr(g, r, (v & ~clear) | set);
	else if (!g->broken++)
		gk_say(g, "BADW", r, v);
}

u32 gk_soc(struct gk20a *g, u32 block, u32 r)
{
	return g->os.read(g->os.context, block, r);
}

void gk_soc_put(struct gk20a *g, u32 block, u32 r, u32 v)
{
	g->os.write(g->os.context, block, r, v);
}

void gk_wait(struct gk20a *g, u32 us)
{
	g->os.wait(g->os.context, us);
}

void gk_at(struct gk20a *g, u32 at)
{
	g->at = at;
	g->os.stage(g->os.context, at);
}

u64 gk_now(struct gk20a *g)
{
	return g->os.time(g->os.context);
}

int gk_bad(u32 v)
{
	return v >> 20 == 0xbad || v == 0xffffffff;
}

/* Until the register reads "want" under the mask. The clock is read before the register, so that a thread that was put
 * aside for longer than the limit still looks once more. */
int gk_poll(struct gk20a *g, u32 r, u32 mask, u32 want, u32 us)
{
	u64 end = gk_now(g) + us;
	u32 v, step = 2;
	int late;

	for (;;) {
		late = gk_now(g) >= end;
		v = gk_rd(g, r);
		if (gk_bad(v)) {
			gk_say(g, "BAD ", r, v);
			return GK_REGISTER;
		}
		if ((v & mask) == want)
			return GK_OK;
		if (late) {
			gk_say(g, "LATE", r, v);
			return GK_TIMEOUT;
		}
		if (g->os.stop(g->os.context))
			return GK_STOPPED;
		gk_wait(g, step);
		if (step < 20)
			step += 2;
	}
}

void gk_say(struct gk20a *g, const char *what, u32 a, u32 b)
{
	struct gk_note *n = &g->note[g->notes++ % GK_NOTES];

	n->what = (u32)(u8)what[0] | (u32)(u8)what[1] << 8 | (u32)(u8)what[2] << 16 | (u32)(u8)what[3] << 24;
	n->a = a;
	n->b = b;
	n->us = (u32)gk_now(g);
}

int gk_take(struct gk20a *g, struct gk_memory *m, u32 bytes, int map)
{
	if (!m->cpu) {				/* otherwise it is there from an earlier start */
		bytes = (bytes + 0xfff) & ~0xfffu;
		m->cpu = g->os.take(g->os.context, bytes, &m->pa);
		if (!m->cpu)
			return GK_NO_MEMORY;
		m->bytes = bytes;
	}
	if (map != GK_NOT_MAPPED && !m->va) {
		m->va = g->os.map(g->os.context, m->pa, m->bytes >> 12, (u32)map);
		if (!m->va)
			return GK_NO_MEMORY;
		++g->maps;
	}
	return GK_OK;
}

void gk_zero(struct gk_memory *m)
{
	volatile u32 *p = m->cpu;
	u32 i;

	for (i = 0; i < m->bytes / 4; ++i)
		p[i] = 0;
}

void gk_barrier(struct gk20a *g)
{
	g->os.barrier(g->os.context);
}

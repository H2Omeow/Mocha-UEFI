/* SPDX-License-Identifier: GPL-2.0 */
/*
 * Copies and fills by the copy engine, class A0B5 on subchannel 4 (cla0b5.h in ../../gpu-copy-engine/reference).
 *
 * The copy is the job of ../../gpu-copy-engine, which moved 44,544 bytes on the board without an error: lines from a
 * pitch layout to a pitch layout. The fill uses the engine's "remap", which replaces what was read by a constant; it is
 * documented and NVIDIA's own drivers use it, but it has not run on this board yet. Therefore the start tries it once, and
 * if it does not do what it should, fills are copies of a page that the processor has filled.
 */
#include "regs.h"

#define COPY_CLASS	0xa0b5
#define INC(m, n)	(0x20000000u | (u32)(n) << 16 | 4u << 13 | (m) >> 2)	/* n words from method m on, subchannel 4 */
#define IMM(m, v)	(0x80000000u | (u32)(v) << 16 | 4u << 13 | (m) >> 2)	/* a 13 bit value in the header itself */
#define C_LAUNCH	0x300
#define   L_NOT_PIPELINED	2
#define   L_FLUSH	(1 << 2)
#define   L_PITCH	(1 << 7 | 1 << 8)
#define   L_LINES	(1 << 9)
#define   L_REMAP	(1 << 10)
#define C_ADDRESSES	0x400			/* in hi, lo, out hi, lo, pitch in, out, line length, line count */
#define C_REMAP		0x700			/* constant A, constant B, components */
#define   R_A_WORD	(4u | 3u << 16)		/* one destination component, constant A, four bytes */

#define LINE		4096u
#define LINES		4096u			/* 16 MiB at a time */
#define JOB_WORDS	1024u
#define JOB_ONE		10u			/* the most that one round of the loops below adds */

static u32 lines(u32 *w, u64 to, u64 from, u32 pitch_in, u32 pitch_out, u32 length, u32 count, u32 launch)
{
	w[0] = INC(C_ADDRESSES, 8);
	w[1] = (u32)(from >> 32);
	w[2] = (u32)from;
	w[3] = (u32)(to >> 32);
	w[4] = (u32)to;
	w[5] = pitch_in;
	w[6] = pitch_out;
	w[7] = length;
	w[8] = count;
	w[9] = IMM(C_LAUNCH, launch);
	return 10;
}

int gk_copy(struct gk20a *g, struct gk_channel *c, u64 to, u64 from, u64 bytes, u32 us)
{
	u32 *w = g->words, n, count;
	int e = GK_OK;

	while (bytes && !e) {
		n = 0;
		w[n++] = INC(0, 1);
		w[n++] = COPY_CLASS;
		while (bytes && n + JOB_ONE <= JOB_WORDS) {
			count = bytes / LINE > LINES ? LINES : (u32)(bytes / LINE);
			if (count) {
				n += lines(w + n, to, from, LINE, LINE, LINE, count, L_NOT_PIPELINED | L_FLUSH | L_PITCH | L_LINES);
				count *= LINE;
			} else {
				count = (u32)bytes;
				n += lines(w + n, to, from, count, count, count, 1, L_NOT_PIPELINED | L_FLUSH | L_PITCH | L_LINES);
			}
			to += count;
			from += count;
			bytes -= count;
		}
		e = gk_run(g, c, w, n, us);
	}
	return e;
}

/* Whole words. */
int gk_fill(struct gk20a *g, struct gk_channel *c, u64 to, u32 pattern, u64 bytes, u32 us)
{
	volatile u32 *page = g->pattern.cpu;
	u32 *w = g->words, n, i, count;
	int e = GK_OK;

	if ((to | bytes) & 3)
		return GK_FAULT;
	if (!g->remap) {
		for (i = 0; i < LINE / 4; ++i)
			page[i] = pattern;
		gk_barrier(g);
	}
	while (bytes && !e) {
		n = 0;
		w[n++] = INC(0, 1);
		w[n++] = COPY_CLASS;
		if (g->remap) {
			w[n++] = INC(C_REMAP, 3);
			w[n++] = pattern;
			w[n++] = 0;
			w[n++] = R_A_WORD;
		}
		while (bytes && n + JOB_ONE <= JOB_WORDS) {
			count = bytes / LINE > LINES ? LINES : (u32)(bytes / LINE);
			if (!g->remap) {
				count = bytes > LINE ? LINE : (u32)bytes;
				n += lines(w + n, to, g->pattern.va, count, count, count, 1,
					   L_NOT_PIPELINED | L_FLUSH | L_PITCH | L_LINES);
			} else if (count) {	/* the length counts what is written, here words */
				n += lines(w + n, to, to, LINE, LINE, LINE / 4, count,
					   L_NOT_PIPELINED | L_FLUSH | L_PITCH | L_LINES | L_REMAP);
				count *= LINE;
			} else {
				count = (u32)bytes;
				n += lines(w + n, to, to, count, count, count / 4, 1,
					   L_NOT_PIPELINED | L_FLUSH | L_PITCH | L_LINES | L_REMAP);
			}
			to += count;
			bytes -= count;
		}
		e = gk_run(g, c, w, n, us);
	}
	return e;
}

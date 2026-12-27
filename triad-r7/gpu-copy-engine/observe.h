/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef MOCHA_GPU_COPY_OBSERVE_H
#define MOCHA_GPU_COPY_OBSERVE_H

#include <cpu_func.h>
#include <i2c.h>
#include <linux/delay.h>
#include <stdio.h>
#include <time.h>
#include <video.h>
#include <asm/system.h>

#define MGP_NOT_READ	0xeeee0000u
#define MGP_UNSTABLE	0xeeee0001u
#define MGP_VCO_LOADS	25000		/* every 2 us: 50 ms */
#define MGP_LOADS	12500		/* every 20 us: 250 ms, for the waits of ../gpu-first-command */
#define MGP_WAIT	25000		/* every 20 us: 500 ms for the last mark. The GPU gives up on a stuck switch after 260 ms */
#define MGP_BLOCK	0xf4000000u	/* the 1 MB of RAM this probe uses */
#define MGP_BLOCK_SIZE	0x100000u
#define MGP_RESULT_AT	0xc0100		/* where in it the last mark goes, */
#define MGP_PAYLOAD	0x600dc0deu	/* and what it is */

/* gpu-copy.c: fixed register loads, the fixed set of stores, a few words of the GPU's window, one block of RAM. */
extern u32 mocha_gpu_get(unsigned int which);
extern void mocha_gpu_put(unsigned int op);
extern u32 mocha_gpu_boot0(void);
extern u32 mocha_gpu_word(unsigned int n);
extern void mocha_gpu_poke(unsigned int op);
extern u32 mocha_window_get(unsigned int n);
extern void mocha_window_put(unsigned int op);
extern u32 mocha_ram_want(u32 at, unsigned int copied);
extern void mocha_ram_fill(void);
extern u32 mocha_ram_differs(u32 at, unsigned int copied);
extern u32 mocha_ram_look(u32 at);
extern void mocha_ram_put(unsigned int op);

/* v[] slots. 0..29 are always printed, then a, m or b by how far the probe came, then c; what is printed enters the checksum. */
enum {
	MGP_S = 0,	/* start: 6 registers, chip, r44, r28, r2b */
	MGP_STAGE = 10,	/* power steps completed, 0..8 */
	MGP_T_STAT, MGP_T_RST, MGP_T_PLLP, MGP_T_R28, MGP_T_R2B, MGP_T_CLAMP, MGP_T_RST2, MGP_T_CTRL,
	MGP_BOOT0 = 19,
	MGP_E = 20,	/* end: 6 registers, r44, r28, r2b */
	MGP_RESTORED = 29,

	/* the a lines, 53 values: up to the FIFO. Printed only if the probe stopped in it: phase 1..7 */
	MGP_A = 30,
	MGP_PRE = 30,	/* before the ring reset: words 0, 1, 5..7 */
	MGP_WR = 35,	/* ring read-backs: gpc2clk_out, mc_enable off, mc_enable on, command, decode_config */
	MGP_SET = 40,	/* before the PLL stores: OSC_CTRL, start_results, words 1..7 */
	MGP_C = 49,	/* read-backs of the PLL's C1..C6, loads without lock, last cfg, C7: loads without 1, last sel_vco; C8 */
	MGP_CNT = 60,	/* counter: cfg read-back, count, count again */
	MGP_GATE = 63,	/* before the FIFO stores: words 0..7, 13..17 */
	MGP_LOOK = 76,	/* first look: words 0, 5..7, 22, 23 */
	MGP_F = 82,	/* F3..F16: the last word loaded */

	/* the m lines, 33 values: M1..M9, MGP_M up to MGP_MC and what follows it. Printed only if it stopped there: phase 8..10 */
	MGP_M = 83,
	MGP_OPEN = 83,	/* the four units are on: words 17..21, 38..43 */
	MGP_FB = 94,	/* M5, M6: loads before it was done, last word */
	MGP_INV = 98,	/* M7, room for M8 and M9, M9: the same */
	MGP_BOUND = 104,	/* words 17..21 after M9 */
	MGP_M2 = 109,	/* read-back of M2 */
	MGP_M4 = 110,	/* read-back of M4 */

	/* the b lines, 152 values: from phase 11 on. The first five end the m lines */
	MGP_B = 111,
	MGP_M1 = 111,	/* read-back of M1 */
	MGP_M3 = 112,	/* read-back of M3 */
	MGP_MC = 113,	/* error record of the memory controller before M3: 3 registers */
	MGP_TEST = 116,	/* B1, B2, B4, the CPU at once, flush (2), the CPU after it, B5 read back */
	MGP_SEEN = 124,	/* fifo_intr_0 after the last use of the window before "start" */
	MGP_PAGE = 125,	/* the last word of the ring, the commands or the other pages read through the window */
	MGP_READY = 126,	/* words 17..21 after that */
	MGP_P = 131,	/* read-backs of N1, P1, P2, P3 */
	MGP_GR = 135,	/* words 49..54, 108, 109, 17..21: graphics unit, channel 5, copy engine, flags */
	MGP_CH = 148,	/* read-backs of C1, C2, C3, R1; words 56..58, 17..21 */
	MGP_RUN = 160,	/* R2: loads before the runlist was taken, last word; mgp_event() */
	MGP_G = 169,	/* G1, G2 */
	MGP_TIME = 171,	/* mgp_times() before G3, at the first and at the second look */
	MGP_DONE = 183,	/* G3: looks at the RAM without the last mark, then loads of fifo_intr_0 without bit 31 */
	MGP_LIVE = 185,	/* at once: words of targets 1 to 3 that are not copied right, the first of them, what it holds */
	MGP_RESULT = 190,	/* the four words of each mark: 0001, 0002, 0003, 0004, c0de */
	MGP_FIRST = 210,	/* GP_GET and GP_PUT through the window, words 60..67, 108 */
	MGP_MORE = 221,	/* only without a result: flush (2), the CPU, the window, words 68..82, 110, 111 */
	MGP_IDLE = 242,	/* loads while engine 0 was busy, last word; engine 1 */
	MGP_K = 246,	/* K1 read back; K2: loads before it was done, last word; K3: the same; K4 read back; mgp_event() */
	MGP_QUIET = 259,	/* rounds while the graphics unit was busy, last words of fifo_engine_status(0), gr_engine_status */
	MGP_Q = 262,	/* how many of Q1..Q9 were made */

	/* the c lines, 59 values: always */
	MGP_CC = 263,
	MGP_T1 = 263,	/* read-backs of T1, F1, F2 */
	MGP_FSUM = 266,	/* F3..F16: a checksum of all words loaded */
	MGP_FLAGS = 267,	/* words 17..21, and again after 10 ms */
	MGP_FAULT = 277,	/* word 83 and the four words of a unit: after an MMU fault or without a result */
	MGP_L1 = 282,	/* L1: loads before it was done, last word */
	MGP_S2 = 284,	/* read-backs of S2, S3 */
	MGP_MC2 = 286,	/* error record of the memory controller after S3 */
	MGP_OFF = 289,	/* PLL off: loads of sel_vco without 0, last sel_vco, cfg */
	MGP_HELD = 292,	/* before the clamp: client status, rounds in which it did not hold */
	MGP_RAM = 294,	/* words that differ before power-on; then mgp_ram(): before power-on or after power-off */
	MGP_LAST = 308,	/* the RAM after power-off, see mgp_last_at */
	MGP_RAIL_US = 317,	/* rail on to rail off */
	MGP_PLL_US = 318,	/* PLL enabled to PLL disabled */
	MGP_STORES = 319,	/* how many of T1, F1..F16 were made */
	MGP_STEPS = 320,	/* how many steps of the window test went well, 0..150 */
	/*
	 * 0 none, 1 first gate refused, 2 second gate refused, 3 PLL on but not used, 4 sel_vco never read 1,
	 * 5 third gate refused, 6 first look refused, 7 a FIFO register read as an error, 8 the four units are not as
	 * expected, 9 not bound or not flushed, 10 not invalidated, 11 the first word through the window was wrong,
	 * 12 the window test stopped later, 13 the graphics unit is not as expected, 14 the channel is not bound as
	 * expected, 15 the runlist was not taken as expected, 16 its place in the ring is not 0, 17 started, the last
	 * mark did not come in time, 18 it came
	 */
	MGP_PHASE = 321,
	MGP_VALUES = 322,
};

/* Runs of offsets, and the first and the last word of a page. */
#define MGP_4(a)	(a), (a) + 4, (a) + 8, (a) + 12
#define MGP_16(a)	MGP_4(a), MGP_4((a) + 0x10), MGP_4((a) + 0x20), MGP_4((a) + 0x30)
#define MGP_ENDS(a)	(a), (a) + 0xffc

/* The words of the block behind words 1..145 of the window. */
static const u32 mgp_page_at[145] = {
	MGP_4(0xa0000),				/* the command ring */
	MGP_16(0xd0000), MGP_16(0xd0040), MGP_16(0xd0080), MGP_16(0xd00c0),	/* the job */
	MGP_4(0xb0000), MGP_4(0xb0010), 0xb0020, 0xb0024,	/* the "job done" command */
	MGP_4(0xc0200), MGP_4(0xc0300), MGP_4(0xc0400), MGP_4(0xc0500), MGP_4(0xc0100), 0xc0ffc,	/* where the marks go */
	MGP_ENDS(0xd2000), MGP_ENDS(0xd4000),	/* source and target of copy 1 */
	MGP_ENDS(0xd6000), MGP_ENDS(0xd7000), MGP_ENDS(0xd9000), MGP_ENDS(0xda000), MGP_ENDS(0xdb000),	/* copy 2 */
	MGP_ENDS(0xe0000), MGP_ENDS(0xe1000), MGP_ENDS(0xe2000), MGP_ENDS(0xe3000),	/* source 3 */
	MGP_ENDS(0xe4000), MGP_ENDS(0xe5000), MGP_ENDS(0xe6000), MGP_ENDS(0xe7000),
	MGP_ENDS(0xef000), MGP_ENDS(0xee000), MGP_ENDS(0xed000), MGP_ENDS(0xec000),	/* target 3, backwards */
	MGP_ENDS(0xeb000), MGP_ENDS(0xea000), MGP_ENDS(0xe9000), MGP_ENDS(0xe8000),
};

/* The five marks, in the order in which they are written. */
static const u32 mgp_mark_at[5] = { 0xc0200, 0xc0300, 0xc0400, 0xc0500, MGP_RESULT_AT };

/* Looked at after power-off: GP_PUT and GP_GET of channel 5, then both as its instance block keeps them, the marks. */
static const u32 mgp_last_at[9] = { 0x30a8c, 0x30a88, 0x80000, 0x80014, 0xc0200, 0xc0300, 0xc0400, 0xc0500, MGP_RESULT_AT };

/* The units of words 84.., 88.., 92.., 96.. and 100..: HOST0, CE2, SCHED, graphics, BAR1. */
static const u32 mgp_fault_unit[5] = { 0x07, 0x1b, 0x06, 0x00, 0x04 };

/* Text is on the screen before anything after it runs. */
static noinline void mgp_say(const char *text)
{
	puts(text);
	video_sync_all();
}

/* The stock stability rule: one read, then five more that all agree. */
static noinline u32 mgp_stat_held(void)
{
	u32 first, now;
	int tries, i;

	for (tries = 0; tries < 100; ++tries) {
		udelay(10);
		first = mocha_gpu_get(5);
		for (i = 0; i < 5; ++i) {
			now = mocha_gpu_get(5);
			if (now != first)
				break;
		}
		if (i == 5 && (first & 4))
			return first;
	}
	return MGP_UNSTABLE;
}

/* SMPS45 control, TPS65913 0x58 register 0x28: only 0x00 (off) and 0x01 (on) can be written. */
static noinline int mgp_rail(struct udevice *pmic, int on)
{
	return dm_i2c_reg_write(pmic, 0x28, on ? 0x01 : 0x00);
}

/* What a GK20A register that does not answer reads as: badxxxxx, or all ones. */
static noinline int mgp_error(u32 word)
{
	return word >> 20 == 0xbad || word == 0xffffffff;
}

/* Loads only: GK20A words from..to-1 of the gpu-copy.c table into dst[]. */
static noinline void mgp_read(u32 *dst, int from, int to)
{
	int i;

	for (i = from; i < to; ++i)
		dst[i - from] = mocha_gpu_word(i);
}

/* The five flags, words 17..21; returns whether any of them is up. */
static noinline int mgp_flags(u32 *dst)
{
	mgp_read(dst, 17, 22);
	return (dst[0] | dst[1] | dst[2] | dst[3] | dst[4]) != 0;
}

/*
 * Loads sel_vco every 2 us until it reads want; dst[0] = loads that did not, dst[1] = the
 * last word. A register that does not answer ends it: since T1 each such load takes long.
 */
static noinline int mgp_vco(u32 *dst, u32 want)
{
	for (dst[0] = 0; dst[0] < MGP_VCO_LOADS; ++dst[0]) {
		dst[1] = mocha_gpu_word(2);
		if (dst[1] == want)
			return 1;
		if (mgp_error(dst[1]))
			return 0;
		udelay(2);
	}
	return 0;
}

/*
 * F3..F16, counted from 0: load, store, load. When a register reads as an error
 * (badxxxxx), before or after its store, nothing more is written.
 */
static noinline int mgp_stores(u32 *v, int from, int to)
{
	int i, k;

	for (i = from; i < to; ++i)
		for (k = 0; k < 2; ++k) {
			v[MGP_F] = mocha_gpu_word(24 + i);
			v[MGP_FSUM] = (v[MGP_FSUM] << 1 | v[MGP_FSUM] >> 31) ^ v[MGP_F];
			if (v[MGP_F] >> 20 == 0xbad)
				return 0;
			if (!k) {
				mocha_gpu_poke(16 + i);
				++v[MGP_STORES];
			}
		}
	return 1;
}

/*
 * A stock wait: loads word n, 20 us apart, until the bits of mask are all 0 (set = 0)
 * or not all 0 (set = 1). dst[0] = loads that did not end it, dst[1] = the last word.
 * It returns 0 after that many loads, or as soon as the register does not answer.
 */
static noinline int mgp_poll(u32 *dst, int n, u32 mask, int set, int loads)
{
	for (dst[0] = 0; dst[0] < loads; ++dst[0]) {
		dst[1] = mocha_gpu_word(n);
		if (mgp_error(dst[1]))
			return 0;
		if (!(dst[1] & mask) == !set)
			return 1;
		udelay(20);
	}
	return 0;
}

/* gk20a_mm_fb_flush(): what the GPU has written arrives in the memory. */
static noinline int mgp_flush(u32 *dst)
{
	mocha_gpu_poke(37);
	return mgp_poll(dst, 44, 3, 0, 101);
}

/*
 * After a runlist was taken: waits for bit 30 of fifo_intr_0, which says so, and clears
 * it the stock way (E1, E2). dst[0] = loads without it, dst[1] = the last word; then the
 * five flags. If it does not come, it is only recorded. Returns whether a flag is up.
 */
static noinline int mgp_event(u32 *dst, int taken)
{
	if (taken && mgp_poll(dst, 21, 1u << 30, 1, MGP_LOADS)) {
		mocha_gpu_poke(51);
		mocha_gpu_poke(52);
		(void)mocha_gpu_word(21);	/* the store has arrived; then time for mc_intr_0 to follow */
		udelay(20);
	}
	return mgp_flags(dst + 2);
}

/* Whether the FIFO unit reports anything after a use of the window; an MMU fault is bit 28. */
static noinline int mgp_flagged(u32 *v)
{
	v[MGP_SEEN] = mocha_gpu_word(21);
	return v[MGP_SEEN] != 0;
}

/* The clock of the GPU, its high half, the low one and the high one again; then the firmware's own, in us. For the record. */
static noinline void mgp_times(u32 *dst)
{
	mgp_read(dst, 112, 115);
	dst[3] = timer_get_us();
}

/*
 * Compares the block from an offset on with what it must hold, as filled in or, if copied
 * is not 0, as the three copies leave it, and counts the words that differ: dst[0] in the
 * five marks, dst[1..3] in what copies 1 to 3 write, dst[4] between the lines of target 2,
 * dst[5] in the three sources, dst[6] in the 512 bytes of channel 5 in the USERD, dst[7]
 * in the first 512 bytes of its instance block, dst[8] anywhere else. dst[9] = offset of
 * the first of kinds 4, 5 and 8, which must never change (the size of the block if there
 * is none), dst[10] = what it holds; dst[11], dst[12] the same for kinds 1 to 3. Returns
 * how many differ.
 */
static noinline u32 mgp_ram(u32 *dst, u32 from, int copied)
{
	u32 at, all = 0;
	int i, place;

	for (i = 0; i < 13; ++i)
		dst[i] = 0;
	dst[9] = MGP_BLOCK_SIZE;
	dst[11] = MGP_BLOCK_SIZE;
	for (at = mocha_ram_differs(from, copied); at < MGP_BLOCK_SIZE; at = mocha_ram_differs(at + 4, copied)) {
		i = 9;
		if (mocha_ram_want(at, 1) != mocha_ram_want(at, 0)) {
			place = at < 0xd9000 ? 1 : at < 0xe0000 ? 2 : 3;
			i = 11;
		} else if (at >= 0xd9000 && at < 0xdc000) {
			place = 4;
		} else if (at >> 12 == 0xd2 || at >> 13 == 0xd6000 >> 13 || at >> 15 == 0xe0000 >> 15) {
			place = 5;
		} else if (at >= 0xc0100 && at < 0xc0600 && !(at & 0xf0)) {
			place = 0;
			i = 0;
		} else if (at >> 9 == 0x30a00 >> 9) {
			place = 6;
			i = 0;
		} else if (at >> 9 == 0x80000 >> 9) {
			place = 7;
			i = 0;
		} else {
			place = 8;
		}
		if (i && dst[i] == MGP_BLOCK_SIZE) {
			dst[i] = at;
			dst[i + 1] = mocha_ram_look(at);
		}
		++dst[place];
		++all;
	}
	return all;
}

/*
 * Right after the wait for the last mark, whether it came or not, with nothing flushed in
 * between: are the targets copied, and what do the five marks hold. Looks at the RAM only.
 */
static noinline void mgp_live(u32 *v)
{
	u32 now[13];
	int i;

	(void)mgp_ram(now, 0xd4000, 1);
	for (i = 0; i < 3; ++i)
		v[MGP_LIVE + i] = now[1 + i];
	v[MGP_LIVE + 3] = now[11];
	v[MGP_LIVE + 4] = now[12];
	for (i = 0; i < 20; ++i)
		v[MGP_RESULT + i] = mocha_ram_look(mgp_mark_at[i >> 2] + 4 * (i & 3));
}

/*
 * The graphics unit without firmware, channel 5, its runlist, and "start": N1, P1..P3,
 * C1..C3, R1, R2, E1, E2, G1..G3 in the stock order. Four gates; it returns at the first
 * that is not passed. After G3 there is none: the GPU works on its own, and G3 is never
 * made twice.
 */
static noinline void mgp_channel(u32 *v)
{
	u32 seen[2];
	int i;

	v[MGP_PHASE] = 13;
	mgp_say("\nchannel: N1");
	mocha_gpu_poke(42);
	v[MGP_P] = mocha_gpu_word(47);		/* for the record: the stock code never reads it */
	mgp_say(" P1 P2");
	mocha_gpu_poke(43);
	v[MGP_P + 1] = mocha_gpu_word(0);
	udelay(20);
	mocha_gpu_poke(44);
	v[MGP_P + 2] = mocha_gpu_word(0);
	udelay(20);
	mgp_say(" P3");
	mocha_gpu_poke(45);
	v[MGP_P + 3] = mocha_gpu_word(48);
	mgp_say(" look");
	mgp_read(v + MGP_GR, 49, 55);
	mgp_read(v + MGP_GR + 6, 108, 110);
	for (i = 0; i < 8; ++i)
		if (mgp_error(v[MGP_GR + i]))
			break;
	if (mgp_flags(v + MGP_GR + 8) || i < 8 || v[MGP_P + 2] != 0xf831112c || v[MGP_P + 3] != 0x00010001 ||
	    (v[MGP_GR + 4] & 1) || v[MGP_GR + 5] >> 31 || (v[MGP_GR + 6] & 4) || (v[MGP_GR + 7] & 3) == 2) {
		puts("\nchannel: graphics unit or copy engine not as expected, no channel");
		return;
	}

	v[MGP_PHASE] = 14;
	mgp_say(" C1-C3");
	mocha_gpu_poke(46);
	v[MGP_CH] = mocha_gpu_word(53);
	mocha_gpu_poke(47);
	v[MGP_CH + 1] = mocha_gpu_word(54);
	mocha_gpu_poke(48);
	v[MGP_CH + 2] = mocha_gpu_word(53);
	mgp_say(" R1");
	mocha_gpu_poke(49);
	v[MGP_CH + 3] = mocha_gpu_word(55);
	mgp_say(" look");
	mgp_read(v + MGP_CH + 4, 56, 59);
	if (mgp_flags(v + MGP_CH + 7) || v[MGP_CH + 1] != 0x800f4080 || v[MGP_CH + 3] != 0x000f4090 ||
	    mgp_error(v[MGP_CH + 2]) || (v[MGP_CH + 2] & 0x000f0001) != 1 || v[MGP_CH + 4] || v[MGP_CH + 5] ||
	    mgp_error(v[MGP_CH + 6]) || (v[MGP_CH + 6] & 0xe000)) {
		puts("\nchannel: not bound as expected, runlist not submitted");
		return;
	}

	v[MGP_PHASE] = 15;
	mgp_say(" R2");
	mocha_gpu_poke(50);
	i = mgp_poll(v + MGP_RUN, 57, 1u << 20, 0, MGP_LOADS);
	mgp_say(" E1 E2");
	if (mgp_event(v + MGP_RUN + 2, i) || !i || (v[MGP_RUN + 3] & ~(1u << 30))) {
		puts("\nchannel: runlist not taken as expected, not started");
		return;
	}

	v[MGP_PHASE] = 16;
	mgp_say("\nstart: G1 G2");
	v[MGP_G] = mocha_window_get(146);
	v[MGP_G + 1] = mocha_window_get(147);
	if (v[MGP_G] || v[MGP_G + 1]) {
		puts("\nstart: place in the ring is not 0, not started");
		return;
	}
	mgp_say(" G3");
	v[MGP_PHASE] = 17;
	mgp_times(v + MGP_TIME);
	mocha_window_put(2);
	for (i = 0; i < MGP_WAIT; ++i) {
		if (mocha_ram_look(MGP_RESULT_AT) == MGP_PAYLOAD)
			break;
		udelay(20);
	}
	v[MGP_DONE] = i;
	if (i < MGP_WAIT) {
		v[MGP_PHASE] = 18;
		(void)mgp_poll(seen, 21, 1u << 31, 1, MGP_LOADS);
		v[MGP_DONE + 1] = seen[0];
	}
	mgp_live(v);
}

/*
 * The window test: the stock self-test on the first word of the USERD, then the ring, both
 * commands, where the marks go, and the ends of every page of the copies are read the way
 * the GPU will. It returns at the first thing that is not right, and nothing more goes
 * through the window after that.
 */
static noinline void mgp_window(u32 *v)
{
	int i;

	v[MGP_PHASE] = 11;
	mgp_say("\nwindow: B1 B2");
	v[MGP_TEST] = mocha_window_get(0);
	if (mgp_flagged(v) || v[MGP_TEST])
		return;
	++v[MGP_STEPS];
	v[MGP_PHASE] = 12;
	mocha_ram_put(0);
	v[MGP_TEST + 1] = mocha_window_get(0);
	if (mgp_flagged(v) || v[MGP_TEST + 1] != 0x33) {
		mocha_ram_put(1);		/* the GPU has written nothing: the CPU puts its own word back */
		return;
	}
	++v[MGP_STEPS];
	mgp_say(" B3 B4");
	mocha_window_put(0);
	v[MGP_TEST + 2] = mocha_window_get(0);
	v[MGP_TEST + 3] = mocha_ram_look(0x30000);	/* for the record: the stock code only warns here */
	if (mgp_flagged(v) || v[MGP_TEST + 2] != 0x55)
		return;
	++v[MGP_STEPS];
	mgp_say(" flush");
	if (!mgp_flush(v + MGP_TEST + 4))
		return;
	v[MGP_TEST + 6] = mocha_ram_look(0x30000);
	if (v[MGP_TEST + 6] != 0x55)
		return;
	++v[MGP_STEPS];
	mgp_say(" B5");
	mocha_window_put(1);
	v[MGP_TEST + 7] = mocha_window_get(0);
	if (mgp_flagged(v) || v[MGP_TEST + 7])
		return;
	++v[MGP_STEPS];
	mgp_say(" pages");
	for (i = 0; i < 145; ++i) {
		v[MGP_PAGE] = mocha_window_get(1 + i);
		if (mgp_flagged(v) || v[MGP_PAGE] != mocha_ram_want(mgp_page_at[i], 0))
			return;
		++v[MGP_STEPS];
	}
	if (!mgp_flags(v + MGP_READY))
		mgp_channel(v);
}

/*
 * M1..M9: the units between the GPU and the memory, the window, the flushes and the
 * invalidation, in the stock order. Three gates: the units are as expected and nothing
 * is flagged; bound and flushed; invalidated and still nothing flagged. The stock code
 * stops only when a flush does not end.
 */
static noinline void mgp_memory(u32 *v)
{
	int i;

	mgp_say("\nmem: M1 M2");
	mocha_gpu_poke(33);
	v[MGP_M1] = mocha_gpu_word(0);
	udelay(20);
	mocha_gpu_poke(34);
	v[MGP_M2] = mocha_gpu_word(0);
	udelay(20);
	mgp_say(" look");
	i = mgp_flags(v + MGP_OPEN);
	mgp_read(v + MGP_OPEN + 5, 38, 44);
	v[MGP_MC] = mocha_gpu_get(7);
	v[MGP_MC + 1] = mocha_gpu_get(8);
	v[MGP_MC + 2] = mocha_gpu_get(9);
	v[MGP_PHASE] = 8;
	if (i || v[MGP_M2] != 0xe031012c || mgp_error(v[MGP_OPEN + 5]) || mgp_error(v[MGP_OPEN + 6]) ||
	    (v[MGP_OPEN + 6] & (1u << 16))) {
		puts("\nmem: not as expected, window not bound");
		return;
	}

	mgp_say(" M3");
	mocha_gpu_poke(35);
	v[MGP_M3] = mocha_gpu_word(38);
	mgp_say(" M4");
	mocha_gpu_poke(36);
	v[MGP_M4] = mocha_gpu_word(43);
	mgp_say(" M5");
	i = mgp_flush(v + MGP_FB);
	if (i) {
		mgp_say(" M6");
		i = mgp_flush(v + MGP_FB + 2);
	}
	v[MGP_PHASE] = 9;
	if (!i || v[MGP_M4] != 0x800f4010) {
		puts("\nmem: not bound or not flushed, window not used");
		return;
	}

	mgp_say(" M7");
	mocha_gpu_poke(38);
	i = mgp_poll(v + MGP_INV, 45, 3, 0, 201);
	if (i) {
		mgp_say(" M8 M9");
		i = mgp_poll(v + MGP_INV + 2, 38, 0x00ff0000, 1, 201);
	}
	if (i) {
		mocha_gpu_poke(39);
		mocha_gpu_poke(40);
		i = mgp_poll(v + MGP_INV + 4, 38, 0x8000, 1, 201);
	}
	v[MGP_PHASE] = 10;
	if (mgp_flags(v + MGP_BOUND) || !i) {
		puts("\nmem: not invalidated, window not used");
		return;
	}
	mgp_window(v);
	if (v[MGP_PHASE] < 13)
		puts("\nwindow: not as expected, stopped");
}

/*
 * Two readings of the flags, 10 ms apart. After "start" also what the window shows of the
 * USERD, the state of the command unit, both engines, the channel and the copy engine, and
 * both clocks; E3 if the command's interrupt is there. Without the last mark: a flush and
 * another look, then more words that tell where it stopped. Loads only, nothing is tried
 * again.
 */
static noinline void mgp_look(u32 *v)
{
	int i, none = v[MGP_PHASE] == 17;

	mgp_say("\nlook: now");
	(void)mgp_flags(v + MGP_FLAGS);
	if (v[MGP_PHASE] >= 17) {
		v[MGP_FIRST] = mocha_window_get(147);
		v[MGP_FIRST + 1] = mocha_window_get(146);
		mgp_read(v + MGP_FIRST + 2, 60, 68);
		mgp_read(v + MGP_FIRST + 10, 108, 109);
		mgp_times(v + MGP_TIME + 4);
		if (v[MGP_FLAGS + 4] >> 31 && !mgp_error(v[MGP_FLAGS + 4])) {
			mgp_say(" E3");
			mocha_gpu_poke(53);
		}
	}
	mgp_say(" after 10 ms");
	udelay(10000);
	(void)mgp_flags(v + MGP_FLAGS + 5);
	if (v[MGP_PHASE] >= 17)
		mgp_times(v + MGP_TIME + 8);
	if (none) {
		mgp_say(" no result: flush");
		(void)mgp_flush(v + MGP_MORE);
		v[MGP_MORE + 2] = mocha_ram_look(MGP_RESULT_AT);
		v[MGP_MORE + 3] = mocha_window_get(95);
		mgp_say(" more");
		mgp_read(v + MGP_MORE + 4, 68, 83);
		mgp_read(v + MGP_MORE + 19, 110, 112);
	}
	if (none || ((v[MGP_FLAGS + 4] | v[MGP_FLAGS + 9]) & (1u << 28))) {
		v[MGP_FAULT] = mocha_gpu_word(83);
		for (i = 0; i < 5; ++i)
			if (!mgp_error(v[MGP_FAULT]) && (v[MGP_FAULT] >> mgp_fault_unit[i] & 1)) {
				mgp_read(v + MGP_FAULT + 1, 84 + 4 * i, 88 + 4 * i);
				break;
			}
	}
}

/*
 * Takes the channel back: both engines idle, K1..K4, then E1, E2 for the empty runlist.
 * The stock code gives up if an engine stays busy. Here a wait that does not end is only
 * recorded, and the next step follows.
 */
static noinline void mgp_unbind(u32 *v)
{
	int i;

	mgp_say(" idle");
	(void)mgp_poll(v + MGP_IDLE, 65, 1u << 31, 0, MGP_LOADS);
	(void)mgp_poll(v + MGP_IDLE + 2, 66, 1u << 31, 0, MGP_LOADS);
	mgp_say(" K1 K2");
	mocha_gpu_poke(54);
	v[MGP_K] = mocha_gpu_word(53);
	mocha_gpu_poke(55);
	(void)mgp_poll(v + MGP_K + 1, 59, 1u << 20, 0, MGP_LOADS);
	mgp_say(" K3 K4");
	mocha_gpu_poke(56);
	i = mgp_poll(v + MGP_K + 3, 57, 1u << 20, 0, MGP_LOADS);
	mocha_gpu_poke(57);
	v[MGP_K + 5] = mocha_gpu_word(54);
	(void)mgp_event(v + MGP_K + 6, i);
}

/*
 * The stock wait for the graphics unit: it is on, no context switch is under way and it is
 * not busy. Then Q1..Q9. If the wait does not end, or a register does not answer, Q1..Q9
 * are left out, as in the stock code.
 */
static noinline void mgp_quiet(u32 *v)
{
	u32 now[4];
	int i, k;

	mgp_say(" graphics");
	v[MGP_Q] = 0;
	for (i = 0; i < MGP_LOADS; ++i) {
		mgp_read(now, 104, 108);
		for (k = 0; k < 4; ++k)
			if (mgp_error(now[k]))
				break;
		if (k < 4 || ((now[1] & (1u << 12)) && !(now[2] & 0x8000) && !(now[3] & 1)))
			break;
		udelay(20);
	}
	v[MGP_QUIET] = i;
	v[MGP_QUIET + 1] = now[2];
	v[MGP_QUIET + 2] = now[3];
	if (i == MGP_LOADS || k < 4)
		return;
	mgp_say(" Q1-Q9");
	for (; v[MGP_Q] < 9; ++v[MGP_Q])
		mocha_gpu_poke(58 + v[MGP_Q]);
}

/*
 * The GK20A part, between the BOOT_0 load and the restore: what ../gpu-first-command ran
 * on 2026-12-24, with the job for the copy engine in front of the command. Whatever was
 * written is taken back in the same order as there, however far it came.
 * It returns with the PLL disabled whenever it enabled it.
 */
static noinline void mgp_gpu(u32 *v)
{
	u32 cfg = 0, pll_at;
	int i;

	mgp_say("\nring: before");
	mgp_read(v + MGP_PRE, 0, 2);
	mgp_read(v + MGP_PRE + 2, 5, 8);
	v[MGP_PHASE] = 1;
	if (v[MGP_PRE] != 0xc0010020 || v[MGP_PRE + 1] != 0x8110003c || v[MGP_PRE + 2] != 0) {
		puts("\nring: state differs, GPU not written");
		return;
	}

	mgp_say(" W1");
	mocha_gpu_poke(0);
	v[MGP_WR] = mocha_gpu_word(1);
	mgp_say(" W2");
	mocha_gpu_poke(1);
	v[MGP_WR + 1] = mocha_gpu_word(0);
	udelay(20);
	mocha_gpu_poke(2);
	v[MGP_WR + 2] = mocha_gpu_word(0);
	udelay(20);
	mgp_say(" W3");
	mocha_gpu_poke(3);
	v[MGP_WR + 3] = mocha_gpu_word(9);
	mgp_say(" W4");
	mocha_gpu_poke(4);
	v[MGP_WR + 4] = mocha_gpu_word(10);

	mgp_say("\npll: before");
	v[MGP_SET] = mocha_gpu_get(6);
	v[MGP_SET + 1] = mocha_gpu_word(8);
	mgp_read(v + MGP_SET + 2, 1, 8);
	v[MGP_PHASE] = 2;
	if (v[MGP_SET] >> 26 != 0x20 || v[MGP_SET + 1] != 1 || v[MGP_SET + 2] != 0x81100000 ||
	    v[MGP_SET + 3] != 0 || v[MGP_SET + 4] != 0 || v[MGP_SET + 5] != 0x00014201 || v[MGP_SET + 6] != 0) {
		puts("\npll: state differs, PLL not written");
		return;
	}

	mgp_say(" C1-C3");
	mocha_gpu_poke(0);
	v[MGP_C] = mocha_gpu_word(1);
	mocha_gpu_poke(5);
	v[MGP_C + 1] = mocha_gpu_word(1);
	udelay(2);
	mocha_gpu_poke(6);
	v[MGP_C + 2] = mocha_gpu_word(2);
	mgp_say(" C4 C5");
	mocha_gpu_poke(8);
	v[MGP_C + 3] = mocha_gpu_word(3);
	mocha_gpu_poke(10);
	v[MGP_C + 4] = mocha_gpu_word(4);
	mgp_say(" C6");
	pll_at = timer_get_us();
	mocha_gpu_poke(9);
	v[MGP_C + 5] = mocha_gpu_word(3);
	for (i = 0; i < 151; ++i) {		/* stock: 300 us in steps of 2, plus one */
		cfg = mocha_gpu_word(3);
		if ((cfg & 0xfff20001) == 0x00020001)	/* locked and enabled; an error word badfxxxx is neither */
			break;
		udelay(2);
	}
	v[MGP_C + 6] = i;
	v[MGP_C + 7] = cfg;
	v[MGP_PHASE] = 3;
	if (i == 151 || v[MGP_C + 4] != 0x00015401) {
		puts("\npll: not used, clock left on bypass");
		goto off;
	}

	mgp_say(" C7");
	mocha_gpu_poke(7);
	v[MGP_PHASE] = 4;
	if (!mgp_vco(v + MGP_C + 8, 1)) {
		puts("\npll: sel_vco does not read 1, FIFO not written");
		goto off;
	}
	mgp_say(" C8");
	udelay(2);
	mocha_gpu_poke(0);
	v[MGP_C + 10] = mocha_gpu_word(1);
	mgp_say(" count");
	mocha_gpu_poke(11);
	mocha_gpu_poke(12);
	v[MGP_CNT] = mocha_gpu_word(11);
	udelay(2000);
	v[MGP_CNT + 1] = mocha_gpu_word(12);
	udelay(100);
	v[MGP_CNT + 2] = mocha_gpu_word(12);

	mgp_say("\nfifo: before");
	mgp_read(v + MGP_GATE, 0, 8);
	mgp_read(v + MGP_GATE + 8, 13, 18);
	v[MGP_PHASE] = 5;
	if (v[MGP_CNT + 1] != v[MGP_CNT + 2] || v[MGP_CNT + 2] < 2079 || v[MGP_CNT + 2] > 2121 ||
	    v[MGP_GATE] != 0xc0010020 || v[MGP_GATE + 1] != 0x81100000 || v[MGP_GATE + 2] != 1 ||
	    v[MGP_GATE + 3] != 0x00020001 || v[MGP_GATE + 5] != 0 ||
	    v[MGP_GATE + 10] != 0 || v[MGP_GATE + 11] != 0 || v[MGP_GATE + 12] != 0) {
		puts("\nfifo: state differs, FIFO not written");
		goto off;
	}

	mgp_say(" T1");
	mocha_gpu_poke(13);
	v[MGP_T1] = mocha_gpu_word(14);
	mgp_say(" F1 F2");
	mocha_gpu_poke(14);
	v[MGP_T1 + 1] = mocha_gpu_word(0);
	udelay(20);
	mocha_gpu_poke(15);
	v[MGP_T1 + 2] = mocha_gpu_word(0);
	udelay(20);
	v[MGP_STORES] = 3;

	mgp_say(" look");
	mgp_read(v + MGP_LOOK, 0, 1);
	mgp_read(v + MGP_LOOK + 1, 5, 8);
	mgp_read(v + MGP_LOOK + 4, 22, 24);
	v[MGP_PHASE] = 6;
	if (v[MGP_LOOK] != 0xc0210120 || v[MGP_LOOK + 1] != 0 || v[MGP_LOOK + 4] != 0 ||
	    mgp_error(v[MGP_LOOK + 5]) || !(v[MGP_LOOK + 5] & 1)) {
		puts("\nfifo: not as expected, F3-F16 not written");
		goto off;
	}

	v[MGP_PHASE] = 7;
	v[MGP_FSUM] = 0;
	mgp_say(" F3-F6");
	i = mgp_stores(v, 0, 4);
	if (i) {
		mgp_say(" F7-F11");
		i = mgp_stores(v, 4, 9);
	}
	if (i) {
		mgp_say(" F12-F16");
		i = mgp_stores(v, 9, 14);
	}
	if (i)
		mgp_memory(v);
	else
		puts("\nfifo: error word, stores stopped");

	mgp_look(v);

	puts("\noff:");
	if (v[MGP_PHASE] >= 14)			/* C1 was written */
		mgp_unbind(v);
	if (v[MGP_PHASE] >= 13)			/* P1 was written */
		mgp_quiet(v);
	if (v[MGP_PHASE] >= 9) {		/* otherwise the L2 may not answer */
		mgp_say(" L1");
		mocha_gpu_poke(41);
		(void)mgp_poll(v + MGP_L1, 46, 1, 0, 101);
	}
	mgp_say(" S1-S3");
	mocha_gpu_poke(30);
	mocha_gpu_poke(31);
	v[MGP_S2] = mocha_gpu_word(26);
	mocha_gpu_poke(32);
	v[MGP_S2 + 1] = mocha_gpu_word(27);
	for (i = 0; i < 3; ++i)
		v[MGP_MC2 + i] = mocha_gpu_get(7 + i);

off:
	mgp_say("\npll: off");
	mocha_gpu_poke(6);
	(void)mgp_vco(v + MGP_OFF, 0);
	mocha_gpu_poke(8);
	v[MGP_OFF + 2] = mocha_gpu_word(3);
	v[MGP_PLL_US] = timer_get_us() - pll_at;
}

/* Prints v[from..to-1], ten to a line after its name, and carries the checksum on. */
static noinline u32 mgp_print(const char *name, const u32 *v, int from, int to, u32 sum)
{
	int i, left = 0;

	for (i = from; i < to; ++i) {
		if (!left) {
			puts(name);
			left = 10;
		}
		printf(" %08x", v[i]);
		sum = (sum << 1 | sum >> 31) ^ v[i];
		if (!--left || i == to - 1)
			puts("\n");
	}
	return sum;
}

/*
 * Called on the BSP in place of starting Windows; it does not return.
 * Every step is announced and flushed to the screen before it runs, so a stop
 * leaves the last step visible.
 * Nothing is written unless the start state is the one read on 2026-12-13, and
 * nothing is switched on unless the block of RAM holds what was filled in.
 * After any register write the stock power-down order runs and the three words that
 * differed from a stock power-down are put back, whatever happened between; then the
 * block is compared once more.
 * Between the BOOT_0 load and the restore, and only if BOOT_0 selects GK20A,
 * mgp_gpu() runs.
 */
static noinline void mocha_gpu_copy_probe(void)
{
	u32 v[MGP_VALUES], sum = 0, rail_at = 0;
	struct udevice *pmic = NULL;
	int i, r;

	for (i = 0; i < MGP_VALUES; ++i)
		v[i] = MGP_NOT_READ;
	v[MGP_STAGE] = 0;
	v[MGP_RESTORED] = 0;
	v[MGP_STORES] = 0;
	v[MGP_STEPS] = 0;
	v[MGP_PHASE] = 0;
	mgp_say("\nMocha R7 | GK20A copy engine probe | WRITES power state, GPU and 1 MB of RAM\nreading start state\n");
	for (i = 0; i < 6; ++i)
		v[MGP_S + i] = mocha_gpu_get(i);
	v[MGP_S + 6] = i2c_get_chip_for_busnum(0, 0x58, 1, &pmic);
	if (!v[MGP_S + 6]) {
		v[MGP_S + 7] = dm_i2c_reg_read(pmic, 0x44);
		v[MGP_S + 8] = dm_i2c_reg_read(pmic, 0x28);
		v[MGP_S + 9] = dm_i2c_reg_read(pmic, 0x2b);
	}
	puts("begin schema=gpu-copy-engine/1\n");
	printf("s gpu_rg=%08x enb_x=%08x rst_x=%08x pllp_outc=%08x ctrl1=%08x\n", v[0], v[1], v[2], v[3], v[4]);
	printf("s stat1=%08x chip=%08x r44=%08x r28=%08x r2b=%08x", v[5], v[6], v[7], v[8], v[9]);

	if (v[0] != 1 || !(v[1] & (1u << 24)) || (v[2] & (1u << 24)) || v[3] != 0x00030000 || (v[4] & 4) ||
	    v[6] || v[7] > 0xff || (v[7] & 0x20) || v[8] != 0x00 || v[9] != 0x42) {
		puts("\nstart state differs: nothing written");
		goto show;
	}

	/*
	 * The block, with nothing switched on yet. The CPU must not cache it: the GPU does not
	 * look into the caches. What they hold of it goes out before and after the change.
	 */
	mgp_say("\nram: f4000000-f40fffff fill, check");
	flush_dcache_range(MGP_BLOCK, MGP_BLOCK + MGP_BLOCK_SIZE);
	mmu_set_region_dcache_behaviour(MGP_BLOCK, MGP_BLOCK_SIZE, DCACHE_OFF);
	flush_dcache_range(MGP_BLOCK, MGP_BLOCK + MGP_BLOCK_SIZE);
	mocha_ram_fill();
	v[MGP_RAM] = mgp_ram(v + MGP_RAM + 1, 0, 0);
	if (v[MGP_RAM]) {
		puts("\nram: does not hold, nothing switched on");
		goto show;
	}

	/* 1: the memory controller holds the GPU client */
	mgp_say("\npower: 1 hold");
	mocha_gpu_put(0);
	v[MGP_T_STAT] = mgp_stat_held();
	if (v[MGP_T_STAT] == MGP_UNSTABLE || !(mocha_gpu_get(4) & 4))
		goto restore;
	v[MGP_STAGE] = 1;

	/* 2: GPU reset asserted */
	mgp_say(" 2 reset");
	mocha_gpu_put(2);
	v[MGP_T_RST] = mocha_gpu_get(2);
	if (!(v[MGP_T_RST] & (1u << 24)))
		goto restore;
	v[MGP_STAGE] = 2;

	/* 3: pwr clock = PLLP / 2 */
	mgp_say(" 3 pwrclk");
	mocha_gpu_put(6);
	v[MGP_T_PLLP] = mocha_gpu_get(3);
	if (v[MGP_T_PLLP] != 0x02030000)
		goto restore;
	v[MGP_STAGE] = 3;

	/* 4: GPU rail on, PMIC 0x28 = 01 */
	mgp_say(" 4 rail");
	rail_at = timer_get_us();
	r = mgp_rail(pmic, 1);
	mdelay(5);
	v[MGP_T_R28] = dm_i2c_reg_read(pmic, 0x28);
	v[MGP_T_R2B] = dm_i2c_reg_read(pmic, 0x2b);
	if (r || v[MGP_T_R28] > 0xff || (v[MGP_T_R28] & 0x03) != 0x01 || !(v[MGP_T_R28] & 0x30) ||
	    v[MGP_T_R2B] != 0x42)
		goto restore;
	v[MGP_STAGE] = 4;

	/* 5: clamp removed */
	mgp_say(" 5 clamp");
	udelay(10);
	mocha_gpu_put(5);
	v[MGP_T_CLAMP] = mocha_gpu_get(0);
	if (v[MGP_T_CLAMP] != 0)
		goto restore;
	v[MGP_STAGE] = 5;

	/* 6: GPU reset released */
	mgp_say(" 6 release");
	udelay(10);
	mocha_gpu_put(3);
	v[MGP_T_RST2] = mocha_gpu_get(2);
	if (v[MGP_T_RST2] & (1u << 24))
		goto restore;
	v[MGP_STAGE] = 6;

	/* 7: the memory controller lets the GPU client go */
	mgp_say(" 7 let go");
	udelay(10);
	mocha_gpu_put(1);
	v[MGP_T_CTRL] = mocha_gpu_get(4);
	if (v[MGP_T_CTRL] & 4)
		goto restore;
	v[MGP_STAGE] = 7;

	/* 8: the first GK20A load */
	mgp_say(" 8 BOOT_0");
	udelay(10);
	v[MGP_BOOT0] = mocha_gpu_boot0();
	v[MGP_STAGE] = 8;
	if ((v[MGP_BOOT0] >> 20 & 0x1ff) != 0x0ea)
		goto restore;

	mgp_gpu(v);

restore:
	mgp_say("\nrestoring");
	mocha_gpu_put(0);
	for (i = 0; i < 50; ++i) {		/* stock waits without end; here 5000 tries, 10 us apart */
		v[MGP_HELD] = mgp_stat_held();
		if (v[MGP_HELD] != MGP_UNSTABLE)
			break;
	}
	v[MGP_HELD + 1] = i;
	udelay(10);
	mocha_gpu_put(4);
	udelay(10);
	mocha_gpu_put(2);
	udelay(10);
	(void)mgp_rail(pmic, 0);
	if (v[MGP_STAGE] >= 3)
		v[MGP_RAIL_US] = timer_get_us() - rail_at;
	mdelay(5);
	mocha_gpu_put(7);
	mocha_gpu_put(3);
	mocha_gpu_put(1);

	mgp_say("\nram: check");
	(void)mgp_ram(v + MGP_RAM + 1, 0, v[MGP_PHASE] >= 17);	/* after "start" the targets must be copied */
	for (i = 0; i < 9; ++i)
		v[MGP_LAST + i] = mocha_ram_look(mgp_last_at[i]);

show:
	mgp_say("\nreading end state\n");
	for (i = 0; i < 6; ++i)
		v[MGP_E + i] = mocha_gpu_get(i);
	if (!v[MGP_S + 6]) {
		v[MGP_E + 6] = dm_i2c_reg_read(pmic, 0x44);
		v[MGP_E + 7] = dm_i2c_reg_read(pmic, 0x28);
		v[MGP_E + 8] = dm_i2c_reg_read(pmic, 0x2b);
	}
	r = 1;
	for (i = 0; i < 6; ++i)
		if (v[MGP_E + i] != v[MGP_S + i])
			r = 0;
	for (i = 6; i < 9; ++i)
		if (v[MGP_E + i] != v[MGP_S + 1 + i])
			r = 0;
	v[MGP_RESTORED] = r;
	for (i = 0; i < MGP_A; ++i)
		sum = (sum << 1 | sum >> 31) ^ v[i];
	printf("e gpu_rg=%08x enb_x=%08x rst_x=%08x pllp_outc=%08x ctrl1=%08x\n", v[20], v[21], v[22], v[23], v[24]);
	printf("e stat1=%08x r44=%08x r28=%08x r2b=%08x\n", v[25], v[26], v[27], v[28]);
	printf("t stat1=%08x rst_x=%08x pllp_outc=%08x r28=%08x r2b=%08x\n", v[11], v[12], v[13], v[14], v[15]);
	printf("t gpu_rg=%08x rst_x=%08x ctrl1=%08x\n", v[16], v[17], v[18]);
	printf("boot0=%08x stage=%08x restored=%08x\n", v[MGP_BOOT0], v[MGP_STAGE], v[MGP_RESTORED]);
	if (v[MGP_PHASE] >= 11)
		sum = mgp_print("b", v, MGP_B, MGP_CC, sum);
	else if (v[MGP_PHASE] >= 8)
		sum = mgp_print("m", v, MGP_M, MGP_TEST, sum);
	else if (v[MGP_PHASE])
		sum = mgp_print("a", v, MGP_A, MGP_M, sum);
	sum = mgp_print("c", v, MGP_CC, MGP_VALUES, sum);
	printf("end sum=%08x\n", sum);
	mgp_say("Mocha R7 | not continuing | hold POWER to switch off\n");
	for (;;)
		udelay(1000000);
}

#endif

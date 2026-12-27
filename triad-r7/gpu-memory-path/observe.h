/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef MOCHA_GPU_MEMORY_OBSERVE_H
#define MOCHA_GPU_MEMORY_OBSERVE_H

#include <cpu_func.h>
#include <i2c.h>
#include <linux/delay.h>
#include <stdio.h>
#include <time.h>
#include <video.h>
#include <asm/system.h>

#define MGP_VALUES	190
#define MGP_NOT_READ	0xeeee0000u
#define MGP_UNSTABLE	0xeeee0001u
#define MGP_VCO_LOADS	25000		/* every 2 us: 50 ms */
#define MGP_BLOCK	0xf4000000u	/* the 1 MB of RAM this probe uses */
#define MGP_BLOCK_SIZE	0x100000u

/* gpu-memory.c: fixed register loads, the fixed set of stores, four words of the GPU's window, one block of RAM. */
extern u32 mocha_gpu_get(unsigned int which);
extern void mocha_gpu_put(unsigned int op);
extern u32 mocha_gpu_boot0(void);
extern u32 mocha_gpu_word(unsigned int n);
extern void mocha_gpu_poke(unsigned int op);
extern u32 mocha_window_get(unsigned int n);
extern void mocha_window_put(unsigned int op);
extern u32 mocha_ram_want(u32 at);
extern void mocha_ram_fill(void);
extern u32 mocha_ram_differs(u32 at);
extern u32 mocha_ram_look(u32 at);
extern void mocha_ram_put(unsigned int op);

/* v[] slots; every one is printed and enters the checksum. */
enum {
	MGP_S = 0,	/* start: 6 registers, chip, r44, r28, r2b */
	MGP_STAGE = 10,	/* power steps completed, 0..8 */
	MGP_T_STAT, MGP_T_RST, MGP_T_PLLP, MGP_T_R28, MGP_T_R2B, MGP_T_CLAMP, MGP_T_RST2, MGP_T_CTRL,
	MGP_BOOT0 = 19,
	MGP_E = 20,	/* end: 6 registers, r44, r28, r2b */
	MGP_RESTORED = 29,
	MGP_W = 30,	/* first of the 160 slots printed in the w lines */
	MGP_PRE = 30,	/* before the ring reset: words 0, 1, 5..7 */
	MGP_WR = 35,	/* ring read-backs: gpc2clk_out, mc_enable off, mc_enable on, command, decode_config */
	MGP_SET = 40,	/* before the PLL stores: OSC_CTRL, start_results, words 1..7 */
	MGP_C = 49,	/* read-backs of C1..C6, loads without lock, last cfg, C7: loads without 1, last sel_vco; C8 */
	MGP_CNT = 60,	/* counter: cfg read-back, count, count again */
	MGP_GATE = 63,	/* before the FIFO stores: words 0..7, 13..17 */
	MGP_T1 = 76,	/* read-backs of T1, F1, F2 */
	MGP_LOOK = 79,	/* first look: words 0, 5..7, 22, 23 */
	MGP_F = 85,	/* F3..F16: the last word loaded, a checksum of all that were loaded */
	MGP_M = 87,	/* read-backs of M1, M2 */
	MGP_OPEN = 89,	/* the four units are on: words 17..21, 38..43 */
	MGP_MC = 100,	/* error record of the memory controller before M3: 3 registers */
	MGP_BIND = 103,	/* read-backs of M3, M4 */
	MGP_FB = 105,	/* M5, M6: loads before it was done, last word */
	MGP_INV = 109,	/* M7, room for M8 and M9, M9: the same */
	MGP_BOUND = 115,	/* words 17..21 after M9 */
	MGP_R = 120,	/* the four words through the window */
	MGP_B = 124,	/* B1, B2, B4, the CPU at once, flush (2), the CPU after it, B5 read back */
	MGP_X = 132,	/* the complements: four through the window, flush (2), four from the CPU */
	MGP_O = 142,	/* the words of before, the same way */
	MGP_SEEN = 152,	/* fifo_intr_0 after the last use of the window */
	MGP_FLAGS = 153,	/* words 17..21, and again after 10 ms */
	MGP_FAULT = 163,	/* words 47..51, only after an MMU fault */
	MGP_L1 = 168,	/* L1: loads before it was done, last word */
	MGP_S2 = 170,	/* read-backs of S2, S3 */
	MGP_MC2 = 172,	/* error record of the memory controller after S3 */
	MGP_OFF = 175,	/* PLL off: loads of sel_vco without 0, last sel_vco, cfg */
	MGP_HELD = 178,	/* before the clamp: client status, rounds in which it did not hold */
	MGP_RAM = 180,	/* words that differ before power-on; then mgp_ram(): before power-on or after power-off */
	MGP_RAIL_US = 185,	/* rail on to rail off */
	MGP_PLL_US = 186,	/* PLL enabled to PLL disabled */
	MGP_STORES = 187,	/* how many of T1, F1..F16 were made */
	MGP_STEPS = 188,	/* how many steps of the window test went well, 0..19 */
	/*
	 * 0 none, 1 first gate refused, 2 second gate refused, 3 PLL on but not used, 4 sel_vco never read 1,
	 * 5 third gate refused, 6 first look refused, 7 a FIFO register read as an error, 8 the four units are not as
	 * expected, 9 not bound or not flushed, 10 not invalidated, 11 a word differed before anything was changed,
	 * 12 the window test stopped later, 13 all done
	 */
	MGP_PHASE = 189,
};

/* The words of the block behind the four words of the window. */
static const u32 mgp_test_at[4] = { 0x30000, 0x30004, 0x30080, 0x30ffc };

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

/* Loads only: GK20A words from..to-1 of the gpu-memory.c table into dst[]. */
static noinline void mgp_read(u32 *dst, int from, int to)
{
	int i;

	for (i = from; i < to; ++i)
		dst[i - from] = mocha_gpu_word(i);
}

/* Loads sel_vco every 2 us until it reads want; dst[0] = loads that did not, dst[1] = the last word. */
static noinline int mgp_vco(u32 *dst, u32 want)
{
	u32 now = 0;
	int i;

	for (i = 0; i < MGP_VCO_LOADS; ++i) {
		now = mocha_gpu_word(2);
		if (now == want)
			break;
		udelay(2);
	}
	dst[0] = i;
	dst[1] = now;
	return i < MGP_VCO_LOADS;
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
			v[MGP_F + 1] = (v[MGP_F + 1] << 1 | v[MGP_F + 1] >> 31) ^ v[MGP_F];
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
 * or not all 0 (set = 1), but at most as often as the stock code does. An error word
 * or ones never end it. dst[0] = loads that did not end it, dst[1] = the last word.
 */
static noinline int mgp_poll(u32 *dst, int n, u32 mask, int set, int loads)
{
	u32 now = 0;
	int i;

	for (i = 0; i < loads; ++i) {
		now = mocha_gpu_word(n);
		if (now >> 20 != 0xbad && now != 0xffffffff && !(now & mask) == !set)
			break;
		udelay(20);
	}
	dst[0] = i;
	dst[1] = now;
	return i < loads;
}

/* gk20a_mm_fb_flush(): what the GPU has written arrives in the memory. */
static noinline int mgp_flush(u32 *dst)
{
	mocha_gpu_poke(37);
	return mgp_poll(dst, 44, 3, 0, 101);
}

/* Whether the FIFO unit reports anything after a use of the window; an MMU fault is bit 28. */
static noinline int mgp_flagged(u32 *v)
{
	v[MGP_SEEN] = mocha_gpu_word(21);
	return v[MGP_SEEN] != 0;
}

/* All four words: stored through the window and read back there, then flushed and read by the CPU. */
static noinline int mgp_four(u32 *v, u32 *dst, int op, u32 flip)
{
	int i;

	for (i = 0; i < 4; ++i) {
		mocha_window_put(op + i);
		dst[i] = mocha_window_get(i);
		if (mgp_flagged(v) || dst[i] != (mocha_ram_want(mgp_test_at[i]) ^ flip))
			return 0;
		++v[MGP_STEPS];
	}
	if (!mgp_flush(dst + 4))
		return 0;
	for (i = 0; i < 4; ++i) {
		dst[6 + i] = mocha_ram_look(mgp_test_at[i]);
		if (dst[6 + i] != (mocha_ram_want(mgp_test_at[i]) ^ flip))
			return 0;
	}
	++v[MGP_STEPS];
	return 1;
}

/*
 * The window test: the four words are read, then the stock self-test runs on the first
 * one, then all four are changed and put back. It returns at the first thing that is
 * not right, and nothing more goes through the window after that. Nothing is changed
 * before all four words and B1 were right.
 */
static noinline void mgp_window(u32 *v)
{
	int i;

	v[MGP_PHASE] = 11;
	mgp_say("\nwindow: read 1");
	for (i = 0; i < 4; ++i) {
		if (i == 1)
			mgp_say(" 2-4");
		v[MGP_R + i] = mocha_window_get(i);
		if (mgp_flagged(v) || v[MGP_R + i] != mocha_ram_want(mgp_test_at[i]))
			return;
		++v[MGP_STEPS];
	}
	mgp_say("\nwindow: B1 B2");
	v[MGP_B] = mocha_window_get(0);
	if (mgp_flagged(v) || v[MGP_B] != mocha_ram_want(mgp_test_at[0]))
		return;
	++v[MGP_STEPS];
	v[MGP_PHASE] = 12;
	mocha_ram_put(0);
	v[MGP_B + 1] = mocha_window_get(0);
	if (mgp_flagged(v) || v[MGP_B + 1] != 0x33) {
		mocha_ram_put(1);		/* the GPU has written nothing: the CPU puts its own word back */
		return;
	}
	++v[MGP_STEPS];
	mgp_say(" B3 B4");
	mocha_window_put(0);
	v[MGP_B + 2] = mocha_window_get(0);
	v[MGP_B + 3] = mocha_ram_look(mgp_test_at[0]);	/* for the record: the stock code only warns here */
	if (mgp_flagged(v) || v[MGP_B + 2] != 0x55)
		return;
	++v[MGP_STEPS];
	mgp_say(" flush");
	if (!mgp_flush(v + MGP_B + 4))
		return;
	v[MGP_B + 6] = mocha_ram_look(mgp_test_at[0]);
	if (v[MGP_B + 6] != 0x55)
		return;
	++v[MGP_STEPS];
	mgp_say(" B5");
	mocha_window_put(1);
	v[MGP_B + 7] = mocha_window_get(0);
	if (mgp_flagged(v) || v[MGP_B + 7] != mocha_ram_want(mgp_test_at[0]))
		return;
	++v[MGP_STEPS];
	mgp_say("\nwindow: four words changed");
	if (!mgp_four(v, v + MGP_X, 5, 0xffffffff))
		return;
	mgp_say(", put back");
	if (!mgp_four(v, v + MGP_O, 1, 0))
		return;
	v[MGP_PHASE] = 13;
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
	v[MGP_M] = mocha_gpu_word(0);
	udelay(20);
	mocha_gpu_poke(34);
	v[MGP_M + 1] = mocha_gpu_word(0);
	udelay(20);
	mgp_say(" look");
	mgp_read(v + MGP_OPEN, 17, 22);
	mgp_read(v + MGP_OPEN + 5, 38, 44);
	for (i = 0; i < 3; ++i)
		v[MGP_MC + i] = mocha_gpu_get(7 + i);
	v[MGP_PHASE] = 8;
	if (v[MGP_M + 1] != 0xe031012c || v[MGP_OPEN] || v[MGP_OPEN + 1] || v[MGP_OPEN + 2] || v[MGP_OPEN + 3] ||
	    v[MGP_OPEN + 4] || v[MGP_OPEN + 5] >> 20 == 0xbad || v[MGP_OPEN + 5] == 0xffffffff ||
	    v[MGP_OPEN + 6] >> 20 == 0xbad || (v[MGP_OPEN + 6] & (1u << 16))) {
		puts("\nmem: not as expected, window not bound");
		return;
	}

	mgp_say(" M3");
	mocha_gpu_poke(35);
	v[MGP_BIND] = mocha_gpu_word(38);
	mgp_say(" M4");
	mocha_gpu_poke(36);
	v[MGP_BIND + 1] = mocha_gpu_word(43);
	mgp_say(" M5");
	i = mgp_flush(v + MGP_FB);
	if (i) {
		mgp_say(" M6");
		i = mgp_flush(v + MGP_FB + 2);
	}
	v[MGP_PHASE] = 9;
	if (!i || v[MGP_BIND + 1] != 0x800f4010) {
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
	mgp_read(v + MGP_BOUND, 17, 22);
	v[MGP_PHASE] = 10;
	if (!i || v[MGP_BOUND] || v[MGP_BOUND + 1] || v[MGP_BOUND + 2] || v[MGP_BOUND + 3] || v[MGP_BOUND + 4]) {
		puts("\nmem: not invalidated, window not used");
		return;
	}
	mgp_window(v);
	if (v[MGP_PHASE] != 13)
		puts("\nwindow: not as expected, stopped");
}

/*
 * The GK20A part, between the BOOT_0 load and the restore. Up to F16 it is mgp_fifo()
 * of ../gpu-fifo-enable, which ran on 2026-12-23. Then the way to the memory, two
 * readings of the flags, the stock shutdown of the L2 and of PFIFO, and the stock way
 * to switch the PLL off. No runlist is submitted and no work exists.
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
	    v[MGP_LOOK + 5] >> 20 == 0xbad || v[MGP_LOOK + 5] == 0xffffffff || !(v[MGP_LOOK + 5] & 1)) {
		puts("\nfifo: not as expected, F3-F16 not written");
		goto off;
	}

	v[MGP_PHASE] = 7;
	v[MGP_F + 1] = 0;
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

	mgp_say("\nflags, and again after 10 ms");
	mgp_read(v + MGP_FLAGS, 17, 22);
	udelay(10000);
	mgp_read(v + MGP_FLAGS + 5, 17, 22);
	if ((v[MGP_FLAGS + 4] | v[MGP_FLAGS + 9]) & (1u << 28))
		mgp_read(v + MGP_FAULT, 47, 52);

	puts("\noff:");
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

/*
 * Compares the whole block with what was filled in: dst[0] = words that differ,
 * dst[1] = those that are none of the four test words, dst[2] = offset of the first
 * (the size of the block if there is none), dst[3] = what the first holds.
 */
static noinline void mgp_ram(u32 *dst)
{
	u32 at = mocha_ram_differs(0);

	dst[0] = 0;
	dst[1] = 0;
	dst[2] = at;
	dst[3] = at < MGP_BLOCK_SIZE ? mocha_ram_look(at) : 0;
	for (; at < MGP_BLOCK_SIZE; at = mocha_ram_differs(at + 4)) {
		++dst[0];
		if (at != mgp_test_at[0] && at != mgp_test_at[1] && at != mgp_test_at[2] && at != mgp_test_at[3])
			++dst[1];
	}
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
static noinline void mocha_gpu_memory_probe(void)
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
	mgp_say("\nMocha R7 | GK20A memory probe | WRITES power state, GPU and 1 MB of RAM\nreading start state\n");
	for (i = 0; i < 6; ++i)
		v[MGP_S + i] = mocha_gpu_get(i);
	v[MGP_S + 6] = i2c_get_chip_for_busnum(0, 0x58, 1, &pmic);
	if (!v[MGP_S + 6]) {
		v[MGP_S + 7] = dm_i2c_reg_read(pmic, 0x44);
		v[MGP_S + 8] = dm_i2c_reg_read(pmic, 0x28);
		v[MGP_S + 9] = dm_i2c_reg_read(pmic, 0x2b);
	}
	puts("begin schema=gpu-memory/1\n");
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
	mgp_ram(v + MGP_RAM + 1);
	v[MGP_RAM] = v[MGP_RAM + 1];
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
	mgp_ram(v + MGP_RAM + 1);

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
	for (i = 0; i < MGP_VALUES; ++i)
		sum = (sum << 1 | sum >> 31) ^ v[i];
	printf("e gpu_rg=%08x enb_x=%08x rst_x=%08x pllp_outc=%08x ctrl1=%08x\n", v[20], v[21], v[22], v[23], v[24]);
	printf("e stat1=%08x r44=%08x r28=%08x r2b=%08x\n", v[25], v[26], v[27], v[28]);
	printf("t stat1=%08x rst_x=%08x pllp_outc=%08x r28=%08x r2b=%08x\n", v[11], v[12], v[13], v[14], v[15]);
	printf("t gpu_rg=%08x rst_x=%08x ctrl1=%08x\n", v[16], v[17], v[18]);
	printf("boot0=%08x stage=%08x restored=%08x\n", v[MGP_BOOT0], v[MGP_STAGE], v[MGP_RESTORED]);
	for (i = MGP_W; i < MGP_VALUES; i += 8)
		printf("w %08x %08x %08x %08x %08x %08x %08x %08x\n",
		       v[i], v[i + 1], v[i + 2], v[i + 3], v[i + 4], v[i + 5], v[i + 6], v[i + 7]);
	printf("end sum=%08x\n", sum);
	mgp_say("Mocha R7 | not continuing | hold POWER to switch off\n");
	for (;;)
		udelay(1000000);
}

#endif

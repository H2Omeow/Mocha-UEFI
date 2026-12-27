/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef MOCHA_GPU_GRAPHICS_OBSERVE_H
#define MOCHA_GPU_GRAPHICS_OBSERVE_H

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
#define MGP_LOADS	12500		/* every 20 us: 250 ms, for every wait before the start and after the last answer */
#define MGP_WAIT	100000		/* every 20 us: 2 s for "ready" and the three answers together */
#define MGP_LOOKING	2000000		/* us: how long registers are loaded for the record */
#define MGP_BLOCK	0xf4000000u	/* the 1 MB of RAM this probe uses */
#define MGP_BLOCK_SIZE	0x100000u
#define MGP_WORDS	7097		/* the firmware: words in gpu-graphics.o, */
#define MGP_CRC		0x5b3fcd96u	/* their CRC-32, */
#define MGP_PAIRS	170		/* and the stores of its list */

/* gpu-graphics.c: fixed register loads and stores, the firmware and its ports, one word of the GPU's window, one block of RAM. */
extern u32 mocha_gpu_get(unsigned int which);
extern void mocha_gpu_put(unsigned int op);
extern u32 mocha_gpu_boot0(void);
extern u32 mocha_gpu_word(unsigned int n);
extern void mocha_gpu_poke(unsigned int op);
extern u32 mocha_firmware_sum(u32 sum, unsigned int n);
extern void mocha_list_put(unsigned int n);
extern void mocha_port_block(unsigned int port, unsigned int block);
extern void mocha_port_put(unsigned int port, unsigned int n);
extern unsigned int mocha_port_check(unsigned int port, unsigned int n);
extern u32 mocha_window_get(unsigned int n);
extern void mocha_window_put(unsigned int op);
extern void mocha_ram_fill(void);
extern u32 mocha_ram_differs(u32 at);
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

	/* the b lines, 166 values: from phase 11 on. The first five end the m lines */
	MGP_B = 111,
	MGP_M1 = 111,	/* read-back of M1 */
	MGP_M3 = 112,	/* read-back of M3 */
	MGP_MC = 113,	/* error record of the memory controller before M3: 3 registers */
	MGP_TEST = 116,	/* B1, B2, B4, the CPU at once, flush (2), the CPU after it, B5 read back */
	MGP_SEEN = 124,	/* fifo_intr_0 after the last use of the window */
	MGP_READY = 125,	/* words 17..21 after that */
	MGP_P = 130,	/* read-backs of N1, P1, P2, P3 */
	MGP_GR = 134,	/* words 49..52: the graphics unit; words 17..21 */
	MGP_A3 = 143,	/* A3: loads before the request was granted, last word */
	MGP_A4 = 145,	/* read-backs of A4, A5 */
	MGP_A6 = 147,	/* A6: the same as for A3 */
	MGP_LIST = 149,	/* A8: how many of the list were stored. After an error the last one of them caused it */
	MGP_CLEAR = 150,	/* rounds while a memory was being cleared, last words of both dmactl */
	MGP_CALM = 153,	/* mgp_idle() before D1 */
	MGP_SIZE = 156,	/* words 78..81: room for programs, FECS and GPCCS; sizes of both memories */
	MGP_BEFORE = 160,	/* words 17..21 before D1 */
	MGP_LOADED = 165,	/* D1..D4: words stored */
	MGP_CHECKED = 166,	/* words read back */
	MGP_BACK = 167,	/* mgp_back() for each of the six ports */
	MGP_V1 = 191,	/* the mailbox after V1 */
	MGP_START = 192,	/* words 17..21 before V2 */
	MGP_TRIO = 197,	/* words 18..20 when they were last looked at from A7 to the last word read back */
	MGP_LOOKS = 200,	/* looks at the mailbox that ended no wait */
	MGP_ANSWER = 201,	/* "ready" and the three answers: the mailbox, us since V2 */
	MGP_FIRST = 209,	/* words 83..107 */
	MGP_SECOND = 234,	/* words 83..86 after 10 ms */
	MGP_MORE = 238,	/* only without an answer: words 108..129, 13 words from the debug port */
	MGP_QUIET = 273,	/* mgp_idle() before Q1 */
	MGP_Q = 276,	/* how many of Q1..Q9 were made */

	/* the c lines, 41 values: always */
	MGP_CC = 277,
	MGP_T1 = 277,	/* read-backs of T1, F1, F2 */
	MGP_FSUM = 280,	/* F3..F16: a checksum of all words loaded */
	MGP_FLAGS = 281,	/* words 17..21, and again after 10 ms */
	MGP_FAULT = 291,	/* word 57 and the four words of a unit: after an MMU fault */
	MGP_L1 = 296,	/* L1: loads before it was done, last word */
	MGP_S2 = 298,	/* read-backs of S2, S3 */
	MGP_MC2 = 300,	/* error record of the memory controller after S3 */
	MGP_OFF = 303,	/* PLL off: loads of sel_vco without 0, last sel_vco, cfg */
	MGP_HELD = 306,	/* before the clamp: client status, rounds in which it did not hold */
	MGP_SUM = 308,	/* CRC-32 of the firmware */
	MGP_RAM = 309,	/* words that differ before power-on; then mgp_ram(): before power-on or after power-off */
	MGP_RAIL_US = 313,	/* rail on to rail off */
	MGP_PLL_US = 314,	/* PLL enabled to PLL disabled */
	MGP_STORES = 315,	/* how many of T1, F1..F16 were made */
	MGP_STEPS = 316,	/* how many steps of the window test went well, 0..5 */
	/*
	 * 0 none, 1 first gate refused, 2 second gate refused, 3 PLL on but not used, 4 sel_vco never read 1,
	 * 5 third gate refused, 6 first look refused, 7 a FIFO register read as an error, 8 the four units are not as
	 * expected, 9 not bound or not flushed, 10 not invalidated, 11 the first word through the window was wrong,
	 * 12 the window test stopped later, 13 the graphics unit is not as expected, 14 it was not made ready for the
	 * firmware, 15 the firmware is not in it as it must be, 16 started, but it did not say "ready", 17 ready, but a
	 * question was not answered, 18 all three were
	 */
	MGP_PHASE = 317,
	MGP_VALUES = 318,
};

/* The units of words 58.., 62.., 66.. and 70..: graphics, BAR1, HOST0, SCHED. */
static const u32 mgp_fault_unit[4] = { 0x00, 0x04, 0x07, 0x06 };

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

/* Loads only: GK20A words from..to-1 of the gpu-graphics.c table into dst[]. */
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
 * Words 18..20: bus_intr_0 and both pri_timeout_save, which say that an access to a register went wrong. Returns whether
 * any of them is up.
 */
static noinline int mgp_trio(u32 *v)
{
	mgp_read(v + MGP_TRIO, 18, 21);
	return (v[MGP_TRIO] | v[MGP_TRIO + 1] | v[MGP_TRIO + 2]) != 0;
}

/*
 * Loads words from..to-1 for the record. A register that does not answer can take a quarter of a second, so no more are
 * loaded once MGP_LOOKING has gone by since at; those stay MGP_NOT_READ.
 */
static noinline void mgp_record(u32 *dst, int from, int to, u32 at)
{
	int i;

	for (i = from; i < to && timer_get_us() - at < MGP_LOOKING; ++i)
		dst[i - from] = mocha_gpu_word(i);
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

/* Whether the FIFO unit reports anything after a use of the window; an MMU fault is bit 28. */
static noinline int mgp_flagged(u32 *v)
{
	v[MGP_SEEN] = mocha_gpu_word(21);
	return v[MGP_SEEN] != 0;
}

/*
 * Compares the block with what was filled in: dst[0] = words that differ, dst[1] = offset of the first (the size of the
 * block if there is none), dst[2] = what it holds.
 */
static noinline void mgp_ram(u32 *dst)
{
	u32 at = mocha_ram_differs(0);

	dst[0] = 0;
	dst[1] = at;
	dst[2] = 0;
	if (at < MGP_BLOCK_SIZE)
		dst[2] = mocha_ram_look(at);
	for (; at < MGP_BLOCK_SIZE; at = mocha_ram_differs(at + 4))
		++dst[0];
}

/*
 * The stock wait for the graphics unit: it is on, no context switch is under way and it is not busy. dst[0] = rounds in
 * which it was not so, dst[1], dst[2] = the last fifo_engine_status(0) and gr_engine_status. It returns 0 after
 * MGP_LOADS rounds, or as soon as a register does not answer.
 */
static noinline int mgp_idle(u32 *dst)
{
	u32 now[4];
	int i, k;

	for (i = 0; i < MGP_LOADS; ++i) {
		mgp_read(now, 53, 57);
		for (k = 0; k < 4; ++k)
			if (mgp_error(now[k]))
				break;
		if (k < 4 || ((now[1] & (1u << 12)) && !(now[2] & 0x8000) && !(now[3] & 1)))
			break;
		udelay(20);
	}
	dst[0] = i;
	dst[1] = now[2];
	dst[2] = now[3];
	return i < MGP_LOADS && k == 4;
}

/* The graphics unit without firmware: N1, P1..P3 as in ../gpu-first-command. Returns whether it is as expected. */
static noinline int mgp_unit(u32 *v)
{
	int i;

	v[MGP_PHASE] = 13;
	mgp_say("\ngraphics: N1");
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
	mgp_read(v + MGP_GR, 49, 53);
	for (i = 0; i < 4; ++i)
		if (mgp_error(v[MGP_GR + i]))
			break;
	if (mgp_flags(v + MGP_GR + 4) || i < 4 || v[MGP_P + 2] != 0xf831112c || v[MGP_P + 3] != 0x00010001) {
		puts("\ngraphics: not as expected, not prepared");
		return 0;
	}
	return 1;
}

/*
 * Makes the graphics unit ready for its firmware: A1..A7, the 170 stores of the list with a look at the trio after each,
 * then the waits until the memories of both processors are cleared and the unit is idle, and how much they hold. It
 * returns 0 at the first thing that is not right.
 */
static noinline int mgp_prepare(u32 *v)
{
	int i;

	v[MGP_PHASE] = 14;
	mgp_say("\nprepare: A1-A3");
	mocha_gpu_poke(55);
	mocha_gpu_poke(56);
	mocha_gpu_poke(57);
	if (!mgp_poll(v + MGP_A3, 74, 0x10, 0, MGP_LOADS))
		return 0;
	mgp_say(" A4 A5");
	mocha_gpu_poke(58);
	v[MGP_A4] = mocha_gpu_word(75);
	udelay(20);
	mocha_gpu_poke(59);
	v[MGP_A4 + 1] = mocha_gpu_word(75);
	udelay(20);
	if (mgp_error(v[MGP_A4]) || mgp_error(v[MGP_A4 + 1]))
		return 0;
	mgp_say(" A6");
	mocha_gpu_poke(60);
	if (!mgp_poll(v + MGP_A6, 74, 0x10, 0, MGP_LOADS))
		return 0;
	mgp_say(" A7 A8");
	mocha_gpu_poke(61);
	v[MGP_LIST] = 0;
	while (!mgp_trio(v) && v[MGP_LIST] < MGP_PAIRS)
		mocha_list_put(v[MGP_LIST]++);
	if (v[MGP_TRIO] | v[MGP_TRIO + 1] | v[MGP_TRIO + 2])
		return 0;

	mgp_say(" clear");
	for (i = 0; i < MGP_LOADS; ++i) {
		mgp_read(v + MGP_CLEAR + 1, 76, 78);
		if (mgp_error(v[MGP_CLEAR + 1]) || mgp_error(v[MGP_CLEAR + 2]) ||
		    !((v[MGP_CLEAR + 1] | v[MGP_CLEAR + 2]) & 6))
			break;
		udelay(20);
	}
	v[MGP_CLEAR] = i;
	if (i == MGP_LOADS || mgp_error(v[MGP_CLEAR + 1]) || mgp_error(v[MGP_CLEAR + 2]))
		return 0;
	mgp_say(" idle");
	if (!mgp_idle(v + MGP_CALM))
		return 0;
	mgp_say(" size");
	mgp_read(v + MGP_SIZE, 78, 82);
	return !mgp_flags(v + MGP_BEFORE) && !mgp_error(v[MGP_SIZE]) && !mgp_error(v[MGP_SIZE + 1]) &&
	       (v[MGP_SIZE] & 0xff) >= 60 && (v[MGP_SIZE + 1] & 0xff) >= 32;
}

/*
 * Stores one part of the firmware, or reads it back, with a look at the trio after every 16 words: as long as nothing
 * answers, no more than those are tried. For what is read back, dst[0] = words that are not right, dst[1] = the first
 * of them, dst[2] and dst[3] = what mocha_port_check() says of the first and of the last. Returns 0 if the trio is up.
 */
static noinline int mgp_load(u32 *v, int port, int words)
{
	int i;

	mocha_gpu_poke(80 + port);
	for (i = 0; i < words;) {
		if (!(i & 63))
			mocha_port_block(port, i >> 6);
		mocha_port_put(port, i++);
		++v[MGP_LOADED];
		if ((!(i & 15) || i == words) && mgp_trio(v))
			return 0;
	}
	return 1;
}

static noinline int mgp_back(u32 *v, int port, int words)
{
	u32 *dst = v + MGP_BACK + 4 * port, wrong;
	int i;

	dst[0] = 0;
	dst[1] = words;
	dst[2] = 0;
	dst[3] = 0;
	mocha_gpu_poke(84 + port);
	for (i = 0; i < words;) {
		wrong = mocha_port_check(port, i);
		if (wrong) {
			if (!dst[0]++) {
				dst[1] = i;
				dst[2] = wrong;
			}
			dst[3] = wrong;
		}
		++v[MGP_CHECKED];
		if ((!(++i & 15) || i == words) && mgp_trio(v))
			return 0;
	}
	return 1;
}

/*
 * D1..D4 and V1. The four parts go into the memories of both processors, all of it is read back, and only if every word
 * is right the mailbox is cleared. GPCCS is read by the address of GPC 0; a part that is not right there is read once
 * more by the address of all GPCs, where it was stored to. Returns whether the processors may be started.
 */
static noinline int mgp_install(u32 *v)
{
	int words[6] = { 449, 479, 64 * 32, 64 * 60, 449, 64 * 32 }, i;

	/* the stock code stores a block of zeros behind each program, if there is room */
	if ((v[MGP_SIZE + 1] & 0xff) > 32)
		words[2] = words[5] = 64 * 33;
	if ((v[MGP_SIZE] & 0xff) > 60)
		words[3] = 64 * 61;

	v[MGP_PHASE] = 15;
	v[MGP_LOADED] = 0;
	v[MGP_CHECKED] = 0;
	mgp_say("\nfirmware: D1-D4");
	for (i = 0; i < 4; ++i)
		if (!mgp_load(v, i, words[i]))
			return 0;
	mgp_say(" read back");
	if (!mgp_back(v, 4, words[4]) || !mgp_back(v, 1, words[1]) || !mgp_back(v, 5, words[5]) || !mgp_back(v, 3, words[3]))
		return 0;
	if (v[MGP_BACK + 16] && !mgp_back(v, 0, words[0]))
		return 0;
	if (v[MGP_BACK + 20] && !mgp_back(v, 2, words[2]))
		return 0;
	if ((v[MGP_BACK + 16] && v[MGP_BACK]) || v[MGP_BACK + 4] || (v[MGP_BACK + 20] && v[MGP_BACK + 8]) || v[MGP_BACK + 12])
		return 0;
	mgp_say(" V1");
	mocha_gpu_poke(62);
	v[MGP_V1] = mocha_gpu_word(82);
	return !mgp_flags(v + MGP_START) && !v[MGP_V1];
}

/*
 * Looks at the mailbox every 20 us until the firmware has said something: n = 0 "ready", which must be 1, otherwise the
 * answer to question n, anything but 0. All these waits together end after MGP_WAIT looks, and a register that does not
 * answer ends them at once.
 */
static noinline int mgp_answer(u32 *v, int n, u32 at)
{
	u32 word;
	int said;

	for (;;) {
		word = mocha_gpu_word(82);
		said = !mgp_error(word) && (n ? word != 0 : word == 1);
		if (said || mgp_error(word) || ++v[MGP_LOOKS] == MGP_WAIT)
			break;
		udelay(20);
	}
	v[MGP_ANSWER + 2 * n] = word;
	v[MGP_ANSWER + 2 * n + 1] = timer_get_us() - at;
	return said;
}

/*
 * V2..V5 START BOTH PROCESSORS, GPCCS first. When FECS says "ready" it gets its watchdog, W1..W3, and three questions,
 * X1..X9, one after the other. Nothing is printed in between. The first wait without an answer ends it; nothing is
 * started or asked twice.
 */
static noinline void mgp_start(u32 *v)
{
	u32 at;
	int i;

	v[MGP_PHASE] = 16;
	v[MGP_LOOKS] = 0;
	mgp_say("\nstart: V2-V5 W1-W3 X1-X9");
	at = timer_get_us();
	for (i = 63; i < 67; ++i)
		mocha_gpu_poke(i);
	if (!mgp_answer(v, 0, at))
		return;
	v[MGP_PHASE] = 17;
	mocha_gpu_poke(62);
	mocha_gpu_poke(67);
	mocha_gpu_poke(68);
	for (i = 1; i < 4; ++i) {
		mocha_gpu_poke(62);
		mocha_gpu_poke(69);
		mocha_gpu_poke(69 + i);
		if (!mgp_answer(v, i, at))
			return;
	}
	v[MGP_PHASE] = 18;
}

/*
 * The window test: the stock self-test on the first word of the USERD. It returns at the first
 * thing that is not right. Nothing goes through the window after it. Then the graphics unit.
 */
static noinline void mgp_window(u32 *v)
{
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
	if (mgp_flags(v + MGP_READY) || !mgp_unit(v))
		return;
	if (!mgp_prepare(v))
		puts("\nprepare: stopped, firmware not stored");
	else if (!mgp_install(v))
		puts("\nfirmware: stopped, not started");
	else
		mgp_start(v);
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
 * Two readings of the flags, 10 ms or more apart. After the start also whether both processors still run, what FECS
 * complains about, the interrupts and the mailboxes. Without an answer, then what the stock code records in that case:
 * 22 registers, and through the debug port five inside FECS, then where its program is and its stack, four times.
 * Loads only, apart from the seven numbers for the debug port; nothing is tried again.
 */
static noinline void mgp_look(u32 *v)
{
	u32 at;
	int i;

	mgp_say("\nlook: now");
	at = timer_get_us();
	(void)mgp_flags(v + MGP_FLAGS);
	if (v[MGP_PHASE] >= 16)
		mgp_record(v + MGP_FIRST, 83, 108, at);
	mgp_say(" after 10 ms");
	udelay(10000);
	(void)mgp_flags(v + MGP_FLAGS + 5);
	if (v[MGP_PHASE] >= 16)
		mgp_record(v + MGP_SECOND, 83, 87, at);
	if (v[MGP_PHASE] == 16 || v[MGP_PHASE] == 17) {
		mgp_say(" no answer: more");
		mgp_record(v + MGP_MORE, 108, 130, at);
		for (i = 0; i < 13 && timer_get_us() - at < MGP_LOOKING; ++i) {
			mocha_gpu_poke(i < 5 ? 73 + i : 79 - (i & 1));
			v[MGP_MORE + 22 + i] = mocha_gpu_word(130);
		}
	}
	if ((v[MGP_FLAGS + 4] | v[MGP_FLAGS + 9]) & (1u << 28)) {
		v[MGP_FAULT] = mocha_gpu_word(57);
		for (i = 0; i < 4; ++i)
			if (!mgp_error(v[MGP_FAULT]) && (v[MGP_FAULT] >> mgp_fault_unit[i] & 1)) {
				mgp_read(v + MGP_FAULT + 1, 58 + 4 * i, 62 + 4 * i);
				break;
			}
	}
}

/* Q1..Q9, when the graphics unit is idle. If it does not become so, they are left out, as in the stock code. */
static noinline void mgp_quiet(u32 *v)
{
	mgp_say(" graphics");
	v[MGP_Q] = 0;
	if (!mgp_idle(v + MGP_QUIET))
		return;
	mgp_say(" Q1-Q9");
	for (; v[MGP_Q] < 9; ++v[MGP_Q])
		mocha_gpu_poke(46 + v[MGP_Q]);
}

/*
 * The GK20A part, between the BOOT_0 load and the restore: what ../gpu-first-command ran
 * on 2026-12-24 up to the graphics unit, then the firmware in place of a channel. The end
 * is the one from there, however far it came. Nothing stops the firmware but the power-off.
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
 * nothing is switched on unless the block of RAM holds what was filled in and the
 * firmware in this image is the one that was put into it.
 * After any register write the stock power-down order runs and the three words that
 * differed from a stock power-down are put back, whatever happened between; then the
 * block is compared once more.
 * Between the BOOT_0 load and the restore, and only if BOOT_0 selects GK20A,
 * mgp_gpu() runs.
 */
static noinline void mocha_gpu_graphics_probe(void)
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
	mgp_say("\nMocha R7 | GK20A graphics firmware probe | WRITES power state, GPU and 1 MB of RAM\nreading start state\n");
	for (i = 0; i < 6; ++i)
		v[MGP_S + i] = mocha_gpu_get(i);
	v[MGP_S + 6] = i2c_get_chip_for_busnum(0, 0x58, 1, &pmic);
	if (!v[MGP_S + 6]) {
		v[MGP_S + 7] = dm_i2c_reg_read(pmic, 0x44);
		v[MGP_S + 8] = dm_i2c_reg_read(pmic, 0x28);
		v[MGP_S + 9] = dm_i2c_reg_read(pmic, 0x2b);
	}
	puts("begin schema=gpu-graphics-firmware/1\n");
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
	mgp_say(" firmware");
	v[MGP_SUM] = ~0u;
	for (i = 0; i < MGP_WORDS; ++i)
		v[MGP_SUM] = mocha_firmware_sum(v[MGP_SUM], i);
	v[MGP_SUM] = ~v[MGP_SUM];
	if (v[MGP_SUM] != MGP_CRC) {
		puts("\nfirmware: not the one that was packed, nothing switched on");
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

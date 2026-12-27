/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef MOCHA_GPU_CLOCK_OBSERVE_H
#define MOCHA_GPU_CLOCK_OBSERVE_H

#include <i2c.h>
#include <linux/delay.h>
#include <stdio.h>
#include <time.h>
#include <video.h>

#define MGP_VALUES	85
#define MGP_NOT_READ	0x80000000u
#define MGP_UNSTABLE	0x80000001u

/* gpu-clock.c: fixed register loads and the fixed set of stores. */
extern u32 mocha_gpu_get(unsigned int which);
extern void mocha_gpu_put(unsigned int op);
extern u32 mocha_gpu_boot0(void);
extern u32 mocha_gpu_word(unsigned int n);
extern void mocha_gpu_poke(unsigned int op);

/* v[] slots; every one is printed and enters the checksum. */
enum {
	MGP_S = 0,	/* start: 6 registers, chip, r44, r28, r2b */
	MGP_STAGE = 10,	/* steps completed, 0..8 */
	MGP_T_STAT, MGP_T_RST, MGP_T_PLLP, MGP_T_R28, MGP_T_R2B, MGP_T_CLAMP, MGP_T_RST2, MGP_T_CTRL,
	MGP_BOOT0 = 19,
	MGP_E = 20,	/* end: 6 registers, r44, r28, r2b */
	MGP_RESTORED = 29,
	MGP_W = 30,	/* first of the 55 slots printed in the w lines */
	MGP_PRE = 30,	/* before the ring reset: mc_enable, gpc2clk_out, words 8..10 */
	MGP_WR = 35,	/* ring read-backs: gpc2clk_out, mc_enable off, mc_enable on, command, decode_config */
	MGP_SET = 40,	/* before the PLL stores: OSC_CTRL, start_results, words 1..10 */
	MGP_C = 52,	/* read-backs of C1..C6, loads without lock, last cfg, read-backs of C7, C8 */
	MGP_CNT = 62,	/* counter: cfg read-back, count, count again, words 8..10 */
	MGP_POST = 68,	/* after: words 0..7, mc_intr_0, words 8..10 */
	MGP_OFF = 80,	/* PLL off: sel_vco, cfg */
	MGP_RAIL_US = 82,	/* rail on to rail off */
	MGP_PLL_US = 83,	/* PLL enabled to PLL disabled */
	MGP_PHASE = 84,	/* 0 none, 1 first gate refused, 2 second gate refused, 3 PLL on but not used, 4 clock switched */
};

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

/* Loads only: GK20A words from..to-1 of the gpu-clock.c table into dst[]. */
static noinline void mgp_read(u32 *dst, int from, int to)
{
	int i;

	for (i = from; i < to; ++i)
		dst[i - from] = mocha_gpu_word(i);
}

/*
 * The GK20A part, between the BOOT_0 load and the restore. Two gates: the five
 * stores of the stock priv ring reset run only from the words read on 2026-12-22;
 * the PLL is touched only from the words read after that reset on 2026-12-23 and
 * with a 12 MHz reference. Then the stock first clock setting, a count of the GPU
 * clock against the reference, and the stock way to switch the PLL off again.
 * Unlike the stock code it does not stop when the PLL does not lock: the clock is
 * then left on bypass. It returns with the PLL disabled whenever it enabled it.
 */
static noinline void mgp_clock(u32 *v)
{
	u32 cfg = 0, pll_at;
	int i;

	puts("ring: reading before\n");
	video_sync_all();
	mgp_read(v + MGP_PRE, 0, 2);
	mgp_read(v + MGP_PRE + 2, 8, 11);
	v[MGP_PHASE] = 1;
	if (v[MGP_PRE] != 0xc0010020 || v[MGP_PRE + 1] != 0x8110003c || v[MGP_PRE + 2] != 0) {
		puts("ring: state differs, GPU not written\n");
		return;
	}

	puts("ring: W1 gpc2clk_out bypass divider = 0\n");
	video_sync_all();
	mocha_gpu_poke(0);
	v[MGP_WR] = mocha_gpu_word(1);
	puts("ring: W2 priv ring off, 20 us, on\n");
	video_sync_all();
	mocha_gpu_poke(1);
	v[MGP_WR + 1] = mocha_gpu_word(0);
	udelay(20);
	mocha_gpu_poke(2);
	v[MGP_WR + 2] = mocha_gpu_word(0);
	udelay(20);
	puts("ring: W3 ringmaster command = 4\n");
	video_sync_all();
	mocha_gpu_poke(3);
	v[MGP_WR + 3] = mocha_gpu_word(15);
	puts("ring: W4 sys decode config = 2\n");
	video_sync_all();
	mocha_gpu_poke(4);
	v[MGP_WR + 4] = mocha_gpu_word(16);

	puts("pll: reading before\n");
	video_sync_all();
	v[MGP_SET] = mocha_gpu_get(6);
	v[MGP_SET + 1] = mocha_gpu_word(11);
	mgp_read(v + MGP_SET + 2, 1, 11);
	v[MGP_PHASE] = 2;
	if (v[MGP_SET] >> 26 != 0x20 || v[MGP_SET + 1] != 1 || v[MGP_SET + 2] != 0x81100000 ||
	    v[MGP_SET + 3] != 0 || v[MGP_SET + 4] != 0 || v[MGP_SET + 5] != 0x00014201 || v[MGP_SET + 9] != 0) {
		puts("pll: state differs, PLL not written\n");
		return;
	}

	puts("pll: C1-C3 output 1:2, bypass\n");
	video_sync_all();
	mocha_gpu_poke(0);
	v[MGP_C] = mocha_gpu_word(1);
	mocha_gpu_poke(5);
	v[MGP_C + 1] = mocha_gpu_word(1);
	udelay(2);
	mocha_gpu_poke(6);
	v[MGP_C + 2] = mocha_gpu_word(2);
	puts("pll: C4-C5 off, coeff = 00015401 (M1 N84 PL1)\n");
	video_sync_all();
	mocha_gpu_poke(8);
	v[MGP_C + 3] = mocha_gpu_word(3);
	mocha_gpu_poke(10);
	v[MGP_C + 4] = mocha_gpu_word(4);
	puts("pll: C6 enable, waiting for lock\n");
	video_sync_all();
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

	if (i < 151 && v[MGP_C + 4] == 0x00015401) {
		puts("pll: C7 GPU clock from the PLL\n");
		video_sync_all();
		mocha_gpu_poke(7);
		v[MGP_C + 8] = mocha_gpu_word(2);
		puts("pll: C8 output 1:1\n");
		video_sync_all();
		udelay(2);
		mocha_gpu_poke(0);
		v[MGP_C + 9] = mocha_gpu_word(1);
		puts("pll: counting the GPU clock\n");
		video_sync_all();
		mocha_gpu_poke(11);
		mocha_gpu_poke(12);
		v[MGP_CNT] = mocha_gpu_word(13);
		udelay(2000);
		v[MGP_CNT + 1] = mocha_gpu_word(14);
		udelay(100);
		v[MGP_CNT + 2] = mocha_gpu_word(14);
		mgp_read(v + MGP_CNT + 3, 8, 11);
		v[MGP_PHASE] = 4;
	} else {
		puts("pll: not used, clock left on bypass\n");
	}

	puts("pll: reading after\n");
	video_sync_all();
	mgp_read(v + MGP_POST, 0, 8);
	v[MGP_POST + 8] = mocha_gpu_word(12);
	mgp_read(v + MGP_POST + 9, 8, 11);
	puts("pll: off\n");
	video_sync_all();
	mocha_gpu_poke(6);
	v[MGP_OFF] = mocha_gpu_word(2);
	mocha_gpu_poke(8);
	v[MGP_OFF + 1] = mocha_gpu_word(3);
	v[MGP_PLL_US] = timer_get_us() - pll_at;
}

/*
 * Called on the BSP in place of starting Windows; it does not return.
 * Every step is announced and flushed to the screen before it runs, and its
 * read-back is printed right after, so a stop leaves the last step visible.
 * Nothing is written unless the start state is the one read on 2026-12-13.
 * After any write the stock power-down order runs and the three words that
 * differed from a stock power-down are put back, whatever happened between.
 * Between the BOOT_0 load and the restore, and only if BOOT_0 selects GK20A,
 * mgp_clock() runs.
 */
static noinline void mocha_gpu_clock_probe(void)
{
	u32 v[MGP_VALUES], sum = 0, rail_at = 0;
	struct udevice *pmic = NULL;
	int i, r;

	for (i = 0; i < MGP_VALUES; ++i)
		v[i] = MGP_NOT_READ;
	v[MGP_STAGE] = 0;
	v[MGP_RESTORED] = 0;
	v[MGP_PHASE] = 0;
	puts("\nMocha R7 | GK20A clock probe | WRITES power state and GPU\n");
	puts("reading start state\n");
	video_sync_all();
	for (i = 0; i < 6; ++i)
		v[MGP_S + i] = mocha_gpu_get(i);
	v[MGP_S + 6] = i2c_get_chip_for_busnum(0, 0x58, 1, &pmic);
	if (!v[MGP_S + 6]) {
		v[MGP_S + 7] = dm_i2c_reg_read(pmic, 0x44);
		v[MGP_S + 8] = dm_i2c_reg_read(pmic, 0x28);
		v[MGP_S + 9] = dm_i2c_reg_read(pmic, 0x2b);
	}
	puts("begin schema=gpu-clock/1\n");
	printf("s gpu_rg=%08x enb_x=%08x rst_x=%08x\n", v[0], v[1], v[2]);
	printf("s pllp_outc=%08x ctrl1=%08x stat1=%08x\n", v[3], v[4], v[5]);
	printf("s chip=%08x r44=%08x\n", v[6], v[7]);
	printf("s r28=%08x r2b=%08x\n", v[8], v[9]);

	if (v[0] != 1 || !(v[1] & (1u << 24)) || (v[2] & (1u << 24)) || v[3] != 0x00030000 || (v[4] & 4) ||
	    v[6] || v[7] > 0xff || (v[7] & 0x20) || v[8] != 0x00 || v[9] != 0x42) {
		puts("start state differs: nothing written\n");
		goto show;
	}

	puts("step 1 hold GPU memory client\n");
	video_sync_all();
	mocha_gpu_put(0);
	v[MGP_T_STAT] = mgp_stat_held();
	if (v[MGP_T_STAT] == MGP_UNSTABLE || !(mocha_gpu_get(4) & 4))
		goto restore;
	v[MGP_STAGE] = 1;

	puts("step 2 assert GPU reset\n");
	video_sync_all();
	mocha_gpu_put(2);
	v[MGP_T_RST] = mocha_gpu_get(2);
	if (!(v[MGP_T_RST] & (1u << 24)))
		goto restore;
	v[MGP_STAGE] = 2;

	puts("step 3 pwr clock = PLLP/2\n");
	video_sync_all();
	mocha_gpu_put(6);
	v[MGP_T_PLLP] = mocha_gpu_get(3);
	if (v[MGP_T_PLLP] != 0x02030000)
		goto restore;
	v[MGP_STAGE] = 3;

	puts("step 4 GPU rail on (PMIC 0x28 = 01)\n");
	video_sync_all();
	rail_at = timer_get_us();
	r = mgp_rail(pmic, 1);
	mdelay(5);
	v[MGP_T_R28] = dm_i2c_reg_read(pmic, 0x28);
	v[MGP_T_R2B] = dm_i2c_reg_read(pmic, 0x2b);
	if (r || v[MGP_T_R28] > 0xff || (v[MGP_T_R28] & 0x03) != 0x01 || !(v[MGP_T_R28] & 0x30) ||
	    v[MGP_T_R2B] != 0x42)
		goto restore;
	v[MGP_STAGE] = 4;

	puts("step 5 remove clamp\n");
	video_sync_all();
	udelay(10);
	mocha_gpu_put(5);
	v[MGP_T_CLAMP] = mocha_gpu_get(0);
	if (v[MGP_T_CLAMP] != 0)
		goto restore;
	v[MGP_STAGE] = 5;

	puts("step 6 release GPU reset\n");
	video_sync_all();
	udelay(10);
	mocha_gpu_put(3);
	v[MGP_T_RST2] = mocha_gpu_get(2);
	if (v[MGP_T_RST2] & (1u << 24))
		goto restore;
	v[MGP_STAGE] = 6;

	puts("step 7 let GPU memory client go\n");
	video_sync_all();
	udelay(10);
	mocha_gpu_put(1);
	v[MGP_T_CTRL] = mocha_gpu_get(4);
	if (v[MGP_T_CTRL] & 4)
		goto restore;
	v[MGP_STAGE] = 7;

	puts("step 8 reading BOOT_0\n");
	video_sync_all();
	udelay(10);
	v[MGP_BOOT0] = mocha_gpu_boot0();
	v[MGP_STAGE] = 8;
	if ((v[MGP_BOOT0] >> 20 & 0x1ff) != 0x0ea)
		goto restore;

	mgp_clock(v);

restore:
	puts("restoring\n");
	video_sync_all();
	mocha_gpu_put(0);
	(void)mgp_stat_held();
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

show:
	puts("reading end state\n");
	video_sync_all();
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
	printf("e gpu_rg=%08x enb_x=%08x rst_x=%08x\n", v[20], v[21], v[22]);
	printf("e pllp_outc=%08x ctrl1=%08x stat1=%08x\n", v[23], v[24], v[25]);
	printf("e r44=%08x r28=%08x r2b=%08x\n", v[26], v[27], v[28]);
	printf("t stat1=%08x rst_x=%08x pllp_outc=%08x\n", v[11], v[12], v[13]);
	printf("t r28=%08x r2b=%08x gpu_rg=%08x\n", v[14], v[15], v[16]);
	printf("t rst_x=%08x ctrl1=%08x\n", v[17], v[18]);
	printf("boot0=%08x stage=%08x restored=%08x\n", v[MGP_BOOT0], v[MGP_STAGE], v[MGP_RESTORED]);
	for (i = MGP_W; i < MGP_VALUES; i += 5)
		printf("w %08x %08x %08x %08x %08x\n", v[i], v[i + 1], v[i + 2], v[i + 3], v[i + 4]);
	printf("end sum=%08x\n", sum);
	puts("Mocha R7 | not continuing | hold POWER to switch off\n");
	video_sync_all();
	for (;;)
		udelay(1000000);
}

#endif

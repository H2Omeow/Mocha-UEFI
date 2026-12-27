/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef MOCHA_GPU_FIFO_OBSERVE_H
#define MOCHA_GPU_FIFO_OBSERVE_H

#include <i2c.h>
#include <linux/delay.h>
#include <stdio.h>
#include <time.h>
#include <video.h>

#define MGP_VALUES	144
#define MGP_NOT_READ	0xeeee0000u	/* not 0x80000000 as before: F6 writes that word */
#define MGP_UNSTABLE	0xeeee0001u
#define MGP_VCO_LOADS	25000		/* every 2 us: 50 ms */

/* gpu-fifo.c: fixed register loads and the fixed set of stores. */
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
	MGP_W = 30,	/* first of the 114 slots printed in the w lines */
	MGP_PRE = 30,	/* before the ring reset: words 0, 1, 5..7 */
	MGP_WR = 35,	/* ring read-backs: gpc2clk_out, mc_enable off, mc_enable on, command, decode_config */
	MGP_SET = 40,	/* before the PLL stores: OSC_CTRL, start_results, words 1..7 */
	MGP_C = 49,	/* read-backs of C1..C6, loads without lock, last cfg, C7: loads without 1, last sel_vco; C8 */
	MGP_CNT = 60,	/* counter: cfg read-back, count, count again */
	MGP_GATE = 63,	/* before the FIFO stores: words 0..7, 13..17 */
	MGP_T1 = 76,	/* read-backs of T1, F1, F2 */
	MGP_LOOK = 79,	/* first look: words 0, 5..7, 25, 26 */
	MGP_F = 85,	/* F3..F16: what was found, what reads back */
	MGP_AFTER = 113,	/* after: words 0, 27..29, 17..25, and 17..25 again after 10 ms */
	MGP_S2 = 135,	/* read-backs of S2, S3 */
	MGP_OFF = 137,	/* PLL off: loads of sel_vco without 0, last sel_vco, cfg */
	MGP_RAIL_US = 140,	/* rail on to rail off */
	MGP_PLL_US = 141,	/* PLL enabled to PLL disabled */
	MGP_STORES = 142,	/* how many of T1, F1..F16 were made */
	/*
	 * 0 none, 1 first gate refused, 2 second gate refused, 3 PLL on but not used, 4 sel_vco never read 1,
	 * 5 third gate refused, 6 first look refused, 7 a register to be written read as an error, 8 all written
	 */
	MGP_PHASE = 143,
};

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

/* Loads only: GK20A words from..to-1 of the gpu-fifo.c table into dst[]. */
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
 * F3..F16, counted from 0: load, store, load. A register that reads as an error
 * (badxxxxx) is not written, and nothing after it is.
 */
static noinline int mgp_stores(u32 *v, int from, int to)
{
	int i;

	for (i = from; i < to; ++i) {
		v[MGP_F + 2 * i] = mocha_gpu_word(30 + i);
		if (v[MGP_F + 2 * i] >> 20 == 0xbad)
			return 0;
		mocha_gpu_poke(16 + i);
		v[MGP_F + 2 * i + 1] = mocha_gpu_word(30 + i);
		++v[MGP_STORES];
	}
	return 1;
}

/*
 * The GK20A part, between the BOOT_0 load and the restore. Up to the count of the
 * GPU clock it is mgp_clock() of ../gpu-clock-init, which ran on 2026-12-23, except
 * that after C7 it waits until sel_vco reads 1. Then a third gate, the stock access
 * timeout and the stock reset of PFIFO and CE2, a first look at them, the other
 * stock FIFO stores, two readings of every flag, the stock FIFO shutdown, and the
 * stock way to switch the PLL off. No runlist is submitted and no work exists.
 * It returns with the PLL disabled whenever it enabled it.
 */
static noinline void mgp_fifo(u32 *v)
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

	mgp_say("\nfifo: T1 access timeout 800186a0");
	mocha_gpu_poke(13);
	v[MGP_T1] = mocha_gpu_word(14);
	mgp_say("\nfifo: F1 F2 PFIFO and CE2 off, 20 us, on");
	mocha_gpu_poke(14);
	v[MGP_T1 + 1] = mocha_gpu_word(0);
	udelay(20);
	mocha_gpu_poke(15);
	v[MGP_T1 + 2] = mocha_gpu_word(0);
	udelay(20);
	v[MGP_STORES] = 3;

	mgp_say("\nfifo: first look");
	mgp_read(v + MGP_LOOK, 0, 1);
	mgp_read(v + MGP_LOOK + 1, 5, 8);
	mgp_read(v + MGP_LOOK + 4, 25, 27);
	v[MGP_PHASE] = 6;
	if (v[MGP_LOOK] != 0xc0210120 || v[MGP_LOOK + 1] != 0 || v[MGP_LOOK + 4] != 0 ||
	    v[MGP_LOOK + 5] >> 20 == 0xbad || v[MGP_LOOK + 5] == 0xffffffff || !(v[MGP_LOOK + 5] & 1)) {
		puts("\nfifo: not as expected, F3-F16 not written");
		goto off;
	}

	v[MGP_PHASE] = 7;
	mgp_say("\nfifo: F3-F6 PBDMA on, PFIFO interrupts");
	i = mgp_stores(v, 0, 4);
	if (i) {
		mgp_say("\nfifo: F7-F11 PBDMA interrupts");
		i = mgp_stores(v, 4, 9);
	}
	if (i) {
		mgp_say("\nfifo: F12-F16 runlist event, timeouts");
		i = mgp_stores(v, 9, 14);
	}
	if (i)
		v[MGP_PHASE] = 8;
	else
		puts("\nfifo: error word, stores stopped");

	mgp_say("\nfifo: after, and again after 10 ms");
	mgp_read(v + MGP_AFTER, 0, 1);
	mgp_read(v + MGP_AFTER + 1, 27, 30);
	mgp_read(v + MGP_AFTER + 4, 17, 26);
	udelay(10000);
	mgp_read(v + MGP_AFTER + 13, 17, 26);

	mgp_say("\nfifo: S1-S3 PFIFO shut down");
	mocha_gpu_poke(30);
	mocha_gpu_poke(31);
	v[MGP_S2] = mocha_gpu_word(32);
	mocha_gpu_poke(32);
	v[MGP_S2 + 1] = mocha_gpu_word(33);

off:
	mgp_say("\npll: off");
	mocha_gpu_poke(6);
	(void)mgp_vco(v + MGP_OFF, 0);
	mocha_gpu_poke(8);
	v[MGP_OFF + 2] = mocha_gpu_word(3);
	v[MGP_PLL_US] = timer_get_us() - pll_at;
}

/*
 * Called on the BSP in place of starting Windows; it does not return.
 * Every step is announced and flushed to the screen before it runs, so a stop
 * leaves the last step visible.
 * Nothing is written unless the start state is the one read on 2026-12-13.
 * After any write the stock power-down order runs and the three words that
 * differed from a stock power-down are put back, whatever happened between.
 * Between the BOOT_0 load and the restore, and only if BOOT_0 selects GK20A,
 * mgp_fifo() runs.
 */
static noinline void mocha_gpu_fifo_probe(void)
{
	u32 v[MGP_VALUES], sum = 0, rail_at = 0;
	struct udevice *pmic = NULL;
	int i, r;

	for (i = 0; i < MGP_VALUES; ++i)
		v[i] = MGP_NOT_READ;
	v[MGP_STAGE] = 0;
	v[MGP_RESTORED] = 0;
	v[MGP_STORES] = 0;
	v[MGP_PHASE] = 0;
	mgp_say("\nMocha R7 | GK20A FIFO probe | WRITES power state and GPU\nreading start state\n");
	for (i = 0; i < 6; ++i)
		v[MGP_S + i] = mocha_gpu_get(i);
	v[MGP_S + 6] = i2c_get_chip_for_busnum(0, 0x58, 1, &pmic);
	if (!v[MGP_S + 6]) {
		v[MGP_S + 7] = dm_i2c_reg_read(pmic, 0x44);
		v[MGP_S + 8] = dm_i2c_reg_read(pmic, 0x28);
		v[MGP_S + 9] = dm_i2c_reg_read(pmic, 0x2b);
	}
	puts("begin schema=gpu-fifo/1\n");
	printf("s gpu_rg=%08x enb_x=%08x rst_x=%08x pllp_outc=%08x ctrl1=%08x\n", v[0], v[1], v[2], v[3], v[4]);
	printf("s stat1=%08x chip=%08x r44=%08x r28=%08x r2b=%08x", v[5], v[6], v[7], v[8], v[9]);

	if (v[0] != 1 || !(v[1] & (1u << 24)) || (v[2] & (1u << 24)) || v[3] != 0x00030000 || (v[4] & 4) ||
	    v[6] || v[7] > 0xff || (v[7] & 0x20) || v[8] != 0x00 || v[9] != 0x42) {
		puts("\nstart state differs: nothing written");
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

	mgp_fifo(v);

restore:
	mgp_say("\nrestoring");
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
	for (i = MGP_W; i < MGP_VALUES; i += 6)
		printf("w %08x %08x %08x %08x %08x %08x\n", v[i], v[i + 1], v[i + 2], v[i + 3], v[i + 4], v[i + 5]);
	printf("end sum=%08x\n", sum);
	mgp_say("Mocha R7 | not continuing | hold POWER to switch off\n");
	for (;;)
		udelay(1000000);
}

#endif

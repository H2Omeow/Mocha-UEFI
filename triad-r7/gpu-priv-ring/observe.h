/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef MOCHA_GPU_RING_OBSERVE_H
#define MOCHA_GPU_RING_OBSERVE_H

#include <i2c.h>
#include <linux/delay.h>
#include <stdio.h>
#include <video.h>

#define MGP_VALUES	72
#define MGP_NOT_READ	0x80000000u
#define MGP_UNSTABLE	0x80000001u

/* gpu-ring.c: fixed register loads and the fixed set of stores. */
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
	MGP_W = 30,	/* first of the 42 GK20A slots printed in the w lines */
	MGP_PRE = 30,	/* before: words 0..10, then 11..13 */
	MGP_WR = 44,	/* read-backs: gpc2clk_out, mc_enable off, mc_enable on, command, decode_config */
	MGP_POST = 49,	/* after: words 0..10, then 11..13 */
	MGP_PLL = 63,	/* after: words 14..18, then 11..13 */
	MGP_PHASE = 71,	/* 0 none, 1 read before, 2 stores done, 3 read after, 4 gpcpll read */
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

/* Loads only: GK20A words from..to-1 of the gpu-ring.c table into dst[]. */
static noinline void mgp_read(u32 *dst, int from, int to)
{
	int i;

	for (i = from; i < to; ++i)
		dst[i - from] = mocha_gpu_word(i);
}

/*
 * Called on the BSP in place of starting Windows; it does not return.
 * Every step is announced and flushed to the screen before it runs, and its
 * read-back is printed right after, so a stop leaves the last step visible.
 * Nothing is written unless the start state is the one read on 2026-12-13.
 * After any write the stock power-down order runs and the three words that
 * differed from a stock power-down are put back, whatever happened between.
 * Between the BOOT_0 load and the restore, and only if BOOT_0 selects GK20A,
 * GK20A words are loaded; and only if mc_enable, gpc2clk_out and bus_intr_0 are
 * the words read on 2026-12-22, the five stores of the stock priv ring reset run.
 */
static noinline void mocha_gpu_ring_probe(void)
{
	u32 v[MGP_VALUES], sum = 0;
	struct udevice *pmic = NULL;
	int i, r;

	for (i = 0; i < MGP_VALUES; ++i)
		v[i] = MGP_NOT_READ;
	v[MGP_STAGE] = 0;
	v[MGP_RESTORED] = 0;
	v[MGP_PHASE] = 0;
	puts("\nMocha R7 | GK20A priv-ring probe | WRITES power state and GPU\n");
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
	puts("begin schema=gpu-ring/1\n");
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

	puts("ring: reading before\n");
	video_sync_all();
	mgp_read(v + MGP_PRE, 0, 11);
	mgp_read(v + MGP_PRE + 11, 11, 14);
	v[MGP_PHASE] = 1;
	if (v[MGP_PRE] != 0xc0010020 || v[MGP_PRE + 1] != 0x8110003c || v[MGP_PRE + 11] != 0) {
		puts("ring: state differs, GPU not written\n");
		goto restore;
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
	v[MGP_WR + 3] = mocha_gpu_word(3);
	puts("ring: W4 sys decode config = 2\n");
	video_sync_all();
	mocha_gpu_poke(4);
	v[MGP_WR + 4] = mocha_gpu_word(10);
	v[MGP_PHASE] = 2;

	puts("ring: reading after\n");
	video_sync_all();
	mgp_read(v + MGP_POST, 0, 11);
	mgp_read(v + MGP_POST + 11, 11, 14);
	v[MGP_PHASE] = 3;
	puts("ring: reading gpcpll\n");
	video_sync_all();
	mgp_read(v + MGP_PLL, 14, 19);
	mgp_read(v + MGP_PLL + 5, 11, 14);
	v[MGP_PHASE] = 4;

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
	for (i = MGP_W; i < MGP_VALUES; i += 3)
		printf("w %08x %08x %08x\n", v[i], v[i + 1], v[i + 2]);
	printf("end sum=%08x\n", sum);
	puts("Mocha R7 | not continuing | hold POWER to switch off\n");
	video_sync_all();
	for (;;)
		udelay(1000000);
}

#endif

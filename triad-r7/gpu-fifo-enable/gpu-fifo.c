// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha R7: the SoC side of the GK20A FIFO probe. WRITES POWER STATE, GK20A CLOCK AND FIFO WORDS.
 *
 * Same as ../gpu-clock-init/gpu-clock.c with another load table and twenty more
 * fixed stores: those the stock kernel makes between its clock setup and its
 * memory setup, and in gk20a_fifo_suspend() (MiPadLinux 8e2ed51f). They are not
 * copied by hand: stock_sequence.py runs the stock code and stock-sequence.json
 * is what it did; replay.py compares this file with it. No other store to the
 * GK20A aperture exists here, and none of these holds a memory address.
 *
 * Freestanding: no calls, no external symbols, no memory store except to the
 * registers below. Every address is a constant here, and so is every written
 * value, except that three stores keep some bits as found; a caller chooses only
 * which of the fixed operations runs.
 *
 * Order and meaning of the power part follow the stock Tegra124 Linux 3.10 kernel,
 * arch/arm/mach-tegra/powergate-t12x.c tegra12x_gpu_powergate() and
 * tegra12x_gpu_unpowergate(); file, lines and hashes are in README.md and in
 * ../gpu-power-on/README.md. GK20A offsets are those of the stock nvgpu headers
 * hw_{mc,bus,timer,trim,fifo,pbdma,pri_ringmaster,pri_ringstation_sys}_gk20a.h.
 */

typedef unsigned int mgp_u32;

#define MGP_REG(a)	(*(volatile mgp_u32 *)(a))
#define MGP_GPU_BIT	(1u << 24)	/* gpu_ref clock and GPU reset in the X bank */
#define MGP_MC_GPU	(1u << 2)	/* MC client 34 in HOTRESET_*_1 */

mgp_u32 mocha_gpu_get(unsigned int which)
{
	switch (which) {
	case 0: return MGP_REG(0x7000e6d4);	/* PMC_GPU_RG_CNTRL_0: rail clamp */
	case 1: return MGP_REG(0x60006280);	/* CLK_OUT_ENB_X */
	case 2: return MGP_REG(0x6000628c);	/* RST_DEVICES_X */
	case 3: return MGP_REG(0x6000667c);	/* PLLP_OUTC: pll_p_out5 in 31:16 */
	case 4: return MGP_REG(0x70019970);	/* MC_CLIENT_HOTRESET_CTRL_1 */
	case 5: return MGP_REG(0x70019974);	/* MC_CLIENT_HOTRESET_STAT_1 */
	case 6: return MGP_REG(0x60006050);	/* OSC_CTRL: load only */
	}
	return 0xdead0000u | which;
}

void mocha_gpu_put(unsigned int op)
{
	switch (op) {
	case 0:	/* ask the memory controller to hold the GPU client */
		MGP_REG(0x70019970) = MGP_REG(0x70019970) | MGP_MC_GPU;
		break;
	case 1:	/* let the GPU client go */
		MGP_REG(0x70019970) = MGP_REG(0x70019970) & ~MGP_MC_GPU;
		break;
	case 2:	/* RST_DEVICES_SET_X: assert GPU reset */
		MGP_REG(0x60006290) = MGP_GPU_BIT;
		break;
	case 3:	/* RST_DEVICES_CLR_X: release GPU reset */
		MGP_REG(0x60006294) = MGP_GPU_BIT;
		break;
	case 4:	/* clamp the GPU rail */
		MGP_REG(0x7000e6d4) = 1;
		break;
	case 5:	/* remove the clamp */
		MGP_REG(0x7000e6d4) = 0;
		break;
	case 6:	/* pll_p_out5 = PLLP / 2 (stock asks 204 MHz for "pwr"); enable bits as found */
		MGP_REG(0x6000667c) = 0x02030000;
		break;
	case 7:	/* pll_p_out5 as found on 2026-12-13 */
		MGP_REG(0x6000667c) = 0x00030000;
		break;
	}
}

mgp_u32 mocha_gpu_boot0(void)
{
	return MGP_REG(0x57000000);		/* GK20A BAR0 + 0: mc_boot_0 */
}

/* GK20A BAR0 offsets that may be loaded. Some appear twice, so that each reading in observe.h is a run of entries. */
static const mgp_u32 mgp_word_at[44] = {
	/* 0..12: as in ../gpu-clock-init */
	0x000200,		/* 0 mc_enable */
	0x137250, 0x137100,	/* 1 trim_sys_gpc2clk_out, 2 trim_sys_sel_vco */
	0x137000, 0x137004,	/* 3 trim_sys_gpcpll_cfg, 4 _coeff */
	0x001100, 0x009084, 0x009088,	/* 5 bus_intr_0, 6 timer_pri_timeout_save_0, 7 _save_1 */
	0x120050,		/* 8 pri_ringmaster_start_results */
	0x12004c, 0x122204,	/* 9 pri_ringmaster_command, 10 pri_ringstation_sys_decode_config */
	0x134124, 0x134128,	/* 11 trim_gpc_clk_cntr_ncgpcclk_cfg(0), 12 _cnt(0) */
	/* 13..17: before the first FIFO store, with 0..7 */
	0x000204, 0x009080,	/* 13 mc_enable_pb, 14 timer_pri_timeout */
	0x000140, 0x000144,	/* 15 mc_intr_en_0, 16 mc_intr_en_1 */
	/* 17..25: the flags, and the runlist that must stay empty */
	0x000100,		/* 17 mc_intr_0 */
	0x001100, 0x009084, 0x009088,	/* 18..20 as 5..7 */
	0x002100, 0x002a00,	/* 21 fifo_intr_0, 22 fifo_intr_runlist */
	0x040108, 0x040148,	/* 23 pbdma_intr_0(0), 24 pbdma_intr_1(0) */
	0x002284,		/* 25 fifo_eng_runlist(0) */
	/* 26..29: more state */
	0x002390,		/* 26 fifo_pbdma_map(0) */
	0x003080,		/* 27 fifo_pbdma_status(0) */
	0x002640, 0x002648,	/* 28 fifo_engine_status(0), 29 (1) */
	/* 30..43: the registers of F3..F16, in the order of the stores */
	0x000204, 0x002100, 0x002140, 0x002528,
	0x04013c, 0x040108, 0x04010c, 0x040148, 0x04014c,
	0x002a00, 0x002a04, 0x04012c, 0x002a08, 0x002a0c,
};

mgp_u32 mocha_gpu_word(unsigned int n)
{
	if (n < 44)
		return MGP_REG(0x57000000 + mgp_word_at[n]);
	return 0xdead0000u | n;
}

/*
 * The stores. 0..12 as run on 2026-12-23 (../gpu-clock-init/gpu-clock.c, where they
 * are explained). 13..32 are T1, F1..F16 and S1..S3 of README.md, in that order; the
 * stock code derives its mc_enable values from the word it finds, which must be
 * 0xc0010020 here: observe.h checks that first.
 */
void mocha_gpu_poke(unsigned int op)
{
	switch (op) {
	case 0:	/* trim_sys_gpc2clk_out: bypdiv = 0, vcodiv 1:1 */
		MGP_REG(0x57137250) = 0x81100000;
		break;
	case 1:	/* mc_enable: priv_ring disabled */
		MGP_REG(0x57000200) = 0xc0010000;
		break;
	case 2:	/* mc_enable: priv_ring enabled */
		MGP_REG(0x57000200) = 0xc0010020;
		break;
	case 3:	/* pri_ringmaster_command */
		MGP_REG(0x5712004c) = 0x4;
		break;
	case 4:	/* pri_ringstation_sys_decode_config */
		MGP_REG(0x57122204) = 0x2;
		break;
	case 5:	/* trim_sys_gpc2clk_out: vcodiv 1:2 */
		MGP_REG(0x57137250) = 0x81100200;
		break;
	case 6:	/* trim_sys_sel_vco: bypass */
		MGP_REG(0x57137100) = 0;
		break;
	case 7:	/* trim_sys_sel_vco: PLL */
		MGP_REG(0x57137100) = 1;
		break;
	case 8:	/* trim_sys_gpcpll_cfg: disabled */
		MGP_REG(0x57137000) = 0;
		break;
	case 9:	/* trim_sys_gpcpll_cfg: enabled */
		MGP_REG(0x57137000) = 1;
		break;
	case 10:	/* trim_sys_gpcpll_coeff: M 1, N 84, PL 1 */
		MGP_REG(0x57137004) = 0x00015401;
		break;
	case 11:	/* trim_gpc_clk_cntr_ncgpcclk_cfg(0): reset */
		MGP_REG(0x57134124) = 0x01000000;
		break;
	case 12:	/* the same: count over 100 reference cycles */
		MGP_REG(0x57134124) = 0x00110064;
		break;
	case 13:	/* T1 timer_pri_timeout: stays on, longer */
		MGP_REG(0x57009080) = 0x800186a0;
		break;
	case 14:	/* F1 mc_enable: PFIFO and CE2 off, as they are */
		MGP_REG(0x57000200) = 0xc0010020;
		break;
	case 15:	/* F2 mc_enable: PFIFO and CE2 on */
		MGP_REG(0x57000200) = 0xc0210120;
		break;
	case 16:	/* F3 mc_enable_pb: PBDMA 0 */
		MGP_REG(0x57000204) = 1;
		break;
	case 17:	/* F4 fifo_intr_0: write 1 to clear */
		MGP_REG(0x57002100) = 0xffffffff;
		break;
	case 18:	/* F5 fifo_intr_en_0 */
		MGP_REG(0x57002140) = 0x7fffffff;
		break;
	case 19:	/* F6 fifo_intr_en_1 */
		MGP_REG(0x57002528) = 0x80000000;
		break;
	case 20:	/* F7 pbdma_intr_stall(0): lbreq off, the rest as found */
		MGP_REG(0x5704013c) = MGP_REG(0x5704013c) & 0xfffffeff;
		break;
	case 21:	/* F8 pbdma_intr_0(0): write 1 to clear */
		MGP_REG(0x57040108) = 0xffffffff;
		break;
	case 22:	/* F9 pbdma_intr_en_0(0) */
		MGP_REG(0x5704010c) = 0xfffffeff;
		break;
	case 23:	/* F10 pbdma_intr_1(0): write 1 to clear */
		MGP_REG(0x57040148) = 0xffffffff;
		break;
	case 24:	/* F11 pbdma_intr_en_1(0) */
		MGP_REG(0x5704014c) = 0xfffffeff;
		break;
	case 25:	/* F12 fifo_intr_runlist: write 1 to clear */
		MGP_REG(0x57002a00) = 0xffffffff;
		break;
	case 26:	/* F13 fifo_fb_timeout: longest period, bits 31:30 as found */
		MGP_REG(0x57002a04) = (MGP_REG(0x57002a04) & 0xc0000000) | 0x3fffffff;
		break;
	case 27:	/* F14 pbdma_timeout(0): longest period */
		MGP_REG(0x5704012c) = 0xffffffff;
		break;
	case 28:	/* F15 fifo_pb_timeout: detection off, the rest as found */
		MGP_REG(0x57002a08) = MGP_REG(0x57002a08) & 0x7fffffff;
		break;
	case 29:	/* F16 fifo_eng_timeout: detection on, 100000 */
		MGP_REG(0x57002a0c) = 0x800186a0;
		break;
	case 30:	/* S1 fifo_bar1_base: not valid */
		MGP_REG(0x57002254) = 0;
		break;
	case 31:	/* S2 fifo_intr_en_0: all off */
		MGP_REG(0x57002140) = 0;
		break;
	case 32:	/* S3 fifo_intr_en_1: all off */
		MGP_REG(0x57002528) = 0;
		break;
	}
}

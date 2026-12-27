// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha R7: the SoC side of the GK20A idle-state probe. WRITES POWER STATE.
 *
 * Same as ../gpu-power-on/gpu-power.c plus mocha_gpu_word(), which loads one of
 * 35 fixed GK20A registers. Nothing here stores to the GK20A aperture.
 *
 * Freestanding: no calls, no external symbols, no memory store except to the
 * five registers below. Every address and every written value is a constant
 * here; a caller chooses only which of the fixed operations runs.
 *
 * Order and meaning follow the stock Tegra124 Linux 3.10 kernel,
 * arch/arm/mach-tegra/powergate-t12x.c tegra12x_gpu_powergate() and
 * tegra12x_gpu_unpowergate(); file, lines and hashes are in README.md.
 * GK20A offsets are those of the stock nvgpu headers hw_{mc,bus,timer,top,therm,trim}_gk20a.h
 * at MiPadLinux 8e2ed51f; see README.md.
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

/* GK20A BAR0 offsets that may be loaded. Group A 0..13, group B 14..27, group C 28..34. */
static const mgp_u32 mgp_word_at[35] = {
	0x000100, 0x000104,	/* mc_intr_0, mc_intr_1 */
	0x000140, 0x000144,	/* mc_intr_en_0, mc_intr_en_1 */
	0x000200,		/* mc_enable */
	0x000640, 0x000644,	/* mc_intr_mask_0, mc_intr_mask_1 */
	0x001100, 0x001140,	/* bus_intr_0, bus_intr_en_0 */
	0x001704,		/* bus_bar1_block */
	0x009080, 0x009084, 0x009088,	/* timer_pri_timeout, _save_0, _save_1 */
	0x000204,		/* mc_enable_pb */
	0x022430, 0x022434, 0x022438,	/* top_num_gpcs, top_tpc_per_gpc, top_num_fbps */
	0x022700, 0x022704, 0x022708, 0x02270c,	/* top_device_info[0..7] */
	0x022710, 0x022714, 0x022718, 0x02271c,
	0x020798, 0x020050, 0x020200,	/* therm_use_a, therm_config1, therm_gate_ctrl[0] */
	0x137000, 0x137004, 0x13700c, 0x137018, 0x13701c,	/* trim_sys_gpcpll_cfg, coeff, cfg2, cfg3, ndiv_slowdown */
	0x137100, 0x137250,	/* trim_sys_sel_vco, trim_sys_gpc2clk_out */
};

mgp_u32 mocha_gpu_word(unsigned int n)
{
	if (n < 35)
		return MGP_REG(0x57000000 + mgp_word_at[n]);
	return 0xdead0000u | n;
}

// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha R7: the SoC side of the GK20A priv-ring probe. WRITES POWER STATE AND FIVE GK20A WORDS.
 *
 * Same as ../gpu-power-on/gpu-power.c plus mocha_gpu_word(), which loads one of
 * 19 fixed GK20A registers, and mocha_gpu_poke(), which performs one of the five
 * fixed stores of the stock gk20a_reset_priv_ring() (priv_ring_gk20a.c at MiPadLinux
 * 8e2ed51f). No other store to the GK20A aperture exists here.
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

/* GK20A BAR0 offsets that may be loaded. */
static const mgp_u32 mgp_word_at[19] = {
	0x000200,		/* 0 mc_enable */
	0x137250, 0x137100,	/* 1 trim_sys_gpc2clk_out, 2 trim_sys_sel_vco */
	0x12004c, 0x120050,	/* 3 pri_ringmaster_command, 4 _start_results */
	0x120058, 0x12005c,	/* 5 _intr_status0, 6 _intr_status1 */
	0x120060,		/* 7 _global_ctl */
	0x120074, 0x120078,	/* 8 _enum_fbp, 9 _enum_gpc */
	0x122204,		/* 10 pri_ringstation_sys_decode_config */
	0x001100, 0x009084, 0x009088,	/* 11 bus_intr_0, 12 timer_pri_timeout_save_0, 13 _save_1 */
	0x137000, 0x137004, 0x13700c, 0x137018, 0x13701c,	/* 14..18 trim_sys_gpcpll_cfg, coeff, cfg2, cfg3, ndiv_slowdown */
};

mgp_u32 mocha_gpu_word(unsigned int n)
{
	if (n < 19)
		return MGP_REG(0x57000000 + mgp_word_at[n]);
	return 0xdead0000u | n;
}

/*
 * The stores of gk20a_reset_priv_ring(), as constants. They equal what the stock
 * read-modify-write produces from mc_enable = 0xc0010020 and gpc2clk_out = 0x8110003c;
 * observe.h runs them only after reading exactly those two words.
 */
void mocha_gpu_poke(unsigned int op)
{
	switch (op) {
	case 0:	/* trim_sys_gpc2clk_out: bypdiv = 0 */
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
	}
}

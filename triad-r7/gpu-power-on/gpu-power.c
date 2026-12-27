// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha R7: the SoC side of one GK20A power-on probe. WRITES POWER STATE.
 *
 * Freestanding: no calls, no external symbols, no memory store except to the
 * five registers below. Every address and every written value is a constant
 * here; a caller chooses only which of the fixed operations runs.
 *
 * Order and meaning follow the stock Tegra124 Linux 3.10 kernel,
 * arch/arm/mach-tegra/powergate-t12x.c tegra12x_gpu_powergate() and
 * tegra12x_gpu_unpowergate(); file, lines and hashes are in README.md.
 * The GK20A aperture is loaded once, at offset 0 (BOOT_0), and never stored to.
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

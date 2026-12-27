// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha R7 GK20A BOOT_0 gate. Pure: it reads only the 13 values the observer
 * has already printed and calls nothing.
 *
 * Bit k of the result is set when row k below does not hold; a row that
 * cannot be decided counts as not holding. 0 means every row holds and the
 * observer may make its one BOOT_0 load. Rows 0-6 are the state rows of
 * ../gpu-board-facts/replay.py; row 7 adds the hot reset status. Together
 * they are the state the stock kernel establishes before nvgpu first reads
 * BOOT_0 (powergate-t12x.c:449-500, then gk20a.c:802-845; README.md).
 *
 *   0  SMPS45 configured on     0x28 bits 1:0 != 0 in an observed sample
 *   1  SMPS45 status on         0x28 bits 5:4 != 0 in an observed sample
 *   2  rail clamp released      PMC_GPU_RG_CNTRL_0 bit 0 == 0
 *   3  gpu_ref enabled          CLK_OUT_ENB_X bit 24 == 1
 *   4  GPU out of reset         RST_DEVICES_X bit 24 == 0
 *   5  pll_p_out5 on            PLLP_OUTC bits 17 and 16 == 1
 *   6  memory client not held   MC_CLIENT_HOTRESET_CTRL_1 bit 2 == 0
 *   7  hot reset not in force   MC_CLIENT_HOTRESET_STAT_1 bit 2 == 0
 *
 * "Observed" is MochaSmps45Observe() == SmpsObserved
 * (../gpu-smps45-state/state.c) for the six PMIC bytes in the order read;
 * row 5 is LocalOn of MochaPwrDecode() (../gpu-pwr-clock/decode.c). The
 * replay checks this function against both decoders, built for the host.
 */

typedef unsigned int mgg_u32;

enum {
	MGG_RG, MGG_ENB_X, MGG_RST_X, MGG_PLLP_OUTC, MGG_HOTRST_CTRL1, MGG_HOTRST_STAT1,
	MGG_CHIP, MGG_R44, MGG_R28, MGG_R2B, MGG_R2B_AGAIN, MGG_R28_AGAIN, MGG_R44_AGAIN,
	MGG_VALUES
};

static inline __attribute__((always_inline)) int mgg_smps45_observed(const mgg_u32 f[MGG_VALUES])
{
	mgg_u32 selector, uv;
	int i;

	if (f[MGG_CHIP])			/* lookup failed: nothing was read */
		return 0;
	for (i = MGG_R44; i <= MGG_R44_AGAIN; ++i)
		if (f[i] > 0xff)		/* a read failed or was not made */
			return 0;
	if ((f[MGG_R44] | f[MGG_R44_AGAIN]) & 0x20)	/* combined SMPS457 rail */
		return 0;
	if (f[MGG_R28] != f[MGG_R28_AGAIN] || f[MGG_R2B] != f[MGG_R2B_AGAIN])
		return 0;
	selector = f[MGG_R2B] & 0x7f;
	if (!selector || selector >= 122)
		return 0;
	uv = selector < 6 ? 500000 : 490000 + (selector - 5) * 10000;
	if (f[MGG_R2B] & 0x80)
		uv *= 2;
	return uv >= 700000 && uv <= 1400000;
}

mgg_u32 mocha_gpu_gate(const mgg_u32 f[MGG_VALUES])
{
	int observed = mgg_smps45_observed(f);
	mgg_u32 gate = 0;

	if (!observed || !(f[MGG_R28] & 0x03))
		gate |= 1u << 0;
	if (!observed || !(f[MGG_R28] & 0x30))
		gate |= 1u << 1;
	if (f[MGG_RG] & 1)
		gate |= 1u << 2;
	if (!(f[MGG_ENB_X] >> 24 & 1))
		gate |= 1u << 3;
	if (f[MGG_RST_X] >> 24 & 1)
		gate |= 1u << 4;
	if ((f[MGG_PLLP_OUTC] >> 16 & 3) != 3)
		gate |= 1u << 5;
	if (f[MGG_HOTRST_CTRL1] >> 2 & 1)
		gate |= 1u << 6;
	if (f[MGG_HOTRST_STAT1] >> 2 & 1)
		gate |= 1u << 7;
	return gate;
}

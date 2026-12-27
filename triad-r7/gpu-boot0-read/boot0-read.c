// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha R7 GK20A BOOT_0. READ ONLY.
 *
 * One 32-bit load at offset 0 of the GK20A register aperture: BAR0 is
 * TEGRA_GK20A_BAR0_BASE 0x57000000 (board iomap.h:87) and mc_boot_0_r() is 0
 * (board hw_mc_gk20a.h). It is the word the stock nvgpu gk20a_detect_chip()
 * reads (gk20a.c:784-800). No call, no store, no barrier.
 *
 * The observer calls this only after mocha_gpu_gate() returned 0, and only
 * once. Nothing else in the image touches the GK20A apertures.
 */

typedef unsigned int mgb_u32;

mgb_u32 mocha_gpu_boot0(void)
{
	return *(volatile const mgb_u32 *)0x57000000;
}

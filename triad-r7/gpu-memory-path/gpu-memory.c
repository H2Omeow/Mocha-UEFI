// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha R7: the SoC side of the GK20A memory probe. WRITES POWER STATE, GK20A WORDS AND 1 MB OF RAM.
 *
 * Same as ../gpu-fifo-enable/gpu-fifo.c up to the FIFO stores, with another load
 * table. New: the ten stock stores that open the way from the GPU to the memory and
 * close it again (M1..M9 and L1 of README.md), four words of the GPU's second window
 * (BAR1), and one block of RAM with the page tables and the one page the GPU may
 * write. The stock stores and the table words are not copied by hand:
 * stock_sequence.py runs the stock code (MiPadLinux 8e2ed51f) and stock-sequence.json
 * is what it did; replay.py compares this file with it.
 *
 * Freestanding: no calls, no external symbols. Every address is a constant here or an
 * offset below 1 MB from one, and so is every written value, except that a few stores
 * keep the other bits of their register. A caller chooses only which of the fixed
 * operations runs.
 *
 * Order and meaning of the power part follow the stock Tegra124 Linux 3.10 kernel,
 * arch/arm/mach-tegra/powergate-t12x.c tegra12x_gpu_powergate() and
 * tegra12x_gpu_unpowergate(); file, lines and hashes are in ../gpu-power-on/README.md.
 */

typedef unsigned int mgp_u32;

#define MGP_REG(a)	(*(volatile mgp_u32 *)(a))
#define MGP_DSB()	__asm__ volatile("dsb sy" : : : "memory")
#define MGP_GPU_BIT	(1u << 24)	/* gpu_ref clock and GPU reset in the X bank */
#define MGP_MC_GPU	(1u << 2)	/* MC client 34 in HOTRESET_*_1 */
#define MGP_RAM		0xf4000000	/* the block: README.md says why there */
#define MGP_RAM_SIZE	0x100000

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
	case 7: return MGP_REG(0x70019000);	/* MC_INT_STATUS: load only, like the next two */
	case 8: return MGP_REG(0x70019008);	/* MC_ERR_STATUS: who made the first refused access */
	case 9: return MGP_REG(0x7001900c);	/* MC_ERR_ADR: and to which address */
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
static const mgp_u32 mgp_word_at[52] = {
	/* 0..21: as in ../gpu-fifo-enable */
	0x000200,		/* 0 mc_enable */
	0x137250, 0x137100,	/* 1 trim_sys_gpc2clk_out, 2 trim_sys_sel_vco */
	0x137000, 0x137004,	/* 3 trim_sys_gpcpll_cfg, 4 _coeff */
	0x001100, 0x009084, 0x009088,	/* 5 bus_intr_0, 6 timer_pri_timeout_save_0, 7 _save_1 */
	0x120050,		/* 8 pri_ringmaster_start_results */
	0x12004c, 0x122204,	/* 9 pri_ringmaster_command, 10 pri_ringstation_sys_decode_config */
	0x134124, 0x134128,	/* 11 trim_gpc_clk_cntr_ncgpcclk_cfg(0), 12 _cnt(0) */
	0x000204, 0x009080,	/* 13 mc_enable_pb, 14 timer_pri_timeout */
	0x000140, 0x000144,	/* 15 mc_intr_en_0, 16 mc_intr_en_1 */
	/* 17..21: the flags */
	0x000100,		/* 17 mc_intr_0 */
	0x001100, 0x009084, 0x009088,	/* 18..20 as 5..7 */
	0x002100,		/* 21 fifo_intr_0: bit 28 is an MMU fault */
	0x002284, 0x002390,	/* 22 fifo_eng_runlist(0), 23 fifo_pbdma_map(0) */
	/* 24..37: the registers of F3..F16, in the order of the stores */
	0x000204, 0x002100, 0x002140, 0x002528,
	0x04013c, 0x040108, 0x04010c, 0x040148, 0x04014c,
	0x002a00, 0x002a04, 0x04012c, 0x002a08, 0x002a0c,
	/* 38..43: the units between the GPU and the memory */
	0x100c80, 0x100cc4,	/* 38 fb_mmu_ctrl, 39 fb_mmu_debug_ctrl */
	0x100cd0,		/* 40 fb_mmu_vpr_info */
	0x141104, 0x140820,	/* 41 ltc_ltc0_lts0_tstg_cfg1, 42 ltc_ltc0_ltss_intr */
	0x001704,		/* 43 bus_bar1_block */
	/* 44..46: what the waits look at, besides 38 */
	0x070000, 0x070004,	/* 44 flush_fb_flush, 45 flush_l2_system_invalidate */
	0x140828,		/* 46 ltc_ltc0_ltss_g_elpg */
	/* 47..51: an MMU fault of BAR1, which is unit 4 */
	0x00259c,		/* 47 fifo_intr_mmu_fault_id */
	0x002840, 0x002844, 0x002848, 0x00284c,	/* 48..51 fifo_intr_mmu_fault_inst(4), _lo(4), _hi(4), _info(4) */
};

mgp_u32 mocha_gpu_word(unsigned int n)
{
	if (n < 52)
		return MGP_REG(0x57000000 + mgp_word_at[n]);
	return 0xdead0000u | n;
}

/*
 * The stores. 0..32 as run on 2026-12-23 (../gpu-fifo-enable/gpu-fifo.c, where they are
 * explained). 33..41 are M1..M9 and L1 of README.md; M5 and M6 are the same store, which
 * the window test repeats. The stock code derives M1 and M2 from the mc_enable word it
 * finds, which must be 0xc0210120 here: observe.h checks that first.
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
	case 33:	/* M1 mc_enable: pfb, l2, xbar and hub off, as they are */
		MGP_REG(0x57000200) = 0xc0210120;
		break;
	case 34:	/* M2 mc_enable: the four units on */
		MGP_REG(0x57000200) = 0xe031012c;
		break;
	case 35:	/* M3 fb_mmu_ctrl: big pages of 128 KB, the rest as found */
		MGP_REG(0x57100c80) = MGP_REG(0x57100c80) & 0xfffffffe;
		break;
	case 36:	/* M4 bus_bar1_block: the window goes through the instance block at 0xf4010000 */
		MGP_REG(0x57001704) = 0x800f4010;
		break;
	case 37:	/* M5, M6 flush_fb_flush */
		MGP_REG(0x57070000) = 1;
		break;
	case 38:	/* M7 flush_l2_system_invalidate */
		MGP_REG(0x57070004) = 1;
		break;
	case 39:	/* M8 fb_mmu_invalidate_pdb: the page directory at 0xf4020000 */
		MGP_REG(0x57100cb8) = 0x00f40200;
		break;
	case 40:	/* M9 fb_mmu_invalidate: all of it */
		MGP_REG(0x57100cbc) = 0x80000001;
		break;
	case 41:	/* L1 ltc_ltcs_ltss_g_elpg: write the L2 back */
		MGP_REG(0x5717e828) = 1;
		break;
	}
}

/* The four words of the window that may be used. All lie in the one page that the page table maps: 0xf4030000. */
mgp_u32 mocha_window_get(unsigned int n)
{
	switch (n) {
	case 0: return MGP_REG(0x58001000);	/* the word of the stock self-test */
	case 1: return MGP_REG(0x58001004);	/* the next one */
	case 2: return MGP_REG(0x58001080);	/* the next L2 line */
	case 3: return MGP_REG(0x58001ffc);	/* the end of the page */
	}
	return 0xdead0000u | n;
}

/* The only stores through the window: 0x55 as in the stock self-test, what mocha_ram_fill() put there, and its complement. */
void mocha_window_put(unsigned int op)
{
	switch (op) {
	case 0:	/* B3 */
		MGP_REG(0x58001000) = 0x55;
		break;
	case 1:	/* B5 */
		MGP_REG(0x58001000) = 0x5a50c5a4;
		break;
	case 2:
		MGP_REG(0x58001004) = 0x5a50c5a0;
		break;
	case 3:
		MGP_REG(0x58001080) = 0x5a50c524;
		break;
	case 4:
		MGP_REG(0x58001ffc) = 0x5a50ca58;
		break;
	case 5:
		MGP_REG(0x58001000) = 0xa5af3a5b;
		break;
	case 6:
		MGP_REG(0x58001004) = 0xa5af3a5f;
		break;
	case 7:
		MGP_REG(0x58001080) = 0xa5af3adb;
		break;
	case 8:
		MGP_REG(0x58001ffc) = 0xa5af35a7;
		break;
	}
}

/*
 * What belongs at an offset of the block: the five words of README.md in the three
 * tables, zero in the rest of them, and everywhere else the word's own address,
 * changed by a constant. No two of those are equal, and their bits 1:0 are 0: the
 * GPU would take none of them for a valid entry.
 */
static inline __attribute__((always_inline)) mgp_u32 mgp_want(mgp_u32 at)
{
	switch (at) {
	case 0x10200: return 0xf4020004;	/* instance block: the page directory, volatile */
	case 0x10208: return 0x08000fff;	/* instance block: last address, 128 MB */
	case 0x20004: return 0x00f40405;	/* page directory, entry 0: the page table, valid, volatile */
	case 0x40008: return 0x00f40301;	/* page table, entry 1: the data page, valid */
	case 0x4000c: return 0x00000001;	/* the same entry: volatile, plain layout */
	}
	if ((at & 0xff000) == 0x10000 || (at & 0xff000) == 0x20000 || (at & 0xc0000) == 0x40000)
		return 0;
	return (MGP_RAM + at) ^ 0xae53c5a4;
}

mgp_u32 mocha_ram_want(mgp_u32 at)
{
	return mgp_want(at);
}

void mocha_ram_fill(void)
{
	mgp_u32 at;

	for (at = 0; at < MGP_RAM_SIZE; at += 4)
		MGP_REG(MGP_RAM + at) = mgp_want(at);
	MGP_DSB();
}

/* The offset of the first word from here on that is not as filled in, or the size of the block. */
mgp_u32 mocha_ram_differs(mgp_u32 at)
{
	for (at &= ~3u; at < MGP_RAM_SIZE; at += 4)
		if (MGP_REG(MGP_RAM + at) != mgp_want(at))
			return at;
	return MGP_RAM_SIZE;
}

/* What the CPU sees in the block, after everything it did before has arrived. */
mgp_u32 mocha_ram_look(mgp_u32 at)
{
	if (at >= MGP_RAM_SIZE)
		return 0xdead0000u;
	MGP_DSB();
	return MGP_REG(MGP_RAM + (at & ~3u));
}

/* The only single stores of the CPU: the word of the stock self-test, and back. */
void mocha_ram_put(unsigned int op)
{
	switch (op) {
	case 0:
		MGP_REG(0xf4030000) = 0x33;
		MGP_DSB();
		break;
	case 1:
		MGP_REG(0xf4030000) = 0x5a50c5a4;
		MGP_DSB();
		break;
	}
}

// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha R7: the SoC side of the GK20A copy engine probe. WRITES POWER STATE, GK20A WORDS AND 1 MB OF RAM.
 *
 * Every register store is the one of ../gpu-first-command/gpu-command.c, with the same
 * number, address and value; so are load table entries 0..107 and the power part. New:
 * entries 108..114, all of them loads; in the block of RAM one job for the copy engine, its
 * place in the command ring and 24 more pages in the page table; the words of the window
 * that are read before "start"; "start" itself, which now hands over two entries; and what
 * the three targets hold when the copies are through. The stock stores and the words in RAM
 * are not copied by hand: stock_sequence.py runs the stock code (MiPadLinux 8e2ed51f) with a
 * job written by functions of nouveau and nvgpu, and stock-sequence.json is what it did;
 * replay.py compares this file with it. One word is this project's own: the high half of
 * the USERD address (0x8000c), 0 instead of 4.
 *
 * Freestanding: no calls, no external symbols. Every address is a constant here or an
 * offset from one, taken from a constant table or below 1 MB, and so is every written
 * value, except that a few stores keep the other bits of their register. A caller
 * chooses only which of the fixed operations runs.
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
static const mgp_u32 mgp_word_at[115] = {
	/* 0..46: as in ../gpu-memory-path */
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
	0x002100,		/* 21 fifo_intr_0: 28 MMU fault, 30 runlist taken, 31 the command's own interrupt */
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
	/* 47..54: after N1 and P1..P3 */
	0x002254,		/* 47 fifo_bar1_base */
	0x400500,		/* 48 gr_gpfifo_ctl */
	0x400700, 0x40060c,	/* 49 gr_status, 50 gr_engine_status */
	0x400100, 0x400108,	/* 51 gr_intr, 52 gr_exception */
	0x80002c, 0x800028,	/* 53 ccsr_channel(5), 54 ccsr_channel_inst(5) */
	/* 55..59: the runlist and the scheduler */
	0x002270,		/* 55 fifo_runlist_base */
	0x002630, 0x002284, 0x003080,	/* 56 fifo_sched_disable, 57 fifo_eng_runlist(0), 58 fifo_pbdma_status(0) */
	0x002634,		/* 59 fifo_preempt */
	/* 60..67: the first look after "start" */
	0x003080,		/* 60 fifo_pbdma_status(0) */
	0x040014, 0x040000,	/* 61 pbdma_gp_get(0), 62 pbdma_gp_put(0) */
	0x040108, 0x040148,	/* 63 pbdma_intr_0(0), 64 pbdma_intr_1(0) */
	0x002640, 0x002648,	/* 65 fifo_engine_status(0): graphics, 66 (1): CE2 */
	0x80002c,		/* 67 ccsr_channel(5) */
	/* 68..82: more about PBDMA 0 and the scheduler, only without a result */
	0x04005c, 0x040018, 0x040050,	/* 68 pbdma_put(0), 69 pbdma_get(0), 70 pbdma_gp_fetch(0) */
	0x040084, 0x040118,	/* 71 pbdma_pb_header(0), 72 pbdma_hdr_shadow(0) */
	0x0400c0, 0x0400c4,	/* 73 pbdma_method0(0), 74 pbdma_data0(0) */
	0x0400ac, 0x040120, 0x040100,	/* 75 pbdma_target(0), 76 pbdma_channel(0), 77 pbdma_status(0) */
	0x002630, 0x00262c,	/* 78 fifo_sched_disable, 79 fifo_error_sched_disable */
	0x00254c, 0x00252c, 0x00256c,	/* 80 fifo_intr_sched_error, 81 fifo_intr_bind_error, 82 fifo_intr_chsw_error */
	/* 83..103: an MMU fault; for each unit fifo_intr_mmu_fault_inst, _lo, _hi, _info */
	0x00259c,		/* 83 fifo_intr_mmu_fault_id */
	0x002870, 0x002874, 0x002878, 0x00287c,	/* 84..87 unit 0x07: HOST0, the command unit */
	0x0029b0, 0x0029b4, 0x0029b8, 0x0029bc,	/* 88..91 unit 0x1b: CE2 */
	0x002860, 0x002864, 0x002868, 0x00286c,	/* 92..95 unit 0x06: SCHED */
	0x002800, 0x002804, 0x002808, 0x00280c,	/* 96..99 unit 0x00: graphics */
	0x002840, 0x002844, 0x002848, 0x00284c,	/* 100..103 unit 0x04: BAR1, the window */
	/* 104..107: one round of the stock wait for the graphics unit */
	0x400700, 0x000200, 0x002640, 0x40060c,
	/* 108..114: new in this step */
	0x106908, 0x020204,	/* 108 ce2_intr_status: bit 2, a copy was refused; 109 therm_gate_ctrl(1): the clock of CE2 */
	0x0400e4, 0x106f14,	/* 110 pbdma_hce_ctrl(0), 111 why CE2 refused a copy: bits 3:0 */
	0x009410, 0x009400, 0x009410,	/* 112..114 timer_time_1, _0 and _1 again: the clock of the GPU */
};

mgp_u32 mocha_gpu_word(unsigned int n)
{
	if (n < 115)
		return MGP_REG(0x57000000 + mgp_word_at[n]);
	return 0xdead0000u | n;
}

/*
 * The stores, all of them as run on 2026-12-24 (../gpu-first-command/gpu-command.c). The
 * stock code derives P1 and P2 from the mc_enable word it finds, which must be 0xe031012c
 * here: observe.h checks that first. K3 is an empty runlist, so it does not depend on what
 * R2 did.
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
	case 42:	/* N1 fifo_bar1_base: PFIFO watches the USERD part of the window, from 0x1000 on */
		MGP_REG(0x57002254) = 0x10000001;
		break;
	case 43:	/* P1 mc_enable: graphics, blg and perfmon off, as they are */
		MGP_REG(0x57000200) = 0xe031012c;
		break;
	case 44:	/* P2 mc_enable: the three units on */
		MGP_REG(0x57000200) = 0xf831112c;
		break;
	case 45:	/* P3 gr_gpfifo_ctl: PFIFO may use the graphics unit */
		MGP_REG(0x57400500) = 0x00010001;
		break;
	case 46:	/* C1 ccsr_channel(5): runlist 0, the rest as found */
		MGP_REG(0x5780002c) = MGP_REG(0x5780002c) & 0xfff0ffff;
		break;
	case 47:	/* C2 ccsr_channel_inst(5): bound to the instance block at 0xf4080000 */
		MGP_REG(0x57800028) = 0x800f4080;
		break;
	case 48:	/* C3 ccsr_channel(5): enabled, the rest as found */
		MGP_REG(0x5780002c) = MGP_REG(0x5780002c) | 0x00000400;
		break;
	case 49:	/* R1 fifo_runlist_base: the runlist at 0xf4090000 */
		MGP_REG(0x57002270) = 0x000f4090;
		break;
	case 50:	/* R2 fifo_runlist: runlist 0, one entry */
		MGP_REG(0x57002274) = 0x00000001;
		break;
	case 51:	/* E1 fifo_intr_runlist: runlist 0 was taken; write 1 to clear */
		MGP_REG(0x57002a00) = 0x00000001;
		break;
	case 52:	/* E2 fifo_intr_0: the same in the sum; write 1 to clear */
		MGP_REG(0x57002100) = 0x40000000;
		break;
	case 53:	/* E3 fifo_intr_0: the command's own interrupt; write 1 to clear */
		MGP_REG(0x57002100) = 0x80000000;
		break;
	case 54:	/* K1 ccsr_channel(5): disabled, the rest as found */
		MGP_REG(0x5780002c) = MGP_REG(0x5780002c) | 0x00000800;
		break;
	case 55:	/* K2 fifo_preempt: channel 5 */
		MGP_REG(0x57002634) = 0x00000005;
		break;
	case 56:	/* K3 fifo_runlist: runlist 0, no entries */
		MGP_REG(0x57002274) = 0;
		break;
	case 57:	/* K4 ccsr_channel_inst(5): not bound */
		MGP_REG(0x57800028) = 0;
		break;
	case 58:	/* Q1 gr_gpfifo_ctl */
		MGP_REG(0x57400500) = 0;
		break;
	case 59:	/* Q2 gr_intr */
		MGP_REG(0x57400100) = 0;
		break;
	case 60:	/* Q3 gr_intr_en */
		MGP_REG(0x5740013c) = 0;
		break;
	case 61:	/* Q4 gr_exception */
		MGP_REG(0x57400108) = 0;
		break;
	case 62:	/* Q5 gr_exception_en */
		MGP_REG(0x57400138) = 0;
		break;
	case 63:	/* Q6 gr_exception1 */
		MGP_REG(0x57400118) = 0;
		break;
	case 64:	/* Q7 gr_exception1_en */
		MGP_REG(0x57400130) = 0;
		break;
	case 65:	/* Q8 gr_exception2 */
		MGP_REG(0x5740011c) = 0;
		break;
	case 66:	/* Q9 gr_exception2_en */
		MGP_REG(0x57400134) = 0;
		break;
	}
}

/* Runs of words from an address on, and the first and the last word of a page. */
#define MGP_4(a)	(a), (a) + 4, (a) + 8, (a) + 12
#define MGP_16(a)	MGP_4(a), MGP_4((a) + 0x10), MGP_4((a) + 0x20), MGP_4((a) + 0x30)
#define MGP_ENDS(a)	(a), (a) + 0xffc

/* The words of the window that may be loaded, as offsets from its start. The page table maps the pages of README.md and nothing else. */
static const mgp_u32 mgp_window_at[148] = {
	0x01000,		/* 0 the word of the stock self-test: the first of the USERD */
	MGP_4(0x11000),		/* 1..4 the command ring */
	MGP_16(0x14000), MGP_16(0x14040), MGP_16(0x14080), MGP_16(0x140c0),	/* 5..68 the job */
	MGP_4(0x12000), MGP_4(0x12010), 0x12020, 0x12024,	/* 69..78 the "job done" command */
	MGP_4(0x13200), MGP_4(0x13300), MGP_4(0x13400), MGP_4(0x13500),	/* 79..94 where marks 1 to 4 go */
	MGP_4(0x13100), 0x13ffc,	/* 95..98 where the last one goes, 99 the last word of that page */
	MGP_ENDS(0x16000), MGP_ENDS(0x18000),	/* 100..103 source and target of copy 1 */
	MGP_ENDS(0x1a000), MGP_ENDS(0x1b000),	/* 104..107 source 2 */
	MGP_ENDS(0x1d000), MGP_ENDS(0x1e000), MGP_ENDS(0x1f000),	/* 108..113 target 2 */
	MGP_ENDS(0x21000), MGP_ENDS(0x22000), MGP_ENDS(0x23000), MGP_ENDS(0x24000),	/* 114..129 source 3 */
	MGP_ENDS(0x25000), MGP_ENDS(0x26000), MGP_ENDS(0x27000), MGP_ENDS(0x28000),
	MGP_ENDS(0x2a000), MGP_ENDS(0x2b000), MGP_ENDS(0x2c000), MGP_ENDS(0x2d000),	/* 130..145 target 3 */
	MGP_ENDS(0x2e000), MGP_ENDS(0x2f000), MGP_ENDS(0x30000), MGP_ENDS(0x31000),
	0x01a8c, 0x01a88,	/* 146 GP_PUT, 147 GP_GET of channel 5 */
};

mgp_u32 mocha_window_get(unsigned int n)
{
	if (n < 148)
		return MGP_REG(0x58000000 + mgp_window_at[n]);
	return 0xdead0000u | n;
}

/* The only stores through the window: the two of the stock self-test, and "start". */
void mocha_window_put(unsigned int op)
{
	switch (op) {
	case 0:	/* B3 */
		MGP_REG(0x58001000) = 0x55;
		break;
	case 1:	/* B5 */
		MGP_REG(0x58001000) = 0;
		break;
	case 2:	/* G3 GP_PUT of channel 5: two entries in the ring */
		MGP_REG(0x58001a8c) = 0x00000002;
		break;
	}
}

/* The job at 0xd0000: a mark, the choice of the copy engine, then three copies, each with a mark behind it. */
static const mgp_u32 mgp_job[64] = {
	/* mark 1 at 0x13200: release, without waiting for an engine. The methods 0x10 to 0x1c, each behind its header */
	0x20010004, 0x00000000, 0x20010005, 0x00013200, 0x20010006, 0x600d0001, 0x20010007, 0x00100002,
	0x20018000, 0x0000a0b5,	/* subchannel 4: class a0b5 */
	/* copy 1: source, target, line distance in both, bytes of a line, lines; start */
	0x20088100, 0x00000000, 0x00016000, 0x00000000, 0x00018000, 0x00001000, 0x00001000, 0x00001000, 0x00000001, 0x838680c0,
	/* mark 2: this and the following ones wait for the engine first */
	0x20010004, 0x00000000, 0x20010005, 0x00013300, 0x20010006, 0x600d0002, 0x20010007, 0x00000002,
	/* copy 2: 32 lines of 0xf0 bytes */
	0x20088100, 0x00000000, 0x0001a00c, 0x00000000, 0x0001d024, 0x00000100, 0x00000180, 0x000000f0, 0x00000020, 0x838680c0,
	0x20010004, 0x00000000, 0x20010005, 0x00013400, 0x20010006, 0x600d0003, 0x20010007, 0x00000002,	/* mark 3 */
	/* copy 3: 8 pages */
	0x20088100, 0x00000000, 0x00021000, 0x00000000, 0x0002a000, 0x00001000, 0x00001000, 0x00001000, 0x00000008, 0x838680c0,
	0x20010004, 0x00000000, 0x20010005, 0x00013500, 0x20010006, 0x600d0004, 0x20010007, 0x00000002,	/* mark 4 */
};

/* Entries 0x14..0x31 of the page table, the first word of each; 0 where the GPU shall find nothing. The last eight pages run backwards. */
static const mgp_u32 mgp_pages[30] = {
	0x00f40d01, 0,		/* 0x14 the job */
	0x00f40d21, 0,		/* 0x16 source 1 */
	0x00f40d41, 0,		/* 0x18 target 1 */
	0x00f40d61, 0x00f40d71, 0,	/* 0x1a source 2 */
	0x00f40d91, 0x00f40da1, 0x00f40db1, 0,	/* 0x1d target 2 */
	0x00f40e01, 0x00f40e11, 0x00f40e21, 0x00f40e31, 0x00f40e41, 0x00f40e51, 0x00f40e61, 0x00f40e71, 0,	/* 0x21 source 3 */
	0x00f40ef1, 0x00f40ee1, 0x00f40ed1, 0x00f40ec1, 0x00f40eb1, 0x00f40ea1, 0x00f40e91, 0x00f40e81,	/* 0x2a target 3 */
};

/*
 * What is filled in at an offset of the block, by README.md: the words below in the tables,
 * the runlist, the ring and the commands; zero in the rest of those pieces and in the
 * USERD; and everywhere else, sources and targets too, the word's own address, changed by a
 * constant. No two of those are equal, and their bits 1:0 are 0: the GPU would take none
 * of them for a valid page table entry.
 */
static inline __attribute__((always_inline)) mgp_u32 mgp_want(mgp_u32 at)
{
	mgp_u32 piece = at >> 16;

	switch (at) {
	/* instance block of the window */
	case 0x10200: return 0xf4020004;	/* the page directory, volatile */
	case 0x10208: return 0x08000fff;	/* last address, 128 MB */
	/* page directory */
	case 0x20004: return 0x00f40405;	/* entry 0: the page table, valid, volatile */
	/* page table, besides the USERD and mgp_pages[] */
	case 0x40088: return 0x00f40a01;	/* entry 17: the ring, valid */
	case 0x40090: return 0x00f40b01;	/* entry 18: the command */
	case 0x40098: return 0x00f40c01;	/* entry 19: the result page */
	/* instance block of channel 5 */
	case 0x80008: return 0xf4030a00;	/* its USERD; the high half at 0x8000c is 0, stock 4 */
	case 0x80010: return 0x0000face;	/* signature */
	case 0x80030: return 0x7ffff902;	/* retries of a semaphore wait: not used here */
	case 0x80048: return 0x00011000;	/* the ring in the window's addresses */
	case 0x8004c: return 0x00070000;	/* 2^7 entries */
	case 0x80084: return 0x20400000;	/* first command header */
	case 0x80094: return 0x30000001;	/* subdevice */
	case 0x8009c: return 0x00000100;	/* command format */
	case 0x800ac: return 0x0000001f;	/* target: software, no engine */
	case 0x800e8: return 0x00000005;	/* channel number */
	case 0x800f8: return 0x10003080;	/* time slice of the engine */
	case 0x800fc: return 0x10000010;	/* time slice of the PBDMA */
	case 0x80200: return 0xf4020004;	/* the page directory of the window */
	case 0x80208: return 0x08000fff;	/* last address */
	/* runlist, ring */
	case 0x90000: return 0x00000005;	/* channel 5 */
	case 0xa0000: return 0x00014000;	/* where the job is */
	case 0xa0004: return 0x00010000;	/* 64 words */
	case 0xa0008: return 0x00012000;	/* where the "job done" command is */
	case 0xa000c: return 0x00002800;	/* 10 words */
	/* the "job done" command: what its five methods, 0x10 to 0x20, are given */
	case 0xb000c: return 0x00013100;	/* 0x14: where to write; 0x10, the high half, is 0 */
	case 0xb0014: return 0x600dc0de;	/* 0x18: what to write */
	case 0xb001c: return 0x00000002;	/* 0x1c: release, after waiting for the engine; 0x20, interrupt, is 0 */
	}
	/* the header before each of these: one word for the method, whose number is counted in words here */
	if (at >= 0xb0000 && at < 0xb0028 && !(at & 4))
		return 0x20010004 + (at - 0xb0000) / 8;
	/* page table, entries 1..19: the second word of each, then the first of 1..16, the pages of the USERD */
	if (at >= 0x40008 && at < 0x400a0)
		return at & 4 ? 0x00000001 : 0x00f40301 + (at - 0x40008) * 2;
	/* entries 0x14..0x31: the second word is 1 where the first is valid */
	if (at >= 0x400a0 && at < 0x40190)
		return at & 4 ? mgp_pages[(at - 0x400a0) / 8] & 1 : mgp_pages[(at - 0x400a0) / 8];
	if (at >= 0xd0000 && at < 0xd0100)
		return mgp_job[(at - 0xd0000) / 4];
	if (piece >= 3 && piece < 8)		/* USERD, page table */
		return 0;
	if ((piece == 1 || piece == 2 || piece == 8 || piece == 11 || piece == 13) && !(at & 0xf000))
		return 0;			/* instance block, page directory, channel, command, job: a page each */
	if ((piece == 9 || piece == 10) && !(at & 0xfc00))
		return 0;			/* runlist, ring: 1 KB each */
	return (MGP_RAM + at) ^ 0xae53c5a4;
}

/* Where the word of a target comes from: an offset in the block, or 0 for a word that no copy writes. */
static inline __attribute__((always_inline)) mgp_u32 mgp_source(mgp_u32 at)
{
	mgp_u32 from;

	if (at >> 12 == 0xd4)			/* copy 1: a page */
		return at - 0x2000;
	if (at >> 15 == 0xe8000 >> 15)		/* copy 3: 8 pages; the first one the GPU sees is the last one here */
		return 0xe0000 | ((at ^ 0x7000) & 0x7fff);
	if (at - 0xd9000 < 0x3000)		/* copy 2: 32 lines of 0xf0 bytes, 0x180 apart here and 0x100 in the source */
		for (from = 0xd600c, at -= 0xd9024; from < 0xd800c; from += 0x100, at -= 0x180)
			if (at < 0xf0)
				return from + at;
	return 0;
}

/* What the block must hold: as filled in, or, if copied is not 0, with the targets as the three copies leave them. */
static inline __attribute__((always_inline)) mgp_u32 mgp_must(mgp_u32 at, unsigned int copied)
{
	mgp_u32 from = copied ? mgp_source(at) : 0;

	return from ? (MGP_RAM + from) ^ 0xae53c5a4 : mgp_want(at);
}

mgp_u32 mocha_ram_want(mgp_u32 at, unsigned int copied)
{
	return mgp_must(at, copied);
}

void mocha_ram_fill(void)
{
	mgp_u32 at;

	for (at = 0; at < MGP_RAM_SIZE; at += 4)
		MGP_REG(MGP_RAM + at) = mgp_want(at);
	MGP_DSB();
}

/* The offset of the first word from here on that is not what mocha_ram_want() says, or the size of the block. */
mgp_u32 mocha_ram_differs(mgp_u32 at, unsigned int copied)
{
	mgp_u32 must;

	for (at &= ~3u; at < MGP_RAM_SIZE; at += 4) {
		must = mgp_must(at, copied);	/* before the load: the loop then needs no stack */
		if (MGP_REG(MGP_RAM + at) != must)
			return at;
	}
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
		MGP_REG(0xf4030000) = 0;
		MGP_DSB();
		break;
	}
}

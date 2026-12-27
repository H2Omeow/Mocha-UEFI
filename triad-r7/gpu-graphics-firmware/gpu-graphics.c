// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha R7: the SoC side of the GK20A graphics firmware probe. WRITES POWER STATE, GK20A WORDS, THE MEMORIES OF TWO
 * PROCESSORS IN THE GPU AND 1 MB OF RAM.
 *
 * The power part, load table entries 0..46, the stores up to P3, Q1..Q9, L1 and S1..S3 are those of
 * ../gpu-first-command/gpu-command.c, with the same addresses and values. New: A1..A8, D1..D4, V1..V5, W1..W3 and
 * X1..X9, the ports through which the words are read back before the start, and what is looked at afterwards. None of
 * it is copied by hand: stock_sequence.py runs the stock code (MiPadLinux 8e2ed51f) on the firmware file of this
 * model, and stock-sequence.json is what it did; replay.py compares this file with it. The block of RAM is the one of
 * ../gpu-first-command without its channel: the window needs it, the firmware does not.
 *
 * NVIDIA's firmware is not in this file, and nowhere in this folder. build.py cuts five parts out of the stock file,
 * checks their hashes and puts them into mgp_firmware[] as they are. Nothing here takes it apart: its words are
 * summed up, stored and compared. An image with it stays on this computer (README.md).
 *
 * Freestanding: no calls, no external symbols. Every address is a constant here or an offset from one, taken from a
 * constant table or below 1 MB; those of A8 come from the firmware file and must lie in the graphics unit. Every
 * written value is a constant or a word of that file, except that a few stores keep the other bits of their register.
 * A caller chooses only which of the fixed operations runs.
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

/*
 * The parts A8, D1, D2, D3 and D4 of README.md, one behind the other, each filled up to whole words with 0. The file is
 * made by build.py and lies in its folder for temporary files.
 */
__asm__(
	"	.pushsection .rodata\n"
	"	.balign	4\n"
	"	.type	mgp_firmware, %object\n"
	"mgp_firmware:\n"
	"	.incbin	\"netb.bin\"\n"
	"	.size	mgp_firmware, . - mgp_firmware\n"
	"	.popsection\n");
extern const mgp_u32 mgp_firmware[7097];

/*
 * CRC-32, that of zlib: takes word n into the sum of the words before it. The caller starts with all bits set and
 * inverts the result.
 */
mgp_u32 mocha_firmware_sum(mgp_u32 sum, unsigned int n)
{
	unsigned int bit;

	if (n >= 7097)
		return 0;
	sum ^= mgp_firmware[n];
	for (bit = 0; bit < 32; ++bit)
		sum = sum & 1 ? sum >> 1 ^ 0xedb88320 : sum >> 1;
	return sum;
}

/* A8: store n of the list, an offset and a value for each. Nothing but the graphics unit is stored to: 0x400000 to 0x41ffff. */
void mocha_list_put(unsigned int n)
{
	mgp_u32 at;

	if (n >= 170)
		return;
	at = mgp_firmware[2 * n];
	if ((at & 0xfffe0003) == 0x00400000)
		MGP_REG(0x57000000 + at) = mgp_firmware[2 * n + 1];
}

/*
 * The ports to the memories of both processors: the first word of the part in mgp_firmware[], how many it has, how many
 * go through the port with the zeros behind them, and the port. 0x41a000 is the GPCCS of all GPCs at once, 0x502000 that
 * of GPC 0, and there is no other.
 */
static const mgp_u32 mgp_port[6][4] = {
	{ 340, 449, 449, 0x41a1c4 },	/* 0 D1 data of GPCCS */
	{ 789, 479, 479, 0x4091c4 },	/* 1 D2 data of FECS */
	{ 1268, 2015, 2112, 0x41a184 },	/* 2 D3 program of GPCCS: 32 blocks of 64 words, and one of zeros */
	{ 3283, 3814, 3904, 0x409184 },	/* 3 D4 program of FECS: 60 blocks, and one of zeros */
	{ 340, 449, 449, 0x5021c4 },	/* 4 D1, to read it back */
	{ 1268, 2015, 2112, 0x502184 },	/* 5 D3, to read it back */
};

/* The number of the block of 64 words that is stored next. Only programs have it: the port is the one behind theirs. */
void mocha_port_block(unsigned int port, unsigned int block)
{
	if (port == 2 && block < 33)
		MGP_REG(0x5741a188) = block;
	if (port == 3 && block < 61)
		MGP_REG(0x57409188) = block;
}

/*
 * Stores word n of a part, or a zero behind its end. The port goes on to the next place by itself, so the caller stores
 * 0, 1, 2 ... after the port was opened (mocha_gpu_poke() 80..83).
 */
void mocha_port_put(unsigned int port, unsigned int n)
{
	const mgp_u32 *p;

	if (port > 3)
		return;
	p = mgp_port[port];
	if (n < p[2])
		MGP_REG(0x57000000 + p[3]) = n < p[1] ? mgp_firmware[p[0] + n] : 0;
}

/*
 * Loads the next word from a port (mocha_gpu_poke() 84..89 has opened it) and says whether it is word n of the part:
 * 0 it is; if not, 1 it is 0, 2 all its bits are set, 3 an error word of the GPU, 4 the first word of the part, 5 the
 * one before word n, 6 the one behind it, 7 none of these. What it is does not leave this routine.
 */
unsigned int mocha_port_check(unsigned int port, unsigned int n)
{
	const mgp_u32 *p = mgp_port[port > 5 ? 0 : port], *at;
	mgp_u32 words, word;

	if (port > 5 || n >= p[2])
		return 8;
	word = MGP_REG(0x57000000 + p[3]);
	words = p[1];
	at = mgp_firmware + p[0] + n;
	__asm__("" : "+r" (at));		/* the compiler forgets how this was made: it then needs no stack */
	if (word == (n < words ? *at : 0))
		return 0;
	if (!word)
		return 1;
	if (word == 0xffffffff)
		return 2;
	if (word >> 20 == 0xbad)
		return 3;
	if (word == *(at - n))
		return 4;
	if (n && n <= words && word == at[-1])
		return 5;
	if (n + 1 < words && word == at[1])
		return 6;
	return 7;
}

/* GK20A BAR0 offsets that may be loaded. Some appear twice, so that each reading in observe.h is a run of entries. */
static const mgp_u32 mgp_word_at[131] = {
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
	/* 47..52: after N1 and P1..P3 */
	0x002254,		/* 47 fifo_bar1_base */
	0x400500,		/* 48 gr_gpfifo_ctl */
	0x400700, 0x40060c,	/* 49 gr_status, 50 gr_engine_status */
	0x400100, 0x400108,	/* 51 gr_intr, 52 gr_exception */
	/* 53..56: one round of the stock wait for the graphics unit */
	0x400700, 0x000200, 0x002640, 0x40060c,
	/* 57..73: an MMU fault; for each unit fifo_intr_mmu_fault_inst, _lo, _hi, _info */
	0x00259c,		/* 57 fifo_intr_mmu_fault_id */
	0x002800, 0x002804, 0x002808, 0x00280c,	/* 58..61 unit 0x00: graphics */
	0x002840, 0x002844, 0x002848, 0x00284c,	/* 62..65 unit 0x04: BAR1, the window */
	0x002870, 0x002874, 0x002878, 0x00287c,	/* 66..69 unit 0x07: HOST0, the command unit */
	0x002860, 0x002864, 0x002868, 0x00286c,	/* 70..73 unit 0x06: SCHED */
	/* 74..82: new in this step. 0x409000: FECS; 0x502000: GPCCS of GPC 0; 0x41a000: GPCCS of all GPCs, and there is one */
	0x404170,		/* 74 gr_fe_pwr_mode: bit 4 until a request is granted */
	0x409614,		/* 75 gr_fecs_ctxsw_reset_ctl */
	0x40910c, 0x41a10c,	/* 76 gr_fecs_dmactl, 77 gr_gpccs_dmactl: bits 2:1 while the memories are cleared */
	0x409620, 0x502620,	/* 78, 79 size of the code memory in bits 7:0, in blocks of 256 bytes */
	0x409108, 0x502108,	/* 80, 81 sizes of both memories: for the record */
	0x409800,		/* 82 gr_fecs_ctxsw_mailbox(0) */
	/* 83..107: the first look after the start; 83..86 again at the second */
	0x409100, 0x502100,	/* 83, 84 cpuctl: bit 4, the processor has halted */
	0x409c18,		/* 85 why FECS complains: bits 19:16 */
	0x400100, 0x40013c, 0x400144, 0x400108,	/* 86 gr_intr, 87 gr_intr_en, 88 gr_fecs_intr, 89 gr_exception */
	0x409b00, 0x409b04,	/* 90 gr_fecs_current_ctx, 91 gr_fecs_new_ctx */
	0x409800, 0x409804, 0x409808, 0x40980c, 0x409810, 0x409814, 0x409818, 0x40981c,	/* 92..99 mailboxes of FECS */
	0x502800, 0x502804, 0x502808, 0x50280c, 0x502810, 0x502814, 0x502818, 0x50281c,	/* 100..107 of GPCCS */
	/* 108..130: without an answer, what the stock code prints then (gk20a_fecs_dump_falcon_stats) */
	0x409080, 0x409100, 0x40904c, 0x409040, 0x409044, 0x409008, 0x40900c, 0x409018, 0x40901c, 0x409090, 0x409094,
	0x409800, 0x409804, 0x409808, 0x40980c, 0x409810, 0x409814, 0x409818, 0x40981c, 0x4090a4, 0x409050, 0x409054,
	0x40920c,		/* 130 gr_fecs_icd_rdata: what the debug port was asked for */
};

mgp_u32 mocha_gpu_word(unsigned int n)
{
	if (n < 131)
		return MGP_REG(0x57000000 + mgp_word_at[n]);
	return 0xdead0000u | n;
}

/*
 * The stores that are always the same: 0..54 as run on 2026-12-24 (../gpu-first-command/gpu-command.c). The stock code
 * derives P1 and P2 from the mc_enable word it finds, which must be 0xe031012c here: observe.h checks that first.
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
	case 46:	/* Q1 gr_gpfifo_ctl */
		MGP_REG(0x57400500) = 0;
		break;
	case 47:	/* Q2 gr_intr */
		MGP_REG(0x57400100) = 0;
		break;
	case 48:	/* Q3 gr_intr_en */
		MGP_REG(0x5740013c) = 0;
		break;
	case 49:	/* Q4 gr_exception */
		MGP_REG(0x57400108) = 0;
		break;
	case 50:	/* Q5 gr_exception_en */
		MGP_REG(0x57400138) = 0;
		break;
	case 51:	/* Q6 gr_exception1 */
		MGP_REG(0x57400118) = 0;
		break;
	case 52:	/* Q7 gr_exception1_en */
		MGP_REG(0x57400130) = 0;
		break;
	case 53:	/* Q8 gr_exception2 */
		MGP_REG(0x5740011c) = 0;
		break;
	case 54:	/* Q9 gr_exception2_en */
		MGP_REG(0x57400134) = 0;
		break;
	case 55:	/* A1 gr_intr: write 1 to clear */
		MGP_REG(0x57400100) = 0xffffffff;
		break;
	case 56:	/* A2 gr_intr_en */
		MGP_REG(0x5740013c) = 0xffffffff;
		break;
	case 57:	/* A3 gr_fe_pwr_mode: request, clocks always on */
		MGP_REG(0x57404170) = 0x00000012;
		break;
	case 58:	/* A4 gr_fecs_ctxsw_reset_ctl: in reset */
		MGP_REG(0x57409614) = 0x00000070;
		break;
	case 59:	/* A5 gr_fecs_ctxsw_reset_ctl: out of reset */
		MGP_REG(0x57409614) = 0x00000770;
		break;
	case 60:	/* A6 gr_fe_pwr_mode: request, clocks by themselves */
		MGP_REG(0x57404170) = 0x00000010;
		break;
	case 61:	/* A7 gr_scc_init: clear a small memory of the unit */
		MGP_REG(0x5740802c) = 0x00000001;
		break;
	case 62:	/* V1, W1, X1, X4, X7 gr_fecs_ctxsw_mailbox_clear(0): all bits */
		MGP_REG(0x57409840) = 0xffffffff;
		break;
	case 63:	/* V2 gr_gpccs_dmactl: needs no context */
		MGP_REG(0x5741a10c) = 0;
		break;
	case 64:	/* V3 gr_fecs_dmactl: needs no context */
		MGP_REG(0x5740910c) = 0;
		break;
	case 65:	/* V4 gr_gpccs_cpuctl: START GPCCS */
		MGP_REG(0x5741a100) = 0x00000002;
		break;
	case 66:	/* V5 gr_fecs_cpuctl: START FECS */
		MGP_REG(0x57409100) = 0x00000002;
		break;
	case 67:	/* W2 gr_fecs_method_data: the longest time */
		MGP_REG(0x57409500) = 0x7fffffff;
		break;
	case 68:	/* W3 gr_fecs_method_push: set the watchdog; no answer */
		MGP_REG(0x57409504) = 0x00000021;
		break;
	case 69:	/* X2, X5, X8 gr_fecs_method_data: nothing */
		MGP_REG(0x57409500) = 0;
		break;
	case 70:	/* X3 gr_fecs_method_push: how big is a graphics context */
		MGP_REG(0x57409504) = 0x00000010;
		break;
	case 71:	/* X6 gr_fecs_method_push: how big is the zcull state */
		MGP_REG(0x57409504) = 0x00000016;
		break;
	case 72:	/* X9 gr_fecs_method_push: how big is the state of the counters */
		MGP_REG(0x57409504) = 0x00000025;
		break;
	case 73:	/* debug port gr_fecs_icd_cmd: inside registers of FECS, one after the other */
		MGP_REG(0x57409200) = 0x00001608;
		break;
	case 74:
		MGP_REG(0x57409200) = 0x00001708;
		break;
	case 75:
		MGP_REG(0x57409200) = 0x00001808;
		break;
	case 76:
		MGP_REG(0x57409200) = 0x00001b08;
		break;
	case 77:
		MGP_REG(0x57409200) = 0x00001c08;
		break;
	case 78:	/* its program counter */
		MGP_REG(0x57409200) = 0x00001508;
		break;
	case 79:	/* its stack pointer */
		MGP_REG(0x57409200) = 0x00001408;
		break;
	/* the ports, from place 0 on: 0x01000000 goes on after every store, 0x02000000 after every load */
	case 80:	/* D1 */
		MGP_REG(0x5741a1c0) = 0x01000000;
		break;
	case 81:	/* D2 */
		MGP_REG(0x574091c0) = 0x01000000;
		break;
	case 82:	/* D3 */
		MGP_REG(0x5741a180) = 0x01000000;
		break;
	case 83:	/* D4 */
		MGP_REG(0x57409180) = 0x01000000;
		break;
	case 84:	/* D1 back by the address of all GPCs */
		MGP_REG(0x5741a1c0) = 0x02000000;
		break;
	case 85:	/* D2 back */
		MGP_REG(0x574091c0) = 0x02000000;
		break;
	case 86:	/* D3 back by the address of all GPCs */
		MGP_REG(0x5741a180) = 0x02000000;
		break;
	case 87:	/* D4 back */
		MGP_REG(0x57409180) = 0x02000000;
		break;
	case 88:	/* D1 back */
		MGP_REG(0x575021c0) = 0x02000000;
		break;
	case 89:	/* D3 back */
		MGP_REG(0x57502180) = 0x02000000;
		break;
	}
}

/* The one word of the window that is used: that of the stock self-test, the first of the USERD. */
mgp_u32 mocha_window_get(unsigned int n)
{
	if (n == 0)
		return MGP_REG(0x58001000);
	return 0xdead0000u | n;
}

/* The only stores through the window: the two of the stock self-test. */
void mocha_window_put(unsigned int op)
{
	switch (op) {
	case 0:	/* B3 */
		MGP_REG(0x58001000) = 0x55;
		break;
	case 1:	/* B5 */
		MGP_REG(0x58001000) = 0;
		break;
	}
}

/*
 * What must be at an offset of the block, before and after: the words below in the tables, zero in the rest of those
 * pieces and in the USERD, and everywhere else the word's own address, changed by a constant. No two of those are
 * equal, and their bits 1:0 are 0: the GPU would take none of them for a valid page table entry.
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
	}
	/* page table, entries 1..16, the pages of the USERD: the second word of each, then the first */
	if (at >= 0x40008 && at < 0x40088)
		return at & 4 ? 0x00000001 : 0x00f40301 + (at - 0x40008) * 2;
	if (piece >= 3 && piece < 8)		/* USERD, page table */
		return 0;
	if ((piece == 1 || piece == 2) && !(at & 0xf000))
		return 0;			/* instance block, page directory: a page each */
	return (MGP_RAM + at) ^ 0xae53c5a4;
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
	mgp_u32 want;

	for (at &= ~3u; at < MGP_RAM_SIZE; at += 4) {
		want = mgp_want(at);		/* before the load: the loop then needs no stack */
		if (MGP_REG(MGP_RAM + at) != want)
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

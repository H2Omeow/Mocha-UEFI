/* SPDX-License-Identifier: GPL-2.0 */
/*
 * The graphics unit: its firmware, its setup, its complaints.
 *
 * The firmware is NVIDIA's own file out of the tablet's Android (NETB_img.bin). It is taken as it is, by size and
 * checksum, and nothing in here says what is inside. Loading and starting it, up to the three sizes, has run on the board
 * (../../gpu-graphics-firmware). The setup after it follows gk20a_init_gr_setup_hw() of the stock gr_gk20a.c and what that
 * calls, written out for the one GPC with one TPC and the one memory partition of this chip; ../test/stock.py runs both on
 * the host and compares every register access.
 */
#include "regs.h"

#define FILE_BYTES	54913u
#define FILE_CRC	0xf31444aau
#define IDLE_US		3000000u		/* stock: gr_idle_timeout_default */
#define SCRUB_US	2000u			/* stock: both memories of a processor are cleared by then */
#define READ_NEXT	(1u << 25)		/* the port goes on to the next word after a read */

/* sizes that the stock driver works out from the headers and from "one TPC" */
#define BUNDLE_UNITS	gr_scc_bundle_cb_size_div_256b__prod_v()		/* of 256 bytes */
#define POOL_BYTES	(gr_scc_pagepool_total_pages_hwmax_value_v() * gr_scc_pagepool_total_pages_byte_granularity_v())
#define BETA		gr_gpc0_ppc0_cbm_cfg_size_default_v()			/* of 32 bytes: attributes */
#define ALPHA		gr_gpc0_ppc0_cbm_cfg2_size_default_v()
#define ALPHA_MOST	(ALPHA + (ALPHA >> 1))
#define CB_UNIT		gr_gpc0_ppc0_cbm_cfg_size_granularity_v()
#define ACCESS_BYTES	(512u << 10)
#define GOLDEN_BYTES	(64u << 10)		/* the firmware asks for 60,160 */

/* ------------------------------------------------------------------ the file */

static u32 bytes4(const u8 *p, u32 left)
{
	u32 v = 0, i;

	for (i = 0; i < 4 && i < left; ++i)
		v |= (u32)p[i] << (8 * i);
	return v;
}

/* Word i of a part. The parts begin at any byte, and what the last word of one lacks is zero. */
static u32 item(const struct gk20a *g, const struct gk_list *l, u32 i)
{
	return bytes4(g->firmware + l->at + 4 * i, l->bytes - 4 * i);
}

static u32 crc32(const u8 *p, u32 bytes)
{
	u32 crc = ~0u, i;

	while (bytes--) {
		crc ^= *p++;
		for (i = 0; i < 8; ++i)
			crc = crc >> 1 ^ (crc & 1 ? 0xedb88320u : 0);
	}
	return ~crc;
}

/* Finds the parts: a number, a length and a place for each (stock: gr_ctx_gk20a.c). */
int gk_netlist(struct gk20a *g)
{
	const struct { struct gk_list *list; u32 words; } part[8] = {
		{ &g->data[0], 1 }, { &g->code[0], 1 }, { &g->data[1], 1 }, { &g->code[1], 1 },
		{ &g->bundles, 2 }, { &g->contexts, 3 }, { &g->others, 2 }, { &g->methods, 2 },
	};
	u32 i, id, parts, found = 0;
	struct gk_list *l;
	const u8 *p;

	if (!g->firmware || g->firmware_bytes != FILE_BYTES || crc32(g->firmware, FILE_BYTES) != FILE_CRC)
		return GK_FIRMWARE;
	parts = bytes4(g->firmware + 4, 4);
	for (i = 0; i < parts && 20 + 12 * i <= FILE_BYTES; ++i) {
		p = g->firmware + 8 + 12 * i;
		id = bytes4(p, 4);
		if (id >= 8)
			continue;
		l = part[id].list;
		l->bytes = bytes4(p + 4, 4);
		l->at = bytes4(p + 8, 4);
		if (l->at > FILE_BYTES || l->bytes > FILE_BYTES - l->at)
			return GK_FIRMWARE;
		l->count = (l->bytes + 4 * part[id].words - 1) / (4 * part[id].words);
		found |= 1u << id;
	}
	return found == 0xff ? GK_OK : GK_FIRMWARE;
}

/* ------------------------------------------------------------------ memory, once */

int gk_gr_prepare(struct gk20a *g)
{
	/* registers that a context may write through the firmware (stock: wl_addr_gk20a) */
	static const u32 allowed[] = { 0x404468, 0x408944, 0x418800, 0x419a04, 0x419a08, 0x419e10, 0x419f78 };
	u32 i;
	int e;

	e = gk_take(g, &g->bundle, BUNDLE_UNITS * gr_scc_bundle_cb_size_div_256b_byte_granularity_v(), GK_CACHED);
	if (!e)
		e = gk_take(g, &g->pool, POOL_BYTES, GK_CACHED);
	if (!e)
		e = gk_take(g, &g->attribute, (BETA + ALPHA_MOST) * CB_UNIT, GK_CACHED);
	if (!e)
		e = gk_take(g, &g->golden, GOLDEN_BYTES, GK_READ_WRITE);
	if (!e)
		e = gk_take(g, &g->access_map, ACCESS_BYTES, GK_READ_WRITE);
	if (!e)
		e = gk_take(g, &g->debug, 8192, GK_NOT_MAPPED);
	if (e)
		return e;
	for (i = 0; i < sizeof(allowed) / sizeof(allowed[0]); ++i)
		g->access_map.cpu[allowed[i] >> 7] |= 1u << (allowed[i] >> 2 & 31);	/* one bit a register */
	gk_barrier(g);
	return GK_OK;
}

/* ------------------------------------------------------------------ waiting */

/* The unit has nothing to do and no change of context is under way. */
int gk_gr_idle(struct gk20a *g, u32 us)
{
	u64 end = gk_now(g) + us;
	u32 v[4], step = 2;
	int late;

	for (;;) {
		late = gk_now(g) >= end;
		v[0] = gk_rd(g, gr_status_r());		/* stock: reading it brings the next two up to date */
		v[1] = gk_rd(g, mc_enable_r());
		v[2] = gk_rd(g, fifo_engine_status_r(0));
		v[3] = gk_rd(g, gr_engine_status_r());
		if (gk_bad(v[0]) || gk_bad(v[1]) || gk_bad(v[2]) || gk_bad(v[3])) {
			gk_say(g, "BADG", v[0], v[3]);
			return GK_REGISTER;
		}
		if (!(v[1] & mc_enable_pgraph_enabled_f()) ||
		    (!(v[2] & fifo_engine_status_ctxsw_in_progress_f()) && !(v[3] & gr_engine_status_value_busy_f())))
			return GK_OK;
		if (late) {
			gk_say(g, "BUSY", v[2], v[3]);
			return GK_TIMEOUT;
		}
		if (g->os.stop(g->os.context))
			return GK_STOPPED;
		gk_wait(g, step);
		if (step < 100)
			step += step;
	}
}

/* Its first stage has taken what it was given. */
int gk_gr_fe_idle(struct gk20a *g, u32 us)
{
	return gk_poll(g, gr_status_r(), 1u << 1 | 1u << 2 | 1u << 21, 0, us);
}

/* ------------------------------------------------------------------ the firmware */

/* What stock prints when the firmware does not answer: 22 registers, then through the debug port five more, and four times
 * where the program is and its stack. Numbers of that processor only, nothing of the program. */
static void dump(struct gk20a *g)
{
	static const unsigned short at[] = {
		0x080, 0x100, 0x04c, 0x040, 0x044, 0x008, 0x00c, 0x018, 0x01c, 0x090, 0x094,
		0x800, 0x804, 0x808, 0x80c, 0x810, 0x814, 0x818, 0x81c, 0x0a4, 0x050, 0x054,
	};
	static const u8 inside[] = { 16, 17, 18, 27, 28, 21, 20, 21, 20, 21, 20, 21, 20 };
	u32 i, n = 0;

	for (i = 0; i < sizeof(at) / sizeof(at[0]); ++i)
		g->dump[n++] = gk_rd(g, gr_fecs_os_r() - 0x80 + at[i]);
	for (i = 0; i < sizeof(inside); ++i) {
		gk_wr(g, gr_fecs_icd_cmd_r(), gr_fecs_icd_cmd_opc_rreg_f() | gr_fecs_icd_cmd_idx_f(inside[i]));
		g->dump[n++] = gk_rd(g, gr_fecs_icd_rdata_r());
	}
	g->dumped = n;
}

/* One question to the firmware. It answers in its first mailbox: any of the bits "ok", or any of "fail". */
int gk_gr_method(struct gk20a *g, u32 method, u32 data, u32 *answer, u32 clear, u32 ok, u32 fail, u32 us)
{
	u64 end;
	u32 v, step = 2;
	int late;

	gk_wr(g, gr_fecs_ctxsw_mailbox_clear_r(0), gr_fecs_ctxsw_mailbox_clear_value_f(clear));
	gk_wr(g, gr_fecs_method_data_r(), data);
	gk_wr(g, gr_fecs_method_push_r(), gr_fecs_method_push_adr_f(method));
	for (end = gk_now(g) + us;;) {
		late = gk_now(g) >= end;
		v = gk_rd(g, gr_fecs_ctxsw_mailbox_r(0));
		if (gk_bad(v)) {
			gk_say(g, "BADM", method, v);
			return GK_REGISTER;
		}
		if (!(v & fail) && (v & ok)) {
			if (answer)
				*answer = v;
			return GK_OK;
		}
		if ((v & fail) || late) {
			gk_say(g, "NOAN", method, v);
			dump(g);
			return GK_FIRMWARE;
		}
		if (g->os.stop(g->os.context))
			return GK_STOPPED;
		gk_wait(g, step);
		if (step < 20)
			step += 2;
	}
}

/* A1 to A8: out of reset, the first list of registers, then the unit has cleared its processors' memories. */
static int reset_unit(struct gk20a *g)
{
	const u32 reset = gr_fecs_ctxsw_reset_ctl_sys_engine_reset_disabled_f() |
			  gr_fecs_ctxsw_reset_ctl_gpc_engine_reset_disabled_f() |
			  gr_fecs_ctxsw_reset_ctl_be_engine_reset_disabled_f();
	const u32 scrub = gr_fecs_dmactl_imem_scrubbing_m() | gr_fecs_dmactl_dmem_scrubbing_m();
	u32 i;
	int e;

	gk_wr(g, gr_intr_r(), 0xffffffff);
	gk_wr(g, gr_intr_en_r(), 0xffffffff);
	gk_wr(g, gr_fe_pwr_mode_r(), gr_fe_pwr_mode_req_send_f() | gr_fe_pwr_mode_mode_force_on_f());
	e = gk_poll(g, gr_fe_pwr_mode_r(), gr_fe_pwr_mode_req_send_f(), 0, SCRUB_US);
	if (e)
		return e;
	gk_wr(g, gr_fecs_ctxsw_reset_ctl_r(), reset);
	gk_rd(g, gr_fecs_ctxsw_reset_ctl_r());
	gk_wait(g, 20);
	gk_wr(g, gr_fecs_ctxsw_reset_ctl_r(), reset | gr_fecs_ctxsw_reset_ctl_sys_context_reset_disabled_f() |
	      gr_fecs_ctxsw_reset_ctl_gpc_context_reset_disabled_f() | gr_fecs_ctxsw_reset_ctl_be_context_reset_disabled_f());
	gk_rd(g, gr_fecs_ctxsw_reset_ctl_r());
	gk_wait(g, 20);
	gk_wr(g, gr_fe_pwr_mode_r(), gr_fe_pwr_mode_req_send_f() | gr_fe_pwr_mode_mode_auto_f());
	e = gk_poll(g, gr_fe_pwr_mode_r(), gr_fe_pwr_mode_req_send_f(), 0, SCRUB_US);
	if (e)
		return e;
	gk_wr(g, gr_scc_init_r(), gr_scc_init_ram_trigger_f());
	for (i = 0; i < g->others.count; ++i)
		gk_wr(g, item(g, &g->others, 2 * i), item(g, &g->others, 2 * i + 1));
	e = gk_poll(g, gr_fecs_dmactl_r(), scrub, 0, SCRUB_US);
	if (!e)
		e = gk_poll(g, gr_gpccs_dmactl_r(), scrub, 0, SCRUB_US);
	return e ? e : gk_gr_idle(g, IDLE_US);
}

/* A processor's two memories are filled word by word through ports: one register says where and how, the next takes the
 * words, and for code a third the number of the block. The rest of the last block and one more, if there is room, become
 * zero, as stock does it. */
static void load(struct gk20a *g, u32 port, const struct gk_list *l, u32 words, int code)
{
	u32 i;

	gk_wr(g, port, gr_fecs_imemc_aincw_f(1));
	for (i = 0; i < words; ++i) {
		if (code && !(i & 63))
			gk_wr(g, port + 8, gr_fecs_imemt_tag_f(i >> 6));
		gk_wr(g, port + 4, i < l->count ? item(g, l, i) : 0);
	}
}

/* And back again: every word has to be there before anything is started. */
static int check(struct gk20a *g, u32 port, const struct gk_list *l, u32 words)
{
	u32 i, wrong = 0;

	gk_wr(g, port, READ_NEXT);
	for (i = 0; i < words; ++i)
		if (gk_rd(g, port + 4) != (i < l->count ? item(g, l, i) : 0) && !wrong++)
			gk_say(g, "DIFF", port, i);
	if (wrong)
		gk_say(g, "WRNG", port, wrong);
	return wrong ? GK_FIRMWARE : GK_OK;
}

static u32 code_words(const struct gk_list *l, u32 blocks)
{
	u32 most = l->count / 64 + 2;

	return 64 * (most < blocks ? most : blocks);
}

static int firmware(struct gk20a *g)
{
	const u32 gpc0 = proj_gpc_base_v() - proj_gpc_shared_base_v();	/* from "all GPCs" to the first */
	u32 room[2], words[2];
	int i, e = GK_OK;

	room[0] = gr_fecs_cfg_imem_sz_v(gk_rd(g, gr_fecs_cfg_r()));	/* blocks of 256 bytes */
	room[1] = gr_gpc0_cfg_imem_sz_v(gk_rd(g, gr_gpc0_cfg_r()));
	gk_say(g, "ROOM", room[0], room[1]);
	for (i = 0; i < 2; ++i) {
		if (room[i] * 64 < g->code[i].count || room[i] > 255)
			return GK_FIRMWARE;
		words[i] = code_words(&g->code[i], room[i]);
	}
	load(g, gr_gpccs_dmemc_r(0), &g->data[1], g->data[1].count, 0);
	load(g, gr_fecs_dmemc_r(0), &g->data[0], g->data[0].count, 0);
	load(g, gr_gpccs_imemc_r(0), &g->code[1], words[1], 1);
	load(g, gr_fecs_imemc_r(0), &g->code[0], words[0], 1);
	e = check(g, gr_gpccs_dmemc_r(0) + gpc0, &g->data[1], g->data[1].count);
	if (!e)
		e = check(g, gr_fecs_dmemc_r(0), &g->data[0], g->data[0].count);
	if (!e)
		e = check(g, gr_gpccs_imemc_r(0) + gpc0, &g->code[1], words[1]);
	if (!e)
		e = check(g, gr_fecs_imemc_r(0), &g->code[0], words[0]);
	if (e)
		return e;

	gk_wr(g, gr_fecs_ctxsw_mailbox_clear_r(0), 0xffffffff);
	gk_wr(g, gr_gpccs_dmactl_r(), gr_gpccs_dmactl_require_ctx_f(0));
	gk_wr(g, gr_fecs_dmactl_r(), gr_fecs_dmactl_require_ctx_f(0));
	g->ready_us = (u32)gk_now(g);
	gk_wr(g, gr_gpccs_cpuctl_r(), gr_gpccs_cpuctl_startcpu_f(1));
	gk_wr(g, gr_fecs_cpuctl_r(), gr_fecs_cpuctl_startcpu_f(1));
	e = gk_poll(g, gr_fecs_ctxsw_mailbox_r(0), 0xffffffff, 1, IDLE_US);	/* "ready"; 8.8 ms on the board */
	g->ready_us = (u32)gk_now(g) - g->ready_us;
	if (e) {
		dump(g);
		return e == GK_TIMEOUT ? GK_FIRMWARE : e;
	}
	gk_wr(g, gr_fecs_ctxsw_mailbox_clear_r(0), 0xffffffff);
	gk_wr(g, gr_fecs_method_data_r(), 0x7fffffff);
	gk_wr(g, gr_fecs_method_push_r(), gr_fecs_method_push_adr_set_watchdog_timeout_f());

	e = gk_gr_method(g, gr_fecs_method_push_adr_discover_image_size_v(), 0, &g->image_bytes, ~0u, ~0u, 0, IDLE_US);
	if (!e)
		e = gk_gr_method(g, gr_fecs_method_push_adr_discover_zcull_image_size_v(), 0, &g->zcull_bytes, ~0u, ~0u, 0,
				 IDLE_US);
	if (!e)
		e = gk_gr_method(g, gr_fecs_method_push_adr_discover_pm_image_size_v(), 0, &g->counter_bytes, ~0u, ~0u, 0,
				 IDLE_US);
	gk_say(g, "SIZE", g->image_bytes, g->zcull_bytes);
	if (!e && (g->image_bytes > g->golden.bytes || g->image_bytes < 2 * ctxsw_prog_fecs_header_v() || (g->image_bytes & 3)))
		e = GK_FIRMWARE;
	return e;
}

/* ------------------------------------------------------------------ the setup */

/* This code is written for the Tegra K1 as it is: one GPC, one TPC, one PES, one memory partition. */
static int count_units(struct gk20a *g)
{
	u32 gpcs = pri_ringmaster_enum_gpc_count_v(gk_rd(g, pri_ringmaster_enum_gpc_r()));
	u32 fs = gk_rd(g, gr_gpc0_fs_gpc_r());
	u32 pes = gr_gpc0_gpm_pd_pes_tpc_id_mask_mask_v(gk_rd(g, gr_gpc0_gpm_pd_pes_tpc_id_mask_r(0)));

	g->fbps = pri_ringmaster_enum_fbp_count_v(gk_rd(g, pri_ringmaster_enum_fbp_r()));
	g->zculls = gr_gpc0_fs_gpc_num_available_zculls_v(fs);
	gk_say(g, "UNIT", gpcs << 24 | g->fbps << 16 | pes, fs);
	return gpcs == 1 && g->fbps == 1 && gr_gpc0_fs_gpc_num_available_tpcs_v(fs) == 1 && pes == 1 && g->zculls ? GK_OK : GK_UNITS;
}

static void put_all(struct gk20a *g, const struct gk_pair *l, u32 count)
{
	u32 i;

	for (i = 0; i < count; ++i)
		gk_wr(g, l[i].r, l[i].v);
}

/* The clock of an engine stops by itself after 1024 quiet cycles. */
static void engine_gate(struct gk20a *g, u32 engine)
{
	gk_mask(g, therm_gate_ctrl_r(engine),
		therm_gate_ctrl_eng_clk_m() | therm_gate_ctrl_eng_idle_filt_exp_m() | therm_gate_ctrl_eng_idle_filt_mant_m(),
		therm_gate_ctrl_eng_clk_auto_f() | therm_gate_ctrl_eng_idle_filt_exp_f(9) | therm_gate_ctrl_eng_idle_filt_mant_f(2));
	gk_mask(g, therm_fecs_idle_filter_r(), therm_fecs_idle_filter_value_m(), 0);
	gk_mask(g, therm_hubmmu_idle_filter_r(), therm_hubmmu_idle_filter_value_m(), 0);
}

/* Which errors of the shader processor are reported: all that stock asks for, or none. */
static void shader_errors(struct gk20a *g, int on)
{
	gk_wr(g, gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_r(), !on ? 0 :
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_stack_error_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_api_stack_error_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_ret_empty_stack_error_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_pc_wrap_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_misaligned_pc_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_pc_overflow_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_misaligned_immc_addr_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_misaligned_reg_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_illegal_instr_encoding_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_illegal_sph_instr_combo_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_illegal_instr_param_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_invalid_const_addr_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_oor_reg_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_oor_addr_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_misaligned_addr_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_invalid_addr_space_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_illegal_instr_param2_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_invalid_const_addr_ldc_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_geometry_sm_error_report_f() |
	      gr_gpcs_tpcs_sm_hww_warp_esr_report_mask_divergent_report_f());
	gk_wr(g, gr_gpcs_tpcs_sm_hww_global_esr_report_mask_r(), !on ? 0 :
	      gr_gpcs_tpcs_sm_hww_global_esr_report_mask_sm_to_sm_fault_report_f() |
	      gr_gpcs_tpcs_sm_hww_global_esr_report_mask_l1_error_report_f() |
	      gr_gpcs_tpcs_sm_hww_global_esr_report_mask_multiple_warp_errors_report_f() |
	      gr_gpcs_tpcs_sm_hww_global_esr_report_mask_physical_stack_overflow_error_report_f() |
	      gr_gpcs_tpcs_sm_hww_global_esr_report_mask_bpt_int_report_f() |
	      gr_gpcs_tpcs_sm_hww_global_esr_report_mask_bpt_pause_report_f() |
	      gr_gpcs_tpcs_sm_hww_global_esr_report_mask_single_step_complete_report_f());
}

/* Everything that can go wrong inside the unit is reported. */
static void errors_on(struct gk20a *g)
{
	gk_wr(g, gr_fe_hww_esr_r(), gr_fe_hww_esr_en_enable_f() | gr_fe_hww_esr_reset_active_f());
	gk_wr(g, gr_memfmt_hww_esr_r(), gr_memfmt_hww_esr_en_enable_f() | gr_memfmt_hww_esr_reset_active_f());
	gk_wr(g, gr_scc_hww_esr_r(), gr_scc_hww_esr_en_enable_f() | gr_scc_hww_esr_reset_active_f());
	gk_wr(g, gr_mme_hww_esr_r(), gr_mme_hww_esr_en_enable_f() | gr_mme_hww_esr_reset_active_f());
	gk_wr(g, gr_pd_hww_esr_r(), gr_pd_hww_esr_en_enable_f() | gr_pd_hww_esr_reset_active_f());
	gk_wr(g, gr_sked_hww_esr_r(), gr_sked_hww_esr_reset_active_f());
	gk_wr(g, gr_ds_hww_esr_r(), gr_ds_hww_esr_en_enabled_f() | gr_ds_hww_esr_reset_task_f());
	gk_wr(g, gr_ds_hww_report_mask_r(), 0x00ffffff);		/* sph0 to sph23 */
	shader_errors(g, 1);
	gk_wr(g, gr_gpc0_tpc0_tpccs_tpc_exception_en_r(), gr_gpc0_tpc0_tpccs_tpc_exception_en_sm_enabled_f());
	gk_wr(g, gr_gpc0_gpccs_gpc_exception_en_r(), gr_gpc0_gpccs_gpc_exception_en_tpc_0_enabled_f());
	gk_wr(g, gr_exception_r(), 0xffffffff);
	gk_wr(g, gr_exception_en_r(), 0xffffffff);
	gk_wr(g, gr_exception1_r(), 0xffffffff);
	gk_wr(g, gr_exception1_en_r(), 0xffffffff);
	gk_wr(g, gr_exception2_r(), 0xffffffff);
	gk_wr(g, gr_exception2_en_r(), 0xffffffff);
}

/* How the attribute buffer is shared between its two uses, and that they take turns. */
static void buffers(struct gk20a *g)
{
	u32 r[6], i;
	const struct gk_pair turn[6] = {		/* stock: gr_gk20a_commit_global_timeslice */
		{ gr_gpcs_gpm_pd_cfg_r(), gr_gpcs_gpm_pd_cfg_timeslice_mode_enable_f() },
		{ gr_gpcs_tpcs_pe_vaf_r(), gr_gpcs_tpcs_pe_vaf_fast_mode_switch_true_f() },
		{ gr_gpcs_tpcs_pes_vsc_vpc_r(), gr_gpcs_tpcs_pes_vsc_vpc_fast_mode_switch_true_f() },
		{ gr_pd_ab_dist_cfg0_r(), gr_pd_ab_dist_cfg0_timeslice_enable_en_f() },
		{ gr_ds_debug_r(), gr_ds_debug_timeslice_mode_enable_f() },
		{ gr_gpcs_tpcs_mpc_vtg_debug_r(), gr_gpcs_tpcs_mpc_vtg_debug_timeslice_mode_enabled_f() },
	};

	gk_wr(g, gr_ds_tga_constraintlogic_r(), gr_ds_tga_constraintlogic_beta_cbsize_f(BETA) |
	      gr_ds_tga_constraintlogic_alpha_cbsize_f(ALPHA));
	gk_wr(g, gr_pd_ab_dist_cfg1_r(), gr_pd_ab_dist_cfg1_max_output_f(ALPHA * CB_UNIT / gr_pd_ab_dist_cfg1_max_output_granularity_v()) |
	      gr_pd_ab_dist_cfg1_max_batches_init_f());
	gk_wr(g, gr_gpc0_ppc0_cbm_cfg_r(), gr_gpc0_ppc0_cbm_cfg_timeslice_mode_f(gr_gpcs_ppcs_cbm_cfg_timeslice_mode_enable_v()) |
	      gr_gpc0_ppc0_cbm_cfg_start_offset_f(0) | gr_gpc0_ppc0_cbm_cfg_size_f(BETA));
	gk_wr(g, gr_gpc0_ppc0_cbm_cfg2_r(), gr_gpc0_ppc0_cbm_cfg2_start_offset_f(BETA) | gr_gpc0_ppc0_cbm_cfg2_size_f(ALPHA));
	for (i = 0; i < 6; ++i)
		r[i] = gk_rd(g, turn[i].r);
	for (i = 0; i < 6; ++i)
		gk_wr(g, turn[i].r, r[i] | turn[i].v);
}

/* The six words of a map of screen tiles to GPCs: with one GPC all of them are its number, 0. */
static void map(struct gk20a *g, u32 r)
{
	u32 i;

	for (i = 0; i < 6; ++i)
		gk_wr(g, r + 4 * i, 0);
}

/* Which units there are: one of each (stock: gr_gk20a_ctx_state_floorsweep and what it calls). */
static void units(struct gk20a *g)
{
	u32 i;

	gk_wr(g, gr_gpc0_tpc0_sm_cfg_r(), 0);				/* number 0 for the one there is */
	gk_wr(g, gr_gpc0_tpc0_l1c_cfg_smid_r(), 0);
	gk_wr(g, gr_gpc0_gpm_pd_sm_id_r(0), 0);
	gk_wr(g, gr_gpc0_tpc0_pe_cfg_smid_r(), 0);
	gk_wr(g, gr_gpc0_gpm_pd_active_tpcs_r(), gr_gpc0_gpm_pd_active_tpcs_num_f(1));
	gk_wr(g, gr_gpc0_gpm_sd_active_tpcs_r(), gr_gpc0_gpm_sd_active_tpcs_num_f(1));
	for (i = 0; i < gr_pd_num_tpc_per_gpc__size_1_v(); ++i) {	/* stock: the last three repeat the first */
		gk_wr(g, gr_pd_num_tpc_per_gpc_r(i), gr_pd_num_tpc_per_gpc_count0_f(1));
		gk_wr(g, gr_ds_num_tpc_per_gpc_r(i), gr_pd_num_tpc_per_gpc_count0_f(1));
	}

	gk_wr(g, gr_crstr_map_table_cfg_r(), gr_crstr_map_table_cfg_row_offset_f(1) | gr_crstr_map_table_cfg_num_entries_f(1));
	map(g, gr_crstr_gpc_map0_r());
	gk_wr(g, gr_ppcs_wwdx_map_table_cfg_r(), gr_ppcs_wwdx_map_table_cfg_row_offset_f(1) |
	      gr_ppcs_wwdx_map_table_cfg_num_entries_f(1) | gr_ppcs_wwdx_map_table_cfg_normalized_num_entries_f(16) |
	      gr_ppcs_wwdx_map_table_cfg_normalized_shift_value_f(4) | gr_ppcs_wwdx_map_table_cfg_coeff5_mod_value_f(0));
	gk_wr(g, gr_ppcs_wwdx_map_table_cfg2_r(), 0);
	map(g, gr_ppcs_wwdx_map_gpc_map0_r());
	gk_wr(g, gr_rstr2d_map_table_cfg_r(), gr_rstr2d_map_table_cfg_row_offset_f(1) | gr_rstr2d_map_table_cfg_num_entries_f(1));
	map(g, gr_rstr2d_gpc_map0_r());

	for (i = 0; i < 32; ++i) {					/* the one TPC takes both kinds of work */
		gk_wr(g, gr_pd_alpha_ratio_table_r(8 * i), gr_pd_alpha_ratio_table_gpc_4n0_mask_f(1));
		gk_wr(g, gr_pd_beta_ratio_table_r(8 * i), 0);
	}
	gk_mask(g, ltc_ltcs_ltss_tstg_set_mgmt_r(), ltc_ltcs_ltss_tstg_set_mgmt_max_ways_evict_last_f(~0u),
		ltc_ltcs_ltss_tstg_set_mgmt_max_ways_evict_last_f(9));
	for (i = 0; i < gr_pd_dist_skip_table__size_1_v(); ++i)
		gk_wr(g, gr_pd_dist_skip_table_r(i), 0);
	gk_wr(g, gr_cwd_fs_r(), gr_cwd_fs_num_gpcs_f(1) | gr_cwd_fs_num_tpcs_f(1));
	gk_wr(g, gr_bes_zrop_settings_r(), gr_bes_zrop_settings_num_active_fbps_f(1));
	gk_wr(g, gr_bes_crop_settings_r(), gr_bes_crop_settings_num_active_fbps_f(1));
	gk_mask(g, gr_gpc0_tpc0_l1c_dbg_r(), 0, gr_gpc0_tpc0_l1c_dbg_cya15_en_f());
}

static int setup(struct gk20a *g)
{
	const u32 rcp = gr_gpc0_zcull_sm_num_rcp_conservative__max_v();
	u32 i, r, v, was = 0, timeout;
	int e;

	put_all(g, gk_gate_slcg, sizeof(gk_gate_slcg) / sizeof(gk_gate_slcg[0]));
	put_all(g, gk_gate_perf, sizeof(gk_gate_perf) / sizeof(gk_gate_perf[0]));

	/* Where the MMU sends what it refuses. The stock driver shifts these addresses four bits too far, which is no memory
	 * on this board; here they are what the header and nouveau say. */
	gk_wr(g, fb_mmu_debug_wr_r(), fb_mmu_debug_wr_aperture_vid_mem_f() | fb_mmu_debug_wr_vol_false_f() | (u32)(g->debug.pa >> 8));
	gk_wr(g, fb_mmu_debug_rd_r(),
	      fb_mmu_debug_rd_aperture_vid_mem_f() | fb_mmu_debug_rd_vol_false_f() | (u32)((g->debug.pa + 4096) >> 8));

	gk_mask(g, gr_gpc0_ppc0_pes_vsc_strem_r(), gr_gpc0_ppc0_pes_vsc_strem_master_pe_m(),
		gr_gpc0_ppc0_pes_vsc_strem_master_pe_true_f());
	for (i = 0; i < 4; ++i)						/* zcull: tile n belongs to shader processor 0 */
		gk_wr(g, gr_gpcs_zcull_sm_in_gpc_number_map0_r() + 4 * i, 0);
	gk_wr(g, gr_gpc0_zcull_ram_addr_r(), gr_gpc0_zcull_ram_addr_row_offset_f(1) |
	      gr_gpc0_zcull_ram_addr_tiles_per_hypertile_row_per_gpc_f(g->zculls == 4 ? 1 : 4));
	gk_wr(g, gr_gpc0_zcull_fs_r(), gr_gpc0_zcull_fs_num_active_banks_f(g->zculls) | gr_gpc0_zcull_fs_num_sms_f(1));
	gk_wr(g, gr_gpc0_zcull_sm_num_rcp_r(), gr_gpc0_zcull_sm_num_rcp_conservative_f(rcp));
	gk_wr(g, gr_gpcs_ppcs_wwdx_sm_num_rcp_r(), gr_gpcs_ppcs_wwdx_sm_num_rcp_conservative_f(rcp));

	put_all(g, gk_gate_blcg, sizeof(gk_gate_blcg) / sizeof(gk_gate_blcg[0]));
	put_all(g, gk_gate_pg, sizeof(gk_gate_pg) / sizeof(gk_gate_pg[0]));
	engine_gate(g, 0);						/* graphics */
	engine_gate(g, 1);						/* the copy engine */

	/* stock, "bug 1340570": more time for registers at a high clock */
	gk_wr(g, pri_ringstation_sys_master_config_r(0x15), 0x800);
	gk_wr(g, pri_ringstation_gpc_master_config_r(0xa), 0x800);
	gk_wr(g, pri_ringstation_fbp_master_config_r(0x8), 0x800);

	gk_wr(g, gr_gpfifo_ctl_r(), gr_gpfifo_ctl_access_enabled_f() | gr_gpfifo_ctl_semaphore_access_enabled_f());
	gk_wr(g, gr_intr_r(), 0xffffffff);
	gk_wr(g, gr_intr_en_r(), 0xffffffff);
	gk_wr(g, gr_fecs_host_int_enable_r(), gr_fecs_host_int_enable_fault_during_ctxsw_enable_f() |
	      gr_fecs_host_int_enable_umimp_firmware_method_enable_f() | gr_fecs_host_int_enable_umimp_illegal_method_enable_f() |
	      gr_fecs_host_int_enable_watchdog_enable_f());
	errors_on(g);
	/* The table of values that compressed surfaces are cleared to stays empty, as it does at a first start of the stock
	 * driver (gr_gk20a_load_zbc_table with nothing in use), and so does the store for compression: neither is used. */

	for (i = 0; i < g->contexts.count; ++i)
		gk_wr(g, item(g, &g->contexts, 3 * i), item(g, &g->contexts, 3 * i + 2));
	e = gk_gr_idle(g, IDLE_US);
	if (e)
		return e;
	timeout = gk_rd(g, gr_fe_go_idle_timeout_r());			/* not while these are changed */
	gk_wr(g, gr_fe_go_idle_timeout_r(), gr_fe_go_idle_timeout_count_disabled_f());
	buffers(g);
	units(g);
	e = gk_gr_idle(g, IDLE_US);
	gk_wr(g, gr_fe_go_idle_timeout_r(), timeout);
	if (!e)
		e = gk_gr_idle(g, IDLE_US);
	if (e)
		return e;

	for (i = 0; i < g->methods.count; ++i) {
		r = item(g, &g->methods, 2 * i);
		v = item(g, &g->methods, 2 * i + 1);
		if (!i || v != was)
			gk_wr(g, gr_pri_mme_shadow_raw_data_r(), v);
		was = v;
		gk_wr(g, gr_pri_mme_shadow_raw_index_r(), gr_pri_mme_shadow_raw_index_write_trigger_f() | r);
	}
	return gk_gr_idle(g, IDLE_US);
}

/* The list of states that the first context is made of; for gk_golden() (stock: gk20a_init_sw_bundle). */
void gk_bundles(struct gk20a *g, int *error)
{
	u32 i, r, v, was = 0;
	int e = GK_OK;

	gk_wr(g, gr_pipe_bundle_config_r(), gr_pipe_bundle_config_override_pipe_mode_enabled_f());
	for (i = 0; i < g->bundles.count && !e; ++i) {
		e = gk_gr_fe_idle(g, IDLE_US);
		r = item(g, &g->bundles, 2 * i);
		v = item(g, &g->bundles, 2 * i + 1);
		if (!i || v != was)
			gk_wr(g, gr_pipe_bundle_data_r(), v);
		was = v;
		gk_wr(g, gr_pipe_bundle_address_r(), r);
		if (!e && gr_pipe_bundle_address_value_v(r) == 0xe100)	/* "go idle" */
			e = gk_gr_idle(g, IDLE_US);
	}
	gk_wr(g, gr_pipe_bundle_config_r(), gr_pipe_bundle_config_override_pipe_mode_disabled_f());
	if (e)
		gk_say(g, "BNDL", i, (u32)e);
	*error = e;
}

/* ------------------------------------------------------------------ on and off */

/* P1 to P3. This much the copy engine needs, too: it is on the same runlist. */
int gk_gr_unit(struct gk20a *g)
{
	if (gk_rd(g, mc_enable_r()) & mc_enable_pgraph_enabled_f())
		gk_mask(g, gr_gpfifo_ctl_r(), gr_gpfifo_ctl_access_enabled_f(), 0);
	gk_units_reset(g, mc_enable_pgraph_enabled_f() | mc_enable_blg_enabled_f() | mc_enable_perfmon_enabled_f());
	gk_wr(g, gr_gpfifo_ctl_r(), gr_gpfifo_ctl_access_enabled_f() | gr_gpfifo_ctl_semaphore_access_enabled_f());
	return gk_bad(gk_rd(g, gr_gpfifo_ctl_r())) ? GK_REGISTER : GK_OK;
}

int gk_gr_start(struct gk20a *g)
{
	int e;

	gk_at(g, GK_AT_GRAPHICS_RESET);
	e = reset_unit(g);
	if (!e) {
		gk_at(g, GK_AT_FIRMWARE);
		e = firmware(g);
	}
	if (!e) {
		gk_at(g, GK_AT_GRAPHICS_SETUP);
		e = count_units(g);
	}
	return e ? e : setup(g);
}

/* Q1 to Q9, if the unit is idle; otherwise it is left as it is, the power goes anyway. */
void gk_gr_stop(struct gk20a *g)
{
	if (gk_gr_idle(g, 20000))
		return;
	gk_wr(g, gr_gpfifo_ctl_r(), gr_gpfifo_ctl_access_disabled_f());
	gk_wr(g, gr_intr_r(), 0);
	gk_wr(g, gr_intr_en_r(), 0);
	gk_wr(g, gr_exception_r(), 0);
	gk_wr(g, gr_exception_en_r(), 0);
	gk_wr(g, gr_exception1_r(), 0);
	gk_wr(g, gr_exception1_en_r(), 0);
	gk_wr(g, gr_exception2_r(), 0);
	gk_wr(g, gr_exception2_en_r(), 0);
}

/* ------------------------------------------------------------------ what it reports */

/* Methods that the chip hands to the driver (stock: gr_gk20a_handle_sw_method). The two buffer sizes look exchanged
 * against their names in the class header; they are exchanged in the stock driver, too, and what programs send was made
 * for that one. */
static int software_method(struct gk20a *g, u32 class, u32 method, u32 data)
{
	u32 v, size = data * 4, offset;

	if (class != CLASS_3D && class != CLASS_COMPUTE)
		return GK_OK;
	++g->methods_done;
	if (method == 0x1528) {						/* SET_SHADER_EXCEPTIONS */
		shader_errors(g, data != 0);
		return GK_OK;
	}
	if (class == CLASS_3D && method == 0x1280) {
		if (size > ALPHA_MOST)
			size = ALPHA_MOST;
		gk_mask(g, gr_ds_tga_constraintlogic_r(), gr_ds_tga_constraintlogic_alpha_cbsize_f(~0u),
			gr_ds_tga_constraintlogic_alpha_cbsize_f(size));
		gk_wr(g, gr_pd_ab_dist_cfg1_r(),
		      gr_pd_ab_dist_cfg1_max_output_f(size * CB_UNIT / gr_pd_ab_dist_cfg1_max_output_granularity_v()));
		gk_mask(g, gr_gpc0_ppc0_cbm_cfg2_r(), gr_gpc0_ppc0_cbm_cfg2_size_m(), gr_gpc0_ppc0_cbm_cfg2_size_f(size));
		return GK_OK;
	}
	if (class == CLASS_3D && method == 0x02dc) {
		if (size > BETA)
			size = BETA;
		gk_mask(g, gr_ds_tga_constraintlogic_r(), gr_ds_tga_constraintlogic_beta_cbsize_f(~0u),
			gr_ds_tga_constraintlogic_beta_cbsize_f(size));
		v = gk_rd(g, gr_gpc0_ppc0_cbm_cfg_r());
		offset = gr_gpc0_ppc0_cbm_cfg_start_offset_v(v);
		v = (v & ~(gr_gpc0_ppc0_cbm_cfg_size_m() | gr_gpc0_ppc0_cbm_cfg_start_offset_m())) | gr_gpc0_ppc0_cbm_cfg_size_f(size);
		gk_wr(g, gr_gpc0_ppc0_cbm_cfg_r(), v | gr_gpc0_ppc0_cbm_cfg_start_offset_f(offset + 1));	/* so that it takes it */
		gk_wr(g, gr_gpc0_ppc0_cbm_cfg_r(), v | gr_gpc0_ppc0_cbm_cfg_start_offset_f(offset));
		return GK_OK;
	}
	--g->methods_done;
	return GK_FAULT;
}

#define EXCEPTION_DS	0x10u		/* the bit of the unit whose own word is gr_ds_hww_esr: nouveau, gf100_gr_trap_intr() */

/* While the interrupt is up the unit stands still on the method that made it (stock: gk20a_gr_isr). For an error
 * g->fault says what: the flags, class and method, the data, what the unit had to add. */
int gk_gr_service(struct gk20a *g)
{
	const u32 harmless = gr_intr_notify_pending_f() | gr_intr_semaphore_pending_f();
	u32 v = gk_rd(g, gr_intr_r()), control, trapped, low, class, more = 0, exception = 0;
	int bad;

	if (!v)
		return GK_OK;
	if (gk_bad(v)) {
		g->fault_in = GK_IN_REGISTER;
		g->fault[0] = v;
		return GK_REGISTER;
	}
	control = gk_rd(g, gr_gpfifo_ctl_r()) & ~(gr_gpfifo_ctl_access_f(1) | gr_gpfifo_ctl_semaphore_access_f(1));
	gk_wr(g, gr_gpfifo_ctl_r(), control);
	trapped = gk_rd(g, gr_trapped_addr_r());
	low = gk_rd(g, gr_trapped_data_lo_r());
	class = gr_fe_object_table_nvclass_v(gk_rd(g, gr_fe_object_table_r(gr_trapped_addr_subch_v(trapped))));

	bad = (v & ~(harmless | gr_intr_illegal_method_pending_f())) != 0;
	if (v & gr_intr_illegal_method_pending_f())
		bad |= software_method(g, class, gr_trapped_addr_mthd_v(trapped) << 2, low) != GK_OK;
	if (bad) {
		if (v & gr_intr_fecs_error_pending_f())
			more = gk_rd(g, gr_fecs_intr_r());
		if (v & gr_intr_class_error_pending_f())
			more = gk_rd(g, gr_class_error_r());
		if (v & gr_intr_exception_pending_f()) {
			exception = gk_rd(g, gr_exception_r());
			/* DS looks at the headers of shaders: what it dislikes is in its own register */
			more = exception & gr_exception_fe_m() ? gk_rd(g, gr_fe_hww_esr_r()) :
			       exception & EXCEPTION_DS ? gk_rd(g, gr_ds_hww_esr_r()) : gk_rd(g, gr_gpc0_tpc0_sm_hww_global_esr_r());
		}
		g->fault_in = GK_IN_GRAPHICS;
		g->fault[0] = v;
		g->fault[1] = class << 16 | gr_trapped_addr_mthd_v(trapped) << 2;
		g->fault[2] = low;
		g->fault[3] = exception;
		g->fault[4] = more;
		g->fault[5] = gk_rd(g, gr_gpc0_tpc0_sm_hww_warp_esr_r());
		g->fault[6] = gk_rd(g, gr_fecs_current_ctx_r());
		g->fault[7] = trapped;
		gk_say(g, "GRFT", v, g->fault[1]);
		gk_say(g, "GRF2", exception, more);
		return GK_FAULT;				/* the way out is a new start */
	}
	gk_wr(g, gr_intr_r(), v);
	gk_wr(g, gr_gpfifo_ctl_r(), control | gr_gpfifo_ctl_access_f(1) | gr_gpfifo_ctl_semaphore_access_f(1));
	return GK_OK;
}

/* SPDX-License-Identifier: GPL-2.0 */
/*
 * What a channel needs before it can use the graphics unit: an image, in which the unit's firmware keeps the unit's state
 * while another channel is on, and a list of register values that it sets again after every load (the patch buffer).
 *
 * All images begin as copies of one, the golden image. The first channel makes it: the firmware takes that channel, a list
 * of states out of the firmware file runs, and the firmware saves what came of it. Order and values are those of the stock
 * gk20a_alloc_obj_ctx() and what it calls; ../test/stock.py compares.
 */
#include "regs.h"

#define ANSWER_US	3000000u
#define AT(o)		((o) / 4)		/* a word of the image's header */

/* Where the shared buffers are: into the registers, or into the list of a channel. */
static void put(struct gk20a *g, struct gk_channel *c, u32 r, u32 v)
{
	volatile u32 *pair;

	if (!c) {
		gk_wr(g, r, v);
		return;
	}
	pair = c->patch.cpu + 2 * c->patches++;
	pair[0] = r;
	pair[1] = v;
}

static void shared_buffers(struct gk20a *g, struct gk_channel *c)
{
	const u32 units = gr_scc_bundle_cb_size_div_256b__prod_v();
	const u32 depth = gr_pd_ab_dist_cfg2_state_limit_min_gpm_fifo_depths_v();
	u32 pages = gr_scc_pagepool_total_pages_hwmax_v();		/* 0 stands for all 128 */
	u32 limit = units * gr_scc_bundle_cb_size_div_256b_byte_granularity_v() /
		    gr_pd_ab_dist_cfg2_state_limit_scc_bundle_granularity_v();

	if (limit > depth)
		limit = depth;
	put(g, c, gr_scc_pagepool_base_r(), gr_scc_pagepool_base_addr_39_8_f((u32)(g->pool.va >> 8)));
	put(g, c, gr_scc_pagepool_r(), gr_scc_pagepool_total_pages_f(pages) | gr_scc_pagepool_valid_true_f());
	put(g, c, gr_gpcs_gcc_pagepool_base_r(), gr_gpcs_gcc_pagepool_base_addr_39_8_f((u32)(g->pool.va >> 8)));
	put(g, c, gr_gpcs_gcc_pagepool_r(), gr_gpcs_gcc_pagepool_total_pages_f(pages));
	put(g, c, gr_pd_pagepool_r(), gr_pd_pagepool_total_pages_f(pages) | gr_pd_pagepool_valid_true_f());

	put(g, c, gr_scc_bundle_cb_base_r(), gr_scc_bundle_cb_base_addr_39_8_f((u32)(g->bundle.va >> 8)));
	put(g, c, gr_scc_bundle_cb_size_r(), gr_scc_bundle_cb_size_div_256b_f(units) | gr_scc_bundle_cb_size_valid_true_f());
	put(g, c, gr_gpcs_setup_bundle_cb_base_r(), gr_gpcs_setup_bundle_cb_base_addr_39_8_f((u32)(g->bundle.va >> 8)));
	put(g, c, gr_gpcs_setup_bundle_cb_size_r(), gr_gpcs_setup_bundle_cb_size_div_256b_f(units) |
	    gr_gpcs_setup_bundle_cb_size_valid_true_f());
	put(g, c, gr_pd_ab_dist_cfg2_r(), gr_pd_ab_dist_cfg2_token_limit_f(gr_pd_ab_dist_cfg2_token_limit_init_v()) |
	    gr_pd_ab_dist_cfg2_state_limit_f(limit));

	put(g, c, gr_gpcs_setup_attrib_cb_base_r(), gr_gpcs_setup_attrib_cb_base_addr_39_12_f((u32)(g->attribute.va >> 12)) |
	    gr_gpcs_setup_attrib_cb_base_valid_true_f());
	put(g, c, gr_gpcs_tpcs_pe_pin_cb_global_base_addr_r(),
	    gr_gpcs_tpcs_pe_pin_cb_global_base_addr_v_f((u32)(g->attribute.va >> 12)) |
	    gr_gpcs_tpcs_pe_pin_cb_global_base_addr_valid_true_f());
}

/* The instance block tells the firmware where the image is. */
static void image_at(struct gk20a *g, struct gk_channel *c, u64 va)
{
	volatile u32 *inst = c->instance.cpu;

	inst[ram_in_gr_wfi_target_w()] = ram_in_gr_cs_wfi_f() | ram_in_gr_wfi_mode_virtual_f() |
					 ram_in_gr_wfi_ptr_lo_f((u32)(va >> 12));
	inst[ram_in_gr_wfi_ptr_hi_w()] = ram_in_gr_wfi_ptr_hi_f((u32)(va >> 32));
	gk_barrier(g);
}

/* Once after every start, with a channel that has nothing to do. */
int gk_golden(struct gk20a *g, struct gk_channel *c)
{
	const u32 who = gr_fecs_current_ctx_ptr_f((u32)(c->instance.pa >> ram_in_base_shift_v())) |
			gr_fecs_current_ctx_target_vid_mem_f() | gr_fecs_current_ctx_valid_f(1);
	volatile u32 *from = c->image.cpu, *to = g->golden.cpu;
	u32 i;
	int e;

	gk_zero(&c->image);				/* new memory in the stock driver, here perhaps from before */
	gk_zero(&g->golden);
	gk_barrier(g);
	e = gk_gr_method(g, gr_fecs_method_push_adr_bind_pointer_v(), who, 0, 0x30, 0x10, 0x20, ANSWER_US);
	if (!e)
		gk_bundles(g, &e);
	if (e)
		return e;
	shared_buffers(g, 0);
	e = gk_l2_flush(g, 1);
	if (e)
		return e;
	for (i = 0; i < ctxsw_prog_fecs_header_v() / 4; ++i)
		to[i] = from[i];
	to[AT(ctxsw_prog_main_image_zcull_o())] = ctxsw_prog_main_image_zcull_mode_no_ctxsw_v();
	to[AT(ctxsw_prog_main_image_zcull_ptr_o())] = 0;
	image_at(g, c, g->golden.va);
	e = gk_gr_method(g, gr_fecs_method_push_adr_wfi_golden_save_v(), who, 0, 3, 1, 2, ANSWER_US);
	image_at(g, c, c->image.va);
	gk_wr(g, gr_fecs_current_ctx_r(), gr_fecs_current_ctx_valid_false_f());
	if (e)
		return e;
	e = gk_l2_flush(g, 1);
	gk_say(g, "GOLD", to[AT(ctxsw_prog_main_image_magic_value_o())], to[AT(ctxsw_prog_main_image_num_gpcs_o())]);
	if (!e && to[AT(ctxsw_prog_main_image_magic_value_o())] != ctxsw_prog_main_image_magic_value_v_value_v())
		return GK_FIRMWARE;			/* it said "saved", but there is no image */
	g->golden_valid = !e;
	return e;
}

/* The channel is bound and has nothing to do. Without the graphics unit there is nothing to make. */
int gk_context_start(struct gk20a *g, struct gk_channel *c)
{
	volatile u32 *image, *golden = g->golden.cpu;
	u32 i;
	int e;

	if (!g->graphics)
		return GK_OK;
	e = gk_take(g, &c->image, g->image_bytes, GK_CACHED);
	if (!e)
		e = gk_take(g, &c->patch, 4096, GK_READ_WRITE);
	if (e)
		return e;
	image_at(g, c, c->image.va);
	c->patches = 0;
	shared_buffers(g, c);
	if (!g->golden_valid)
		e = gk_golden(g, c);
	if (!e)
		e = gk_l2_flush(g, 1);			/* the image goes through the L2: nothing of it may be left there */
	if (e)
		return e;
	image = c->image.cpu;
	for (i = 0; i < g->image_bytes / 4; ++i)
		image[i] = golden[i];
	image[AT(ctxsw_prog_main_image_num_save_ops_o())] = 0;
	image[AT(ctxsw_prog_main_image_num_restore_ops_o())] = 0;
	image[AT(ctxsw_prog_main_image_patch_count_o())] = c->patches;
	image[AT(ctxsw_prog_main_image_patch_adr_lo_o())] = (u32)c->patch.va;
	image[AT(ctxsw_prog_main_image_patch_adr_hi_o())] = (u32)(c->patch.va >> 32);
	image[AT(ctxsw_prog_main_image_pm_o())] = (golden[AT(ctxsw_prog_main_image_pm_o())] & ~ctxsw_prog_main_image_pm_mode_m()) |
						  ctxsw_prog_main_image_pm_mode_no_ctxsw_f();
	image[AT(ctxsw_prog_main_image_pm_ptr_o())] = 0;
	image[AT(ctxsw_prog_main_image_priv_access_map_config_o())] = ctxsw_prog_main_image_priv_access_map_config_mode_use_map_f();
	image[AT(ctxsw_prog_main_image_priv_access_map_addr_lo_o())] = (u32)g->access_map.va;
	image[AT(ctxsw_prog_main_image_priv_access_map_addr_hi_o())] = (u32)(g->access_map.va >> 32);
	image[AT(ctxsw_prog_main_image_misc_options_o())] =
		(golden[AT(ctxsw_prog_main_image_misc_options_o())] & ~ctxsw_prog_main_image_misc_options_verif_features_m()) |
		ctxsw_prog_main_image_misc_options_verif_features_disabled_f();
	gk_barrier(g);
	c->graphics = 1;
	return GK_OK;
}

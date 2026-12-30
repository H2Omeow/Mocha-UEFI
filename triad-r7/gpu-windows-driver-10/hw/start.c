/* SPDX-License-Identifier: GPL-2.0 */
/*
 * From "off" to "tested", and back.
 *
 * The order is that of the stock driver (gk20a.c, gk20a_pm_finalize_poweron): ring, clock, command unit, memory, graphics
 * unit. Up to the firmware's sizes it is what ran on the board in ../../gpu-graphics-firmware, and without the firmware
 * what ran in ../../gpu-copy-engine. Then the driver's own channel is made and tried: a copy, a fill, and with graphics a
 * rectangle that is cleared and compared pixel by pixel. Only after that do the channels of others come back, and only
 * then the interrupts are let through.
 *
 * Nothing is repaired step by step. Whatever goes wrong at any time, now or later: power off, and from the beginning.
 */
#include "regs.h"

#define RING_US		1000
#define PLL_US		300			/* stock: pll_delay */
#define OSC_12_MHZ	0x20			/* bits 31 to 26 of OSC_CTRL: 12 MHz, not divided */
#define TEST_US		200000

/* ------------------------------------------------------------------ memory, once */

int gk_prepare(struct gk20a *g)
{
	int e;

	if (g->prepared)
		return GK_OK;
	gk_at(g, GK_AT_MEMORY);
	e = gk_take(g, &g->bar1_instance, 4096, GK_NOT_MAPPED);
	if (!e)
		e = gk_take(g, &g->bar1_root, 4096, GK_NOT_MAPPED);
	if (!e)
		e = gk_take(g, &g->bar1_leaf, 65536, GK_NOT_MAPPED);
	if (!e)
		e = gk_take(g, &g->userd, GK_CHANNELS * ram_userd_chan_size_v(), GK_NOT_MAPPED);
	if (!e)
		e = gk_take(g, &g->runlist[0], 4096, GK_NOT_MAPPED);
	if (!e)
		e = gk_take(g, &g->runlist[1], 4096, GK_NOT_MAPPED);
	if (!e)
		e = gk_take(g, &g->root, 4096, GK_NOT_MAPPED);
	if (!e)
		e = gk_take(g, &g->scratch, 4 * 4096, GK_READ_WRITE);
	if (!e)
		e = gk_take(g, &g->pattern, 4096, GK_READ_ONLY);
	if (!e)
		e = gk_take(g, &g->turner, 2 * GK_TURN_WIDE * GK_TURN_WIDE * 4, GK_READ_WRITE);
	if (!e && g->firmware) {
		if (gk_netlist(g)) {			/* not the known file: then without the graphics unit */
			gk_say(g, "FILE", g->firmware_bytes, 0);
			g->firmware = 0;
		} else {
			e = gk_gr_prepare(g);
		}
	}
	if (e)
		return e;
	/* our own address space: nothing but the part that all of them have in common */
	g->root.cpu[2 * GK_KERNEL_ENTRY] = gmmu_pde_aperture_big_invalid_f() | gmmu_pde_size_full_f();
	g->root.cpu[2 * GK_KERNEL_ENTRY + 1] = gmmu_pde_address_small_sys_f((u32)(g->kernel_leaf >> 12)) |
					       gmmu_pde_aperture_small_video_memory_f() | gmmu_pde_vol_small_true_f();
	gk_barrier(g);
	g->own = gk_open(g, g->root.pa);
	if (!g->own)
		return GK_NO_MEMORY;
	g->prepared = 1;
	return GK_OK;
}

/* ------------------------------------------------------------------ the steps */

/* Off and on again, as stock does it for every unit. */
void gk_units_reset(struct gk20a *g, u32 units)
{
	u32 v = gk_rd(g, mc_enable_r());

	gk_wr(g, mc_enable_r(), v & ~units);
	gk_rd(g, mc_enable_r());
	gk_wait(g, 20);
	gk_wr(g, mc_enable_r(), v | units);
	g->enables = gk_rd(g, mc_enable_r());
	gk_wait(g, 20);
}

/* The bus between the registers' units. */
static int ring(struct gk20a *g)
{
	gk_mask(g, trim_sys_gpc2clk_out_r(), trim_sys_gpc2clk_out_bypdiv_m(), trim_sys_gpc2clk_out_bypdiv_f(0));
	gk_units_reset(g, mc_enable_priv_ring_enabled_f());
	gk_wr(g, pri_ringmaster_command_r(), 4);		/* enumerate and start */
	gk_wr(g, pri_ringstation_sys_decode_config_r(), 2);
	gk_rd(g, pri_ringstation_sys_decode_config_r());
	return gk_poll(g, pri_ringmaster_start_results_r(), ~0u, pri_ringmaster_start_results_connectivity_pass_v(), RING_US);
}

/* 252 MHz: 12 MHz times 84, divided by 2, and by 2 again in the units. A clock that the chip has at 1.10 V with much to
 * spare (../../gpu-clock-init); nothing here changes the voltage. It is level 0 of clock.c, which knows the others. */
static int clock(struct gk20a *g)
{
	const u32 want = trim_sys_gpcpll_coeff_mdiv_f(1) | trim_sys_gpcpll_coeff_ndiv_f(84) | trim_sys_gpcpll_coeff_pldiv_f(1);
	const u32 undivided = trim_sys_gpc2clk_out_sdiv14_indiv4_mode_f() | trim_sys_gpc2clk_out_vcodiv_by1_f();
	const u32 all = trim_sys_gpc2clk_out_sdiv14_m() | trim_sys_gpc2clk_out_vcodiv_m() | trim_sys_gpc2clk_out_bypdiv_m();
	u32 osc = gk_soc(g, GK_CAR, CAR_OSC_CTRL);
	int e;

	if (osc >> 26 != OSC_12_MHZ) {
		gk_say(g, "OSC ", osc, 0);
		return GK_CLOCK;
	}
	gk_mask(g, trim_sys_gpc2clk_out_r(), all, undivided);
	gk_mask(g, trim_sys_gpc2clk_out_r(), trim_sys_gpc2clk_out_vcodiv_m(), trim_sys_gpc2clk_out_vcodiv_f(2));
	gk_rd(g, trim_sys_gpc2clk_out_r());
	gk_wait(g, 2);
	gk_mask(g, trim_sys_sel_vco_r(), trim_sys_sel_vco_gpc2clk_out_m(), trim_sys_sel_vco_gpc2clk_out_bypass_f());
	gk_rd(g, trim_sys_sel_vco_r());
	gk_mask(g, trim_sys_gpcpll_cfg_r(), trim_sys_gpcpll_cfg_enable_m(), trim_sys_gpcpll_cfg_enable_no_f());
	gk_rd(g, trim_sys_gpcpll_cfg_r());
	gk_wr(g, trim_sys_gpcpll_coeff_r(), want);
	if (gk_rd(g, trim_sys_gpcpll_coeff_r()) != want)
		return GK_CLOCK;
	g->pll_us = (u32)gk_now(g);
	gk_mask(g, trim_sys_gpcpll_cfg_r(), trim_sys_gpcpll_cfg_enable_m(), trim_sys_gpcpll_cfg_enable_yes_f());
	e = gk_poll(g, trim_sys_gpcpll_cfg_r(), trim_sys_gpcpll_cfg_pll_lock_true_f() | trim_sys_gpcpll_cfg_enable_m(),
		    trim_sys_gpcpll_cfg_pll_lock_true_f() | trim_sys_gpcpll_cfg_enable_yes_f(), PLL_US);
	g->pll_us = (u32)gk_now(g) - g->pll_us;
	if (!e) {
		gk_mask(g, trim_sys_sel_vco_r(), trim_sys_sel_vco_gpc2clk_out_m(), trim_sys_sel_vco_gpc2clk_out_vco_f());
		e = gk_poll(g, trim_sys_sel_vco_r(), trim_sys_sel_vco_gpc2clk_out_m(), trim_sys_sel_vco_gpc2clk_out_vco_f(), RING_US);
	}
	if (e)
		return e == GK_TIMEOUT ? GK_CLOCK : e;
	gk_wait(g, 2);
	gk_mask(g, trim_sys_gpc2clk_out_r(), all, undivided);
	gk_first_level(g);
	return GK_OK;
}

static void clock_off(struct gk20a *g)
{
	gk_slow_down(g);
	gk_mask(g, trim_sys_sel_vco_r(), trim_sys_sel_vco_gpc2clk_out_m(), trim_sys_sel_vco_gpc2clk_out_bypass_f());
	gk_poll(g, trim_sys_sel_vco_r(), trim_sys_sel_vco_gpc2clk_out_m(), trim_sys_sel_vco_gpc2clk_out_bypass_f(), RING_US);
	gk_mask(g, trim_sys_gpcpll_cfg_r(), trim_sys_gpcpll_cfg_enable_m(), trim_sys_gpcpll_cfg_enable_no_f());
	gk_rd(g, trim_sys_gpcpll_cfg_r());
}

/* ------------------------------------------------------------------ the tests */

#define WORDS		(4 * 4096 / 4)

/* What stands in the scratch memory before a test. */
static u32 before(u32 i)
{
	return 0x5a000000u ^ i * 0x01000193u;
}

static void fresh(struct gk20a *g)
{
	volatile u32 *p = g->scratch.cpu;
	u32 i;

	for (i = 0; i < WORDS; ++i)
		p[i] = before(i);
	gk_barrier(g);
}

/* Lines and a rest, not from the beginning of a page: every word in its place, and no other one changed. */
static int test_copy(struct gk20a *g)
{
	const u32 from = 0x100 / 4, to = 0x2080 / 4, count = 0x1834 / 4;
	volatile u32 *p = g->scratch.cpu;
	u32 i, v, wrong = 0;
	int e;

	fresh(g);
	e = gk_copy(g, g->own, g->scratch.va + 4 * to, g->scratch.va + 4 * from, 4 * count, TEST_US);
	if (e)
		return e;
	for (i = 0; i < WORDS; ++i) {
		v = p[i];
		if (v != before(i - to < count ? i - to + from : i) && !wrong++)
			gk_say(g, "CPY1", i, v);
	}
	if (wrong)
		gk_say(g, "CPYN", wrong, 0);
	return wrong ? GK_COPY : GK_OK;
}

static int test_fill(struct gk20a *g)
{
	const u32 at = 0x740 / 4, count = 0x2468 / 4, pattern = 0x13579bdf;
	volatile u32 *p = g->scratch.cpu;
	u32 i, v, wrong;
	int e;

	for (g->remap = !g->no_remap;; g->remap = 0) {
		fresh(g);
		e = gk_fill(g, g->own, g->scratch.va + 4 * at, pattern, 4 * count, TEST_US);
		if (e)
			return e;
		for (i = wrong = 0; i < WORDS; ++i) {
			v = p[i];
			if (v != (i - at < count ? pattern : before(i)) && !wrong++)
				gk_say(g, "FIL1", i, v);
		}
		if (!wrong)
			return GK_OK;
		gk_say(g, "FILN", wrong, (u32)g->remap);
		if (!g->remap)
			return GK_COPY;
		g->no_remap = 1;
	}
}

/* 3D class A297 on subchannel 0 (cla297.h of NVIDIA's open-gpu-doc; the same methods in the same roles as in Mesa's
 * nvc0_clear_render_target): a surface of 64 by 16 pixels in the first page, lines of 256 bytes, A8R8G8B8. A rectangle in
 * it becomes red; the picture around it stays. */
#define W3D(m, n)	(0x20000000u | (u32)(n) << 16 | (m) >> 2)
static int test_graphics(struct gk20a *g)
{
	const u32 wide = 64, high = 16, x = 8, y = 4, w = 32, h = 8, red = 0xffff0000, one = 0x3f800000;
	const u32 job[] = {
		W3D(0x0000, 1), CLASS_3D,				/* SET_OBJECT */
		W3D(0x121c, 1), 1,					/* SET_CT_SELECT: one color target, number 0 */
		W3D(0x0800, 9), (u32)(g->scratch.va >> 32), (u32)g->scratch.va, wide * 4, high,
			0xcf, 1 << 12, 1, 0, 0,				/* ..., A8R8G8B8, lines, one layer */
		W3D(0x1538, 1), 0,					/* SET_ZT_SELECT: no depth */
		W3D(0x15d0, 1), 0,					/* SET_ANTI_ALIAS: one sample */
		W3D(0x0ff4, 2), w << 16 | x, h << 16 | y,		/* SET_SURFACE_CLIP */
		W3D(0x10f8, 1), 0,					/* SET_CLEAR_SURFACE_CONTROL */
		W3D(0x1558, 1), 1,					/* SET_RENDER_ENABLE_C: always */
		W3D(0x0d80, 4), one, 0, 0, one,				/* SET_COLOR_CLEAR_VALUE: red, green, blue, alpha */
		W3D(0x19d0, 1), 0x3c,					/* CLEAR_SURFACE: these four */
		W3D(0x0110, 1), 0,					/* WAIT_FOR_IDLE */
	};
	volatile u32 *p = g->scratch.cpu;
	u32 i, v, right = 0, wrong = 0;
	int e, inside;

	fresh(g);
	e = gk_run(g, g->own, job, sizeof(job) / 4, TEST_US);
	if (e)
		return e;
	for (i = 0; i < WORDS; ++i) {
		v = p[i];
		inside = i < wide * high && i % wide - x < w && i / wide - y < h;
		right += inside && v == red;
		if (v != (inside ? red : before(i)) && !wrong++)
			gk_say(g, "PIX1", i, v);
	}
	gk_say(g, "PIXN", right, wrong);
	return wrong ? GK_PIXELS : GK_OK;
}

/* ------------------------------------------------------------------ all of it */

static int start(struct gk20a *g, int graphics)
{
	u32 i;
	int e = gk_power_up(g);

	if (e)
		return e;
	gk_wr(g, mc_intr_en_0_r(), mc_intr_en_0_inta_disabled_f());
	gk_wr(g, mc_intr_en_1_r(), mc_intr_en_1_inta_disabled_f());
	gk_at(g, GK_AT_RING);
	e = ring(g);
	if (!e) {
		gk_at(g, GK_AT_CLOCK);
		e = clock(g);
	}
	if (!e) {
		gk_at(g, GK_AT_COMMAND_UNIT);
		e = gk_fifo_reset(g);
	}
	if (!e) {
		gk_at(g, GK_AT_WINDOW);
		gk_units_reset(g, mc_enable_pfb_enabled_f() | mc_enable_l2_enabled_f() | mc_enable_xbar_enabled_f() |
			       mc_enable_hub_enabled_f());
		e = gk_window_start(g);
	}
	if (!e)
		e = gk_fifo_start(g);
	if (!e)
		e = gk_gr_unit(g);
	if (!e && graphics) {
		e = gk_gr_start(g);
		g->graphics = !e;
	}
	if (e)
		return e;

	gk_at(g, GK_AT_CHANNEL);
	e = gk_bind(g, g->own);
	if (!e && graphics) {
		gk_at(g, GK_AT_GOLDEN);
		e = gk_context_start(g, g->own);
	}
	if (!e) {
		gk_at(g, GK_AT_COPY);
		e = test_copy(g);
	}
	if (!e) {
		gk_at(g, GK_AT_FILL);
		e = test_fill(g);
	}
	if (!e && graphics) {
		gk_at(g, GK_AT_GRAPHICS_TEST);
		e = test_graphics(g);
	}
	if (!e)
		e = gk_service(g);			/* nothing of all this may have left an error behind */
	if (e)
		return e;

	gk_at(g, GK_AT_CHANNELS);
	e = gk_bind_all(g);
	for (i = 0; i < GK_CHANNELS && !e; ++i)
		if (g->channel[i].bound && !g->channel[i].graphics)
			e = gk_context_start(g, &g->channel[i]);
	if (e)
		return e;
	e = gk_irq_start(g);
	if (!e && g->broken)
		e = GK_REGISTER;
	if (!e)
		gk_at(g, GK_AT_DONE);
	return e;
}

int gk_start(struct gk20a *g, int graphics)
{
	u32 i, begin = (u32)gk_now(g);
	int e, again;

	if (!g->prepared)
		return GK_NO_MEMORY;
	do {
		gk_stop(g);
		for (i = 0; i < 8; ++i)
			g->fault[i] = 0;
		g->fault_in = GK_IN_NOTHING;
		g->broken = 0;
		e = start(g, graphics && g->firmware);
		/* The fill that has never run on this board may do more than leave wrong words. Then once more without it. */
		again = e && e != GK_STOPPED && g->at == GK_AT_FILL && g->remap && !g->no_remap;
		if (again)
			g->no_remap = 1;
	} while (again);
	g->error = (u32)e;
	g->start_us = (u32)gk_now(g) - begin;
	gk_say(g, e ? "FAIL" : "DONE", g->at, (u32)e);
	if (e)
		gk_stop(g);
	return e;
}

void gk_stop(struct gk20a *g)
{
	const u32 l2 = mc_enable_l2_enabled_f() | mc_enable_xbar_enabled_f() | mc_enable_hub_enabled_f();
	u32 i, units;

	gk_irq_stop(g);
	if (g->on) {
		units = gk_rd(g, mc_enable_r());
		if (!gk_bad(units)) {			/* else nobody listens, and only the power is left to be cut */
			if (g->graphics)
				gk_gr_stop(g);
			if ((units & l2) == l2)
				gk_l2_flush(g, 0);
			if (units & mc_enable_pfifo_enabled_f())
				gk_fifo_stop(g);
			clock_off(g);
		}
		gk_power_down(g);
	}
	for (i = 0; i < GK_CHANNELS; ++i) {
		g->channel[i].bound = g->channel[i].graphics = 0;
		g->channel[i].maps = 0;
	}
	g->graphics = 0;
	g->golden_valid = 0;
}

/* Ticks of 12 MHz: the counter calls each of them 32 ns, because it takes its clock for one of 31.25 MHz. */
u64 gk_clock(struct gk20a *g)
{
	u32 high, low, again;
	int i;

	if (!g->irq)				/* off, or between off and on: its registers may not answer */
		return 0;
	again = g->os.read(g->os.context, GK_BAR0, TIMER_TIME_1);
	for (i = 0; i < 3; ++i) {		/* the upper word changes every 11 s */
		high = again;
		low = g->os.read(g->os.context, GK_BAR0, TIMER_TIME_0);
		again = g->os.read(g->os.context, GK_BAR0, TIMER_TIME_1);
		if (again == high)
			return gk_bad(high) ? 0 : ((u64)high << 32 | low) >> 5;
	}
	return 0;
}

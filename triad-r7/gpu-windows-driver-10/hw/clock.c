/* SPDX-License-Identifier: GPL-2.0 */
/*
 * The clock of the GPU while it runs, and how warm the chip is.
 *
 * The way from one speed to another is the stock driver's (clk_gk20a.c, clk_program_gpc_pll): with the same divider the PLL slides to
 * the new factor while the units go on with it, otherwise it slides down to its lowest, the units take the 12 MHz of the board for the
 * moment, and the PLL locks again with the other divider. ../test/stock.py compares every write.
 *
 * The voltage is never changed here. power.c refuses to start with anything but 1.10 V. What a speed needs depends on how fast the chip
 * came out of the factory, which is burnt into it, and on the temperature: the numbers and the arithmetic are the stock kernel's
 * (tegra12_dvfs.c, the table for all kinds of the chip without one of their own, and set_gpu_dvfs_data).
 */
#include "regs.h"

#define SUPPLY_MV	1100			/* what power.c finds: 0x42 */
#define SPARE_MV	20			/* that much more than the table asks for */
#define SLOWEST_N	84			/* 1000 MHz is the least that the PLL makes: 12 MHz times 84 */
#define SLIDE_US	500
#define LOCK_US		300

/* The PLL makes 12 MHz times n, divided by two if that is said, and the units run at half of it. */
static const struct { u16 mhz; u8 n, halved; int c[6]; } levels[GK_LEVELS] = {
	{ 252,  84, 1, { 1220458, -28654,  247,  179, -10376,  298 } },
	{ 324, 108, 1, { 1280953, -30204,  247,  119,  -9766,  304 } },
	{ 396, 132, 1, { 1344547, -31777,  247,  119,  -8545,  292 } },
	{ 468, 156, 1, { 1420168, -34227,  269,   60,  -7172,  256 } },
	{ 540,  90, 0, { 1490757, -35955,  274,   60,  -5188,  197 } },
	{ 612, 102, 0, { 1599112, -42583,  398,    0,  -1831,  119 } },
	{ 684, 114, 0, { 1391884, -17078, -274,  -60,  -1526,   30 } },
	{ 756, 126, 0, { 1464061, -18331, -274, -119,   1831,  -72 } },
	{ 804, 134, 0, { 1524225, -20064, -254, -119,   4272, -155 } },
	{ 852, 142, 0, { 1608418, -21643, -269,    0,    763,  -48 } },
};

u32 gk_mhz(u32 level)
{
	return levels[level].mhz;
}

/* ------------------------------------------------------------------ what this chip needs */

static int closest(int x, int d)
{
	return x > 0 ? (x + d / 2) / d : -((-x + d / 2) / d);
}

/* In mV, the most that it is at any of the stock kernel's temperatures, rounded up to 10; never less than the table's own least. */
static u32 of_row(const int *c, int speedo)
{
	static const s8 at[] = { -10, 10, 30, 50, 70 };
	const int always = closest((closest(c[2] * speedo, 100) + c[1]) * speedo, 100) + c[0];
	int most = 0, uv;
	u32 i;

	for (i = 0; i < sizeof(at); ++i) {
		uv = always + closest((closest(c[3] * speedo, 100) + c[4] + closest(c[5] * at[i], 10)) * at[i], 10);
		if (uv > most)
			most = uv;
	}
	return (u32)(most + 9999) / 10000 * 10;
}

static u32 needs(u32 level, int speedo)
{
	static const int least[6] = { 1180000, -18900, 0, 0, -6110, 0 };
	const u32 a = of_row(levels[level].c, speedo), b = of_row(least, speedo);

	return a > b ? a : b;
}

/* The fuses answer only with their clock on, and are hidden by one bit. The clock stays on: another driver may be reading them, too. */
static u32 fuse(struct gk20a *g, u32 r)
{
	const u32 seen = gk_soc(g, GK_CAR, CAR_MISC_ENB);
	u32 v;

	g->os.quiet(g->os.context, 1);
	gk_soc_put(g, GK_CAR, CAR_ENB_H_SET, CAR_H_FUSE);
	if (!(seen & CAR_FUSES_SEEN))
		gk_soc_put(g, GK_CAR, CAR_MISC_ENB, seen | CAR_FUSES_SEEN);
	gk_soc(g, GK_CAR, CAR_ENB_H);
	gk_wait(g, 5);
	v = gk_soc(g, GK_FUSE, r);
	if (!(seen & CAR_FUSES_SEEN))
		gk_soc_put(g, GK_CAR, CAR_MISC_ENB, seen);
	g->os.quiet(g->os.context, 0);
	return v;
}

/* Once. A chip that this table is not for, or that says nothing sensible, keeps the first speed. */
void gk_chip(struct gk20a *g)
{
	struct gk_pace *p = &g->pace;
	u32 i;

	p->sku = fuse(g, FUSE_SKU);
	p->speedo = fuse(g, FUSE_GPU_SPEEDO);
	p->leakage = fuse(g, FUSE_GPU_IDDQ);
	p->chip = 0;
	if (p->sku != SKU_OF_THE_TABLET || p->speedo < 1500 || p->speedo > 2600)
		return;
	for (i = 0; i < GK_LEVELS; ++i) {
		p->needs[i] = needs(i, (int)p->speedo);
		if (p->needs[i] + SPARE_MV <= SUPPLY_MV && p->chip + 1 >= i)
			p->chip = i;
	}
}

/* ------------------------------------------------------------------ the temperature */

/* Whole degrees in the upper byte, bit 7 is another half, bit 0 the sign. */
static int degrees(u32 v)
{
	int t = (int)(v >> 8 & 0xff) * 1000 + (v & 0x80 ? 500 : 0);

	return v & 1 ? -t : t;
}

/* The warmest of the chip's eight places, in 1/1000 degree. The block belongs to the driver of the processors (../../cpu-dvfs-4), which
 * switches it on, sets it up, and lets it switch the tablet off by itself when it gets too hot. Without that driver there is no
 * temperature. A read of the block without its clock would stop the processor for good, so nothing comes between the look at the clock
 * and the read. */
int gk_heat(struct gk20a *g, int *t)
{
	int ok = 1, most = -1000000;
	u32 i, v = 0;

	g->os.quiet(g->os.context, 1);
	for (i = 0; i <= THERM_SENSORS && ok; ++i) {
		ok = (gk_soc(g, GK_CAR, CAR_ENB_U) & CAR_U_THERMAL) && !(gk_soc(g, GK_CAR, CAR_RST_U) & CAR_U_THERMAL);
		if (!ok)
			break;
		v = gk_soc(g, GK_THERMAL, i < THERM_SENSORS ? THERM_STATUS1(i) : THERM_TRIP);
		if (i == THERM_SENSORS)
			ok = (v & THERM_TRIP_GPU) && (v >> 16 & 0xff) >= 80 && (v >> 16 & 0xff) <= 105;
		else if (!(v & THERM_VALID))
			ok = 0;
		else if (degrees(v) > most)
			most = degrees(v);
	}
	g->os.quiet(g->os.context, 0);
	if (ok)
		*t = most;
	return ok;
}

/* ------------------------------------------------------------------ the PLL */

/* Until the bit is there. Not gk_poll(): this is never given up in the middle because somebody is in a hurry, and it is short. */
static int until(struct gk20a *g, u32 r, u32 bit, u32 us)
{
	const u64 end = gk_now(g) + us;
	int late;
	u32 v;

	for (;;) {
		late = gk_now(g) >= end;
		v = gk_rd(g, r);
		if (gk_bad(v)) {
			gk_say(g, "BAD ", r, v);
			return GK_REGISTER;
		}
		if (v & bit)
			return GK_OK;
		if (late) {
			gk_say(g, "LATE", r, v);
			return GK_CLOCK;
		}
		gk_wait(g, 2);
	}
}

static int slide(struct gk20a *g, u32 n)
{
	const u32 how = trim_sys_gpcpll_ndiv_slowdown_slowdown_using_pll_m() | trim_sys_gpcpll_ndiv_slowdown_en_dynramp_m();
	u32 coeff = gk_rd(g, trim_sys_gpcpll_coeff_r());
	int e;

	if (gk_bad(coeff))
		return GK_REGISTER;
	if (trim_sys_gpcpll_coeff_ndiv_v(coeff) == n)
		return GK_OK;
	gk_mask(g, trim_sys_gpcpll_cfg2_r(), trim_sys_gpcpll_cfg2_pll_stepa_m(), trim_sys_gpcpll_cfg2_pll_stepa_f(0x2b));
	gk_mask(g, trim_sys_gpcpll_cfg3_r(), trim_sys_gpcpll_cfg3_pll_stepb_m(), trim_sys_gpcpll_cfg3_pll_stepb_f(0xb));
	gk_mask(g, trim_sys_gpcpll_ndiv_slowdown_r(), trim_sys_gpcpll_ndiv_slowdown_slowdown_using_pll_m(),
		trim_sys_gpcpll_ndiv_slowdown_slowdown_using_pll_yes_f());
	gk_wait(g, 1);
	gk_mask(g, trim_sys_gpcpll_coeff_r(), trim_sys_gpcpll_coeff_ndiv_m(), trim_sys_gpcpll_coeff_ndiv_f(n));
	gk_wait(g, 1);
	gk_mask(g, trim_sys_gpcpll_ndiv_slowdown_r(), trim_sys_gpcpll_ndiv_slowdown_en_dynramp_m(),
		trim_sys_gpcpll_ndiv_slowdown_en_dynramp_yes_f());
	gk_wait(g, 1);
	e = until(g, trim_gpc_bcast_gpcpll_ndiv_slowdown_debug_r(), SLIDE_DONE, SLIDE_US);
	gk_mask(g, trim_sys_gpcpll_ndiv_slowdown_r(), how, trim_sys_gpcpll_ndiv_slowdown_slowdown_using_pll_no_f() |
		trim_sys_gpcpll_ndiv_slowdown_en_dynramp_no_f());
	gk_rd(g, trim_sys_gpcpll_ndiv_slowdown_r());
	return e;
}

/* With the other divider: down to the lowest factor, away from the PLL, and back with the lowest factor. */
static int relock(struct gk20a *g, u32 halved)
{
	const u32 undivided = trim_sys_gpc2clk_out_vcodiv_by1_f();
	u32 cfg;
	int e = slide(g, SLOWEST_N);

	if (e)
		return e;
	gk_mask(g, trim_sys_gpc2clk_out_r(), trim_sys_gpc2clk_out_vcodiv_m(), trim_sys_gpc2clk_out_vcodiv_f(2));
	gk_wait(g, 2);
	gk_mask(g, trim_sys_sel_vco_r(), trim_sys_sel_vco_gpc2clk_out_m(), trim_sys_sel_vco_gpc2clk_out_bypass_f());
	cfg = gk_rd(g, trim_sys_gpcpll_cfg_r());
	if (!gk_bad(cfg) && trim_sys_gpcpll_cfg_iddq_v(cfg)) {
		gk_mask(g, trim_sys_gpcpll_cfg_r(), trim_sys_gpcpll_cfg_iddq_m(), trim_sys_gpcpll_cfg_iddq_power_on_v());
		gk_rd(g, trim_sys_gpcpll_cfg_r());
		gk_wait(g, 2);
	}
	gk_mask(g, trim_sys_gpcpll_cfg_r(), trim_sys_gpcpll_cfg_enable_m(), trim_sys_gpcpll_cfg_enable_no_f());
	gk_rd(g, trim_sys_gpcpll_cfg_r());
	gk_wr(g, trim_sys_gpcpll_coeff_r(), trim_sys_gpcpll_coeff_mdiv_f(1) | trim_sys_gpcpll_coeff_ndiv_f(SLOWEST_N) |
	      trim_sys_gpcpll_coeff_pldiv_f(halved));
	gk_mask(g, trim_sys_gpcpll_cfg_r(), trim_sys_gpcpll_cfg_enable_m(), trim_sys_gpcpll_cfg_enable_yes_f());
	cfg = gk_rd(g, trim_sys_gpcpll_cfg_r());
	if (!gk_bad(cfg) && (cfg & trim_sys_gpcpll_cfg_enb_lckdet_power_off_f()))
		gk_mask(g, trim_sys_gpcpll_cfg_r(), trim_sys_gpcpll_cfg_enb_lckdet_m(), trim_sys_gpcpll_cfg_enb_lckdet_power_on_f());
	e = until(g, trim_sys_gpcpll_cfg_r(), trim_sys_gpcpll_cfg_pll_lock_true_f(), LOCK_US);
	if (e)
		return e;
	gk_mask(g, trim_sys_sel_vco_r(), trim_sys_sel_vco_gpc2clk_out_m(), trim_sys_sel_vco_gpc2clk_out_vco_f());
	gk_wait(g, 2);
	gk_mask(g, trim_sys_gpc2clk_out_r(), trim_sys_gpc2clk_out_vcodiv_m(), undivided);
	return GK_OK;
}

/* The units' own count of their clock, 100 times 12 MHz long. gk_counted() takes it later: nobody has to wait for it. */
static void count(struct gk20a *g)
{
	gk_wr(g, trim_gpc_clk_cntr_ncgpcclk_cfg_r(0), trim_gpc_clk_cntr_ncgpcclk_cfg_reset_asserted_f());
	gk_wr(g, trim_gpc_clk_cntr_ncgpcclk_cfg_r(0), trim_gpc_clk_cntr_ncgpcclk_cfg_enable_asserted_f() |
	      trim_gpc_clk_cntr_ncgpcclk_cfg_write_en_asserted_f() | trim_gpc_clk_cntr_ncgpcclk_cfg_noofipclks_f(100));
	g->pace.count_at = gk_now(g);
}

void gk_counted(struct gk20a *g)
{
	struct gk_pace *p = &g->pace;
	u32 v;

	if (!p->count_at || gk_now(g) - p->count_at < 2100)	/* stock waits for 2000 us */
		return;
	p->count_at = 0;
	v = gk_rd(g, trim_gpc_clk_cntr_ncgpcclk_cnt_r(0));
	if (!gk_bad(v))
		p->counted[p->level] = trim_gpc_clk_cntr_ncgpcclk_cnt_value_v(v) * 120;	/* kHz */
}

/* The caller sees to it that the GPU has nothing to do. An error leaves the clock anywhere: the GPU needs a new start. */
int gk_set_level(struct gk20a *g, u32 level)
{
	struct gk_pace *p = &g->pace;
	const u64 begin = gk_now(g);
	u32 coeff;
	int e = GK_OK;

	if (!g->on || level > p->chip)
		return GK_CLOCK;
	if (level == p->level)
		return GK_OK;
	gk_counted(g);
	coeff = gk_rd(g, trim_sys_gpcpll_coeff_r());
	if (gk_bad(coeff))
		return GK_REGISTER;
	if (trim_sys_gpcpll_coeff_pldiv_v(coeff) != levels[level].halved)
		e = relock(g, levels[level].halved);
	if (!e)
		e = slide(g, levels[level].n);
	if (e) {
		gk_say(g, "PACE", p->level << 16 | level, (u32)e);
		return e;
	}
	p->us[p->level] += begin - p->entered;
	p->entered = gk_now(g);
	p->level = level;
	++p->changes;
	if (p->entered - begin > p->change_most_us)
		p->change_most_us = (u32)(p->entered - begin);
	count(g);
	return GK_OK;
}

/* start.c has just brought the PLL up. */
void gk_first_level(struct gk20a *g)
{
	struct gk_pace *p = &g->pace;

	p->level = p->want = p->lower = 0;
	p->entered = p->since = gk_now(g);
	p->busy = p->lower_since = p->count_at = 0;
}

/* Before the GPU is switched off: as slow as the PLL can be, so that what follows is the same as from the first level. Whoever does
 * not answer is switched off all the same. */
void gk_slow_down(struct gk20a *g)
{
	struct gk_pace *p = &g->pace;
	u32 cfg = gk_rd(g, trim_sys_gpcpll_cfg_r());

	if (!gk_bad(cfg) && trim_sys_gpcpll_cfg_enable_v(cfg))
		slide(g, SLOWEST_N);
	if (p->level)
		p->us[p->level] += gk_now(g) - p->entered;
	p->level = 0;
	p->entered = gk_now(g);
	p->count_at = 0;
}

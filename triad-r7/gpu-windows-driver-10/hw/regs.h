/* SPDX-License-Identifier: GPL-2.0 */
/* The registers: NVIDIA's own headers out of the stock kernel (8e2ed51f), unchanged, from the folders of the steps that
 * used them first; and the few words of the Tegra K1 around the GPU. */
#ifndef MOCHA_GK_REGS_H
#define MOCHA_GK_REGS_H
#include "gk20a.h"

#include "hw_bus_gk20a.h"
#include "hw_ccsr_gk20a.h"
#include "hw_ctxsw_prog_gk20a.h"
#include "hw_fb_gk20a.h"
#include "hw_fifo_gk20a.h"
#include "hw_flush_gk20a.h"
#include "hw_gmmu_gk20a.h"
#include "hw_gr_gk20a.h"
#include "hw_ltc_gk20a.h"
#include "hw_mc_gk20a.h"
#include "hw_pbdma_gk20a.h"
#include "hw_pri_ringmaster_gk20a.h"
#include "hw_pri_ringstation_fbp_gk20a.h"
#include "hw_pri_ringstation_gpc_gk20a.h"
#include "hw_pri_ringstation_sys_gk20a.h"
#include "hw_proj_gk20a.h"
#include "hw_ram_gk20a.h"
#include "hw_therm_gk20a.h"
#include "hw_timer_gk20a.h"
#include "hw_top_gk20a.h"
#include "hw_trim_gk20a.h"

/* not in the headers: the GPU's own clock (../../gpu-copy-engine/README.md) */
#define TIMER_TIME_0		0x009400
#define TIMER_TIME_1		0x009410

/* clocks and resets */
#define CAR_RST_H		0x008
#define CAR_RST_U		0x00c
#define CAR_ENB_H		0x014
#define   CAR_H_I2C5		(1u << 15)
#define   CAR_H_FUSE		(1u << 7)
#define CAR_ENB_U		0x018
#define   CAR_U_THERMAL		(1u << 14)
#define CAR_MISC_ENB		0x048
#define   CAR_FUSES_SEEN	(1u << 28)
#define CAR_OSC_CTRL		0x050
#define CAR_ENB_X		0x280
#define CAR_RST_X		0x28c
#define CAR_ENB_H_SET		0x328
#define CAR_RST_X_SET		0x290
#define CAR_RST_X_CLR		0x294
#define   CAR_X_GPU		(1u << 24)
#define CAR_PLLP_OUTC		0x67c
#define   CAR_PWR_OFF		0x00030000u	/* pll_p_out5 as the boot loader leaves it */
#define   CAR_PWR_204		0x02030000u	/* PLLP / 2, the clock of the GPU's "pwr" */

/* fuses: tegra12_speedo.c, fuse.h */
#define FUSE_SKU		0x910
#define   SKU_OF_THE_TABLET	0x27
#define FUSE_GPU_SPEEDO		0x930		/* "CPU speedo 2" */
#define FUSE_GPU_IDDQ		0xa28

/* temperatures: tegra11_soctherm.c */
#define THERM_SENSORS		8
#define THERM_STATUS1(i)	(0x0d0 + 0x20 * (i))
#define   THERM_VALID		(1u << 31)
#define THERM_TRIP		0x080		/* bits 16 to 23: at how many degrees memory and graphics switch the tablet off */
#define   THERM_TRIP_GPU	(1u << 26)

#define SLIDE_DONE		(1u << 24)	/* of trim_gpc_bcast_gpcpll_ndiv_slowdown_debug_r() */

/* power management controller, from 0x7000e000 */
#define PMC_GPU_RG		0x6d4		/* bit 0: the GPU's rail is clamped */

/* memory controller */
#define MC_INTSTATUS		0x000
#define MC_ERR_STATUS		0x008
#define MC_ERR_ADR		0x00c
#define MC_HOTRESET_CTRL_1	0x970
#define MC_HOTRESET_STAT_1	0x974
#define   MC_GPU		(1u << 2)

struct gk_pair { u32 r, v; };

#define CLASS_3D		0xa297			/* KEPLER_C */
#define CLASS_COMPUTE		0xa0c0			/* KEPLER_COMPUTE_A */

/* what every file uses: common.c */
u32 gk_rd(struct gk20a *g, u32 r);
void gk_wr(struct gk20a *g, u32 r, u32 v);
void gk_mask(struct gk20a *g, u32 r, u32 clear, u32 set);
u32 gk_soc(struct gk20a *g, u32 block, u32 r);
void gk_soc_put(struct gk20a *g, u32 block, u32 r, u32 v);
void gk_wait(struct gk20a *g, u32 us);
void gk_at(struct gk20a *g, u32 at);
u64 gk_now(struct gk20a *g);
int gk_bad(u32 v);						/* what a register reads that does not answer */
int gk_poll(struct gk20a *g, u32 r, u32 mask, u32 want, u32 us);	/* GK_OK, GK_REGISTER, GK_TIMEOUT, GK_STOPPED */
void gk_say(struct gk20a *g, const char *what, u32 a, u32 b);	/* four letters into the notes */
int gk_take(struct gk20a *g, struct gk_memory *m, u32 bytes, int map);
void gk_zero(struct gk_memory *m);
void gk_barrier(struct gk20a *g);

/* power.c */
int gk_power_up(struct gk20a *g);
void gk_power_down(struct gk20a *g);

/* mm.c */
int gk_fb_flush(struct gk20a *g);
int gk_l2_invalidate(struct gk20a *g);
int gk_l2_flush(struct gk20a *g, int invalidate);
int gk_window_start(struct gk20a *g);
u32 gk_window_read(struct gk20a *g, u32 at);
void gk_window_write(struct gk20a *g, u32 at, u32 v);

/* fifo.c */
#define USERD_AT		0x1000			/* in the window */
int gk_fifo_reset(struct gk20a *g);
int gk_fifo_start(struct gk20a *g);
void gk_fifo_stop(struct gk20a *g);
int gk_bind(struct gk20a *g, struct gk_channel *c);
int gk_bind_all(struct gk20a *g);			/* after a new start */
void gk_enable_channel(struct gk20a *g, struct gk_channel *c, int on);
int gk_fifo_service(struct gk20a *g);			/* GK_OK or GK_FAULT, with g->fault filled in */
int gk_run(struct gk20a *g, struct gk_channel *c, const u32 *words, u32 count, u32 us);	/* own words, to the end */

/* start.c */
void gk_units_reset(struct gk20a *g, u32 units);

/* gating.c */
extern const struct gk_pair gk_gate_slcg[64], gk_gate_perf[4], gk_gate_blcg[76], gk_gate_pg[102];

/* gr.c, context.c, irq.c */
int gk_netlist(struct gk20a *g);
int gk_gr_prepare(struct gk20a *g);			/* memory, once */
int gk_gr_unit(struct gk20a *g);			/* switched on, without firmware: enough for the copy engine */
int gk_gr_start(struct gk20a *g);			/* firmware and setup */
void gk_gr_stop(struct gk20a *g);
int gk_gr_idle(struct gk20a *g, u32 us);
int gk_gr_fe_idle(struct gk20a *g, u32 us);
int gk_gr_method(struct gk20a *g, u32 method, u32 data, u32 *answer, u32 clear, u32 ok, u32 fail, u32 us);
int gk_gr_service(struct gk20a *g);
void gk_bundles(struct gk20a *g, int *error);		/* the list that makes the first context */
int gk_context_start(struct gk20a *g, struct gk_channel *c);	/* a bound channel gets its graphics state */
int gk_golden(struct gk20a *g, struct gk_channel *c);	/* the state that all others begin with */
int gk_irq_start(struct gk20a *g);
void gk_irq_stop(struct gk20a *g);

#endif

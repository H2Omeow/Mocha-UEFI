/* SPDX-License-Identifier: GPL-2.0 */
/*
 * Interrupts: all of them on the GPU's first line, "stall". The routine at the interrupt level only shuts the line and
 * says that there is something; gk_service() looks at the units, as the stock driver's thread does (gk20a.c,
 * gk20a_intr_thread_stall), and opens the line again. It may be called at any other time, too: it does not matter to it
 * whether an interrupt arrived. So nothing hangs if one is lost, and no storm is possible, because the line stays shut
 * until a thread has looked.
 */
#include "regs.h"

#define ACK_US	4000			/* stock: 100 rounds of 20 to 40 us */

int gk_irq_start(struct gk20a *g)
{
	gk_wr(g, bus_intr_0_r(), gk_rd(g, bus_intr_0_r()));	/* registers that did not answer, as stock */
	gk_wr(g, bus_intr_en_0_r(), bus_intr_en_0_pri_squash_m() | bus_intr_en_0_pri_fecserr_m() |
	      bus_intr_en_0_pri_timeout_m());
	gk_wr(g, mc_intr_mask_1_r(), 0);	/* the second line is not used */
	gk_wr(g, mc_intr_en_1_r(), mc_intr_en_1_inta_disabled_f());
	gk_wr(g, mc_intr_mask_0_r(), mc_intr_0_pgraph_pending_f() | mc_intr_0_pfifo_pending_f() |
	      mc_intr_0_priv_ring_pending_f() | mc_intr_0_ltc_pending_f() | mc_intr_0_pbus_pending_f());
	g->pending = 0;
	g->irq = 1;
	gk_barrier(g);
	gk_wr(g, mc_intr_en_0_r(), mc_intr_en_0_inta_hardware_f());
	return gk_bad(gk_rd(g, mc_intr_en_0_r())) ? GK_REGISTER : GK_OK;
}

void gk_irq_stop(struct gk20a *g)
{
	if (g->irq) {
		gk_wr(g, mc_intr_en_0_r(), mc_intr_en_0_inta_disabled_f());
		gk_rd(g, mc_intr_en_0_r());
		g->irq = 0;
		gk_barrier(g);
		g->os.settle(g->os.context);	/* from here on gk_interrupt() touches no register */
	}
	g->pending = 0;
}

int gk_interrupt(struct gk20a *g)
{
	u32 v;

	if (!g->irq)
		return 0;
	v = g->os.read(g->os.context, GK_BAR0, mc_intr_0_r());
	g->os.write(g->os.context, GK_BAR0, mc_intr_en_0_r(), mc_intr_en_0_inta_disabled_f());
	g->os.read(g->os.context, GK_BAR0, mc_intr_en_0_r());
	g->pending = 1;
	return v != 0;
}

/* A register that nobody answered for. Only counted: what matters shows elsewhere. */
static int ring_service(struct gk20a *g)
{
	u32 status0 = gk_rd(g, pri_ringmaster_intr_status0_r()), status1 = gk_rd(g, pri_ringmaster_intr_status1_r());

	if (!g->odd[0]++)
		gk_say(g, "RING", status0, status1);
	if (status0 & 7)			/* the ring itself is broken; stock resets it, here all starts anew */
		return GK_REGISTER;
	gk_mask(g, pri_ringmaster_command_r(), pri_ringmaster_command_cmd_m(), pri_ringmaster_command_cmd_ack_interrupt_f());
	return gk_poll(g, pri_ringmaster_command_r(), pri_ringmaster_command_cmd_m(), 0, ACK_US);
}

static void bus_service(struct gk20a *g)
{
	u32 v = gk_rd(g, bus_intr_0_r());

	if (!g->odd[1]++) {
		gk_say(g, "BUS ", v, gk_rd(g, timer_pri_timeout_save_0_r()));
		gk_say(g, "BUS2", gk_rd(g, timer_pri_timeout_save_1_r()), gk_rd(g, timer_pri_timeout_fecs_errcode_r()));
	}
	gk_wr(g, bus_intr_0_r(), v);
}

int gk_service(struct gk20a *g)
{
	u32 v;
	int e = GK_OK;

	if (!g->on)
		return GK_STOPPED;
	g->pending = 0;
	gk_barrier(g);
	v = gk_rd(g, mc_intr_0_r());
	if (gk_bad(v)) {
		g->fault_in = GK_IN_REGISTER;
		g->fault[0] = v;
		return GK_REGISTER;
	}
	/* These two are always asked: they know what they have, also while nothing is let through to the line. The command unit
	 * first, because it knows the address if a unit has asked for a page that is not there. */
	e = gk_fifo_service(g);
	if (!e)
		e = gk_gr_service(g);
	if (!e && (v & mc_intr_0_priv_ring_pending_f()))
		e = ring_service(g);
	if (!e && (v & mc_intr_0_ltc_pending_f())) {
		++g->odd[2];
		gk_wr(g, ltc_ltc0_ltss_intr_r(), gk_rd(g, ltc_ltc0_ltss_intr_r()));
	}
	if (!e && (v & mc_intr_0_pbus_pending_f()))
		bus_service(g);
	if (!e && g->irq) {			/* after an error the line stays shut: the way out is a new start */
		gk_wr(g, mc_intr_en_0_r(), mc_intr_en_0_inta_hardware_f());
		gk_rd(g, mc_intr_en_0_r());
	}
	return !e && g->broken ? GK_REGISTER : e;
}

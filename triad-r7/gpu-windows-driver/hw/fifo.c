/* SPDX-License-Identifier: GPL-2.0 */
/*
 * The command unit: channels, the runlist, submissions and what goes wrong with them.
 *
 * A channel is an instance block (where its page directory is, where its ring is, its saved state), a ring of "run these
 * words" entries, and 512 bytes of USERD, whose GP_PUT word starts it. Setup and order are those of the stock
 * fifo_gk20a.c and channel_gk20a.c, run on the board in ../../gpu-fifo-enable to ../../gpu-copy-engine. Every channel is
 * on runlist 0, the only one, and every submission ends with a fence: wait for idle, write a number, raise an interrupt.
 */
#include "regs.h"

#define SLOT_WORDS	16				/* one fence in the page of our own words */
#define SLOTS		(4096 / 4 / SLOT_WORDS)
#define RUNLIST_US	100000
#define PREEMPT_US	500000

/* the host's methods, board-proven in this form: one header a word */
#define METHOD(m)	(0x20010000u | (m) >> 2)
#define SEM_ADDRESS_HI	0x10
#define SEM_ADDRESS_LO	0x14
#define SEM_VALUE	0x18
#define SEM_START	0x1c
#define   SEM_RELEASE	2				/* after everything before it is through */
#define SEM_INTERRUPT	0x20

/* F1 to F16. All as stock, except that the channels' interrupt goes to the first interrupt line and not to the second,
 * as in nouveau (engine/fifo/gk104.c, uevent_init), so that one line is enough. */
int gk_fifo_reset(struct gk20a *g)
{
	gk_wr(g, timer_pri_timeout_r(), timer_pri_timeout_period_f(0x186a0) | timer_pri_timeout_en_en_enabled_f());
	gk_units_reset(g, mc_enable_pfifo_enabled_f() | mc_enable_ce2_enabled_f());
	gk_wr(g, mc_enable_pb_r(), mc_enable_pb_sel_f(mc_enable_pb_0_enabled_v(), 0));

	gk_wr(g, fifo_intr_0_r(), 0xffffffff);
	gk_wr(g, fifo_intr_en_0_r(), 0xffffffff);
	gk_wr(g, fifo_intr_en_1_r(), 0);

	gk_mask(g, pbdma_intr_stall_r(0), pbdma_intr_stall_lbreq_enabled_f(), 0);
	gk_wr(g, pbdma_intr_0_r(0), 0xffffffff);
	gk_wr(g, pbdma_intr_en_0_r(0), ~pbdma_intr_en_0_lbreq_enabled_f());
	gk_wr(g, pbdma_intr_1_r(0), 0xffffffff);
	gk_wr(g, pbdma_intr_en_1_r(0), ~pbdma_intr_en_0_lbreq_enabled_f());
	gk_wr(g, fifo_intr_runlist_r(), 0xffffffff);

	gk_mask(g, fifo_fb_timeout_r(), fifo_fb_timeout_period_m(), fifo_fb_timeout_period_max_f());
	gk_mask(g, pbdma_timeout_r(0), pbdma_timeout_period_m(), pbdma_timeout_period_max_f());
	gk_mask(g, fifo_pb_timeout_r(), fifo_pb_timeout_detection_enabled_f(), 0);
	gk_wr(g, fifo_eng_timeout_r(), 100000 | fifo_eng_timeout_detection_enabled_f());
	return gk_bad(gk_rd(g, fifo_eng_timeout_r())) ? GK_REGISTER : GK_OK;
}

/* The unit starts to watch the USERD part of the window. */
int gk_fifo_start(struct gk20a *g)
{
	gk_wr(g, fifo_bar1_base_r(), fifo_bar1_base_ptr_f(USERD_AT >> 12) | fifo_bar1_base_valid_true_f());
	return gk_bad(gk_rd(g, fifo_bar1_base_r())) ? GK_REGISTER : GK_OK;
}

void gk_fifo_stop(struct gk20a *g)
{
	gk_wr(g, fifo_bar1_base_r(), 0);
	gk_wr(g, fifo_intr_en_0_r(), 0);
	gk_wr(g, fifo_intr_en_1_r(), 0);
}

/* ------------------------------------------------------------------ the runlist */

static int runlist(struct gk20a *g)
{
	struct gk_memory *m = &g->runlist[g->runlist_now ^ 1];
	volatile u32 *entry = m->cpu;
	u32 i, count = 0;
	int e;

	for (i = 0; i < GK_CHANNELS; ++i)
		if (g->channel[i].bound) {
			entry[2 * count] = i;
			entry[2 * count++ + 1] = 0;
		}
	gk_barrier(g);
	if (count)
		gk_wr(g, fifo_runlist_base_r(), fifo_runlist_base_ptr_f((u32)(m->pa >> 12)) | fifo_runlist_base_target_vid_mem_f());
	gk_wr(g, fifo_runlist_r(), fifo_runlist_engine_f(0) | fifo_eng_runlist_length_f(count));
	e = gk_poll(g, fifo_eng_runlist_r(0), fifo_eng_runlist_pending_true_f(), 0, RUNLIST_US);
	g->runlist_now ^= 1;
	return e;
}

void gk_enable_channel(struct gk20a *g, struct gk_channel *c, int on)
{
	gk_mask(g, ccsr_channel_r(c->id), 0, on ? ccsr_channel_enable_set_true_f() : ccsr_channel_enable_clr_true_f());
}

/* Takes the channel off the hardware and its state into memory. The units read and write an instance block through the L2:
 * what is dirty there must not come down later, on top of what the processor writes next, and what is clean must not be
 * found again. The stock driver gets there by the flush that ends every unmapping (gk20a_free_channel()); nouveau does it
 * whenever the processor touches such memory (nvkm/subdev/instmem/gk20a.c). */
static int take_off(struct gk20a *g, struct gk_channel *c)
{
	int e;

	gk_wr(g, fifo_preempt_r(), fifo_preempt_chid_f(c->id) | fifo_preempt_type_channel_f());
	e = gk_poll(g, fifo_preempt_r(), fifo_preempt_pending_true_f(), 0, PREEMPT_US);
	return e ? e : gk_l2_flush(g, 1);
}

/* ------------------------------------------------------------------ channels */

static u32 userd_at(const struct gk_channel *c)
{
	return USERD_AT + c->id * ram_userd_chan_size_v();
}

static void directory(struct gk_channel *c)
{
	volatile u32 *inst = c->instance.cpu;

	inst[ram_in_page_dir_base_lo_w()] = ram_in_page_dir_base_target_vid_mem_f() | ram_in_page_dir_base_vol_true_f() |
					    ram_in_page_dir_base_lo_f((u32)(c->root >> 12));
	inst[ram_in_page_dir_base_hi_w()] = ram_in_page_dir_base_hi_f((u32)(c->root >> 32));
	inst[ram_in_adr_limit_lo_w()] = (u32)((1ull << GK_VA_BITS) - 1);
	inst[ram_in_adr_limit_hi_w()] = ram_in_adr_limit_hi_f((u32)(((1ull << GK_VA_BITS) - 1) >> 32));
}

/* The instance block as stock fills it (channel_gk20a_setup_ramfc, _commit_userd) */
static void instance(struct gk20a *g, struct gk_channel *c)
{
	volatile u32 *fc = c->instance.cpu, *userd = g->userd.cpu + c->id * ram_userd_chan_size_v() / 4;
	u64 at = g->userd.pa + c->id * ram_userd_chan_size_v();
	u32 i, log = 0;

	gk_zero(&c->instance);
	while (1u << log < GK_RING)
		++log;
	fc[ram_fc_gp_base_w()] = pbdma_gp_base_offset_f((u32)(c->ring.va >> pbdma_gp_base_rsvd_s()));
	fc[ram_fc_gp_base_hi_w()] = pbdma_gp_base_hi_offset_f((u32)(c->ring.va >> 32)) | pbdma_gp_base_hi_limit2_f(log);
	fc[ram_fc_signature_w()] = pbdma_signature_hw_valid_f() | pbdma_signature_sw_zero_f();
	fc[ram_fc_formats_w()] = pbdma_formats_gp_fermi0_f() | pbdma_formats_pb_fermi1_f() | pbdma_formats_mp_fermi0_f();
	fc[ram_fc_pb_header_w()] = pbdma_pb_header_priv_user_f() | pbdma_pb_header_method_zero_f() |
				   pbdma_pb_header_subchannel_zero_f() | pbdma_pb_header_level_main_f() |
				   pbdma_pb_header_first_true_f() | pbdma_pb_header_type_inc_f();
	fc[ram_fc_subdevice_w()] = pbdma_subdevice_id_f(1) | pbdma_subdevice_status_active_f() |
				   pbdma_subdevice_channel_dma_enable_f();
	fc[ram_fc_target_w()] = pbdma_target_engine_sw_f();
	fc[ram_fc_acquire_w()] = pbdma_acquire_retry_man_2_f() | pbdma_acquire_retry_exp_2_f() |
				 pbdma_acquire_timeout_exp_max_f() | pbdma_acquire_timeout_man_max_f() |
				 pbdma_acquire_timeout_en_disable_f();
	fc[ram_fc_eng_timeslice_w()] = fifo_eng_timeslice_timeout_128_f() | fifo_eng_timeslice_timescale_3_f() |
				       fifo_eng_timeslice_enable_true_f();
	fc[ram_fc_pb_timeslice_w()] = fifo_pb_timeslice_timeout_16_f() | fifo_pb_timeslice_timescale_0_f() |
				      fifo_pb_timeslice_enable_true_f();
	fc[ram_fc_chid_w()] = ram_fc_chid_id_f(c->id);
	fc[ram_fc_userd_w()] = pbdma_userd_target_vid_mem_f() | pbdma_userd_addr_f((u32)(at >> ram_userd_base_shift_v()));
	fc[ram_fc_userd_hi_w()] = pbdma_userd_target_vid_mem_f() | pbdma_userd_hi_addr_f((u32)(at >> 32));
	directory(c);
	for (i = 0; i < ram_userd_chan_size_v() / 4; ++i)
		userd[i] = 0;
	c->put = c->entries = c->waiting = 0;
	c->sequence = 0;
	*(volatile u32 *)c->fence.cpu = 0;
	gk_barrier(g);
}

/* The hardware learns of the channel. */
int gk_bind(struct gk20a *g, struct gk_channel *c)
{
	instance(g, c);
	c->graphics = 0;
	gk_mask(g, ccsr_channel_r(c->id), ccsr_channel_runlist_f(~0u), ccsr_channel_runlist_f(0));
	gk_wr(g, ccsr_channel_inst_r(c->id), ccsr_channel_inst_ptr_f((u32)(c->instance.pa >> ram_in_base_shift_v())) |
	      ccsr_channel_inst_target_vid_mem_f() | ccsr_channel_inst_bind_true_f());
	gk_enable_channel(g, c, 1);
	c->bound = 1;
	return runlist(g);
}

static void unbind(struct gk20a *g, struct gk_channel *c)
{
	int e, r;

	gk_enable_channel(g, c, 0);
	e = take_off(g, c);
	c->bound = 0;
	r = runlist(g);
	gk_wr(g, ccsr_channel_inst_r(c->id), ccsr_channel_inst_ptr_f(0) | ccsr_channel_inst_bind_false_f());
	if (e || r)
		gk_say(g, "UNBD", c->id, (u32)e << 8 | (u32)r);
}

struct gk_channel *gk_open(struct gk20a *g, u64 root)
{
	struct gk_channel *c = 0, *n;
	u32 i;

	for (i = 0; i < GK_CHANNELS; ++i) {		/* one whose memory is there already, if there is */
		n = &g->channel[i];
		if (!n->used && (!c || (n->made && !c->made)))
			c = n;
	}
	if (!c)
		return 0;
	c->id = (u32)(c - g->channel);
	if (gk_take(g, &c->instance, 4096, GK_NOT_MAPPED) || gk_take(g, &c->ring, GK_RING * 8, GK_READ_ONLY) ||
	    gk_take(g, &c->methods, SLOTS * SLOT_WORDS * 4, GK_READ_ONLY) || gk_take(g, &c->fence, 4096, GK_READ_WRITE))
		return 0;
	c->made = 1;
	c->used = 1;
	c->bound = c->graphics = 0;
	c->root = 0;
	c->maps = 0;
	if (root && gk_set_root(g, c, root)) {
		c->used = 0;
		return 0;
	}
	return c;
}

void gk_close(struct gk20a *g, struct gk_channel *c)
{
	if (c->bound && g->on)
		unbind(g, c);
	c->bound = c->used = c->graphics = 0;
	c->root = 0;
}

/* Another page directory, or none for now. The channel must have nothing to do; it keeps its state. */
int gk_set_root(struct gk20a *g, struct gk_channel *c, u64 root)
{
	int e;

	if (c->root == root)
		return GK_OK;
	c->root = root;
	c->maps = 0;
	if (!g->on)
		return GK_OK;				/* the next start does the rest */
	if (!c->bound) {
		e = root ? gk_bind(g, c) : GK_OK;
		return e || !root ? e : gk_context_start(g, c);
	}
	gk_enable_channel(g, c, 0);
	e = take_off(g, c);
	directory(c);
	gk_barrier(g);
	if (root)
		gk_enable_channel(g, c, 1);
	return e;
}

int gk_bind_all(struct gk20a *g)
{
	u32 i;
	int e = GK_OK;

	for (i = 0; i < GK_CHANNELS && !e; ++i)
		if (g->channel[i].used && g->channel[i].root && !g->channel[i].bound)
			e = gk_bind(g, &g->channel[i]);
	return e;
}

/* ------------------------------------------------------------------ submissions */

int gk_done(struct gk20a *g, const struct gk_channel *c)
{
	(void)g;
	return *(volatile u32 *)c->fence.cpu == c->sequence;
}

/* Hands the pieces over and a fence behind them. Fence numbers and slots follow each other; there is room for a new
 * submission as long as the ring and the slots of the unfinished ones are left alone. */
int gk_submit(struct gk20a *g, struct gk_channel *c, const struct gk_segment *s, u32 count)
{
	volatile u32 *ring = c->ring.cpu, *w;
	u32 i, slot;
	int e;

	if (!g->on || !c->bound || !c->root)
		return GK_STOPPED;
	if (gk_done(g, c))
		c->entries = c->waiting = 0;
	if (c->entries + count + 1 > GK_RING - 1 || c->waiting == SLOTS)
		return GK_TIMEOUT;
	for (i = 0; i < count; ++i)			/* nothing is written unless all of it is right */
		if (!s[i].bytes || (s[i].bytes & 3) || (s[i].va & 3) || s[i].bytes / 4 > 0x1fffff ||
		    s[i].va + s[i].bytes > 1ull << GK_VA_BITS)
			return GK_FAULT;
	/* The MMU may have looked at the entries of new pages when there was nothing in them, for another channel in the same
	 * address space, or because their neighbours were asked for. Stock, at this place: "invalidate tlb if it's dirty". */
	if (c->maps != g->maps) {
		e = gk_flush_tlb(g, c->root);
		if (e)
			return e;
		c->maps = g->maps;
	}
	for (i = 0; i < count; ++i) {
		ring[2 * c->put] = (u32)s[i].va;
		ring[2 * c->put + 1] = (u32)(s[i].va >> 32) | pbdma_gp_entry1_length_f(s[i].bytes / 4);
		c->put = (c->put + 1) % GK_RING;
	}
	if (!++c->sequence)				/* 0 is what a new channel starts from */
		++c->sequence;
	slot = c->sequence % SLOTS;
	w = (volatile u32 *)c->methods.cpu + slot * SLOT_WORDS;
	w[0] = METHOD(SEM_ADDRESS_HI);
	w[1] = (u32)(c->fence.va >> 32);
	w[2] = METHOD(SEM_ADDRESS_LO);
	w[3] = (u32)c->fence.va;
	w[4] = METHOD(SEM_VALUE);
	w[5] = c->sequence;
	w[6] = METHOD(SEM_START);
	w[7] = SEM_RELEASE;
	w[8] = METHOD(SEM_INTERRUPT);
	w[9] = 0;
	ring[2 * c->put] = (u32)c->methods.va + slot * SLOT_WORDS * 4;
	ring[2 * c->put + 1] = (u32)(c->methods.va >> 32) | pbdma_gp_entry1_length_f(10);
	c->put = (c->put + 1) % GK_RING;
	c->entries += count + 1;
	++c->waiting;
	gk_barrier(g);
	gk_window_write(g, userd_at(c) + 4 * ram_userd_gp_put_w(), c->put);
	return GK_OK;
}

int gk_finish(struct gk20a *g, struct gk_channel *c, u32 us)
{
	u64 end = gk_now(g) + us;
	u32 step = 2, rounds = 0;
	int late, e;

	for (;;) {
		late = gk_now(g) >= end;
		if (g->pending || late || !(++rounds & 7)) {	/* an error counts, whether the fence came or not */
			e = gk_service(g);
			if (e)
				return e;
		}
		if (gk_done(g, c))
			return GK_OK;
		if (late) {
			gk_say(g, "SLOW", c->id, c->sequence);
			gk_say(g, "PUT ", c->put, gk_window_read(g, userd_at(c) + 4 * ram_userd_gp_get_w()));
			return GK_TIMEOUT;
		}
		if (g->os.stop(g->os.context))
			return GK_STOPPED;
		g->os.rest(g->os.context, step);
		if (step < 1000 && !(rounds & 7))
			step += step;
	}
}

/* Words of our own, up to a page, through the channel to the end. */
int gk_run(struct gk20a *g, struct gk_channel *c, const u32 *words, u32 count, u32 us)
{
	volatile u32 *job;
	struct gk_segment s;
	u32 i;
	int e = gk_take(g, &c->job, 4096, GK_READ_ONLY);

	if (e || count > 1024)
		return e ? e : GK_FAULT;
	if (!gk_done(g, c)) {				/* the page may still be in use */
		e = gk_finish(g, c, us);
		if (e)
			return e;
	}
	job = c->job.cpu;
	for (i = 0; i < count; ++i)
		job[i] = words[i];
	s.va = c->job.va;
	s.bytes = count * 4;
	e = gk_submit(g, c, &s, 1);
	return e ? e : gk_finish(g, c, us);
}

/* ------------------------------------------------------------------ interrupts and errors */

/* What the PBDMA may say. The first three groups end the channel in the stock driver (fifo_gk20a.c, the masks of
 * gk20a_init_fifo_setup_sw); the rest it only acknowledges. */
#define PB_DEVICE	(0x1u | 0x2 | 0x4 | 0x8 | 0x10 | 0x20 | 0x40 | 0x80 | 0x200 | 0x400 | 0x800 | 0x1000 | 0x100000 | 0x8000000)
#define PB_CHANNEL	(0x2000u | 0x4000 | 0x8000 | 0x10000 | 0x20000 | 0x40000 | 0x80000 | 0x200000 | 0x400000 | 0x40000000 | \
			 0x80000000)
#define PB_RESTART	(0x800000u | 0x4000000)		/* "device", and a wait on a semaphore that took too long */

/* Looks at what the unit reports and acknowledges what is no error: a new runlist, a finished job, a slow switch. For an
 * error g->fault says what: the flags; for an MMU fault the unit and its four words, otherwise what the PBDMA held. An
 * error is not acknowledged: the way out is a new start. */
int gk_fifo_service(struct gk20a *g)
{
	const u32 fatal = fifo_intr_0_bind_error_pending_f() | fifo_intr_0_pio_error_pending_f() |
			  fifo_intr_0_chsw_error_pending_f() | fifo_intr_0_fb_flush_timeout_pending_f() |
			  fifo_intr_0_lb_error_pending_f() | fifo_intr_0_dropped_mmu_fault_pending_f() |
			  fifo_intr_0_mmu_fault_pending_f();
	u32 v = gk_rd(g, fifo_intr_0_r()), pb = 0, pb1 = 0, sched = 0, i;
	int bad;

	if (gk_bad(v)) {
		g->fault_in = GK_IN_REGISTER;
		g->fault[0] = v;
		return GK_REGISTER;
	}
	bad = (v & fatal) != 0;
	if (v & fifo_intr_0_pbdma_intr_pending_f()) {
		pb = gk_rd(g, pbdma_intr_0_r(0));
		pb1 = gk_rd(g, pbdma_intr_1_r(0));
		if ((pb & (PB_DEVICE | PB_CHANNEL | PB_RESTART)) || pb1)
			bad = 1;
	}
	if (v & fifo_intr_0_sched_error_pending_f()) {
		sched = gk_rd(g, fifo_intr_sched_error_r());
		if (fifo_intr_sched_error_code_f(sched) != fifo_intr_sched_error_code_ctxsw_timeout_v())
			bad = 1;
	}
	if (!bad) {
		if (sched) {				/* a job may take its time; how long is Windows' business */
			++g->odd[3];
			gk_wr(g, fifo_intr_0_r(), fifo_intr_0_sched_error_reset_f());
		}
		if (pb) {
			gk_wr(g, pbdma_intr_0_r(0), pb);
			gk_wr(g, fifo_intr_0_r(), fifo_intr_0_pbdma_intr_pending_f());
		}
		if (v & fifo_intr_0_runlist_event_pending_f()) {
			gk_wr(g, fifo_intr_runlist_r(), gk_rd(g, fifo_intr_runlist_r()));
			gk_wr(g, fifo_intr_0_r(), fifo_intr_0_runlist_event_pending_f());
		}
		if (v & fifo_intr_0_channel_intr_pending_f())
			gk_wr(g, fifo_intr_0_r(), fifo_intr_0_channel_intr_pending_f());
		return GK_OK;
	}
	g->fault[0] = v;
	g->fault_in = GK_IN_COMMANDS;
	if (v & fifo_intr_0_mmu_fault_pending_f()) {
		g->fault_in = GK_IN_MMU;
		g->fault[1] = gk_rd(g, fifo_intr_mmu_fault_id_r());
		for (i = 0; i < 31 && !(g->fault[1] >> i & 1); ++i)
			;
		g->fault[2] = gk_rd(g, fifo_intr_mmu_fault_inst_r(i));
		g->fault[3] = gk_rd(g, fifo_intr_mmu_fault_lo_r(i));
		g->fault[4] = gk_rd(g, fifo_intr_mmu_fault_hi_r(i));
		g->fault[5] = gk_rd(g, fifo_intr_mmu_fault_info_r(i));
	} else {
		g->fault[1] = pb;
		g->fault[2] = gk_rd(g, pbdma_pb_header_r(0));
		g->fault[3] = gk_rd(g, pbdma_method0_r(0));
		g->fault[4] = gk_rd(g, pbdma_data0_r(0));
		g->fault[5] = pb1 ? pb1 : gk_rd(g, pbdma_channel_r(0));
	}
	g->fault[6] = gk_rd(g, fifo_engine_status_r(0));
	g->fault[7] = sched;
	gk_say(g, "FALT", g->fault[0], g->fault[1]);
	gk_say(g, "FAL2", g->fault[3], g->fault[5]);
	return GK_FAULT;
}

/* The information word: reason in bits 0 to 3, "write" in bit 7 (nouveau, engine/fifo/gk104.c). */
int gk_page_fault(const struct gk20a *g, u64 *va, int *write)
{
	if (g->fault_in != GK_IN_MMU)
		return 0;
	*va = (u64)(g->fault[4] & 0xff) << 32 | g->fault[3];
	*write = g->fault[5] >> 7 & 1;
	return 1;
}

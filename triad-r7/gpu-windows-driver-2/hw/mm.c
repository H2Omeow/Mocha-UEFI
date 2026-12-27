/* SPDX-License-Identifier: GPL-2.0 */
/*
 * The way to memory: flushes, the TLB, and the window (BAR1) through which the processor reaches the command unit's
 * USERD words. Order and limits of the stock mm_gk20a.c; run on the board from ../../gpu-memory-path on.
 */
#include "regs.h"

#define FLUSH_US	50000			/* stock waits 8 ms at most and then goes on; here the GPU is given up, so
						 * it gets more */
#define WINDOW_BYTES	0x8000000		/* stock: 128 MiB, though BAR1 shows only the first 16 */

static int flush(struct gk20a *g, u32 r)
{
	gk_wr(g, r, 1);				/* bit 0: pending, bit 1: outstanding */
	return gk_poll(g, r, 3, 0, FLUSH_US);
}

/* Everything written so far has reached the L2 or the memory. */
int gk_fb_flush(struct gk20a *g)
{
	return flush(g, flush_fb_flush_r());
}

/* Clean lines of the L2 are dropped: the next reads go to memory. */
int gk_l2_invalidate(struct gk20a *g)
{
	return flush(g, flush_l2_system_invalidate_r());
}

/* Dirty lines of the L2 go to memory. */
int gk_l2_flush(struct gk20a *g, int invalidate)
{
	int e = flush(g, flush_l2_flush_dirty_r());

	return e || !invalidate ? e : gk_l2_invalidate(g);
}

/* After every change of the page tables of an address space, new entries included: the MMU also keeps that there was
 * nothing. The L2 comes first, because the tables are read through it (stock: update_gmmu_pde_locked; nouveau: whenever the
 * processor has written to them). */
int gk_flush_tlb(struct gk20a *g, u64 root)
{
	u64 end;
	u32 v;
	int e;

	if (!g->on)
		return GK_OK;			/* it starts empty */
	gk_barrier(g);
	e = gk_l2_invalidate(g);
	if (e)
		return e;
	for (end = gk_now(g) + FLUSH_US;;) {	/* room for one more request */
		v = gk_rd(g, fb_mmu_ctrl_r());
		if (gk_bad(v))
			return GK_REGISTER;
		if (fb_mmu_ctrl_pri_fifo_space_v(v))
			break;
		if (gk_now(g) >= end)
			return GK_TIMEOUT;
		gk_wait(g, 5);
	}
	gk_wr(g, fb_mmu_invalidate_pdb_r(),
	      fb_mmu_invalidate_pdb_addr_f((u32)(root >> 12)) | fb_mmu_invalidate_pdb_aperture_vid_mem_f());
	gk_wr(g, fb_mmu_invalidate_r(), fb_mmu_invalidate_all_va_true_f() | fb_mmu_invalidate_trigger_f(1));
	return gk_poll(g, fb_mmu_ctrl_r(), 1u << 15, 1u << 15, FLUSH_US);	/* all requests taken */
}

u32 gk_window_read(struct gk20a *g, u32 at)
{
	return g->on ? g->os.read(g->os.context, GK_BAR1, at) : 0xffffffff;
}

void gk_window_write(struct gk20a *g, u32 at, u32 v)
{
	if (g->on)
		g->os.write(g->os.context, GK_BAR1, at, v);
}

/* The window shows one thing, the USERD of all channels from USERD_AT on. */
int gk_window_start(struct gk20a *g)
{
	volatile u32 *inst = g->bar1_instance.cpu, *root = g->bar1_root.cpu, *leaf = g->bar1_leaf.cpu, *userd = g->userd.cpu;
	u32 i, was;
	int e;

	for (i = 0; i < g->userd.bytes >> 12; ++i) {
		leaf[2 * (i + (USERD_AT >> 12))] = gmmu_pte_valid_true_f() |
						   gmmu_pte_address_sys_f((u32)(g->userd.pa >> 12) + i);
		leaf[2 * (i + (USERD_AT >> 12)) + 1] = gmmu_pte_aperture_video_memory_f() | gmmu_pte_vol_true_f();
	}
	root[0] = gmmu_pde_aperture_big_invalid_f() | gmmu_pde_size_full_f();
	root[1] = gmmu_pde_address_small_sys_f((u32)(g->bar1_leaf.pa >> 12)) | gmmu_pde_aperture_small_video_memory_f() |
		  gmmu_pde_vol_small_true_f();
	inst[ram_in_page_dir_base_lo_w()] = ram_in_page_dir_base_target_vid_mem_f() | ram_in_page_dir_base_vol_true_f() |
					    ram_in_page_dir_base_lo_f((u32)(g->bar1_root.pa >> 12));
	inst[ram_in_page_dir_base_hi_w()] = ram_in_page_dir_base_hi_f((u32)(g->bar1_root.pa >> 32));
	inst[ram_in_adr_limit_lo_w()] = WINDOW_BYTES | 0xfff;
	inst[ram_in_adr_limit_hi_w()] = 0;
	gk_barrier(g);

	gk_wr(g, fb_mmu_ctrl_r(), (gk_rd(g, fb_mmu_ctrl_r()) & ~fb_mmu_ctrl_vm_pg_size_f(~0u)) | fb_mmu_ctrl_vm_pg_size_128kb_f());
	gk_wr(g, bus_bar1_block_r(), bus_bar1_block_target_vid_mem_f() | bus_bar1_block_mode_virtual_f() |
	      bus_bar1_block_ptr_f((u32)(g->bar1_instance.pa >> bus_bar1_block_ptr_shift_v())));
	e = gk_fb_flush(g);
	if (!e)
		e = gk_fb_flush(g);
	if (!e)
		e = gk_flush_tlb(g, g->bar1_root.pa);
	if (e)
		return e;

	/* stock: what the processor writes shows in the window, and the other way round */
	was = userd[0];
	userd[0] = 0x33;
	gk_barrier(g);
	i = gk_window_read(g, USERD_AT);
	if (i != 0x33) {
		gk_say(g, "WIN1", i, userd[0]);
		return GK_WINDOW;
	}
	gk_window_write(g, USERD_AT, 0x55);
	i = gk_window_read(g, USERD_AT);
	if (i != 0x55) {
		gk_say(g, "WIN2", i, userd[0]);
		return GK_WINDOW;
	}
	if (userd[0] != 0x55) {				/* it may still be on its way: stock only says so */
		e = gk_l2_flush(g, 0);
		gk_say(g, "WIN3", userd[0], e);
	}
	gk_window_write(g, USERD_AT, was);
	return GK_OK;
}

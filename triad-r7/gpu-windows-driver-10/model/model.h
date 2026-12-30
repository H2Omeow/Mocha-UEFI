/* SPDX-License-Identifier: GPL-2.0 */
/*
 * A GK20A in software, to try the driver with: ../test/host.c on this computer, and the "model" build of the driver in a
 * virtual machine. It has the parts that ../hw talks to: rail, clamp and power chip bus, clock, ring, page tables with a TLB
 * that forgets nothing by itself, not even that there was no page, an L2 that keeps what it read, also of a channel's
 * instance block and of the page tables, the command unit, the copy engine, and of the graphics unit the firmware's side of
 * the conversation, a clear, the 2D engine, and the methods that the chip hands to the driver.
 *
 * It shows whether the driver does what its author meant, with memory and all the ways out. It is no proof for the chip:
 * how the chip answers is written here from the same documents and board records that the driver was written from.
 */
#ifndef MOCHA_GK20A_MODEL_H
#define MOCHA_GK20A_MODEL_H
#include "../hw/gk20a.h"

struct gk_model_io {
	void *context;
	void *(*page)(void *context, u64 pa);		/* the processor's address of a page of memory; NULL: no memory there */
	void (*leave)(void *context, void *page);	/* it is not needed any more */
	void (*trouble)(void *context, const char *what, u32 a, u32 b);	/* the driver did what it must not do */
	u64 (*time)(void *context);			/* microseconds */
};

#define GK_MODEL_LINES 64				/* of a page each: the real one has 128 KB in lines of 128 bytes */
#define GK_MODEL_TLB 64					/* of 16 pages each */

struct gk_model_channel {
	u32 instance, get, words, stuck;		/* words done of the entry it is in; stuck: 1 waits for memory, 2 for the
							 * driver, 3 for good */
	int enabled, listed, pending, loaded, holds;
	u32 held[3];					/* directory and limit, from when the channel was put on */
	u32 semaphore[4], copy[8], remap[3], target[9], clip[2], color[4], class[8];
	u32 flat[0x240];				/* the 2D engine's methods, by their number / 4 */
};

struct gk_model {
	struct gk_model_io io;
	u32 *bar0;					/* 16 MiB, from the caller */

	u32 found;					/* stands in the registers of which only a part may be changed */

	/* what may be broken */
	int no_remap, fault_remap, no_clear, no_firmware, no_lock, no_window, no_ramp;

	/* around the GPU */
	u32 clamp, reset, clock, hold, rail;
	u32 i2c_sent[8], i2c_count, i2c_status, i2c_register, i2c_received, i2c_have;
	u32 fuses_hidden, fuse_clock;			/* the bit that shows them is not set; their clock */
	u32 sku, speedo;
	int measured, armed, heat;			/* the driver of the processors has the temperatures on, and the switch-off; 1/1000 degree. armed 2: at 127 degrees */
	int alive, clean;				/* clean: the registers are as after switching on */

	struct { u32 directory, first, table, entry[16][2]; int valid; } tlb[GK_MODEL_TLB];
	struct { u64 pa; int valid, dirty; u32 data[1024]; } l2[GK_MODEL_LINES];
	u32 l2_next;
	struct gk_model_channel channel[GK_CHANNELS];
	u32 busy;					/* how often the next flush still says "pending" */
	u32 code[2][80 * 64], data[2][2048], port[2][2];
	u32 mailbox;
	u64 ready;					/* when the firmware will have started; 0: not started */
	int within;					/* a job is being done */

	/* the PLL: what it makes now, and the rest of a slide */
	u32 n;						/* the factor that it is at, not the one that is wished */
	u64 ramp;					/* when the slide will be done; 0: none */
	u64 counted;					/* since when the units count their clock; 0: they do not */

	/* for whoever looks */
	u32 fastest, relocks, slides;			/* MHz */
	u32 *log, logged, room;				/* pairs: every store to a register of the GPU */
	u32 jobs, copies, clears, faults, switched_on, preempted, blits, wrong_blits;
	u64 blit_to;					/* where the last 2D copy went */
};

void gk_model_reset(struct gk_model *m);			/* as the boot loader leaves the tablet */
u32 gk_model_read(struct gk_model *m, u32 block, u32 offset);
void gk_model_write(struct gk_model *m, u32 block, u32 offset, u32 value);
void gk_model_step(struct gk_model *m);				/* jobs that wait for something look again */
int gk_model_line(struct gk_model *m);				/* the interrupt line */
u32 gk_model_mhz(struct gk_model *m);				/* the units' clock now; 0: the PLL is not theirs */
int gk_model_off(const struct gk_model *m);			/* is all as it was before the driver came? */

#endif

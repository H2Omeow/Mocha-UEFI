/* SPDX-License-Identifier: GPL-2.0 */
/*
 * The GK20A of the Tegra K1 without an operating system: power, clock, memory, command unit, graphics unit, copy engine.
 *
 * Order and values follow NVIDIA's own driver for this tablet (MiPadLinux/android_kernel_xiaomi_mocha 8e2ed51f,
 * drivers/gpu/nvgpu and its predecessors in drivers/video/tegra/host, GPL-2.0), whose register headers are used as they
 * are. Up to the start of the graphics firmware everything has run on the board (../../gpu-power-on to
 * ../../gpu-graphics-firmware). What comes after it is compared with the stock code on the host: ../test/stock.py.
 *
 * Nothing here knows Windows. The one who uses it (../km/gk20a.c, ../test) gives it a table of functions. One caller at a
 * time, except gk_interrupt() and gk_clock().
 */
#ifndef MOCHA_GK20A_H
#define MOCHA_GK20A_H

typedef unsigned char u8;
typedef signed char s8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long long u64;
typedef long long s64;

/* register blocks, with the physical address of offset 0 */
enum {
	GK_BAR0,			/* 0x57000000, 16 MiB: the registers of the GPU */
	GK_BAR1,			/* 0x58000000, 16 MiB: a window into memory through the GPU's page tables */
	GK_CAR,				/* 0x60006000: clocks and resets */
	GK_PMC,				/* 0x7000e000: the clamp between the GPU's rail and the rest */
	GK_MC,				/* 0x70019000: the memory controller */
	GK_I2C,				/* 0x7000d000: the bus to the power chip */
	GK_FUSE,			/* 0x7000f000: what the factory has burnt into the chip, from 0x800 on */
	GK_THERMAL,			/* 0x700e2000: the temperatures; belongs to the driver of the processors */
	GK_BLOCKS
};

struct gk_os {
	void *context;
	u32 (*read)(void *context, u32 block, u32 offset);
	void (*write)(void *context, u32 block, u32 offset, u32 value);
	void (*wait)(void *context, u32 us);			/* at least that long */
	void (*rest)(void *context, u32 us);			/* about that long, less if gk_interrupt() left something */
	u64 (*time)(void *context);				/* microseconds */
	void (*barrier)(void *context);				/* memory written before is seen by the GPU after it */
	void *(*take)(void *context, u32 bytes, u64 *pa);	/* zeroed, one piece, whole pages, kept for good */
	u64 (*map)(void *context, u64 pa, u32 pages, u32 how);	/* GPU address in every address space; 0: none */
	int (*stop)(void *context);				/* someone wants all waits to end */
	void (*settle)(void *context);				/* returns when no gk_interrupt() or gk_clock() is running */
	void (*stage)(void *context, u32 at);			/* the start has come to GK_AT_xxx */
	int (*bus)(void *context, int take);			/* the power chip's bus: take it, 0 = somebody else keeps it; give
								 * it back */
	void (*quiet)(void *context, int on);			/* nothing else runs on this processor until it is taken back */
};

/* how a page is mapped. The GPU's L2 is only used for what the processor does not touch while the GPU does: stock does
 * the same, and both flush and invalidate it around the exceptions. */
enum { GK_NOT_MAPPED, GK_READ_WRITE, GK_READ_ONLY, GK_CACHED };

/* memory that both sides see */
struct gk_memory {
	u32 *cpu;
	u64 pa, va;
	u32 bytes;
};

/* why something did not work */
enum {
	GK_OK = 0,
	GK_NO_MEMORY,
	GK_BUS,				/* the power chip's bus is in use or does not answer */
	GK_START_STATE,			/* the GPU is not as the boot loader leaves it, nor as this code leaves it */
	GK_POWER,			/* a step of switching on did not read back */
	GK_CHIP,			/* not a GK20A */
	GK_CLOCK,			/* the PLL did not lock */
	GK_REGISTER,			/* a register read as an error word */
	GK_WINDOW,			/* BAR1 does not show the memory behind it */
	GK_TIMEOUT,
	GK_FAULT,			/* the GPU reported an error in what it was given */
	GK_FIRMWARE,			/* the graphics firmware is missing, not the known one, or did not start */
	GK_UNITS,			/* another number of graphics units than this code is for */
	GK_STOPPED,			/* gk_os.stop said so */
	GK_COPY,			/* the copy test left wrong words */
	GK_PIXELS,			/* the graphics unit left wrong pixels */
	GK_LAST
};

/* where the start is, or was when it failed */
enum {
	GK_AT_NOTHING, GK_AT_MEMORY, GK_AT_STATE, GK_AT_POWER, GK_AT_RING, GK_AT_CLOCK, GK_AT_COMMAND_UNIT, GK_AT_WINDOW,
	GK_AT_GRAPHICS_RESET, GK_AT_FIRMWARE, GK_AT_GRAPHICS_SETUP, GK_AT_CHANNEL, GK_AT_GOLDEN, GK_AT_COPY, GK_AT_FILL,
	GK_AT_GRAPHICS_TEST, GK_AT_CHANNELS, GK_AT_DONE
};

/* which unit reported the last error */
enum { GK_IN_NOTHING, GK_IN_REGISTER, GK_IN_MMU, GK_IN_COMMANDS, GK_IN_GRAPHICS };

#define GK_VA_BITS		36
#define GK_KERNEL_ENTRY		511		/* of a page directory: the 128 MiB that are the same in all of them */
#define GK_CHANNELS		64
#define GK_RING			128		/* entries */
#define GK_NOTES		96
#define GK_DUMP			64
#define GK_WORDS		1024		/* one job of our own */
#define GK_TURN_WIDE		256		/* pictures are turned in squares of so many pixels */
#define GK_TURN_ROWS		16

struct gk_note { u32 what, a, b, us; };		/* what: four letters */

struct gk_channel {
	u32 id;
	int used, made, bound, graphics;
	struct gk_memory instance, ring, methods, fence, job, image, patch;	/* methods: the fences; job: one page of our own words */
	u32 patches;				/* pairs in the patch buffer */
	u64 root;				/* its page directory */
	u32 maps;				/* gk20a.maps when the TLB last forgot that address space; 0: never */
	u32 put;				/* next free ring entry */
	u32 entries, waiting;			/* ring entries and submissions since it had nothing to do */
	u32 sequence;				/* of the last submission */
};

struct gk_segment { u64 va; u32 bytes; };

/* lists of register values out of the firmware file: where they are in it */
struct gk_list { u32 at, bytes, count; };

/* clock.c and pace.c: how fast the units run. Level 0 is the 252 MHz that every start begins with. */
#define GK_LEVELS		10
enum {							/* what keeps the clock down */
	GK_HELD_CHIP = 1,				/* more would need more voltage, or the chip is not the known one */
	GK_HELD_SETTING = 2, GK_HELD_SESSION = 4,	/* somebody wants it so; the last session with a fast clock did not end well */
	GK_HELD_ERRORS = 8, GK_HELD_NO_HEAT = 16, GK_HELD_HOT = 32
};
struct gk_pace {
	/* told by the caller */
	u32 most, least;			/* MHz; 0: nothing is wanted */
	int hold;				/* stay at level 0 */
	u32 errors;				/* of the GPU at a higher level than 0 that no program has made */

	/* the chip */
	u32 sku, speedo, leakage;
	u32 chip;				/* the highest level for the voltage that there is */
	u32 needs[GK_LEVELS];			/* mV */

	u32 level, top, why;			/* now; the highest that is allowed now; GK_HELD_xxx */
	u32 want, lower, load;			/* for the work: level, the most that was wanted since it is less, 1/1000 */
	u64 since, busy, lower_since;
	u32 wish;				/* level + 1 that a program wants, until then */
	u64 wish_until;
	int heat_known, heat, hottest;		/* 1/1000 degree */
	u32 cool;				/* the highest level for the temperature */
	u64 heat_at, cool_at;

	u32 changes, change_most_us;
	u64 entered, us[GK_LEVELS];		/* how long it was at each level */
	u64 count_at;
	u32 counted[GK_LEVELS];			/* kHz, as the units have counted their clock; 0: not yet */
};

struct gk20a {
	struct gk_os os;

	/* told by the caller before gk_prepare() */
	const u8 *firmware;			/* NETB_img.bin, or NULL: no graphics unit */
	u32 firmware_bytes;
	u64 kernel_leaf;			/* page table that os.map() writes, for the last entry of a directory */

	/* state */
	int prepared, on, irq, graphics;	/* irq: gk_interrupt() may touch registers */
	int remap, no_remap;			/* the copy engine can fill by itself; it was tried and it cannot */
	volatile u32 pending;			/* gk_interrupt() left something for gk_service() */
	u32 at, error;				/* GK_AT_xxx, GK_xxx */
	u32 broken;				/* registers that did not answer when a part of them was to be changed */
	u32 maps;				/* how often something was mapped, for all address spaces */
	u32 boot0, enables;
	u32 pll_us, ready_us, start_us;		/* how long the PLL, the firmware and all of the start took */
	u32 image_bytes, zcull_bytes, counter_bytes;
	u32 fault_in;				/* the last error: GK_IN_xxx */
	u32 fault[8];				/* and what that unit said, see its service function */

	struct gk_memory bar1_instance, bar1_root, bar1_leaf, userd, runlist[2], debug, root;
	u32 runlist_now;
	struct gk_memory bundle, pool, attribute, access_map, golden;
	u8 golden_valid;

	/* graphics unit, read from the chip */
	u32 fbps, zculls;

	/* from the firmware file */
	struct gk_list bundles, methods, contexts, others, code[2], data[2];	/* [0] FECS, [1] GPCCS */

	struct gk_channel channel[GK_CHANNELS];
	struct gk_channel *own;			/* for the tests and the golden image */
	struct gk_memory scratch;		/* four pages for the tests */
	struct gk_memory pattern;		/* one page, all of one value: what fills are copied from without "remap" */
	struct gk_memory turner;		/* two squares of a picture: before and after the processor has turned it */
	u32 strip[GK_TURN_WIDE * GK_TURN_ROWS];	/* what it holds in its cache of that */
	u32 words[GK_WORDS];			/* the job that is being put together */

	struct gk_pace pace;

	u32 notes;				/* how many were made */
	struct gk_note note[GK_NOTES];
	u32 dump[GK_DUMP];			/* the firmware's processor, when it did not answer */
	u32 dumped;
	u32 methods_done;			/* software methods carried out for a channel */
	u32 odd[4];				/* interrupts that were only acknowledged: ring, bus, L2, scheduler */
};

/* start.c */
int gk_prepare(struct gk20a *g);			/* once: takes all memory */
int gk_start(struct gk20a *g, int graphics);		/* from "off" to "tested" */
void gk_stop(struct gk20a *g);				/* to "off", from anywhere */

/* clock.c */
u32 gk_mhz(u32 level);
void gk_chip(struct gk20a *g);				/* once: what the fuses say, and how fast that chip may run */
int gk_heat(struct gk20a *g, int *t);			/* 0: nobody measures the temperature, or the chip would not switch itself off */
int gk_set_level(struct gk20a *g, u32 level);		/* while the GPU has nothing to do; an error: it needs a new start */
void gk_counted(struct gk20a *g);
void gk_first_level(struct gk20a *g);
void gk_slow_down(struct gk20a *g);

/* pace.c */
int gk_pace(struct gk20a *g);				/* before each piece of work; an error: the GPU needs a new start */
void gk_worked(struct gk20a *g, u64 us);		/* after it: how long it took */
int gk_pace_idle(struct gk20a *g);			/* there was nothing to do for a while */
void gk_wish(struct gk20a *g, u32 mhz, u32 us);		/* for a test: that speed for so long; 0: by itself again */

/* fifo.c */
struct gk_channel *gk_open(struct gk20a *g, u64 root);	/* a channel for that address space; NULL: none left */
void gk_close(struct gk20a *g, struct gk_channel *c);
int gk_set_root(struct gk20a *g, struct gk_channel *c, u64 root);
int gk_submit(struct gk20a *g, struct gk_channel *c, const struct gk_segment *s, u32 count);	/* ends with a fence */
int gk_done(struct gk20a *g, const struct gk_channel *c);	/* everything submitted has finished */
int gk_finish(struct gk20a *g, struct gk_channel *c, u32 us);	/* waits; does not need the interrupts */

/* mm.c */
int gk_flush_tlb(struct gk20a *g, u64 root);

/* copy.c: complete on return; addresses in the channel's address space */
int gk_copy(struct gk20a *g, struct gk_channel *c, u64 to, u64 from, u64 bytes, u32 us);
int gk_fill(struct gk20a *g, struct gk_channel *c, u64 to, u32 pattern, u64 bytes, u32 us);

/* blit.c */
enum {						/* pixel formats, by the numbers of the 2D engine */
	GK_RGBA16F = 0xca, GK_BGRA8 = 0xcf, GK_RGB10A2 = 0xd1, GK_RGBA8 = 0xd5, GK_BGR10A2 = 0xdf, GK_BGRX8 = 0xe6, GK_B5G6R5 = 0xe8,
	GK_RGBX8 = 0xf9
};
struct gk_surface {
	u64 va;
	u32 width, height;
	u32 pitch;				/* bytes from line to line; 0: in blocks of 64 bytes by 8 lines times a power of two */
	u32 blocks;				/* that power in bits 4 to 7, as in the 3D engine's word */
	u32 format;
};
struct gk_rect { int left, top, right, bottom; };
struct gk_blit {
	struct gk_surface to, from;
	struct gk_rect dst, src;
	u32 fill, color;			/* fill: no source, all of one color, 0xAARRGGBB */
};
u64 gk_surface_bytes(const struct gk_surface *s);
int gk_blit_ok(const struct gk_blit *b);
int gk_blit(struct gk20a *g, struct gk_channel *c, const struct gk_blit *b, const struct gk_rect *part, u32 count, u32 us);
/* The same, turned: 1, 2, 3 quarters to the left. b->dst and the parts are where the turned picture goes; no fills. */
int gk_turn(struct gk20a *g, struct gk_channel *c, const struct gk_blit *b, u32 turn, const struct gk_rect *part, u32 count, u32 us);
int gk_show(struct gk20a *g, const struct gk_blit *b, u32 turn, u32 us);	/* GK_NO_MEMORY: refused, nothing was done */

/* irq.c */
int gk_interrupt(struct gk20a *g);			/* at the interrupt level: was it ours? */
int gk_service(struct gk20a *g);			/* what it left: GK_OK or the reason why the GPU needs a new start */
int gk_page_fault(const struct gk20a *g, u64 *va, int *write);	/* was the last error an address that is not mapped? */

/* the GPU's own clock; 0 while it is not running. At any level, under the same rule as gk_interrupt(). */
#define GK_CLOCK_HZ		12000000
u64 gk_clock(struct gk20a *g);

#endif

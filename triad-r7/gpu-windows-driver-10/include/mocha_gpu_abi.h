/* What a user-mode program and mochagpu.sys say to each other: private data of the adapter, of allocations and of
 * submissions. Plain C types, so that the test program, the Direct3D driver (../../gpu-direct3d) and the kernel driver share
 * it. Versions 2 and 3 of the driver only gave meaning to words that were "reserved" and zero, so the number is still 1 and every
 * half works with every other one. */
#pragma once

#define MOCHA_GPU_ABI 1

/* Virtual addresses: 36 bits; the last 128 MiB belong to the kernel driver in every process. */
#define MOCHA_GPU_VA_BITS       36
#define MOCHA_GPU_KERNEL_VA     0xff8000000ull
#define MOCHA_GPU_KERNEL_BYTES  0x8000000ull

/* D3DKMTQueryAdapterInfo(KMTQAITYPE_UMDRIVERPRIVATE) */
typedef struct _MOCHA_GPU_ADAPTER {
	unsigned magic;			/* MOCHA_GPU_MAGIC */
	unsigned abi, bytes;		/* MOCHA_GPU_ABI, size of this structure */
	unsigned boot0;			/* 0x0ea000a1 */
	unsigned chipset;		/* 0xea */
	unsigned engine;		/* MOCHA_GPU_ENGINE_xxx */
	unsigned clock_khz;
	unsigned gpcs, tpcs;
	unsigned class_3d, class_compute, class_copy, class_2d, class_m2mf;
	unsigned graphics_ready;	/* the 3D engine has its firmware and a golden context */
	unsigned features;		/* MOCHA_GPU_FEATURE_xxx; version 1 of the driver: 0 */
	unsigned reserved[2];
} MOCHA_GPU_ADAPTER;

#define MOCHA_GPU_MAGIC         0x4147504d	/* "MPGA" */
#define MOCHA_GPU_FEATURE_PRESENT 1	/* the kernel driver copies pictures to windows by itself */
#define MOCHA_GPU_FEATURE_DESKTOP 2	/* the screen belongs to this adapter: the desktop program and all others draw with it */
#define MOCHA_GPU_ENGINE_NONE   0
#define MOCHA_GPU_ENGINE_SOFT   1	/* the test engine: copies and fills by the processor */
#define MOCHA_GPU_ENGINE_GK20A  2

/* D3DKMTEscape(D3DKMT_ESCAPE_DRIVERPRIVATE): the caller fills in magic, abi and bytes, the driver the rest. The same
 * structure is in the registry, see ../km/record.c. Numbers and register words only: ../test/record.py explains them. */
#define MOCHA_GPU_NOTES 96
#define MOCHA_GPU_DUMP  64
typedef struct _MOCHA_GPU_STATE {
	unsigned magic;			/* MOCHA_GPU_STATE_MAGIC */
	unsigned abi, bytes;
	unsigned engine;		/* MOCHA_GPU_ENGINE_xxx */
	unsigned at, error;		/* GK_AT_xxx, GK_xxx of ../hw/gk20a.h: the last start */
	unsigned on, graphics, remap;
	unsigned starts, stops;		/* since the device was started; stops: after an error */
	unsigned boot0, enables, broken;
	unsigned pll_us, ready_us, start_us;
	unsigned image_bytes, zcull_bytes, counter_bytes, fbps, zculls;
	unsigned fault_in, fault[8], odd[4];
	unsigned methods_done, dumped;
	unsigned interrupts, last;	/* last: GK_xxx that ended the last work */
	unsigned dump[MOCHA_GPU_DUMP];
	unsigned notes;			/* made so far; the oldest are overwritten */
	struct { unsigned what, a, b, us; } note[MOCHA_GPU_NOTES];
} MOCHA_GPU_STATE;

#define MOCHA_GPU_STATE_MAGIC   0x5347504d	/* "MPGS" */

/* Only in the registry, beside the state: how long the work takes. Written after 1, 4, 16, 64 ... pictures or buffers. */
typedef struct _MOCHA_GPU_TIMES {
	unsigned magic;			/* MOCHA_GPU_TIMES_MAGIC */
	unsigned abi, bytes;
	unsigned buffers;		/* of programs, each until the driver knew that it was done */
	unsigned quick;			/* of these: done before the driver had to sleep */
	unsigned buffer_ms, buffer_most_us;
	unsigned pictures;		/* copied to windows */
	unsigned rectangles, picture_ms, picture_most_us;
	unsigned width, height;		/* the last one: its place in the window */
	unsigned from_format, from_blocks, to_format, to_pitch;
	unsigned fine;			/* how often the system clock was made finer */
} MOCHA_GPU_TIMES;

#define MOCHA_GPU_TIMES_MAGIC   0x5447504d	/* "MPGT" */

/* Only in the registry: where the interrupt gets lost, if it does. Taken when a buffer is done and before anything is
 * acknowledged, so that the GPU's line should be up. Loads only. */
#define MOCHA_GPU_SAMPLES 3
typedef struct _MOCHA_GPU_LINES {
	unsigned magic;			/* MOCHA_GPU_LINES_MAGIC */
	unsigned abi, bytes;
	unsigned samples, interrupts;	/* interrupts: that have arrived so far */
	unsigned vector[2];		/* the two lines as Windows calls them; at the interrupt controller they are 189, 190 */
	struct {
		unsigned gpu[6];	/* what is pending, let through, and the mask: first line, then second line */
		unsigned control, type;	/* of the interrupt controller */
		/* the words that hold the first line, a bit, a byte or two bits of it: 29, 1 and 26 */
		unsigned group, enabled, pending, active, priority, processors, edge;
		unsigned older[4];	/* the older controller: arrived, forced, let through, kind; the first line is bit 29 */
	} sample[MOCHA_GPU_SAMPLES];
} MOCHA_GPU_LINES;

#define MOCHA_GPU_LINES_MAGIC   0x4e47504d	/* "MPGN" */

/* Only in the registry: the screen, if this driver has it. Written after 1, 4, 16, 64 ... pictures and at the end. */
typedef struct _MOCHA_GPU_SCREEN {
	unsigned magic;			/* MOCHA_GPU_SCREEN_MAGIC */
	unsigned abi, bytes;
	unsigned buffers;		/* pictures without gaps that the driver has: 2, or 1 */
	unsigned asked;			/* pictures that Windows wanted to be shown */
	unsigned drawn, redrawn;	/* copies; redrawn: of these, the same picture again */
	unsigned hidden, lost, status;	/* not copied: nothing was to be seen; an error, and the last one */
	unsigned shown, frames, late;	/* pictures that the panel has taken; frames reported; boundaries that did not come */
	unsigned period_us;		/* from frame to frame, as measured */
	unsigned copy_ms, copy_most_us, wait_most_us;	/* wait: from the wish until the picture is there */
	unsigned mode, switches, switches_failed, mode_status, underflows;
	unsigned width, height, format, layout, plain;	/* the last picture; plain: the processor may draw into it */
	unsigned by_cpu;		/* of the copies: by the processor, because the GPU was off */
	/* from version 4 of the driver on */
	unsigned turn, turns;		/* how the tablet is held, 0 to 3 quarters; how often that changed */
	unsigned turned, turned_placed;	/* copies that the driver had to turn: told in the desktop's coordinates, in the panel's */
	unsigned turned_whole;		/* pictures for the whole screen that nobody had turned */
	/* from version 6 on */
	unsigned flips, flips_bare;	/* pictures that programs handed over for the whole screen; of these, without a buffer */
	unsigned refused, refused_flags, refused_status, refused_size;	/* calls of Present that got no; the last one: size of its buffer */
	unsigned nameless;		/* wishes for a program's picture without saying which allocation it is */
	unsigned age_ms, vsync;		/* when this was written, from the start of the screen; Windows wants to hear of every frame */
	/* from version 7 on; the times are from the start of the screen */
	unsigned composers, composer_ms;	/* how many devices the desktop program has made; when the first */
	unsigned first_ms;		/* when a program had handed over its first picture for the whole screen */
	unsigned replugs, replug_status, given_up;	/* how often the panel was unplugged and plugged in because none came; it did not help */
	/* from version 8 on */
	unsigned upright, upright_status;	/* places in the registry that said "sideways" when the driver started; the last answer */
	unsigned dropped, rescues, corrected;	/* how often the desktop program dropped its picture unseen; the panel was plugged in anew
						   because of that; places in the registry that said "sideways" then */
} MOCHA_GPU_SCREEN;

#define MOCHA_GPU_SCREEN_MAGIC  0x4347504d	/* "MPGC" */

/* D3DKMTEscape(D3DKMT_ESCAPE_DRIVERPRIVATE), and the same in the registry: how fast the GPU runs, from version 9 of the driver on. The
 * caller fills in magic, abi, bytes and wish_mhz. */
#define MOCHA_GPU_LEVELS 10
typedef struct _MOCHA_GPU_CLOCK {
	unsigned magic;			/* MOCHA_GPU_CLOCK_MAGIC */
	unsigned abi, bytes;
	unsigned wish_mhz;		/* not 0: for three seconds that speed or the next lower one, if nothing is against it */
	unsigned mhz;			/* now, or when it had work last */
	unsigned most_mhz;		/* the most that is allowed now */
	unsigned chip_mhz;		/* the most that this chip can do with the voltage that it has */
	unsigned held;			/* why most_mhz is not the last one of the list: MOCHA_GPU_HELD_xxx */
	unsigned sku, speedo, leakage;	/* burnt into the chip */
	unsigned heat_known;
	int heat, hottest;		/* 1/1000 degree: the warmest place of the chip */
	unsigned load;			/* 1/1000: how much of the time it worked, looked at every 50 ms */
	unsigned changes, change_most_us, errors;
	unsigned set_most, set_least;	/* MHz, the service's settings ClockMax and ClockMin; 0: none */
	struct { unsigned mhz, needs_mv, counted_khz, ms; } level[MOCHA_GPU_LEVELS];	/* counted: by the GPU itself, 0 not yet */
} MOCHA_GPU_CLOCK;

#define MOCHA_GPU_CLOCK_MAGIC   0x5047504d	/* "MPGP" */
#define MOCHA_GPU_HELD_CHIP     1	/* more would need more voltage, or the chip is not the known one */
#define MOCHA_GPU_HELD_SETTING  2
#define MOCHA_GPU_HELD_SESSION  4	/* the last session did not end well, or Windows is ending, or the desktop is not ours */
#define MOCHA_GPU_HELD_ERRORS   8
#define MOCHA_GPU_HELD_NO_HEAT  16	/* nobody measures the temperature: the driver of the processors does not run */
#define MOCHA_GPU_HELD_HOT      32

/* Private data of an allocation */
typedef struct _MOCHA_GPU_ALLOCATION {
	unsigned magic;			/* MOCHA_GPU_ALLOCATION_MAGIC */
	unsigned abi;
	unsigned long long bytes;
	unsigned flags;			/* MOCHA_GPU_ALLOC_xxx */
	unsigned format;		/* D3DDDIFORMAT, or 0 for a buffer */
	unsigned width, height, pitch;	/* pitch: bytes from line to line; 0 if it is not stored in lines */
	unsigned layout;		/* 0, or MOCHA_GPU_BLOCKS() of the first level */
} MOCHA_GPU_ALLOCATION;

#define MOCHA_GPU_ALLOCATION_MAGIC 0x4c47504d	/* "MPGL" */
#define MOCHA_GPU_BLOCKS(tile_mode) (0x80000000u | ((tile_mode) & 0xfff))	/* the 3D engine's word for the block size */
#define MOCHA_GPU_ALLOC_CPU      1	/* the processor may map it; always write-combined, as the GPU does not see the cache */

#define MOCHA_GPU_ALLOC_SCREEN   2	/* the panel may be asked to show it (MOCHA_GPU_FEATURE_DESKTOP) */

/* The upper 32 bits of a mapping's driver protection: the page kind of the GPU's page table, 0 = pitch.
 * Only kinds without compression are accepted. */
#define MOCHA_GPU_KIND(kind)     ((unsigned long long)(kind) << 32)

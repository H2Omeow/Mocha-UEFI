/* What a user-mode program and mochagpu.sys say to each other: private data of the adapter, of allocations and of
 * submissions. Plain C types, so that the test program, the Direct3D driver (../../gpu-direct3d) and the kernel driver share
 * it. Version 2 of the driver only gave meaning to words that were "reserved" and zero, so the number is still 1 and every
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
	} sample[MOCHA_GPU_SAMPLES];
} MOCHA_GPU_LINES;

#define MOCHA_GPU_LINES_MAGIC   0x4e47504d	/* "MPGN" */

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

/* The upper 32 bits of a mapping's driver protection: the page kind of the GPU's page table, 0 = pitch.
 * Only kinds without compression are accepted. */
#define MOCHA_GPU_KIND(kind)     ((unsigned long long)(kind) << 32)

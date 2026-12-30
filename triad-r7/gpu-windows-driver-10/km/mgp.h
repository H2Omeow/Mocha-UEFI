/* mochagpu.sys: WDDM 2.2 miniport for the GK20A of the Mi Pad 1 (Tegra K1). Kernel part, shared definitions.
 *
 * It comes up in one of two ways, decided before it registers (driver.c): with the tablet's screen, so that the desktop is drawn
 * by the GPU (screen.c), or without it, as version 2 did; then the driver for the resolutions keeps the screen.
 *
 * What the interface asks for is from Microsoft's headers and the public samples (graphics-driver-samples, MIT). How a
 * driver with its own page tables (GpuMmu) has to answer the memory manager was learned from the Tegra X1 driver in
 * ruje0504-2/mesa-switch-woa (MIT, tegra-x1-wddm); the code here is written for the GK20A. ../README.md lists sources. */
#pragma once
#include <ntddk.h>
#include <ntintsafe.h>
#include <ntstrsafe.h>
#include <dispmprt.h>
#include "../include/mocha_gpu_abi.h"

#define MGP_TAG 'upgM'

/* Segments that the memory manager sees */
#define SEG_TABLES    1		/* contiguous system memory of ours: page tables, seen by both sides */
#define SEG_APERTURE  2		/* a window of offsets onto system pages: DMA buffers, and everything else by default */

#define VA_BITS          MOCHA_GPU_VA_BITS
#define LEAF_SHIFT       27			/* one directory entry: 128 MiB (the mode proven on the board) */
#define LEAF_ENTRIES     32768u
#define LEAF_BYTES       (LEAF_ENTRIES * 8u)	/* 256 KiB */
#define ROOT_ENTRIES     512u
#define ROOT_BYTES       PAGE_SIZE
#define KERNEL_PDE       511u			/* our own leaf table, in every directory */
#define KERNEL_VA        MOCHA_GPU_KERNEL_VA
#define KERNEL_VA_BYTES  MOCHA_GPU_KERNEL_BYTES
#define VA_LIMIT         (1ull << VA_BITS)
C_ASSERT((KERNEL_VA >> LEAF_SHIFT) == KERNEL_PDE);

/* The page table entries of the GK20A, as proven on the board: ../../gpu-memory-path */
#define PTE_VALID        1ull
#define PTE_READ_ONLY    4ull
#define PTE_VOLATILE     (1ull << 32)
#define PTE_KIND(k)      ((UINT64)((k) & 0xff) << 36)
#define PTE_ADDRESS(pa)  ((UINT64)(pa) >> 8)
#define PDE_SMALL(pa)    ((((UINT64)(pa) >> 8) | 5ull) << 32)	/* 4 KiB page table, volatile */

#define TABLE_BYTES_MAX  (32u << 20)
#define TABLE_BYTES_MIN  (8u << 20)
#define KERNEL_BYTES     (8u << 20)		/* the kernel leaf table, rings, instance blocks, graphics buffers */
#define APERTURE_BYTES   (256u << 20)		/* only the DMA buffers go through it */
#define DMA_BYTES        (64u << 10)		/* one paging buffer */
#define DMA_PRIVATE      (256u * sizeof(PAGING_ENTRY))
#define USER_PRIVATE     4096u			/* of a program's buffer: present.c keeps its rectangles there */

typedef struct _ADAPTER ADAPTER;
typedef struct _MGP_CONTEXT MGP_CONTEXT;

typedef struct _BLOCK {				/* contiguous memory of ours, write-combined */
	PUCHAR Va;
	UINT64 Pa;
	SIZE_T Bytes;
} BLOCK;

/* What a paging DMA buffer is made of; the driver carries them out itself, in order, when the buffer is submitted */
enum { PG_UPDATE = 1, PG_FLUSH, PG_FILL, PG_COPY };
typedef struct _PAGING_RECORD {
	ULONG Kind, Bytes;			/* Bytes: with the entries that follow an update */
	union {
		struct { UINT64 Table; ULONG Start, Count, Root; } Update;	/* Root: a page directory */
		struct { UINT64 Root; } Flush;
		struct { UINT64 Destination, Source, Length; ULONG Pattern, Reserved; } Dma;
	};
} PAGING_RECORD;
C_ASSERT(sizeof(PAGING_RECORD) == 40);

/* Private data of a paging DMA buffer: one entry for each call that added records */
#define PAGING_MAGIC 0x5047504dul			/* "MPGP" */
typedef struct _PAGING_ENTRY {
	ULONG Magic, Bytes;
	PVOID Cpu;
	HANDLE System;				/* the system context that fills and copies run in */
} PAGING_ENTRY;
C_ASSERT(sizeof(PAGING_ENTRY) == 16);

typedef struct _PROCESS {
	LIST_ENTRY Link;
	ADAPTER *Adapter;
	HANDLE Runtime;
	DXGK_CREATEPROCESSFLAGS Flags;
	LONG Devices;
} PROCESS;

typedef struct _DEVICE {
	ADAPTER *Adapter;
	PROCESS *Process;
	HANDLE Runtime;
	DXGK_CREATEDEVICEFLAGS Flags;
} DEVICE;

struct _MGP_CONTEXT {
	LIST_ENTRY Link;
	ADAPTER *Adapter;
	DEVICE *Device;
	HANDLE Runtime;
	DXGK_CREATECONTEXTFLAGS Flags;
	UINT Node;
	UINT64 Root;				/* physical address of its page directory, 0: none yet */
	PVOID Engine;				/* the engine's own part */
	LONG Submissions;
};

typedef struct _RESOURCE { LONG Count; } RESOURCE;

typedef struct _ALLOCATION {
	ADAPTER *Adapter;
	RESOURCE *Resource;
	MOCHA_GPU_ALLOCATION Info;
	SIZE_T Bytes;
	BOOLEAN Desktop;			/* a picture for the panel that the desktop program has made */
} ALLOCATION;

typedef struct _OPENED { DEVICE *Device; ALLOCATION *Allocation; } OPENED;

typedef struct _PRESENT_JOB PRESENT_JOB;	/* present.h */
typedef struct _SCREEN SCREEN;			/* screen.h */
struct gk_blit;

/* One submission, waiting for its turn or running */
typedef struct _WORK {
	LIST_ENTRY Link;
	MGP_CONTEXT *Context;
	UINT Fence;
	BOOLEAN Paging;
	UINT64 Va;				/* a program's work: the DMA buffer in the GPU's address space */
	ULONG Bytes;
	ULONG Entries;				/* paging work: its private entries */
	PRESENT_JOB *Present;			/* a picture for a window: what to copy; it takes the place of the entries */
	DECLSPEC_ALIGN(8) PAGING_ENTRY Entry[1];
} WORK;

/* Why a DMA buffer did not get to its end */
typedef struct _FAULT {
	BOOLEAN Page, Write;			/* an address that is not mapped, or not for writing */
	UINT64 Va;				/* that address */
	ULONG Code;				/* otherwise: the engine's own number for it */
} FAULT;

/* The hardware: gk20a.c, on top of ../hw.
 * At PASSIVE_LEVEL, except Interrupt and Clock. Copy, Run, Present, Show and Idle come from the one worker thread, and so does
 * FlushTlb; the others may come at the same time from other threads. */
typedef struct _ENGINE {
	const char *Name;
	NTSTATUS (*Start)(ADAPTER *a);
	VOID (*Stop)(ADAPTER *a);
	NTSTATUS (*Power)(ADAPTER *a, BOOLEAN On);	/* off, and on again with all contexts; also after an error or a hang */
	NTSTATUS (*OpenContext)(ADAPTER *a, MGP_CONTEXT *c);
	VOID (*CloseContext)(ADAPTER *a, MGP_CONTEXT *c);
	VOID (*SetRoot)(ADAPTER *a, MGP_CONTEXT *c);
	VOID (*FlushTlb)(ADAPTER *a, UINT64 Root);
	NTSTATUS (*Copy)(ADAPTER *a, MGP_CONTEXT *c, const PAGING_RECORD *r);	/* fill or copy: complete on return */
	NTSTATUS (*Run)(ADAPTER *a, MGP_CONTEXT *c, UINT64 Va, ULONG Bytes, FAULT *f);	/* a DMA buffer, to its end; or
						 * STATUS_CANCELLED: MgpHurry() */
	NTSTATUS (*Present)(ADAPTER *a, MGP_CONTEXT *c, const PRESENT_JOB *j, FAULT *f);	/* complete on return */
	NTSTATUS (*Show)(ADAPTER *a, const struct gk_blit *b, ULONG turn, ULONG us);	/* a picture for the screen: the same */
	VOID (*Idle)(ADAPTER *a);		/* the worker has had nothing to do for a second */
	BOOLEAN (*Interrupt)(ADAPTER *a);	/* at the interrupt level: was it ours? */
	UINT64 (*Clock)(ADAPTER *a, UINT64 *Frequency);		/* up to DISPATCH_LEVEL */
	VOID (*State)(ADAPTER *a, MOCHA_GPU_STATE *s);
	VOID (*Speed)(ADAPTER *a, MOCHA_GPU_CLOCK *c);	/* how fast it runs; wish_mhz: how fast somebody wants it for a moment */
} ENGINE;

typedef struct _MAPPING {				/* a register block */
	UINT64 Pa;
	SIZE_T Bytes;
	volatile UCHAR *Va;
} MAPPING;

enum { MAP_BAR0, MAP_BAR1, MAP_CAR, MAP_PMC, MAP_MC, MAP_I2C5, MAP_FUSE, MAP_THERMAL, MAP_GICD, MAP_ICTLR, MAPS };

struct _ADAPTER {
	PDEVICE_OBJECT Pdo;
	DXGKRNL_INTERFACE Dxgk;
	DXGK_START_INFO Start;
	BOOLEAN Started, HaveDxgk, Stopping, Off;
	PHYSICAL_ADDRESS Bar0, Bar1;
	SIZE_T Bar0Bytes, Bar1Bytes;
	ULONG Interrupts, Vector[2];		/* how many, and what Windows calls them */
	MAPPING Map[MAPS];

	BLOCK Tables;				/* segment SEG_TABLES */
	BLOCK Kernel;				/* the kernel leaf table and the engine's structures */
	SIZE_T KernelUsed;
	UINT64 *KernelLeaf;
	RTL_BITMAP KernelPages;			/* pages of the kernel part of the address space that are taken */
	ULONG KernelBits[LEAF_ENTRIES / 32];
	FAST_MUTEX KernelLock;

	ULONG *Aperture;			/* page of system memory behind each page of the aperture, 0 = none */
	KSPIN_LOCK Lock;
	LIST_ENTRY Processes, Contexts;

	/* submissions */
	LIST_ENTRY Queue;
	WORK *Active;
	KEVENT Wake, Idle;
	PETHREAD Worker;
	UINT Submitted, Completed;		/* fence ids */
	BOOLEAN PreemptPending, Aborting;
	BOOLEAN Halted;				/* a buffer ended with an error: nothing goes on until Windows resets */
	BOOLEAN Dead;				/* the engine did not come back: no work for programs, paging by the processor */
	UINT PreemptFence;

	const ENGINE *Engine;
	PVOID EngineState;
	MOCHA_GPU_ADAPTER Info;
	volatile LONG Inside;			/* interrupt routines and clock readers that may be touching registers */
	volatile LONG Notify;			/* the DPC has something to pass on */
	KEVENT Signal;				/* there was an interrupt: the worker looks at once */

	BOOLEAN Attempt, Careful;		/* record.c: this start is not proven yet; this build never was */
	ULONGLONG AttemptSince;
	BOOLEAN Restless;			/* the engine wants its Idle() */

	/* what goes into the record: record.c */
	LONG Counts[40];
	ULONG LastStatus;

	SCREEN *Screen;				/* NULL: the screen is not ours */
};

/* counters of the record: ../test/record.py has their names */
enum { N_QUERY, N_SEGMENTS, N_PROCESS, N_DEVICE, N_CONTEXT, N_ALLOCATION, N_ROOT, N_UPDATE, N_UPDATE_CPU, N_FLUSH, N_FILL,
       N_COPY, N_MAP, N_UNMAP, N_OTHER_OP, N_PAGING_SUBMIT, N_SUBMIT, N_COMPLETE, N_PREEMPT, N_RESET, N_FAULT,
       N_INTERRUPT, N_ALLOCATION_REFUSED, N_PAGING_REFUSED, N_RESET_ENGINE, N_BY_CPU, N_CONTEXT_REFUSED, N_POWER,
       N_PRESENT, N_PRESENT_REFUSED, N_PRESENT_DONE, N_SURFACE_GDI, N_SURFACE_SHARED, N_FLIP, N_LAST };
C_ASSERT(N_LAST <= 40);
#define COUNT(a, n) InterlockedIncrement(&(a)->Counts[n])

/* history.c: what is written down with its time. ../test/record.py has the names from here; A and B are as said */
enum { H_NONE, H_BEGIN,				/* the screen is ours */
       H_PROCESS, H_PROCESS_END,		/* a program of the graphics kernel comes, goes */
       H_ASKED,					/* a program's Direct3D half begins: it asks about the adapter */
       H_DEVICE, H_DEVICE_END, H_CONTEXT, H_CONTEXT_END,	/* flags, which */
       H_PICTURE,				/* one that the panel may be asked to show: width and height, flags */
       H_CLOSE,					/* it goes */
       H_CHILD, H_EDID,				/* is the panel there: type, answer; its description: place, length */
       H_MONITOR_MODES, H_SUPPORTED, H_ENUM,	/* status; yes, status; what is pinned, status */
       H_COMMIT, H_PATH, H_VISIBLE,		/* mode, turn, flags, and status; turn, status; yes or no */
       H_FLIP, H_REFUSED, H_WISH, H_VSYNC,	/* flags, picture; flags, status; page, contexts; on or off */
       H_POWER, H_SHUTDOWN, H_RESET,		/* what and state, action; 0 begins, 1 goes on after all; status */
       H_PLUG, H_GIVEN_UP,			/* 0 out, 1 in, and status; that did not help */
       H_SUMS,					/* every ten seconds: handed over and wanted, not visible and drawn (16 bits each) */
       H_UPRIGHT,				/* places in the registry that said "sideways", status */
       H_DROPPED,				/* the desktop program has dropped its picture for the panel; how often it was helped before */
       H_CLOCK,					/* the most MHz that the GPU may have now; GK_HELD_xxx, and degrees from bit 16 on */
       H_LAST };
VOID MgpHistoryStart(ADAPTER *a);			/* an error is none: then nothing is written down */
VOID MgpHistoryStop(VOID);
VOID MgpHistoryHold(BOOLEAN hold);			/* at the notice of the shutdown: the last lines, and no more */
VOID MgpNote(ULONG kind, ULONG a, ULONG b);		/* at any level */
BOOLEAN MgpCaller(const CHAR *name);			/* whether this program is calling */
#define LOW(p)	((ULONG)(ULONG_PTR)(p))

/* driver.c */
extern UNICODE_STRING MgpRegistryPath;
extern BOOLEAN MgpDesktop;				/* this start is one with the screen; decided before the registration */
NTSTATUS MgpMap(ADAPTER *a, ULONG which, UINT64 pa, SIZE_T bytes);
VOID MgpSettle(ADAPTER *a);				/* returns when no interrupt routine or clock reader is inside */
const ENGINE *MgpChooseEngine(ADAPTER *a);			/* engine.c */

/* memory.c */
NTSTATUS MgpMemoryStart(ADAPTER *a);
VOID MgpMemoryStop(ADAPTER *a);
PVOID MgpKernelTake(ADAPTER *a, SIZE_T bytes, UINT64 *pa);	/* zeroed, page-aligned, kept until the adapter stops */
UINT64 MgpKernelMap(ADAPTER *a, UINT64 pa, ULONG pages, UINT64 flags);	/* for good; the GPU address, 0 = none left */
UINT64 MgpKernelReserve(ADAPTER *a, ULONG pages);		/* addresses without anything behind them yet */
BOOLEAN MgpKernelPlace(ADAPTER *a, UINT64 va, UINT64 page, ULONG pages, UINT64 flags);	/* pages of the aperture segment */
UINT64 MgpAperturePage(ADAPTER *a, UINT64 page);	/* the memory behind one; 0: none */
BOOLEAN MgpTake(BLOCK *b, SIZE_T bytes);		/* memory without gaps, write-combined, zeroed */
VOID MgpGive(BLOCK *b);
NTSTATUS MgpCopyByCpu(ADAPTER *a, UINT64 root, const PAGING_RECORD *r);
UINT64 *MgpTable(ADAPTER *a, UINT64 pa, SIZE_T bytes);
BOOLEAN MgpWalk(ADAPTER *a, UINT64 root, UINT64 va, UINT64 *entry);
NTSTATUS MgpQuerySegments(ADAPTER *a, const DXGKARG_QUERYADAPTERINFO *q);
NTSTATUS MgpPagingEntry(ADAPTER *a, const PAGING_ENTRY *e, MGP_CONTEXT *system);
DXGKDDI_BUILDPAGINGBUFFER MgpBuildPagingBuffer;

/* object.c */
DXGKDDI_CREATEPROCESS MgpCreateProcess;
DXGKDDI_DESTROYPROCESS MgpDestroyProcess;
DXGKDDI_CREATEDEVICE MgpCreateDevice;
DXGKDDI_DESTROYDEVICE MgpDestroyDevice;
DXGKDDI_CREATECONTEXT MgpCreateContext;
DXGKDDI_DESTROYCONTEXT MgpDestroyContext;
DXGKDDI_SETROOTPAGETABLE MgpSetRootPageTable;
DXGKDDI_GETROOTPAGETABLESIZE MgpGetRootPageTableSize;
DXGKDDI_CREATEALLOCATION MgpCreateAllocation;
DXGKDDI_DESTROYALLOCATION MgpDestroyAllocation;
DXGKDDI_DESCRIBEALLOCATION MgpDescribeAllocation;
DXGKDDI_GETSTANDARDALLOCATIONDRIVERDATA MgpGetStandardAllocationDriverData;
DXGKDDI_OPENALLOCATIONINFO MgpOpenAllocation;
DXGKDDI_CLOSEALLOCATION MgpCloseAllocation;

/* submit.c */
NTSTATUS MgpSubmitStart(ADAPTER *a);
VOID MgpSubmitStop(ADAPTER *a);
BOOLEAN MgpHurry(ADAPTER *a);				/* whoever waits for the engine shall give up */
VOID MgpReportFrame(ADAPTER *a, PHYSICAL_ADDRESS shown);	/* a frame has begun, and this is what it shows */
DXGKDDI_SUBMITCOMMANDVIRTUAL MgpSubmitCommandVirtual;
DXGKDDI_SUBMITCOMMAND MgpSubmitCommand;
DXGKDDI_PREEMPTCOMMAND MgpPreemptCommand;
DXGKDDI_CANCELCOMMAND MgpCancelCommand;
DXGKDDI_QUERYCURRENTFENCE MgpQueryCurrentFence;
DXGKDDI_RESETFROMTIMEOUT MgpResetFromTimeout;
DXGKDDI_RESTARTFROMTIMEOUT MgpRestartFromTimeout;
DXGKDDI_QUERYENGINESTATUS MgpQueryEngineStatus;
DXGKDDI_RESETENGINE MgpResetEngine;
DXGKDDI_QUERYDEPENDENTENGINEGROUP MgpQueryDependentEngineGroup;

/* present.c */
DXGKDDI_PRESENT MgpPresent;

/* query.c */
DXGKDDI_QUERYADAPTERINFO MgpQueryAdapterInfo;
DXGKDDI_GETNODEMETADATA MgpGetNodeMetadata;
DXGKDDI_CALIBRATEGPUCLOCK MgpCalibrateGpuClock;

/* record.c */
VOID MgpRecord(ADAPTER *a, PCWSTR stage, NTSTATUS status);
VOID MgpKeep(PCWSTR name, const VOID *data, ULONG bytes);
VOID MgpKeepCounts(ADAPTER *a);
VOID MgpKeepSpeed(ADAPTER *a);
ULONG MgpSetting(PCWSTR name, ULONG otherwise);		/* a REG_DWORD of the service's own key */
NTSTATUS MgpAttempt(ADAPTER *a);
VOID MgpAttemptAt(ADAPTER *a, ULONG at);
VOID MgpAttemptOver(ADAPTER *a, BOOLEAN proven);

/* the same file, for the starts with the screen */
BOOLEAN MgpDesktopWanted(VOID);
NTSTATUS MgpDesktopOpen(VOID);				/* before the screen is taken; an error: leave it alone */
VOID MgpDesktopOver(BOOLEAN proven);			/* it ended in an orderly way, or it has run long enough */
VOID MgpDesktopAgain(VOID);				/* Windows goes on after all */
VOID MgpDesktopFailed(VOID);				/* the next start goes without the screen */
VOID MgpDesktopMissing(BOOLEAN missing);		/* the same, but it may still come: then it is as at the beginning */

/* the same file, for the starts in which the GPU may be faster than at its start */
extern BOOLEAN MgpClockHome;				/* it has to stay at its first speed, or go back to it */
VOID MgpClockOpen(VOID);
VOID MgpClockRaised(VOID);				/* it has been faster */
VOID MgpClockOver(VOID);				/* an orderly end */
VOID MgpClockAgain(VOID);				/* Windows goes on after all */

/* upright.c */
ULONG MgpUpright(NTSTATUS *status);			/* how many places in the registry said that the desktop lies sideways; now they do not */
extern ULONG MgpUprightFirst;				/* of these, when the driver started */
extern NTSTATUS MgpUprightAnswer;

extern const ENGINE MgpGk20aEngine;

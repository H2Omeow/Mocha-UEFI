/* mochadisp.sys: the tablet's own screen in several sizes, for Windows 10 build 15035 on the Mi Pad 1 (Tegra K1).
 *
 * A display-only miniport (KMDOD). It takes the place of Microsoft's BasicDisplay.sys, which on this machine knows one size
 * only, the panel's. A smaller picture stays at the beginning of the same frame buffer, with the same line distance; the
 * window unit of the display controller enlarges it to the whole panel. ../README.md explains how it gets the place, what is
 * checked before, and how the machine falls back to Microsoft's driver.
 *
 * What the interface asks for is from Microsoft's headers and the public KMDOD sample; the registers are those of U-Boot's
 * and Linux's drivers for the same controller. */
#pragma once
#include <ntddk.h>
#include <ntintsafe.h>
#include <dispmprt.h>

#define MDM_TAG 'mdsM'

/* The panel, as the firmware lights it */
#define PANEL_W		1536u
#define PANEL_H		2048u
#define PITCH		(PANEL_W * 4u)			/* bytes from line to line, in every size */
#define SCREEN_BYTES	(PITCH * PANEL_H)

#define CHILD_ID	0u				/* the panel, for Windows */

#define MODES		6u
typedef struct _PICTURE_SIZE {
	USHORT W, H;
	BOOLEAN Smooth;					/* the panel's size and its exact half need no filter */
} PICTURE_SIZE;
extern const PICTURE_SIZE MdmModes[MODES];			/* [0] is the panel's own size */

/* What was found before the driver registered. */
typedef struct _FOUND {
	UINT64 Base;					/* of the frame buffer */
	ULONG BootInfo;					/* 1: Windows told where the first picture is, and the controller agrees */
	ULONG Clock, Reset, Power;			/* of the display controller, as read */
	ULONG Header, Options, Depth, Position, Size, Prescaled, Dda, Stride, Start;	/* window A, as the firmware left it */
} FOUND;
extern FOUND MdmFound;

/* Counters that end up in the registry; test/record.py knows their order */
enum { N_PRESENTS, N_WHOLE, N_RECTS, N_FAULTS, N_COMMITS, N_SCALED, N_SWITCH_FAILED, N_INVISIBLE, N_CRASH_WRITES, N_STARTS,
       N_STOPS, N_UNDERFLOWS, COUNTS };
#define MODE_LOG	16u

#define TILE_W		16			/* pixels: one cache line of the source */
#define TILE_H		32

typedef struct _MODE_NOTE {				/* one size change, for the record */
	ULONG Second, Mode, Rotation, Status, SwitchMicroseconds;
} MODE_NOTE;

typedef struct _SCREEN {
	DXGKRNL_INTERFACE Dxgk;
	PDEVICE_OBJECT Pdo;
	BOOLEAN Started;
	PVOID NoSleep;

	KGUARDED_MUTEX Lock;				/* what follows, up to the counters */
	PUCHAR Frame;					/* the frame buffer, write-combined; NULL while the screen is not ours */
	BOOLEAN Active, Visible, Whole;			/* Whole: the next picture is copied completely */
	BOOLEAN Asleep;
	ULONG Mode, Rotation;				/* D3DKMDT_VPPR_xxx */
	ULONG Tile[TILE_W * TILE_H + TILE_H];		/* a piece of the picture on its way through a rotation, and one run of it */

	volatile LONG Counts[COUNTS];
	volatile LONG LongestPresent, LastPresent;	/* microseconds */
	MODE_NOTE Notes[MODE_LOG];
	ULONG NoteCount;
} SCREEN;
extern SCREEN *MdmScreen;				/* there is one; NULL while there is none */

/* panel.c */
NTSTATUS MdmPanelFind(VOID);				/* reads only, but for the choice of the window that is read */
NTSTATUS MdmPanelSwitch(ULONG mode, BOOLEAN patient);	/* patient: may sleep */
ULONG MdmPanelUnderflow(VOID);				/* whether window A ran dry since the last call */
VOID MdmPanelForget(VOID);

/* draw.c */
NTSTATUS APIENTRY MdmPresent(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_PRESENT_DISPLAYONLY arguments);
VOID MdmBlack(SCREEN *s);
NTSTATUS APIENTRY MdmCrashEnable(PVOID context, D3DDDI_VIDEO_PRESENT_TARGET_ID target, PDXGKARG_SYSTEM_DISPLAY_ENABLE_FLAGS flags,
				 UINT *width, UINT *height, D3DDDIFORMAT *format);
VOID APIENTRY MdmCrashWrite(PVOID context, PVOID source, UINT width, UINT height, UINT stride, UINT x, UINT y);

/* copy.S: rows of words. Returns 0, or 1 if the source could not be read to the end. */
ULONG MdmCopyRows(PVOID to, LONG toPitch, const VOID *from, LONG fromPitch, ULONG bytes, ULONG rows);

/* vidpn.c */
BOOLEAN MdmOffered(ULONG mode);
NTSTATUS APIENTRY MdmIsSupportedVidPn(IN_CONST_HANDLE context, INOUT_PDXGKARG_ISSUPPORTEDVIDPN arguments);
NTSTATUS APIENTRY MdmRecommendFunctionalVidPn(IN_CONST_HANDLE context,
					      IN_CONST_PDXGKARG_RECOMMENDFUNCTIONALVIDPN_CONST arguments);
NTSTATUS APIENTRY MdmEnumCofuncModality(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_ENUMVIDPNCOFUNCMODALITY_CONST arguments);
NTSTATUS APIENTRY MdmSetVisibility(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_SETVIDPNSOURCEVISIBILITY arguments);
NTSTATUS APIENTRY MdmCommitVidPn(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_COMMITVIDPN_CONST arguments);
NTSTATUS APIENTRY MdmUpdatePath(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_UPDATEACTIVEVIDPNPRESENTPATH_CONST arguments);
NTSTATUS APIENTRY MdmRecommendMonitorModes(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_RECOMMENDMONITORMODES_CONST arguments);
NTSTATUS APIENTRY MdmQueryHwCapability(IN_CONST_HANDLE context, INOUT_PDXGKARG_QUERYVIDPNHWCAPABILITY arguments);

/* watch.c: the latch on the card, and what happened, for whoever reads the card afterwards */
extern UNICODE_STRING MdmRegistryPath;
NTSTATUS MdmLatchOpen(VOID);				/* an error: this start is Microsoft's */
VOID MdmLatchAt(ULONG at);				/* how far the start came; only until the build is proven */
VOID MdmLatchClose(VOID);				/* DriverEntry gave up in an orderly way */
ULONG MdmLatchBlocked(VOID);				/* one bit for each size that went wrong once */
VOID MdmKeep(PCWSTR name, const VOID *data, ULONG bytes);
VOID MdmStage(PCWSTR stage, NTSTATUS status);
NTSTATUS MdmWatchStart(SCREEN *s);
VOID MdmWatchMode(ULONG mode);				/* before the switch: the card knows of it when this returns, or half a second later */
VOID MdmWatchStop(VOID);

enum { AT_CHECKS = 1, AT_REGISTERED, AT_STARTED, AT_PICTURE };

static __forceinline LONG Clip(LONG v, LONG low, LONG high)
{
	return v < low ? low : v > high ? high : v;
}

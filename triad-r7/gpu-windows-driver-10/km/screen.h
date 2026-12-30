/* The tablet's screen: what panel.c, vidpn.c and screen.c share. Only used in a start in which the desktop is drawn by the GPU. */
#pragma once
#include "present.h"

/* The panel, as the firmware lights it */
#define PANEL_W		1536u
#define PANEL_H		2048u
#define PITCH		(PANEL_W * 4u)			/* bytes from line to line, in every size */
#define SCREEN_BYTES	(PITCH * PANEL_H)
/* what Windows is told about its timing, in the EDID and in the modes: 212.16 MHz, 60 pictures in a second */
#define PANEL_H_BLANK	164u
#define PANEL_V_BLANK	32u
#define PANEL_HZ	60u

#define CHILD_ID	0u				/* the panel, for Windows */

#define MODES		6u
typedef struct _PICTURE_SIZE {
	USHORT W, H;
	BOOLEAN Smooth;					/* the panel's size and its exact half need no filter */
} PICTURE_SIZE;
extern const PICTURE_SIZE MgpModes[MODES];			/* [0] is the panel's own size */

/* What was found before anything was changed. */
typedef struct _FOUND {
	UINT64 Base;					/* of the firmware's picture */
	ULONG BootInfo;					/* 1: Windows told where the first picture is, and the controller agrees */
	ULONG Clock, Reset, Power;			/* of the display controller, as read */
	ULONG Header, Options, Depth, Position, Size, Prescaled, Dda, Stride, Start;	/* window A, as the firmware left it */
} FOUND;
extern FOUND MgpFound;

/* panel.c */
NTSTATUS MgpPanelFind(VOID);				/* reads only, but for the choice of the window that is read */
NTSTATUS MgpPanelSwitch(ULONG mode, ULONG pa, BOOLEAN patient);
VOID MgpPanelShow(ULONG pa);
BOOLEAN MgpPanelPending(VOID);
ULONG MgpPanelUnderflow(VOID);				/* whether window A ran dry since the last call */
VOID MgpPanelForget(VOID);

/* What Windows wants to be on the screen */
typedef struct _WISH {
	ULONG Number;					/* counts the wishes; 0: none yet */
	UINT Segment;
	PHYSICAL_ADDRESS Address;
	PVOID Allocation;				/* only to be compared */
	MOCHA_GPU_ALLOCATION Info;
	UINT64 Asked;					/* when, in microseconds */
} WISH;

typedef struct _SCREEN {
	ADAPTER *Adapter;
	PUCHAR Frame[2];				/* the two pictures that the panel can show: [0] is the firmware's */
	UINT64 Pa[2], Va[2];				/* for the display controller, and for the GPU */
	ULONG Buffers;					/* 1 if there was no memory for the second one */
	BLOCK Second;
	UINT64 Window;					/* a place in the GPU's addresses for the pages of a picture of Windows */

	KMUTEX Lock;					/* the pictures' contents, and these four; taken before Registers */
	ULONG Mode;
	BOOLEAN Active, Visible, Asleep;
	volatile ULONG Turn;				/* how the tablet is held: 1, the desktop's lines run upwards on the panel, to 3 */
	KMUTEX Registers;				/* the display controller, and what is on its way to the panel */
	ULONG Front;					/* the picture that the panel shows */
	BOOLEAN Ready;					/* Next is drawn, and the panel shows it from the next frame on */
	ULONG Next;
	PHYSICAL_ADDRESS NextAddress;
	UINT64 NextAsked;

	KSPIN_LOCK WishLock;				/* at HIGH_LEVEL, because the wishes come at the interrupt's level */
	WISH Wish;
	MOCHA_GPU_ALLOCATION Handed;			/* how the picture is stored that a program has handed over last */
	ULONG Served;					/* the worker's: the last wish that it has looked at */
	volatile LONG Dirty;				/* the picture has changed in its place, or has to be drawn again */
	volatile LONG Vsync;				/* Windows wants to hear of every frame */
	KDPC Knock;					/* wakes the two threads from any level */

	PKTHREAD Thread;
	KEVENT Event;
	volatile LONG Quit;
	PHYSICAL_ADDRESS Shown;				/* the thread's: what the panel shows, in Windows' words */
	UINT64 Boundary;				/* when the last frame began */
	ULONG Period;					/* microseconds from frame to frame */
	BOOLEAN Fine;

	PCALLBACK_OBJECT Power;
	PVOID Registration, NoSleep;
	UINT64 Since;					/* when this began */
	BOOLEAN Told;					/* the latch knows that all is well */
	UINT64 Due;					/* when the record is written next, from Since */
	UINT64 CopyUs;

	BOOLEAN Away, Ending, GivenUp;			/* the panel is said to be unplugged; Windows ends; that did not help */
	ULONG Tries;
	UINT64 Deadline, Back, Sums;			/* the desktop has to be there; the plug goes in again; the next line of sums */
	volatile LONG Pictures, Hoping, Rescues;	/* of the desktop program for the panel: how many there are; none has been handed over
							   since it made one; how often it has been helped since the last one that was */
	ULONG Empty;					/* looks in a row that found it hoping without a picture */
	MOCHA_GPU_SCREEN Record;
} SCREEN;

/* screen.c */
NTSTATUS MgpScreenStart(ADAPTER *a);			/* takes the screen over; on an error it is as before */
VOID MgpScreenStop(ADAPTER *a);				/* the firmware's size and place again, black; before the worker ends */
VOID MgpScreenFree(ADAPTER *a);				/* when the GPU is off */
VOID MgpScreenDescribe(DXGK_DISPLAY_INFORMATION *info, D3DDDI_VIDEO_PRESENT_TARGET_ID target);
VOID MgpScreenServe(ADAPTER *a);			/* the worker, between two buffers */
VOID MgpScreenDirty(ADAPTER *a, PVOID allocation);	/* somebody has drawn into this; NULL: draw again in any case */
VOID MgpScreenHanded(ADAPTER *a, const OPENED *opened);	/* a program has handed this over for the whole screen; the wish comes later */
VOID MgpScreenPower(ADAPTER *a, BOOLEAN on);
NTSTATUS MgpScreenMode(ADAPTER *a, ULONG mode, ULONG turn);	/* MODES: no picture */
VOID MgpScreenTurn(ADAPTER *a, ULONG turn);			/* the pictures that come are drawn for the tablet held this way */
VOID MgpScreenVisible(ADAPTER *a, BOOLEAN visible);
VOID MgpScreenVsync(ADAPTER *a, BOOLEAN on);
VOID MgpScreenAwaited(ADAPTER *a);			/* a program has made a device; if it is the desktop program, a picture has to come */
VOID MgpScreenOffered(ADAPTER *a, ALLOCATION *x);		/* this has been made; perhaps it is the desktop program's picture for the panel */
VOID MgpScreenDropped(ADAPTER *a, const ALLOCATION *x);		/* it goes */
VOID MgpScreenLook(ADAPTER *a);				/* has it come? */
VOID MgpScreenReset(ADAPTER *a);			/* at a crash */
DXGKDDI_SETVIDPNSOURCEADDRESS MgpSourceAddress;
DXGKDDI_GETSCANLINE MgpGetScanLine;
DXGKDDI_QUERY_DEVICE_DESCRIPTOR MgpQueryDescriptor;
DXGKDDI_SYSTEM_DISPLAY_ENABLE MgpCrashEnable;
DXGKDDI_SYSTEM_DISPLAY_WRITE MgpCrashWrite;

/* vidpn.c */
DXGKDDI_ISSUPPORTEDVIDPN MgpIsSupportedVidPn;
DXGKDDI_RECOMMENDFUNCTIONALVIDPN MgpRecommendFunctionalVidPn;
DXGKDDI_ENUMVIDPNCOFUNCMODALITY MgpEnumCofuncModality;
DXGKDDI_SETVIDPNSOURCEVISIBILITY MgpSetVisibility;
DXGKDDI_COMMITVIDPN MgpCommitVidPn;
DXGKDDI_UPDATEACTIVEVIDPNPRESENTPATH MgpUpdatePath;
DXGKDDI_RECOMMENDMONITORMODES MgpRecommendMonitorModes;
DXGKDDI_QUERYVIDPNHWCAPABILITY MgpQueryHwCapability;

/* The desktop on the panel, drawn by the GPU.
 *
 * The display controller reads its picture from one piece of memory without gaps, and the pictures of Windows lie in pages
 * anywhere, mostly in the GPU's own blocks. So the driver has two pictures of its own without gaps, the firmware's and one more.
 * What Windows wants to show is copied by the GPU into the one that the panel does not show, and from the next frame on the
 * panel shows that one. (The way of viogpu3d, the public driver for virtual machines, which also copies.)
 *
 * Three take part:
 *	Windows		says at the interrupt's level which picture it wants (MgpSourceAddress); that is only noted.
 *	the worker	of submit.c copies it, between two buffers of the GPU (MgpScreenServe).
 *	the thread here	hands the copy to the display controller, waits until the frame boundary has gone by, and tells Windows.
 * Windows takes a picture for shown when a frame is reported together with the picture's address, and not before. A picture that
 * is never reported lets the desktop stand still, so every wish is answered, also one that could not be drawn.
 *
 * The frame boundary is seen in the display controller: a set of values that is to be taken over is marked, and the mark goes
 * away at the boundary. The driver for the resolutions has relied on that on the tablet. No interrupt is needed for it. */
#include "screen.h"

NTKERNELAPI NTSTATUS PoDisableSleepStates(ULONG Zero, ULONG States, PVOID *Handle);	/* as BasicDisplay.sys calls them */
NTKERNELAPI VOID PoReenableSleepStates(PVOID Handle);

#define WINDOW_PAGES	4096u				/* the largest picture has 3072 */
#define COPY_US		2000000
#define FINE		10000				/* 1 ms, in units of 100 ns */
#define LATE_US		100000				/* a frame that takes so long will not come */
#define LEAD_US		2000				/* so long before the expected boundary the thread begins to look */
#define PLAIN_MS	500				/* a picture that the processor may draw into is copied that often */
#define PROVEN_US	(600 * 1000000ull)
/* When the desktop program has the GPU, its first picture came after 4 seconds; in the black starts of version 6 never. */
#define AWAITED_US	(20 * 1000000ull)
#define AT_LATEST_US	(90 * 1000000ull)		/* from the start of the screen, if no such program has shown up */
#define NEXT_US		(30 * 1000000ull)
#define AWAY_US		(2 * 1000000ull)
#define SUMS_US		(10 * 1000000ull)
#define TRIES		3u
#define EMPTY_LOOKS	3u				/* a second or so; a new size of the desktop makes the new picture first */
#define FIRST_KEEP_US	(10 * 1000000ull)
#define BLOCKS_KIND	0xfe

/* ------------------------------------------------------------------ helpers */

static UINT64 Now(VOID)
{
	LARGE_INTEGER f, t = KeQueryPerformanceCounter(&f);

	return (UINT64)t.QuadPart / (UINT64)f.QuadPart * 1000000 + (UINT64)t.QuadPart % (UINT64)f.QuadPart * 1000000 / (UINT64)f.QuadPart;
}

static VOID Own(KMUTEX *m)
{
	KeWaitForSingleObject(m, Executive, KernelMode, FALSE, NULL);
}

static VOID Disown(KMUTEX *m)
{
	KeReleaseMutex(m, FALSE);
}

static KIRQL Hold(SCREEN *s)
{
	KIRQL irql;

	KeRaiseIrql(HIGH_LEVEL, &irql);
	KeAcquireSpinLockAtDpcLevel(&s->WishLock);
	return irql;
}

static VOID Let(SCREEN *s, KIRQL irql)
{
	KeReleaseSpinLockFromDpcLevel(&s->WishLock);
	KeLowerIrql(irql);
}

static VOID NTAPI Knock(PKDPC dpc, PVOID context, PVOID x, PVOID y)
{
	SCREEN *s = context;

	UNREFERENCED_PARAMETER(dpc);
	UNREFERENCED_PARAMETER(x);
	UNREFERENCED_PARAMETER(y);
	KeSetEvent(&s->Adapter->Wake, IO_NO_INCREMENT, FALSE);
	KeSetEvent(&s->Event, IO_NO_INCREMENT, FALSE);
}

/* 1, 4, 16, ... */
static BOOLEAN Milestone(ULONG n)
{
	return n && !(n & (n - 1)) && !(n & 0xaaaaaaaa);
}

static VOID Keep(SCREEN *s)
{
	s->Record.period_us = s->Period;
	s->Record.copy_ms = (unsigned)(s->CopyUs / 1000);
	s->Record.mode = s->Mode;
	s->Record.underflows += MgpPanelUnderflow() != 0;
	s->Record.age_ms = (unsigned)((Now() - s->Since) / 1000);
	s->Record.vsync = s->Vsync != 0;
	MgpKeep(L"Screen", &s->Record, sizeof(s->Record));
}

/* Both pictures. Under Lock. */
static VOID Black(SCREEN *s)
{
	ULONG i;

	for (i = 0; i < s->Buffers; ++i)
		RtlZeroMemory(s->Frame[i], SCREEN_BYTES);
	_DataSynchronizationBarrier();
}

/* What the panel shows after the next boundary. Under Registers. */
static ULONG Coming(const SCREEN *s)
{
	return (ULONG)s->Pa[s->Ready ? s->Next : s->Front];
}

/* ------------------------------------------------------------------ the wishes of Windows */

/* At any level up to the interrupt's. The address is the picture's place in the aperture segment; it is also what Windows wants
 * to hear when the picture is on the panel. */
NTSTATUS APIENTRY MgpSourceAddress(IN_CONST_HANDLE hAdapter, IN_CONST_PDXGKARG_SETVIDPNSOURCEADDRESS p)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	const ALLOCATION *x = p->hAllocation;
	UINT64 now = Now();
	NTSTATUS status = STATUS_INVALID_PARAMETER;
	SCREEN *s;
	KIRQL irql;

	InterlockedIncrement(&a->Inside);
	s = a->Screen;
	if (s && !p->VidPnSourceId) {
		irql = Hold(s);
		if (!++s->Wish.Number)
			++s->Wish.Number;
		s->Wish.Segment = p->PrimarySegment;
		s->Wish.Address = p->PrimaryAddress;
		s->Wish.Allocation = p->hAllocation;
		if (x) {
			s->Wish.Info = x->Info;
		} else if (p->ContextCount) {		/* a program's picture; all that it hands over are stored alike */
			s->Wish.Info = s->Handed;
			++s->Record.nameless;
		} else {
			RtlZeroMemory(&s->Wish.Info, sizeof(s->Wish.Info));
		}
		s->Wish.Asked = now;
		++s->Record.asked;
		Let(s, irql);
		MgpNote(H_WISH, (ULONG)(p->PrimaryAddress.QuadPart >> PAGE_SHIFT), p->ContextCount);
		KeInsertQueueDpc(&s->Knock, NULL, NULL);
		status = STATUS_SUCCESS;
	}
	InterlockedDecrement(&a->Inside);
	return status;
}

/* The documentation lets Windows leave out the allocation in the wish that follows. */
VOID MgpScreenHanded(ADAPTER *a, const OPENED *opened)
{
	SCREEN *s = a->Screen;
	KIRQL irql;

	InterlockedExchange(&s->Hoping, 0);
	InterlockedExchange(&s->Rescues, 0);
	if (!opened || !opened->Allocation)
		return;
	irql = Hold(s);
	s->Handed = opened->Allocation->Info;
	Let(s, irql);
}

static WISH Wished(SCREEN *s)
{
	KIRQL irql = Hold(s);
	WISH w = s->Wish;

	Let(s, irql);
	return w;
}

/* A program or GDI has drawn into a picture that may be on the screen. */
VOID MgpScreenDirty(ADAPTER *a, PVOID allocation)
{
	SCREEN *s = a->Screen;

	if (!s || (allocation && Wished(s).Allocation != allocation))
		return;
	InterlockedExchange(&s->Dirty, 1);
	KeSetEvent(&a->Wake, IO_NO_INCREMENT, FALSE);
}

VOID MgpScreenVsync(ADAPTER *a, BOOLEAN on)
{
	SCREEN *s;

	InterlockedIncrement(&a->Inside);
	s = a->Screen;
	if (s) {
		if (InterlockedExchange(&s->Vsync, on != 0) != (on != 0))
			MgpNote(H_VSYNC, on != 0, 0);
		KeInsertQueueDpc(&s->Knock, NULL, NULL);
	}
	InterlockedDecrement(&a->Inside);
}

/* Not measured: what follows from the time since the last boundary that the thread has seen. */
NTSTATUS APIENTRY MgpGetScanLine(IN_CONST_HANDLE hAdapter, INOUT_PDXGKARG_GETSCANLINE p)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	const ULONG lines = PANEL_H + PANEL_V_BLANK;
	UINT64 now = Now();
	ULONG at = 0;
	SCREEN *s;

	InterlockedIncrement(&a->Inside);
	s = a->Screen;
	if (s && s->Period)
		at = (ULONG)((now - s->Boundary) % s->Period) * lines / s->Period;
	InterlockedDecrement(&a->Inside);
	p->InVerticalBlank = at < PANEL_V_BLANK;
	p->ScanLine = at < PANEL_V_BLANK ? 0 : at - PANEL_V_BLANK;
	return STATUS_SUCCESS;
}

/* ------------------------------------------------------------------ the worker's part */

/* The GPU is off, after an error that it did not get over. A picture in lines can still be shown. */
static NTSTATUS DrawByCpu(ADAPTER *a, SCREEN *s, const WISH *w, const struct gk_blit *b, ULONG to)
{
	ULONG y, left, chunk, bytes = b->dst.right * 4;
	PHYSICAL_ADDRESS page;
	PUCHAR d, map;
	UINT64 at;

	if (!b->from.pitch || (b->from.format != GK_BGRA8 && b->from.format != GK_BGRX8))
		return STATUS_NOT_SUPPORTED;
	for (y = 0; y < (ULONG)b->dst.bottom; ++y) {
		at = (UINT64)w->Address.QuadPart + (UINT64)y * b->from.pitch;
		d = s->Frame[to] + y * PITCH;
		for (left = bytes; left; left -= chunk, at += chunk, d += chunk) {
			chunk = min(left, PAGE_SIZE - (ULONG)(at & (PAGE_SIZE - 1)));
			page.QuadPart = (LONGLONG)MgpAperturePage(a, at >> PAGE_SHIFT);
			map = page.QuadPart ? MmMapIoSpace(page, PAGE_SIZE, MmWriteCombined) : NULL;
			if (!map)
				return STATUS_INVALID_ADDRESS;
			RtlCopyMemory(d, map + (at & (PAGE_SIZE - 1)), chunk);
			MmUnmapIoSpace(map, PAGE_SIZE);
		}
	}
	_DataSynchronizationBarrier();
	++s->Record.by_cpu;
	return STATUS_SUCCESS;
}

/* Under Lock. */
static NTSTATUS Draw(ADAPTER *a, SCREEN *s, const WISH *w, ULONG to)
{
	const PICTURE_SIZE *m = &MgpModes[s->Mode];
	ULONG pages, turn = 0;
	struct gk_blit b;
	UINT64 bytes;
	NTSTATUS status;

	RtlZeroMemory(&b, sizeof(b));
	if (w->Segment != SEG_APERTURE || !MgpSurface(&w->Info, s->Window, &b.from))
		return STATUS_INVALID_PARAMETER;
	bytes = gk_surface_bytes(&b.from);
	pages = (ULONG)((bytes + PAGE_SIZE - 1) >> PAGE_SHIFT);
	/* Whoever draws for the whole screen turns it himself, so the size is always the panel's. Microsoft says so; should
	 * one come that is as large as the desktop held sideways, it can only be one that is still to be turned. */
	if (b.from.width < m->W || b.from.height < m->H)
		turn = s->Turn;
	if (!bytes || pages > WINDOW_PAGES || b.from.width < (turn & 1 ? m->H : m->W) || b.from.height < (turn & 1 ? m->W : m->H))
		return STATUS_INVALID_BUFFER_SIZE;
	if (!MgpKernelPlace(a, s->Window, (UINT64)w->Address.QuadPart >> PAGE_SHIFT, pages,
			    PTE_VOLATILE | PTE_READ_ONLY | PTE_KIND(b.from.pitch ? 0 : BLOCKS_KIND)))
		return STATUS_INVALID_ADDRESS;
	b.to.va = s->Va[to];
	b.to.width = m->W;
	b.to.height = m->H;
	b.to.pitch = PITCH;
	b.to.format = GK_BGRA8;
	b.dst.right = m->W;
	b.dst.bottom = m->H;
	b.src.right = turn & 1 ? m->H : m->W;
	b.src.bottom = turn & 1 ? m->W : m->H;
	s->Record.turned_whole += turn != 0;
	status = a->Dead ? STATUS_DEVICE_NOT_READY : a->Engine->Show(a, &b, turn, COPY_US);
	return a->Dead && !turn ? DrawByCpu(a, s, w, &b, to) : status;
}

/* If Windows wants another picture, or the present one has changed: copies it into the free one of the two, for the thread. */
VOID MgpScreenServe(ADAPTER *a)
{
	SCREEN *s = a->Screen;
	NTSTATUS status = STATUS_DEVICE_NOT_READY;
	UINT64 began;
	BOOLEAN again;
	ULONG to, us;
	WISH w;

	if (!s || s->Ready)				/* one that is not on the panel yet: the thread calls again */
		return;
	w = Wished(s);
	again = InterlockedExchange(&s->Dirty, 0) != 0;
	if (w.Number == s->Served && !(again && w.Number))
		return;
	Own(&s->Lock);
	to = s->Buffers == 2 ? !s->Front : s->Front;
	if (w.Info.magic && s->Active && s->Visible && !s->Asleep) {
		began = Now();
		status = Draw(a, s, &w, to);
		if (NT_SUCCESS(status)) {
			us = (ULONG)(Now() - began);
			s->CopyUs += us;
			s->Record.copy_most_us = max(s->Record.copy_most_us, us);
			++s->Record.drawn;
			s->Record.redrawn += w.Number == s->Served;
			s->Record.width = w.Info.width;
			s->Record.height = w.Info.height;
			s->Record.format = w.Info.format;
			s->Record.layout = w.Info.layout;
			s->Record.plain = (w.Info.flags & MOCHA_GPU_ALLOC_CPU) != 0;
		} else {
			++s->Record.lost;
			s->Record.status = (unsigned)status;
		}
	} else {
		++s->Record.hidden;
	}
	Own(&s->Registers);
	s->Next = NT_SUCCESS(status) ? to : s->Front;	/* not drawn: the panel keeps what it has, and Windows gets its answer */
	s->NextAddress = w.Address;
	s->NextAsked = w.Number == s->Served ? Now() : w.Asked;	/* the same picture again: nobody has waited for it */
	s->Served = w.Number;
	s->Ready = TRUE;
	Disown(&s->Registers);
	Disown(&s->Lock);
	KeSetEvent(&s->Event, IO_NO_INCREMENT, FALSE);
}

/* ------------------------------------------------------------------ the thread */

static VOID Hand(SCREEN *s)
{
	Own(&s->Registers);
	MgpPanelShow(s->Ready ? (ULONG)s->Pa[s->Next] : 0);
	Disown(&s->Registers);
}

/* One frame: a picture that is ready goes to the panel, also if it gets ready while the frame is running. Returns when the next
 * frame has begun. */
static VOID Frame(ADAPTER *a, SCREEN *s)
{
	UINT64 now = Now(), expected = s->Boundary + s->Period, end = now + LATE_US;
	BOOLEAN handed = s->Ready, timed = FALSE, slept = FALSE;
	LARGE_INTEGER pause;
	NTSTATUS status;
	ULONG us;

	Hand(s);
	for (;;) {
		now = Now();
		slept = expected > now + LEAD_US + 1000 && expected - now <= s->Period;
		pause.QuadPart = slept ? -10ll * (LONGLONG)(expected - now - LEAD_US) : -10000;
		status = KeWaitForSingleObject(&s->Event, Executive, KernelMode, FALSE, &pause);
		if (!MgpPanelPending())
			break;
		timed = TRUE;				/* it was still to come when we looked */
		if (!handed && s->Ready) {
			handed = TRUE;
			Hand(s);
		}
		if (Now() >= end) {			/* Windows must not wait for a panel that stands still */
			++s->Record.late;
			break;
		}
	}
	now = Now();
	us = (ULONG)(now - s->Boundary);
	if (!timed && slept && status == STATUS_TIMEOUT)
		s->Period -= s->Period > 12000 ? 250 : 0;	/* slept too long */
	else if (timed && us > s->Period / 2 && us < s->Period + s->Period / 2)
		s->Period = (7 * s->Period + us) / 8;
	s->Boundary = now;
	if (handed) {
		Own(&s->Registers);
		s->Front = s->Next;
		s->Shown = s->NextAddress;
		us = (ULONG)(now - s->NextAsked);
		s->Ready = FALSE;
		Disown(&s->Registers);
		s->Record.wait_most_us = max(s->Record.wait_most_us, us);
		KeSetEvent(&a->Wake, IO_NO_INCREMENT, FALSE);	/* there may be another wish already */
	}
	if (handed || s->Vsync) {
		++s->Record.frames;
		MgpReportFrame(a, s->Shown);
	}
	if (handed && Milestone(++s->Record.shown))
		Keep(s);
}

static VOID Clock(SCREEN *s, BOOLEAN fine)
{
	if (s->Fine != fine)
		ExSetTimerResolution(fine ? FINE : 0, fine);
	s->Fine = fine;
}

static VOID NTAPI Panel(PVOID context)
{
	ADAPTER *a = context;
	SCREEN *s = a->Screen;
	UINT64 plain = Now();
	LARGE_INTEGER pause;

	pause.QuadPart = -10000ll * PLAIN_MS;
	KeSetPriorityThread(KeGetCurrentThread(), LOW_REALTIME_PRIORITY + 1);
	while (!s->Quit) {
		if (s->Vsync || s->Ready) {
			Clock(s, TRUE);
			Frame(a, s);
		} else {
			Clock(s, FALSE);
			KeWaitForSingleObject(&s->Event, Executive, KernelMode, FALSE, &pause);
		}
		/* GDI's own picture, of the time without the desktop program: the processor may have drawn into it */
		if (s->Record.plain && Now() - plain >= PLAIN_MS * 1000) {
			plain = Now();
			MgpScreenDirty(a, NULL);
		}
		/* A desktop that nobody sees ends with the power button, and then this is all there is: after 10, 20, 40 ... seconds. */
		if (Now() - s->Since >= s->Due) {
			s->Due *= 2;
			MgpKeepCounts(a);
			MgpKeepSpeed(a);
			Keep(s);
		}
		if (!s->Told && s->Record.flips && Now() - s->Since >= PROVEN_US) {
			s->Told = TRUE;
			MgpDesktopOver(TRUE);		/* the picture stands still for a moment while the card is written, once */
			Keep(s);
		}
	}
	Clock(s, FALSE);
	PsTerminateSystemThread(STATUS_SUCCESS);
}

/* ------------------------------------------------------------------ what Windows changes from time to time */

/* The panel stays as it is: only the pictures are drawn in another way from now on, and that is the business of others. */
VOID MgpScreenTurn(ADAPTER *a, ULONG turn)
{
	SCREEN *s = a->Screen;

	if (!s)
		return;
	s->Record.turns += s->Turn != turn;
	s->Record.turn = s->Turn = turn;
}

/* The size of the pictures that are to come. */
NTSTATUS MgpScreenMode(ADAPTER *a, ULONG mode, ULONG turn)
{
	SCREEN *s = a->Screen;
	NTSTATUS status = STATUS_SUCCESS;

	if (!s)
		return STATUS_DEVICE_NOT_READY;
	Own(&s->Lock);
	if (mode == MODES) {
		s->Active = FALSE;
		Black(s);
	} else {
		if (mode != s->Mode || !s->Active)
			Black(s);			/* the old picture would be shown in the new size */
		if (mode != s->Mode) {
			Own(&s->Registers);
			status = MgpPanelSwitch(mode, Coming(s), TRUE);
			if (NT_SUCCESS(status)) {
				s->Mode = mode;
			} else {			/* back to the panel's own size; Windows goes back, too */
				MgpPanelSwitch(0, Coming(s), TRUE);
				s->Mode = 0;
			}
			Disown(&s->Registers);
			++s->Record.switches;
			s->Record.switches_failed += !NT_SUCCESS(status);
		}
		s->Active = NT_SUCCESS(status);
		if (NT_SUCCESS(status))
			MgpScreenTurn(a, turn);
	}
	s->Record.mode_status = (unsigned)status;
	Disown(&s->Lock);
	MgpScreenDirty(a, NULL);
	return status;
}

VOID MgpScreenVisible(ADAPTER *a, BOOLEAN visible)
{
	SCREEN *s = a->Screen;

	if (!s)
		return;
	Own(&s->Lock);
	if (!visible && s->Visible)
		Black(s);
	s->Visible = visible;
	Disown(&s->Lock);
	MgpScreenDirty(a, NULL);
}

/* As the firmware left it, but black. Under both. */
static VOID AsBefore(SCREEN *s, BOOLEAN patient)
{
	Black(s);
	MgpPanelSwitch(0, (ULONG)s->Pa[0], patient);
	s->Front = s->Next = 0;
}

/* Windows ends (there is no sleep), and what comes next expects the firmware's picture. */
VOID MgpScreenPower(ADAPTER *a, BOOLEAN on)
{
	SCREEN *s = a->Screen;

	if (!s)
		return;
	Own(&s->Lock);
	Own(&s->Registers);
	if (!on && !s->Asleep) {
		AsBefore(s, TRUE);
	} else if (on && s->Asleep) {
		if (s->Mode)
			MgpPanelSwitch(s->Mode, (ULONG)s->Pa[0], TRUE);
		s->Visible = FALSE;			/* until Windows says otherwise */
	}
	s->Asleep = !on;
	Disown(&s->Registers);
	Disown(&s->Lock);
}

/* ------------------------------------------------------------------ a desktop that does not come
 * If Windows begins with a desktop that lies sideways, the desktop program makes its picture for the panel and drops it unseen (upright.c).
 * A start begins upright, so that is over; but the desktop program also begins anew when the user signs out, and then it finds what is
 * written down by then. So this looks for a picture that is gone without having been handed over. Then the desktop is made upright, and
 * the driver does what a user would do with a monitor: it pulls the plug and puts it in again, and Windows sets up its screens anew.
 * On the tablet Windows did so each time (version 7), and the desktop program tried again.
 * If there is no picture at all for a long time, the plug is all that is tried. The setting "Replug" of the service says how often at
 * most; 0: never. */

VOID MgpScreenAwaited(ADAPTER *a)
{
	SCREEN *s = a->Screen;

	if (!s || !MgpCaller("dwm.exe") || s->Record.composers++)
		return;
	s->Record.composer_ms = (unsigned)((Now() - s->Since) / 1000);
	s->Deadline = min(s->Deadline, Now() + AWAITED_US);
}

/* Only the desktop program's own; the one that GDI draws into belongs to Windows. */
VOID MgpScreenOffered(ADAPTER *a, ALLOCATION *x)
{
	SCREEN *s = a->Screen;

	if (!s || (x->Info.flags & (MOCHA_GPU_ALLOC_SCREEN | MOCHA_GPU_ALLOC_CPU)) != MOCHA_GPU_ALLOC_SCREEN || !MgpCaller("dwm.exe"))
		return;
	x->Desktop = TRUE;
	InterlockedIncrement(&s->Pictures);
	InterlockedExchange(&s->Hoping, 1);
}

VOID MgpScreenDropped(ADAPTER *a, const ALLOCATION *x)
{
	if (a->Screen && x->Desktop)
		InterlockedDecrement(&a->Screen->Pictures);
}

static VOID Plug(ADAPTER *a, SCREEN *s, BOOLEAN in)
{
	DXGK_CHILD_STATUS child;
	NTSTATUS status;

	RtlZeroMemory(&child, sizeof(child));
	child.Type = StatusConnection;
	child.ChildUid = CHILD_ID;
	child.HotPlug.Connected = in;
	s->Away = !in;					/* what Windows hears if it asks */
	status = a->Dxgk.DxgkCbIndicateChildStatus(a->Dxgk.DeviceHandle, &child);
	s->Record.replug_status = (unsigned)status;
	MgpNote(H_PLUG, in, (ULONG)status);
}

static ULONG Straighten(VOID)
{
	NTSTATUS status;
	ULONG places = MgpUpright(&status);

	if (places || !NT_SUCCESS(status))
		MgpNote(H_UPRIGHT, places, (ULONG)status);
	return places;
}

/* The desktop program has given up. Returns whether that may have been because the desktop lay sideways. */
static BOOLEAN Help(ADAPTER *a, SCREEN *s, UINT64 now)
{
	ULONG places;

	s->Empty = 0;
	InterlockedExchange(&s->Hoping, 0);
	++s->Record.dropped;
	MgpNote(H_DROPPED, s->Rescues, 0);
	if (s->Rescues >= (LONG)min(s->Tries, 100))
		return FALSE;
	places = Straighten();
	if (!places)
		return FALSE;
	InterlockedIncrement(&s->Rescues);
	++s->Record.rescues;
	++s->Record.replugs;
	s->Record.corrected += places;
	s->Back = now + AWAY_US;
	s->Deadline = now + NEXT_US;
	Plug(a, s, FALSE);
	return TRUE;
}

/* Every half second, from the thread of history.c. */
VOID MgpScreenLook(ADAPTER *a)
{
	SCREEN *s = a->Screen;
	UINT64 now = Now();

	if (now >= s->Sums) {
		s->Sums += SUMS_US;
		MgpNote(H_SUMS, s->Record.flips << 16 | (s->Record.asked & 0xffff), s->Record.hidden << 16 | (s->Record.drawn & 0xffff));
	}
	if (s->Away) {
		if (now >= s->Back) {
			Straighten();			/* Windows may have written down how it was when the plug was pulled */
			Plug(a, s, TRUE);
		}
		return;
	}
	s->Empty = s->Hoping && s->Pictures <= 0 ? s->Empty + 1 : 0;
	if (s->Empty >= EMPTY_LOOKS && !s->Ending && !s->Asleep && Help(a, s, now))
		return;
	if (s->Record.flips) {
		if (!s->Record.first_ms) {
			s->Record.first_ms = (unsigned)((now - s->Since) / 1000);
			Keep(s);
		}
		if (s->GivenUp) {			/* late, but it is there */
			s->GivenUp = FALSE;
			MgpDesktopMissing(FALSE);
		}
		return;
	}
	if (now < s->Deadline || s->Ending || s->Asleep || !s->Tries)
		return;
	s->Deadline = now + NEXT_US;
	if (s->Record.replugs < s->Tries) {
		++s->Record.replugs;
		s->Back = now + AWAY_US;
		Plug(a, s, FALSE);
	} else if (!s->GivenUp) {			/* the next start is one without the screen; the user need not wait for a second black one */
		s->GivenUp = TRUE;
		++s->Record.given_up;
		MgpNote(H_GIVEN_UP, s->Record.replugs, 0);
		MgpDesktopMissing(TRUE);
		Keep(s);
	}
}

/* ------------------------------------------------------------------ the panel, as Windows sees it */

/* A panel of 120 by 160 mm with one mode; from the size Windows recommends how large the text is to be. */
static VOID MakeEdid(UCHAR e[128])
{
	static const UCHAR head[54] = {
		0x00, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x00, 0x35, 0xe3, 0x01, 0x79, 0, 0, 0, 0,	/* "MOC" */
		0, 24, 1, 4, 0xa0, 12, 16, 0x78, 0x06, 0xee, 0x91, 0xa3, 0x54, 0x4c, 0x99, 0x26,
		0x0f, 0x50, 0x54, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1
	};
	static const UCHAR name[18] = { 0, 0, 0, 0xfc, 0, 'M', 'i', ' ', 'P', 'a', 'd', '\n', ' ', ' ', ' ', ' ', ' ', ' ' };
	const ULONG clock = PANEL_HZ * (PANEL_W + PANEL_H_BLANK) * (PANEL_H + PANEL_V_BLANK) / 10000;
	UCHAR *t = e + 54, sum = 0;
	ULONG i;

	RtlZeroMemory(e, 128);
	RtlCopyMemory(e, head, sizeof(head));
	t[0] = (UCHAR)clock;
	t[1] = (UCHAR)(clock >> 8);
	t[2] = (UCHAR)PANEL_W;
	t[3] = (UCHAR)PANEL_H_BLANK;
	t[4] = (UCHAR)(PANEL_W >> 8 << 4 | PANEL_H_BLANK >> 8);
	t[5] = (UCHAR)PANEL_H;
	t[6] = (UCHAR)PANEL_V_BLANK;
	t[7] = (UCHAR)(PANEL_H >> 8 << 4 | PANEL_V_BLANK >> 8);
	t[8] = 48;					/* where the sync pulses are: nobody looks */
	t[9] = 32;
	t[10] = 3 << 4 | 5;
	t[12] = 120;
	t[13] = 160;
	t[17] = 0x1a;
	RtlCopyMemory(e + 72, name, sizeof(name));
	e[93] = e[111] = 0x10;				/* two empty ones */
	for (i = 0; i < 127; ++i)
		sum += e[i];
	e[127] = (UCHAR)-sum;
}

NTSTATUS APIENTRY MgpQueryDescriptor(IN_CONST_PVOID context, IN_ULONG child, INOUT_PDXGK_DEVICE_DESCRIPTOR d)
{
	UCHAR edid[128];

	if (child != CHILD_ID || !((const ADAPTER *)context)->Screen)
		return STATUS_INVALID_PARAMETER;
	if (d->DescriptorOffset >= sizeof(edid))
		return STATUS_MONITOR_NO_MORE_DESCRIPTOR_DATA;
	MakeEdid(edid);
	d->DescriptorLength = min(d->DescriptorLength, sizeof(edid) - d->DescriptorOffset);
	MgpNote(H_EDID, d->DescriptorOffset, d->DescriptorLength);
	RtlCopyMemory(d->DescriptorBuffer, edid + d->DescriptorOffset, d->DescriptorLength);
	return STATUS_SUCCESS;
}

VOID MgpScreenDescribe(DXGK_DISPLAY_INFORMATION *info, D3DDDI_VIDEO_PRESENT_TARGET_ID target)
{
	RtlZeroMemory(info, sizeof(*info));
	info->Width = PANEL_W;
	info->Height = PANEL_H;
	info->Pitch = PITCH;
	info->ColorFormat = D3DDDIFMT_A8R8G8B8;
	info->PhysicAddress.QuadPart = (LONGLONG)MgpFound.Base;
	info->TargetId = target;
}

/* ------------------------------------------------------------------ the blue screen
 * Windows has stopped: no locks and no waiting for threads, and the processor draws. */

VOID MgpScreenReset(ADAPTER *a)
{
	SCREEN *s = a->Screen;

	if (s)
		MgpPanelSwitch(0, (ULONG)s->Pa[0], FALSE);
}

NTSTATUS APIENTRY MgpCrashEnable(PVOID context, D3DDDI_VIDEO_PRESENT_TARGET_ID target, PDXGKARG_SYSTEM_DISPLAY_ENABLE_FLAGS flags,
				 UINT *width, UINT *height, D3DDDIFORMAT *format)
{
	SCREEN *s = ((ADAPTER *)context)->Screen;

	UNREFERENCED_PARAMETER(target);
	UNREFERENCED_PARAMETER(flags);
	if (!s)
		return STATUS_UNSUCCESSFUL;
	AsBefore(s, FALSE);
	s->Mode = 0;
	*width = PANEL_W;
	*height = PANEL_H;
	*format = D3DDDIFMT_X8R8G8B8;
	return STATUS_SUCCESS;
}

VOID APIENTRY MgpCrashWrite(PVOID context, PVOID source, UINT width, UINT height, UINT stride, UINT left, UINT top)
{
	SCREEN *s = ((ADAPTER *)context)->Screen;
	const ULONG *row;
	ULONG x, y;

	if (!s)
		return;
	for (y = 0; y < height && top + y < PANEL_H; ++y) {
		row = (const ULONG *)((const UCHAR *)source + y * stride);
		for (x = 0; x < width && left + x < PANEL_W; ++x)
			*(volatile ULONG *)(s->Frame[0] + (top + y) * PITCH + (left + x) * 4) = row[x];
	}
}

/* ------------------------------------------------------------------ start and stop */

/* A start in which no program has ever handed over a picture was black, however orderly its end: the user can switch a tablet with a black
 * screen off with the power key, too. Then the latch stays as it is, "open". */
static BOOLEAN Fair(const SCREEN *s)
{
	return s->Record.flips || Now() - s->Since < AT_LATEST_US;
}

/* The kernel calls this when it begins to shut down or to restart, while the file systems still work. Whoever got that far with
 * the desktop has seen it, so the build is a good one. */
static VOID NTAPI PowerState(PVOID context, PVOID what, PVOID on)
{
	SCREEN *s = context;

	if ((ULONG_PTR)what != PO_CB_SYSTEM_STATE_LOCK || KeGetCurrentIrql() != PASSIVE_LEVEL)
		return;
	MgpNote(H_SHUTDOWN, on != NULL, 0);
	s->Ending = on == NULL;
	if (on) {
		MgpHistoryHold(FALSE);
		MgpDesktopAgain();			/* Windows goes on after all */
		MgpClockAgain();
	} else {
		if (Fair(s))
			MgpDesktopOver(s->Record.flips != 0);
		MgpClockOver();
		MgpKeepSpeed(s->Adapter);
		Keep(s);
		MgpHistoryHold(TRUE);
	}
}

static NTSTATUS Listen(SCREEN *s)
{
	OBJECT_ATTRIBUTES oa;
	UNICODE_STRING name;
	NTSTATUS status;

	RtlInitUnicodeString(&name, L"\\Callback\\PowerState");
	InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	status = ExCreateCallback(&s->Power, &oa, FALSE, TRUE);
	if (!NT_SUCCESS(status))
		return status;
	s->Registration = ExRegisterCallback(s->Power, PowerState, s);
	return s->Registration ? STATUS_SUCCESS : STATUS_INSUFFICIENT_RESOURCES;
}

static VOID Discard(SCREEN *s)
{
	if (s->Registration)
		ExUnregisterCallback(s->Registration);
	if (s->Power)
		ObDereferenceObject(s->Power);
	if (s->NoSleep)
		PoReenableSleepStates(s->NoSleep);
	if (s->Frame[0])
		MmUnmapIoSpace(s->Frame[0], SCREEN_BYTES);
	MgpGive(&s->Second);
	MgpPanelForget();
	ExFreePoolWithTag(s, MGP_TAG);
}

static NTSTATUS Pictures(ADAPTER *a, SCREEN *s)
{
	PHYSICAL_ADDRESS base;
	ULONG i;

	base.QuadPart = (LONGLONG)MgpFound.Base;
	s->Pa[0] = MgpFound.Base;
	s->Frame[0] = MmMapIoSpaceEx(base, SCREEN_BYTES, PAGE_READWRITE | PAGE_WRITECOMBINE);
	if (!s->Frame[0])
		s->Frame[0] = MmMapIoSpaceEx(base, SCREEN_BYTES, PAGE_READWRITE | PAGE_NOCACHE);
	if (!s->Frame[0])
		return STATUS_INSUFFICIENT_RESOURCES;
	s->Buffers = 1;
	if (MgpTake(&s->Second, SCREEN_BYTES)) {
		s->Pa[1] = s->Second.Pa;
		s->Frame[1] = s->Second.Va;
		s->Buffers = 2;
	}
	for (i = 0; i < s->Buffers; ++i) {
		s->Va[i] = MgpKernelMap(a, s->Pa[i], SCREEN_BYTES >> PAGE_SHIFT, PTE_VOLATILE);
		if (!s->Va[i])
			return STATUS_INSUFFICIENT_RESOURCES;
	}
	s->Window = MgpKernelReserve(a, WINDOW_PAGES);
	return s->Window ? STATUS_SUCCESS : STATUS_INSUFFICIENT_RESOURCES;
}

/* Everything that can fail comes before the screen is asked for, and nothing on the panel changes here. */
NTSTATUS MgpScreenStart(ADAPTER *a)
{
	SCREEN *s;
	DXGK_DISPLAY_INFORMATION info;
	OBJECT_ATTRIBUTES oa;
	NTSTATUS status;
	HANDLE thread;

	if (!a->Info.graphics_ready)			/* without its firmware the GPU cannot draw */
		return STATUS_DEVICE_NOT_READY;
	status = MgpPanelFind();
	MgpRecord(a, L"panel found", status);
	if (!NT_SUCCESS(status))
		return status;
	s = ExAllocatePoolWithTag(NonPagedPoolNx, sizeof(*s), MGP_TAG);
	if (!s) {
		MgpPanelForget();
		return STATUS_NO_MEMORY;
	}
	RtlZeroMemory(s, sizeof(*s));
	s->Adapter = a;
	KeInitializeMutex(&s->Lock, 0);
	KeInitializeMutex(&s->Registers, 0);
	KeInitializeSpinLock(&s->WishLock);
	KeInitializeDpc(&s->Knock, Knock, s);
	KeInitializeEvent(&s->Event, SynchronizationEvent, FALSE);
	s->Period = 1000000 / PANEL_HZ;
	s->Since = s->Boundary = Now();
	s->Due = FIRST_KEEP_US;
	s->Tries = MgpSetting(L"Replug", TRIES);
	s->Deadline = s->Since + AT_LATEST_US;
	s->Sums = s->Since;
	s->Record.magic = MOCHA_GPU_SCREEN_MAGIC;
	s->Record.upright = MgpUprightFirst;
	s->Record.upright_status = (unsigned)MgpUprightAnswer;
	s->Record.abi = MOCHA_GPU_ABI;
	s->Record.bytes = sizeof(s->Record);
	status = Pictures(a, s);
	s->Record.buffers = s->Buffers;
	if (NT_SUCCESS(status))
		status = Listen(s);			/* without the notice every shutdown would look like a crash */
	if (NT_SUCCESS(status))
		status = MgpDesktopOpen();
	if (NT_SUCCESS(status)) {
		RtlZeroMemory(&info, sizeof(info));
		status = a->Dxgk.DxgkCbAcquirePostDisplayOwnership(a->Dxgk.DeviceHandle, &info);
		MgpKeep(L"Post", &info, sizeof(info));
		/* It must be the picture that was found. Width 0: Windows does not know any; then the display controller counts. */
		if (NT_SUCCESS(status) && info.Width && (info.Width != PANEL_W || info.Height != PANEL_H || info.Pitch != PITCH ||
							 info.PhysicAddress.QuadPart != (LONGLONG)MgpFound.Base))
			status = STATUS_GRAPHICS_INVALID_DISPLAY_ADAPTER;
	}
	MgpRecord(a, L"screen taken", status);
	if (!NT_SUCCESS(status)) {
		Discard(s);
		return status;
	}
	a->Screen = s;
	InitializeObjectAttributes(&oa, NULL, OBJ_KERNEL_HANDLE, NULL, NULL);
	status = PsCreateSystemThread(&thread, THREAD_ALL_ACCESS, &oa, NULL, NULL, Panel, a);
	if (NT_SUCCESS(status)) {
		status = ObReferenceObjectByHandle(thread, THREAD_ALL_ACCESS, *PsThreadType, KernelMode, (PVOID *)&s->Thread, NULL);
		ZwClose(thread);
	}
	if (!NT_SUCCESS(status)) {
		a->Screen = NULL;
		MgpSettle(a);
		Discard(s);
		return status;
	}
	/* The picture would be lost: this machine has no firmware that could light the panel again. */
	if (!NT_SUCCESS(PoDisableSleepStates(0, 7, &s->NoSleep)))
		s->NoSleep = NULL;
	a->Info.features |= MOCHA_GPU_FEATURE_DESKTOP;
	MgpHistoryStart(a);
	MgpNote(H_UPRIGHT, MgpUprightFirst, (ULONG)MgpUprightAnswer);
	return STATUS_SUCCESS;
}

VOID MgpScreenStop(ADAPTER *a)
{
	SCREEN *s = a->Screen;

	if (!s)
		return;
	MgpHistoryStop();
	InterlockedExchange(&s->Quit, 1);
	KeSetEvent(&s->Event, IO_NO_INCREMENT, FALSE);
	KeWaitForSingleObject(s->Thread, Executive, KernelMode, FALSE, NULL);
	ObDereferenceObject(s->Thread);
	Own(&s->Lock);
	s->Active = FALSE;
	Own(&s->Registers);
	AsBefore(s, TRUE);
	s->Mode = 0;
	Disown(&s->Registers);
	Disown(&s->Lock);
	Keep(s);
}

/* After the worker has ended and the GPU is off: nobody writes into the pictures any more. */
VOID MgpScreenFree(ADAPTER *a)
{
	SCREEN *s = a->Screen;

	if (!s)
		return;
	a->Info.features &= ~MOCHA_GPU_FEATURE_DESKTOP;
	a->Screen = NULL;
	MgpSettle(a);
	KeRemoveQueueDpc(&s->Knock);
	KeFlushQueuedDpcs();
	if (Fair(s))
		MgpDesktopOver(FALSE);			/* stopped in an orderly way, which says nothing about the picture */
	Discard(s);
}

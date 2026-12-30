/* What Windows asked for, when, and which program it came from: on the card within a second, also if the user switches the tablet off
 * by force. The registry of such a start ends after some forty seconds, which was too early for the black screen of version 6.
 *
 * The file lies beside the latch and has eight parts, one for each of the last eight starts with the screen. A part is a list of
 * lines of 32 bytes, and the first line says which start it was. A kind of line that comes again and again is written down only the
 * first times, and its number goes on. Numbers and the names of programs only.
 *
 * A thread of its own writes it, because a card may take its time and the panel's thread must not wait. The same thread looks
 * every half second whether the desktop has come (MgpScreenLook). Without the file, or without the thread, all else goes on. */
#include "screen.h"

#ifndef MGP_BUILD
#error build.py gives the build its number
#endif

NTSYSAPI NTSTATUS NTAPI ZwFlushBuffersFile(HANDLE FileHandle, PIO_STATUS_BLOCK IoStatusBlock);	/* ntifs.h */
NTKERNELAPI PCHAR NTAPI PsGetProcessImageFileName(PEPROCESS Process);				/* in no header; 15 characters */

#define HISTORY_FILE	L"\\SystemRoot\\System32\\drivers\\mochagpu-history.dat"
#define HISTORY_MAGIC	0x4847504dul			/* "MPGH" */
#define PARTS		8u
#define PART_BYTES	(64u << 10)
#define LOOK_MS		500

typedef struct _LINE {					/* ../test/record.py reads these, too */
	ULONG Ms;					/* since the start of Windows */
	USHORT Kind, Number;				/* H_xxx; the how-manieth of its kind */
	ULONG Program;					/* its number */
	ULONG A, B;
	CHAR Name[12];					/* of the program, cut off */
} LINE;

typedef struct _HEAD {					/* in place of the first line */
	ULONG Magic, Build, Start, Lines, Lost, Ms;
	LARGE_INTEGER Time;				/* of the clock, when Ms was taken */
} HEAD;
C_ASSERT(sizeof(LINE) == 32 && sizeof(HEAD) == 32);
#define LINES		(PART_BYTES / sizeof(LINE))

typedef struct _HISTORY {
	union { HEAD Head; LINE Line[LINES]; } *Part;	/* begins with a page, as a store without cache needs it */
	volatile LONG Next, Count[H_LAST];
	ULONG Stored;					/* the lines before this one are on the card */
	ULONG Place;					/* of the part, in the file */
	HANDLE File;
	BOOLEAN Held;					/* Windows shuts down */
	KMUTEX Lock;					/* for the file, and for Held */
	KEVENT Quit;
	PKTHREAD Thread;
	ADAPTER *Adapter;
} HISTORY;

static HISTORY *volatile History;
static volatile LONG Inside;

static ULONG Ms(VOID)
{
	return (ULONG)(KeQueryInterruptTime() / 10000);
}

/* How many lines of a kind are worth their place. */
static LONG Most(ULONG kind)
{
	switch (kind) {
	case H_WISH:
	case H_FLIP:
	case H_VSYNC:
	case H_CLOSE:
	case H_SUPPORTED:
	case H_ENUM:
		return 40;
	case H_SUMS:
		return 200;
	default:
		return 100;
	}
}

BOOLEAN MgpCaller(const CHAR *name)
{
	const CHAR *now = PsGetProcessImageFileName(PsGetCurrentProcess());

	return now && !strncmp(now, name, 15);
}

/* At any level. */
VOID MgpNote(ULONG kind, ULONG a, ULONG b)
{
	HISTORY *h;
	const CHAR *name;
	LONG number, at;
	LINE *l;
	ULONG i;

	InterlockedIncrement(&Inside);
	h = History;
	if (h && kind < H_LAST) {
		number = InterlockedIncrement(&h->Count[kind]);
		at = number <= Most(kind) ? InterlockedIncrement(&h->Next) : 0;
		if (at > 0 && at < (LONG)LINES) {
			l = &h->Part->Line[at];
			l->Ms = Ms();
			l->Number = (USHORT)number;
			l->Program = (ULONG)(ULONG_PTR)PsGetCurrentProcessId();
			l->A = a;
			l->B = b;
			name = PsGetProcessImageFileName(PsGetCurrentProcess());
			for (i = 0; name && i < sizeof(l->Name) && name[i]; ++i)
				l->Name[i] = name[i];
			_DataSynchronizationBarrier();
			*(volatile USHORT *)&l->Kind = (USHORT)kind;	/* now it is whole */
		}
	}
	InterlockedDecrement(&Inside);
}

/* ------------------------------------------------------------------ the file */

static NTSTATUS Transfer(HISTORY *h, BOOLEAN store, ULONG place, PVOID data, ULONG bytes)
{
	LARGE_INTEGER at;
	IO_STATUS_BLOCK io;

	at.QuadPart = place;
	return store ? ZwWriteFile(h->File, NULL, NULL, NULL, &io, data, bytes, &at, NULL)
		     : ZwReadFile(h->File, NULL, NULL, NULL, &io, data, bytes, &at, NULL);
}

/* Takes the part after the youngest one, and empties it. */
static NTSTATUS OpenFile(HISTORY *h)
{
	OBJECT_ATTRIBUTES oa;
	UNICODE_STRING name;
	IO_STATUS_BLOCK io;
	ULONG i, last = 0;
	NTSTATUS status;
	HEAD *page;

	RtlInitUnicodeString(&name, HISTORY_FILE);
	InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	status = ZwCreateFile(&h->File, FILE_READ_DATA | FILE_WRITE_DATA | SYNCHRONIZE, &oa, &io, NULL, FILE_ATTRIBUTE_NORMAL,
			      FILE_SHARE_READ, FILE_OPEN_IF, FILE_SYNCHRONOUS_IO_NONALERT | FILE_NON_DIRECTORY_FILE |
			      FILE_WRITE_THROUGH | FILE_NO_INTERMEDIATE_BUFFERING, NULL, 0);
	if (!NT_SUCCESS(status)) {
		h->File = NULL;
		return status;
	}
	status = STATUS_NO_MEMORY;
	page = ExAllocatePoolWithTag(NonPagedPoolNx, PART_BYTES, MGP_TAG);
	if (!page)
		goto out;
	for (i = 0; i < PARTS; ++i) {
		RtlZeroMemory(page, PAGE_SIZE);
		if (NT_SUCCESS(Transfer(h, FALSE, i * PART_BYTES, page, PAGE_SIZE)) && page->Magic == HISTORY_MAGIC)
			last = max(last, page->Start);
	}
	h->Part->Head.Start = last + 1;
	h->Place = last % PARTS * PART_BYTES;
	RtlZeroMemory(page, PART_BYTES);
	status = Transfer(h, TRUE, h->Place, page, PART_BYTES);
	ExFreePoolWithTag(page, MGP_TAG);
out:
	if (!NT_SUCCESS(status)) {				/* no part of its own: then the old ones stay whole */
		ZwClose(h->File);
		h->File = NULL;
	}
	return status;
}

/* The pages with new lines, and the first one, which says how many there are. */
static VOID Store(HISTORY *h)
{
	const ULONG next = min((ULONG)max(h->Next, 0) + 1, LINES);
	ULONG done = h->Stored, first, end;
	IO_STATUS_BLOCK io;

	while (done < next && h->Part->Line[done].Kind)		/* one that is being written comes the next time */
		++done;
	if (done == h->Stored || !h->File)
		return;
	first = h->Stored * sizeof(LINE) & ~(PAGE_SIZE - 1);
	end = (done * sizeof(LINE) + PAGE_SIZE - 1) & ~(PAGE_SIZE - 1);
	h->Part->Head.Lines = done;
	h->Part->Head.Lost = (ULONG)max(h->Next, 0) + 1 - next;
	if (!NT_SUCCESS(Transfer(h, TRUE, h->Place + first, (PUCHAR)h->Part + first, end - first)) ||
	    (first && !NT_SUCCESS(Transfer(h, TRUE, h->Place, h->Part, PAGE_SIZE))))
		return;
	ZwFlushBuffersFile(h->File, &io);
	h->Stored = done;
}

static VOID Own(HISTORY *h)
{
	KeWaitForSingleObject(&h->Lock, Executive, KernelMode, FALSE, NULL);
}

/* Soon after the notice of the shutdown the file systems put their volumes in order, and whoever writes after that leaves the card as
 * after a power-off by force. So the last lines go out with the notice, and none after it, unless Windows goes on after all. */
VOID MgpHistoryHold(BOOLEAN hold)
{
	HISTORY *h;

	InterlockedIncrement(&Inside);
	h = History;
	if (h) {
		Own(h);
		if (hold && !h->Held)
			Store(h);
		h->Held = hold;
		KeReleaseMutex(&h->Lock, FALSE);
	}
	InterlockedDecrement(&Inside);
}

static VOID NTAPI Keeper(PVOID context)
{
	HISTORY *h = context;
	LARGE_INTEGER pause;
	NTSTATUS status;
	BOOLEAN quit;

	pause.QuadPart = -10000ll * LOOK_MS;
	Own(h);
	status = h->Held ? STATUS_SHUTDOWN_IN_PROGRESS : OpenFile(h);
	KeReleaseMutex(&h->Lock, FALSE);
	MgpKeep(L"History", &status, sizeof(status));
	do {
		quit = KeWaitForSingleObject(&h->Quit, Executive, KernelMode, FALSE, &pause) == STATUS_SUCCESS;
		if (!quit)
			MgpScreenLook(h->Adapter);
		Own(h);
		if (!h->Held)
			Store(h);
		KeReleaseMutex(&h->Lock, FALSE);
	} while (!quit);
	if (h->File)
		ZwClose(h->File);
	PsTerminateSystemThread(STATUS_SUCCESS);
}

/* ------------------------------------------------------------------ start and stop */

VOID MgpHistoryStart(ADAPTER *a)
{
	HISTORY *h = ExAllocatePoolWithTag(NonPagedPoolNx, sizeof(*h), MGP_TAG);
	OBJECT_ATTRIBUTES oa;
	NTSTATUS status;
	HANDLE thread;

	if (!h)
		return;
	RtlZeroMemory(h, sizeof(*h));
	h->Part = ExAllocatePoolWithTag(NonPagedPoolNx, PART_BYTES, MGP_TAG);
	if (!h->Part) {
		ExFreePoolWithTag(h, MGP_TAG);
		return;
	}
	RtlZeroMemory(h->Part, PART_BYTES);
	h->Part->Head.Magic = HISTORY_MAGIC;
	h->Part->Head.Build = MGP_BUILD;
	h->Part->Head.Ms = Ms();
	KeQuerySystemTimePrecise(&h->Part->Head.Time);
	h->Stored = 1;
	h->Adapter = a;
	KeInitializeMutex(&h->Lock, 0);
	KeInitializeEvent(&h->Quit, NotificationEvent, FALSE);
	History = h;
	MgpNote(H_BEGIN, 0, 0);
	InitializeObjectAttributes(&oa, NULL, OBJ_KERNEL_HANDLE, NULL, NULL);
	status = PsCreateSystemThread(&thread, THREAD_ALL_ACCESS, &oa, NULL, NULL, Keeper, h);
	if (NT_SUCCESS(status)) {
		status = ObReferenceObjectByHandle(thread, THREAD_ALL_ACCESS, *PsThreadType, KernelMode, (PVOID *)&h->Thread, NULL);
		ZwClose(thread);
		if (!NT_SUCCESS(status)) {		/* it runs, and it is not known when it ends: so its memory stays */
			KeSetEvent(&h->Quit, IO_NO_INCREMENT, FALSE);
			History = NULL;
			return;
		}
	}
}

/* What it has not stored yet is stored. After this nobody asks for the screen any more. */
VOID MgpHistoryStop(VOID)
{
	HISTORY *h = History;

	if (!h)
		return;
	KeSetEvent(&h->Quit, IO_NO_INCREMENT, FALSE);
	if (h->Thread) {
		KeWaitForSingleObject(h->Thread, Executive, KernelMode, FALSE, NULL);
		ObDereferenceObject(h->Thread);
	}
	History = NULL;
	_DataSynchronizationBarrier();
	while (Inside)
		YieldProcessor();
	ExFreePoolWithTag(h->Part, MGP_TAG);
	ExFreePoolWithTag(h, MGP_TAG);
}

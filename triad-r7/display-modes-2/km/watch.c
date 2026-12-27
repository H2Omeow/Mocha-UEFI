/* A small file on the card, the latch, and what happened, in the registry (Services\mochadisp\Record).
 *
 * If this driver goes wrong there is no picture, and nobody can repair anything on the tablet. So the file says, before the first
 * register is touched, that a session has been opened, and it says so until the session has either ended in an orderly way,
 * with at least one picture, or gone well for five minutes. A start that finds such a session draws its conclusions:
 *	- a build that has never gone well for a minute is not tried again: DriverEntry fails, and Windows takes Microsoft's
 *	  driver in the same start. Another build has another number and gets its own try; so does this one if the file is deleted;
 *	- the size that was in use then is not offered any more; one that had gone well before has to fail twice in a row;
 *	- after three such sessions in a row one start is Microsoft's in any case.
 * Holding the power key until the tablet goes off is therefore all that has to be done when the screen stays black.
 * It is a file and not the registry, because the registry is written to the card only now and then.
 *
 * Only a thread of its own writes the file while Windows runs; whoever is in a call of dxgkrnl waits for it at most half a second. */
#include "mdm.h"

NTSYSAPI NTSTATUS NTAPI ZwFlushBuffersFile(HANDLE FileHandle, PIO_STATUS_BLOCK IoStatusBlock);	/* ntifs.h */

#ifndef MDM_BUILD
#error build.py gives the build its number
#endif

/* ------------------------------------------------------------------ the record */

static HANDLE Open(VOID)
{
	OBJECT_ATTRIBUTES oa;
	UNICODE_STRING name;
	HANDLE service, record = NULL;

	if (KeGetCurrentIrql() != PASSIVE_LEVEL || !MdmRegistryPath.Buffer)
		return NULL;
	InitializeObjectAttributes(&oa, &MdmRegistryPath, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	if (!NT_SUCCESS(ZwOpenKey(&service, KEY_CREATE_SUB_KEY, &oa)))
		return NULL;
	RtlInitUnicodeString(&name, L"Record");
	InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, service, NULL);
	if (!NT_SUCCESS(ZwCreateKey(&record, KEY_SET_VALUE | KEY_QUERY_VALUE, &oa, 0, NULL, REG_OPTION_NON_VOLATILE, NULL)))
		record = NULL;
	ZwClose(service);
	return record;
}

VOID MdmKeep(PCWSTR name, const VOID *data, ULONG bytes)
{
	UNICODE_STRING value;
	HANDLE record = Open();

	if (!record)
		return;
	RtlInitUnicodeString(&value, name);
	ZwSetValueKey(record, &value, 0, REG_BINARY, (PVOID)data, bytes);
	ZwClose(record);
}

/* How a step ended; the four bytes are the status. */
VOID MdmStage(PCWSTR stage, NTSTATUS status)
{
	MdmKeep(stage, &status, sizeof(status));
}

/* ------------------------------------------------------------------ the latch */

#define LATCH_FILE	L"\\SystemRoot\\System32\\drivers\\mochadisp.dat"
#define LATCH_MAGIC	0x504d444du			/* "MDMP" */

typedef struct _LATCH {			/* the first bytes of the file; ../test/record.py reads them, too */
	ULONG Magic;
	ULONG Build;
	ULONG Open;			/* sessions in a row that were cut off, with the one that runs */
	ULONG At;			/* AT_xxx: how far the last start came, until the build is proven */
	ULONG Proven;			/* it has once shown pictures for a minute */
	ULONG Mode;			/* the size in use, if it is not the panel's own */
	ULONG Good;			/* one bit for each size that was in use for half a minute */
	ULONG Blocked;			/* one bit for each size that is not offered any more */
	ULONG Refused;			/* starts that were left to Microsoft's driver */
	ULONG Before;			/* the size in use when the session before the last one was cut off, or 0 */
} LATCH;

static LATCH Latch;			/* as on the card. DriverEntry and StartDevice, then the thread: never two at a time */

/* The whole file is one page, and it is on the card when this returns. */
static NTSTATUS LatchFile(BOOLEAN store)
{
	OBJECT_ATTRIBUTES oa;
	UNICODE_STRING name;
	IO_STATUS_BLOCK io;
	LARGE_INTEGER at;
	NTSTATUS status;
	HANDLE file;
	PVOID page;

	page = ExAllocatePoolWithTag(NonPagedPoolNx, PAGE_SIZE, MDM_TAG);	/* aligned, as a store without cache needs it */
	if (!page)
		return STATUS_NO_MEMORY;
	RtlZeroMemory(page, PAGE_SIZE);
	RtlInitUnicodeString(&name, LATCH_FILE);
	InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	status = ZwCreateFile(&file, FILE_READ_DATA | FILE_WRITE_DATA | SYNCHRONIZE, &oa, &io, NULL, FILE_ATTRIBUTE_NORMAL,
			      FILE_SHARE_READ, FILE_OPEN_IF, FILE_SYNCHRONOUS_IO_NONALERT | FILE_NON_DIRECTORY_FILE |
			      FILE_WRITE_THROUGH | FILE_NO_INTERMEDIATE_BUFFERING, NULL, 0);
	if (NT_SUCCESS(status)) {
		at.QuadPart = 0;
		if (store) {
			RtlCopyMemory(page, &Latch, sizeof(Latch));
			status = ZwWriteFile(file, NULL, NULL, NULL, &io, page, PAGE_SIZE, &at, NULL);
			if (NT_SUCCESS(status))
				status = ZwFlushBuffersFile(file, &io);
		} else {
			RtlZeroMemory(&Latch, sizeof(Latch));
			status = ZwReadFile(file, NULL, NULL, NULL, &io, page, PAGE_SIZE, &at, NULL);
			if (NT_SUCCESS(status) && io.Information >= sizeof(Latch))
				RtlCopyMemory(&Latch, page, sizeof(Latch));
			if (status == STATUS_END_OF_FILE)	/* it has just been made */
				status = STATUS_SUCCESS;
		}
		ZwClose(file);
	}
	ExFreePoolWithTag(page, MDM_TAG);
	return status;
}

static NTSTATUS Store(VOID)
{
	NTSTATUS status = LatchFile(TRUE);

	MdmKeep(L"Latch", &Latch, sizeof(Latch));
	return status;
}

/* What the last sessions mean for this one. Returns whether the driver may start. */
static BOOLEAN Judge(LATCH *l)
{
	if (l->Magic != LATCH_MAGIC || l->Build != MDM_BUILD) {
		RtlZeroMemory(l, sizeof(*l));
		l->Magic = LATCH_MAGIC;
		l->Build = MDM_BUILD;
	}
	if (l->Mode >= MODES)
		l->Mode = 0;
	if (l->Open && !l->Proven) {
		++l->Refused;
		return FALSE;
	}
	if (l->Open && l->Mode && (!(l->Good >> l->Mode & 1) || l->Mode == l->Before)) {
		l->Blocked |= 1u << l->Mode;
		l->Good &= ~(1u << l->Mode);
	}
	l->Before = l->Open ? l->Mode : 0;
	l->Mode = 0;
	if (l->Open >= 3) {
		l->Open = 2;
		++l->Refused;
		return FALSE;
	}
	++l->Open;
	return TRUE;
}

NTSTATUS MdmLatchOpen(VOID)
{
	NTSTATUS status = LatchFile(FALSE);
	BOOLEAN go;

	if (!NT_SUCCESS(status))
		return status;
	go = Judge(&Latch);
	status = Store();				/* without a note of it there is no start */
	return go ? status : STATUS_DRIVER_BLOCKED;
}

VOID MdmLatchAt(ULONG at)
{
	if (Latch.Proven)
		return;
	Latch.At = at;
	Store();
}

VOID MdmLatchClose(VOID)
{
	if (Latch.Open)
		--Latch.Open;
	Store();
}

ULONG MdmLatchBlocked(VOID)
{
	return Latch.Blocked;
}

/* ------------------------------------------------------------------ the thread */

#define SECOND		10000000ll
#define GOOD_AFTER	(30 * SECOND)
#define PROVEN_AFTER	(60 * SECOND)
#define CLOSED_AFTER	(300 * SECOND)
enum { RUNNING, ENDING, ENDED, RESUMING };

static struct {
	PKTHREAD Thread;
	KEVENT Wake, Stored;
	volatile LONG Mode;				/* the one that is about to be set, or -1 */
	volatile LONG Session;				/* RUNNING ... */
	volatile LONG Asked, Answered;
	volatile LONG Quit;
	PCALLBACK_OBJECT Power;
	PVOID Registration;
} Watch;

static VOID Report(SCREEN *s)
{
	LONG counts[COUNTS + 2];
	ULONG i;

	for (i = 0; i < COUNTS; ++i)
		counts[i] = InterlockedCompareExchange(&s->Counts[i], 0, 0);
	counts[COUNTS] = s->LastPresent;
	counts[COUNTS + 1] = s->LongestPresent;
	MdmKeep(L"Counts", counts, sizeof(counts));
	MdmKeep(L"Modes", s->Notes, sizeof(s->Notes));
}

/* One look at what has happened. started, since: when the session and the present size began. Returns whether the card has to
 * hear of it. */
static BOOLEAN Observe(const SCREEN *s, LATCH *l, LONGLONG now, LONGLONG started, LONGLONG since)
{
	const LATCH before = *l;

	if (s->Counts[N_PRESENTS] && !l->Proven)
		l->At = AT_PICTURE;
	if (s->Counts[N_PRESENTS] && s->Active) {
		if (now - since >= GOOD_AFTER)
			l->Good |= 1u << l->Mode;
		if (now - started >= PROVEN_AFTER)
			l->Proven = 1;
		if (now - started >= CLOSED_AFTER && (l->Good >> l->Mode & 1))
			l->Open = 0;
	}
	return RtlCompareMemory(&before, l, sizeof(before)) != sizeof(before);
}

static VOID NTAPI Worker(PVOID context)
{
	SCREEN *s = context;
	LONGLONG started = KeQueryInterruptTime(), since = started, reported = started, now;
	LARGE_INTEGER pause;
	BOOLEAN change, tell, quit;
	LONG mode, session, asked;

	pause.QuadPart = -5 * SECOND;
	do {
		KeWaitForSingleObject(&Watch.Wake, Executive, KernelMode, FALSE, &pause);
		asked = Watch.Asked;
		__dmb(_ARM_BARRIER_ISH);				/* what was asked for has been written before the number */
		now = KeQueryInterruptTime();
		quit = Watch.Quit != 0;
		session = Watch.Session;
		change = tell = FALSE;
		mode = InterlockedExchange(&Watch.Mode, -1);
		if (mode >= 0 && session == RUNNING) {
			tell = TRUE;
			since = now;
			change = Latch.Mode != (ULONG)mode;
			Latch.Mode = mode;
			if (!Latch.Open && !(Latch.Good >> mode & 1)) {	/* a size that is tried for the first time */
				Latch.Open = 1;
				change = TRUE;
			}
		}
		if (MdmPanelUnderflow())
			InterlockedIncrement(&s->Counts[N_UNDERFLOWS]);
		if (session == RESUMING) {			/* Windows wanted to stop, and goes on after all */
			InterlockedCompareExchange(&Watch.Session, RUNNING, RESUMING);
			started = since = now;
			++Latch.Open;
			change = TRUE;
		} else if (session == ENDING || quit) {
			InterlockedCompareExchange(&Watch.Session, ENDED, ENDING);
			if (s->Counts[N_PRESENTS]) {
				change = Latch.Open || Latch.Mode;
				Latch.Open = Latch.Mode = 0;
			}
			tell = TRUE;
		} else if (session == RUNNING && Observe(s, &Latch, now, started, since)) {
			change = TRUE;
		}
		if (change)
			Store();
		if (tell || change || now - reported >= CLOSED_AFTER) {
			Report(s);
			reported = now;
		}
		InterlockedExchange(&Watch.Answered, asked);
		KeSetEvent(&Watch.Stored, 0, FALSE);
	} while (!quit);
	PsTerminateSystemThread(STATUS_SUCCESS);
}

/* Has the thread look at what was asked for, and waits until it is done; the round that it may be in does not count. */
static VOID Ask(LONG milliseconds)
{
	const LONG number = InterlockedIncrement(&Watch.Asked);
	LARGE_INTEGER limit;
	int round;

	limit.QuadPart = -10000ll * milliseconds;
	KeSetEvent(&Watch.Wake, 0, FALSE);
	for (round = 0; round < 3; ++round) {
		KeClearEvent(&Watch.Stored);
		if (Watch.Answered - number >= 0 ||
		    KeWaitForSingleObject(&Watch.Stored, Executive, KernelMode, FALSE, &limit) == STATUS_TIMEOUT)
			break;
	}
}

VOID MdmWatchMode(ULONG mode)
{
	if (!Watch.Thread)
		return;
	InterlockedExchange(&Watch.Mode, mode);
	if (mode)
		Ask(500);
	else
		KeSetEvent(&Watch.Wake, 0, FALSE);
}

/* The kernel calls this when it begins to shut down or to restart, while the file systems still work. */
static VOID NTAPI PowerState(PVOID context, PVOID what, PVOID on)
{
	if ((ULONG_PTR)what != PO_CB_SYSTEM_STATE_LOCK || KeGetCurrentIrql() != PASSIVE_LEVEL)
		return;
	if (on) {
		if (InterlockedCompareExchange(&Watch.Session, RESUMING, ENDED) == ENDED)
			KeSetEvent(&Watch.Wake, 0, FALSE);
	} else if (InterlockedCompareExchange(&Watch.Session, ENDING, RUNNING) == RUNNING) {
		Ask(3000);
	}
}

NTSTATUS MdmWatchStart(SCREEN *s)
{
	OBJECT_ATTRIBUTES oa;
	UNICODE_STRING name;
	NTSTATUS status;
	HANDLE thread;

	RtlZeroMemory(&Watch, sizeof(Watch));
	Watch.Mode = -1;
	if (!Latch.Open) {				/* the device was stopped and starts once more */
		Latch.Open = 1;
		Store();
	}
	KeInitializeEvent(&Watch.Wake, SynchronizationEvent, FALSE);
	KeInitializeEvent(&Watch.Stored, NotificationEvent, FALSE);
	InitializeObjectAttributes(&oa, NULL, OBJ_KERNEL_HANDLE, NULL, NULL);
	status = PsCreateSystemThread(&thread, THREAD_ALL_ACCESS, &oa, NULL, NULL, Worker, s);
	if (!NT_SUCCESS(status))
		return status;
	status = ObReferenceObjectByHandle(thread, THREAD_ALL_ACCESS, NULL, KernelMode, (PVOID *)&Watch.Thread, NULL);
	ZwClose(thread);
	if (!NT_SUCCESS(status)) {			/* cannot be; the thread must not outlive the picture */
		Watch.Thread = NULL;
		InterlockedExchange(&Watch.Quit, 1);
		Ask(3000);
		return status;
	}
	/* Without the notice every shutdown would look like a crash. */
	RtlInitUnicodeString(&name, L"\\Callback\\PowerState");
	InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	status = ExCreateCallback(&Watch.Power, &oa, FALSE, TRUE);
	if (NT_SUCCESS(status)) {
		Watch.Registration = ExRegisterCallback(Watch.Power, PowerState, NULL);
		if (!Watch.Registration)
			status = STATUS_INSUFFICIENT_RESOURCES;
	}
	if (!NT_SUCCESS(status))
		MdmWatchStop();
	return status;
}

VOID MdmWatchStop(VOID)
{
	if (Watch.Registration)
		ExUnregisterCallback(Watch.Registration);
	if (Watch.Power)
		ObDereferenceObject(Watch.Power);
	Watch.Registration = Watch.Power = NULL;
	if (!Watch.Thread)
		return;
	InterlockedExchange(&Watch.Quit, 1);
	KeSetEvent(&Watch.Wake, 0, FALSE);
	KeWaitForSingleObject(Watch.Thread, Executive, KernelMode, FALSE, NULL);
	ObDereferenceObject(Watch.Thread);
	Watch.Thread = NULL;
}

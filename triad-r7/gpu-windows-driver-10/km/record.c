/* What happened, kept in the registry of the installed Windows: HKLM\SYSTEM\CurrentControlSet\Services\<service>\Record.
 * On the board there is no debugger; the card is read back afterwards. Status codes, counters and register words only.
 *
 * And the latch. A processor that reads a register of a GPU that does not answer may stand still for good, and Windows
 * starts this driver before anybody can log on. So before the hardware is touched, a small file on the card says that
 * this build is trying, and it says "over" when half a minute has gone by without trouble, or when the start ended with an
 * error in an orderly way. If the next start finds the try unfinished, the driver leaves the hardware alone and Windows
 * comes up without it. Another build has another number and gets its own try; without another build, deleting the file
 * gives a new one. It is a file and not the registry, because so early the registry only says that it has written:
 * ZwFlushKey returns success and does nothing until the first program of Windows, smss.exe, has started.
 *
 * The same file has a second latch, for the starts in which this driver takes the screen. If the desktop does not come up,
 * nobody can say so to Windows, and the user switches the tablet off. So a session with the screen counts as open until Windows
 * shuts down or restarts in an orderly way, or until it has gone well for ten minutes. A build that has never got that far has
 * one try; after that it comes up without the screen, as version 2 did, until the setting is made anew (the file is deleted).
 * A build that has once got that far goes on, and only after two sessions in a row that ended badly one goes without.
 *
 * And a third one, in the same way, for the sessions in which the GPU's clock may be raised (../hw/pace.c). Too fast a chip computes
 * wrongly or stands still, and then nobody can say so either. After a session without an orderly end the next one stays at the first
 * speed; if that one ends well, the one after it may be fast again. A build that has once been fast and ended well has two tries. */
#include "mgp.h"

#ifndef MGP_BUILD
#error build.py gives the build its number
#endif

NTSYSAPI NTSTATUS NTAPI ZwFlushBuffersFile(HANDLE FileHandle, PIO_STATUS_BLOCK IoStatusBlock);	/* ntifs.h */

static HANDLE Open(VOID)
{
	OBJECT_ATTRIBUTES oa;
	UNICODE_STRING name;
	HANDLE service, record = NULL;

	if (KeGetCurrentIrql() != PASSIVE_LEVEL || !MgpRegistryPath.Buffer)
		return NULL;
	InitializeObjectAttributes(&oa, &MgpRegistryPath, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	if (!NT_SUCCESS(ZwOpenKey(&service, KEY_CREATE_SUB_KEY, &oa)))
		return NULL;
	RtlInitUnicodeString(&name, L"Record");
	InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, service, NULL);
	if (!NT_SUCCESS(ZwCreateKey(&record, KEY_SET_VALUE | KEY_QUERY_VALUE, &oa, 0, NULL, REG_OPTION_NON_VOLATILE, NULL)))
		record = NULL;
	ZwClose(service);
	return record;
}

static NTSTATUS Store(HANDLE record, PCWSTR name, ULONG type, const VOID *data, ULONG bytes)
{
	UNICODE_STRING value;

	RtlInitUnicodeString(&value, name);
	return ZwSetValueKey(record, &value, 0, type, (PVOID)data, bytes);
}

/* The last stage that was reached, how it ended, and the counters up to then. Each stage is a value of its own beside those of MgpKeep,
 * and for the registry "Screen" and "screen" are one name. */
VOID MgpRecord(ADAPTER *a, PCWSTR stage, NTSTATUS status)
{
	ULONG number = (ULONG)status;
	HANDLE record = Open();

	if (!record)
		return;
	Store(record, L"Stage", REG_SZ, stage, (ULONG)(wcslen(stage) + 1) * sizeof(WCHAR));
	Store(record, stage, REG_DWORD, &number, sizeof(number));
	ZwClose(record);
	if (a)
		MgpKeepCounts(a);
}

VOID MgpKeepCounts(ADAPTER *a)
{
	LONG counts[RTL_NUMBER_OF(a->Counts)];
	ULONG i;

	for (i = 0; i < RTL_NUMBER_OF(counts); ++i)
		counts[i] = InterlockedCompareExchange(&a->Counts[i], 0, 0);
	MgpKeep(L"Counts", counts, sizeof(counts));
}

VOID MgpKeepSpeed(ADAPTER *a)
{
	MOCHA_GPU_CLOCK clock;

	RtlZeroMemory(&clock, sizeof(clock));
	a->Engine->Speed(a, &clock);
	MgpKeep(L"Clock", &clock, sizeof(clock));
}

VOID MgpKeep(PCWSTR name, const VOID *data, ULONG bytes)
{
	HANDLE record = Open();

	if (!record)
		return;
	Store(record, name, REG_BINARY, data, bytes);
	ZwClose(record);
}

ULONG MgpSetting(PCWSTR name, ULONG otherwise)
{
	ULONG buffer[sizeof(KEY_VALUE_PARTIAL_INFORMATION) / sizeof(ULONG) + 1];
	KEY_VALUE_PARTIAL_INFORMATION *v = (KEY_VALUE_PARTIAL_INFORMATION *)buffer;
	OBJECT_ATTRIBUTES oa;
	UNICODE_STRING value;
	HANDLE service;
	NTSTATUS status;
	ULONG got;

	if (KeGetCurrentIrql() != PASSIVE_LEVEL || !MgpRegistryPath.Buffer)
		return otherwise;
	InitializeObjectAttributes(&oa, &MgpRegistryPath, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	if (!NT_SUCCESS(ZwOpenKey(&service, KEY_QUERY_VALUE, &oa)))
		return otherwise;
	RtlInitUnicodeString(&value, name);
	status = ZwQueryValueKey(service, &value, KeyValuePartialInformation, v, sizeof(buffer), &got);
	ZwClose(service);
	if (!NT_SUCCESS(status) || v->Type != REG_DWORD || v->DataLength != sizeof(ULONG))
		return otherwise;
	RtlCopyMemory(&got, v->Data, sizeof(got));
	return got;
}

/* ------------------------------------------------------------------ the latch */

#define LATCH_FILE	L"\\SystemRoot\\System32\\drivers\\mochagpu.dat"
#define LATCH_MAGIC	0x4b47504dul			/* "MPGK" */

typedef struct _LATCH {			/* the first bytes of the file; ../test/record.py reads them, too */
	ULONG Magic;
	ULONG Build;
	ULONG Unfinished;		/* starts of this build that touched the hardware and did not get to say "good" */
	ULONG At;			/* GK_AT_xxx: how far the last one came */
	ULONG Proven;			/* this build has once run for half a minute */
	ULONG Refused;			/* starts at which the hardware was left alone */
	ULONG Open;			/* sessions with the screen in a row that did not end well; FAILED: the driver says so itself */
	ULONG Shown;			/* this build has once shown the desktop and ended well */
	ULONG Denied;			/* starts without the screen because of Open */
	ULONG Fast;			/* sessions with a clock that may rise, in a row, that did not end well */
	ULONG Swift;			/* this build has once been fast and ended well */
	ULONG Slowed;			/* sessions at the first speed because of Fast */
} LATCH;

#define FAILED	0x100u

static KMUTEX LatchLock;			/* the file is read, changed and written: by one at a time */
static BOOLEAN Session;			/* the screen is ours, and the file says "open" */

/* The whole file is one page. through: it is on the card when this returns. Otherwise Windows writes it within seconds. */
static NTSTATUS LatchFile(LATCH *latch, BOOLEAN store, BOOLEAN through)
{
	OBJECT_ATTRIBUTES oa;
	UNICODE_STRING name;
	IO_STATUS_BLOCK io;
	LARGE_INTEGER at;
	NTSTATUS status;
	HANDLE file;
	PVOID page;

	page = ExAllocatePoolWithTag(NonPagedPoolNx, PAGE_SIZE, MGP_TAG);	/* aligned, as a store without cache needs it */
	if (!page)
		return STATUS_NO_MEMORY;
	RtlZeroMemory(page, PAGE_SIZE);
	RtlInitUnicodeString(&name, LATCH_FILE);
	InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	status = ZwCreateFile(&file, FILE_READ_DATA | FILE_WRITE_DATA | SYNCHRONIZE, &oa, &io, NULL, FILE_ATTRIBUTE_NORMAL,
			      FILE_SHARE_READ, FILE_OPEN_IF, FILE_SYNCHRONOUS_IO_NONALERT | FILE_NON_DIRECTORY_FILE |
			      (through ? FILE_WRITE_THROUGH | FILE_NO_INTERMEDIATE_BUFFERING : 0), NULL, 0);
	if (NT_SUCCESS(status)) {
		at.QuadPart = 0;
		if (store) {
			RtlCopyMemory(page, latch, sizeof(*latch));
			status = ZwWriteFile(file, NULL, NULL, NULL, &io, page, PAGE_SIZE, &at, NULL);
			if (NT_SUCCESS(status) && through)
				status = ZwFlushBuffersFile(file, &io);
		} else {
			RtlZeroMemory(latch, sizeof(*latch));
			status = ZwReadFile(file, NULL, NULL, NULL, &io, page, PAGE_SIZE, &at, NULL);
			if (NT_SUCCESS(status) && io.Information >= sizeof(*latch))
				RtlCopyMemory(latch, page, sizeof(*latch));
			if (status == STATUS_END_OF_FILE)	/* it has just been made */
				status = STATUS_SUCCESS;
		}
		ZwClose(file);
	}
	ExFreePoolWithTag(page, MGP_TAG);
	return status;
}

/* The same numbers for the reader of the registry. */
static VOID Mirror(const LATCH *latch)
{
	MgpKeep(L"Latch", latch, sizeof(*latch));
}

static VOID Own(VOID)
{
	KeWaitForSingleObject(&LatchLock, Executive, KernelMode, FALSE, NULL);
}

static VOID Disown(VOID)
{
	KeReleaseMutex(&LatchLock, FALSE);
}

static BOOLEAN Ours(const LATCH *latch)
{
	return latch->Magic == LATCH_MAGIC && latch->Build == MGP_BUILD;
}

static VOID Fresh(LATCH *latch)
{
	RtlZeroMemory(latch, sizeof(*latch));
	latch->Magic = LATCH_MAGIC;
	latch->Build = MGP_BUILD;
}

/* Windows may also have been shut down in the first half minute. For a build that has run before, one or two of these do not
 * count. */
static BOOLEAN Blocked(const LATCH *latch)
{
	return latch->Unfinished >= (latch->Proven ? 3u : 1u);
}

/* Before the hardware is touched for the first time. Any error: leave it alone. */
NTSTATUS MgpAttempt(ADAPTER *a)
{
	LATCH latch;
	NTSTATUS status;

	Own();
	status = LatchFile(&latch, FALSE, TRUE);
	if (!NT_SUCCESS(status))
		goto out;
	if (!Ours(&latch))
		Fresh(&latch);
	if (Blocked(&latch)) {
		++latch.Refused;
		LatchFile(&latch, TRUE, FALSE);
		Mirror(&latch);
		status = STATUS_DRIVER_BLOCKED;
		goto out;
	}
	++latch.Unfinished;
	latch.At = 0;
	status = LatchFile(&latch, TRUE, TRUE);
	Mirror(&latch);
	a->Attempt = NT_SUCCESS(status);
	a->Careful = !latch.Proven;
	a->AttemptSince = KeQueryInterruptTime();
out:
	Disown();
	return status;
}

/* How far it came, until this build has once proven itself: written through each time, because it may be the last. */
VOID MgpAttemptAt(ADAPTER *a, ULONG at)
{
	LATCH latch;

	if (!a->Attempt || !a->Careful)
		return;
	Own();
	if (NT_SUCCESS(LatchFile(&latch, FALSE, TRUE))) {
		latch.At = at;
		LatchFile(&latch, TRUE, TRUE);
		Mirror(&latch);
	}
	Disown();
}

/* Not written through: this comes from the thread that everything else waits for. If Windows does not get to it, the start
 * counts as unfinished once too often. */
VOID MgpAttemptOver(ADAPTER *a, BOOLEAN proven)
{
	LATCH latch;

	if (!a->Attempt)
		return;
	Own();
	if (NT_SUCCESS(LatchFile(&latch, FALSE, FALSE))) {
		latch.Unfinished = 0;
		if (proven)
			latch.Proven = 1;
		if (NT_SUCCESS(LatchFile(&latch, TRUE, FALSE))) {
			a->Attempt = FALSE;
			Mirror(&latch);
		}
	}
	Disown();
}

/* ------------------------------------------------------------------ the latch for the screen */

/* Called first of all, before the driver registers. Setting "Desktop" of the service: 0 or none:
 * never, 1 as the latch says, 2 always. So a new driver file alone changes nothing on the screen: somebody has to want it. */
BOOLEAN MgpDesktopWanted(VOID)
{
	ULONG wanted = MgpSetting(L"Desktop", 0);
	LATCH latch;

	KeInitializeMutex(&LatchLock, 0);
	if (!wanted || !NT_SUCCESS(LatchFile(&latch, FALSE, TRUE)))
		return FALSE;
	if (!Ours(&latch))
		return TRUE;
	if (Blocked(&latch))				/* the GPU will be left alone, so it cannot draw either */
		return FALSE;
	if (wanted == 2 || latch.Open < (latch.Shown ? 2u : 1u))
		return TRUE;
	if (latch.Shown)				/* the next one may try again, but it has only one try */
		latch.Open = 1;
	++latch.Denied;
	LatchFile(&latch, TRUE, FALSE);
	Mirror(&latch);
	return FALSE;
}

static NTSTATUS Change(ULONG open, BOOLEAN more, BOOLEAN shown)
{
	LATCH latch;
	NTSTATUS status;

	Own();
	status = LatchFile(&latch, FALSE, TRUE);
	if (NT_SUCCESS(status)) {
		if (!Ours(&latch))
			Fresh(&latch);
		latch.Open = more ? latch.Open + open : open;
		if (shown)
			latch.Shown = 1;
		status = LatchFile(&latch, TRUE, TRUE);
		Mirror(&latch);
	}
	Disown();
	return status;
}

/* On the card when this returns. */
NTSTATUS MgpDesktopOpen(VOID)
{
	NTSTATUS status = Change(1, TRUE, FALSE);

	Session = NT_SUCCESS(status);
	return status;
}

VOID MgpDesktopOver(BOOLEAN proven)
{
	if (!Session)
		return;
	Session = FALSE;
	Change(0, FALSE, proven);
}

VOID MgpDesktopAgain(VOID)
{
	if (MgpDesktop && !Session)
		MgpDesktopOpen();
}

VOID MgpDesktopFailed(VOID)
{
	Session = FALSE;				/* an orderly end does not change it any more */
	Change(FAILED, FALSE, FALSE);
}

VOID MgpDesktopMissing(BOOLEAN missing)
{
	if (Session)
		Change(missing ? FAILED : 1, FALSE, FALSE);
}

/* ------------------------------------------------------------------ the latch for the clock */

BOOLEAN MgpClockHome = TRUE;
static BOOLEAN Raised;				/* in this session */
static enum { NOT_ASKED, MAY_RISE, SLOWED } Clock;

static VOID Count(BOOLEAN begin, BOOLEAN well)
{
	LATCH latch;

	Own();
	if (NT_SUCCESS(LatchFile(&latch, FALSE, TRUE)) && Ours(&latch)) {
		if (!begin) {
			latch.Fast = 0;
			if (well)
				latch.Swift = 1;
		} else if (latch.Fast < (latch.Swift ? 2u : 1u)) {
			++latch.Fast;
			Clock = MAY_RISE;
		} else {
			++latch.Slowed;
			Clock = SLOWED;
		}
		if (!NT_SUCCESS(LatchFile(&latch, TRUE, TRUE)) && begin)
			Clock = NOT_ASKED;		/* what is not written down is not tried */
		Mirror(&latch);
	}
	Disown();
}

/* After MgpAttempt(). Without the screen nobody tells this driver that Windows is ending, so then the clock stays as it is. */
VOID MgpClockOpen(VOID)
{
	Clock = NOT_ASKED;
	Raised = FALSE;
	if (MgpDesktop)
		Count(TRUE, FALSE);
	MgpClockHome = Clock != MAY_RISE;
}

VOID MgpClockRaised(VOID)
{
	Raised = TRUE;
}

VOID MgpClockOver(VOID)
{
	MgpClockHome = TRUE;
	if (Clock != NOT_ASKED)
		Count(FALSE, Clock == MAY_RISE && Raised);
}

VOID MgpClockAgain(VOID)
{
	if (Clock == MAY_RISE)
		Count(TRUE, FALSE);
	MgpClockHome = Clock != MAY_RISE;
}

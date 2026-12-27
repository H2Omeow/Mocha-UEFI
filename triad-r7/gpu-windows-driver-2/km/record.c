/* What happened, kept in the registry of the installed Windows: HKLM\SYSTEM\CurrentControlSet\Services\<service>\Record.
 * On the board there is no debugger; the card is read back afterwards. Status codes, counters and register words only.
 *
 * And the latch. A processor that reads a register of a GPU that does not answer may stand still for good, and Windows
 * starts this driver before anybody can log on. So before the hardware is touched, a small file on the card says that
 * this build is trying, and it says "over" when half a minute has gone by without trouble, or when the start ended with an
 * error in an orderly way. If the next start finds the try unfinished, the driver leaves the hardware alone and Windows
 * comes up without it. Another build has another number and gets its own try; without another build, deleting the file
 * gives a new one. It is a file and not the registry, because so early the registry only says that it has written:
 * ZwFlushKey returns success and does nothing until the first program of Windows, smss.exe, has started. */
#include "mgp.h"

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

/* The last stage that was reached, how it ended, and the counters up to then. */
VOID MgpRecord(ADAPTER *a, PCWSTR stage, NTSTATUS status)
{
	LONG counts[RTL_NUMBER_OF(a->Counts)];
	ULONG number = (ULONG)status, i;
	HANDLE record = Open();

	if (!record)
		return;
	Store(record, L"Stage", REG_SZ, stage, (ULONG)(wcslen(stage) + 1) * sizeof(WCHAR));
	Store(record, stage, REG_DWORD, &number, sizeof(number));
	if (a) {
		for (i = 0; i < RTL_NUMBER_OF(counts); ++i)
			counts[i] = InterlockedCompareExchange(&a->Counts[i], 0, 0);
		Store(record, L"Counts", REG_BINARY, counts, sizeof(counts));
	}
	ZwClose(record);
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

#ifndef MGP_BUILD
#error build.py gives the build its number
#endif

#define LATCH_FILE	L"\\SystemRoot\\System32\\drivers\\mochagpu.dat"
#define LATCH_MAGIC	0x4b47504dul			/* "MPGK" */

typedef struct _LATCH {			/* the first bytes of the file; ../test/record.py reads them, too */
	ULONG Magic;
	ULONG Build;
	ULONG Unfinished;		/* starts of this build that touched the hardware and did not get to say "good" */
	ULONG At;			/* GK_AT_xxx: how far the last one came */
	ULONG Proven;			/* this build has once run for half a minute */
	ULONG Refused;			/* starts at which the hardware was left alone */
} LATCH;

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

/* Before the hardware is touched for the first time. Any error: leave it alone. */
NTSTATUS MgpAttempt(ADAPTER *a)
{
	LATCH latch;
	NTSTATUS status = LatchFile(&latch, FALSE, TRUE);

	if (!NT_SUCCESS(status))
		return status;
	if (latch.Magic != LATCH_MAGIC || latch.Build != MGP_BUILD) {
		RtlZeroMemory(&latch, sizeof(latch));
		latch.Magic = LATCH_MAGIC;
		latch.Build = MGP_BUILD;
	}
	/* Windows may also have been shut down in the first half minute. For a build that has run before, one or two of these
	 * do not count. */
	if (latch.Unfinished >= (latch.Proven ? 3u : 1u)) {
		++latch.Refused;
		LatchFile(&latch, TRUE, FALSE);
		Mirror(&latch);
		return STATUS_DRIVER_BLOCKED;
	}
	++latch.Unfinished;
	latch.At = 0;
	status = LatchFile(&latch, TRUE, TRUE);
	Mirror(&latch);
	a->Attempt = NT_SUCCESS(status);
	a->Careful = !latch.Proven;
	a->AttemptSince = KeQueryInterruptTime();
	return status;
}

/* How far it came, until this build has once proven itself: written through each time, because it may be the last. */
VOID MgpAttemptAt(ADAPTER *a, ULONG at)
{
	LATCH latch;

	if (!a->Attempt || !a->Careful || !NT_SUCCESS(LatchFile(&latch, FALSE, TRUE)))
		return;
	latch.At = at;
	LatchFile(&latch, TRUE, TRUE);
	Mirror(&latch);
}

/* Not written through: this comes from the thread that everything else waits for. If Windows does not get to it, the start
 * counts as unfinished once too often. */
VOID MgpAttemptOver(ADAPTER *a, BOOLEAN proven)
{
	LATCH latch;

	if (!a->Attempt || !NT_SUCCESS(LatchFile(&latch, FALSE, FALSE)))
		return;
	latch.Unfinished = 0;
	if (proven)
		latch.Proven = 1;
	if (!NT_SUCCESS(LatchFile(&latch, TRUE, FALSE)))
		return;
	a->Attempt = FALSE;
	Mirror(&latch);
}

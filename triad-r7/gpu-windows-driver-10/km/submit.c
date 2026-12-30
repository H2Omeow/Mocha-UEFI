/* Submissions: a queue, one worker thread, and at most one DMA buffer in the hardware at a time. Fences therefore finish
 * in the order in which they were submitted, page tables change only between two buffers, and what waits can be given
 * back at any time. */
#include "screen.h"

#define PROVEN	(30 * 10000000ull)	/* half a minute without trouble: the next start may touch the hardware again */

/* ------------------------------------------------------------------ what the graphics kernel gets told */

typedef struct _REPORT {
	ADAPTER *Adapter;
	DXGKARGCB_NOTIFY_INTERRUPT_DATA Data;
} REPORT;

/* A fence counts as completed from the moment in which it is reported, so MgpQueryCurrentFence() never says more than
 * Windows has been told. */
static BOOLEAN NTAPI Tell(PVOID context)
{
	REPORT *r = context;

	if (r->Data.InterruptType == DXGK_INTERRUPT_DMA_COMPLETED)
		r->Adapter->Completed = r->Data.DmaCompleted.SubmissionFenceId;
	r->Adapter->Dxgk.DxgkCbNotifyInterrupt(r->Adapter->Dxgk.DeviceHandle, &r->Data);
	InterlockedExchange(&r->Adapter->Notify, 1);
	return TRUE;
}

/* The interface expects these reports from an interrupt routine, so they are made at its level. */
static VOID Report(ADAPTER *a, REPORT *r)
{
	BOOLEAN done = FALSE;
	NTSTATUS status;

	r->Adapter = a;
	status = a->Dxgk.DxgkCbSynchronizeExecution(a->Dxgk.DeviceHandle, Tell, r, 0, &done);
	if (!NT_SUCCESS(status) || !done) {
		a->LastStatus = status;
		return;
	}
	a->Dxgk.DxgkCbQueueDpc(a->Dxgk.DeviceHandle);
}

static VOID ReportDone(ADAPTER *a, UINT fence)
{
	REPORT r;

	RtlZeroMemory(&r, sizeof(r));
	r.Data.InterruptType = DXGK_INTERRUPT_DMA_COMPLETED;
	r.Data.DmaCompleted.SubmissionFenceId = fence;
	Report(a, &r);
}

/* The only way of saying it: DXGK_INTERRUPT_DMA_FAULTED ends in bug check 0x119, code 0xd, in 15035 (dxgmms2.sys), and so
 * does "page faulted" with both kinds of reset. After this one Windows resets the adapter and gives the device up. */
static VOID ReportFault(ADAPTER *a, WORK *w, const FAULT *f)
{
	REPORT r;

	COUNT(a, N_FAULT);
	RtlZeroMemory(&r, sizeof(r));
	r.Data.InterruptType = DXGK_INTERRUPT_DMA_PAGE_FAULTED;
	r.Data.DmaPageFaulted.FaultedFenceId = w->Fence;
	r.Data.DmaPageFaulted.FaultedPrimitiveAPISequenceNumber = DXGK_PRIMITIVE_API_SEQUENCE_NUMBER_UNKNOWN;
	r.Data.DmaPageFaulted.FaultedPipelineStage = DXGK_RENDER_PIPELINE_STAGE_UNKNOWN;
	r.Data.DmaPageFaulted.FaultedBindTableEntry = DXGK_BIND_TABLE_ENTRY_UNKNOWN;
	r.Data.DmaPageFaulted.PageFaultFlags = DXGK_PAGE_FAULT_ADAPTER_RESET_REQUIRED;
	if (f->Page) {
		r.Data.DmaPageFaulted.FaultedVirtualAddress = f->Va;
		if (f->Write)
			r.Data.DmaPageFaulted.PageFaultFlags |= DXGK_PAGE_FAULT_WRITE;
	} else {
		r.Data.DmaPageFaulted.FaultErrorCode.IsDeviceSpecificCodeReservedBit = 1;
		r.Data.DmaPageFaulted.FaultErrorCode.DeviceSpecificCode = f->Code;
	}
	if (w->Context && w->Context->Device && w->Context->Device->Process)
		r.Data.DmaPageFaulted.FaultedProcessHandle = w->Context->Device->Process->Runtime;
	Report(a, &r);
}

static VOID ReportPreempted(ADAPTER *a, UINT fence, UINT last)
{
	REPORT r;

	RtlZeroMemory(&r, sizeof(r));
	r.Data.InterruptType = DXGK_INTERRUPT_DMA_PREEMPTED;
	r.Data.DmaPreempted.PreemptionFenceId = fence;
	r.Data.DmaPreempted.LastCompletedFenceId = last;
	Report(a, &r);
}

/* Windows compares the address with the one it wanted to be shown, and takes the picture for shown when they are the same. */
VOID MgpReportFrame(ADAPTER *a, PHYSICAL_ADDRESS shown)
{
	REPORT r;

	RtlZeroMemory(&r, sizeof(r));
	r.Data.InterruptType = DXGK_INTERRUPT_CRTC_VSYNC;
	r.Data.CrtcVsync.VidPnTargetId = CHILD_ID;
	r.Data.CrtcVsync.PhysicalAddress = shown;
	r.Data.CrtcVsync.PhysicalAdapterMask = 1;
	r.Data.Flags.ValidPhysicalAdapterMask = 1;
	Report(a, &r);
}

/* ------------------------------------------------------------------ the worker */

static VOID Drop(LIST_ENTRY *list)
{
	while (!IsListEmpty(list))
		ExFreePoolWithTag(CONTAINING_RECORD(RemoveHeadList(list), WORK, Link), MGP_TAG);
}

/* Moves everything that waits to list. Called with the lock held. */
static VOID TakeQueue(ADAPTER *a, LIST_ENTRY *list)
{
	InitializeListHead(list);
	while (!IsListEmpty(&a->Queue))
		InsertTailList(list, RemoveHeadList(&a->Queue));
}

BOOLEAN MgpHurry(ADAPTER *a)
{
	return a->Aborting || a->Stopping;
}

/* A program's buffer may fail; then its device is lost. The memory manager's must not: page tables are written by the
 * processor anyway, and the processor also fills and copies when the engine cannot. */
static NTSTATUS Execute(ADAPTER *a, WORK *w, FAULT *f)
{
	NTSTATUS status = STATUS_SUCCESS;
	ULONG i;

	RtlZeroMemory(f, sizeof(*f));
	if (!w->Paging) {
		if (a->Dead)
			return STATUS_SUCCESS;		/* its device is lost already */
		if (!w->Context || !w->Context->Root)
			return STATUS_INVALID_DEVICE_STATE;
		if (!w->Present)
			return a->Engine->Run(a, w->Context, w->Va, w->Bytes, f);
		status = a->Engine->Present(a, w->Context, w->Present, f);
		if (NT_SUCCESS(status) && w->Present->Target)
			MgpScreenDirty(a, w->Present->Target);
		return status;
	}
	for (i = 0; i < w->Entries && NT_SUCCESS(status); ++i)
		status = MgpPagingEntry(a, &w->Entry[i], w->Entry[i].System ? (MGP_CONTEXT *)w->Entry[i].System : w->Context);
	return status;
}

static VOID NTAPI Work(PVOID context)
{
	ADAPTER *a = context;
	LARGE_INTEGER second;
	LIST_ENTRY dropped;
	NTSTATUS status;
	FAULT fault;
	UINT fence, last;
	BOOLEAN given_up;
	WORK *w;
	KIRQL irql;

	second.QuadPart = -10000000;
	KeSetPriorityThread(KeGetCurrentThread(), LOW_REALTIME_PRIORITY);
	for (;;) {
		status = KeWaitForSingleObject(&a->Wake, Executive, KernelMode, FALSE, a->Attempt || a->Restless ? &second : NULL);
		if (status == STATUS_TIMEOUT && a->Restless)
			a->Engine->Idle(a);
		if (a->Attempt && !a->Halted && KeQueryInterruptTime() - a->AttemptSince > PROVEN)
			MgpAttemptOver(a, TRUE);
		for (;;) {
			MgpScreenServe(a);			/* the desktop goes before what waits */
			KeAcquireSpinLock(&a->Lock, &irql);
			if (a->Stopping) {
				KeReleaseSpinLock(&a->Lock, irql);
				KeSetEvent(&a->Idle, IO_NO_INCREMENT, FALSE);
				PsTerminateSystemThread(STATUS_SUCCESS);
			}
			if (a->PreemptPending && !a->Aborting && !a->Halted) {
				a->PreemptPending = FALSE;
				fence = a->PreemptFence;
				last = a->Completed;
				TakeQueue(a, &dropped);
				KeReleaseSpinLock(&a->Lock, irql);
				Drop(&dropped);
				COUNT(a, N_PREEMPT);
				ReportPreempted(a, fence, last);
				continue;
			}
			if (a->Aborting || a->Halted || IsListEmpty(&a->Queue)) {
				a->Active = NULL;
				KeReleaseSpinLock(&a->Lock, irql);
				KeSetEvent(&a->Idle, IO_NO_INCREMENT, FALSE);
				break;
			}
			KeClearEvent(&a->Idle);
			w = CONTAINING_RECORD(RemoveHeadList(&a->Queue), WORK, Link);
			a->Active = w;
			KeReleaseSpinLock(&a->Lock, irql);

			status = Execute(a, w, &fault);

			KeAcquireSpinLock(&a->Lock, &irql);
			a->Active = NULL;
			given_up = MgpHurry(a);			/* a reset is waiting: nothing is reported */
			if (!given_up && !NT_SUCCESS(status))
				a->Halted = TRUE;
			KeReleaseSpinLock(&a->Lock, irql);
			if (!given_up && NT_SUCCESS(status)) {
				COUNT(a, N_COMPLETE);
				ReportDone(a, w->Fence);
			} else if (!given_up) {
				MgpRecord(a, w->Paging ? L"paging fault" : L"fault", status);
				ReportFault(a, w, &fault);
			}
			ExFreePoolWithTag(w, MGP_TAG);
		}
	}
}

NTSTATUS MgpSubmitStart(ADAPTER *a)
{
	OBJECT_ATTRIBUTES oa;
	HANDLE thread;
	NTSTATUS status;

	KeInitializeEvent(&a->Wake, SynchronizationEvent, FALSE);
	KeInitializeEvent(&a->Idle, NotificationEvent, TRUE);
	InitializeListHead(&a->Queue);
	a->Stopping = a->Aborting = a->Halted = a->PreemptPending = FALSE;
	InitializeObjectAttributes(&oa, NULL, OBJ_KERNEL_HANDLE, NULL, NULL);
	status = PsCreateSystemThread(&thread, THREAD_ALL_ACCESS, &oa, NULL, NULL, Work, a);
	if (!NT_SUCCESS(status))
		return status;
	status = ObReferenceObjectByHandle(thread, THREAD_ALL_ACCESS, *PsThreadType, KernelMode, (PVOID *)&a->Worker, NULL);
	ZwClose(thread);
	return status;
}

VOID MgpSubmitStop(ADAPTER *a)
{
	KIRQL irql;
	LIST_ENTRY dropped;

	if (!a->Worker)
		return;
	KeAcquireSpinLock(&a->Lock, &irql);
	a->Stopping = TRUE;
	TakeQueue(a, &dropped);
	KeReleaseSpinLock(&a->Lock, irql);
	KeSetEvent(&a->Wake, IO_NO_INCREMENT, FALSE);
	KeWaitForSingleObject(a->Worker, Executive, KernelMode, FALSE, NULL);
	ObDereferenceObject(a->Worker);
	a->Worker = NULL;
	Drop(&dropped);
}

/* ------------------------------------------------------------------ the entry points */

/* Did MgpPresent() make this buffer? The words in it mean nothing then. The graphics kernel says so by a flag; the address
 * tells it, too, should the flag be missing. A program that imitates this gets a copy within its own memory. */
static const PRESENT_JOB *Picture(const DXGKARG_SUBMITCOMMANDVIRTUAL *p, BOOLEAN flagged)
{
	const PRESENT_JOB *j = p->pDmaBufferPrivateData;

	if (!j || p->DmaBufferPrivateDataSize < PRESENT_BYTES(1) || j->Magic != PRESENT_MAGIC || !j->Count ||
	    j->Count > (p->DmaBufferPrivateDataSize - PRESENT_BYTES(0)) / sizeof(j->Part[0]) ||
	    (!flagged && j->Buffer != p->DmaBufferVirtualAddress))
		return NULL;
	return j;
}

NTSTATUS APIENTRY MgpSubmitCommandVirtual(IN_CONST_HANDLE hAdapter, IN_CONST_PDXGKARG_SUBMITCOMMANDVIRTUAL p)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	const PRESENT_JOB *picture = NULL;
	BOOLEAN flagged = p->Flags.Present || p->Flags.RedirectedPresent;
	ULONG entries = 0;
	SIZE_T bytes;
	WORK *w;
	KIRQL irql;

	if (p->NodeOrdinal || p->EngineOrdinal)
		return STATUS_INVALID_PARAMETER;
	if (p->Flags.Paging) {
		entries = p->DmaBufferPrivateDataSize / sizeof(PAGING_ENTRY);
		if (!entries || !p->pDmaBufferPrivateData || entries > DMA_PRIVATE / sizeof(PAGING_ENTRY))
			return STATUS_INVALID_PARAMETER;
		COUNT(a, N_PAGING_SUBMIT);
	} else {
		if (!p->hContext || !p->DmaBufferVirtualAddress || (p->DmaBufferSize & 3) ||
		    p->DmaBufferVirtualAddress >= VA_LIMIT || p->DmaBufferSize > VA_LIMIT - p->DmaBufferVirtualAddress)
			return STATUS_INVALID_PARAMETER;
		picture = Picture(p, flagged);
		COUNT(a, N_SUBMIT);
	}
	bytes = FIELD_OFFSET(WORK, Entry) + (picture ? PRESENT_BYTES(picture->Count) : entries * sizeof(PAGING_ENTRY));
	w = ExAllocatePoolWithTag(NonPagedPoolNx, bytes, MGP_TAG);
	if (!w)
		return STATUS_INVALID_PARAMETER;	/* this call may not say more */
	RtlZeroMemory(w, FIELD_OFFSET(WORK, Entry));
	w->Context = (MGP_CONTEXT *)p->hContext;
	w->Fence = p->SubmissionFenceId;
	w->Paging = p->Flags.Paging;
	w->Va = p->DmaBufferVirtualAddress;
	w->Bytes = flagged ? 0 : p->DmaBufferSize;	/* of a present nothing is read but the job; without one it is empty */
	w->Entries = entries;
	if (entries)
		RtlCopyMemory(w->Entry, p->pDmaBufferPrivateData, entries * sizeof(PAGING_ENTRY));
	if (picture) {
		w->Present = (PRESENT_JOB *)w->Entry;
		RtlCopyMemory(w->Present, picture, PRESENT_BYTES(picture->Count));
	}
	KeAcquireSpinLock(&a->Lock, &irql);
	InsertTailList(&a->Queue, &w->Link);
	a->Submitted = w->Fence;
	KeReleaseSpinLock(&a->Lock, irql);
	KeSetEvent(&a->Wake, IO_NO_INCREMENT, FALSE);
	return STATUS_SUCCESS;
}

/* Only for contexts without GPU addresses, of which this driver has none. */
NTSTATUS APIENTRY MgpSubmitCommand(IN_CONST_HANDLE hAdapter, IN_CONST_PDXGKARG_SUBMITCOMMAND p)
{
	UNREFERENCED_PARAMETER(hAdapter);
	UNREFERENCED_PARAMETER(p);
	return STATUS_INVALID_PARAMETER;
}

NTSTATUS APIENTRY MgpPreemptCommand(IN_CONST_HANDLE hAdapter, IN_CONST_PDXGKARG_PREEMPTCOMMAND p)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	KIRQL irql;

	KeAcquireSpinLock(&a->Lock, &irql);
	a->PreemptFence = p->PreemptionFenceId;
	a->PreemptPending = TRUE;
	KeReleaseSpinLock(&a->Lock, irql);
	KeSetEvent(&a->Wake, IO_NO_INCREMENT, FALSE);
	return STATUS_SUCCESS;
}

NTSTATUS APIENTRY MgpCancelCommand(IN_CONST_HANDLE hAdapter, IN_CONST_PDXGKARG_CANCELCOMMAND p)
{
	UNREFERENCED_PARAMETER(hAdapter);
	UNREFERENCED_PARAMETER(p);
	return STATUS_SUCCESS;			/* a buffer that is not submitted keeps nothing of ours */
}

NTSTATUS APIENTRY MgpQueryCurrentFence(IN_CONST_HANDLE hAdapter, INOUT_PDXGKARG_QUERYCURRENTFENCE p)
{
	p->CurrentFence = ((ADAPTER *)hAdapter)->Completed;
	return STATUS_SUCCESS;
}

/* ------------------------------------------------------------------ after a hang */

/* Stops the worker at the next possible point, renews the engine and lets the worker go on. This must not fail, or
 * Windows ends in a bug check: an engine that does not come back is left without power, and programs get no contexts. */
NTSTATUS APIENTRY MgpResetFromTimeout(IN_CONST_HANDLE hAdapter)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	LIST_ENTRY dropped;
	NTSTATUS status;
	KIRQL irql;

	COUNT(a, N_RESET);
	KeAcquireSpinLock(&a->Lock, &irql);
	a->Aborting = TRUE;
	TakeQueue(a, &dropped);
	KeReleaseSpinLock(&a->Lock, irql);
	KeSetEvent(&a->Wake, IO_NO_INCREMENT, FALSE);
	KeWaitForSingleObject(&a->Idle, Executive, KernelMode, FALSE, NULL);
	status = a->Engine->Power(a, TRUE);
	MgpRecord(a, L"reset", status);
	MgpNote(H_RESET, (ULONG)status, 0);
	KeAcquireSpinLock(&a->Lock, &irql);
	a->Completed = a->Submitted;		/* Microsoft, "TDR changes in Windows 8": for a reset of the whole adapter */
	a->PreemptPending = FALSE;
	a->Halted = FALSE;
	a->Dead = !NT_SUCCESS(status);
	a->Aborting = FALSE;
	KeReleaseSpinLock(&a->Lock, irql);
	Drop(&dropped);
	if (a->Screen && a->Dead)
		MgpDesktopFailed();
	MgpScreenDirty(a, NULL);
	return STATUS_SUCCESS;
}

/* The engine comes back as new, so the state that other programs had set in it is gone, too. Refused, Windows resets the
 * whole adapter instead, and every program learns of it. */
NTSTATUS APIENTRY MgpResetEngine(IN_CONST_HANDLE hAdapter, INOUT_PDXGKARG_RESETENGINE p)
{
	UNREFERENCED_PARAMETER(p);
	COUNT((ADAPTER *)hAdapter, N_RESET_ENGINE);
	return STATUS_NOT_SUPPORTED;
}

NTSTATUS APIENTRY MgpRestartFromTimeout(IN_CONST_HANDLE hAdapter)
{
	UNREFERENCED_PARAMETER(hAdapter);
	return STATUS_SUCCESS;
}

NTSTATUS APIENTRY MgpQueryEngineStatus(IN_CONST_HANDLE hAdapter, INOUT_PDXGKARG_QUERYENGINESTATUS p)
{
	ADAPTER *a = (ADAPTER *)hAdapter;

	p->EngineStatus.Value = 0;
	p->EngineStatus.Responsive = !a->Halted;
	return STATUS_SUCCESS;
}

NTSTATUS APIENTRY MgpQueryDependentEngineGroup(IN_CONST_HANDLE hAdapter, INOUT_DXGKARG_QUERYDEPENDENTENGINEGROUP p)
{
	UNREFERENCED_PARAMETER(hAdapter);
	p->DependentNodeOrdinalMask = 1ull << p->NodeOrdinal;
	return STATUS_SUCCESS;
}

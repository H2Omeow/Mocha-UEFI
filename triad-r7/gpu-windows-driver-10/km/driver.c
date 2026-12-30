/* Start, stop, resources, interrupts, and the table of entry points that dxgkrnl gets. */
#include "screen.h"

UNICODE_STRING MgpRegistryPath;
BOOLEAN MgpDesktop;

/* ------------------------------------------------------------------ registration, as displib.lib does it */

typedef NTSTATUS (NTAPI *DXGK_INITIALIZE)(PDRIVER_OBJECT, PUNICODE_STRING, DRIVER_INITIALIZATION_DATA *);
typedef NTSTATUS (NTAPI *DXGK_UNINITIALIZE)(PDRIVER_OBJECT);

#define IOCTL_DXGK_INITIALIZE    0x230047
#define IOCTL_DXGK_INITIALIZE_1  0x23003f	/* older dxgkrnl */
#define IOCTL_DXGK_UNINITIALIZE  0x23004b

/* Asks dxgkrnl for one of its functions. It may not be loaded yet, so its service is started first. */
static NTSTATUS AskPort(ULONG code, PVOID *function)
{
	UNICODE_STRING name;
	PFILE_OBJECT file = NULL;
	PDEVICE_OBJECT device = NULL;
	IO_STATUS_BLOCK iosb;
	KEVENT done;
	PIRP irp;
	LARGE_INTEGER pause;
	NTSTATUS status;
	int tries;

	RtlInitUnicodeString(&name, L"\\Registry\\Machine\\System\\CurrentControlSet\\Services\\DXGKrnl");
	status = ZwLoadDriver(&name);
	if (!NT_SUCCESS(status) && status != STATUS_IMAGE_ALREADY_LOADED)
		return status;
	RtlInitUnicodeString(&name, L"\\Device\\DxgKrnl");
	pause.QuadPart = -50000;			/* 5 ms */
	for (tries = 0; tries < 10; ++tries) {
		status = IoGetDeviceObjectPointer(&name, FILE_READ_DATA | FILE_WRITE_DATA, &file, &device);
		if (NT_SUCCESS(status))
			break;
		KeDelayExecutionThread(KernelMode, FALSE, &pause);
	}
	if (!NT_SUCCESS(status))
		return status;
	KeInitializeEvent(&done, NotificationEvent, FALSE);
	irp = IoBuildDeviceIoControlRequest(code, device, NULL, 0, function, sizeof(*function), TRUE, &done, &iosb);
	if (!irp) {
		ObDereferenceObject(file);
		return STATUS_INSUFFICIENT_RESOURCES;
	}
	status = IofCallDriver(device, irp);
	if (status == STATUS_PENDING) {
		KeWaitForSingleObject(&done, Executive, KernelMode, FALSE, NULL);
		status = iosb.Status;
	}
	ObDereferenceObject(file);
	return status;
}

/* ------------------------------------------------------------------ registers */

/* Maps a register block if nobody has yet. */
NTSTATUS MgpMap(ADAPTER *a, ULONG which, UINT64 pa, SIZE_T bytes)
{
	PHYSICAL_ADDRESS address;

	if (a->Map[which].Va)
		return STATUS_SUCCESS;
	address.QuadPart = (LONGLONG)pa;
	a->Map[which].Va = MmMapIoSpace(address, bytes, MmNonCached);
	if (!a->Map[which].Va)
		return STATUS_INSUFFICIENT_RESOURCES;
	a->Map[which].Pa = pa;
	a->Map[which].Bytes = bytes;
	return STATUS_SUCCESS;
}

/* What an interrupt routine or a clock reader may look at has been taken away before; this waits for those who saw it. */
VOID MgpSettle(ADAPTER *a)
{
	_DataSynchronizationBarrier();
	while (a->Inside)
		YieldProcessor();
}

static VOID UnmapAll(ADAPTER *a)
{
	ULONG i;

	for (i = 0; i < MAPS; ++i)
		if (a->Map[i].Va)
			MmUnmapIoSpace((PVOID)a->Map[i].Va, a->Map[i].Bytes);
	RtlZeroMemory(a->Map, sizeof(a->Map));
}

/* The two 16 MiB blocks of the GK20A and its interrupts, from the firmware (ACPI\MOCH0016). */
static VOID ReadResources(ADAPTER *a)
{
	DXGK_DEVICE_INFO info;
	CM_FULL_RESOURCE_DESCRIPTOR *full;
	CM_PARTIAL_RESOURCE_DESCRIPTOR *p;
	ULONG i, blocks = 0;

	RtlZeroMemory(&info, sizeof(info));
	if (!NT_SUCCESS(a->Dxgk.DxgkCbGetDeviceInformation(a->Dxgk.DeviceHandle, &info)) || !info.TranslatedResourceList ||
	    !info.TranslatedResourceList->Count)
		return;
	full = &info.TranslatedResourceList->List[0];
	for (i = 0; i < full->PartialResourceList.Count; ++i) {
		p = &full->PartialResourceList.PartialDescriptors[i];
		if (p->Type == CmResourceTypeMemory && blocks < 2) {
			if (!blocks++) {
				a->Bar0 = p->u.Memory.Start;
				a->Bar0Bytes = p->u.Memory.Length;
			} else {
				a->Bar1 = p->u.Memory.Start;
				a->Bar1Bytes = p->u.Memory.Length;
			}
		} else if (p->Type == CmResourceTypeInterrupt) {
			if (a->Interrupts < RTL_NUMBER_OF(a->Vector))
				a->Vector[a->Interrupts] = p->u.Interrupt.Vector;
			++a->Interrupts;
		}
	}
}

/* ------------------------------------------------------------------ the device */

static NTSTATUS APIENTRY AddDevice(IN_CONST_PDEVICE_OBJECT pdo, OUT_PPVOID context)
{
	ADAPTER *a = ExAllocatePoolWithTag(NonPagedPoolNx, sizeof(*a), MGP_TAG);

	if (!a)
		return STATUS_NO_MEMORY;
	RtlZeroMemory(a, sizeof(*a));
	a->Pdo = (PDEVICE_OBJECT)pdo;
	KeInitializeSpinLock(&a->Lock);
	InitializeListHead(&a->Processes);
	InitializeListHead(&a->Contexts);
	InitializeListHead(&a->Queue);
	KeInitializeEvent(&a->Signal, SynchronizationEvent, FALSE);
	a->Info.magic = MOCHA_GPU_MAGIC;
	a->Info.abi = MOCHA_GPU_ABI;
	a->Info.bytes = sizeof(a->Info);
	*context = a;
	MgpRecord(a, L"add", STATUS_SUCCESS);
	return STATUS_SUCCESS;
}

static NTSTATUS APIENTRY StartDevice(IN_CONST_PVOID context, IN_PDXGK_START_INFO start, IN_PDXGKRNL_INTERFACE dxgk,
				     OUT_PULONG sources, OUT_PULONG children)
{
	ADAPTER *a = (ADAPTER *)context;
	NTSTATUS status;

	*sources = 0;				/* no display outputs: the screen stays with the other driver */
	*children = 0;
	RtlCopyMemory(&a->Start, start, sizeof(a->Start));
	RtlCopyMemory(&a->Dxgk, dxgk, min(dxgk->Size, sizeof(a->Dxgk)));
	a->HaveDxgk = TRUE;
	MgpRecord(a, L"start", STATUS_SUCCESS);
	a->Bar0Bytes = a->Bar1Bytes = 0;
	a->Interrupts = 0;
	ReadResources(a);
	a->Off = a->Dead = FALSE;
	a->Engine = MgpChooseEngine(a);
	if (!a->Engine) {
		status = STATUS_DEVICE_CONFIGURATION_ERROR;
		MgpRecord(a, L"resources", status);
		return status;
	}
	status = MgpMemoryStart(a);
	MgpRecord(a, L"memory", status);
	if (!NT_SUCCESS(status))
		goto none;
	status = a->Engine->Start(a);
	MgpRecord(a, L"engine", status);
	if (!NT_SUCCESS(status))
		goto memory;
	status = MgpSubmitStart(a);
	if (!NT_SUCCESS(status))
		goto engine;
	if (MgpDesktop) {			/* an error, and the other driver takes the screen in this same start of Windows */
		status = MgpScreenStart(a);
		if (!NT_SUCCESS(status)) {
			MgpDesktopFailed();
			goto submit;
		}
		*sources = 1;
		*children = 1;
	}
	a->Started = TRUE;
	MgpRecord(a, L"started", STATUS_SUCCESS);
	return STATUS_SUCCESS;
submit:
	MgpSubmitStop(a);
engine:
	a->Engine->Stop(a);
memory:
	MgpAttemptOver(a, FALSE);		/* a start that fails in an orderly way may be tried again */
	MgpMemoryStop(a);
	UnmapAll(a);
none:
	a->Engine = NULL;
	return status;
}

static NTSTATUS APIENTRY StopDevice(IN_CONST_PVOID context)
{
	ADAPTER *a = (ADAPTER *)context;

	if (!a->Started)
		return STATUS_SUCCESS;
	a->Started = FALSE;
	MgpScreenStop(a);
	MgpSubmitStop(a);
	a->Engine->Stop(a);
	MgpScreenFree(a);
	MgpAttemptOver(a, FALSE);
	MgpRecord(a, L"stopped", STATUS_SUCCESS);
	a->Engine = NULL;
	MgpSettle(a);
	MgpMemoryStop(a);
	UnmapAll(a);
	return STATUS_SUCCESS;
}

/* The driver for the resolutions gets the screen back, and finds what the firmware had left: MgpScreenStop() has seen to that. */
static NTSTATUS APIENTRY StopAndRelease(PVOID context, D3DDDI_VIDEO_PRESENT_TARGET_ID target, PDXGK_DISPLAY_INFORMATION info)
{
	MgpScreenDescribe(info, target);
	return StopDevice(context);
}

static NTSTATUS APIENTRY RemoveDevice(IN_CONST_PVOID context)
{
	MgpRecord((ADAPTER *)context, L"removed", STATUS_SUCCESS);
	ExFreePoolWithTag((PVOID)context, MGP_TAG);
	return STATUS_SUCCESS;
}

static NTSTATUS APIENTRY DispatchIoRequest(IN_CONST_PVOID context, IN_ULONG source, IN_PVIDEO_REQUEST_PACKET packet)
{
	UNREFERENCED_PARAMETER(context);
	UNREFERENCED_PARAMETER(source);
	UNREFERENCED_PARAMETER(packet);
	return STATUS_NOT_SUPPORTED;
}

/* The panel is built in and always there; only MgpScreenLook says for a moment that it is not. dxgkrnl leaves one empty entry at the end. */
static NTSTATUS APIENTRY QueryChildRelations(IN_CONST_PVOID context, INOUT_PDXGK_CHILD_DESCRIPTOR children, IN_ULONG bytes)
{
	if (children && bytes)
		RtlZeroMemory(children, bytes);
	if (!((const ADAPTER *)context)->Screen)
		return STATUS_SUCCESS;
	if (!children || bytes < 2 * sizeof(*children))
		return STATUS_INVALID_PARAMETER;
	children->ChildDeviceType = TypeVideoOutput;
	children->ChildCapabilities.HpdAwareness = HpdAwarenessInterruptible;
	children->ChildCapabilities.Type.VideoOutput.InterfaceTechnology = D3DKMDT_VOT_OTHER;
	children->ChildCapabilities.Type.VideoOutput.MonitorOrientationAwareness = D3DKMDT_MOA_NONE;
	children->ChildUid = CHILD_ID;
	return STATUS_SUCCESS;
}

static NTSTATUS APIENTRY QueryChildStatus(IN_CONST_PVOID context, INOUT_PDXGK_CHILD_STATUS child, IN_BOOLEAN nonDestructive)
{
	UNREFERENCED_PARAMETER(nonDestructive);
	if (!((const ADAPTER *)context)->Screen || child->ChildUid != CHILD_ID)
		return STATUS_NOT_SUPPORTED;
	switch (child->Type) {
	case StatusConnection:
		child->HotPlug.Connected = !((const ADAPTER *)context)->Screen->Away;
		MgpNote(H_CHILD, StatusConnection, child->HotPlug.Connected);
		return STATUS_SUCCESS;
	case StatusRotation:				/* a sensor would say it, not the panel */
		return STATUS_INVALID_PARAMETER;
	default:
		return STATUS_NOT_SUPPORTED;
	}
}

static NTSTATUS APIENTRY QueryDeviceDescriptor(IN_CONST_PVOID context, IN_ULONG child, INOUT_PDXGK_DEVICE_DESCRIPTOR d)
{
	/* a panel without data is what the driver for the resolutions has; the settings for it are then the same */
	return MgpDesktop && MgpSetting(L"Edid", 1) ? MgpQueryDescriptor(context, child, d) :
						      STATUS_GRAPHICS_CHILD_DESCRIPTOR_NOT_SUPPORTED;
}

static BOOLEAN APIENTRY InterruptRoutine(IN_CONST_PVOID context, IN_ULONG message)
{
	ADAPTER *a = (ADAPTER *)context;
	const ENGINE *engine;
	BOOLEAN ours;

	UNREFERENCED_PARAMETER(message);
	InterlockedIncrement(&a->Inside);
	engine = a->Engine;
	ours = engine && engine->Interrupt(a);
	InterlockedDecrement(&a->Inside);
	if (!ours)
		return FALSE;
	COUNT(a, N_INTERRUPT);
	a->Dxgk.DxgkCbQueueDpc(a->Dxgk.DeviceHandle);
	return TRUE;
}

static VOID APIENTRY DpcRoutine(IN_CONST_PVOID context)
{
	ADAPTER *a = (ADAPTER *)context;

	KeSetEvent(&a->Signal, IO_NO_INCREMENT, FALSE);
	if (InterlockedExchange(&a->Notify, 0))		/* set by submit.c: there is something for the scheduler */
		a->Dxgk.DxgkCbNotifyDpc(a->Dxgk.DeviceHandle);
}

/* This tablet has no sleep. The way down comes when Windows ends, and the next system must find the GPU as the boot loader
 * leaves it: without power. Nothing is written to the registry here, because it may be closed already. */
static NTSTATUS APIENTRY SetPowerState(IN_CONST_PVOID context, IN_ULONG uid, IN_DEVICE_POWER_STATE state, IN_POWER_ACTION action)
{
	ADAPTER *a = (ADAPTER *)context;

	MgpNote(H_POWER, uid << 16 | state, action);
	if (uid != DISPLAY_ADAPTER_HW_ID || !a->Started)
		return STATUS_SUCCESS;
	if (state != PowerDeviceD0 && !a->Off) {
		COUNT(a, N_POWER);
		a->Off = TRUE;
		MgpScreenPower(a, FALSE);		/* black; the GPU has finished with it when this returns */
		a->Engine->Power(a, FALSE);
	} else if (state == PowerDeviceD0 && a->Off) {
		a->Off = FALSE;
		a->Dead = !NT_SUCCESS(a->Engine->Power(a, TRUE));
		if (a->Screen && a->Dead)
			MgpDesktopFailed();
		MgpScreenPower(a, TRUE);
	}
	return STATUS_SUCCESS;			/* it must not fail */
}

static NTSTATUS APIENTRY NotifyAcpiEvent(IN_CONST_PVOID context, IN_DXGK_EVENT_TYPE type, IN_ULONG event, IN_PVOID argument,
					 OUT_PULONG flags)
{
	UNREFERENCED_PARAMETER(context);
	UNREFERENCED_PARAMETER(type);
	UNREFERENCED_PARAMETER(event);
	UNREFERENCED_PARAMETER(argument);
	*flags = 0;
	return STATUS_SUCCESS;
}

static VOID APIENTRY ResetDevice(IN_CONST_PVOID context)
{
	MgpScreenReset((ADAPTER *)context);	/* only at a crash: the GPU may be left as it is */
}

static VOID APIENTRY Unload(VOID)
{
	if (MgpRegistryPath.Buffer)
		ExFreePoolWithTag(MgpRegistryPath.Buffer, MGP_TAG);
	MgpRegistryPath.Buffer = NULL;
}

static NTSTATUS APIENTRY QueryInterface(IN_CONST_PVOID context, IN_PQUERY_INTERFACE q)
{
	UNREFERENCED_PARAMETER(context);
	UNREFERENCED_PARAMETER(q);
	return STATUS_NOT_SUPPORTED;
}

static VOID APIENTRY ControlEtwLogging(IN_BOOLEAN enable, IN_ULONG flags, IN_UCHAR level)
{
	UNREFERENCED_PARAMETER(enable);
	UNREFERENCED_PARAMETER(flags);
	UNREFERENCED_PARAMETER(level);
}

static NTSTATUS APIENTRY Patch(IN_CONST_HANDLE a, IN_CONST_PDXGKARG_PATCH p)
{
	UNREFERENCED_PARAMETER(a);
	UNREFERENCED_PARAMETER(p);
	return STATUS_SUCCESS;			/* nothing in our buffers needs addresses put in */
}

static NTSTATUS APIENTRY Render(IN_CONST_HANDLE context, INOUT_PDXGKARG_RENDER p)
{
	UNREFERENCED_PARAMETER(context);
	UNREFERENCED_PARAMETER(p);
	return STATUS_NOT_SUPPORTED;
}

/* A program asks how the engine is, or how fast it is. Numbers only. What can be changed this way is the speed, for a moment and only within
 * what the driver allows itself. */
static NTSTATUS APIENTRY Escape(IN_CONST_HANDLE hAdapter, IN_CONST_PDXGKARG_ESCAPE p)
{
	ADAPTER *a = (ADAPTER *)hAdapter;
	MOCHA_GPU_STATE *s = p->pPrivateDriverData;
	MOCHA_GPU_CLOCK *c = p->pPrivateDriverData;

	if (c && p->PrivateDriverDataSize >= sizeof(*c) && c->magic == MOCHA_GPU_CLOCK_MAGIC && c->abi == MOCHA_GPU_ABI && c->bytes == sizeof(*c)) {
		a->Engine->Speed(a, c);
		return STATUS_SUCCESS;
	}
	if (!s || p->PrivateDriverDataSize < sizeof(*s) || s->magic != MOCHA_GPU_STATE_MAGIC || s->abi != MOCHA_GPU_ABI ||
	    s->bytes != sizeof(*s))
		return STATUS_INVALID_PARAMETER;
	RtlZeroMemory(s, sizeof(*s));
	s->magic = MOCHA_GPU_STATE_MAGIC;
	s->abi = MOCHA_GPU_ABI;
	s->bytes = sizeof(*s);
	s->interrupts = (unsigned)a->Counts[N_INTERRUPT];
	a->Engine->State(a, s);
	return STATUS_SUCCESS;
}

static NTSTATUS APIENTRY CollectDbgInfo(IN_CONST_HANDLE a, IN_CONST_PDXGKARG_COLLECTDBGINFO p)
{
	UNREFERENCED_PARAMETER(a);
	if (p->pBuffer && p->BufferSize)
		RtlZeroMemory(p->pBuffer, p->BufferSize);
	return STATUS_SUCCESS;
}

static NTSTATUS APIENTRY ControlInterrupt(IN_CONST_HANDLE a, IN_CONST_DXGK_INTERRUPT_TYPE type, IN_BOOLEAN enable)
{
	switch (type) {
	case DXGK_INTERRUPT_DMA_COMPLETED:
	case DXGK_INTERRUPT_DMA_PREEMPTED:
	case DXGK_INTERRUPT_DMA_FAULTED:
	case DXGK_INTERRUPT_DMA_PAGE_FAULTED:
		return STATUS_SUCCESS;		/* always on */
	case DXGK_INTERRUPT_CRTC_VSYNC:
		if (!((ADAPTER *)a)->Screen)
			return STATUS_NOT_IMPLEMENTED;
		MgpScreenVsync((ADAPTER *)a, enable);
		return STATUS_SUCCESS;
	default:
		return STATUS_NOT_IMPLEMENTED;
	}
}

static VOID APIENTRY SetStablePowerState(IN_CONST_HANDLE a, IN_CONST_PDXGKARG_SETSTABLEPOWERSTATE p)
{
	UNREFERENCED_PARAMETER(a);
	UNREFERENCED_PARAMETER(p);
}

/* Formats with a palette are not offered. */
static NTSTATUS APIENTRY SetPalette(IN_CONST_HANDLE a, IN_CONST_PDXGKARG_SETPALETTE p)
{
	UNREFERENCED_PARAMETER(a);
	UNREFERENCED_PARAMETER(p);
	return STATUS_NOT_SUPPORTED;
}

/* Windows draws the pointer into the picture. */
static NTSTATUS APIENTRY SetPointerPosition(IN_CONST_HANDLE a, IN_CONST_PDXGKARG_SETPOINTERPOSITION p)
{
	UNREFERENCED_PARAMETER(a);
	return p->Flags.Visible ? STATUS_UNSUCCESSFUL : STATUS_SUCCESS;
}

static NTSTATUS APIENTRY SetPointerShape(IN_CONST_HANDLE a, IN_CONST_PDXGKARG_SETPOINTERSHAPE p)
{
	UNREFERENCED_PARAMETER(a);
	UNREFERENCED_PARAMETER(p);
	return STATUS_NOT_IMPLEMENTED;
}

static NTSTATUS APIENTRY RecommendTopology(IN_CONST_HANDLE a, IN_CONST_PDXGKARG_RECOMMENDVIDPNTOPOLOGY_CONST p)
{
	UNREFERENCED_PARAMETER(a);
	UNREFERENCED_PARAMETER(p);
	return STATUS_GRAPHICS_NO_RECOMMENDED_VIDPN_TOPOLOGY;
}

/* The adapter that Windows starts with, and that gets the screen, is the first one on the ACPI bus that is not listed as "no
 * start-up screen" by this value of the graphics kernel, which is really spelled so. dxgkrnl reads it when the device is added,
 * after DriverEntry. */
static NTSTATUS TellScreen(BOOLEAN ours)
{
	OBJECT_ATTRIBUTES oa;
	UNICODE_STRING name;
	ULONG value = !ours;
	HANDLE key;
	NTSTATUS status;

	RtlInitUnicodeString(&name, L"\\Registry\\Machine\\System\\CurrentControlSet\\Control\\GraphicsDrivers");
	InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	status = ZwOpenKey(&key, KEY_SET_VALUE, &oa);
	if (!NT_SUCCESS(status))
		return status;
	RtlInitUnicodeString(&name, L"DisableAutoAcpiPostDeivce");
	status = ZwSetValueKey(key, &name, 0, REG_DWORD, &value, sizeof(value));
	ZwClose(key);
	return status;
}

/* For every adapter with a screen dxgkrnl makes Control\Video\{number of the adapter}, but not the key above it. That one comes from
 * Windows' installer, with the first graphics card that it installs. On a Windows into whose registry this driver was entered by hand
 * there has never been one, and so version 4 got the screen and was stopped at once: STATUS_OBJECT_NAME_NOT_FOUND. The empty
 * key harms nobody, so it stays. */
static NTSTATUS MakeVideoKey(VOID)
{
	OBJECT_ATTRIBUTES oa;
	UNICODE_STRING name;
	HANDLE key;
	NTSTATUS status;

	RtlInitUnicodeString(&name, L"\\Registry\\Machine\\System\\CurrentControlSet\\Control\\Video");
	InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	status = ZwCreateKey(&key, KEY_CREATE_SUB_KEY, &oa, 0, NULL, REG_OPTION_NON_VOLATILE, NULL);
	if (NT_SUCCESS(status))
		ZwClose(key);
	return status;
}

/* Only with the screen: dxgkrnl refuses a driver that has some of these and not all, and one that has them and no screen. */
static VOID AddDisplay(DRIVER_INITIALIZATION_DATA *d)
{
	d->DxgkDdiSetPalette = SetPalette;
	d->DxgkDdiSetPointerPosition = SetPointerPosition;
	d->DxgkDdiSetPointerShape = SetPointerShape;
	d->DxgkDdiIsSupportedVidPn = MgpIsSupportedVidPn;
	d->DxgkDdiRecommendFunctionalVidPn = MgpRecommendFunctionalVidPn;
	d->DxgkDdiEnumVidPnCofuncModality = MgpEnumCofuncModality;
	d->DxgkDdiSetVidPnSourceAddress = MgpSourceAddress;
	d->DxgkDdiSetVidPnSourceVisibility = MgpSetVisibility;
	d->DxgkDdiCommitVidPn = MgpCommitVidPn;
	d->DxgkDdiUpdateActiveVidPnPresentPath = MgpUpdatePath;
	d->DxgkDdiRecommendMonitorModes = MgpRecommendMonitorModes;
	d->DxgkDdiRecommendVidPnTopology = RecommendTopology;
	d->DxgkDdiGetScanLine = MgpGetScanLine;
	d->DxgkDdiQueryVidPnHWCapability = MgpQueryHwCapability;
	d->DxgkDdiStopDeviceAndReleasePostDisplayOwnership = StopAndRelease;
	d->DxgkDdiSystemDisplayEnable = MgpCrashEnable;
	d->DxgkDdiSystemDisplayWrite = MgpCrashWrite;
}

NTSTATUS NTAPI DriverEntry(PDRIVER_OBJECT driver, PUNICODE_STRING path)
{
	DRIVER_INITIALIZATION_DATA d;
	DXGK_INITIALIZE initialize = NULL;
	NTSTATUS status;

	MgpRegistryPath.Buffer = ExAllocatePoolWithTag(NonPagedPoolNx, path->Length + sizeof(WCHAR), MGP_TAG);
	if (!MgpRegistryPath.Buffer)
		return STATUS_NO_MEMORY;
	MgpRegistryPath.Length = path->Length;
	MgpRegistryPath.MaximumLength = path->Length + sizeof(WCHAR);
	RtlCopyMemory(MgpRegistryPath.Buffer, path->Buffer, path->Length);
	MgpRegistryPath.Buffer[path->Length / sizeof(WCHAR)] = 0;

	MgpDesktop = MgpDesktopWanted();
	if (MgpDesktop) {
		status = MakeVideoKey();
		MgpRecord(NULL, L"video key", status);
		if (!NT_SUCCESS(status))
			MgpDesktop = FALSE;
	}
	if (MgpDesktop) {				/* before the first program of Windows asks how the desktop lay last */
		MgpUprightFirst = MgpUpright(&MgpUprightAnswer);
		MgpRecord(NULL, L"upright", MgpUprightAnswer);
	}
	status = TellScreen(MgpDesktop);
	MgpRecord(NULL, MgpDesktop ? L"with screen" : L"without screen", status);
	if (!NT_SUCCESS(status))
		MgpDesktop = FALSE;

	RtlZeroMemory(&d, sizeof(d));
	d.Version = DXGKDDI_INTERFACE_VERSION;
	d.DxgkDdiAddDevice = AddDevice;
	d.DxgkDdiStartDevice = StartDevice;
	d.DxgkDdiStopDevice = StopDevice;
	d.DxgkDdiRemoveDevice = RemoveDevice;
	d.DxgkDdiDispatchIoRequest = DispatchIoRequest;
	d.DxgkDdiInterruptRoutine = InterruptRoutine;
	d.DxgkDdiDpcRoutine = DpcRoutine;
	d.DxgkDdiQueryChildRelations = QueryChildRelations;
	d.DxgkDdiQueryChildStatus = QueryChildStatus;
	d.DxgkDdiQueryDeviceDescriptor = QueryDeviceDescriptor;
	d.DxgkDdiSetPowerState = SetPowerState;
	d.DxgkDdiNotifyAcpiEvent = NotifyAcpiEvent;
	d.DxgkDdiResetDevice = ResetDevice;
	d.DxgkDdiUnload = Unload;
	d.DxgkDdiQueryInterface = QueryInterface;
	d.DxgkDdiControlEtwLogging = ControlEtwLogging;
	d.DxgkDdiQueryAdapterInfo = MgpQueryAdapterInfo;
	d.DxgkDdiCreateDevice = MgpCreateDevice;
	d.DxgkDdiCreateAllocation = MgpCreateAllocation;
	d.DxgkDdiDestroyAllocation = MgpDestroyAllocation;
	d.DxgkDdiDescribeAllocation = MgpDescribeAllocation;
	d.DxgkDdiGetStandardAllocationDriverData = MgpGetStandardAllocationDriverData;
	d.DxgkDdiPatch = Patch;
	d.DxgkDdiSubmitCommand = MgpSubmitCommand;
	d.DxgkDdiPreemptCommand = MgpPreemptCommand;
	d.DxgkDdiBuildPagingBuffer = MgpBuildPagingBuffer;
	d.DxgkDdiResetFromTimeout = MgpResetFromTimeout;
	d.DxgkDdiRestartFromTimeout = MgpRestartFromTimeout;
	d.DxgkDdiEscape = Escape;
	d.DxgkDdiCollectDbgInfo = CollectDbgInfo;
	d.DxgkDdiQueryCurrentFence = MgpQueryCurrentFence;
	d.DxgkDdiControlInterrupt = ControlInterrupt;
	d.DxgkDdiDestroyDevice = MgpDestroyDevice;
	d.DxgkDdiOpenAllocation = MgpOpenAllocation;
	d.DxgkDdiCloseAllocation = MgpCloseAllocation;
	d.DxgkDdiRender = Render;
	d.DxgkDdiPresent = MgpPresent;
	d.DxgkDdiCreateContext = MgpCreateContext;
	d.DxgkDdiDestroyContext = MgpDestroyContext;
	d.DxgkDdiRenderKm = Render;
	d.DxgkDdiQueryDependentEngineGroup = MgpQueryDependentEngineGroup;
	d.DxgkDdiQueryEngineStatus = MgpQueryEngineStatus;
	d.DxgkDdiResetEngine = MgpResetEngine;
	d.DxgkDdiCancelCommand = MgpCancelCommand;
	d.DxgkDdiGetNodeMetadata = MgpGetNodeMetadata;
	d.DxgkDdiCalibrateGpuClock = MgpCalibrateGpuClock;
	d.DxgkDdiSubmitCommandVirtual = MgpSubmitCommandVirtual;
	d.DxgkDdiSetRootPageTable = MgpSetRootPageTable;
	d.DxgkDdiGetRootPageTableSize = MgpGetRootPageTableSize;
	d.DxgkDdiCreateProcess = MgpCreateProcess;
	d.DxgkDdiDestroyProcess = MgpDestroyProcess;
	d.DxgkDdiSetStablePowerState = SetStablePowerState;
	if (MgpDesktop)
		AddDisplay(&d);

	status = AskPort(IOCTL_DXGK_INITIALIZE, (PVOID *)&initialize);
	if (status == STATUS_INVALID_DEVICE_REQUEST)
		status = AskPort(IOCTL_DXGK_INITIALIZE_1, (PVOID *)&initialize);
	if (NT_SUCCESS(status) && !initialize)
		status = STATUS_PROCEDURE_NOT_FOUND;
	if (NT_SUCCESS(status))
		status = initialize(driver, path, &d);
	MgpRecord(NULL, L"entry", status);
	if (!NT_SUCCESS(status))
		Unload();
	return status;
}

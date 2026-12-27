/* How the driver gets the screen, the device, and the table of entry points that dxgkrnl gets.
 *
 * dxgkrnl 15035 accepts a display driver that has no PCI or ACPI device of its own only if the driver object is called
 * \Driver\BasicDisplay. The service of this driver is another one (mochadisp), but its value ObjectName asks for that name, and
 * it is loaded one group earlier. Windows then finds the name taken and does not load BasicDisplay.sys, and the device
 * ROOT\BasicDisplay\0000, which exists on every Windows, comes to this driver. Nothing of Microsoft's is changed for it.
 * That device belongs to the other service. The kernel looks for devices of a driver by its service right after DriverEntry, finds
 * none and unloads the driver again, unless it has asked to be called later once more: so DriverEntry asks for that.
 * If DriverEntry returns an error, the name is free again and Windows loads BasicDisplay.sys a moment later, in the same start.
 * So everything that can be wrong is looked at in DriverEntry, before the registration. */
#include "mdm.h"

NTSYSAPI NTSTATUS NTAPI ZwLoadDriver(PUNICODE_STRING DriverServiceName);
NTKERNELAPI NTSTATUS PoDisableSleepStates(ULONG Zero, ULONG States, PVOID *Handle);	/* as BasicDisplay.sys calls them */
NTKERNELAPI VOID PoReenableSleepStates(PVOID Handle);

SCREEN *MdmScreen;
static BOOLEAN Registered, Met;		/* dxgkrnl has the driver; Windows has brought the device */
UNICODE_STRING MdmRegistryPath;

typedef NTSTATUS (NTAPI *DXGK_INITIALIZE_DISPLAY_ONLY)(PDRIVER_OBJECT, PUNICODE_STRING, KMDDOD_INITIALIZATION_DATA *);
#define IOCTL_DXGK_INITIALIZE_DISPLAY_ONLY	0x230043
#define WINDOWS_BUILD				15035

/* Asks dxgkrnl for one of its functions, as displib.lib does it. It may not be loaded yet, so its service is started first. */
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

/* ------------------------------------------------------------------ the device */

static NTSTATUS APIENTRY AddDevice(IN_CONST_PDEVICE_OBJECT pdo, OUT_PPVOID context)
{
	SCREEN *s;

	if (MdmScreen)
		return STATUS_DEVICE_ALREADY_ATTACHED;
	s = ExAllocatePoolWithTag(NonPagedPoolNx, sizeof(*s), MDM_TAG);
	if (!s)
		return STATUS_NO_MEMORY;
	RtlZeroMemory(s, sizeof(*s));
	s->Pdo = (PDEVICE_OBJECT)pdo;
	KeInitializeGuardedMutex(&s->Lock);
	s->Rotation = D3DKMDT_VPPR_IDENTITY;
	s->Visible = TRUE;
	MdmScreen = s;
	*context = s;
	Met = TRUE;
	MdmStage(L"AddDevice", STATUS_SUCCESS);
	return STATUS_SUCCESS;
}

/* Leaves the screen as the firmware had made it, but black. Returns whether it was ours. */
static BOOLEAN Release(SCREEN *s)
{
	PUCHAR frame;

	KeAcquireGuardedMutex(&s->Lock);
	MdmBlack(s);
	if (s->Mode)
		MdmPanelSwitch(0, TRUE);
	s->Mode = 0;
	s->Active = FALSE;
	frame = s->Frame;
	s->Frame = NULL;
	KeReleaseGuardedMutex(&s->Lock);
	if (frame)
		MmUnmapIoSpace(frame, SCREEN_BYTES);
	if (s->NoSleep)
		PoReenableSleepStates(s->NoSleep);
	s->NoSleep = NULL;
	return frame != NULL;
}

static VOID Describe(DXGK_DISPLAY_INFORMATION *info, D3DDDI_VIDEO_PRESENT_TARGET_ID target)
{
	RtlZeroMemory(info, sizeof(*info));
	info->Width = PANEL_W;
	info->Height = PANEL_H;
	info->Pitch = PITCH;
	info->ColorFormat = D3DDDIFMT_A8R8G8B8;
	info->PhysicAddress.QuadPart = (LONGLONG)MdmFound.Base;
	info->TargetId = target;
}

/* The screen itself comes later, with Take. */
static NTSTATUS APIENTRY StartDevice(IN_CONST_PVOID context, IN_PDXGK_START_INFO info, IN_PDXGKRNL_INTERFACE dxgk, OUT_PULONG sources,
				     OUT_PULONG children)
{
	SCREEN *s = (SCREEN *)context;
	NTSTATUS status;

	RtlZeroMemory(&s->Dxgk, sizeof(s->Dxgk));
	RtlCopyMemory(&s->Dxgk, dxgk, min(dxgk->Size, sizeof(s->Dxgk)));
	MdmLatchAt(AT_STARTED);
	status = MdmWatchStart(s);
	MdmStage(L"StartDevice", status);
	if (!NT_SUCCESS(status))
		return status;
	s->Started = TRUE;
	InterlockedIncrement(&s->Counts[N_STARTS]);
	*sources = 1;
	*children = 1;
	return STATUS_SUCCESS;
}

static VOID Stop(SCREEN *s)
{
	if (!s->Started)
		return;
	Release(s);
	s->Started = FALSE;
	InterlockedIncrement(&s->Counts[N_STOPS]);
	MdmWatchStop();
}

static NTSTATUS APIENTRY StopDevice(IN_CONST_PVOID context)
{
	Stop((SCREEN *)context);
	return STATUS_SUCCESS;
}

static NTSTATUS APIENTRY StopAndRelease(PVOID context, D3DDDI_VIDEO_PRESENT_TARGET_ID target, PDXGK_DISPLAY_INFORMATION info)
{
	Describe(info, target);
	Stop(context);
	return STATUS_SUCCESS;
}

static NTSTATUS APIENTRY RemoveDevice(IN_CONST_PVOID context)
{
	Stop((SCREEN *)context);
	MdmScreen = NULL;
	ExFreePoolWithTag((PVOID)context, MDM_TAG);
	return STATUS_SUCCESS;
}

/* ------------------------------------------------------------------ the firmware's picture
 * The driver with the name BasicDisplay is the one that takes over the first picture when Windows starts, and that has the screen
 * whenever no other display driver has it. For that dxgkrnl 15035 wants three more functions from it. It asks for them right
 * after AddDevice, and if it does not get them, it ends in a blue screen (0x113, 0x15). No header has them; this is what dxgkrnl
 * calls and what BasicDisplay.sys of the same build answers, and why DriverEntry insists on that build. */

static const GUID FirstPicture = { 0x2beabe2b, 0x5a09, 0x4864, { 0xbf, 0xed, 0x4c, 0xc3, 0x89, 0x6e, 0x04, 0xa0 } };

typedef struct _FIRST_PICTURE {
	DXGK_DISPLAY_INFORMATION Info;			/* Width 0: none; TargetId is not known then */
	UCHAR Edid[128];
} FIRST_PICTURE;

typedef struct _FIRST_PICTURE_INTERFACE {
	USHORT Size, Version;
	PVOID Context, Reference, Dereference;		/* no functions for the last two */
	VOID (NTAPI *Look)(PVOID context, const FIRST_PICTURE *p);
	VOID (NTAPI *Take)(PVOID context, const FIRST_PICTURE *p, BOOLEAN boot, BOOLEAN quiet);
	VOID (NTAPI *LetGo)(PVOID context, FIRST_PICTURE *p);
} FIRST_PICTURE_INTERFACE;
C_ASSERT(sizeof(FIRST_PICTURE) == 0xa0 && sizeof(FIRST_PICTURE_INTERFACE) == 0x1c);

static VOID Connected(SCREEN *s, BOOLEAN yes)
{
	DXGK_CHILD_STATUS status;

	RtlZeroMemory(&status, sizeof(status));
	status.Type = StatusConnection;
	status.ChildUid = CHILD_ID;
	status.HotPlug.Connected = yes;
	s->Dxgk.DxgkCbIndicateChildStatus(s->Dxgk.DeviceHandle, &status);
}

/* Before StartDevice */
static VOID NTAPI Look(PVOID context, const FIRST_PICTURE *p)
{
	MdmKeep(L"Look", &p->Info, sizeof(p->Info));
}

/* The screen is ours: at the end of the start (boot), or because another display driver has stopped. Only from here on there is
 * a panel for Windows. It must be the picture that was found before the registration; at the start Windows may not know any. */
static VOID NTAPI Take(PVOID context, const FIRST_PICTURE *p, BOOLEAN boot, BOOLEAN quiet)
{
	SCREEN *s = context;
	const DXGK_DISPLAY_INFORMATION *info = &p->Info;
	NTSTATUS status = STATUS_SUCCESS;
	PHYSICAL_ADDRESS base;
	PUCHAR frame = NULL;

	MdmKeep(L"Picture", info, sizeof(*info));
	base.QuadPart = (LONGLONG)MdmFound.Base;
	if (!s->Started || s->Frame)
		status = STATUS_INVALID_DEVICE_STATE;
	else if (info->Width ? info->Width != PANEL_W || info->Height != PANEL_H || info->Pitch != PITCH ||
			       info->PhysicAddress.QuadPart != base.QuadPart : !boot)
		status = STATUS_GRAPHICS_INVALID_DISPLAY_ADAPTER;
	if (NT_SUCCESS(status)) {
		frame = MmMapIoSpaceEx(base, SCREEN_BYTES, PAGE_READWRITE | PAGE_WRITECOMBINE);
		if (!frame)
			frame = MmMapIoSpaceEx(base, SCREEN_BYTES, PAGE_READWRITE | PAGE_NOCACHE);
		if (!frame)
			status = STATUS_INSUFFICIENT_RESOURCES;
	}
	MdmStage(L"Take", status);
	if (!NT_SUCCESS(status))
		return;
	KeAcquireGuardedMutex(&s->Lock);
	s->Frame = frame;
	KeReleaseGuardedMutex(&s->Lock);
	/* The picture would be lost: this machine has no firmware that could light the panel again. */
	if (!NT_SUCCESS(PoDisableSleepStates(0, 7, &s->NoSleep)))
		s->NoSleep = NULL;
	if (!quiet)
		Connected(s, TRUE);
}

/* Another display driver comes. What it finds is the picture as at the start; the EDID stays as dxgkrnl has it. */
static VOID NTAPI LetGo(PVOID context, FIRST_PICTURE *p)
{
	SCREEN *s = context;

	RtlZeroMemory(&p->Info, sizeof(p->Info));
	p->Info.TargetId = D3DDDI_ID_UNINITIALIZED;
	if (!Release(s))
		return;
	Describe(&p->Info, D3DDDI_ID_UNINITIALIZED);
	Connected(s, FALSE);
}

static NTSTATUS APIENTRY QueryInterface(IN_CONST_PVOID context, IN_PQUERY_INTERFACE query)
{
	FIRST_PICTURE_INTERFACE *i = (FIRST_PICTURE_INTERFACE *)query->Interface;

	if (RtlCompareMemory(query->InterfaceType, &FirstPicture, sizeof(GUID)) != sizeof(GUID))
		return STATUS_NOT_SUPPORTED;
	if (query->Size < sizeof(*i))
		return STATUS_BUFFER_TOO_SMALL;
	if (!query->Version)
		return STATUS_INVALID_PARAMETER;
	RtlZeroMemory(i, sizeof(*i));
	i->Size = sizeof(*i);
	i->Version = 1;
	i->Context = (PVOID)context;
	i->Look = Look;
	i->Take = Take;
	i->LetGo = LetGo;
	return STATUS_SUCCESS;
}

/* ------------------------------------------------------------------ the rest of the device */

static VOID APIENTRY ResetDevice(IN_CONST_PVOID context)
{
	const SCREEN *s = context;

	if (s->Frame)
		MdmPanelSwitch(0, FALSE);
}

static VOID APIENTRY Unload(VOID)
{
	if (Registered && !Met) {			/* the screen was never touched: no reason for the latch to stay open */
		MdmStage(L"Unload", STATUS_PLUGPLAY_NO_DEVICE);
		MdmLatchClose();
	}
	Registered = FALSE;
	MdmPanelForget();
	if (MdmRegistryPath.Buffer)
		ExFreePoolWithTag(MdmRegistryPath.Buffer, MDM_TAG);
	MdmRegistryPath.Buffer = NULL;
}

static NTSTATUS APIENTRY DispatchIoRequest(IN_CONST_PVOID context, IN_ULONG source, IN_PVIDEO_REQUEST_PACKET packet)
{
	return STATUS_NOT_IMPLEMENTED;
}

static NTSTATUS APIENTRY SetPowerState(IN_CONST_PVOID context, IN_ULONG what, IN_DEVICE_POWER_STATE power, IN_POWER_ACTION action)
{
	SCREEN *s = (SCREEN *)context;
	NTSTATUS status = STATUS_SUCCESS;

	if (what != DISPLAY_ADAPTER_HW_ID)			/* the panel cannot be switched off yet */
		return STATUS_SUCCESS;
	KeAcquireGuardedMutex(&s->Lock);
	if (power == PowerDeviceD3 && !s->Asleep) {		/* Windows shuts down */
		s->Asleep = TRUE;
		MdmBlack(s);
		if (s->Mode)
			MdmPanelSwitch(0, TRUE);
	} else if (power == PowerDeviceD0 && s->Asleep) {
		if (s->Mode)
			status = MdmPanelSwitch(s->Mode, TRUE);
		s->Asleep = FALSE;
		s->Visible = FALSE;				/* until Windows says otherwise */
		s->Whole = TRUE;
	}
	KeReleaseGuardedMutex(&s->Lock);
	return status;
}

/* ------------------------------------------------------------------ the panel, as Windows sees it: one screen, always there */

static NTSTATUS APIENTRY QueryChildRelations(IN_CONST_PVOID context, PDXGK_CHILD_DESCRIPTOR child, IN_ULONG bytes)
{
	if (bytes < sizeof(*child))
		return STATUS_BUFFER_TOO_SMALL;
	/* The list ends with an entry that dxgkrnl has zeroed. "Other" and not "internal", as Microsoft's driver answers here: the
	 * settings that Windows has stored for this screen, above all the size of the text, go on to apply. */
	child->ChildDeviceType = TypeVideoOutput;
	child->ChildCapabilities.Type.VideoOutput.InterfaceTechnology = D3DKMDT_VOT_OTHER;
	child->ChildCapabilities.Type.VideoOutput.MonitorOrientationAwareness = D3DKMDT_MOA_NONE;
	child->ChildCapabilities.Type.VideoOutput.SupportsSdtvModes = FALSE;
	child->ChildCapabilities.HpdAwareness = HpdAwarenessInterruptible;
	child->AcpiUid = 0;
	child->ChildUid = CHILD_ID;
	return STATUS_SUCCESS;
}

static NTSTATUS APIENTRY QueryChildStatus(IN_CONST_PVOID context, IN_PDXGK_CHILD_STATUS status, IN_BOOLEAN quick)
{
	const SCREEN *s = context;

	if (status->Type == StatusRotation)
		return STATUS_INVALID_PARAMETER;
	if (status->Type != StatusConnection)
		return STATUS_NOT_SUPPORTED;
	status->HotPlug.Connected = s->Frame != NULL;
	return STATUS_SUCCESS;
}

static NTSTATUS APIENTRY QueryDeviceDescriptor(IN_CONST_PVOID context, IN_ULONG child, INOUT_PDXGK_DEVICE_DESCRIPTOR descriptor)
{
	return STATUS_GRAPHICS_CHILD_DESCRIPTOR_NOT_SUPPORTED;	/* no EDID */
}

static NTSTATUS APIENTRY QueryAdapterInfo(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_QUERYADAPTERINFO p)
{
	DXGK_DRIVERCAPS *caps = p->pOutputData;
	DXGK_DISPLAY_DRIVERCAPS_EXTENSION *more = p->pOutputData;

	if (p->Type == DXGKQAITYPE_DISPLAY_DRIVERCAPS_EXTENSION) {	/* as Microsoft's driver and the sample answer */
		if (p->OutputDataSize < sizeof(*more))
			return STATUS_INVALID_PARAMETER;
		RtlZeroMemory(more, p->OutputDataSize);
		more->VirtualModeSupport = 1;
		return STATUS_SUCCESS;
	}
	if (p->Type != DXGKQAITYPE_DRIVERCAPS)
		return STATUS_NOT_SUPPORTED;
	if (p->OutputDataSize < RTL_SIZEOF_THROUGH_FIELD(DXGK_DRIVERCAPS, SupportSmoothRotation))
		return STATUS_BUFFER_TOO_SMALL;
	RtlZeroMemory(caps, p->OutputDataSize);
	caps->WDDMVersion = DXGKDDI_WDDMv1_2;
	caps->HighestAcceptableAddress.QuadPart = -1;
	caps->SupportNonVGA = TRUE;
	caps->SupportSmoothRotation = TRUE;
	return STATUS_SUCCESS;
}

/* The caps announce no pointer, so Windows draws it into the picture. */
static NTSTATUS APIENTRY SetPointerPosition(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_SETPOINTERPOSITION p)
{
	return p->Flags.Visible ? STATUS_UNSUCCESSFUL : STATUS_SUCCESS;
}

static NTSTATUS APIENTRY SetPointerShape(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_SETPOINTERSHAPE p)
{
	return STATUS_NOT_IMPLEMENTED;
}

static NTSTATUS APIENTRY Escape(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_ESCAPE p)
{
	return STATUS_NOT_IMPLEMENTED;
}

/* ------------------------------------------------------------------ the way in */

static BOOLEAN KeyExists(PCWSTR path)
{
	OBJECT_ATTRIBUTES oa;
	UNICODE_STRING name;
	HANDLE key;

	RtlInitUnicodeString(&name, path);
	InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	if (!NT_SUCCESS(ZwOpenKey(&key, KEY_READ, &oa)))
		return FALSE;
	ZwClose(key);
	return TRUE;
}

static NTSTATUS Register(PDRIVER_OBJECT driver, PUNICODE_STRING path)
{
	DXGK_INITIALIZE_DISPLAY_ONLY initialize = NULL;
	KMDDOD_INITIALIZATION_DATA d;
	NTSTATUS status;

	RtlZeroMemory(&d, sizeof(d));
	d.Version = DXGKDDI_INTERFACE_VERSION;
	d.DxgkDdiAddDevice = AddDevice;
	d.DxgkDdiStartDevice = StartDevice;
	d.DxgkDdiStopDevice = StopDevice;
	d.DxgkDdiRemoveDevice = RemoveDevice;
	d.DxgkDdiDispatchIoRequest = DispatchIoRequest;
	d.DxgkDdiQueryChildRelations = QueryChildRelations;
	d.DxgkDdiQueryChildStatus = QueryChildStatus;
	d.DxgkDdiQueryDeviceDescriptor = QueryDeviceDescriptor;
	d.DxgkDdiSetPowerState = SetPowerState;
	d.DxgkDdiResetDevice = ResetDevice;
	d.DxgkDdiUnload = Unload;
	d.DxgkDdiQueryInterface = QueryInterface;
	d.DxgkDdiQueryAdapterInfo = QueryAdapterInfo;
	d.DxgkDdiSetPointerPosition = SetPointerPosition;
	d.DxgkDdiSetPointerShape = SetPointerShape;
	d.DxgkDdiEscape = Escape;
	d.DxgkDdiIsSupportedVidPn = MdmIsSupportedVidPn;
	d.DxgkDdiRecommendFunctionalVidPn = MdmRecommendFunctionalVidPn;
	d.DxgkDdiEnumVidPnCofuncModality = MdmEnumCofuncModality;
	d.DxgkDdiSetVidPnSourceVisibility = MdmSetVisibility;
	d.DxgkDdiCommitVidPn = MdmCommitVidPn;
	d.DxgkDdiUpdateActiveVidPnPresentPath = MdmUpdatePath;
	d.DxgkDdiRecommendMonitorModes = MdmRecommendMonitorModes;
	d.DxgkDdiQueryVidPnHWCapability = MdmQueryHwCapability;
	d.DxgkDdiPresentDisplayOnly = MdmPresent;
	d.DxgkDdiStopDeviceAndReleasePostDisplayOwnership = StopAndRelease;
	d.DxgkDdiSystemDisplayEnable = MdmCrashEnable;
	d.DxgkDdiSystemDisplayWrite = MdmCrashWrite;
	status = AskPort(IOCTL_DXGK_INITIALIZE_DISPLAY_ONLY, (PVOID *)&initialize);
	if (NT_SUCCESS(status) && !initialize)
		status = STATUS_PROCEDURE_NOT_FOUND;
	return NT_SUCCESS(status) ? initialize(driver, path, &d) : status;
}

/* When all drivers of the start are loaded. What counts is that it has been asked for; it only notes whether the device is here. */
static VOID NTAPI Later(PDRIVER_OBJECT driver, PVOID context, ULONG count)
{
	MdmStage(L"Later", Met ? STATUS_SUCCESS : STATUS_PLUGPLAY_NO_DEVICE);
}

/* What an earlier start has noted about these steps does not count for this one. */
static VOID Forget(VOID)
{
	static const PCWSTR steps[] = { L"PanelFind", L"Register", L"Later", L"AddDevice", L"StartDevice", L"Unload" };
	ULONG i;

	for (i = 0; i < ARRAYSIZE(steps); ++i)
		MdmStage(steps[i], STATUS_PENDING);
}

NTSTATUS DriverEntry(PDRIVER_OBJECT driver, PUNICODE_STRING path)
{
	RTL_OSVERSIONINFOW version;
	UNICODE_STRING name;
	NTSTATUS status;

	MdmRegistryPath.MaximumLength = path->Length + sizeof(WCHAR);
	MdmRegistryPath.Buffer = ExAllocatePoolWithTag(NonPagedPoolNx, MdmRegistryPath.MaximumLength, MDM_TAG);
	if (!MdmRegistryPath.Buffer)
		return STATUS_NO_MEMORY;
	RtlCopyUnicodeString(&MdmRegistryPath, path);
	Forget();

	RtlZeroMemory(&version, sizeof(version));
	version.dwOSVersionInfoSize = sizeof(version);
	RtlInitUnicodeString(&name, L"\\Driver\\BasicDisplay");
	if (!NT_SUCCESS(RtlGetVersion(&version)) || version.dwBuildNumber != WINDOWS_BUILD)
		status = STATUS_REVISION_MISMATCH;	/* see the firmware's picture above */
	else if (!RtlEqualUnicodeString(&driver->DriverName, &name, TRUE))
		status = STATUS_OBJECT_NAME_INVALID;	/* started in some other way: dxgkrnl would not take it */
	else if (!KeyExists(L"\\Registry\\Machine\\System\\CurrentControlSet\\Enum\\ROOT\\BasicDisplay\\0000"))
		status = STATUS_NO_SUCH_DEVICE;
	else
		status = MdmLatchOpen();
	if (NT_SUCCESS(status)) {
		status = MdmPanelFind();
		MdmStage(L"PanelFind", status);
		if (NT_SUCCESS(status)) {
			MdmLatchAt(AT_CHECKS);
			status = Register(driver, path);
			MdmStage(L"Register", status);
		}
		if (NT_SUCCESS(status)) {
			MdmLatchAt(AT_REGISTERED);
			Registered = TRUE;
			IoRegisterDriverReinitialization(driver, Later, NULL);	/* the last step: it cannot be taken back */
		} else {
			MdmLatchClose();
		}
	}
	MdmStage(L"DriverEntry", status);
	if (!NT_SUCCESS(status))
		Unload();
	return status;
}

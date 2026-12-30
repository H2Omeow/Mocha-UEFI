/* The desktop begins upright.
 *
 * Windows keeps for every monitor how the desktop lay on it last, and begins with that. If it lay sideways, the desktop program asks for a
 * picture for the panel, gets it, sets it, and drops it again at once: with versions 6 and 7 every start like that was black, and the one
 * start with the desktop upright was good (../../2026-12-28-gpu-7-field.json). Turning the desktop when it is there does no harm.
 * What the desktop program does not like is not known. So whatever is written down for our panel is made upright before Windows reads it:
 * in every start, and once more if the desktop program drops its picture all the same (MgpScreenLook).
 *
 * dxgkrnl keeps it in GraphicsDrivers\Configuration\<the monitors>\<source>\<target>, and opens that key anew whenever it wants to know.
 * The size there is always the panel's own, so only the direction has to change. win32k keeps the same once more, for the
 * programs, in UnitedVideo\CONTROL\VIDEO\<adapter>\<source>, with the size as the user sees it. If there is nothing yet, Windows begins
 * upright by itself. Other monitors, other sizes and the size of the text stay as they are. The setting "Upright" of the service, 0:
 * nothing is changed. */
#include "screen.h"

#define PANEL_NAME	L"MOC7901"			/* the maker and the number in our EDID, as Windows writes them */
#define MOST_KEYS	64u				/* there are three or four; no loop without an end over a damaged registry */

ULONG MgpUprightFirst;
NTSTATUS MgpUprightAnswer;

typedef struct _ROOM {
	KEY_BASIC_INFORMATION Key;
	WCHAR More[256];
} ROOM;

static BOOLEAN Number(HANDLE key, PCWSTR name, ULONG *number)
{
	ULONG buffer[sizeof(KEY_VALUE_PARTIAL_INFORMATION) / sizeof(ULONG) + 1], got;
	KEY_VALUE_PARTIAL_INFORMATION *v = (KEY_VALUE_PARTIAL_INFORMATION *)buffer;
	UNICODE_STRING value;

	RtlInitUnicodeString(&value, name);
	if (!NT_SUCCESS(ZwQueryValueKey(key, &value, KeyValuePartialInformation, v, sizeof(buffer), &got)) || v->Type != REG_DWORD ||
	    v->DataLength != sizeof(ULONG))
		return FALSE;
	RtlCopyMemory(number, v->Data, sizeof(*number));
	return TRUE;
}

static NTSTATUS Set(HANDLE key, PCWSTR name, ULONG number)
{
	UNICODE_STRING value;

	RtlInitUnicodeString(&value, name);
	return ZwSetValueKey(key, &value, 0, REG_DWORD, &number, sizeof(number));
}

/* dxgkrnl's: D3DKMDT_VIDPN_PRESENT_PATH_ROTATION, 1 is upright, 0 says nothing */
static NTSTATUS OfKernel(HANDLE key, ULONG *changed)
{
	ULONG turn;
	NTSTATUS status;

	if (!Number(key, L"Rotation", &turn) || turn <= D3DKMDT_VPPR_IDENTITY)
		return STATUS_SUCCESS;
	status = Set(key, L"Rotation", D3DKMDT_VPPR_IDENTITY);
	*changed += NT_SUCCESS(status);
	return status;
}

/* win32k's: quarters, 0 is upright. The direction last: if this is cut off, the next time does it again. */
static NTSTATUS OfPrograms(HANDLE key, ULONG *changed)
{
	ULONG turn, w, h;
	NTSTATUS status = STATUS_SUCCESS;

	if (!Number(key, L"DefaultSettings.Orientation", &turn) || !turn)
		return STATUS_SUCCESS;
	if (Number(key, L"DefaultSettings.XResolution", &w) && Number(key, L"DefaultSettings.YResolution", &h) && w > h) {
		status = Set(key, L"DefaultSettings.XResolution", h);
		if (NT_SUCCESS(status))
			status = Set(key, L"DefaultSettings.YResolution", w);
	}
	if (NT_SUCCESS(status))
		status = Set(key, L"DefaultSettings.Orientation", 0);
	*changed += NT_SUCCESS(status);
	return status;
}

/* Every key so many steps below this one. first: how the names of the first step begin, or NULL */
static NTSTATUS Below(HANDLE above, PCWSTR first, ULONG steps, NTSTATUS (*make)(HANDLE key, ULONG *changed), ULONG *changed)
{
	ROOM *room = ExAllocatePoolWithTag(NonPagedPoolNx, sizeof(*room), MGP_TAG);
	NTSTATUS status, all = STATUS_SUCCESS;
	UNICODE_STRING name, begins;
	OBJECT_ATTRIBUTES oa;
	HANDLE key;
	ULONG i, got;

	if (!room)
		return STATUS_NO_MEMORY;
	for (i = 0; i < MOST_KEYS; ++i) {
		status = ZwEnumerateKey(above, i, KeyBasicInformation, room, sizeof(*room), &got);
		if (status == STATUS_BUFFER_OVERFLOW)
			continue;				/* a longer name than ours can be */
		if (!NT_SUCCESS(status))
			break;
		name.Buffer = room->Key.Name;
		name.Length = name.MaximumLength = (USHORT)room->Key.NameLength;
		if (first) {
			RtlInitUnicodeString(&begins, first);
			if (!RtlPrefixUnicodeString(&begins, &name, TRUE))
				continue;
		}
		InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, above, NULL);
		status = ZwOpenKey(&key, steps == 1 ? KEY_QUERY_VALUE | KEY_SET_VALUE : KEY_ENUMERATE_SUB_KEYS, &oa);
		if (NT_SUCCESS(status)) {
			status = steps == 1 ? make(key, changed) : Below(key, NULL, steps - 1, make, changed);
			ZwClose(key);
		}
		if (!NT_SUCCESS(status))
			all = status;				/* the others all the same */
	}
	ExFreePoolWithTag(room, MGP_TAG);
	return all;
}

static NTSTATUS Under(PCWSTR path, PCWSTR first, ULONG steps, NTSTATUS (*make)(HANDLE key, ULONG *changed), ULONG *changed)
{
	OBJECT_ATTRIBUTES oa;
	UNICODE_STRING name;
	NTSTATUS status;
	HANDLE key;

	RtlInitUnicodeString(&name, path);
	InitializeObjectAttributes(&oa, &name, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
	status = ZwOpenKey(&key, KEY_ENUMERATE_SUB_KEYS, &oa);
	if (status == STATUS_OBJECT_NAME_NOT_FOUND)
		return STATUS_SUCCESS;				/* nothing is written down yet */
	if (!NT_SUCCESS(status))
		return status;
	status = Below(key, first, steps, make, changed);
	ZwClose(key);
	return status;
}

/* At PASSIVE_LEVEL. How many places were not upright; the last thing that went wrong is only written down: the desktop comes or it does not. */
ULONG MgpUpright(NTSTATUS *status)
{
	ULONG changed = 0;
	NTSTATUS programs;

	*status = STATUS_SUCCESS;
	if (!MgpSetting(L"Upright", 1))
		return 0;
	*status = Under(L"\\Registry\\Machine\\System\\CurrentControlSet\\Control\\GraphicsDrivers\\Configuration", PANEL_NAME, 3, OfKernel,
			&changed);
	programs = Under(L"\\Registry\\Machine\\System\\CurrentControlSet\\Hardware Profiles\\UnitedVideo\\CONTROL\\VIDEO", NULL, 2, OfPrograms,
			 &changed);
	if (NT_SUCCESS(*status))
		*status = programs;
	return changed;
}

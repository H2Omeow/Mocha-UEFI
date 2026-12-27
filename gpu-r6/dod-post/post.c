/* Offline WDDM 1.2 descriptor capture. This table cannot start a device. */
#include <ntddk.h>
#include <dispmprt.h>

#define TAG 0x31545350u
#define W 1536u
#define H 2048u
#define MAX_PITCH 65536u
#define ACQUIRE_OFFSET __builtin_offsetof(DXGKRNL_INTERFACE, DxgkCbAcquirePostDisplayOwnership)

enum OUTCOME { BAD_ARGUMENT = 1, NO_INTERFACE, API_ERROR, NO_DISPLAY,
               UNSUPPORTED_LAYOUT, BAD_ADDRESS, DESCRIPTOR_ONLY };

typedef struct {
    ULONG Tag, Outcome;
    NTSTATUS ApiStatus;  /* Meaningful only after invoking Acquire. */
    ULONG VisibleSpan;   /* Includes inter-row padding, excludes final padding. */
    DXGK_DISPLAY_INFORMATION Info;
} CAPTURE;

C_ASSERT(DXGKDDI_INTERFACE_VERSION == DXGKDDI_INTERFACE_VERSION_WIN8);
C_ASSERT(sizeof(DXGK_DISPLAY_INFORMATION) == 32 && sizeof(CAPTURE) == 48);
C_ASSERT(__builtin_offsetof(DXGK_DISPLAY_INFORMATION, PhysicAddress) == 16);
C_ASSERT(__builtin_offsetof(DXGK_DISPLAY_INFORMATION, TargetId) == 24);
C_ASSERT(__builtin_offsetof(CAPTURE, Info) == 16);
C_ASSERT(ACQUIRE_OFFSET == 112);
C_ASSERT(sizeof(KMDDOD_INITIALIZATION_DATA) == 164);
C_ASSERT(__builtin_offsetof(KMDDOD_INITIALIZATION_DATA, DxgkDdiStartDevice) == 8);
C_ASSERT(__builtin_offsetof(KMDDOD_INITIALIZATION_DATA, DxgkDdiStopDeviceAndReleasePostDisplayOwnership) == 132);

static void clear_info(DXGK_DISPLAY_INFORMATION *i)
{
    i->Width = 0; i->Height = 0; i->Pitch = 0; i->ColorFormat = D3DDDIFMT_UNKNOWN;
    i->PhysicAddress.QuadPart = 0; i->TargetId = 0; i->AcpiId = 0;
}

static int aligned(const void *p, ULONG a)
{
    return p && !((ULONG_PTR)p & (a-1));
}

/* All non-null arguments are live, distinct buffers from the simulated OS. */
static NTSTATUS APIENTRY Start(PVOID context, PDXGK_START_INFO start,
    PDXGKRNL_INTERFACE os, PULONG sources, PULONG children)
{
    CAPTURE *s = (CAPTURE *)context;
    DXGK_DISPLAY_INFORMATION i;
    ULONG span;
    NTSTATUS status;
    if (!aligned(s, 8) || s->Tag != TAG) return STATUS_INVALID_PARAMETER;
    s->Outcome = BAD_ARGUMENT; s->ApiStatus = STATUS_NOT_SUPPORTED; s->VisibleSpan = 0;
    clear_info(&s->Info);
    if (!aligned(sources, 4) || !aligned(children, 4) || sources == children)
        return STATUS_INVALID_PARAMETER;
    *sources = 0; *children = 0;
    if (!aligned(start, 4) || !aligned(os, 4)) return STATUS_INVALID_PARAMETER;
    s->Outcome = NO_INTERFACE;
    if (os->Size < ACQUIRE_OFFSET + sizeof(os->DxgkCbAcquirePostDisplayOwnership) ||
        os->Version < DXGKDDI_INTERFACE_VERSION_WIN8 || !os->DeviceHandle ||
        !os->DxgkCbAcquirePostDisplayOwnership) return STATUS_NOT_SUPPORTED;
    clear_info(&i);
    status = os->DxgkCbAcquirePostDisplayOwnership(os->DeviceHandle, &i);
    s->ApiStatus = status;
    if (status != STATUS_SUCCESS) {
        s->Outcome = API_ERROR;
        return NT_SUCCESS(status) ? STATUS_UNSUCCESSFUL : status;
    }
    if (!i.Width) { s->Outcome = NO_DISPLAY; return STATUS_NOT_SUPPORTED; }
    if (i.Width != W || i.Height != H || i.Pitch < W*4 || i.Pitch > MAX_PITCH ||
        (i.Pitch & 3) || (i.ColorFormat != D3DDDIFMT_X8R8G8B8 &&
                           i.ColorFormat != D3DDDIFMT_A8R8G8B8)) {
        s->Outcome = UNSUPPORTED_LAYOUT; return STATUS_NOT_SUPPORTED;
    }
    span = (H-1)*i.Pitch + W*4;
    if (i.PhysicAddress.QuadPart <= 0 || (i.PhysicAddress.LowPart & 3) ||
        (ULONGLONG)i.PhysicAddress.QuadPart > 0x7fffffffffffffffULL - (span-1u)) {
        s->Outcome = BAD_ADDRESS; return STATUS_INVALID_PARAMETER;
    }
    s->Info.Width = i.Width; s->Info.Height = i.Height; s->Info.Pitch = i.Pitch;
    s->Info.ColorFormat = i.ColorFormat; s->Info.PhysicAddress = i.PhysicAddress;
    s->Info.TargetId = i.TargetId; s->Info.AcpiId = i.AcpiId;
    s->VisibleSpan = span; s->Outcome = DESCRIPTOR_ONLY;
    /* No evidence of ownership of every page, live scanout, or child topology. */
    return STATUS_NOT_SUPPORTED;
}

static NTSTATUS APIENTRY StopRelease(PVOID context, D3DDDI_VIDEO_PRESENT_TARGET_ID target,
    PDXGK_DISPLAY_INFORMATION output)
{
    (void)context; (void)target; (void)output;
    /* There is no running device, maintained mode or verified active target. */
    return STATUS_NOT_SUPPORTED;
}

__declspec(dllexport) const KMDDOD_INITIALIZATION_DATA MochaPostTable = {
    .Version = DXGKDDI_INTERFACE_VERSION,
    .DxgkDdiStartDevice = Start,
    .DxgkDdiStopDeviceAndReleasePostDisplayOwnership = StopRelease,
};

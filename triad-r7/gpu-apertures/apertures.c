#include "apertures.h"

/* Not a PnP status or a power state. Only Ready exposes views. */
enum { Empty, Busy, Ready, Drain, Quarantine };
#define PREFIX RTL_SIZEOF_THROUGH_FIELD(DXGKRNL_INTERFACE, DxgkCbUnmapMemory)
#define BYTES_PER_WINDOW 0x01000000ul
#define BAD_INTERFACE STATUS_DEVICE_CONFIGURATION_ERROR
#define BAD_STATE STATUS_INVALID_DEVICE_STATE

C_ASSERT(sizeof(PVOID) == 4 && sizeof(MOCHA_GPU_APERTURES) == 28);
C_ASSERT(sizeof(MOCHA_GPU_VIEWS) == 16 && MochaGpuApertureCount == 2);

static BOOLEAN Object(const VOID *p, SIZE_T n)
{
    return p && ((ULONG_PTR)p & 3) == 0 && (ULONG_PTR)p <= MAXULONG_PTR - (n - 1);
}

static BOOLEAN Window(PVOID base, ULONG bytes)
{
    ULONG_PTR a = (ULONG_PTR)base;
    return a && bytes == BYTES_PER_WINDOW && (a & (PAGE_SIZE - 1)) == 0 &&
           a <= MAXULONG_PTR - (bytes - 1);
}

static BOOLEAN Separate(PVOID a, PVOID b)
{
    ULONG_PTR x = (ULONG_PTR)a, y = (ULONG_PTR)b;
    return (x > y ? x - y : y - x) >= BYTES_PER_WINDOW;
}

static BOOLEAN IsEmpty(const MOCHA_GPU_APERTURES *s)
{
    return s->Phase == Empty && !s->Handle && !s->Unmap &&
        !s->Views.Bar[0].Base && !s->Views.Bar[0].Bytes &&
        !s->Views.Bar[1].Base && !s->Views.Bar[1].Bytes;
}

static BOOLEAN Owned(const MOCHA_GPU_APERTURES *s, BOOLEAN partial)
{
    ULONG i, present = 0;
    if (!s->Handle || !s->Unmap) return FALSE;
    for (i = 0; i < 2; ++i) {
        const MOCHA_GPU_VIEW *v = &s->Views.Bar[i];
        if (!v->Base && !v->Bytes && partial) continue;
        if (!v->Base || v->Bytes != BYTES_PER_WINDOW || (!partial && !Window(v->Base, v->Bytes)))
            return FALSE;
        ++present;
    }
    return present != 0 && (present == 1 || (partial ? s->Views.Bar[0].Base != s->Views.Bar[1].Base :
        Separate(s->Views.Bar[0].Base, s->Views.Bar[1].Base)));
}

static NTSTATUS Failed(NTSTATUS st)
{
    return NT_SUCCESS(st) ? STATUS_UNSUCCESSFUL : st;
}

/* Only called with Busy set. Keep the first failed unmap and all older
 * tokens; unmap is not retried in a loop and a failed token is never lost. */
static NTSTATUS Unwind(MOCHA_GPU_APERTURES *s)
{
    ULONG i = MochaGpuApertureCount;
    while (i != 0) {
        MOCHA_GPU_VIEW *v = &s->Views.Bar[--i];
        if (v->Base) {
            NTSTATUS st = s->Unmap(s->Handle, v->Base);
            if (st != STATUS_SUCCESS) { s->Phase = Drain; return Failed(st); }
            v->Base = NULL; v->Bytes = 0;
        }
    }
    s->Handle = NULL; s->Unmap = NULL; s->Phase = Empty;
    return STATUS_SUCCESS;
}

_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaGpuAcquireApertures(const DXGKRNL_INTERFACE *dxgk,
    PDEVICE_OBJECT addPdo, MOCHA_GPU_APERTURES *s)
{
    MOCHA_GPU_START_RESOURCES r;
    NTSTATUS st; ULONG i;
    if (!Object(s, sizeof(*s))) return STATUS_INVALID_PARAMETER;
    if (!IsEmpty(s)) return BAD_STATE;
    if (!Object(dxgk, PREFIX) || dxgk->Size < PREFIX ||
        dxgk->Version < DXGKDDI_INTERFACE_VERSION_VISTA || !dxgk->DxgkCbMapMemory ||
        !dxgk->DxgkCbUnmapMemory) return STATUS_INVALID_PARAMETER;
    s->Phase = Busy;
    st = MochaGpuCollectStartResources(dxgk, addPdo, &r);
    if (st != STATUS_SUCCESS) { s->Phase = Empty; return st; }
    s->Handle = dxgk->DeviceHandle; s->Unmap = dxgk->DxgkCbUnmapMemory;
    for (i = 0; i < MochaGpuApertureCount; ++i) {
        const MOCHA_GPU_RANGE *a = &r.Aperture[i];
        PVOID va = NULL;
        st = dxgk->DxgkCbMapMemory(s->Handle, a->Start, a->Length, FALSE, FALSE,
                                   MmNonCached, &va);
        if (st != STATUS_SUCCESS) {
            NTSTATUS cleanup = Unwind(s);
            return cleanup == STATUS_SUCCESS ? Failed(st) : cleanup;
        }
        s->Views.Bar[i].Base = va; s->Views.Bar[i].Bytes = va ? a->Length : 0;
        if (i != 0 && va == s->Views.Bar[0].Base) {
            /* Two physically distinct mappings reported the same token. Its
             * release multiplicity is unknowable: do not unmap it twice. */
            s->Phase = Quarantine; return BAD_INTERFACE;
        }
        if (!Window(va, a->Length) || (i != 0 && !Separate(s->Views.Bar[0].Base, va))) {
            NTSTATUS cleanup = Unwind(s); /* Only exact non-null tokens returned by dxgkrnl. */
            return cleanup == STATUS_SUCCESS ? BAD_INTERFACE : cleanup;
        }
    }
    s->Phase = Ready; return STATUS_SUCCESS;
}

_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaGpuGetApertureViews(const MOCHA_GPU_APERTURES *s, MOCHA_GPU_VIEWS *v)
{
    ULONG i;
    if (!Object(v, sizeof(*v))) return STATUS_INVALID_PARAMETER;
    if (Object(s, sizeof(*s)) && (ULONG_PTR)v <= (ULONG_PTR)s + (sizeof(*s) - 1) &&
        (ULONG_PTR)s <= (ULONG_PTR)v + (sizeof(*v) - 1)) return STATUS_INVALID_PARAMETER;
    for (i = 0; i < 2; ++i) { v->Bar[i].Base = NULL; v->Bar[i].Bytes = 0; }
    if (!Object(s, sizeof(*s))) return STATUS_INVALID_PARAMETER;
    if (s->Phase != Ready || !Owned(s, FALSE)) return BAD_STATE;
    for (i = 0; i < 2; ++i) { v->Bar[i].Base = s->Views.Bar[i].Base; v->Bar[i].Bytes = s->Views.Bar[i].Bytes; }
    return STATUS_SUCCESS;
}

_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaGpuReleaseApertures(MOCHA_GPU_APERTURES *s)
{
    if (!Object(s, sizeof(*s))) return STATUS_INVALID_PARAMETER;
    if (IsEmpty(s)) return STATUS_SUCCESS;
    if ((s->Phase != Ready && s->Phase != Drain) || !Owned(s, s->Phase == Drain)) return BAD_STATE;
    s->Phase = Busy;
    return Unwind(s);
}

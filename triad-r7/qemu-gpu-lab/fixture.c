/* QEMU test program only. No Windows service, device or hardware backend. */
#include "adapter.h"

#define W(s) L##s
#define TARGET W("ACPI\\MOCH0016")
#define A ((PDEVICE_OBJECT)(ULONG_PTR)0x12345000)
#define B ((PDEVICE_OBJECT)(ULONG_PTR)0x12346000)
#define T ((HANDLE)(ULONG_PTR)0x12347000)
#define TAG 'AGoM'
#define NEED(x) do { if (!(x)) return "FAIL at " STR(__LINE__) ": " #x "\n"; ++checks; } while (0)
#define S1(n) #n
#define STR(n) S1(n)

enum MODE { Regular, RootBus, NearId, Donor, ShortList, ShortEnum, MalformedTail,
            TooLarge, IdError, PendingEnum, MixedCase, EnumExtra };
static enum MODE mode;
static PDEVICE_OBJECT expected, infoPdo;
static PVOID infoContext;
static unsigned trace, cases, checks, failure, allocs, frees, refs[2], refCalls, derefCalls;
static unsigned noPool, infoFailure, validResource = 1;
static unsigned slotLive[2];
static struct SLOT_LAYOUT { ULONGLONG guard0, data[2], guard1; } slots[2];
static struct { CM_RESOURCE_LIST one; CM_PARTIAL_RESOURCE_DESCRIPTOR three[3]; } list;
C_ASSERT(sizeof(list) == 84);
static DXGKRNL_INTERFACE dxgk;
static MOCHA_GPU_START_RESOURCES out;
static char report[128];

static VOID fill(PVOID p, SIZE_T n, UCHAR c) {
    volatile UCHAR *v = p;
    while (n--) *v++ = c;
}
static BOOLEAN filled(const VOID *p, SIZE_T n, UCHAR c) {
    const volatile UCHAR *v = p;
    while (n--) if (*v++ != c) return FALSE;
    return TRUE;
}
static VOID copy(PVOID outp, const VOID *in, SIZE_T n) {
    volatile UCHAR *d = outp; const volatile UCHAR *s = in;
    while (n--) *d++ = *s++;
}
static VOID event(ULONG n) { trace = trace * 16 + n; }
static ULONG indexOf(PVOID p) {
    if (p == A) return 0;
    if (p == B) return 1;
    failure = 1; return 0;
}
/* Test link only. The production link uses the real ARM WDK import library. */
NTSTATUS TestGetProperty(PDEVICE_OBJECT p, DEVICE_REGISTRY_PROPERTY which,
                         ULONG cap, PVOID dst, PULONG returned) {
    const WCHAR *s; ULONG n, declared;
    if (p != expected || (p != A && p != B) || cap != 512 || !dst || !returned) {
        failure = 2; return STATUS_INVALID_PARAMETER;
    }
#define VALUE(literal) do { s = literal; declared = n = sizeof(literal); } while (0)
    if (which == DevicePropertyEnumeratorName) {
        event(1);
        if (mode == PendingEnum) return STATUS_PENDING;
        if (mode == RootBus) VALUE(L"ROOT");
        else if (mode == EnumExtra) VALUE(L"ACPI\0x");
        else if (mode == MixedCase) VALUE(L"aCpI");
        else VALUE(L"ACPI");
        if (mode == ShortEnum) n -= sizeof(WCHAR);
    } else if (which == DevicePropertyHardwareID) {
        event(2);
        if (mode == IdError) return STATUS_ACCESS_DENIED;
        if (mode == TooLarge) { *returned = 514; return STATUS_BUFFER_TOO_SMALL; }
        if (mode == NearId) VALUE(TARGET L"0\0");
        else if (mode == Donor) VALUE(L"ACPI\\NVDA0105\0");
        else if (mode == MalformedTail) VALUE(TARGET L"\0\0trailing\0");
        else if (mode == MixedCase) VALUE(L"ACPI\\VEN_MOCH&DEV_0016\0acpi\\moch0016\0");
        else VALUE(TARGET L"\0");
        if (mode == ShortList) n -= sizeof(WCHAR);
    } else { failure = 3; return STATUS_NOT_SUPPORTED; }
    copy(dst,s,n); *returned = declared;
    return STATUS_SUCCESS;
}
PVOID TestAllocate(POOL_TYPE pt, SIZE_T n, ULONG tag) {
    unsigned i; event(3);
    if (pt != NonPagedPoolNx || n != sizeof(PVOID) || tag != TAG) failure = 4;
    if (noPool) return NULL;
    for (i=0; i<2; ++i) if (!slotLive[i]) {
        slotLive[i] = 1; ++allocs;
        fill(&slots[i], sizeof(slots[i]), 0xa5);
        return slots[i].data;
    }
    return NULL;
}
VOID TestFree(PVOID ptr, ULONG tag) {
    unsigned i; event(7);
    for (i=0; i<2; ++i) if (ptr == slots[i].data && slotLive[i] && tag == TAG) {
        if (!filled(&slots[i].guard0, sizeof(slots[i].guard0), 0xa5) ||
            !filled((const UCHAR*)&slots[i] + FIELD_OFFSET(struct SLOT_LAYOUT, data) + sizeof(PVOID),
                    sizeof(slots[i]) - FIELD_OFFSET(struct SLOT_LAYOUT, data) - sizeof(PVOID), 0xa5)) failure = 5;
        slotLive[i] = 0; ++frees; fill(slots[i].data, sizeof(slots[i].data),0xa6); return;
    }
    failure = 6;
}
LONG_PTR TestReference(PVOID ptr) {
    event(4); if (ptr != expected) failure = 7;
    ++refCalls; return ++refs[indexOf(ptr)];
}
LONG_PTR TestDereference(PVOID ptr) {
    ULONG i = indexOf(ptr); event(6);
    if (ptr != expected || !refs[i]) failure = 8;
    ++derefCalls; return --refs[i];
}
/* Supply the same five link-time cells the audited production objects expect.
 * Type-check every replacement against the real kernel header declaration. */
__typeof__(&IoGetDeviceProperty) const __imp_IoGetDeviceProperty = TestGetProperty;
__typeof__(&ExAllocatePoolWithTag) const __imp_ExAllocatePoolWithTag = TestAllocate;
__typeof__(&ExFreePoolWithTag) const __imp_ExFreePoolWithTag = TestFree;
__typeof__(&ObfReferenceObject) const __imp_ObfReferenceObject = TestReference;
__typeof__(&ObfDereferenceObject) const __imp_ObfDereferenceObject = TestDereference;

static NTSTATUS APIENTRY info(HANDLE h, PDXGK_DEVICE_INFO i) {
    event(5);
    if (h != T || !i) { failure = 9; return STATUS_UNSUCCESSFUL; }
    if (infoFailure) return STATUS_ACCESS_DENIED;
    i->MiniportDeviceContext = infoContext;
    i->PhysicalDeviceObject = infoPdo;
    i->TranslatedResourceList = validResource ? &list.one : NULL;
    return STATUS_SUCCESS;
}
static VOID mem(CM_PARTIAL_RESOURCE_DESCRIPTOR *d, ULONG base) {
    d->Type = CmResourceTypeMemory; d->ShareDisposition = CmResourceShareDeviceExclusive;
    d->Flags = CM_RESOURCE_MEMORY_READ_WRITE; d->u.Memory.Start.LowPart = base;
    d->u.Memory.Length = 0x01000000;
}
static VOID irq(CM_PARTIAL_RESOURCE_DESCRIPTOR *d, ULONG vector) {
    d->Type = CmResourceTypeInterrupt; d->ShareDisposition = CmResourceShareDeviceExclusive;
    d->Flags = CM_RESOURCE_INTERRUPT_LEVEL_SENSITIVE; d->u.Interrupt.Level = 7;
    d->u.Interrupt.Vector = vector; d->u.Interrupt.Affinity = 3;
}
static VOID setup(void) {
    PCM_PARTIAL_RESOURCE_LIST l = &list.one.List[0].PartialResourceList;
    list.one.Count = 1; l->Version = 1; l->Revision = 1; l->Count = 4;
    irq(&l->PartialDescriptors[0], 0x46); mem(&list.three[0], 0x58000000);
    irq(&list.three[1], 0x48); mem(&list.three[2], 0x57000000);
    dxgk.Size = sizeof(dxgk); dxgk.Version = DXGKDDI_INTERFACE_VERSION;
    dxgk.DeviceHandle = T; dxgk.DxgkCbGetDeviceInformation = info;
}
static char *text(char *s, const char *in) { while (*in) *s++ = *in++; return s; }
static char *number(char *s, unsigned n) {
    char rev[10]; unsigned k = 0;
    do { rev[k++] = '0' + n%10; n /= 10; } while (n);
    while (k) *s++ = rev[--k]; return s;
}

const char *Run(void) {
    PVOID a = NULL, b = NULL, h; unsigned j; char *pos;
    static const struct { enum MODE m; NTSTATUS st; unsigned tr; } reject[] = {
        {RootBus,STATUS_NO_SUCH_DEVICE,1}, {NearId,STATUS_NO_SUCH_DEVICE,0x12},
        {Donor,STATUS_NO_SUCH_DEVICE,0x12}, {ShortEnum,STATUS_NO_SUCH_DEVICE,1},
        {ShortList,STATUS_NO_SUCH_DEVICE,0x12}, {MalformedTail,STATUS_NO_SUCH_DEVICE,0x12},
        {TooLarge,STATUS_BUFFER_TOO_SMALL,0x12}, {IdError,STATUS_ACCESS_DENIED,0x12},
        {PendingEnum,STATUS_UNSUCCESSFUL,1}, {EnumExtra,STATUS_NO_SUCH_DEVICE,1}
    };
    setup();
#define CALL(expr,status,order) do { trace = 0; ++cases; NEED((expr) == (status)); NEED(trace == (order)); NEED(!failure); } while (0)
    expected = A; h = (PVOID)(ULONG_PTR)1;
    CALL(MochaGpuAddDevice(NULL,&h), STATUS_INVALID_PARAMETER,0); NEED(!h);
    CALL(MochaGpuAddDevice(A,NULL), STATUS_INVALID_PARAMETER,0);
    CALL(MochaGpuRemoveDevice(NULL), STATUS_INVALID_PARAMETER,0);
    for (j=0;j<RTL_NUMBER_OF(reject);++j) {
        mode = reject[j].m; h = (PVOID)(ULONG_PTR)1;
        CALL(MochaGpuAddDevice(A,&h), reject[j].st, reject[j].tr);
        NEED(!h && !allocs && !refCalls);
    }
    mode = Regular; noPool = 1; h = (PVOID)(ULONG_PTR)1;
    CALL(MochaGpuAddDevice(A,&h),STATUS_INSUFFICIENT_RESOURCES,0x123);
    NEED(!h && !allocs && !refCalls);
    noPool = 0; mode = MixedCase;
    CALL(MochaGpuAddDevice(A,&a),STATUS_SUCCESS,0x1234);
    NEED(a && refs[0] == 1 && refs[1] == 0);
    mode = Regular; expected = B;
    CALL(MochaGpuAddDevice(B,&b),STATUS_SUCCESS,0x1234);
    NEED(a != b && b && refs[0] == 1 && refs[1] == 1);
    expected = A; infoPdo = A; infoContext = a;
    CALL(MochaGpuCollectAdapterAssignment(a,&dxgk,&out),STATUS_SUCCESS,0x512);
    NEED(out.Aperture[0].Start.LowPart == 0x57000000 && out.Aperture[0].DescriptorIndex == 3);
    NEED(out.Aperture[1].Start.LowPart == 0x58000000 && out.Aperture[1].DescriptorIndex == 1);
    NEED(out.Line[0].Vector == 0x46 && out.Line[1].Vector == 0x48);
    infoPdo = B;
    CALL(MochaGpuCollectAdapterAssignment(a,&dxgk,&out),STATUS_NO_SUCH_DEVICE,5);
    NEED(filled(&out,sizeof(out),0));
    expected = B; infoPdo = A; fill(&out,sizeof(out),0xcc);
    CALL(MochaGpuCollectAdapterAssignment(b,&dxgk,&out),STATUS_NO_SUCH_DEVICE,5);
    NEED(filled(&out,sizeof(out),0));
    infoPdo = B; infoContext = b;
    CALL(MochaGpuCollectAdapterAssignment(b,&dxgk,&out),STATUS_SUCCESS,0x512);
    mode = Donor;
    CALL(MochaGpuCollectAdapterAssignment(b,&dxgk,&out),STATUS_NO_SUCH_DEVICE,0x512);
    NEED(filled(&out,sizeof(out),0));
    mode = Regular; infoFailure = 1; fill(&out,sizeof(out),0xcc);
    CALL(MochaGpuCollectAdapterAssignment(b,&dxgk,&out),STATUS_ACCESS_DENIED,5);
    NEED(filled(&out,sizeof(out),0));
    infoFailure = 0; validResource = 0; fill(&out,sizeof(out),0xcc);
    CALL(MochaGpuCollectAdapterAssignment(b,&dxgk,&out),STATUS_DEVICE_CONFIGURATION_ERROR,0x512);
    NEED(filled(&out,sizeof(out),0));
    validResource = 1;
    CALL(MochaGpuCollectAdapterAssignment(NULL,&dxgk,&out),STATUS_INVALID_PARAMETER,0);
    fill(&out,sizeof(out),0xcc);
    CALL(MochaGpuCollectAdapterAssignment(b,NULL,&out),STATUS_INVALID_PARAMETER,0);
    NEED(filled(&out,sizeof(out),0));
    CALL(MochaGpuRemoveDevice(b),STATUS_SUCCESS,0x67);
    NEED(refs[0] == 1 && !refs[1] && !slotLive[1] && slotLive[0]);
    expected = A; infoPdo = A; infoContext = a;
    CALL(MochaGpuCollectAdapterAssignment(a,&dxgk,&out),STATUS_SUCCESS,0x512);
    CALL(MochaGpuRemoveDevice(a),STATUS_SUCCESS,0x67);
    NEED(!refs[0] && !refs[1] && !slotLive[0] && !slotLive[1]);
    NEED(refCalls == 2 && derefCalls == 2 && allocs == 2 && frees == 2);
    pos = text(report,"PASS calls="); pos = number(pos,cases);
    pos = text(pos," checks="); pos = number(pos,checks);
    pos = text(pos," allocations="); pos = number(pos,allocs);
    pos = text(pos," frees="); pos = number(pos,frees);
    pos = text(pos," references="); pos = number(pos,refCalls);
    pos = text(pos," dereferences="); pos = number(pos,derefCalls);
    *pos++ = '\n'; *pos = 0; return report;
}

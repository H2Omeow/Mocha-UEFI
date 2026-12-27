#include "lifecycle.h"

enum { Empty, Prepared, InD0 };
typedef struct {
    WDFWAITLOCK Lock;
    ULONG Phase, Low, High;
} RECORD;
typedef struct { RECORD State; MOCHA_HOST_ASSIGNMENT Data; } MOCHA_I2C5_HOST_RECORD;
typedef struct { RECORD State; MOCHA_CHILD_ASSIGNMENT Data; } MOCHA_I2C5_CHILD_RECORD;
WDF_DECLARE_CONTEXT_TYPE_WITH_NAME(MOCHA_I2C5_HOST_RECORD, GetHostRecord)
WDF_DECLARE_CONTEXT_TYPE_WITH_NAME(MOCHA_I2C5_CHILD_RECORD, GetChildRecord)

static RECORD *Record(WDFDEVICE device, ULONG role)
{
    if (device && role == MochaI2c5Host) {
        MOCHA_I2C5_HOST_RECORD *h = GetHostRecord(device);
        return h ? &h->State : NULL;
    }
    if (device && role == MochaI2c5Child) {
        MOCHA_I2C5_CHILD_RECORD *c = GetChildRecord(device);
        return c ? &c->State : NULL;
    }
    return NULL;
}

NTSTATUS MochaI2c5InitRecord(WDFDEVICE device, ULONG role)
{
    WDF_OBJECT_ATTRIBUTES attrs;
    WDFWAITLOCK lock = NULL;
    NTSTATUS s;
    RECORD *r;
    if (!device || (role != MochaI2c5Host && role != MochaI2c5Child)) return STATUS_INVALID_PARAMETER;
    r = Record(device, role);
    if (!r || r->Lock || r->Phase || r->Low || r->High) return STATUS_INVALID_DEVICE_STATE;
    WDF_OBJECT_ATTRIBUTES_INIT(&attrs);
    attrs.ParentObject = device;
    s = WdfWaitLockCreate(&attrs, &lock);
    if (s != STATUS_SUCCESS) return NT_SUCCESS(s) ? STATUS_INVALID_DEVICE_STATE : s;
    if (!lock) return STATUS_INVALID_DEVICE_STATE;
    r->Lock = lock;
    return STATUS_SUCCESS;
}

static NTSTATUS Enter(RECORD *r)
{
    NTSTATUS s;
    if (!r || !r->Lock) return STATUS_INVALID_DEVICE_STATE;
    s = WdfWaitLockAcquire(r->Lock, NULL);
    return (s != STATUS_SUCCESS && NT_SUCCESS(s)) ? STATUS_INVALID_DEVICE_STATE : s;
}

static void ClearHost(MOCHA_HOST_ASSIGNMENT *v)
{
    v->MemoryLow = v->MemoryHigh = v->Length = v->InterruptIndex = 0;
}

static void ClearChild(MOCHA_CHILD_ASSIGNMENT *v)
{
    v->IdLow = v->IdHigh = v->InterruptIndex = 0;
}

static void ForgetLocked(RECORD *r, ULONG role)
{
    r->Phase = Empty;
    if (role == MochaI2c5Host) ClearHost(&((MOCHA_I2C5_HOST_RECORD *)r)->Data);
    else ClearChild(&((MOCHA_I2C5_CHILD_RECORD *)r)->Data);
    /* Low/High belong to the object, not the assignment. */
}

static NTSTATUS Prepare(WDFDEVICE device, WDFCMRESLIST raw, WDFCMRESLIST translated, ULONG role)
{
    RECORD *r = Record(device, role);
    union { MOCHA_HOST_ASSIGNMENT Host; MOCHA_CHILD_ASSIGNMENT Child; } selected;
    NTSTATUS s = Enter(r);
    if (s != STATUS_SUCCESS) return s;
    s = r->Phase == Empty ? STATUS_SUCCESS : STATUS_INVALID_DEVICE_STATE;
    ForgetLocked(r, role);
    WdfWaitLockRelease(r->Lock);
    if (s != STATUS_SUCCESS) return s;

    /* KMDF serializes each device's PnP/power transitions. Observers can run
     * here, but see Empty, and no framework resource walk holds our lock. */
    s = role == MochaI2c5Host ? MochaI2c5CollectHost(raw, translated, &selected.Host) :
                                MochaI2c5CollectChild(raw, translated, &selected.Child);
    if (s != STATUS_SUCCESS) return s;
    s = Enter(r);
    if (s != STATUS_SUCCESS) return s;
    if (r->Phase != Empty) {
        ForgetLocked(r, role);
        s = STATUS_INVALID_DEVICE_STATE;
    } else {
        if (role == MochaI2c5Host) ((MOCHA_I2C5_HOST_RECORD *)r)->Data = selected.Host;
        else ((MOCHA_I2C5_CHILD_RECORD *)r)->Data = selected.Child;
        r->Phase = Prepared;
    }
    WdfWaitLockRelease(r->Lock);
    return s;
}

enum { PowerEnter, PowerExit, ReleaseAssignment };
static NTSTATUS Transition(WDFDEVICE device, ULONG role, ULONG event)
{
    RECORD *r = Record(device, role);
    NTSTATUS s = Enter(r);
    if (s != STATUS_SUCCESS) return s;
    if (event == ReleaseAssignment) {
        ForgetLocked(r, role);
    } else if (event == PowerExit) {
        if (r->Phase == InD0) r->Phase = Prepared;
    } else if (r->Phase != Prepared) {
        ForgetLocked(r, role);
        s = STATUS_INVALID_DEVICE_STATE;
    } else if (r->Low == MAXULONG && r->High == MAXULONG) {
        ForgetLocked(r, role);
        s = STATUS_INTEGER_OVERFLOW;
    } else {
        if (++r->Low == 0) ++r->High;
        r->Phase = InD0;
    }
    WdfWaitLockRelease(r->Lock);
    return s;
}

static EVT_WDF_DEVICE_PREPARE_HARDWARE HostPrepare, ChildPrepare;
static EVT_WDF_DEVICE_RELEASE_HARDWARE HostRelease, ChildRelease;
static EVT_WDF_DEVICE_D0_ENTRY HostEntry, ChildEntry;
static EVT_WDF_DEVICE_D0_EXIT HostExit, ChildExit;

static NTSTATUS HostPrepare(WDFDEVICE d, WDFCMRESLIST raw, WDFCMRESLIST tr)
{ return Prepare(d, raw, tr, MochaI2c5Host); }
static NTSTATUS ChildPrepare(WDFDEVICE d, WDFCMRESLIST raw, WDFCMRESLIST tr)
{ return Prepare(d, raw, tr, MochaI2c5Child); }
static NTSTATUS HostRelease(WDFDEVICE d, WDFCMRESLIST tr)
{ UNREFERENCED_PARAMETER(tr); return Transition(d, MochaI2c5Host, ReleaseAssignment); }
static NTSTATUS ChildRelease(WDFDEVICE d, WDFCMRESLIST tr)
{ UNREFERENCED_PARAMETER(tr); return Transition(d, MochaI2c5Child, ReleaseAssignment); }
static NTSTATUS HostEntry(WDFDEVICE d, WDF_POWER_DEVICE_STATE previous)
{ UNREFERENCED_PARAMETER(previous); return Transition(d, MochaI2c5Host, PowerEnter); }
static NTSTATUS ChildEntry(WDFDEVICE d, WDF_POWER_DEVICE_STATE previous)
{ UNREFERENCED_PARAMETER(previous); return Transition(d, MochaI2c5Child, PowerEnter); }
static NTSTATUS HostExit(WDFDEVICE d, WDF_POWER_DEVICE_STATE next)
{ UNREFERENCED_PARAMETER(next); return Transition(d, MochaI2c5Host, PowerExit); }
static NTSTATUS ChildExit(WDFDEVICE d, WDF_POWER_DEVICE_STATE next)
{ UNREFERENCED_PARAMETER(next); return Transition(d, MochaI2c5Child, PowerExit); }

static NTSTATUS Configure(WDF_PNPPOWER_EVENT_CALLBACKS *pnp, WDF_OBJECT_ATTRIBUTES *attrs, ULONG role)
{
    if (!pnp || !attrs || pnp->Size != sizeof(*pnp) || attrs->Size != sizeof(*attrs) ||
        pnp->EvtDevicePrepareHardware || pnp->EvtDeviceReleaseHardware || pnp->EvtDeviceD0Entry ||
        pnp->EvtDeviceD0Exit || attrs->ContextTypeInfo || attrs->ContextSizeOverride)
        return STATUS_INVALID_PARAMETER;
    if (role == MochaI2c5Host) {
        WDF_OBJECT_ATTRIBUTES_SET_CONTEXT_TYPE(attrs, MOCHA_I2C5_HOST_RECORD);
        pnp->EvtDevicePrepareHardware = HostPrepare;
        pnp->EvtDeviceReleaseHardware = HostRelease;
        pnp->EvtDeviceD0Entry = HostEntry;
        pnp->EvtDeviceD0Exit = HostExit;
    } else {
        WDF_OBJECT_ATTRIBUTES_SET_CONTEXT_TYPE(attrs, MOCHA_I2C5_CHILD_RECORD);
        pnp->EvtDevicePrepareHardware = ChildPrepare;
        pnp->EvtDeviceReleaseHardware = ChildRelease;
        pnp->EvtDeviceD0Entry = ChildEntry;
        pnp->EvtDeviceD0Exit = ChildExit;
    }
    return STATUS_SUCCESS;
}

NTSTATUS MochaI2c5ConfigureHost(WDF_PNPPOWER_EVENT_CALLBACKS *pnp, WDF_OBJECT_ATTRIBUTES *attrs)
{ return Configure(pnp, attrs, MochaI2c5Host); }
NTSTATUS MochaI2c5ConfigureChild(WDF_PNPPOWER_EVENT_CALLBACKS *pnp, WDF_OBJECT_ATTRIBUTES *attrs)
{ return Configure(pnp, attrs, MochaI2c5Child); }

NTSTATUS MochaI2c5GetCycle(WDFDEVICE device, ULONG role, MOCHA_I2C5_CYCLE *out)
{
    RECORD *r;
    NTSTATUS s;
    if (!out) return STATUS_INVALID_PARAMETER;
    out->Device = NULL;
    out->Role = out->Low = out->High = 0;
    if (!device || (role != MochaI2c5Host && role != MochaI2c5Child)) return STATUS_INVALID_PARAMETER;
    r = Record(device, role);
    s = Enter(r);
    if (s != STATUS_SUCCESS) return s;
    if (r->Phase != InD0) s = STATUS_INVALID_DEVICE_STATE;
    else { out->Device = device; out->Role = role; out->Low = r->Low; out->High = r->High; }
    WdfWaitLockRelease(r->Lock);
    return s;
}

static NTSTATUS CheckCycle(WDFDEVICE d, ULONG role, const MOCHA_I2C5_CYCLE *c, RECORD **record)
{
    RECORD *r;
    NTSTATUS s;
    if (!d || !c) return STATUS_INVALID_PARAMETER;
    r = Record(d, role);
    s = Enter(r);
    if (s != STATUS_SUCCESS) return s;
    if (r->Phase != InD0 || c->Device != d || c->Role != role || c->Low != r->Low || c->High != r->High) {
        WdfWaitLockRelease(r->Lock);
        return STATUS_INVALID_DEVICE_STATE;
    }
    *record = r; /* Retain this lock only through the immediate copy. */
    return STATUS_SUCCESS;
}

NTSTATUS MochaI2c5DescribeHost(WDFDEVICE d, const MOCHA_I2C5_CYCLE *c, MOCHA_HOST_ASSIGNMENT *out)
{
    RECORD *r;
    NTSTATUS s;
    if (!out) return STATUS_INVALID_PARAMETER;
    ClearHost(out);
    s = CheckCycle(d, MochaI2c5Host, c, &r);
    if (s == STATUS_SUCCESS) {
        *out = ((MOCHA_I2C5_HOST_RECORD *)r)->Data;
        WdfWaitLockRelease(r->Lock);
    }
    return s;
}

NTSTATUS MochaI2c5DescribeChild(WDFDEVICE d, const MOCHA_I2C5_CYCLE *c, MOCHA_CHILD_ASSIGNMENT *out)
{
    RECORD *r;
    NTSTATUS s;
    if (!out) return STATUS_INVALID_PARAMETER;
    ClearChild(out);
    s = CheckCycle(d, MochaI2c5Child, c, &r);
    if (s == STATUS_SUCCESS) {
        *out = ((MOCHA_I2C5_CHILD_RECORD *)r)->Data;
        WdfWaitLockRelease(r->Lock);
    }
    return s;
}

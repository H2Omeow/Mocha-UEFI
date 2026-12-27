#include "session.h"

typedef struct { MOCHA_SPB_SESSION *Session; unsigned Role; } MOCHA_SPB_ENDPOINT;
WDF_DECLARE_CONTEXT_TYPE_WITH_NAME(MOCHA_SPB_ENDPOINT, GetEndpoint)

MOCHA_SPB_SESSION *MochaSpbGetSession(WDFDEVICE device)
{
    MOCHA_SPB_ENDPOINT *e = device ? GetEndpoint(device) : NULL;
    return e ? e->Session : NULL;
}

NTSTATUS MochaSpbAttach(MOCHA_SPB_SESSION *s, WDFDEVICE device, unsigned role)
{
    WDF_OBJECT_ATTRIBUTES attrs;
    MOCHA_SPB_ENDPOINT *e = NULL;
    if (!s || !device || (role != MochaSpbChild && role != MochaSpbHost))
        return STATUS_INVALID_PARAMETER;
    WDF_OBJECT_ATTRIBUTES_INIT_CONTEXT_TYPE(&attrs, MOCHA_SPB_ENDPOINT);
    NTSTATUS status = STATUS_INVALID_DEVICE_STATE;
    MochaSpbLock(s);
    WDFDEVICE *slot = role == MochaSpbHost ? &s->Controller : &s->Child;
    if (!*slot && device != s->Controller && device != s->Child) {
        /* No cleanup callback is installed on this context. Allocate only after
         * admission, so a rejected role does not consume the device context. */
        status = WdfObjectAllocateContext(device, &attrs, (void **)&e);
        if (status == STATUS_SUCCESS) { *slot = device; e->Role = role; e->Session = s; }
        else if (NT_SUCCESS(status)) status = STATUS_INVALID_DEVICE_STATE;
    }
    MochaSpbUnlock(s);
    return status;
}

NTSTATUS MochaSpbConfigurePower(WDF_PNPPOWER_EVENT_CALLBACKS *pnp)
{
    if (!pnp || pnp->Size != sizeof(*pnp) || pnp->EvtDeviceD0Entry || pnp->EvtDeviceD0Exit)
        return STATUS_INVALID_PARAMETER;
    pnp->EvtDeviceD0Entry = MochaSpbD0Entry;
    pnp->EvtDeviceD0Exit = MochaSpbD0Exit;
    return STATUS_SUCCESS;
}

NTSTATUS MochaSpbD0Entry(WDFDEVICE device, WDF_POWER_DEVICE_STATE previous)
{
    MOCHA_SPB_ENDPOINT *e = device ? GetEndpoint(device) : NULL;
    (void)previous;
    if (!e || !e->Session) return STATUS_INVALID_DEVICE_STATE;
    MochaSpbLock(e->Session);
    e->Session->InD0 |= e->Role;
    MochaSpbUnlock(e->Session);
    return STATUS_SUCCESS;
}

NTSTATUS MochaSpbD0Exit(WDFDEVICE device, WDF_POWER_DEVICE_STATE next)
{
    MOCHA_SPB_ENDPOINT *e = device ? GetEndpoint(device) : NULL;
    (void)next;
    if (!e || !e->Session) return STATUS_INVALID_DEVICE_STATE;
    MOCHA_SPB_SESSION *s = e->Session;
    MOCHA_PMIC_REQUEST retiring;
    MochaSpbLock(s);
    s->InD0 &= ~e->Role;
    if (s->Stopping) {
        MochaSpbUnlock(s);
        KeWaitForSingleObject(&s->Stopped, Executive, KernelMode, FALSE, NULL);
        return STATUS_SUCCESS;
    }
    if (!s->Ticket.Client) { MochaSpbUnlock(s); return STATUS_SUCCESS; }
    retiring = s->Ticket;
    MochaPmicSeal(&s->Power, &retiring);
    s->Stopping = 1;
    KeClearEvent(&s->Stopped);
    RtlZeroMemory(&s->Ticket, sizeof(s->Ticket));
    s->Target = NULL;
    s->File = NULL;
    MochaSpbUnlock(s);
    /* Only this exit owns the sealed epoch. Drop occurs outside both locks,
     * after the sampler has unpinned AND closed. A timeout cannot release it. */
    int result;
    do { result = MochaPmicDrain(&s->Power, &retiring, PmicMaxDrainMs); }
    while (result == PmicDrainPending);
    MochaSpbLock(s);
    s->Stopping = 0;
    KeSetEvent(&s->Stopped, IO_NO_INCREMENT, FALSE);
    MochaSpbUnlock(s);
    return result == PmicDrained ? STATUS_SUCCESS : STATUS_INVALID_DEVICE_STATE;
}

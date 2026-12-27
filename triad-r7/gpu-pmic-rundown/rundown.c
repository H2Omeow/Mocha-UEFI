#include "rundown.h"

enum { Empty, Live, Sealed, Draining, Dropping };

static int same(const MOCHA_PMIC_REQUEST *a, const MOCHA_PMIC_REQUEST *b)
{
    return a->Client == b->Client && a->Controller == b->Controller &&
           a->EpochLow == b->EpochLow && a->EpochHigh == b->EpochHigh;
}

static int eligible(const MOCHA_PMIC_BINDING *b)
{
    /* Exact candidate _CRS item (not a Resource Hub query result). */
    static const unsigned char wire[PmicRouteBytes] = {
        0x8e,0x19,0,2,0,1,2,0,0,1,6,0,0x80,0x1a,6,0,0x58,0,
        0x5c,'_','S','B','.','I','2','C','5',0
    };
    if (!b || !b->Current.Client || !b->Current.Controller ||
        b->Current.Client == b->Current.Controller || b->Current.EpochLow ||
        b->Current.EpochHigh || !b->Translated || !(b->IdLow | b->IdHigh) ||
        b->ControllerBase != SmpsBusBase || b->ControllerLength != 0x100 ||
        b->RegisterBytes != SmpsRegisterBytes || !b->Descriptor ||
        b->DescriptorBytes != sizeof(wire)) return 0;
    for (unsigned i = 0; i < sizeof(wire); ++i)
        if (b->Descriptor[i] != wire[i]) return 0;
    return 1;
}

void MochaPmicRundownInit(MOCHA_PMIC_RUNDOWN *s)
{
    RtlZeroMemory(s, sizeof(*s));
    ExInitializeFastMutex(&s->Guard);
    KeInitializeEvent(&s->Idle, NotificationEvent, TRUE);
}

int MochaPmicPublish(MOCHA_PMIC_RUNDOWN *s, const MOCHA_PMIC_BINDING *b,
                     MOCHA_PMIC_DROP drop, void *cookie, MOCHA_PMIC_REQUEST *ticket)
{
    if (!s || !drop || !ticket || !eligible(b)) return 0;
    ExAcquireFastMutex(&s->Guard);
    if (s->Phase != Empty || (s->High == ~0u && s->Low == ~0u)) {
        ExReleaseFastMutex(&s->Guard);
        return 0;
    }
    if (++s->Low == 0) ++s->High;
    s->Active = *b;
    for (unsigned i = 0; i < sizeof(s->Wire); ++i) s->Wire[i] = b->Descriptor[i];
    s->Active.Descriptor = s->Wire;
    s->Active.Current.EpochHigh = s->High;
    s->Active.Current.EpochLow = s->Low;
    s->Drop = drop;
    s->DropCookie = cookie;
    *ticket = s->Active.Current;
    s->Phase = Live;
    ExReleaseFastMutex(&s->Guard);
    return 1;
}

int MochaPmicPinBinding(void *cookie, MOCHA_PMIC_BINDING *b)
{
    MOCHA_PMIC_HOLD *call = cookie;
    if (!call || !call->State || !b) return 0;
    MOCHA_PMIC_RUNDOWN *s = call->State;
    ExAcquireFastMutex(&s->Guard);
    if (s->Phase != Live || s->Holder) {
        ExReleaseFastMutex(&s->Guard);
        return 0;
    }
    s->Holder = call;
    KeClearEvent(&s->Idle);
    *b = s->Active;
    ExReleaseFastMutex(&s->Guard);
    return 1;
}

void MochaPmicUnpinBinding(void *cookie)
{
    MOCHA_PMIC_HOLD *call = cookie;
    if (!call || !call->State) return;
    MOCHA_PMIC_RUNDOWN *s = call->State;
    ExAcquireFastMutex(&s->Guard);
    if (s->Holder == call) {
        s->Holder = 0;
        KeSetEvent(&s->Idle, IO_NO_INCREMENT, FALSE);
    }
    ExReleaseFastMutex(&s->Guard);
}

int MochaPmicSeal(MOCHA_PMIC_RUNDOWN *s, const MOCHA_PMIC_REQUEST *ticket)
{
    int ok = 0;
    if (!s || !ticket) return 0;
    ExAcquireFastMutex(&s->Guard);
    if ((s->Phase == Live || s->Phase == Sealed || s->Phase == Draining) &&
        same(ticket, &s->Active.Current)) {
        if (s->Phase == Live) s->Phase = Sealed;
        ok = 1;
    }
    ExReleaseFastMutex(&s->Guard);
    return ok;
}

int MochaPmicDrain(MOCHA_PMIC_RUNDOWN *s, const MOCHA_PMIC_REQUEST *ticket, unsigned budget_ms)
{
    MOCHA_PMIC_DROP drop;
    MOCHA_PMIC_REQUEST retired;
    void *cookie;
    if (!s || !ticket || budget_ms > PmicMaxDrainMs) return PmicDrainRefused;
    ExAcquireFastMutex(&s->Guard);
    if (s->Phase != Sealed || !same(ticket, &s->Active.Current)) {
        ExReleaseFastMutex(&s->Guard);
        return PmicDrainRefused;
    }
    s->Phase = Draining; /* Only this drainer may wait or call Drop. */
    if (s->Holder) {
        NTSTATUS status = STATUS_TIMEOUT;
        if (budget_ms) {
            LARGE_INTEGER timeout;
            timeout.QuadPart = -10000LL * budget_ms;
            ExReleaseFastMutex(&s->Guard);
            status = KeWaitForSingleObject(&s->Idle, Executive, KernelMode, FALSE, &timeout);
            ExAcquireFastMutex(&s->Guard);
        }
        /* STATUS_TIMEOUT also satisfies NT_SUCCESS. Do not discard the hold. */
        if (status != STATUS_SUCCESS || s->Holder) {
            s->Phase = Sealed;
            ExReleaseFastMutex(&s->Guard);
            return PmicDrainPending;
        }
    }
    retired = s->Active.Current;
    drop = s->Drop;
    cookie = s->DropCookie;
    s->Phase = Dropping;
    s->Drop = 0;
    s->DropCookie = 0;
    RtlZeroMemory(&s->Active, sizeof(s->Active));
    RtlZeroMemory(s->Wire, sizeof(s->Wire));
    ExReleaseFastMutex(&s->Guard);
    drop(cookie, &retired); /* PASSIVE_LEVEL, outside the lock, never after republish. */
    ExAcquireFastMutex(&s->Guard);
    s->Phase = Empty;
    ExReleaseFastMutex(&s->Guard);
    return PmicDrained;
}

#include "session.h"

void MochaSpbSessionInit(MOCHA_SPB_SESSION *s)
{
    RtlZeroMemory(s, sizeof(*s));
    MochaPmicRundownInit(&s->Power);
    KeInitializeMutex(&s->Guard, 0);
    KeInitializeEvent(&s->Stopped, NotificationEvent, TRUE);
}

int MochaSpbPublish(MOCHA_SPB_SESSION *s, const MOCHA_PMIC_BINDING *b,
                    MOCHA_PMIC_DROP drop, void *cookie, MOCHA_PMIC_REQUEST *ticket)
{
    int ok = 0;
    if (!s || !b || !ticket) return 0;
    MochaSpbLock(s);
    if (s->InD0 == (MochaSpbChild | MochaSpbHost) && !s->Stopping && !s->Ticket.Client &&
        s->Child == b->Current.Client && s->Controller == b->Current.Controller &&
        MochaPmicPublish(&s->Power, b, drop, cookie, ticket)) {
        s->Ticket = *ticket;
        s->IdLow = b->IdLow;
        s->IdHigh = b->IdHigh;
        ok = 1;
    }
    MochaSpbUnlock(s);
    return ok;
}

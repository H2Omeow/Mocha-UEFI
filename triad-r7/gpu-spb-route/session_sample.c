#include "session.h"

typedef struct { MOCHA_SPB_SESSION *Session; PFILE_OBJECT Held; } FILE_LEASE;

static int pin_file(void *cookie, const MOCHA_PMIC_REQUEST *r, PFILE_OBJECT opened, PFILE_OBJECT *out)
{
    FILE_LEASE *lease = cookie;
    MOCHA_SPB_SESSION *s = lease->Session;
    MochaSpbLock(s);
    if (r->Client == s->Ticket.Client && r->Controller == s->Ticket.Controller &&
        r->EpochLow == s->Ticket.EpochLow && r->EpochHigh == s->Ticket.EpochHigh &&
        s->Target && opened && s->File == opened) {
        /* The client owns this live open through Unpin. Never increment a
         * weak pointer whose final close could already be in progress. */
        ObReferenceObject(opened);
        lease->Held = *out = s->File;
    }
    MochaSpbUnlock(s);
    return lease->Held != NULL;
}

static void unpin_file(void *cookie)
{
    FILE_LEASE *lease = cookie;
    PFILE_OBJECT file = lease->Held;
    lease->Held = NULL;
    ObDereferenceObject(file);
}

int MochaPmicSampleSession(MOCHA_SPB_SESSION *s, const MOCHA_PMIC_REQUEST *request,
                           MOCHA_SMPS45_VIEW *out)
{
    static const MOCHA_PMIC_OWNER owner = { MochaPmicPinBinding, MochaPmicUnpinBinding };
    static const MOCHA_CONNECTED_FILE connected = { pin_file, unpin_file };
    MOCHA_PMIC_HOLD hold = { s ? &s->Power : NULL };
    FILE_LEASE lease = { s, NULL };
    return MochaPmicSampleRouted(s ? &owner : NULL, &hold, request, &connected, &lease, out);
}

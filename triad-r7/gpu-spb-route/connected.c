#include "session.h"

/* The checked 15035 provider supplies a NUL-terminated 16-digit hex tag.
 * Use it to select the assigned connection. It cannot identify this open. */
static int connection_id(const WCHAR *tag, unsigned *low, unsigned *high)
{
    unsigned words[2] = {0};
    if (!tag) return 0;
    for (unsigned i = 0; i < 16; ++i) {
        unsigned ch = tag[i], digit;
        if (ch >= '0' && ch <= '9') digit = ch - '0';
        else if (ch >= 'a' && ch <= 'f') digit = ch - 'a' + 10;
        else if (ch >= 'A' && ch <= 'F') digit = ch - 'A' + 10;
        else return 0;
        words[i / 8] = (words[i / 8] << 4) | digit;
    }
    if (tag[16]) return 0;
    *high = words[0]; *low = words[1];
    return 1;
}

static EVT_SPB_TARGET_CONNECT Connect;
static EVT_SPB_TARGET_DISCONNECT Disconnect;
static NTSTATUS Connect(WDFDEVICE device, SPBTARGET target)
{
    MOCHA_SPB_SESSION *s = MochaSpbGetSession(device);
    SPB_CONNECTION_PARAMETERS p;
    unsigned low, high;
    PFILE_OBJECT file = NULL;
    if (!s || device != s->Controller || !target) return STATUS_INVALID_PARAMETER;
    /* Snapshot before framework calls. A connect delayed across power cycles
     * must not publish into the replacement epoch. */
    MochaSpbLock(s);
    MOCHA_PMIC_REQUEST when = s->Ticket;
    unsigned id_low = s->IdLow, id_high = s->IdHigh;
    MochaSpbUnlock(s);
    if (!when.Client) return STATUS_SUCCESS;
    SPB_CONNECTION_PARAMETERS_INIT(&p);
    SpbTargetGetConnectionParameters(target, &p);
    if (!connection_id(p.ConnectionTag, &low, &high) || low != id_low || high != id_high)
        return STATUS_SUCCESS;
    NTSTATUS status = MochaI2c5ReferenceFile(s->Controller, device, target, &file);
    if (status != STATUS_SUCCESS) return status;
    MochaSpbLock(s);
    if (s->Ticket.Client && s->Ticket.EpochLow == when.EpochLow && s->Ticket.EpochHigh == when.EpochHigh) {
        if (s->Target) status = STATUS_SHARING_VIOLATION;
        else { s->Target = target; s->File = file; }
    }
    MochaSpbUnlock(s);
    /* The provider owns its target throughout this callback. Keeping this
     * reference until Disconnect would prevent final file close on 15035. */
    MochaI2c5DereferenceFile(file);
    return status;
}

static void Disconnect(WDFDEVICE device, SPBTARGET target)
{
    MOCHA_SPB_SESSION *s = MochaSpbGetSession(device);
    if (!s || device != s->Controller || !target) return;
    MochaSpbLock(s);
    if (s->Target == target) { s->Target = NULL; s->File = NULL; }
    MochaSpbUnlock(s);
}

NTSTATUS MochaSpbConfigureTargets(SPB_CONTROLLER_CONFIG *config)
{
    if (!config || config->Size != sizeof(*config) || config->EvtSpbTargetConnect || config->EvtSpbTargetDisconnect)
        return STATUS_INVALID_PARAMETER;
    config->EvtSpbTargetConnect = Connect;
    config->EvtSpbTargetDisconnect = Disconnect;
    return STATUS_SUCCESS;
}

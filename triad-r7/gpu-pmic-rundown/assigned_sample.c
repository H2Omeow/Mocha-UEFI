#include "rundown.h"

int MochaPmicRundownSample(MOCHA_PMIC_RUNDOWN *s, const MOCHA_PMIC_REQUEST *request,
                           MOCHA_SMPS45_VIEW *out)
{
    static const MOCHA_PMIC_OWNER owner = { MochaPmicPinBinding, MochaPmicUnpinBinding };
    MOCHA_PMIC_HOLD call = { s };
    return MochaPmicSampleAssigned(s ? &owner : 0, &call, request, out);
}

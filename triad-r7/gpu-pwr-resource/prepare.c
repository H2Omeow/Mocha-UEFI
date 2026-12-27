#include "prepare.h"

NTSTATUS MochaPwrCollectAssigned(WDFCMRESLIST raw, WDFCMRESLIST translated, MOCHA_PWR_RANGE *out)
{
    PCM_PARTIAL_RESOURCE_DESCRIPTOR before, after;
    if (!out) return STATUS_INVALID_PARAMETER;
    out->Low = out->High = out->Length = 0;
    if (!raw || !translated || raw == translated) return STATUS_INVALID_PARAMETER;
    if (WdfCmResourceListGetCount(raw) != 1 || WdfCmResourceListGetCount(translated) != 1)
        return STATUS_DEVICE_CONFIGURATION_ERROR;
    before = WdfCmResourceListGetDescriptor(raw, 0);
    if (!before) return STATUS_DEVICE_CONFIGURATION_ERROR;
    after = WdfCmResourceListGetDescriptor(translated, 0);
    return MochaPwrSelect(before, 1, after, 1, out);
}

#include "resource.h"

#define OUT5_RAW 0x6000667cul
C_ASSERT(sizeof(MOCHA_PWR_RANGE) == 12);
C_ASSERT(sizeof(CM_PARTIAL_RESOURCE_DESCRIPTOR) == 16);

static BOOLEAN Word(const CM_PARTIAL_RESOURCE_DESCRIPTOR *d)
{
    return d && d->Type == CmResourceTypeMemory &&
        d->ShareDisposition == CmResourceShareDeviceExclusive &&
        d->Flags == CM_RESOURCE_MEMORY_READ_ONLY && d->u.Memory.Length == sizeof(ULONG);
}

NTSTATUS MochaPwrSelect(const CM_PARTIAL_RESOURCE_DESCRIPTOR *raw, ULONG rawCount,
                        const CM_PARTIAL_RESOURCE_DESCRIPTOR *translated, ULONG translatedCount,
                        MOCHA_PWR_RANGE *out)
{
    if (!out) return STATUS_INVALID_PARAMETER;
    out->Low = out->High = out->Length = 0;
    if (rawCount != 1 || translatedCount != 1 || !Word(raw) || !Word(translated))
        return STATUS_DEVICE_CONFIGURATION_ERROR;
    if (raw->u.Memory.Start.HighPart != 0 || raw->u.Memory.Start.LowPart != OUT5_RAW)
        return STATUS_DEVICE_CONFIGURATION_ERROR;
    /* Four-byte alignment plus a nonnegative high half also bounds the last byte. */
    if (translated->u.Memory.Start.HighPart < 0 || (translated->u.Memory.Start.LowPart & 3ul) ||
        !(translated->u.Memory.Start.LowPart | (ULONG)translated->u.Memory.Start.HighPart))
        return STATUS_DEVICE_CONFIGURATION_ERROR;
    out->Low = translated->u.Memory.Start.LowPart;
    out->High = (ULONG)translated->u.Memory.Start.HighPart;
    out->Length = translated->u.Memory.Length;
    return STATUS_SUCCESS;
}

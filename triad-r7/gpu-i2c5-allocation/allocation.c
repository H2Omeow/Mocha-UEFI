#include "allocation.h"

enum { HostGsi = 85, ChildGsi = 118, WindowBytes = 0x100 };
#define HOST_BUS_BASE 0x7000d000LL

typedef const CM_PARTIAL_RESOURCE_DESCRIPTOR *DESC;
typedef struct {
    DESC RawData, TranslatedData;
    ULONG InterruptIndex;
} PAIR;

static BOOLEAN Line(DESC raw, DESC translated, ULONG gsi)
{
    /* Test the bus line only in the raw domain. The HAL translates the vector,
     * level and affinity. No inference about the electrical polarity here. */
    return raw->ShareDisposition == CmResourceShareDeviceExclusive &&
        translated->ShareDisposition == CmResourceShareDeviceExclusive &&
        raw->Flags == CM_RESOURCE_INTERRUPT_LEVEL_SENSITIVE &&
        translated->Flags == CM_RESOURCE_INTERRUPT_LEVEL_SENSITIVE &&
        raw->u.Interrupt.Vector == gsi && translated->u.Interrupt.Vector != 0 &&
        translated->u.Interrupt.Level != 0 && translated->u.Interrupt.Affinity != 0;
}

static NTSTATUS SelectPair(WDFCMRESLIST raw, WDFCMRESLIST translated, UCHAR dataType,
                           ULONG gsi, PAIR *pair)
{
    BOOLEAN haveLine = FALSE;
    if (!raw || !translated || raw == translated) return STATUS_INVALID_PARAMETER;
    if (WdfCmResourceListGetCount(raw) != 2 || WdfCmResourceListGetCount(translated) != 2)
        return STATUS_DEVICE_CONFIGURATION_ERROR;
    pair->RawData = NULL;
    for (ULONG i = 0; i < 2; ++i) {
        DESC a = WdfCmResourceListGetDescriptor(raw, i);
        if (!a) return STATUS_DEVICE_CONFIGURATION_ERROR;
        DESC b = WdfCmResourceListGetDescriptor(translated, i);
        if (!b || a->Type != b->Type) return STATUS_DEVICE_CONFIGURATION_ERROR;
        if (a->Type == CmResourceTypeInterrupt) {
            if (haveLine || !Line(a, b, gsi)) return STATUS_DEVICE_CONFIGURATION_ERROR;
            haveLine = TRUE;
            pair->InterruptIndex = i;
        } else if (a->Type == dataType && !pair->RawData) {
            pair->RawData = a;
            pair->TranslatedData = b;
        } else return STATUS_DEVICE_CONFIGURATION_ERROR;
    }
    return haveLine && pair->RawData ? STATUS_SUCCESS : STATUS_DEVICE_CONFIGURATION_ERROR;
}

static BOOLEAN Window(DESC d)
{
    return d->ShareDisposition == CmResourceShareDeviceExclusive &&
        d->Flags == CM_RESOURCE_MEMORY_READ_WRITE && d->u.Memory.Length == WindowBytes;
}

NTSTATUS MochaI2c5CollectHost(WDFCMRESLIST raw, WDFCMRESLIST translated, MOCHA_HOST_ASSIGNMENT *out)
{
    PAIR pair;
    NTSTATUS status;
    if (!out) return STATUS_INVALID_PARAMETER;
    out->MemoryLow = out->MemoryHigh = out->Length = out->InterruptIndex = 0;
    status = SelectPair(raw, translated, CmResourceTypeMemory, HostGsi, &pair);
    if (status != STATUS_SUCCESS) return status;
    DESC a = pair.RawData, b = pair.TranslatedData;
    if (!Window(a) || !Window(b) || a->u.Memory.Start.QuadPart != HOST_BUS_BASE ||
        b->u.Memory.Start.QuadPart <= 0 || (b->u.Memory.Start.LowPart & 3u) ||
        b->u.Memory.Start.QuadPart > MAXLONGLONG - (WindowBytes - 1))
        return STATUS_DEVICE_CONFIGURATION_ERROR;
    out->MemoryLow = b->u.Memory.Start.LowPart;
    out->MemoryHigh = (ULONG)b->u.Memory.Start.HighPart;
    out->Length = b->u.Memory.Length;
    out->InterruptIndex = pair.InterruptIndex;
    return STATUS_SUCCESS;
}

static BOOLEAN SerialI2c(DESC d)
{
    return d->u.Connection.Class == CM_RESOURCE_CONNECTION_CLASS_SERIAL &&
        d->u.Connection.Type == CM_RESOURCE_CONNECTION_TYPE_SERIAL_I2C;
}

NTSTATUS MochaI2c5CollectChild(WDFCMRESLIST raw, WDFCMRESLIST translated, MOCHA_CHILD_ASSIGNMENT *out)
{
    PAIR pair;
    NTSTATUS status;
    if (!out) return STATUS_INVALID_PARAMETER;
    out->IdLow = out->IdHigh = out->InterruptIndex = 0;
    status = SelectPair(raw, translated, CmResourceTypeConnection, ChildGsi, &pair);
    if (status != STATUS_SUCCESS) return status;
    DESC a = pair.RawData, b = pair.TranslatedData;
    /* Deliberately narrow: reject a differing pair, never substitute an I2C
     * slave address for a Resource Hub ID. The ID does not identify the chip. */
    if (!SerialI2c(a) || !SerialI2c(b) ||
        !(b->u.Connection.IdLowPart | b->u.Connection.IdHighPart) ||
        a->u.Connection.IdLowPart != b->u.Connection.IdLowPart ||
        a->u.Connection.IdHighPart != b->u.Connection.IdHighPart)
        return STATUS_DEVICE_CONFIGURATION_ERROR;
    out->IdLow = b->u.Connection.IdLowPart;
    out->IdHigh = b->u.Connection.IdHighPart;
    out->InterruptIndex = pair.InterruptIndex;
    return STATUS_SUCCESS;
}

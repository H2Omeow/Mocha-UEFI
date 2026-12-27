#ifndef MOCHA_I2C5_ALLOCATION_H
#define MOCHA_I2C5_ALLOCATION_H
#include <ntddk.h>
#include <wdf.h>

typedef struct {
    ULONG MemoryLow, MemoryHigh, Length, InterruptIndex;
} MOCHA_HOST_ASSIGNMENT;

typedef struct {
    ULONG IdLow, IdHigh, InterruptIndex;
} MOCHA_CHILD_ASSIGNMENT;

/* Each call consumes the two lists of ONE bound device's EvtDevicePrepareHardware.
 * Output is private, non-aliasing storage. Keep values only for this assignment;
 * clear them on failure/release. InterruptIndex indexes this pair of lists, not a GSI.
 * No mapping, target open, IRQ connection, power reference or cross-device binding. */
_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaI2c5CollectHost(WDFCMRESLIST raw, WDFCMRESLIST translated, MOCHA_HOST_ASSIGNMENT *out);
_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaI2c5CollectChild(WDFCMRESLIST raw, WDFCMRESLIST translated, MOCHA_CHILD_ASSIGNMENT *out);
#endif

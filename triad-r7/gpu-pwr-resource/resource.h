#ifndef MOCHA_PWR_RESOURCE_H
#define MOCHA_PWR_RESOURCE_H
#include <ntddk.h>

typedef struct { ULONG Low, High, Length; } MOCHA_PWR_RANGE;

/* Typed, aligned OS descriptors and a separate writable output. Both lists must
 * belong to this board function's current PrepareHardware callback. Success is
 * metadata only: it does not authenticate the caller or authorize a mapping. */
NTSTATUS MochaPwrSelect(const CM_PARTIAL_RESOURCE_DESCRIPTOR *raw, ULONG rawCount,
                        const CM_PARTIAL_RESOURCE_DESCRIPTOR *translated, ULONG translatedCount,
                        MOCHA_PWR_RANGE *out);
#endif

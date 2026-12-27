/* Compile-only witness for the ARM32 bytes used by replay.py. Not linked. */
#include "resource.h"

#define OFFSET(type, member) __builtin_offsetof(type, member)
#define ULONG_MEMBER(member) _Generic(((MOCHA_PWR_RANGE *)0)->member, ULONG: 1, default: 0)

typedef NTSTATUS (*SELECT_ABI)(const CM_PARTIAL_RESOURCE_DESCRIPTOR *, ULONG,
                               const CM_PARTIAL_RESOURCE_DESCRIPTOR *, ULONG, MOCHA_PWR_RANGE *);
_Static_assert(_Generic(&MochaPwrSelect, SELECT_ABI: 1, default: 0), "selector prototype");
_Static_assert(sizeof(void *) == 4 && sizeof(ULONG) == 4 && sizeof(NTSTATUS) == 4,
               "ARMNT scalar ABI");
_Static_assert(sizeof(CM_PARTIAL_RESOURCE_DESCRIPTOR) == 16 &&
               _Alignof(CM_PARTIAL_RESOURCE_DESCRIPTOR) == 4, "descriptor extent/alignment");
_Static_assert(OFFSET(CM_PARTIAL_RESOURCE_DESCRIPTOR, Type) == 0 &&
               OFFSET(CM_PARTIAL_RESOURCE_DESCRIPTOR, ShareDisposition) == 1 &&
               OFFSET(CM_PARTIAL_RESOURCE_DESCRIPTOR, Flags) == 2 &&
               OFFSET(CM_PARTIAL_RESOURCE_DESCRIPTOR, u.Memory.Start.LowPart) == 4 &&
               OFFSET(CM_PARTIAL_RESOURCE_DESCRIPTOR, u.Memory.Start.HighPart) == 8 &&
               OFFSET(CM_PARTIAL_RESOURCE_DESCRIPTOR, u.Memory.Length) == 12, "descriptor members");
_Static_assert(CmResourceTypeMemory == 3 && CmResourceShareDeviceExclusive == 1 &&
               CM_RESOURCE_MEMORY_READ_ONLY == 1, "standard read-only exclusive memory");
_Static_assert(sizeof(MOCHA_PWR_RANGE) == 12 && _Alignof(MOCHA_PWR_RANGE) == 4 &&
               OFFSET(MOCHA_PWR_RANGE, Low) == 0 && OFFSET(MOCHA_PWR_RANGE, High) == 4 &&
               OFFSET(MOCHA_PWR_RANGE, Length) == 8 &&
               ULONG_MEMBER(Low) && ULONG_MEMBER(High) && ULONG_MEMBER(Length), "result ABI");

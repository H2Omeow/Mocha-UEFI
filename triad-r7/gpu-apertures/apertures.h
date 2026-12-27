#ifndef MOCHA_GPU_APERTURES_H
#define MOCHA_GPU_APERTURES_H

#include "../gpu-start-resources/start_resources.h"

typedef struct {
    PVOID Base;
    ULONG Bytes;
} MOCHA_GPU_VIEW;

typedef struct {
    MOCHA_GPU_VIEW Bar[MochaGpuApertureCount];
} MOCHA_GPU_VIEWS;

/* Private adapter storage. Start zero-filled, do not copy, forge or reset a
 * nonempty owner. The caller serializes all operations and owns adapter/PDO,
 * assignment, power and callback lifetimes until release completes. */
typedef struct {
    ULONG Phase;
    HANDLE Handle;
    DXGKCB_UNMAP_MEMORY Unmap;
    MOCHA_GPU_VIEWS Views;
} MOCHA_GPU_APERTURES;

_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaGpuAcquireApertures(const DXGKRNL_INTERFACE *Dxgk,
    PDEVICE_OBJECT AddPdo, MOCHA_GPU_APERTURES *Owner);

/* No new mapping. Successful views are borrowed only until release begins;
 * they are not a power lease or a license to issue arbitrary register I/O. */
_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaGpuGetApertureViews(const MOCHA_GPU_APERTURES *Owner,
    MOCHA_GPU_VIEWS *Out);

/* When a normal unmap fails keep Owner alive and retry at PASSIVE_LEVEL with
 * the same live dxgkrnl handle. Release is idempotent on an empty owner. */
_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaGpuReleaseApertures(MOCHA_GPU_APERTURES *Owner);

#endif

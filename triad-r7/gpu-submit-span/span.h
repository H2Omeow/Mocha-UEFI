#ifndef MOCHA_SUBMIT_SPAN_H
#define MOCHA_SUBMIT_SPAN_H

#include <ntddk.h>
#include <dispmprt.h>
#include "../gpu-gpfifo/gpfifo.h"

/* Private driver records, never supplied by the user or derived from the
 * public packet. The caller holds the mapping and context live across use.
 * Lease identifies this backing+mapping lifetime; never recycle it while a
 * request can refer to the old mapping (including across resets/rebinds). */
typedef struct {
    HANDLE Adapter;
    HANDLE Context;
    ULONGLONG Lease;
} MOCHA_SUBMIT_SCOPE;

typedef struct {
    MOCHA_SUBMIT_SCOPE Owner;
    UINT SegmentId;
    UINT BufferBytes;
    PHYSICAL_ADDRESS PhysicalBase;
    D3DGPU_VIRTUAL_ADDRESS ChannelBase;
} MOCHA_SUBMIT_MAPPING;

enum mocha_slice_result {
    MOCHA_SLICE_OK, MOCHA_SLICE_ARGUMENT, MOCHA_SLICE_PACKET,
    MOCHA_SLICE_OWNER, MOCHA_SLICE_BACKING, MOCHA_SLICE_RANGE
};

/* Legacy physical DxgkDdiSubmitCommand, multi-engine-aware hContext form;
 * ordinary unflagged, driver-built private commands ONLY. No DDI status is
 * returned. Out must be live, aligned and disjoint from all immutable inputs.
 * This computes a span, never a mapping, permission, fence or submission. */
int MochaGpuDescribeSubmitSpan(const MOCHA_SUBMIT_SCOPE *Scope,
    const DXGKARG_SUBMITCOMMAND *Packet, const MOCHA_SUBMIT_MAPPING *Map,
    struct mocha_gp_span *Out);

#endif

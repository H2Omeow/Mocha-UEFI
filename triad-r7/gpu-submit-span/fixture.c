/* Offline ABI fixture; not linked into any driver. */
#include "span.h"
#include <stddef.h>

struct staged {
    struct mocha_gp_ring ring;
    unsigned char shadow[64];
    struct mocha_gp_plan plan;
};

/* Emit the target WDK's offsets, not the host compiler's layout. */
#define P(f) offsetof(DXGKARG_SUBMITCOMMAND, f)
#define S(f) offsetof(MOCHA_SUBMIT_SCOPE, f)
#define M(f) offsetof(MOCHA_SUBMIT_MAPPING, f)
const ULONG MochaSpanAbi[] = {
    DXGKDDI_INTERFACE_VERSION, sizeof(void *), sizeof(DXGKARG_SUBMITCOMMAND),
    P(hContext), P(DmaBufferSegmentId), P(DmaBufferPhysicalAddress),
    P(DmaBufferSize), P(DmaBufferSubmissionStartOffset), P(DmaBufferSubmissionEndOffset),
    P(pDmaBufferPrivateData), P(SubmissionFenceId), P(Flags), P(DmaBufferVirtualAddress), P(NodeOrdinal),
    sizeof(MOCHA_SUBMIT_SCOPE), S(Adapter), S(Context), S(Lease),
    sizeof(MOCHA_SUBMIT_MAPPING), M(Owner), M(SegmentId), M(BufferBytes), M(PhysicalBase), M(ChannelBase),
    sizeof(struct staged), offsetof(struct staged, shadow), offsetof(struct staged, plan)
};

int MochaTestStage(const MOCHA_SUBMIT_SCOPE *scope, const DXGKARG_SUBMITCOMMAND *p,
    const MOCHA_SUBMIT_MAPPING *map, struct staged *st)
{
    struct mocha_gp_span s;
    int rc = MochaGpuDescribeSubmitSpan(scope, p, map, &s);
    if (rc != MOCHA_SLICE_OK)
        return rc;
    if (!st)
        return MOCHA_SLICE_ARGUMENT;
    rc = mocha_gp_stage(st->shadow, sizeof(st->shadow), &st->ring, &s, 1, &st->plan);
    return rc == MOCHA_GP_OK ? 0 : 0x100 + rc;
}

#ifndef MOCHA_GPU_LIFETIME_H
#define MOCHA_GPU_LIFETIME_H

#include "../gpu-submit-span/span.h"

/* One externally mapped, exclusively tracked command backing. The caller
 * owns serialization, the context's node, hardware completion correlation,
 * and the real GPU mapping. Zero-init a book ONCE. Never copy or rewind it. */
#define MOCHA_GPU_REFS 4u
struct mocha_gpu_book;
struct mocha_gpu_key {
    MOCHA_SUBMIT_SCOPE Scope;
    ULONGLONG Epoch;
    const struct mocha_gpu_book *Book;
};
struct mocha_gpu_binding {
    MOCHA_SUBMIT_MAPPING Map;
    ULONGLONG Epoch;
    UINT Node, Engine;
};
struct mocha_gpu_ref { ULONGLONG Serial; UINT Fence, State; };
struct mocha_gpu_book {
    struct mocha_gpu_binding Binding;
    ULONGLONG LastSerial;
    UINT Phase;
    struct mocha_gpu_ref Refs[MOCHA_GPU_REFS];
};
struct mocha_gpu_ticket {
    ULONGLONG Epoch, Lease, Serial;
    const struct mocha_gpu_book *Book;
    UINT Slot;
};
struct mocha_gpu_queue {
    UCHAR *Shadow;
    UINT Bytes;
    struct mocha_gp_ring Ring;
};
struct mocha_gpu_proposal {
    struct mocha_gpu_ticket Ticket;
    struct mocha_gp_plan Plan;
};
enum mocha_lifetime_status {
    MOCHA_LIFE_OK = 0, MOCHA_LIFE_ARG = 0x20, MOCHA_LIFE_PHASE,
    MOCHA_LIFE_STALE, MOCHA_LIFE_ROUTE, MOCHA_LIFE_BUSY, MOCHA_LIFE_LIMIT,
    MOCHA_LIFE_BACKING, MOCHA_LIFE_EVIDENCE,
    MOCHA_LIFE_SLICE = 0x100, MOCHA_LIFE_RING = 0x200
};
enum mocha_retire_facts { MOCHA_DEVICE_QUIET = 1, MOCHA_HOST_DRAINED = 2 };

/* All objects are valid, properly aligned, stable and disjoint except that
 * a ticket may be a member of a prior proposal. No borrowed pointers into
 * the book or its queue. The GPU cannot see this ordinary-memory shadow. */
int MochaGpuBindBacking(struct mocha_gpu_book *, const struct mocha_gpu_binding *);
int MochaGpuStageHeld(struct mocha_gpu_book *, const struct mocha_gpu_key *,
    const DXGKARG_SUBMITCOMMAND *, const struct mocha_gpu_queue *, struct mocha_gpu_proposal *);
/* Call Expose BEFORE the first possible escape; Discard only if every copy
 * remained private and is discarded. Neither operation publishes or undoes bytes. */
int MochaGpuExpose(struct mocha_gpu_book *, const struct mocha_gpu_ticket *);
int MochaGpuDiscard(struct mocha_gpu_book *, const struct mocha_gpu_ticket *);
/* Ticket must come from the independent producer for THIS attempt, not a
 * lookup by a recycled 32-bit fence. This does not generate an OS notification. */
int MochaGpuCompleted(struct mocha_gpu_book *, const struct mocha_gpu_ticket *,
    const DXGKARGCB_NOTIFY_INTERRUPT_DATA *);
/* Begin stops admission, not hardware. Finish with no facts only when all
 * refs have retired; forced retirement requires BOTH established facts.
 * Abandoned counts outstanding holds dropped without a completion, not GPU
 * execution/abort acknowledgments. Like every output, it is unchanged on failure. */
int MochaGpuBeginClose(struct mocha_gpu_book *, const struct mocha_gpu_key *);
int MochaGpuFinishClose(struct mocha_gpu_book *, const struct mocha_gpu_key *, UINT facts, UINT *Abandoned);
#endif

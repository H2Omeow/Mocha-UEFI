#ifndef MOCHA_PMU_STOP_SEQUENCE_H
#define MOCHA_PMU_STOP_SEQUENCE_H
#include "../gpu-driver/pmu_transport.h"

/* ARM32 MiPadLinux uses sizeof(its 8-word bitmap) as a BIT search bound. */
#define MOCHA_STOP_IDS 32u
/* Return MOCHA_PMU_OK / the unchanged stager error, or one of these. */
enum mocha_stop_error {
    MOCHA_STOP_BUSY = MOCHA_PMU_UNSUPPORTED + 1, MOCHA_STOP_LIMIT,
    MOCHA_STOP_STALE, MOCHA_STOP_NOT_QUIESCENT
};
enum mocha_stop_disposition { MOCHA_STOP_DISCARD_PRIVATE = 1, MOCHA_STOP_QUARANTINE };
enum mocha_stop_quiescence { MOCHA_STOP_TX_STOPPED = 1, MOCHA_STOP_RX_DRAINED = 2 };

/* Zero-init ONCE on a fresh, exclusively owned PMU sequence namespace. Never
 * copy, re-zero or edit a live owner. Serialize all calls including reset. */
struct mocha_stop_pool { uint32_t next_id, ticket, phase; };
struct mocha_stop_proposal { uint32_t ticket, wire_id, next_head; };

/* Stage just one private proposal. No new output or state on failure. */
int mocha_stop_stage(struct mocha_stop_pool *p, uint8_t *shadow,
    const struct mocha_pmu_sample *lpq, const struct mocha_pmu_layout *layout,
    struct mocha_stop_proposal *out);
/* Discard only if the shadow/proposal cannot and did not escape. Otherwise
 * quarantine BEFORE first possible publication. Neither action publishes. */
int mocha_stop_resolve_private(struct mocha_stop_pool *p, uint32_t ticket,
    enum mocha_stop_disposition action);
/* Fence submissions and invalidate even a still-private ticket. A drain ticket
 * is host-only. Release needs BOTH external facts for this exact drain. */
int mocha_stop_begin_drain(struct mocha_stop_pool *p, uint32_t *drain_ticket);
int mocha_stop_release_quiesced(struct mocha_stop_pool *p, uint32_t drain_ticket,
    uint32_t quiescence);
#endif

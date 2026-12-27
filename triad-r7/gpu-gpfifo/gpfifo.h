#ifndef MOCHA_GPFIFO_H
#define MOCHA_GPFIFO_H

#include <stdint.h>

/* Ordinary, private memory only. This interface cannot submit work. */
struct mocha_gp_span { uint32_t va_lo, va_hi, words; };
struct mocha_gp_ring { uint32_t slots, get, put; };
struct mocha_gp_plan { uint32_t next_put, free_after; };

enum mocha_gp_result {
    MOCHA_GP_OK, MOCHA_GP_ARGUMENT, MOCHA_GP_LAYOUT, MOCHA_GP_SPACE,
    MOCHA_GP_RANGE
};

/* Check whether one nonempty user submission fits the captured queue now,
 * including room for the Linux pre/post sync entries. No reservation is made. */
int mocha_gp_admit(const struct mocha_gp_ring *ring, uint32_t user_entries);

/* Stage private (not already-encoded user) spans. For the pinned Mocha path
 * each word-aligned span must lie wholly in [0x08000000, 1<<34) and have
 * 1..65535 words. These are necessary conditions, not proof of a mapping,
 * backing allocation, fence or executable pushbuffer.
 * All objects must be valid, disjoint and stable for the call. 'shadow' is
 * not a DMA buffer or a mapping. 'bytes' is its actual writable capacity.
 * 'batch' contains exactly 'count' initialized spans. Cursors are captured
 * slot indices, not register addresses. Error leaves shadow and plan intact.
 * No GET sampling, ownership proof, DMA mapping, publication or completion. */
int mocha_gp_stage(uint8_t *shadow, uint32_t bytes,
    const struct mocha_gp_ring *ring, const struct mocha_gp_span *batch,
    uint32_t count, struct mocha_gp_plan *plan);

#endif

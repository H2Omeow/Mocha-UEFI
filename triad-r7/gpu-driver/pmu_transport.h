#ifndef MOCHA_PMU_TRANSPORT_H
#define MOCHA_PMU_TRANSPORT_H
#include <stdint.h>

#define MOCHA_PMU_V1 17997577u
#define MOCHA_PMU_QUEUES 5u
#define MOCHA_PMU_MSG_CAP 44u

enum mocha_pmu_status {
    MOCHA_PMU_OK, MOCHA_PMU_EMPTY, MOCHA_PMU_NO_SPACE, MOCHA_PMU_BAD_ARGUMENT,
    MOCHA_PMU_BAD_CAPTURE, MOCHA_PMU_BAD_FRAME, MOCHA_PMU_UNSUPPORTED
};

/* One coherent, serialized capture. All offsets are BYTES from DMEM offset 0,
 * including head and tail. None is a CPU pointer, BAR, or DMA address. */
struct mocha_pmu_sample { uint32_t bytes, head, tail; };
struct mocha_pmu_queue { uint32_t offset, bytes, index; };
struct mocha_pmu_layout {
    uint32_t version, dmem_bytes, init_next_tail, os_debug_entry, heap_offset, heap_bytes;
    struct mocha_pmu_queue queue[MOCHA_PMU_QUEUES]; /* HPQ, LPQ, BIOS, SMI, MSG */
};
struct mocha_pmu_message {
    uint32_t next_tail, frame_bytes;
    uint8_t frame[MOCHA_PMU_MSG_CAP]; /* Raw header + payload; remaining bytes zero. */
};

/* All pointers must designate live ordinary buffers; no volatile or MMIO
 * access. Caller owns buffer extents, serialization, lifetime and origin.
 * No output (including shadow) is changed on a non-OK result. */
enum mocha_pmu_status mocha_pmu_layout_v1(const uint8_t *dmem,
    const struct mocha_pmu_sample *sample, uint32_t app_version,
    struct mocha_pmu_layout *out);
enum mocha_pmu_status mocha_pmu_receive(const uint8_t *dmem,
    const struct mocha_pmu_sample *sample, const struct mocha_pmu_layout *layout,
    struct mocha_pmu_message *out);
/* shadow is a private full DMEM copy, lpq->bytes long, NOT a queue slice.
 * Stage in its LPQ using a previously reserved sequence ID. No pointer or
 * returned cursor authorizes writing to or publishing a live queue. */
enum mocha_pmu_status mocha_pmu_stage_perfmon_stop(uint8_t *shadow,
    const struct mocha_pmu_sample *lpq, const struct mocha_pmu_layout *layout,
    uint32_t sequence, uint32_t *next_head);
#endif

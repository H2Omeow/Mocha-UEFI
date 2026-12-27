/* Same freestanding suite on native and ARMNT. Linux wire declarations below
 * are extracted from the digest-pinned header by check.py; no firmware. */
#include "sequence.h"
typedef uint8_t u8;
#define BIT(x) (1u << (x))
#include "linux-wire.inc"

_Static_assert(sizeof(struct pmu_hdr) == 4 && __builtin_offsetof(struct pmu_hdr, seq_id) == 3, "wire ID");
_Static_assert(PMU_MAX_NUM_SEQUENCES == 256 && sizeof(uint32_t[PMU_SEQ_TBL_SIZE]) == MOCHA_STOP_IDS,
               "ARM32 reference allocation bound (not wire width)");
#if defined(_WIN32)
_Static_assert(sizeof(unsigned long) == 4 && sizeof(void *) == 4, "ARMNT target expected");
#endif

#define CHECK(x) do { if (!(x)) return __LINE__; } while (0)
#define BOTH (MOCHA_STOP_TX_STOPPED | MOCHA_STOP_RX_DRAINED)
static const struct mocha_pmu_layout map = {
    .version = APP_VERSION_1, .dmem_bytes = 80,
    .queue = { [PMU_COMMAND_QUEUE_HPQ] = {0, 16, 0}, [PMU_COMMAND_QUEUE_LPQ] = {16, 32, 1},
               [PMU_MESSAGE_QUEUE] = {48, 24, 0} }
};
static int clean_except(const uint8_t *m, unsigned start, unsigned n)
{
    for (unsigned i = 0; i < 80; ++i) if ((i < start || i >= start + n) && m[i] != 0xa5) return 0;
    return 1;
}
static int stop_at(const uint8_t *m, unsigned id)
{
    return m[16] == PMU_UNIT_PERFMON && m[17] == sizeof(struct pmu_hdr) + sizeof(struct pmu_perfmon_cmd_stop) &&
           m[18] == (PMU_CMD_FLAGS_STATUS | PMU_CMD_FLAGS_INTR) && m[19] == id && m[20] == PMU_PERFMON_CMD_ID_STOP &&
           m[21] == 0 && m[22] == 0 && m[23] == 0;
}

int mocha_stop_selftest(void)
{
    uint8_t m[80];
    struct mocha_stop_pool p = {0, 0, 0};
    struct mocha_stop_proposal q = {91, 92, 93};
    struct mocha_pmu_sample s = {80, 16, 24};
    uint32_t drain = 0, other = 99;
    for (unsigned i = 0; i < sizeof(m); ++i) m[i] = 0xa5;
#define STAGE() mocha_stop_stage(&p, m, &s, &map, &q)
#define DISCARD(t) mocha_stop_resolve_private(&p, t, MOCHA_STOP_DISCARD_PRIVATE)
#define QUARANTINE(t) mocha_stop_resolve_private(&p, t, MOCHA_STOP_QUARANTINE)
#define RELEASE(t,f) mocha_stop_release_quiesced(&p, t, f)
    CHECK(STAGE() == MOCHA_PMU_NO_SPACE);
    s.head = 0;
    CHECK(STAGE() == MOCHA_PMU_BAD_CAPTURE);
    s.head = s.tail = 16;
    CHECK(mocha_stop_stage(&p, m, &s, &map, (void *)&p) == MOCHA_PMU_BAD_ARGUMENT);
    CHECK(mocha_stop_stage(&p, 0, &s, &map, &q) == MOCHA_PMU_BAD_ARGUMENT);
    CHECK(q.ticket == 91 && q.wire_id == 92 && q.next_head == 93 && clean_except(m, 0, 0));
    CHECK(!p.next_id && !p.ticket && !p.phase && DISCARD(0) == MOCHA_STOP_STALE);
    CHECK(RELEASE(0, BOTH) == MOCHA_STOP_STALE);

    CHECK(STAGE() == MOCHA_PMU_OK && q.wire_id == 0 && q.ticket == 1 && q.next_head == 24);
    CHECK(stop_at(m, 0) && clean_except(m, 16, 8));
    CHECK(STAGE() == MOCHA_STOP_BUSY && q.ticket == 1 && q.next_head == 24);
    CHECK(mocha_stop_resolve_private(&p, 1, 0) == MOCHA_PMU_BAD_ARGUMENT);
    CHECK(QUARANTINE(0) == MOCHA_STOP_STALE && DISCARD(1) == MOCHA_PMU_OK);
    CHECK(DISCARD(1) == MOCHA_STOP_STALE);
    /* It remained private: discard the old proposal, then reuse ID 0. */
    s.head = 44; s.tail = 28;
    CHECK(STAGE() == MOCHA_PMU_OK && q.wire_id == 0 && q.ticket == 2 && q.next_head == 24);
    CHECK(stop_at(m, 0) && m[44] == 0 && m[45] == sizeof(struct pmu_hdr) && m[46] == 0 && m[47] == 0);
    CHECK(DISCARD(1) == MOCHA_STOP_STALE && QUARANTINE(1) == MOCHA_STOP_STALE);
    CHECK(QUARANTINE(2) == MOCHA_PMU_OK && DISCARD(2) == MOCHA_STOP_STALE);
    CHECK(QUARANTINE(2) == MOCHA_STOP_STALE && p.next_id == 1);

    /* An actual event kind, twice, carrying the retired ID. Parsing never
     * enters the owner API. Do NOT construct a presumed positive STOP reply. */
    const struct mocha_pmu_sample rx = {80, 56, 48};
    struct mocha_pmu_message msg;
    m[48] = PMU_UNIT_PERFMON; m[49] = 8; m[50] = PMU_CMD_FLAGS_EVENT; m[51] = 0;
    m[52] = PMU_PERFMON_MSG_ID_DECREASE_EVENT; m[53] = m[54] = m[55] = 0;
    for (unsigned i = 0; i < 2; ++i) {
        CHECK(mocha_pmu_receive(m, &rx, &map, &msg) == MOCHA_PMU_OK);
        CHECK(msg.next_tail == 56 && msg.frame_bytes == 8 && msg.frame[3] == 0 && p.next_id == 1);
    }
    s.head = s.tail = 16;
    for (unsigned id = 1; id < MOCHA_STOP_IDS; ++id) {
        CHECK(STAGE() == MOCHA_PMU_OK && q.wire_id == id && stop_at(m, id));
        CHECK(QUARANTINE(q.ticket) == MOCHA_PMU_OK);
    }
    CHECK(STAGE() == MOCHA_STOP_LIMIT && stop_at(m, MOCHA_STOP_IDS - 1u));
    CHECK(q.wire_id == MOCHA_STOP_IDS - 1u && p.next_id == MOCHA_STOP_IDS);
    CHECK(mocha_stop_begin_drain(&p, &p.ticket) == MOCHA_PMU_BAD_ARGUMENT);
    CHECK(mocha_stop_begin_drain(&p, &drain) == MOCHA_PMU_OK);
    CHECK(mocha_stop_begin_drain(&p, &other) == MOCHA_STOP_BUSY && other == 99);
    CHECK(RELEASE(q.ticket, BOTH) == MOCHA_STOP_STALE && RELEASE(drain, 4) == MOCHA_PMU_BAD_ARGUMENT);
    for (unsigned f = 0; f < BOTH; ++f) {
        CHECK(RELEASE(drain, f) == MOCHA_STOP_NOT_QUIESCENT && STAGE() == MOCHA_STOP_BUSY);
        CHECK(p.next_id == MOCHA_STOP_IDS && p.ticket == drain);
    }
    CHECK(RELEASE(drain, BOTH) == MOCHA_PMU_OK && RELEASE(drain, BOTH) == MOCHA_STOP_STALE);
    CHECK(STAGE() == MOCHA_PMU_OK && q.wire_id == 0 && q.ticket > drain && stop_at(m, 0));
    CHECK(DISCARD(1) == MOCHA_STOP_STALE && QUARANTINE(2) == MOCHA_STOP_STALE);
    /* Reset while PRIVATE: invalidate even that ticket, then fence the pool. */
    CHECK(mocha_stop_begin_drain(&p, &other) == MOCHA_PMU_OK && other > q.ticket && p.next_id == 1);
    CHECK(QUARANTINE(q.ticket) == MOCHA_STOP_STALE && DISCARD(q.ticket) == MOCHA_STOP_STALE);
    CHECK(RELEASE(drain, BOTH) == MOCHA_STOP_STALE && STAGE() == MOCHA_STOP_BUSY);
    CHECK(RELEASE(other, BOTH) == MOCHA_PMU_OK && !p.next_id);
    /* Seed the unreachable-in-a-short-test ticket boundary, not a wire epoch. */
    p.ticket = UINT32_MAX - 2u;
    CHECK(STAGE() == MOCHA_PMU_OK && q.ticket == UINT32_MAX - 1u);
    CHECK(QUARANTINE(q.ticket) == MOCHA_PMU_OK && STAGE() == MOCHA_STOP_LIMIT);
    CHECK(mocha_stop_begin_drain(&p, &drain) == MOCHA_PMU_OK && drain == UINT32_MAX);
    CHECK(RELEASE(drain, BOTH) == MOCHA_PMU_OK && STAGE() == MOCHA_STOP_LIMIT);
    CHECK(mocha_stop_begin_drain(&p, &other) == MOCHA_STOP_LIMIT);
    return 0;
}

/* Test-only manifest of the selected ARM32 WDK declarations. */
#include "lifetime.h"
#include <stddef.h>
#define P(f) offsetof(DXGKARG_SUBMITCOMMAND, f)
#define N(f) offsetof(DXGKARGCB_NOTIFY_INTERRUPT_DATA, f)
#define O(t, f) offsetof(struct mocha_gpu_##t, f)
const UINT MochaGpuHoldAbi[] = {
    DXGKDDI_INTERFACE_VERSION, sizeof(void *), MOCHA_GPU_REFS,
    sizeof(MOCHA_SUBMIT_MAPPING), sizeof(DXGKARG_SUBMITCOMMAND), P(SubmissionFenceId), P(EngineOrdinal), P(NodeOrdinal),
    sizeof(DXGKARGCB_NOTIFY_INTERRUPT_DATA), N(InterruptType), N(DmaCompleted.SubmissionFenceId),
    N(DmaCompleted.NodeOrdinal), N(DmaCompleted.EngineOrdinal), DXGK_INTERRUPT_DMA_COMPLETED,
    DXGK_INTERRUPT_DMA_PREEMPTED, DXGK_INTERRUPT_DMA_FAULTED,
    sizeof(struct mocha_gpu_key), O(key, Epoch), O(key, Book),
    sizeof(struct mocha_gpu_binding), O(binding, Epoch), O(binding, Node), O(binding, Engine),
    sizeof(struct mocha_gpu_book), O(book, LastSerial), O(book, Phase), O(book, Refs),
    sizeof(struct mocha_gpu_ref), O(ref, Fence), O(ref, State),
    sizeof(struct mocha_gpu_ticket), O(ticket, Book), O(ticket, Slot),
    sizeof(struct mocha_gpu_queue), O(queue, Bytes), O(queue, Ring),
    sizeof(struct mocha_gpu_proposal), O(proposal, Plan)
};

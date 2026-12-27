/* A picture that goes to a window: what MgpPresent() leaves in the private data of the DMA buffer for the worker. */
#pragma once
#include "mgp.h"
#include "../hw/gk20a.h"

#define PRESENT_MAGIC	0x4e50504dul			/* "MPPN" */

struct _PRESENT_JOB {
	ULONG Magic;
	ULONG Count;					/* rectangles */
	UINT64 Buffer;					/* the GPU address of the DMA buffer that it was made for */
	struct gk_blit Blit;
	struct gk_rect Part[1];				/* what of the destination is written */
};
#define PRESENT_BYTES(count) ((ULONG)(__builtin_offsetof(PRESENT_JOB, Part) + (count) * sizeof(struct gk_rect)))
C_ASSERT(sizeof(RECT) == sizeof(struct gk_rect));
C_ASSERT(PRESENT_BYTES(32) <= USER_PRIVATE);

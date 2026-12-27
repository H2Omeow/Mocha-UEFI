#ifndef MOCHA_GPU_BOOT0_H
#define MOCHA_GPU_BOOT0_H

#include <stdint.h>

typedef struct {
    uint16_t architecture;       /* Shifted nvhost architecture, not the raw field. */
    uint8_t implementation;
    uint8_t revision;            /* Major in the high nibble, minor in the low. */
    uint32_t selects_gk20a_hal;  /* 0 or 1; no assertion about the origin of the word. */
} MochaGpuBoot0Fields;

/* Integer already in CPU byte order. No pointer, register access or power test. */
MochaGpuBoot0Fields MochaGpuDecodeBoot0(uint32_t captured_word);

#endif

#ifndef MOCHA_SURFACE_H
#define MOCHA_SURFACE_H
#include <stdint.h>

struct mocha_ctx_input {
    const uint8_t *net, *fecs, *gpccs;
    uint32_t net_bytes, fecs_bytes, gpccs_bytes;
};
/* Ordinary, disjoint caller-owned buffers; verify the stock SHA-256s first.
 * Returns bytes written, or 0 without modifying dst. No size probe or upload. */
uint32_t mocha_ctx_surface(const struct mocha_ctx_input *in, uint8_t *dst, uint32_t capacity);
#endif

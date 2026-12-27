/* Test adapter only: maps one synthetic value to the board detector's one read. */
#include "boot0.h"

static uint32_t pack(uint32_t arch, uint32_t impl, uint32_t rev, uint32_t selected)
{
    if ((arch & ~0x1f0u) != 0 || impl > 15 || rev > 255 || selected > 1) return 0xffffffffu;
    return (arch << 16) | (impl << 12) | (rev << 1) | selected;
}

uint32_t decoded(uint32_t word)
{
    MochaGpuBoot0Fields d = MochaGpuDecodeBoot0(word);
    return pack(d.architecture, d.implementation, d.revision, d.selects_gk20a_hal);
}

#ifndef MOCHA_ARM_REPLAY
#include <stdlib.h>
#include <errno.h>
typedef uint32_t u32;
struct nvhost_gpu_characteristics { u32 arch, impl, rev; };
struct gk20a { struct nvhost_gpu_characteristics gpu_characteristics; int ops; u32 word, reads; };
static u32 gk20a_readl(struct gk20a *g, u32 offset)
{
    if (offset != 0 || g->reads++ != 0) abort();
    return g->word;
}
#define gk20a_dbg_info(...) ((void)0)
#define gk20a_err(...) ((void)0)
static void gk20a_init_hal(int *ops) { ++*ops; }
#include "oracle.inc"

uint32_t original(uint32_t word)
{
    struct gk20a g = {0};
    g.word = word;
    gk20a_detect_chip(&g);
    int ret = gpu_init_hal(&g);
    if ((ret != 0 && ret != -ENODEV) || g.ops != (ret == 0) || g.reads != 1) abort();
    return pack(g.gpu_characteristics.arch, g.gpu_characteristics.impl,
                g.gpu_characteristics.rev, g.ops);
}
#endif

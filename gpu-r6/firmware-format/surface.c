#include "surface.h"
#include "mocha_fw.h"

struct part { const uint8_t *src; uint32_t bytes; };

uint32_t mocha_ctx_surface(const struct mocha_ctx_input *in, uint8_t *dst, uint32_t capacity)
{
    struct mocha_netlist n;
    struct mocha_boot f, g;
    uint32_t used = 0;
    if (!in || !dst || !mocha_netb(in->net, in->net_bytes, &n) ||
        !mocha_ctx_boot(in->fecs, in->fecs_bytes, &f) ||
        !mocha_ctx_boot(in->gpccs, in->gpccs_bytes, &g)) return 0;
    /* Role checks for this ROM only, not hardware discovery or authentication. */
    if (n.number != 15 || f.imem_offset != 0x4f00 || f.entry != f.imem_offset ||
        g.imem_offset != 0x2700 || g.entry != g.imem_offset) return 0;
    const struct part parts[] = {
        {in->fecs + f.offset, f.copy_bytes}, {in->net + n.region[1].offset, n.region[1].bytes},
        {in->net + n.region[0].offset, n.region[0].bytes}, {in->gpccs + g.offset, g.copy_bytes},
        {in->net + n.region[3].offset, n.region[3].bytes}, {in->net + n.region[2].offset, n.region[2].bytes}
    };
    for (uint32_t i = 0; i < 6; ++i) {
        /* Parser limits each validated span to 512 KiB; addition cannot wrap. */
        uint32_t slot = (parts[i].bytes + 255u) & ~255u;
        if (slot > capacity - used) return 0;
        used += slot;
    }
    uint32_t pos = 0;
    for (uint32_t i = 0; i < 6; ++i) {
        uint32_t bytes = parts[i].bytes, end = pos + ((bytes + 255u) & ~255u);
        for (uint32_t j = 0; j < bytes; ++j) dst[pos++] = parts[i].src[j];
        /* Word tail and alignment gap are distinct in the original layout.
         * Make both deterministic, including the gap after the final part. */
        while (pos < end) dst[pos++] = 0;
    }
    return used;
}

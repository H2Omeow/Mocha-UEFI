#include "mocha_fw.h"

#define LIMIT (512u * 1024u)
#define PMU_LIMIT (256u * 1024u)
#define PMU_PREFIX 396u
#define APP_V1 17997577u
#define NET_TABLE (8u + 21u * 12u)

static uint32_t le32(const uint8_t *b)
{
    return (uint32_t)b[0] | (uint32_t)b[1] << 8 | (uint32_t)b[2] << 16 | (uint32_t)b[3] << 24;
}
static int fits(uint32_t total, uint32_t off, uint32_t bytes)
{
    return off <= total && bytes <= total - off;
}
/* Both intervals have already been bounded; empty sections own no bytes. */
static int overlap(uint32_t a, uint32_t na, uint32_t b, uint32_t nb)
{
    return na && nb && a < b + nb && b < a + na;
}
static uint32_t stride(uint32_t id)
{
    if (id < 4 || (id >= 15 && id <= 18)) return 4;
    if (id == 4 || id == 6 || id == 7) return 8;
    return 12;
}
int mocha_netb(const uint8_t *p, uint32_t n, struct mocha_netlist *out)
{
    uint32_t seen = 0, used = 0;
    if (!p || !out || n < NET_TABLE || n > LIMIT || le32(p) != 0 || le32(p + 4) != 21) return 0;
    for (uint32_t i = 0; i < 21; ++i) {
        const uint8_t *r = p + 8 + i * 12;
        uint32_t id = le32(r), bytes = le32(r + 4), off = le32(r + 8);
        if (id >= 21 || (seen & (1u << id)) || off < NET_TABLE || !fits(n, off, bytes)) return 0;
        if (bytes == 0 && id != 19 && id != 20) return 0;
        if (id >= 4 && bytes % stride(id)) return 0;
        if (id >= 15 && id <= 18 && bytes != 4) return 0;
        if (bytes > n - NET_TABLE - used) return 0;
        for (uint32_t j = 0; j < i; ++j) {
            const uint8_t *s = p + 8 + 12 * j;
            if (overlap(off, bytes, le32(s + 8), le32(s + 4))) return 0;
        }
        used += bytes;
        seen |= 1u << id;
    }
    if (used != n - NET_TABLE) return 0;
    /* 21 different IDs in [0,21), payloads disjoint and exactly covering the file. */
    for (uint32_t i = 0; i < 21; ++i) {
        const uint8_t *r = p + 8 + i * 12;
        uint32_t id = le32(r), bytes = le32(r + 4), off = le32(r + 8);
        out->region[id].offset = off;
        out->region[id].bytes = bytes;
        out->region[id].elements = id < 4 ? (bytes + 3u) / 4u : bytes / stride(id);
    }
    out->version = le32(p);
    out->major = le32(p + out->region[15].offset);
    out->ctx_buffer = le32(p + out->region[16].offset);
    out->reg_base = le32(p + out->region[17].offset);
    out->number = le32(p + out->region[18].offset);
    return 1;
}
int mocha_ucode_word(const uint8_t *p, uint32_t n, uint32_t index, uint32_t *out)
{
    uint32_t a, value = 0;
    if (!p || !out || n == 0 || n > LIMIT || index > (n - 1u) / 4u) return 0;
    a = index * 4u;
    for (uint32_t i = 0; i < 4 && i < n - a; ++i) value |= (uint32_t)p[a + i] << (8u * i);
    *out = value;
    return 1;
}
int mocha_ctx_boot(const uint8_t *p, uint32_t n, struct mocha_boot *out)
{
    if (!p || !out || n < 16 || n > LIMIT || le32(p) != 0) return 0;
    uint32_t bytes = le32(p + 4), base = le32(p + 8), entry = le32(p + 12);
    if (!bytes || bytes > n - 16 || ((bytes + 3u) & ~3u) > n - 16) return 0;
    if ((base & 255u) || bytes - 1u > UINT32_MAX - base || entry < base || entry - base >= bytes) return 0;
    out->offset = 16;
    out->declared_bytes = bytes;
    out->copy_bytes = (bytes + 3u) & ~3u;
    out->file_payload_bytes = n - 16;
    out->imem_offset = base;
    out->entry = entry;
    return 1;
}
int mocha_pmu_image(const uint8_t *p, uint32_t n, struct mocha_pmu *out)
{
    if (!p || !out || n < PMU_PREFIX || n > LIMIT) return 0;
    uint32_t d = le32(p), img = le32(p + 4), tools = le32(p + 8), appver = le32(p + 12);
    if (d < PMU_PREFIX || d > n || (d & 3) || img != n - d || img == 0 || img > PMU_LIMIT) return 0;
    if (tools != 2 || appver != APP_V1 || le32(p + 392) != 0) return 0;
    uint32_t boot = le32(p + 80), bsz = le32(p + 84), imem = le32(p + 88), entry = le32(p + 92);
    uint32_t app = le32(p + 96), asz = le32(p + 100), code = le32(p + 116), csz = le32(p + 120);
    uint32_t data = le32(p + 124), dsz = le32(p + 128), count = le32(p + 132);
    if (!bsz || !asz || !csz || !dsz || !fits(img, boot, bsz) || !fits(img, app, asz)) return 0;
    if (!fits(asz, code, csz) || !fits(asz, data, dsz) || overlap(code, csz, data, dsz)) return 0;
    if ((boot | app | code | data | imem) & 255u || entry < imem || entry - imem >= bsz || bsz - 1u > UINT32_MAX - imem) return 0;
    uint32_t rounded = (bsz + 255u) & ~255u;
    if (!fits(img, boot, rounded) || overlap(boot, rounded, app, asz) || count > 32) return 0;
    /* Stock overlay pairs fit in an app-sized coordinate space. Do not use
     * these entries to construct addresses: this downstream path does not. */
    for (uint32_t i = 0; i < count; ++i) {
        const uint8_t *pair = p + 136 + 8 * i;
        if (le32(pair + 4) == 0 || !fits(asz, le32(pair), le32(pair + 4))) return 0;
    }
    out->descriptor_bytes = d; out->image_bytes = img;
    out->tools_version = tools; out->app_version = appver;
    out->boot_offset = d + boot; out->boot_bytes = bsz;
    out->app_offset = d + app; out->app_bytes = asz;
    out->code_offset = d + app + code; out->code_bytes = csz;
    out->data_offset = d + app + data; out->data_bytes = dsz;
    out->overlay_count = count;
    return 1;
}

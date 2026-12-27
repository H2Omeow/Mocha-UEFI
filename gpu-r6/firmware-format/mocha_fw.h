#ifndef MOCHA_FW_H
#define MOCHA_FW_H
#include <stdint.h>

/* In-memory metadata only. Offsets are file-relative; no pointer is retained.
 * Callers supply disjoint input/output storage. Failure leaves output unchanged.
 * Parsing does not authenticate the payload: verify its separately pinned digest. */
struct mocha_region { uint32_t offset, bytes, elements; };
struct mocha_netlist {
    struct mocha_region region[21]; /* indexed by downstream region ID */
    uint32_t version, major, ctx_buffer, reg_base, number;
};
struct mocha_boot {
    uint32_t offset, declared_bytes, copy_bytes, file_payload_bytes, imem_offset, entry;
};
struct mocha_pmu {
    uint32_t descriptor_bytes, image_bytes, tools_version, app_version;
    uint32_t boot_offset, boot_bytes, app_offset, app_bytes;
    uint32_t code_offset, code_bytes, data_offset, data_bytes, overlay_count;
};
int mocha_netb(const uint8_t *p, uint32_t n, struct mocha_netlist *out);
int mocha_ucode_word(const uint8_t *p, uint32_t n, uint32_t index, uint32_t *out);
int mocha_ctx_boot(const uint8_t *p, uint32_t n, struct mocha_boot *out);
int mocha_pmu_image(const uint8_t *p, uint32_t n, struct mocha_pmu *out);
#endif

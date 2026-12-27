#include "boot0.h"

MochaGpuBoot0Fields MochaGpuDecodeBoot0(uint32_t captured_word)
{
    const uint32_t key = (captured_word >> 20) & 0x1ffu;
    MochaGpuBoot0Fields fields;
    fields.architecture = (uint16_t)(key & 0x1f0u);
    fields.implementation = (uint8_t)(key & 0xfu);
    fields.revision = (uint8_t)(captured_word & 0xffu);
    fields.selects_gk20a_hal = (key == 0x0eau);
    return fields;
}

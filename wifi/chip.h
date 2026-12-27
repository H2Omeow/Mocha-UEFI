#ifndef MOCHA_CHIP_H
#define MOCHA_CHIP_H
#include "fullmac.h"
struct mw_core { mw_u32 base, wrapper, rev; };
struct mw_chip { struct mw_core cpu, sdio, radio[2]; unsigned radios, f1, f2; };
mw_result mw_chip_boot(struct mw_chip *, const struct mw_transport *, const struct mw_firmware *);
void mw_chip_off(struct mw_chip *, const struct mw_transport *);
mw_result mw_register(const struct mw_io *, int write, mw_u32 address, mw_u32 *value);
#endif

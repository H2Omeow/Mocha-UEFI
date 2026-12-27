/* The firmware's touch code, unchanged: touch-efi/overlay/mocha_touch.c, touch/mocha_touch_decoder.c and touch-platform/mocha_touch_packet.c.
 * Only the board setup (mocha_touch_platform.c) is replaced: the model is already powered. */
#include <errno.h>
#include <stdint.h>
#include "mocha_touch.h"
#include "mocha_touch_hw.h"
#include "mocha_touch_platform.h"
#include "model.h"

unsigned mt_ticks(void) { model_advance(1); return (unsigned)model_now(); }
unsigned mt_read(void *base, unsigned offset) { return model_read((unsigned)(uintptr_t)base + offset); }
void mt_write(void *base, unsigned offset, unsigned value) { model_write((unsigned)(uintptr_t)base + offset, value); }

int mocha_touch_platform_init(void)
{
    struct mt_runtime *hw = &mocha_touch_hw;
    hw->i2c = (void *)(uintptr_t)MT_I2C_PHYS; hw->car = (void *)(uintptr_t)MT_CAR_PHYS; hw->gpio = (void *)(uintptr_t)MT_GPIO_PHYS;
    hw->source = SOURCE4; hw->timeout_ticks = 10000;
    return 0;
}
int mocha_touch_boot_xfer(void *ctx, unsigned char a, const unsigned char *w, unsigned nw, unsigned char *r, unsigned nr)
{
    int ret = ctx ? -EINVAL : mt_transfer(a, w, nw, r, nr, 1);
    if (ret == -ENXIO) model_bus4_clean();
    return ret;
}
int mocha_touch_platform_seal(unsigned char a) { mocha_touch_hw.sealed_addr = a; return 0; }
void mocha_touch_boot_delay_ms(unsigned int ms) { model_advance(1000 * ms); }
unsigned int mocha_touch_platform_stage(void) { return mocha_touch_hw.sealed_addr ? MT_BOOT_SEALED : MT_BOOT_DISCOVERY; }
int mocha_touch_platform_fault(void) { return 0; }
void mocha_touch_platform_i2c_trace(struct mt_i2c_trace *out) { *out = (struct mt_i2c_trace){ 0 }; }
void mocha_touch_platform_abort(void) { mocha_touch_hw.offline = 1; }

int firmware_offline(void) { return mocha_touch_hw.offline; }
/* name: UTF-16. Gives the EFI status without its top bit. */
unsigned firmware_get(const uint16_t *name, unsigned *attributes, unsigned *size, void *data)
{
    const efi_guid_t guid = MOCHA_TOUCH_GUID;
    enum mocha_touch_variable var = mocha_touch_lookup(name, &guid);
    efi_uintn_t length = *size;
    unsigned status;

    if (!var) return EFI_NOT_FOUND;
    status = mocha_touch_get(var, attributes, &length, data);
    *size = length;
    return status;
}

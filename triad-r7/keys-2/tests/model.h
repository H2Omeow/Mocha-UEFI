#ifndef MODEL_H
#define MODEL_H
#include <stdint.h>
enum { NO_CHIP, S7040, S7040_NO_KEYS, MXT_1664T, MXT_1664T_KEYS_OFF, MXT_1664T_NO_KEYS, MXT_1066T, MXT_1066T_HID };
enum { FAIL_NAK = 1, FAIL_SILENT = 2, FAIL_DRIVER_ONLY = 4, FAIL_LOST = 8 };   /* LOST: the chip has done its part, only the driver does not get it */
#define SOURCE4 4u
void model_start(int which);
const char *model_fault(void);
uint64_t model_now(void);
void model_advance(unsigned us);
void model_driver(int runs);
unsigned model_read(unsigned address);
void model_write(unsigned address, unsigned value);
void model_finger(unsigned slot, int down, unsigned x, unsigned y);
void model_touch_keys(unsigned bits);
void model_chip_status(unsigned value);
void model_spoil(unsigned seed, unsigned count, unsigned per_thousand);
void model_buttons(unsigned held);
unsigned model_lines(void);
unsigned model_light(void);         /* the brightness, or 0 while the chip is switched off */
unsigned model_light_control(void);
void model_light_chip(unsigned control);
unsigned model_light_writes(void);
/* I2C1 before the driver starts. Normally as it was on the board; off: no clock, in reset. */
void model_bus1_off(void);
/* The PWM controller as the firmware may leave it. pin and mode: those of the line to the lights of the touch keys. */
void model_pwm(int clock, int reset, unsigned source, unsigned channel2, unsigned pin, unsigned mode);
unsigned model_pwm_source(void);
unsigned model_pwm_channel(unsigned n);
unsigned model_glow(void);          /* what these lights get, of 256 */
unsigned model_transfers(int bus);
void model_fail(int bus, unsigned skip, unsigned count, unsigned kind);
int model_bus4_ready(void);
void model_bus4_clean(void);
void model_bus4_clock(int on);
#endif

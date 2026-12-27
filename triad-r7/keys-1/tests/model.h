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
unsigned model_light(void);
unsigned model_light_writes(void);
unsigned model_transfers(int bus);
void model_fail(int bus, unsigned skip, unsigned count, unsigned kind);
int model_bus4_ready(void);
void model_bus4_clean(void);
void model_bus4_clock(int on);
#endif

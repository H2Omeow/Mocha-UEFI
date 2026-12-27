#ifndef MOCHA_TOUCH_TEST_IO_H
#define MOCHA_TOUCH_TEST_IO_H

#include <errno.h>

#define __efi_runtime
#define __efi_runtime_data

unsigned mt_ticks(void);
unsigned mt_read(void *base, unsigned offset);
void mt_write(void *base, unsigned offset, unsigned value);

#endif

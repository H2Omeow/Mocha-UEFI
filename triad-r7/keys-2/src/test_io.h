/* touch-platform/mocha_touch_packet.c includes a file of this name when it is not built into the firmware (MOCHA_TOUCH_HOST_TEST).
 * Here it is not a test: board.c supplies the three functions with the registers and the clock of Windows. */
#ifndef MOCHA_TOUCH_DRIVER_IO_H
#define MOCHA_TOUCH_DRIVER_IO_H

#define __efi_runtime
#define __efi_runtime_data
#undef EIO
#undef ENXIO
#undef EBUSY
#undef ENODEV
#undef EINVAL
#undef ETIMEDOUT
#define EIO 5
#define ENXIO 6
#define EBUSY 16
#define ENODEV 19
#define EINVAL 22
#define ETIMEDOUT 110

unsigned mt_ticks(void);
unsigned mt_read(void *base, unsigned offset);
void mt_write(void *base, unsigned offset, unsigned value);

#endif

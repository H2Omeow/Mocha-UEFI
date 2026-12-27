/* There is no Linux kernel to call. What Mesa still calls directly is for chips newer than the GK20A. */
#pragma once
#include <errno.h>
static inline int drmCommandWrite(int fd, unsigned long number, void *data, unsigned long size) { return -ENOSYS; }
static inline int drmCommandWriteRead(int fd, unsigned long number, void *data, unsigned long size) { return -ENOSYS; }

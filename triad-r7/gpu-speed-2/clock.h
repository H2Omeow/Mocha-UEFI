/* What the speed test wants to know of the driver, and the time. On the tablet it comes from the driver (clock.c); played.c plays a tablet, so that
 * the test itself can be tried on another computer. */
#pragma once
#include <windows.h>
#include "mocha_gpu_abi.h"

int clock_open(const LUID *adapter);
int clock_ask(MOCHA_GPU_CLOCK *c, unsigned wish);      /* 0: this driver does not know the question. wish: MHz for the next three seconds */
double seconds(void);
void rest(unsigned ms);
double took(double s);                                 /* a piece of work has taken that long */
void looked_at(BYTE *dots, UINT bytes);                /* a picture, before it is compared */
extern const UINT side, pieces;                        /* of the pictures, and how many of them make a piece of work */

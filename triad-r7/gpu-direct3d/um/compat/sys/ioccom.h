/* Mesa's copy of the Linux graphics interface wants these to define numbers that nobody here uses. */
#pragma once
#define _IO(g, n)       (((g) << 8) | (n))
#define _IOR(g, n, t)   (0x40000000 | (sizeof(t) << 16) | ((g) << 8) | (n))
#define _IOW(g, n, t)   (0x80000000 | (sizeof(t) << 16) | ((g) << 8) | (n))
#define _IOWR(g, n, t)  (0xc0000000 | (sizeof(t) << 16) | ((g) << 8) | (n))

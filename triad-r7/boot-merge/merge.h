/* SPDX-License-Identifier: GPL-2.0+ */
/* Shared by start.c, menu.c and the main loop build.py derives from card.c. */
#ifndef MOCHA_MERGE_H
#define MOCHA_MERGE_H

#include <linux/types.h>

#define MOCHA_PMC	0x7000e400UL
#define PMC_CNTRL	(MOCHA_PMC + 0x000)
#define PMC_SCRATCH0	(MOCHA_PMC + 0x050)
#define PMC_NOTE	(MOCHA_PMC + 0x6f8)	/* SCRATCH118 */
#define PMC_NOTE_NOT	(MOCHA_PMC + 0x6fc)	/* SCRATCH119 */

/*
 * The note one start leaves for the next: a word in SCRATCH118 and its complement in SCRATCH119. Neither the
 * boot loader nor Android writes them, and they survive the PMC reset (README.md, measured on the tablet).
 * After a power cut they hold a power-on pattern, in which no word is the complement of its neighbour.
 */
#define NOTE_ANDROID	0x4d420100U		/* start Android, do not show the menu */
#define NOTE_FAILED	0x4d420200U		/* + one of FAILED_*: Windows did not start, tell it in the menu */
#define NOTE_KIND	0xffffff00U

enum { FAILED_NO_CARD = 1, FAILED_READ, FAILED_LAYOUT, FAILED_EXIT, FAILED_END };

/* On the first page behind this firmware's own device tree. Written by layout.py. */
#define ANDROID_ALIGN	0x1000U
#define ANDROID_MAX	0x1000000U
#define ANDROID_MARK	"MOCHA-ANDROID-1"	/* 16 bytes with the zero */
#define ANDROID_END	"MOCHA-ANDROID-E"	/* 16 bytes with the zero, behind the kernel */

struct mocha_android {
	char mark[16];
	u32 kernel_at;		/* Android's zImage, from the start of this page */
	u32 kernel_size;
	u32 end_at;		/* ANDROID_END: if it is there, the boot loader has loaded all of it */
	u32 check;		/* complement of the sum of the three */
};

/* start.c */
extern u32 mocha_start_android;	/* address of Android's zImage, 0 if this image has none */
extern u32 mocha_start_failed;	/* FAILED_* left by the last start of Windows, 0 none */

/* menu.c */
void mocha_menu(void);		/* returns to start Windows */
void mocha_windows_stopped(int rc);

#endif

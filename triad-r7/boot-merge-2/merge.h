/* SPDX-License-Identifier: GPL-2.0+ */
/* Shared by start.c, menu.c, reset.c and the main loop build.py derives from card.c. */
#ifndef MOCHA_MERGE_H
#define MOCHA_MERGE_H

#include <linux/types.h>

/* One page of registers: the RTC at its start, the PMC at 0x400. */
#define MOCHA_RTC_PMC	0x7000e000UL
#define MOCHA_RTC_PMC_USED	0xb00
#define RTC_SECONDS	(MOCHA_RTC_PMC + 0x008)	/* counts all the time; only read here */
#define PMC_CNTRL	(MOCHA_RTC_PMC + 0x400)
#define PMC_SCRATCH0	(MOCHA_RTC_PMC + 0x450)
#define PMC_RST_STATUS	(MOCHA_RTC_PMC + 0x5b4)	/* bits 2:0: 0 after power-on, 3 after MAIN_RST */
#define PMC_NOTE	(MOCHA_RTC_PMC + 0xaf8)	/* SCRATCH118 */
#define PMC_NOTE_NOT	(MOCHA_RTC_PMC + 0xafc)	/* SCRATCH119 */

#define MAIN_RST	0x00000010U
#define RECOVERY_MODE	0x80000000U
#define BOOTLOADER_MODE	0x40000000U
#define BOOT_MODES	0xc0000002U

/*
 * The note one start leaves for the next: a word in SCRATCH118 and its complement in SCRATCH119. Neither the
 * boot loader nor Android writes them, and they survive the PMC reset (../boot-merge/README.md, measured on the
 * tablet). After a power cut they hold a power-on pattern, in which no word is the complement of its neighbour.
 */
#define NOTE_ANDROID	0x4d420100U		/* the menu: start Android, do not show the menu */
#define NOTE_FAILED	0x4d420200U		/* the firmware: + one of FAILED_*, Windows did not start */
#define NOTE_OFF	0x4d420400U		/* Windows was shut down: switch the tablet off */
#define NOTE_WINDOWS	0x4d420500U		/* Windows was restarted: start it again; + quick restarts in a row */
#define NOTE_KIND	0xffffff00U
#define NOTE_NUMBER	0x000000ffU

enum { FAILED_NO_CARD = 1, FAILED_READ, FAILED_LAYOUT, FAILED_EXIT, FAILED_END };

/* A restart is quick if Windows was started less than this many seconds before. After so many of them in a row
 * Windows is not started again by itself: it may be stopping with the same error every time. */
#define QUICK_SECONDS	300
#define QUICK_LIMIT	3

/* On the first page behind this firmware's own device tree. Written by ../boot-merge/layout.py. */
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
extern u32 mocha_start_note;	/* the note this start found, 0 none; one for Android is not passed on */

/* menu.c */
void mocha_menu(void);		/* returns to start Windows */
void mocha_windows_stopped(int rc);
extern u32 mocha_menu_quick;	/* quick restarts in a row that led to this start of Windows */

#endif

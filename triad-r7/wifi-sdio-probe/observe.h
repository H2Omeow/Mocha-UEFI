/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef MOCHA_WIFI_PROBE_OBSERVE_H
#define MOCHA_WIFI_PROBE_OBSERVE_H

#include <linux/delay.h>
#include <stdio.h>
#include <video.h>
#include "mocha_wifi.h"

#define MOCHA_WIFI_VALUES	29

/*
 * Called on the BSP after the Windows image was verified to come from the RAM
 * ESP, right before it would be started (the place of ../gpu-board-facts).
 * The probing line is flushed to the screen before the probe, so a probe that
 * does not return leaves that line last.
 *
 * mocha_wifi_probe() is the unchanged ../../wifi-board code: it cold starts
 * the SDMMC1 host and the WLAN module (PX7), enumerates the SDIO card, reads
 * CCCR and the common/F1/F2 MANFID, compares one CMD52 and one CMD53 read of
 * F1 0x1000a, samples interrupts, and cold starts host and module again on
 * exit. It touches no other controller, no PMIC and no storage, and loads no
 * WLAN firmware. The 29 values are printed in the order of PLAN.md §4; "sum"
 * covers all of them. Windows is not started: the observer ends in a WFI loop.
 */
static noinline void mocha_show_wifi_probe(void)
{
	struct mocha_wifi_probe_result r;
	u32 v[MOCHA_WIFI_VALUES], sum = 0;
	int i;

	puts("\nMocha R7 | SDIO probe before Windows (SDMMC1 + WLAN power only)\n");
	puts("probing SDMMC1 0x700b0000: power cycle, CMD0/5/3/7, CMD52/53\n");
	video_sync_all();
	v[0] = mocha_wifi_probe(udelay, &r);
	v[1] = r.probe_status;
	v[2] = r.restore_status;
	v[3] = r.step;
	v[4] = r.last_command;
	v[5] = r.last_argument;
	v[6] = r.interrupt_status;
	v[7] = r.response;
	v[8] = r.present_state;
	v[9] = r.ocr;
	v[10] = r.functions;
	v[11] = r.cccr;
	v[12] = r.common_cis;
	v[13] = r.manufacturer;
	v[14] = r.product;
	v[15] = r.fn1_cis;
	v[16] = r.fn1_manufacturer;
	v[17] = r.fn1_product;
	v[18] = r.fn2_cis;
	v[19] = r.fn2_manufacturer;
	v[20] = r.fn2_product;
	v[21] = r.io_ready;
	v[22] = r.cmd52_value;
	v[23] = r.cmd53_value;
	v[24] = r.irq_enable;
	v[25] = r.irq_pending;
	v[26] = r.dat1_irq_seen;
	v[27] = r.wow_level;
	v[28] = r.wow_seen_high;
	for (i = 0; i < MOCHA_WIFI_VALUES; ++i)
		sum = (sum << 1 | sum >> 31) ^ v[i];
	puts("begin schema=wifi-probe/1\n");
	printf("status ret=%08x probe=%08x restore=%08x\n", v[0], v[1], v[2]);
	printf("last step=%08x cmd=%08x arg=%08x\n", v[3], v[4], v[5]);
	printf("host int=%08x resp=%08x present=%08x\n", v[6], v[7], v[8]);
	printf("card ocr=%08x fn=%08x cccr=%08x\n", v[9], v[10], v[11]);
	printf("cis0 at=%08x man=%08x prod=%08x\n", v[12], v[13], v[14]);
	printf("cis1 at=%08x man=%08x prod=%08x\n", v[15], v[16], v[17]);
	printf("cis2 at=%08x man=%08x prod=%08x\n", v[18], v[19], v[20]);
	printf("data ready=%08x cmd52=%08x cmd53=%08x\n", v[21], v[22], v[23]);
	printf("irq ien=%08x pend=%08x dat1=%08x\n", v[24], v[25], v[26]);
	printf("wow level=%08x high=%08x\n", v[27], v[28]);
	printf("end result=probed sum=%08x\n", sum);
	puts("Mocha R7 | SDIO probe done | module power cycled | Windows will not start | hold power to turn off\n");
	video_sync_all();
	for (;;)
		asm volatile("wfi");
}

#endif

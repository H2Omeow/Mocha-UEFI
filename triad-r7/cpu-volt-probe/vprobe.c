// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha: show the CPU supply and CPU clock settings the firmware starts with.
 * Read only: eight PMIC registers over I2C, a few clock-controller words, and,
 * only if its clock is on and its reset released, four thermal-sensor words.
 * Nothing is written to any device. The lines stay on screen for 25 seconds.
 */
#include <config.h>
#include <dm.h>
#include <efi_loader.h>
#include <stdio.h>
#include <video.h>
#include <asm/io.h>
#include <asm/arch/clock.h>
#include <linux/delay.h>
#include <power/pmic.h>

#define CAR		0x60006000UL
#define FLOW		0x60007000UL
#define SOCTHERM	0x700e2000UL
#define THERM_BIT	BIT(78 - 64)	/* SOC_THERM in the U clock and reset words */
#define HOLD_SECONDS	25

int __real_efi_watchdog_register(void);

u32 mocha_vprobe_ran;

static void line(const char *tag, const u32 *v, int n)
{
	char buf[160];
	int i, at;

	at = snprintf(buf, sizeof(buf), "MVP %s", tag);
	for (i = 0; i < n && at < (int)sizeof(buf) - 12; i++)
		at += snprintf(buf + at, sizeof(buf) - at, " %08x", v[i]);
	snprintf(buf + at, sizeof(buf) - at, "\n");
	puts(buf);
}

noinline void mocha_vprobe(void)
{
	struct udevice *pmic = NULL;
	u32 v[10];
	int i, rc;

	rc = uclass_get_device_by_name(UCLASS_PMIC, "tps65913@58", &pmic);
	v[0] = rc;
	for (i = 0; i < 8; i++)
		v[1 + i] = rc ? 0xdeadbeef : (u32)pmic_reg_read(pmic, 0x20 + i);
	line("PMIC 20-27", v, 9);	/* SMPS12 CTRL TSTEP FORCE VOLTAGE, SMPS3 the same */

	v[0] = readl((void *)(CAR + 0x050));	/* OSC_CTRL */
	v[1] = readl((void *)(CAR + 0x0e0));	/* PLLX_BASE */
	v[2] = readl((void *)(CAR + 0x0e4));	/* PLLX_MISC */
	v[3] = readl((void *)(CAR + 0x368));	/* CCLKG_BURST_POLICY */
	v[4] = readl((void *)(CAR + 0x36c));	/* SUPER_CCLKG_DIVIDER */
	v[5] = readl((void *)(CAR + 0x370));	/* CCLKLP_BURST_POLICY */
	v[6] = readl((void *)(FLOW + 0x02c));	/* CLUSTER_CONTROL */
	line("CAR", v, 7);

	v[0] = clock_get_rate(CLOCK_ID_XCPU);
	line("XCPU HZ", v, 1);

	v[0] = readl((void *)(CAR + 0x018));	/* CLK_OUT_ENB_U */
	v[1] = readl((void *)(CAR + 0x00c));	/* RST_DEVICES_U */
	if ((v[0] & THERM_BIT) && !(v[1] & THERM_BIT)) {
		v[2] = readl((void *)(SOCTHERM + 0x080));
		v[3] = readl((void *)(SOCTHERM + 0x084));
		v[4] = readl((void *)(SOCTHERM + 0x1c8));
		v[5] = readl((void *)(SOCTHERM + 0x1cc));
		line("THERM", v, 6);
	} else {
		line("THERM off", v, 2);
	}
	video_sync_all();
	for (i = 0; i < HOLD_SECONDS; i++)
		udelay(1000000);
	mocha_vprobe_ran = 1;
}

int __wrap_efi_watchdog_register(void)
{
	int ret = __real_efi_watchdog_register();

	mocha_vprobe();
	return ret;
}

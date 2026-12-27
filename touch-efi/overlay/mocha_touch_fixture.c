// SPDX-License-Identifier: GPL-2.0+
/* TEST ONLY. Not a model of a Tegra bus or either Mocha touch controller. */
#include <dm/device.h>
#include "mocha_touch.h"
#if !defined(CONFIG_TARGET_QEMU_ARM_32BIT) || !defined(CONFIG_MOCHA_TOUCH_QEMU)
#error This input generator is only for the ARM32 QEMU virt firmware profile.
#endif

static u8 __efi_runtime_data phase;
#ifdef CONFIG_MOCHA_TOUCH_QEMU_MMIO_TEST
/* Optional alias smoke ONLY: PrimeCell PL031 read-only peripheral ID byte. */
static void *__efi_runtime_data rtc_pid0;
#endif

int mocha_touch_platform_init(void)
{
	if (!of_machine_is_compatible("linux,dummy-virt"))
		return -1;
#ifdef CONFIG_MOCHA_TOUCH_QEMU_MMIO_TEST
	rtc_pid0 = (void *)0x09010fe0;
	if (mocha_touch_add_mmio(&rtc_pid0, sizeof(u32)) != EFI_SUCCESS)
		return -1;
#endif
	return 0;
}

unsigned int mocha_touch_platform_stage(void)
{
	return 0;
}

int mocha_touch_platform_fault(void)
{
	return 0;
}

void mocha_touch_platform_abort(void)
{
}

int mocha_touch_decoder_init(void)
{
	return 0;
}

void mocha_touch_decoder_evidence(struct mocha_touch_probe *out)
{
	*out = (struct mocha_touch_probe){ 0 };
}

int __efi_runtime mocha_touch_poll(struct mocha_touch_sample *s)
{
	u8 step = phase;

#ifdef CONFIG_MOCHA_TOUCH_QEMU_MMIO_TEST
	if ((*(volatile const u32 *)rtc_pid0 & 0xff) != 0x31)
		return -1;
#endif
	phase = (phase + 1) & 31;
	/* Driven ONLY by full reads: up at 0, press at 8, release at 12.
	 * Other reads repeat the last trusted state without advancing sequence. */
	if (step != 0 && step != 8 && step != 12)
		return 0;
	s->source = 127;
	s->down = step == 8;
	s->x = 416;
	s->y = 288;
	s->max_x = 1535;
	s->max_y = 2047;
	return 1;
}

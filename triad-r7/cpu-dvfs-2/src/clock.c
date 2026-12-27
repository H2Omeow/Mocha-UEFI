/* SPDX-License-Identifier: GPL-2.0 */
/*
 * How fast the processors run, found in two ways that know nothing of each other: by the clock registers, and by counting. This file
 * only reads. Windows itself reads the cycle counter at every change of threads, so it is on, and nothing has to be set for this.
 */
#include "soc.h"

#define KHZ_BOARD		12000u
#define KHZ_PLLP		408000u
#define COUNT_US		1000

/* What the P field of this PLL divides by (stock kernel, pllxc_p). */
static const unsigned char divides[15] = { 1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 12, 16, 20, 24, 32 };

static NTSTATUS by_registers(const u32 *c, u32 *khz)
{
	const u32 base = c[MOCHA_PLLX_BASE], burst = c[MOCHA_BURST], divider = c[MOCHA_DIVIDER];
	const u32 m = base & 0xff, n = base >> 8 & 0xff, p = base >> 20 & 15;
	u32 rate;

	if (c[MOCHA_OSC] >> 28 != 8 || burst >> 28 != 2)	/* 12 MHz; the field "run" chooses */
		return STATUS_NOT_SUPPORTED;
	switch (burst >> 4 & 15) {
	case 4:
		rate = KHZ_PLLP;
		break;
	case 8:
		if ((base & (PLL_BYPASS | PLL_ENABLE | PLL_LOCK)) != (PLL_ENABLE | PLL_LOCK) || !m || !n || p >= sizeof(divides))
			return STATUS_NOT_SUPPORTED;
		rate = KHZ_BOARD * n / m / divides[p];
		break;
	default:
		return STATUS_NOT_SUPPORTED;
	}
	if (divider >> 31)
		rate = rate / ((divider & 0xff) + 1) * ((divider >> 8 & 0xff) + 1);
	*khz = rate;
	return STATUS_SUCCESS;
}

/* The cycle counter of this processor. Not inlined: the test on the computer puts its own counter here. */
__declspec(noinline) u32 cycles(void)
{
	return __builtin_arm_mrc(15, 0, 9, 13, 0);
}

__declspec(noinline) u32 counter_setting(void)
{
	return (__builtin_arm_mrc(15, 0, 9, 12, 0) & 0xf) | (__builtin_arm_mrc(15, 0, 9, 12, 1) & 1u << 31);
}

/* Time and cycles of the same moment: the time before and after must be next to each other. */
static BOOLEAN both(s64 *time, u32 *count, LARGE_INTEGER *frequency)
{
	s64 before, after;
	int i;

	for (i = 0; i < 20; ++i) {
		before = KeQueryPerformanceCounter(frequency).QuadPart;
		*count = cycles();
		after = KeQueryPerformanceCounter(NULL).QuadPart;
		if ((after - before) * 500000 <= frequency->QuadPart) {		/* 2 us */
			*time = before + (after - before) / 2;
			return TRUE;
		}
	}
	return FALSE;
}

/* On the processor that it is called on. us: how long KeStallExecutionProcessor(COUNT_US) was. */
static NTSTATUS count(u32 *khz, u32 *us)
{
	LARGE_INTEGER frequency;
	s64 t0, t1;
	u32 c0, c1, setting;
	NTSTATUS status = STATUS_IO_TIMEOUT;
	KIRQL irql;

	KeRaiseIrql(DISPATCH_LEVEL, &irql);
	setting = counter_setting();
	if (!(setting & 1) || !(setting >> 31)) {
		status = STATUS_NOT_SUPPORTED;
	} else if (both(&t0, &c0, &frequency)) {
		KeStallExecutionProcessor(COUNT_US);
		if (both(&t1, &c1, &frequency) && t1 > t0) {
			u64 n = (u64)(c1 - c0) << (setting & 8 ? 6 : 0);	/* it may count every 64th only */

			*khz = (u32)(n * (u64)frequency.QuadPart / (u64)(t1 - t0) / 1000);
			*us = (u32)((t1 - t0) * 1000000 / frequency.QuadPart);
			status = STATUS_SUCCESS;
		}
	}
	KeLowerIrql(irql);
	return status;
}

/* On each processor in turn. us: the shortest wait of them. */
NTSTATUS clock_count(u32 *processors, u32 khz[4], u32 *us)
{
	GROUP_AFFINITY only, before;
	NTSTATUS status = STATUS_SUCCESS;
	u32 i, one;

	*processors = KeQueryActiveProcessorCount(NULL);
	if (*processors > 4)
		*processors = 4;
	*us = ~0u;
	for (i = 0; i < *processors && NT_SUCCESS(status); ++i) {
		RtlZeroMemory(&only, sizeof(only));
		only.Mask = (KAFFINITY)1 << i;
		KeSetSystemGroupAffinityThread(&only, &before);
		status = count(&khz[i], &one);
		KeRevertToUserGroupAffinityThread(&before);
		if (NT_SUCCESS(status) && one < *us)
			*us = one;
	}
	return status;
}

void clock_read(struct soc *s, struct mocha_cpu_reading *r)
{
	static const unsigned short where[MOCHA_CLOCKS] = {
		[MOCHA_OSC] = OSC_CTRL, [MOCHA_PLLX_BASE] = PLLX_BASE, [MOCHA_PLLX_MISC] = PLLX_MISC, [MOCHA_PLLX_MISC2] = PLLX_MISC2,
		[MOCHA_PLLX_MISC3] = PLLX_MISC3, [MOCHA_BURST] = CCLKG_BURST, [MOCHA_DIVIDER] = CCLKG_DIVIDER, [MOCHA_PLLP_BASE] = PLLP_BASE,
	};
	u32 i, us;

	for (i = 0; i < MOCHA_CLOCKS; ++i)
		r->clock[i] = rd(s->car, where[i]);
	r->clocks = by_registers(r->clock, &r->khz);

	r->counted = clock_count(&r->processors, r->counted_khz, &us);
}

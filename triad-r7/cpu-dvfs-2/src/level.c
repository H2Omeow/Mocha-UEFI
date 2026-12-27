/* SPDX-License-Identifier: GPL-2.0 */
/*
 * The three speeds that need no more voltage than the tablet starts with. All four processors have one clock, from PLLX.
 *
 * The way there is that of the stock kernel for this chip (tegra12_cpu_clk_set_plls(), tegra12_pllxc_clk_set_rate(), with its
 * PLLXC_USE_DYN_RAMP 0) and of the firmware (../../cpu-freq-1020-2): the processors go to PLLP, 408 MHz, PLLX gets its new
 * numbers and locks, and they go back to it. All of them keep running meanwhile, only slower. If the new numbers do not lock,
 * the old speed is set up again; if that does not lock either, they stay at 408 MHz and nothing is tried any more.
 *
 * Voltage: 1428 MHz asks for 990 mV (stock kernel, tegra12_dvfs.c), and the supply stands at 1.00 V or more. The firmware goes to
 * 1020 MHz only after it has read that from the power chip, and nobody writes to that supply afterwards. So PLLX as the firmware
 * leaves it at 1020 MHz is the proof, and without it nothing is changed here.
 */
#include "soc.h"

#define ON_PLLX			0x20008888u	/* state "run", all four sources PLLX */
#define ON_PLLP			0x20008848u	/* the source of "run" is PLLP; as the firmware does it */
#define UNDIVIDED		0x80000000u
#define PLLX_IDDQ		(1u << 3)
#define PLLX_LOCK_OVERRIDE	(1u << 4)
#define L2_DATA_LATENCY		2		/* what the stock kernel wants there, at every speed */
#define COOLER			3000		/* below the limit, to go up */

static const struct { u32 khz, base; } levels[] = {		/* 12 MHz * N / P; the oscillator of the PLL stays above 1200 MHz */
	{ 1020000, PLL_ENABLE | 1u << 20 | 170u << 8 | 1 },
	{ 1224000, PLL_ENABLE | 0u << 20 | 102u << 8 | 1 },
	{ 1428000, PLL_ENABLE | 0u << 20 | 119u << 8 | 1 },
};

/* Shared by the four processors. Not inlined: the test on the computer puts its own answer here. */
__declspec(noinline) u32 l2_setting(void)
{
	return __builtin_arm_mrc(15, 1, 9, 0, 2);
}

/* Is everything as this driver believes it to be? Reads only. The way back does not depend on the L2 cache. */
static NTSTATUS as_expected(struct soc *s, BOOLEAN up)
{
	const u32 pllp = rd(s->car, PLLP_BASE), n = pllp >> 8 & 0x3ff, m = pllp & 0x1f;

	s->level_at = MOCHA_LEVEL_BOARD;
	if (rd(s->car, OSC_CTRL) >> 28 != 8)
		return STATUS_NOT_SUPPORTED;
	s->level_at = MOCHA_LEVEL_PLLP;
	if ((pllp & (PLL_BYPASS | PLL_ENABLE | PLL_LOCK)) != (PLL_ENABLE | PLL_LOCK) || (pllp >> 20 & 7) || !m || 12 * n != 408 * m)
		return STATUS_NOT_SUPPORTED;
	s->level_at = MOCHA_LEVEL_PLLX;
	if (rd(s->car, PLLX_BASE) != (levels[s->level].base | PLL_LOCK) || (rd(s->car, PLLX_MISC2) & PLLX_LOCK_OVERRIDE) ||
	    (rd(s->car, PLLX_MISC3) & PLLX_IDDQ))
		return STATUS_NOT_SUPPORTED;
	s->level_at = MOCHA_LEVEL_SOURCE;
	if (rd(s->car, CCLKG_BURST) != ON_PLLX || rd(s->car, CCLKG_DIVIDER) != UNDIVIDED)
		return STATUS_NOT_SUPPORTED;
	s->level_at = MOCHA_LEVEL_L2;
	s->l2 = l2_setting();
	return up && (s->l2 & 7) != L2_DATA_LATENCY ? STATUS_NOT_SUPPORTED : STATUS_SUCCESS;
}

/* The processors are on PLLP. */
static BOOLEAN lock(struct soc *s, u32 base)
{
	int i;

	wr(s->car, PLLX_BASE, rd(s->car, PLLX_BASE) & ~(PLL_ENABLE | PLL_LOCK));
	(void)rd(s->car, PLLX_BASE);
	KeStallExecutionProcessor(2);
	wr(s->car, PLLX_BASE, base & ~PLL_ENABLE);
	(void)rd(s->car, PLLX_BASE);
	KeStallExecutionProcessor(2);
	wr(s->car, PLLX_BASE, base);
	for (i = 0; i < 100; ++i) {				/* the stock kernel gives it 300 us */
		KeStallExecutionProcessor(5);
		if (rd(s->car, PLLX_BASE) & PLL_LOCK) {
			KeStallExecutionProcessor(50);
			return rd(s->car, PLLX_BASE) == (base | PLL_LOCK);
		}
	}
	return FALSE;
}

static NTSTATUS change(struct soc *s, int to)
{
	NTSTATUS status = STATUS_SUCCESS;
	KIRQL irql;

	KeRaiseIrql(DISPATCH_LEVEL, &irql);			/* nobody comes between; the other processors go on */
	wr(s->car, CCLKG_BURST, ON_PLLP);
	if (rd(s->car, CCLKG_BURST) != ON_PLLP) {		/* PLLX must not stop under the processors */
		wr(s->car, CCLKG_BURST, ON_PLLX);
		KeLowerIrql(irql);
		return STATUS_IO_DEVICE_ERROR;
	}
	KeStallExecutionProcessor(2);
	if (!lock(s, levels[to].base)) {
		status = STATUS_IO_TIMEOUT;
		to = 0;
		if (!lock(s, levels[0].base))
			to = MOCHA_NO_LEVEL;
	}
	s->level = to;
	if (to != MOCHA_NO_LEVEL) {
		wr(s->car, CCLKG_BURST, ON_PLLX);
		(void)rd(s->car, CCLKG_BURST);
		KeStallExecutionProcessor(2);
	}
	++s->changes;
	KeLowerIrql(irql);
	return status;
}

/* The processors' own counters know nothing of the registers. And 1000 us must still be 1000: every driver waits with that function. */
static NTSTATUS measure(struct soc *s)
{
	const u32 want = levels[s->level].khz;
	u32 khz[4], n, i, tries = 0;
	NTSTATUS status;

	do
		status = clock_count(&n, khz, &s->stall_us);
	while (status == STATUS_IO_TIMEOUT && ++tries < 5);	/* too many interrupts */
	for (i = 0; i < n && NT_SUCCESS(status); ++i)
		if (khz[i] < want - want / 100 || khz[i] > want + want / 100)
			status = STATUS_DEVICE_DATA_ERROR;
	return NT_SUCCESS(status) && s->stall_us < 990 ? STATUS_DEVICE_DATA_ERROR : status;
}

NTSTATUS level_start(struct soc *s)
{
	s->level = 0;
	s->limit = HOT_DEGREES * 1000;
	s->level_status = as_expected(s, TRUE);
	if (NT_SUCCESS(s->level_status))
		s->level_at = MOCHA_LEVEL_DONE;
	return s->level_status;
}

/* Back to the speed of the firmware. why: MOCHA_BACK_..., 0 if somebody asked for it. */
void level_back(struct soc *s, u32 why)
{
	NTSTATUS status;

	if (s->level <= 0)
		return;
	s->back = why;
	status = as_expected(s, FALSE);
	if (NT_SUCCESS(status)) {
		s->level_at = MOCHA_LEVEL_CHANGE;
		status = change(s, 0);
	}
	if (NT_SUCCESS(status))
		s->level_at = MOCHA_LEVEL_DONE;
	s->level_status = status;
}

NTSTATUS level_set(struct soc *s, u32 khz, s32 limit)
{
	NTSTATUS status;
	int to;
	s32 t;

	for (to = 0; to < (int)RTL_NUMBER_OF(levels) && levels[to].khz != khz; ++to)
		;
	if (to == (int)RTL_NUMBER_OF(levels) || limit > HOT_DEGREES * 1000 || limit < 0)
		return STATUS_INVALID_PARAMETER;
	if (!to) {
		level_back(s, 0);
		return s->level_status;
	}
	if (!NT_SUCCESS(s->level_status) || s->level < 0)
		return STATUS_DEVICE_NOT_READY;			/* something went wrong before: no more changes */
	if (!limit)
		limit = HOT_DEGREES * 1000;
	if (!trip_armed(s) || !thermal_hottest(s, &t))
		return STATUS_DEVICE_NOT_READY;
	if (t > limit - COOLER)
		return STATUS_DEVICE_BUSY;
	s->limit = limit;
	s->back = 0;
	if (to == s->level)
		return STATUS_SUCCESS;

	status = as_expected(s, TRUE);
	if (NT_SUCCESS(status)) {
		s->level_at = MOCHA_LEVEL_CHANGE;
		status = change(s, to);
	}
	if (NT_SUCCESS(status)) {
		s->level_at = MOCHA_LEVEL_MEASURE;
		status = measure(s);
		if (!NT_SUCCESS(status)) {
			level_back(s, MOCHA_BACK_WRONG);
			s->level_at = MOCHA_LEVEL_MEASURE;
		}
	} else if (s->level != to) {
		s->back = MOCHA_BACK_NO_LOCK;
	}
	if (NT_SUCCESS(status))
		s->level_at = MOCHA_LEVEL_DONE;
	return s->level_status = status;
}

/* Ten times a second. */
void level_watch(struct soc *s)
{
	s32 t;
	const BOOLEAN known = thermal_hottest(s, &t);

	if (s->level <= 0)
		return;
	if (!known || !trip_armed(s))
		level_back(s, MOCHA_BACK_NO_TEMPERATURE);
	else if (t >= s->limit)
		level_back(s, MOCHA_BACK_HOT);
	else if (s->back)
		level_back(s, s->back);				/* it did not work the first time */
}

void level_read(struct soc *s, struct mocha_cpu_reading *r)
{
	r->level = s->level_status;
	r->level_at = s->level_at;
	r->level_khz = s->level < 0 ? 408000 : levels[s->level].khz;
	r->back = s->back;
	r->changes = s->changes;
	r->limit = s->limit;
	r->hottest = s->hottest;
	r->trip = trip_armed(s) ? STATUS_SUCCESS : NT_SUCCESS(s->trip_status) ? STATUS_DEVICE_NOT_READY : s->trip_status;
	r->l2 = s->l2;
	r->stall_us = s->stall_us;
}

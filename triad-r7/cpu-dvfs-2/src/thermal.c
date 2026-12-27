/* SPDX-License-Identifier: GPL-2.0 */
/*
 * The temperature block (SOC_THERM). The firmware leaves its clock off. To read a temperature, the block needs its two clocks,
 * and each sensor needs its settings and the calibration that the factory burnt into the fuses. The switch-off that the block
 * can do by itself is in trip.c; its slowing down stays off, as after the reset.
 *
 * Settings and arithmetic are those of Linux (drivers/thermal/tegra/soctherm-fuse.c, tegra124-soctherm.c), which are the same as
 * the stock kernel's (tegra11_soctherm.c) with its table "new CP1/CP2". The stock kernel has a second table for older chips; the
 * fuses are part of the answer, so that a temperature can be calculated again with that one.
 */
#include "soc.h"

#define SENSOR(i)		(0xc0 + 0x20 * (i))
#define   CONFIG0		0x00
#define   CONFIG1		0x04
#define   CONFIG2		0x08
#define   STATUS0		0x0c
#define   STATUS1		0x10
#define PDIV			0x1c0
#define TEMP1			0x1c8
#define TEMP2			0x1cc
#define VALID			(1u << 31)

#define TALL			16300u
#define TSAMPLE			120
#define TSAMPLE_ATE		480
#define CONFIG1_WANTED		(1u << 31 | 1u << 24 | 1u << 15 | (TSAMPLE - 1))	/* on, ten_count 1, tiddq 1 */
#define PDIV_WANTED		0x8888u		/* 8 for each of the four groups; the factory used 8 as well */

#define THERMAL_51_MHZ		(2u << 29 | 14)	/* PLLP, 408 MHz / 8 */
#define SENSORS_400_KHZ		(4u << 29 | 58)	/* the 12 MHz of the board / 30 */

#define FIRST_MS		500		/* a round of the sensors takes 41 ms */
#define COEFFICIENT		1000000

static const struct { u32 fuse; s32 alpha, beta; } known[MOCHA_SENSORS] = {
	[MOCHA_CPU0] = { 0x198, 1135400, -6266900 },
	[MOCHA_CPU1] = { 0x184, 1122220, -5700700 },
	[MOCHA_CPU2] = { 0x188, 1127000, -6768200 },
	[MOCHA_CPU3] = { 0x22c, 1110900, -6232000 },
	[MOCHA_MEM0] = { 0x258, 1122300, -5936400 },
	[MOCHA_MEM1] = { 0x25c, 1145700, -7124600 },
	[MOCHA_GPU]  = { 0x254, 1120100, -6000500 },
	[MOCHA_PLLX] = { 0x260, 1106500, -6729300 },
};

static const u32 other_fuses[MOCHA_FUSE_SENSOR] = {
	[MOCHA_FUSE_SKU] = 0x110, [MOCHA_FUSE_SPEEDO0] = 0x114, [MOCHA_FUSE_SPEEDO1] = 0x12c, [MOCHA_FUSE_SPEEDO2] = 0x130,
	[MOCHA_FUSE_IDDQ] = 0x118, [MOCHA_FUSE_FT_REV] = 0x128, [MOCHA_FUSE_COMMON] = 0x280, [MOCHA_FUSE_REALIGN] = 0x2fc,
};

static s32 with_sign(u32 v, int bits)
{
	return (s32)(v << (32 - bits)) >> (32 - bits);
}

/* Linux' div64_s64_precise(). It never rounds up, and that makes the temperatures 1 degree lower on average, 2 at most. It stays as it
 * is: Android's limits were chosen with the same arithmetic. */
static s64 divide(s64 a, s64 b)
{
	return ((a << 16) * 2 + 1) / (2 * b) >> 16;
}

/* Slope and offset for the hardware, out of the fuses of one sensor. */
static NTSTATUS calibrate(const u32 *fuses, int i, u32 *result)
{
	const u32 common = fuses[MOCHA_FUSE_COMMON], own = fuses[MOCHA_FUSE_SENSOR + i];
	const s32 cold = 2 * 25 + with_sign(fuses[MOCHA_FUSE_REALIGN], 6);	/* half degrees */
	const s32 hot = 2 * 105 + with_sign(common >> 21, 5);
	const s32 at_cold = (s32)(common & 0x3ff) * 64 + with_sign(own, 13);
	const s32 at_hot = (s32)(common >> 10 & 0x7ff) * 32 + with_sign(own >> 13, 13);
	const s32 counts = at_hot - at_cold;
	s64 a, b;

	if (!(common & 0x3ff) || !(common >> 10 & 0x7ff) || counts <= 0)
		return STATUS_DEVICE_DATA_ERROR;
	a = divide((s64)(hot - cold) * 8192 * 8 * TSAMPLE_ATE, (s64)counts * TSAMPLE * 8);
	b = divide((s64)at_hot * cold - (s64)at_cold * hot, counts);	/* no fuses make any of this larger than 63 bits */
	a = divide(a * known[i].alpha, COEFFICIENT);
	b = divide(b * known[i].alpha + known[i].beta, COEFFICIENT);
	if (a <= 0 || a > 0x7fff || b < -0x8000 || b > 0x7fff)
		return STATUS_DEVICE_DATA_ERROR;
	*result = (u32)a << 16 | ((u32)b & 0xffff);
	return STATUS_SUCCESS;
}

/* The fuse registers answer only with their clock on, and are hidden by one bit. Both are put back. */
static void read_fuses(struct soc *s)
{
	const u32 clock = rd(s->car, ENB_H) & H_FUSE, seen = rd(s->car, MISC_ENB);
	int i;

	if (!clock)
		wr(s->car, ENB_H_SET, H_FUSE);
	if (!(seen & 1u << 28))
		wr(s->car, MISC_ENB, seen | 1u << 28);
	(void)rd(s->car, ENB_H);
	KeStallExecutionProcessor(5);
	for (i = 0; i < MOCHA_FUSE_SENSOR; ++i)
		s->fuses[i] = rd(s->fuse, 0x800 + other_fuses[i]);
	for (i = 0; i < MOCHA_SENSORS; ++i)
		s->fuses[MOCHA_FUSE_SENSOR + i] = rd(s->fuse, 0x800 + known[i].fuse);
	if (!(seen & 1u << 28))
		wr(s->car, MISC_ENB, seen);
	if (!clock)
		wr(s->car, ENB_H_CLR, H_FUSE);
}

/* Without clock, or in reset, a read of the block would stop the processor for good. */
BOOLEAN thermal_runs(struct soc *s)
{
	return (rd(s->car, ENB_U) & U_THERMAL) && !(rd(s->car, RST_U) & U_THERMAL) &&
	       (rd(s->car, ENB_V) & V_TSENSOR) && !(rd(s->car, RST_V) & V_TSENSOR);
}

static NTSTATUS clocks_on(struct soc *s)
{
	s->source_thermal = rd(s->car, SOURCE_THERMAL);
	s->source_sensors = rd(s->car, SOURCE_TSENSOR);
	s->sensor_clock = (rd(s->car, ENB_V) & V_TSENSOR) != 0;
	s->ours = TRUE;
	wr(s->car, RST_U_SET, U_THERMAL);
	wr(s->car, RST_V_SET, V_TSENSOR);
	wr(s->car, SOURCE_THERMAL, THERMAL_51_MHZ);
	wr(s->car, SOURCE_TSENSOR, SENSORS_400_KHZ);
	wr(s->car, ENB_U_SET, U_THERMAL);
	wr(s->car, ENB_V_SET, V_TSENSOR);
	(void)rd(s->car, ENB_V);
	KeStallExecutionProcessor(10);
	wr(s->car, RST_V_CLR, V_TSENSOR);
	wr(s->car, RST_U_CLR, U_THERMAL);
	(void)rd(s->car, RST_U);
	KeStallExecutionProcessor(10);
	return thermal_runs(s) && rd(s->car, SOURCE_THERMAL) == THERMAL_51_MHZ && rd(s->car, SOURCE_TSENSOR) == SENSORS_400_KHZ ?
	       STATUS_SUCCESS : STATUS_IO_DEVICE_ERROR;
}

static NTSTATUS sensors_on(struct soc *s)
{
	int i;

	wr(s->thermal, PDIV, PDIV_WANTED);
	for (i = 0; i < MOCHA_SENSORS; ++i) {
		wr(s->thermal, SENSOR(i) + CONFIG0, TALL << 8);
		wr(s->thermal, SENSOR(i) + CONFIG1, CONFIG1_WANTED);
		wr(s->thermal, SENSOR(i) + CONFIG2, s->calibration[i]);
	}
	if ((rd(s->thermal, PDIV) & 0xffff) != PDIV_WANTED)
		return STATUS_IO_DEVICE_ERROR;
	for (i = 0; i < MOCHA_SENSORS; ++i)
		if (rd(s->thermal, SENSOR(i) + CONFIG2) != s->calibration[i])
			return STATUS_IO_DEVICE_ERROR;
	return STATUS_SUCCESS;
}

static u32 all_valid(struct soc *s)
{
	u32 valid = 0;
	int i;

	for (i = 0; i < MOCHA_SENSORS; ++i)
		valid |= (rd(s->thermal, SENSOR(i) + STATUS1) >> 31) << i;
	return valid;
}

static NTSTATUS start(struct soc *s)
{
	LARGE_INTEGER ten_ms;
	NTSTATUS status;
	u32 pllp;
	int i;

	s->thermal_at = MOCHA_AT_SOURCES;
	pllp = rd(s->car, PLLP_BASE);
	if (rd(s->car, OSC_CTRL) >> 28 != 8 || (pllp & (PLL_BYPASS | PLL_ENABLE | PLL_LOCK)) != (PLL_ENABLE | PLL_LOCK))
		return STATUS_DEVICE_CONFIGURATION_ERROR;

	s->thermal_at = MOCHA_AT_FREE;
	if (rd(s->car, ENB_U) & U_THERMAL)		/* somebody else works with it */
		return STATUS_DEVICE_BUSY;

	s->thermal_at = MOCHA_AT_FUSES;
	read_fuses(s);
	for (i = 0; i < MOCHA_SENSORS; ++i) {
		status = calibrate(s->fuses, i, &s->calibration[i]);
		if (!NT_SUCCESS(status))
			return status;
	}

	s->thermal_at = MOCHA_AT_CLOCKS;
	status = clocks_on(s);
	if (!NT_SUCCESS(status))
		return status;

	s->thermal_at = MOCHA_AT_SENSORS;
	status = sensors_on(s);
	if (!NT_SUCCESS(status))
		return status;

	s->thermal_at = MOCHA_AT_FIRST;
	ten_ms.QuadPart = -100000;
	for (i = 0; all_valid(s) != 0xff; i += 10) {
		if (i >= FIRST_MS)
			return STATUS_IO_TIMEOUT;
		KeDelayExecutionThread(KernelMode, FALSE, &ten_ms);
	}
	s->thermal_at = MOCHA_AT_DONE;
	return STATUS_SUCCESS;
}

NTSTATUS thermal_start(struct soc *s)
{
	s->thermal_status = start(s);
	if (!NT_SUCCESS(s->thermal_status))
		thermal_stop(s);
	return s->thermal_status;
}

/* As it was found: reset, so that no setting stays behind, and without clocks. */
void thermal_stop(struct soc *s)
{
	if (!s->ours)
		return;
	s->ours = FALSE;
	wr(s->car, RST_U_SET, U_THERMAL);
	wr(s->car, RST_V_SET, V_TSENSOR);
	(void)rd(s->car, RST_V);
	KeStallExecutionProcessor(10);
	wr(s->car, RST_V_CLR, V_TSENSOR);
	wr(s->car, RST_U_CLR, U_THERMAL);
	(void)rd(s->car, RST_U);
	KeStallExecutionProcessor(10);
	wr(s->car, ENB_U_CLR, U_THERMAL);
	if (!s->sensor_clock)
		wr(s->car, ENB_V_CLR, V_TSENSOR);
	wr(s->car, SOURCE_THERMAL, s->source_thermal);
	wr(s->car, SOURCE_TSENSOR, s->source_sensors);
	(void)rd(s->car, ENB_U);
}

/* Whole degrees in the upper byte, bit 7 is another half, bit 0 the sign. */
static s32 celsius(u32 v)
{
	const s32 t = (s32)(v >> 8 & 0xff) * 1000 + (v & 0x80 ? 500 : 0);

	return v & 1 ? -t : t;
}

BOOLEAN thermal_hottest(struct soc *s, s32 *t)
{
	u32 v;
	int i;

	*t = -1000000;
	if (!NT_SUCCESS(s->thermal_status) || !thermal_runs(s))
		return FALSE;
	for (i = 0; i < MOCHA_SENSORS; ++i) {
		v = rd(s->thermal, SENSOR(i) + STATUS1);
		if (!(v & VALID))
			return FALSE;
		if (celsius(v) > *t)
			*t = celsius(v);
	}
	if (*t > s->hottest)
		s->hottest = *t;
	return TRUE;
}

/* What the block itself makes of its sensors: processors, graphics, memory, PLLX. */
static void groups(struct soc *s, int t[MOCHA_ZONES])
{
	const u32 one = rd(s->thermal, TEMP1), two = rd(s->thermal, TEMP2);

	t[MOCHA_ZONE_CPU] = celsius(one >> 16);
	t[MOCHA_ZONE_GPU] = celsius(one);
	t[MOCHA_ZONE_MEM] = celsius(two >> 16);
	t[MOCHA_ZONE_PLL] = celsius(two);
}

s32 thermal_hottest_group(struct soc *s)
{
	int t[MOCHA_ZONES], i;

	groups(s, t);
	for (i = 1; i < MOCHA_ZONES; ++i)
		if (t[i] > t[0])
			t[0] = t[i];
	return t[0];
}

void thermal_read(struct soc *s, struct mocha_cpu_reading *r)
{
	u32 v;
	int i;

	r->thermal = s->thermal_status;
	r->thermal_at = s->thermal_at;
	RtlCopyMemory(r->fuse, s->fuses, sizeof(r->fuse));
	RtlCopyMemory(r->calibration, s->calibration, sizeof(r->calibration));
	if (!NT_SUCCESS(s->thermal_status))
		return;
	if (!thermal_runs(s)) {
		r->thermal = STATUS_DEVICE_NOT_READY;		/* somebody has switched it off; not touched any more */
		return;
	}
	for (i = 0; i < MOCHA_SENSORS; ++i) {
		v = rd(s->thermal, SENSOR(i) + STATUS1);
		r->raw[i] = rd(s->thermal, SENSOR(i) + STATUS0);
		if (v & VALID) {
			r->valid |= 1u << i;
			r->sensor[i] = celsius(v);
		}
	}
	groups(s, r->zone);
}

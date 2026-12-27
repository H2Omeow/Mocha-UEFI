/* SPDX-License-Identifier: GPL-2.0 */
/*
 * The switch-off of the chip itself: when a group of sensors reaches TRIP_DEGREES, the temperature block tells the power management
 * unit, and that one sends "off" to the power chip and resets the processors. No program takes part, so it also works when Windows
 * stands still. Order and values: the stock kernel, prog_hw_shutdown(), tegra_pmc_enable_thermal_trip(),
 * tegra_pmc_config_thermal_trip() with the board's tpdata_palmas; 97 degrees is the lower one of the board's two limits.
 */
#include "soc.h"

#define TRIP			0x080
#define TRIP_GROUPS		(1u << 27 | 1u << 26 | 1u << 25 | 1u << 24)	/* memory, graphics, processors, PLLX */
#define TRIP_WANTED		(TRIP_GROUPS | TRIP_DEGREES << 16 | TRIP_DEGREES << 8 | TRIP_DEGREES)
#define FAR_BELOW		((s32)TRIP_DEGREES * 1000 - 15000)

#define SENSOR_CTRL		0x5b0		/* the power management unit begins at 0x400 of its page */
#define   SCRATCH_CLOSED	(1u << 2)
#define   RESET_WHEN_HOT	(1u << 1)
#define SCRATCH54		0x658
#define SCRATCH55		0x65c

#define POWER_CHIP		0x58
#define POWER_CHIP_OFF		0xa0		/* DEV_CTRL; 0 is off */
#define ON_I2C5			(4u << 27)
#define RESET_TOO		(1u << 31)

static u32 with_checksum(u32 first, u32 v)
{
	const u32 sum = (first & 0xff) + (first >> 8 & 0xff) + (v & 0xff) + (v >> 8 & 0xff) + (v >> 24);

	return v | ((0u - sum) & 0xff) << 16;
}

NTSTATUS trip_on(struct soc *s)
{
	const u32 first = POWER_CHIP_OFF, second = with_checksum(first, RESET_TOO | ON_I2C5 | POWER_CHIP);
	s32 t;

	/* A limit that is reached already would switch the tablet off at once. The block compares the groups, not the sensors. */
	if (!thermal_hottest(s, &t))
		return s->trip_status = STATUS_DEVICE_NOT_READY;
	if (t > FAR_BELOW || thermal_hottest_group(s) > FAR_BELOW)
		return s->trip_status = STATUS_DEVICE_BUSY;

	s->pmc_before[0] = rd(s->pmc, SENSOR_CTRL);
	s->pmc_before[1] = rd(s->pmc, SCRATCH54);
	s->pmc_before[2] = rd(s->pmc, SCRATCH55);
	s->trip_ours = TRUE;
	wr(s->pmc, SENSOR_CTRL, (s->pmc_before[0] & ~SCRATCH_CLOSED) | RESET_WHEN_HOT);
	wr(s->pmc, SCRATCH54, first);
	wr(s->pmc, SCRATCH55, second);
	if (rd(s->pmc, SCRATCH54) == first && rd(s->pmc, SCRATCH55) == second && (rd(s->pmc, SENSOR_CTRL) & RESET_WHEN_HOT)) {
		wr(s->thermal, TRIP, TRIP_WANTED);
		if (rd(s->thermal, TRIP) == TRIP_WANTED)
			return s->trip_status = STATUS_SUCCESS;
	}
	trip_off(s);
	return s->trip_status = STATUS_IO_DEVICE_ERROR;
}

/* While the temperature block still has its clock. */
void trip_off(struct soc *s)
{
	if (!s->trip_ours)
		return;
	s->trip_ours = FALSE;
	s->trip_status = STATUS_DEVICE_NOT_READY;
	if (thermal_runs(s)) {
		wr(s->thermal, TRIP, 0);
		(void)rd(s->thermal, TRIP);
	}
	wr(s->pmc, SCRATCH55, s->pmc_before[2]);
	wr(s->pmc, SCRATCH54, s->pmc_before[1]);
	wr(s->pmc, SENSOR_CTRL, s->pmc_before[0]);
	(void)rd(s->pmc, SENSOR_CTRL);
}

BOOLEAN trip_armed(struct soc *s)
{
	return s->trip_ours && thermal_runs(s) && rd(s->thermal, TRIP) == TRIP_WANTED;
}

/* SPDX-License-Identifier: GPL-2.0 */
/* The registers that this driver uses. Names and places: the stock kernel (arch/arm/mach-tegra/tegra12_clocks.c,
 * tegra11_soctherm.c, tegra12_speedo.c), the temperature block also as in Linux (drivers/thermal/tegra). */
#ifndef MOCHA_CPU_SOC_H
#define MOCHA_CPU_SOC_H
#include <ntddk.h>
#include "mocha_cpu_abi.h"

typedef unsigned int u32;
typedef int s32;
typedef long long s64;
typedef unsigned long long u64;

struct soc {
	PUCHAR car, fuse, thermal, bus, pmc;
	u32 fuses[MOCHA_FUSES], calibration[MOCHA_SENSORS];
	int thermal_status, thermal_at;
	u32 source_thermal, source_sensors;	/* the two clock sources as they were found */
	BOOLEAN ours;				/* the temperature block was off and runs for this driver now */
	BOOLEAN sensor_clock;			/* the sensors' own clock was on before */
	PKEVENT bus_lock;
	HANDLE bus_lock_handle;
	u32 bus_failures;			/* in a row */
	s32 hottest;
	int trip_status;
	BOOLEAN trip_ours;
	u32 pmc_before[3];
	int level;				/* in the table of level.c, or MOCHA_NO_LEVEL */
	int level_status, level_at;
	u32 back, changes, l2, stall_us;
	s32 limit;
};

#define MOCHA_NO_LEVEL	(-1)		/* PLLX did not lock, the processors stay on PLLP */
#define HOT_DEGREES	73		/* Android's first limit on this board begins to slow down here */
#define TRIP_DEGREES	97u

static __forceinline u32 rd(PUCHAR base, u32 r) { return READ_REGISTER_ULONG((PULONG)(base + r)); }
static __forceinline void wr(PUCHAR base, u32 r, u32 v) { WRITE_REGISTER_ULONG((PULONG)(base + r), v); }

#define CAR_BASE		0x60006000
#define   RST_H			0x008
#define   RST_U			0x00c
#define   ENB_H			0x014
#define   ENB_U			0x018
#define   MISC_ENB		0x048		/* bit 28: the fuse registers can be seen */
#define   OSC_CTRL		0x050
#define   PLLP_BASE		0x0a0
#define   PLLX_BASE		0x0e0
#define   PLLX_MISC		0x0e4
#define   PLL_BYPASS		(1u << 31)
#define   PLL_ENABLE		(1u << 30)
#define   PLL_LOCK		(1u << 27)
#define   RST_U_SET		0x310
#define   RST_U_CLR		0x314
#define   ENB_H_SET		0x328
#define   ENB_H_CLR		0x32c
#define   ENB_U_SET		0x330
#define   ENB_U_CLR		0x334
#define   RST_V			0x358
#define   ENB_V			0x360
#define   CCLKG_BURST		0x368
#define   CCLKG_DIVIDER		0x36c
#define   SOURCE_TSENSOR	0x3b8
#define   RST_V_SET		0x430
#define   RST_V_CLR		0x434
#define   ENB_V_SET		0x440
#define   ENB_V_CLR		0x444
#define   PLLX_MISC2		0x514
#define   PLLX_MISC3		0x518
#define   SOURCE_THERMAL	0x644
#define   H_FUSE		(1u << 7)
#define   U_THERMAL		(1u << 14)
#define   V_TSENSOR		(1u << 4)

#define FUSE_PAGE		0x7000f000	/* the fuses begin at 0x800 */
#define THERMAL_BASE		0x700e2000
#define BUS_BASE		0x7000d000	/* I2C5 */
#define PMC_PAGE		0x7000e000
#define PAGE_BYTES		0x1000

NTSTATUS soc_map(struct soc *s);
void soc_unmap(struct soc *s);

NTSTATUS thermal_start(struct soc *s);
void thermal_stop(struct soc *s);
void thermal_read(struct soc *s, struct mocha_cpu_reading *r);
BOOLEAN thermal_runs(struct soc *s);
BOOLEAN thermal_hottest(struct soc *s, s32 *t);	/* FALSE: not all of them have a temperature */

s32 thermal_hottest_group(struct soc *s);

NTSTATUS trip_on(struct soc *s);
void trip_off(struct soc *s);
BOOLEAN trip_armed(struct soc *s);

NTSTATUS level_start(struct soc *s);
NTSTATUS level_set(struct soc *s, u32 khz, s32 limit);
void level_back(struct soc *s, u32 why);
void level_watch(struct soc *s);
void level_read(struct soc *s, struct mocha_cpu_reading *r);

void clock_read(struct soc *s, struct mocha_cpu_reading *r);
NTSTATUS clock_count(u32 *processors, u32 khz[4], u32 *us);

void rail_read(struct soc *s, struct mocha_cpu_reading *r);
void rail_close(struct soc *s);

#endif

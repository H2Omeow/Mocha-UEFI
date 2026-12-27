/* What a program can ask mochacpu.sys. One request, one answer of a fixed size:
 *
 *   CreateFileW(L"\\\\.\\MochaCpu", GENERIC_READ, share both, ...), DeviceIoControl(MOCHA_CPU_READ, nothing in, struct out)
 *
 * No administrator is needed for it. An answer is up to a quarter of a second old. */
#ifndef MOCHA_CPU_ABI_H
#define MOCHA_CPU_ABI_H

#define MOCHA_CPU_READ 0x00226000u	/* CTL_CODE(FILE_DEVICE_UNKNOWN, 0x800, METHOD_BUFFERED, FILE_READ_ACCESS) */
#define MOCHA_CPU_VERSION 1u

/* places in sensor[], valid, calibration[], raw[] */
enum { MOCHA_CPU0, MOCHA_CPU1, MOCHA_CPU2, MOCHA_CPU3, MOCHA_MEM0, MOCHA_MEM1, MOCHA_GPU, MOCHA_PLLX, MOCHA_SENSORS };
/* places in zone[]: what the temperature block itself makes of its sensors */
enum { MOCHA_ZONE_CPU, MOCHA_ZONE_GPU, MOCHA_ZONE_MEM, MOCHA_ZONE_PLL, MOCHA_ZONES };
/* places in clock[] */
enum { MOCHA_OSC, MOCHA_PLLX_BASE, MOCHA_PLLX_MISC, MOCHA_PLLX_MISC2, MOCHA_PLLX_MISC3, MOCHA_BURST, MOCHA_DIVIDER, MOCHA_PLLP_BASE,
       MOCHA_CLOCKS };
/* places in fuse[]; from MOCHA_FUSE_SENSOR on one for each sensor */
enum { MOCHA_FUSE_SKU, MOCHA_FUSE_SPEEDO0, MOCHA_FUSE_SPEEDO1, MOCHA_FUSE_SPEEDO2, MOCHA_FUSE_IDDQ, MOCHA_FUSE_FT_REV,
       MOCHA_FUSE_COMMON, MOCHA_FUSE_REALIGN, MOCHA_FUSE_SENSOR, MOCHA_FUSES = MOCHA_FUSE_SENSOR + MOCHA_SENSORS };
/* how far the start of the temperature block came */
enum { MOCHA_AT_NOTHING, MOCHA_AT_SOURCES, MOCHA_AT_FREE, MOCHA_AT_FUSES, MOCHA_AT_CLOCKS, MOCHA_AT_SENSORS, MOCHA_AT_FIRST, MOCHA_AT_DONE };

struct mocha_cpu_reading {
	unsigned int version, bytes;
	unsigned int age_ms;			/* of this answer */
	int thermal, thermal_at;		/* NTSTATUS, and the step it belongs to */
	unsigned int valid;			/* a bit for each sensor that has a temperature */
	int sensor[MOCHA_SENSORS];		/* 1/1000 degree Celsius */
	int zone[MOCHA_ZONES];
	int clocks;				/* NTSTATUS for khz */
	unsigned int khz;			/* of the processors, by the clock registers */
	int counted;				/* NTSTATUS for counted_khz */
	unsigned int processors, counted_khz[4];	/* by each processor's own cycle counter against the 12 MHz clock */
	int rail;				/* NTSTATUS for the next two */
	unsigned int rail_mv[2];		/* SMPS123, by its registers FORCE and VOLTAGE */
	unsigned int rail_register[4];		/* CTRL, TSTEP, FORCE, VOLTAGE */
	unsigned int clock[MOCHA_CLOCKS];
	unsigned int fuse[MOCHA_FUSES];
	unsigned int calibration[MOCHA_SENSORS];	/* what the driver made of the fuses: slope and offset */
	unsigned int raw[MOCHA_SENSORS];		/* the count behind each temperature */
};

#endif

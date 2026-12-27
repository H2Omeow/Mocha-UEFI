/* What a program can ask mochacpu.sys.
 *
 *   MOCHA_CPU_READ   nothing in, struct mocha_cpu_reading out. An answer is up to a quarter of a second old
 *   MOCHA_CPU_SET    struct mocha_cpu_request in, nothing out: another speed. It lasts until the next request, until it gets too hot,
 *                    or until this handle is closed, also by the end of the program; then the processors go back to 1020 MHz
 *
 * CreateFileW(L"\\\\.\\MochaCpu", GENERIC_READ | GENERIC_WRITE, share both, ...); for reading alone GENERIC_READ is enough. */
#ifndef MOCHA_CPU_ABI_H
#define MOCHA_CPU_ABI_H

#define MOCHA_CPU_READ 0x00226000u	/* CTL_CODE(FILE_DEVICE_UNKNOWN, 0x800, METHOD_BUFFERED, FILE_READ_ACCESS) */
#define MOCHA_CPU_SET  0x0022a004u	/* CTL_CODE(FILE_DEVICE_UNKNOWN, 0x801, METHOD_BUFFERED, FILE_WRITE_ACCESS) */
#define MOCHA_CPU_VERSION 2u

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

/* level_at: which part of the clocks was looked at or changed last */
enum { MOCHA_LEVEL_NOTHING, MOCHA_LEVEL_BOARD, MOCHA_LEVEL_PLLP, MOCHA_LEVEL_PLLX, MOCHA_LEVEL_SOURCE, MOCHA_LEVEL_L2, MOCHA_LEVEL_CHANGE,
       MOCHA_LEVEL_MEASURE, MOCHA_LEVEL_DONE };
/* back: why the driver went back to 1020 MHz without being asked */
enum { MOCHA_BACK_NOT, MOCHA_BACK_HOT, MOCHA_BACK_NO_TEMPERATURE, MOCHA_BACK_CLOSED, MOCHA_BACK_NO_LOCK, MOCHA_BACK_WRONG, MOCHA_BACK_SHUTDOWN };

struct mocha_cpu_request {
	unsigned int version;			/* MOCHA_CPU_VERSION */
	unsigned int khz;			/* 1020000, 1224000 or 1428000 */
	int limit;				/* back to 1020 MHz from here on, 1/1000 degree; 0 and at most: 73 degrees */
};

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
	int level, level_at;			/* NTSTATUS of the last change of speed, or of the look at the clocks before it */
	unsigned int level_khz;			/* what the driver has set */
	unsigned int back, changes;		/* MOCHA_BACK_...; how often the speed was changed since the driver started */
	int limit, hottest;			/* 1/1000 degree; the warmest of all eight sensors since the driver started */
	int trip;				/* NTSTATUS: does the chip switch the tablet off at 97 degrees by itself? */
	unsigned int l2;			/* L2CTLR */
	unsigned int stall_us;			/* how long Windows' wait of 1000 us was after the last change */
};

#endif

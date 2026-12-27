/* What the eMMC driver decides, without Windows and without hardware. The tests compile this file on the computer. */
#ifndef EMMC_CORE_H
#define EMMC_CORE_H

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long long u64;

enum { SECTOR = 512 };

/* ---- the controllers ---- */

enum {
    CHIP_BOARD_CLOCK = 1,           /* only the board knows its clock. Without a clock, touching a register stops the whole computer */
    CHIP_NO_HIGH_SPEED_BIT = 2,     /* leaves the high speed bit of the standard alone, also at high speed */
    CHIP_TEGRA_DELAYS = 4,          /* tap and trim in register 0x100 */
    CHIP_ANDROID_TABLE = 8          /* the partition table can be 2 boot partitions before the end, where Linux looks for it too */
};

typedef struct {
    const char *compatible;         /* the name that Linux has for it, and _DSD */
    u32 flags;
} EmmcChip;

/* What the board says about itself, in ACPI. Names and units of _DSD as in Linux. */
#define NOT_SET 0xffffffffU
typedef struct {
    const EmmcChip *chip;           /* "compatible". Nothing said: a controller that keeps to the standard */
    u32 width;                      /* "bus-width": 4 or 8. 0: nothing said */
    u32 max_khz;                    /* "max-frequency". 0: nothing said */
    u32 clock_hz;                   /* "clock-frequency". 0: nothing said */
    u32 table;                      /* "gpt-sector": the partition table may be here too, as with this word for the kernel of Android. 0: nothing said */
    u32 tap, trim;                  /* "nvidia,default-tap", "nvidia,default-trim" */
} EmmcSettings;

void emmc_defaults(EmmcSettings *s);
/* The arguments that Windows gives back for _DSD. */
enum { DSD_OK, DSD_CUT_OFF, DSD_SHAPE, DSD_VALUE, DSD_CHIP };
int emmc_dsd(const u8 *arguments, u32 length, EmmcSettings *s);

/* ---- which commands may reach the chip ---- */

enum {
    GATE_SEND,
    GATE_SILENT,    /* a question for SD cards. An eMMC would not answer, so it is not asked */
    GATE_REFUSE,
    GATE_WRITE,     /* would change what is stored */
    GATE_STATUS     /* the chip is only asked for its status, the driver gives the answer */
};

typedef struct {
    u8 index, app, data, write;     /* data: it comes with data, write: to the chip */
    u16 size, blocks;
    u32 argument;
} EmmcCommand;

int emmc_gate(const EmmcCommand *c);
/* The width after this CMD6: 1, 4 or 8. 0: it is not about the width. */
u32 emmc_new_width(u32 argument);
/* What the port driver expects from the bus test (CMD14). */
void emmc_bus_test(u32 width, u8 *data, u32 length);
/* The error bits of a status (R1) that came with a read. */
u32 emmc_status_errors(u32 status);

/* ---- the clock ---- */

u32 emmc_speed(u32 khz, int high_speed, u32 max_khz);
/* The bits for register 0x2c and what comes out, never more than khz. 0: not possible. */
u32 emmc_divider(u32 base_hz, u32 khz, int wide, u16 *bits);

/* ---- the chip ---- */

typedef struct {
    u32 sectors;
    u8 revision, types, boot;       /* boot: size of a boot partition, in 128 KiB */
} EmmcSize;
void emmc_size(const u8 *ext_csd, EmmcSize *z);

/* ---- a partition table for Windows ---- */

enum { VIEW_ENTRIES = 128, VIEW_ENTRY = 128, VIEW_FIRST = 34, VIEW_BACK = 33 };     /* sectors in front and at the end that belong to the table */
enum { TABLE_OK, TABLE_NONE, TABLE_BROKEN, TABLE_ELSEWHERE, TABLE_SHAPE };

typedef struct {
    u32 entries, count, crc;        /* sector of the entries, how many, and their checksum */
    u8 disk[16];
} EmmcTable;

/* Android tablets with a Tegra have their partition table where Windows does not look. The driver shows Windows one in the usual place that is made
 * from it. Only what Windows reads is different, nothing is written. */
typedef struct {
    u32 sectors;                    /* of the chip. 0: there is no view, everything is as on the chip */
    u32 found;                      /* where the real table is */
    u32 shown, left_out, shortened;
    u8 first[SECTOR], front[SECTOR], back[SECTOR];
    u8 entries[VIEW_ENTRIES * VIEW_ENTRY];
} EmmcView;

u32 emmc_crc(const void *data, u32 length);
/* Is this the head of a table, read from this sector? */
int emmc_table(const u8 *data, u32 sector, u32 sectors, EmmcTable *t);
/* Can Windows read the disk as it is? The first two sectors. */
int emmc_usual(const u8 *zero, const u8 *one, u32 sectors);
/* Where else the table may be. n: 0, 1, 2... 0: no more */
u32 emmc_place(const EmmcSettings *s, const EmmcSize *z, u32 n);
u32 emmc_table_sectors(const EmmcTable *t);
/* v->entries has the real entries. 1: there is a view now */
int emmc_view(EmmcView *v, const EmmcTable *t, u32 found, u32 sectors);
/* What Windows gets instead of this sector. 0: what is on the chip */
const u8 *emmc_view_sector(const EmmcView *v, u32 sector);

#endif

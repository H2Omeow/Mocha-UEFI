#include <string.h>
#include "core.h"

static u16 get16(const u8 *p) { return (u16)(p[0] | p[1] << 8); }
static u32 get32(const u8 *p) { return get16(p) | (u32)get16(p + 2) << 16; }
static u64 get64(const u8 *p) { return get32(p) | (u64)get32(p + 4) << 32; }
static void put32(u8 *p, u32 v) { p[0] = (u8)v; p[1] = (u8)(v >> 8); p[2] = (u8)(v >> 16); p[3] = (u8)(v >> 24); }
static void put64(u8 *p, u64 v) { put32(p, (u32)v); put32(p + 4, (u32)(v >> 32)); }

/* ---- the controllers and their settings ---- */

/* Each line needs a source or a test on the board. The Tegra K1: Linux, drivers/mmc/host/sdhci-tegra.c. */
static const EmmcChip chips[] = {
    { "nvidia,tegra124-sdhci", CHIP_BOARD_CLOCK | CHIP_NO_HIGH_SPEED_BIT | CHIP_TEGRA_DELAYS | CHIP_ANDROID_TABLE },
};
static const EmmcChip standard = { "", 0 };

void emmc_defaults(EmmcSettings *s)
{
    memset(s, 0, sizeof(*s));
    s->chip = &standard;
    s->tap = s->trim = NOT_SET;
}

/* An argument is: type (16 bits), length (16 bits), and at least four bytes. */
enum { ARGUMENT_INTEGER, ARGUMENT_STRING, ARGUMENT_BUFFER, ARGUMENT_PACKAGE };
typedef struct { const u8 *at, *end; } Arguments;
typedef struct { u32 type, length; const u8 *data; } Argument;

/* 1: there was one, 0: that was all, -1: cut off */
static int next(Arguments *from, Argument *a)
{
    u32 left = (u32)(from->end - from->at), room;
    if (!left) return 0;
    if (left < 8) return -1;
    a->type = get16(from->at);
    a->length = get16(from->at + 2);
    a->data = from->at + 4;
    room = a->length < 4 ? 4 : a->length;
    if (left - 4 < room) return -1;
    from->at += 4 + room;
    return 1;
}

static Arguments inside(const Argument *a)
{
    Arguments r;
    r.at = a->data;
    r.end = a->data + a->length;
    return r;
}

static int same(const Argument *a, const char *text)
{
    u32 i;
    if (a->type != ARGUMENT_STRING) return 0;
    for (i = 0; i < a->length && a->data[i]; ++i) if (!text[i] || (char)a->data[i] != text[i]) return 0;
    return !text[i];
}

static int find_chip(const Argument *a, EmmcSettings *s)
{
    u32 i;
    for (i = 0; i < sizeof(chips) / sizeof(chips[0]); ++i)
        if (same(a, chips[i].compatible)) { s->chip = &chips[i]; return 1; }
    return 0;
}

static int property(const Argument *name, const Argument *value, EmmcSettings *s)
{
    u32 v = value->type == ARGUMENT_INTEGER && value->length >= 4 ? get32(value->data) : NOT_SET;
    if (same(name, "compatible")) {
        /* One name, or a list with the most exact one first. */
        if (value->type == ARGUMENT_STRING) return find_chip(value, s) ? DSD_OK : DSD_CHIP;
        if (value->type == ARGUMENT_PACKAGE) {
            Arguments list = inside(value);
            Argument one;
            int r;
            while ((r = next(&list, &one)) > 0) if (find_chip(&one, s)) return DSD_OK;
            return r < 0 ? DSD_CUT_OFF : DSD_CHIP;
        }
        return DSD_VALUE;
    }
    if (same(name, "bus-width")) { if (v != 4 && v != 8) return DSD_VALUE; s->width = v; }
    else if (same(name, "max-frequency")) { if (v == NOT_SET || v < 1000000) return DSD_VALUE; s->max_khz = v / 1000; }
    else if (same(name, "clock-frequency")) { if (v == NOT_SET || v < 1000000) return DSD_VALUE; s->clock_hz = v; }
    else if (same(name, "gpt-sector")) { if (v == NOT_SET) return DSD_VALUE; s->table = v; }
    else if (same(name, "nvidia,default-tap")) { if (v > 0xff) return DSD_VALUE; s->tap = v; }
    else if (same(name, "nvidia,default-trim")) { if (v > 0x1f) return DSD_VALUE; s->trim = v; }
    return DSD_OK;      /* of the others, none matters here */
}

int emmc_dsd(const u8 *arguments, u32 length, EmmcSettings *s)
{
    static const u8 properties[16] = { 0x14, 0xd8, 0xff, 0xda, 0xba, 0x6e, 0x8c, 0x4d, 0x8a, 0x91, 0xbc, 0x9b, 0xbf, 0x4a, 0xa3, 0x01 };
    Arguments all, list, pair;
    Argument kind, package, one, name, value;
    int r, error;
    all.at = arguments;
    all.end = arguments + length;
    while ((r = next(&all, &kind)) > 0) {
        r = next(&all, &package);
        if (r <= 0) return r ? DSD_CUT_OFF : DSD_SHAPE;
        if (kind.type != ARGUMENT_BUFFER || kind.length != 16) return DSD_SHAPE;
        if (memcmp(kind.data, properties, 16)) continue;
        if (package.type != ARGUMENT_PACKAGE) return DSD_SHAPE;
        list = inside(&package);
        while ((r = next(&list, &one)) > 0) {
            if (one.type != ARGUMENT_PACKAGE) return DSD_SHAPE;
            pair = inside(&one);
            if (next(&pair, &name) <= 0 || next(&pair, &value) <= 0 || name.type != ARGUMENT_STRING) return DSD_SHAPE;
            if ((error = property(&name, &value, s)) != DSD_OK) return error;
        }
        if (r < 0) return DSD_CUT_OFF;
    }
    return r < 0 ? DSD_CUT_OFF : DSD_OK;
}

/* ---- which commands may reach the chip ---- */

/* CMD6 writes one byte of EXT_CSD. Only these four, which the chip forgets when it is reset: size of the erase groups, width, timing, power class. */
enum { ERASE_GROUP_DEF = 175, PARTITION_CONFIG = 179, BUS_WIDTH = 183, HS_TIMING = 185, POWER_CLASS = 187 };

static int gate_switch(u32 argument)
{
    u32 index = argument >> 16 & 0xff, value = argument >> 8 & 0xff;
    if (!argument) return GATE_STATUS;      /* the command set that every eMMC is in */
    if (argument >> 24 != 3 || (argument & 0xff) > 1) return GATE_REFUSE;
    switch (index) {
    case ERASE_GROUP_DEF: case HS_TIMING: return value <= 1 ? GATE_SEND : GATE_REFUSE;
    /* Before it reads, Windows wants the user area (0). The chip is there after every reset, and the same byte says what the tablet boots from. */
    case PARTITION_CONFIG: return value & 7 ? GATE_REFUSE : GATE_STATUS;
    case BUS_WIDTH: return value <= 2 ? GATE_SEND : GATE_REFUSE;
    case POWER_CLASS: return GATE_SEND;
    default: return GATE_REFUSE;
    }
}

int emmc_gate(const EmmcCommand *c)
{
    if (c->app) return GATE_SILENT;
    if (c->data) {
        if (c->index == 19 && c->write) return GATE_STATUS;     /* bus test, first half */
        if (c->write) return GATE_WRITE;
        switch (c->index) {
        case 6: return GATE_SILENT;                             /* of SD cards */
        case 8: return c->size == SECTOR && c->blocks == 1 ? GATE_SEND : GATE_REFUSE;
        case 14: return GATE_STATUS;                            /* bus test, second half */
        case 17: return c->size == SECTOR && c->blocks == 1 ? GATE_SEND : GATE_REFUSE;
        case 18: return c->size == SECTOR && c->blocks ? GATE_SEND : GATE_REFUSE;
        default: return GATE_REFUSE;
        }
    }
    switch (c->index) {
    case 0: return c->argument ? GATE_REFUSE : GATE_SEND;
    case 1: case 2: case 7: case 9: case 10: return GATE_SEND;
    case 3: case 12: case 13: return c->argument & 0xffff ? GATE_REFUSE : GATE_SEND;
    case 6: return gate_switch(c->argument);
    case 5: case 8: case 11: case 41: case 52: case 53: case 55: return GATE_SILENT;
    case 16: return c->argument == SECTOR ? GATE_SEND : GATE_REFUSE;
    case 20: case 24: case 25: case 26: case 27: case 28: case 29: case 35: case 36: case 38: case 42: return GATE_WRITE;
    default: return GATE_REFUSE;
    }
}

u32 emmc_new_width(u32 argument)
{
    static const u8 widths[] = { 1, 4, 8 };
    if (argument >> 24 != 3 || (argument >> 16 & 0xff) != BUS_WIDTH || (argument >> 8 & 0xff) > 2) return 0;
    return widths[argument >> 8 & 0xff];
}

void emmc_bus_test(u32 width, u8 *data, u32 length)
{
    /* As sdport.sys of 15035 compares it: 0x55aa for 8 lines, 0xaf in the first byte for 4. Without the right answer it stays at one line and never learns
     * the size of the chip. */
    memset(data, 0, length);
    if (width == 8) { if (length >= 2) { data[0] = 0xaa; data[1] = 0x55; } }
    else if (length) data[0] = 0xaf;
}

/* Out of range, not aligned, block length, protected, ECC, controller, general. Bits 23 and 22 are about the command before, so they are not here. */
u32 emmc_status_errors(u32 status) { return status & 0xe4380000; }

/* ---- the clock ---- */

u32 emmc_speed(u32 khz, int high_speed, u32 max_khz)
{
    u32 most = high_speed ? 52000 : 26000;
    if (max_khz && max_khz < most) most = max_khz;
    return khz < most ? khz : most;
}

u32 emmc_divider(u32 base_hz, u32 khz, int wide, u16 *bits)
{
    u32 wanted = khz * 1000, by, code;
    *bits = 0;
    if (!base_hz || !khz || khz > 400000) return 0;
    by = base_hz / wanted + (base_hz % wanted ? 1 : 0);
    if (wide) {                     /* version 3: any even number */
        if (by > 1) by += by & 1;
        if (by > 2046) return 0;
    } else {                        /* before: 1, 2, 4, 8... */
        for (code = 1; code < by; code *= 2) ;
        by = code;
        if (by > 256) return 0;
    }
    code = by / 2;
    *bits = (u16)((code & 0xff) << 8 | (code & 0x300) >> 2);
    return base_hz / by / 1000;
}

/* ---- the chip ---- */

void emmc_size(const u8 *ext_csd, EmmcSize *z)
{
    z->sectors = get32(ext_csd + 212);
    z->revision = ext_csd[192];
    z->types = ext_csd[196];
    z->boot = ext_csd[226];
}

/* ---- a partition table for Windows ---- */

static u32 crc_go_on(u32 crc, const u8 *p, u32 length)
{
    u32 bit;
    while (length--) for (crc ^= *p++, bit = 0; bit < 8; ++bit) crc = crc >> 1 ^ (crc & 1 ? 0xedb88320 : 0);
    return crc;
}

u32 emmc_crc(const void *data, u32 length) { return ~crc_go_on(0xffffffff, data, length); }

/* Where the fields are in the head of a table. */
enum { T_VERSION = 8, T_SIZE = 12, T_CRC = 16, T_HERE = 24, T_OTHER = 32, T_FIRST = 40, T_LAST = 48, T_DISK = 56, T_ENTRIES = 72, T_COUNT = 80, T_ENTRY = 84, T_ENTRIES_CRC = 88, T_END = 92 };
/* And in an entry. */
enum { E_TYPE = 0, E_ID = 16, E_FIRST = 32, E_LAST = 40, E_FLAGS = 48 };

static u32 head_crc(const u8 *data, u32 size)
{
    static const u8 nothing[4] = { 0 };
    u32 crc = crc_go_on(0xffffffff, data, T_CRC);
    crc = crc_go_on(crc, nothing, 4);
    return ~crc_go_on(crc, data + T_CRC + 4, size - T_CRC - 4);
}

u32 emmc_table_sectors(const EmmcTable *t) { return (t->count * VIEW_ENTRY + SECTOR - 1) / SECTOR; }

int emmc_table(const u8 *data, u32 sector, u32 sectors, EmmcTable *t)
{
    u32 size = get32(data + T_SIZE);
    u64 entries = get64(data + T_ENTRIES);
    if (memcmp(data, "EFI PART", 8)) return TABLE_NONE;
    if (size < T_END || size > SECTOR || get32(data + T_CRC) != head_crc(data, size)) return TABLE_BROKEN;
    if (get64(data + T_HERE) != sector) return TABLE_ELSEWHERE;
    t->count = get32(data + T_COUNT);
    if (!t->count || t->count > VIEW_ENTRIES || get32(data + T_ENTRY) != VIEW_ENTRY) return TABLE_SHAPE;
    if (!entries || entries >= sectors || entries + emmc_table_sectors(t) > sectors) return TABLE_SHAPE;
    t->entries = (u32)entries;
    t->crc = get32(data + T_ENTRIES_CRC);
    memcpy(t->disk, data + T_DISK, 16);
    return TABLE_OK;
}

int emmc_usual(const u8 *zero, const u8 *one, u32 sectors)
{
    EmmcTable t;
    u32 i, some = 0;
    if (emmc_table(one, 1, sectors, &t) == TABLE_OK) return 1;
    if (zero[510] != 0x55 || zero[511] != 0xaa) return 0;
    for (i = 0; i < 4; ++i) {       /* the old kind of table */
        const u8 *e = zero + 446 + 16 * i;
        u64 first = get32(e + 8), count = get32(e + 12);
        if (e[0] & 0x7f) return 0;
        if (!e[4]) continue;
        if (e[4] == 0xee || !first || !count || first + count > sectors) return 0;
        some = 1;
    }
    return some;
}

u32 emmc_place(const EmmcSettings *s, const EmmcSize *z, u32 n)
{
    u32 places[3], count = 0, boot = z->boot * 256 * 2;
    if (s->table > 1 && s->table < z->sectors) places[count++] = s->table;
    if ((s->chip->flags & CHIP_ANDROID_TABLE) && boot + 2 < z->sectors) places[count++] = z->sectors - boot - 1;
    if (count) places[count++] = z->sectors - 1;                /* the copy that belongs to a table in the usual place */
    return n < count ? places[n] : 0;
}

static int empty(const u8 *p, u32 length)
{
    while (length--) if (*p++) return 0;
    return 1;
}

/* Does this range touch one of the entries before it? */
static int taken(const u8 *entries, u32 before, u64 first, u64 last)
{
    u32 i;
    for (i = 0; i < before; ++i) {
        const u8 *e = entries + i * VIEW_ENTRY;
        if (!empty(e, 16) && first <= get64(e + E_LAST) && last >= get64(e + E_FIRST)) return 1;
    }
    return 0;
}

static int known(const u8 *entries, u32 before, const u8 *id)
{
    u32 i;
    for (i = 0; i < before; ++i) if (!empty(entries + i * VIEW_ENTRY, 16) && !memcmp(entries + i * VIEW_ENTRY + E_ID, id, 16)) return 1;
    return empty(id, 16);
}

static void head(u8 *to, const EmmcView *v, const u8 *disk, u32 here, u32 other, u32 entries)
{
    memset(to, 0, SECTOR);
    memcpy(to, "EFI PART", 8);
    put32(to + T_VERSION, 0x10000);
    put32(to + T_SIZE, T_END);
    put64(to + T_HERE, here);
    put64(to + T_OTHER, other);
    put64(to + T_FIRST, VIEW_FIRST);
    put64(to + T_LAST, v->sectors - VIEW_BACK - 1);
    memcpy(to + T_DISK, disk, 16);
    put64(to + T_ENTRIES, entries);
    put32(to + T_COUNT, VIEW_ENTRIES);
    put32(to + T_ENTRY, VIEW_ENTRY);
    put32(to + T_ENTRIES_CRC, emmc_crc(v->entries, sizeof(v->entries)));
    put32(to + T_CRC, head_crc(to, T_END));
}

int emmc_view(EmmcView *v, const EmmcTable *t, u32 found, u32 sectors)
{
    /* A recovery partition, as every PC has one, whatever the real type was: Windows gives it no letter, so it does not offer to format it either.
     * With a type that is not of Windows, volmgr.sys does not answer whether a letter is wanted, and mountmgr.sys then gives one (../tests/letters.py). */
    static const u8 recovery[16] = { 0xa4, 0xbb, 0x94, 0xde, 0xd1, 0x06, 0x40, 0x4d, 0xa1, 0x6a, 0xbf, 0xd5, 0x01, 0x79, 0xd6, 0xac };
    u32 i, length = t->count * VIEW_ENTRY;
    u8 *m = v->first + 446;
    v->sectors = v->found = v->shown = v->left_out = v->shortened = 0;
    if (sectors < 2 * (VIEW_FIRST + VIEW_BACK) || emmc_crc(v->entries, length) != t->crc) return 0;
    memset(v->entries + length, 0, sizeof(v->entries) - length);
    for (i = 0; i < t->count; ++i) {
        u8 *e = v->entries + i * VIEW_ENTRY;
        u64 first = get64(e + E_FIRST), last = get64(e + E_LAST);
        int shorter = last >= sectors - VIEW_BACK && last < sectors;
        if (empty(e, 16)) { memset(e, 0, VIEW_ENTRY); continue; }
        /* One that lies where Windows sees the table cannot be shown. On a Tegra it is the one with the boot loader. */
        if (shorter) last = sectors - VIEW_BACK - 1;
        if (first < VIEW_FIRST || last >= sectors || first > last || taken(v->entries, i, first, last)) { memset(e, 0, VIEW_ENTRY); ++v->left_out; continue; }
        memcpy(e + E_TYPE, recovery, 16);
        if (known(v->entries, i, e + E_ID)) { memcpy(e + E_ID, t->disk, 16); e[E_ID + 15] ^= (u8)(i + 1); e[E_ID + 14] ^= 0x5a; }
        put64(e + E_LAST, last);
        put64(e + E_FLAGS, 0x8000000000000001);     /* no letter; needed by the device, so Windows does not offer to delete it */
        ++v->shown;
        v->shortened += shorter;
    }
    if (!v->shown) return 0;
    /* Names of their own. Windows keeps the letters that it has given under these names, and gives them again whatever the type and the flags say,
     * and the first version of this driver showed the names on the chip. */
    for (i = 0; i < t->count; ++i) if (!empty(v->entries + i * VIEW_ENTRY, 16)) v->entries[i * VIEW_ENTRY + E_ID + 13] ^= 0xa5;
    v->sectors = sectors;
    v->found = found;
    head(v->front, v, t->disk, 1, sectors - 1, 2);
    head(v->back, v, t->disk, sectors - 1, 1, sectors - VIEW_BACK);
    memset(v->first, 0, SECTOR);
    m[2] = 2;                       /* one partition of the type "there is a newer table" over all of it */
    m[4] = 0xee;
    m[5] = m[6] = m[7] = 0xff;
    put32(m + 8, 1);
    put32(m + 12, sectors - 1);
    v->first[510] = 0x55;
    v->first[511] = 0xaa;
    return 1;
}

const u8 *emmc_view_sector(const EmmcView *v, u32 sector)
{
    if (!v->sectors || sector >= v->sectors) return 0;
    if (!sector) return v->first;
    if (sector == 1) return v->front;
    if (sector < VIEW_FIRST) return v->entries + (sector - 2) * SECTOR;
    if (sector == v->sectors - 1) return v->back;
    if (sector >= v->sectors - VIEW_BACK) return v->entries + (sector - (v->sectors - VIEW_BACK)) * SECTOR;
    return 0;
}

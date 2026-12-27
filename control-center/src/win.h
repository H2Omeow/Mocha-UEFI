/* The Win32 declarations this program needs, written by hand (there is no Windows SDK on this computer). Layouts are checked at
 * the end, for the tablet (32 bit) and for the test build (64 bit). The import libraries are made from win_api.h by build.py. */
#pragma once
#include "draw.h"
typedef int BOOL;
typedef void *H;
#ifdef _WIN64
typedef u64 UP;
typedef i64 LP;
#else
typedef u32 UP;
typedef int LP;
#endif
#define INVALID ((H)(LP)-1)
typedef struct { u32 lo; int hi; } LUID;
typedef struct { u32 a; u16 b, c; u8 d[8]; } GUID;
typedef struct { int x, y; } POINT;
typedef struct { int left, top, right, bottom; } RECT;
typedef struct { H hwnd; u32 msg; UP wp; LP lp; u32 time; POINT pt; } MSG;
typedef LP (*WNDPROC)(H, u32, UP, LP);
typedef struct { u32 size, style; WNDPROC proc; int cls, wnd; H inst, icon, cursor, brush; const W *menu, *name; H small; } WNDCLASS;
typedef struct { H dc; BOOL erase; RECT paint; BOOL restore, inc; u8 reserved[32]; } PAINT;
typedef struct { u32 size; int w, h; u16 planes, bits; u32 compression, image, x, y, used, important; } BMIH;
typedef struct { POINT reserved, max_size, max_pos, min_track, max_track; } MINMAX;
typedef struct { u32 size; RECT all, work; u32 flags; } MONITOR;
typedef struct { u32 size, flags; H hwnd; u32 time; } TRACK;
typedef struct { u16 fract; short value; } FIXED;
typedef struct { FIXED x, y; } POINTFX;
typedef struct { u32 bytes, type; POINTFX start; } POLYHEAD;
typedef struct { u16 type, count; POINTFX p[1]; } POLYCURVE;
typedef struct { u32 bx, by; POINT origin; short dx, dy; } METRICS;
typedef struct { FIXED m[4]; } MAT2;
typedef struct {
	W name[32]; u16 spec, driver, size, extra; u32 fields; POINT pos; u32 orientation, fixed_output;
	short color, duplex, yres, tt, collate; W form[32]; u16 logpixels; u32 bpp, width, height, flags, hz, icm[8];
} DEVMODE;
typedef struct { LUID adapter; u32 id, mode, status; } PATH_SOURCE;
typedef struct { LUID adapter; u32 id, mode, tech, rotation, scaling, hz_num, hz_den, scan; BOOL available; u32 status; } PATH_TARGET;
typedef struct { PATH_SOURCE source; PATH_TARGET target; u32 flags; } PATH;
typedef struct { u32 type, id; LUID adapter; u32 body[12]; } MODE;
typedef struct { int type; u32 size; LUID adapter; u32 id; } DPI_HEAD;
typedef struct { DPI_HEAD h; int min, cur, max; } DPI_GET;
typedef struct { DPI_HEAD h; int rel; } DPI_SET;
typedef struct { u32 size, load; u64 total, avail, page_total, page_avail, v_total, v_avail, ext; } MEMORY;
typedef struct { u16 year, month, wday, day, hour, minute, second, ms; } TIME;
typedef struct { u32 size, usage, pid; UP heap; u32 module, threads, parent; int priority; u32 flags; W exe[260]; } PROCENTRY;
typedef struct { u32 size, faults; UP peak, working, q1, q2, q3, q4, pagefile, peakfile; } PROCMEM;
typedef struct { u32 oem, page; void *low, *high; UP mask; u32 cores, type, step, level; } SYSINFO;
typedef struct { i64 idle, kernel, user, dpc, irq; u32 irqs, pad; } CPUTIME;        /* SystemProcessorPerformanceInformation */
typedef struct { u32 number, max, current, limit, max_idle, idle; } CPUPOWER;        /* ProcessorInformation */
typedef struct { u32 size; GUID cls; u32 inst; UP reserved; } DEVINFO;
typedef struct { u32 size; GUID cls; u32 flags; UP reserved; } DEVIFACE;
typedef struct { u32 size; W path[300]; } DEVPATH;
typedef struct { GUID fmt; u32 pid; } PROPKEY;
typedef struct {
	u32 size, mask; H hwnd; const W *verb, *file, *params, *dir; int show; H inst; void *idlist; const W *cls; H key; u32 hotkey; H icon, process;
} EXECUTE;
typedef struct { u32 lo, hi; } FILETIME;
typedef struct { int l, r, t, b; } MARGINS;
typedef struct { void *debug; int lock, recursion; H owner, sem; UP spin; } CRITICAL;
/* battery */
typedef struct { u32 tag, level; int rate; } BAT_QUERY;
typedef struct { u32 caps; u8 tech, r[3], chem[4]; u32 design, full, alert1, alert2, bias, cycles; } BAT_INFO;
typedef struct { u32 tag, timeout, state, low, high; } BAT_WAIT;
typedef struct { u32 state, capacity, mv; int rate; } BAT_STATUS;
/* graphics kernel */
typedef struct { u32 adapter; LUID luid; u32 sources; BOOL moves; } GFX_ADAPTER;
typedef struct { u32 count; GFX_ADAPTER *list; } GFX_ENUM;
typedef struct { u32 adapter; int type; void *data; u32 bytes; } GFX_QUERY;
typedef struct { u32 adapter, device; int type; u32 flags; void *data; u32 bytes; u32 context; } GFX_ESCAPE;
/* wlan */
typedef struct { GUID id; W name[256]; int state; } WLAN_IF;
typedef struct { u32 count, index; WLAN_IF i[1]; } WLAN_LIST;

#define SAME(e) _Static_assert(e, #e)
#define AT(t, f) __builtin_offsetof(t, f)
SAME(sizeof(DEVMODE) == 220 && AT(DEVMODE, orientation) == 84 && AT(DEVMODE, bpp) == 168);
SAME(sizeof(PATH) == 72 && sizeof(MODE) == 64 && sizeof(DPI_GET) == 0x20 && sizeof(DPI_SET) == 0x18);
SAME(sizeof(METRICS) == 20 && sizeof(POLYHEAD) == 16 && sizeof(MEMORY) == 64 && sizeof(CPUTIME) == 48 && sizeof(BAT_INFO) == 36 && sizeof(BAT_STATUS) == 16);
SAME(sizeof(WLAN_IF) == 532 && sizeof(MONITOR) == 40 && sizeof(MINMAX) == 40);
#ifdef _WIN64
SAME(sizeof(MSG) == 48 && sizeof(WNDCLASS) == 80 && sizeof(PAINT) == 72 && sizeof(PROCENTRY) == 568 && sizeof(PROCMEM) == 72 && sizeof(DEVINFO) == 32 && sizeof(EXECUTE) == 112);
#else
SAME(sizeof(MSG) == 28 && sizeof(WNDCLASS) == 48 && sizeof(PAINT) == 64 && sizeof(PROCENTRY) == 556 && sizeof(PROCMEM) == 40 && sizeof(DEVINFO) == 28 && sizeof(EXECUTE) == 60);
SAME(sizeof(CRITICAL) == 24 && sizeof(GFX_ESCAPE) == 28 && sizeof(GFX_ADAPTER) == 20);
#endif
#define API(dll, ret, name, ...) __declspec(dllimport) ret name(__VA_ARGS__);
#include "win_api.h"
#undef API

/* small helpers, sys.c */
void *memset(void *d, int c, UP n);
void *memcpy(void *d, const void *s, UP n);
int len(const W *s);
int same(const W *a, const W *b);                               /* letters of either case */
int starts(const W *s, const W *with);
const W *find_text(const W *s, const W *what);
W *copy_text(W *d, const W *s, int max);                        /* returns d */
i64 now_ms(void);
H key_open(H root, const W *path, int write);                   /* write: creates it */
int key_text(H k, const W *name, W *out, int max);
u32 key_number(H k, const W *name, u32 otherwise);
#define HKCR ((H)(LP)(int)0x80000000)
#define HKCU ((H)(LP)(int)0x80000001)
#define HKLM ((H)(LP)(int)0x80000002)
void *entry(const W *dll, const char *name);                    /* what may be missing is asked for by name */

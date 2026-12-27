/* What the program knows about the tablet. data.c fills it in, ui.c shows it. Nothing in here is ever a guess: what no part of
 * the system reports stays NONE and is shown as "no data". */
#pragma once
#include "draw.h"
#define NONE (-100000)
enum { HIST = 60, MAXCORES = 8, MAXDISKS = 6, MAXPROCS = 6, MAXCHECKS = 8, MAXSIZES = 9 };
enum { D_TOUCH, D_SD, D_WIFI, D_WLAN, D_SDIO, D_GPU, D_SOUND, D_EMMC, DRIVERS };
enum { S_NONE, S_OK, S_BAD, S_OFF };                            /* a driver: not there, works, problem, switched off */
enum { FX_ANIMATION, FX_TRANSPARENT, FX_SHADOW, FX_DRAG, EFFECTS };
typedef struct { int state; u32 problem; W version[24], date[16], id[96]; } Driver;
typedef struct { W name[24], letter[4], fs[12]; u64 total, free; } Disk;
typedef struct { u32 pid; int system; W name[40]; u64 bytes; float use; } Proc;
typedef struct { int ok; W what[16], result[64]; } Check;       /* ok: 1 good, 0 look at it, -1 nothing known */
typedef struct {
	/* every tick */
	int cores, mhz;
	float use, core[MAXCORES];                              /* 0..1; use < 0: not measured yet */
	float cpu_hist[HIST], gpu_hist[HIST];                   /* the newest last */
	int cpu_n, gpu_n;
	int gpu, gpu_khz, gpu_ready, gpu_units, gpu_restarts;   /* gpu: our driver answers */
	float gpu_use;
	u64 ram, ram_used, commit, commit_max;
	int battery, percent, mv, mw, kelvin10, mains, full_mwh, design_mwh;    /* mw < 0: is being used up */
	int cpu_temp, gpu_temp;                                 /* 0.1 degrees Celsius */
	u32 up_minutes;
	/* now and then */
	Driver driver[DRIVERS];
	Disk disk[MAXDISKS];
	int disks;
	Check check[MAXCHECKS];
	int checks, hour, minute;                               /* hour < 0: not checked yet */
	int wifi, wifi_signal, wifi_mbit;                       /* wifi: 0 no adapter, 1 not connected, 2 connected */
	W os[48], firmware[48], firmware_date[16];
	int wide, high, hz, turned, scale;
	struct { int small, large; } size[MAXSIZES];            /* every size the display driver offers, also those that Windows' own page leaves out */
	int sizes;
	Proc proc[MAXPROCS];
	int procs, running;
	/* what can be set */
	int plan, plans;                                        /* 0 saving, 1 balanced, 2 fast, NONE another; plans: bit per plan there is */
	int fx[EFFECTS];
	int off_minutes;                                        /* the display; 0 never */
	int every, autostart, start_full;
} Model;
extern Model m;                                                 /* the copy that is on the screen */

/* what a tap can ask for */
enum {
	A_NONE, A_NAV, A_MIN, A_MAX, A_CLOSE, A_CHECKS, A_CHECK_AGAIN, A_PLAN, A_FX, A_FX_FAST, A_FX_ALL, A_OFF, A_END, A_END_NOW, A_DRIVER, A_RESTART,
	A_RESTART_NOW, A_RESCAN, A_REPORT, A_EVERY, A_AUTOSTART, A_START_FULL, A_TURN, A_TURN_KEEP, A_TURN_BACK, A_SIZE, A_SMALLER, A_LARGER, A_LINK, A_DISMISS, A_OVERLAY
};
void act(int what, int arg);                                    /* the platform does it; ui.c keeps to itself what only concerns the screen */

/* ui.c */
enum { HOME, HARDWARE, SPEED, DRIVERPAGE, SETTINGS, ABOUT, PAGES };
enum { P_LEAVE, P_MOVE, P_DOWN, P_UP };
extern int page;
void ui_size(int w, int h);                                     /* canvas has this size now */
void ui_update(int all);                                        /* repaint what changed, or everything */
void present(int x0, int y0, int x1, int y1);                   /* the platform shows this part of the canvas */
void ui_pointer(int what, int x, int y);
void ui_wheel(int pixels);
void ui_key(int key);                                           /* 1..6 pages, 0 back, -1 / 1 line up / down in the menu: K_xxx */
enum { K_BACK = 100, K_UP, K_DOWN, K_ENTER };
int ui_place(int x, int y);                                     /* 0 ours, 1 the title bar, 2 the maximise button */
void ui_toast(const W *s);
void ui_ask(const W *title, const W *body, const W *yes, int what, int arg);
void ui_tick(void);                                             /* once a second: ends the toast */
extern int maximised;
extern const W *const driver_name[DRIVERS];
int say(W *out, int max, const W *f, ...);                      /* %d %02d %s %x %.1f %.2f %% */

/* act.c and data.c with an invented screen driver behind Windows' interfaces: changing the size, keeping it, going back, and everything that can go wrong. */
#include "../src/data.h"
#include "../src/model.h"
static BOOL fake_enum(const W *dev, u32 i, DEVMODE *v, u32 flags);
static int fake_change(const W *dev, DEVMODE *v, H w, u32 flags, void *p);
#define EnumDisplaySettingsExW fake_enum
#define ChangeDisplaySettingsExW fake_change
#include "../src/data.c"
#include "../src/act.c"

H window;
Model m;
const W version_text[] = L"test";
const W *const driver_name[DRIVERS] = {L"", L"", L"", L"", L"", L"", L"", L""};
static int asks, toasts, ask_yes_what;
static W last_toast[100];
void ui_toast(const W *s) { ++toasts; copy_text(last_toast, s, 100); }
void ui_ask(const W *a, const W *b, const W *c, int what, int arg) { (void)a; (void)b; (void)c; (void)arg; ++asks; ask_yes_what = what; }
void ui_key(int k) { if (k == K_BACK && ask_yes_what == A_TURN_KEEP) { ask_yes_what = 0; act(A_TURN_BACK, 0); } }     /* as ui.c does it */
int maximised, page;
const W *const link_name[8];
const int off_choice[6];

/* the driver: as mochadisp lists them, upright; twice each, with 16-bit ones and a tiny one between */
static const short offers[][3] = {{768, 1024, 32}, {1536, 2048, 32}, {1536, 2048, 16}, {600, 800, 32}, {1200, 1600, 32}, {320, 480, 32}, {1080, 1440, 32}, {960, 1280, 32}, {1536, 2048, 32}, {768, 1024, 32}};
static u32 now_w, now_h, now_o, kept_w, kept_h, kept_o;
static int few, refuse, pretend, stuck, writes, unfiltered;
static void reset(u32 o) { now_w = kept_w = o & 1 ? 2048 : 1536; now_h = kept_h = o & 1 ? 1536 : 2048; now_o = kept_o = o; few = refuse = pretend = stuck = writes = asks = toasts = 0; ask_yes_what = 0; }
static BOOL fake_enum(const W *dev, u32 i, DEVMODE *v, u32 flags) {
	(void)dev;
	if (v->size != sizeof(*v)) return 0;
	v->bpp = 32; v->hz = 60; v->orientation = now_o;
	if (i == ~0u) { v->width = now_w; v->height = now_h; return 1; }
	if (flags & 2) ++unfiltered;
	if (i >= (few ? 1 : sizeof(offers) / sizeof(*offers))) return 0;
	v->width = (u32)offers[i + (u32)few][now_o & 1 ? 1 : 0]; v->height = (u32)offers[i + (u32)few][now_o & 1 ? 0 : 1]; v->bpp = (u32)offers[i + (u32)few][2];
	return 1;
}
static int fake_change(const W *dev, DEVMODE *v, H w, u32 flags, void *p) {
	u32 i, a, b, fine = 0;
	(void)dev; (void)w; (void)p;
	if (!v) { if (stuck > 1) return -1; now_w = kept_w; now_h = kept_h; now_o = kept_o; return 0; }
	if (v->size != sizeof(*v) || (v->fields & 0x180000) != 0x180000) return -5;
	a = v->width < v->height ? v->width : v->height; b = v->width < v->height ? v->height : v->width;
	for (i = 0; i < sizeof(offers) / sizeof(*offers); ++i) fine |= a == (u32)offers[i][0] && b == (u32)offers[i][1];
	if (!fine || (v->width > v->height) != ((v->orientation & 1) != 0)) return -2;
	if (refuse) return -2;
	if (flags == 2) return 0;
	if (stuck && asks) return -1;
	++writes;
	if (!pretend) { now_w = v->width; now_h = v->height; now_o = v->orientation; }
	if (flags & 1) { kept_w = now_w; kept_h = now_h; kept_o = now_o; }
	return 0;
}
static int bad;
static void ok(int fine, const W *what) {
	W t[200]; char b[200]; u32 n, w;
	static int number;
	say(t, 200, L"%s %d %s\n", fine ? L"ok  " : L"FAIL", ++number, what);
	for (n = 0; t[n]; ++n) b[n] = (char)t[n];
	WriteFile(((H(*)(u32))(void *)GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "GetStdHandle"))((u32)-11), b, n, &w, 0);
	bad += !fine;
}
static void look(void) { read_screen(); m.sizes = d.sizes; __builtin_memcpy(m.size, d.size, sizeof(m.size)); m.wide = d.wide; m.high = d.high; }
static int pick(int small) { int i; for (i = 0; i < m.sizes; ++i) if (m.size[i].small == small) return i; return -1; }
static void wait(int s) { while (s--) act_tick(); }
void start(void) {
	int i, sorted = 1;
	reset(0); look();
	for (i = 1; i < m.sizes; ++i) sorted &= m.size[i - 1].large > m.size[i].large;
	ok(m.sizes == 6 && sorted && m.size[0].small == 1536 && m.size[5].small == 600 && unfiltered > 0, L"six sizes, largest first, no doubles, asks unfiltered");
	act(A_SIZE, pick(768));
	ok(now_w == 768 && now_h == 1024 && kept_w == 1536 && asks == 1, L"changed, asked, not yet kept");
	act(A_TURN_KEEP, 0); wait(20); look();
	ok(now_w == 768 && kept_w == 768 && kept_h == 1024 && m.wide == 768 && asks == 1, L"kept, also for the next start");
	asks = 0; act(A_SIZE, pick(1536)); wait(14);
	ok(now_w == 1536 && kept_w == 768 && asks == 15, L"14 seconds: still asking");
	wait(1);
	ok(now_w == 768 && now_h == 1024 && kept_w == 768, L"15 seconds without an answer: back to where it was");
	wait(40);
	ok(now_w == 768 && asks == 15, L"and quiet afterwards");
	reset(0); look(); act(A_SIZE, pick(600)); ui_key(K_BACK); wait(20);
	ok(now_w == 1536 && kept_w == 1536 && now_h == 2048, L"no: back at once");
	reset(1); look();
	ok(m.sizes == 6 && m.wide == 2048, L"on its side: the same six");
	act(A_SIZE, pick(960));
	ok(now_w == 1280 && now_h == 960 && now_o == 1, L"on its side: wide, and stays turned");
	act_leave();
	ok(now_w == 2048 && now_h == 1536 && now_o == 1, L"the window closed while it asks: back");
	reset(3); look(); act(A_SIZE, pick(1200)); act(A_TURN_KEEP, 0);
	ok(now_w == 1600 && kept_w == 1600 && kept_o == 3, L"upside down, kept with its direction");
	reset(0); look(); act(A_SIZE, pick(1536));
	ok(!asks && !writes && !toasts, L"the size it has already: nothing happens");
	refuse = 1; act(A_SIZE, pick(768));
	ok(now_w == 1536 && !asks && !writes && toasts == 1, L"the driver refuses: said so, nothing changed");
	reset(0); look(); pretend = 1; act(A_SIZE, pick(768));
	ok(now_w == 1536 && kept_w == 1536 && !asks && toasts == 1, L"the driver only pretends: noticed, no question");
	reset(0); look(); act(A_SIZE, pick(768)); stuck = 1; wait(15);
	ok(now_w == 1536 && !toasts, L"going back is refused once: what is written down helps");
	reset(0); look(); act(A_SIZE, pick(768)); stuck = 2; wait(15);
	ok(now_w == 768 && toasts == 1, L"going back is refused always: the user is told");
	reset(0); few = 1; look();
	ok(m.sizes == 1, L"Microsoft's driver: one size");
	act(A_SIZE, 5); act(A_SIZE, -1);
	ok(!writes && now_w == 1536, L"places that are not in the list do nothing");
	reset(0); look(); act(A_TURN, 1);
	ok(now_w == 2048 && now_o == 1 && asks == 1, L"turning still works");
	wait(15);
	ok(now_w == 1536 && now_o == 0 && kept_o == 0, L"and turns back by itself");
	act(A_TURN, 1); act(A_TURN_KEEP, 0); look(); act(A_SIZE, pick(768)); wait(15);
	ok(now_w == 2048 && now_h == 1536 && now_o == 1 && kept_o == 1, L"turned, kept, another size, not kept: turned and full size");
	ExitProcess(bad != 0);
}

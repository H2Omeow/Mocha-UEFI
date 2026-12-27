/* data.c with invented devices behind Windows' interfaces: does it understand the answers, and does it survive when they stop? */
#include "../src/data.h"
static BOOL fake_ioctl(H h, u32 code, void *in, u32 n, void *out, u32 room, u32 *got, void *o);
static H fake_devs(const GUID *g, const W *e, H w, u32 f);
static BOOL fake_iface(H s, void *d, const GUID *g, u32 i, DEVIFACE *f);
static BOOL fake_detail(H s, DEVIFACE *f, DEVPATH *p, u32 n, u32 *need, void *d);
static BOOL fake_free(H s);
static H fake_open(const W *n, u32 a, u32 s, void *q, u32 c, u32 f, H t);
static BOOL fake_close(H h);
static void *fake_entry(const W *dll, const char *name);
#define DeviceIoControl fake_ioctl
#define SetupDiGetClassDevsW fake_devs
#define SetupDiEnumDeviceInterfaces fake_iface
#define SetupDiGetDeviceInterfaceDetailW fake_detail
#define SetupDiDestroyDeviceInfoList fake_free
#define CreateFileW fake_open
#define CloseHandle fake_close
#define entry fake_entry
#include "../src/data.c"
#undef CreateFileW
#undef CloseHandle
#undef entry
#undef SetupDiGetClassDevsW
#undef SetupDiDestroyDeviceInfoList

H window;
static int there = 1, opened, sets, tag = 7;
static BAT_STATUS now_is = {2, 17850, 3805, -3150};
static u32 kelvin_is = 3012;
#define MARK ((H)(LP)0x4242)
static H fake_devs(const GUID *g, const W *e, H w, u32 f) {
	if (g && g->a == 0x72631e54) { ++sets; return MARK; }
	return SetupDiGetClassDevsW(g, e, w, f);
}
static BOOL fake_free(H s) { if (s == MARK) { --sets; return 1; } return SetupDiDestroyDeviceInfoList(s); }
static BOOL fake_iface(H s, void *d, const GUID *g, u32 i, DEVIFACE *f) { (void)d; (void)g; return s == MARK && there && i == 0 && f->size == sizeof(*f); }
static BOOL fake_detail(H s, DEVIFACE *f, DEVPATH *p, u32 n, u32 *need, void *d) {
	(void)s; (void)f; (void)need; (void)d;
	if (p->size != 8 || n < 100) return 0;                  /* this test is a 64-bit program */
	copy_text(p->path, L"\\\\?\\battery", 300);
	return 1;
}
static H fake_open(const W *n, u32 a, u32 s, void *q, u32 c, u32 f, H t) { (void)a; (void)s; (void)q; (void)c; (void)f; (void)t; if (!same(n, L"\\\\?\\battery")) return INVALID; ++opened; return MARK; }
static BOOL fake_close(H h) { if (h == MARK) --opened; return 1; }
static BOOL fake_ioctl(H h, u32 code, void *in, u32 n, void *out, u32 room, u32 *got, void *o) {
	(void)o;
	if (h != MARK || !there) return 0;
	if (code == 0x294040 && n == 4 && room == 4) { *(int *)out = tag; *got = 4; return 1; }
	if (code == 0x294044 && n == 12 && ((BAT_QUERY *)in)->tag == (u32)tag) {
		if (((BAT_QUERY *)in)->level == 0 && room == 36) { BAT_INFO i = {0x80000000, 1, {0}, {0}, 24800, 24800, 0, 0, 0, 0}; *(BAT_INFO *)out = i; *got = 36; return 1; }
		if (((BAT_QUERY *)in)->level == 2 && room == 4 && kelvin_is) { *(u32 *)out = kelvin_is; *got = 4; return 1; }
	}
	if (code == 0x29404c && n == 20 && room == 16 && ((BAT_WAIT *)in)->tag == (u32)tag && !((BAT_WAIT *)in)->timeout) { *(BAT_STATUS *)out = now_is; *got = 16; return 1; }
	return 0;
}
/* graphics: 11 somebody else's, 12 ours, 13 the software one */
static int handles, ours_there = 1, busy_ms;
static int f_enum(void *v) { GFX_ENUM *e = v; int i; if (e->count < 3) return -1; e->count = 3; for (i = 0; i < 3; ++i) { e->list[i].adapter = 11 + (u32)i; e->list[i].luid.lo = 100 + (u32)i; ++handles; } return 0; }
static int f_query(void *v) {
	GFX_QUERY *q = v;
	MOCHA_GPU_ADAPTER *a = q->data;
	if (q->type) return -1;
	if (q->adapter == 13) return -1;
	if (q->adapter == 11 || !ours_there) { memset(a, 0x11, q->bytes); return 0; }
	a->magic = MOCHA_GPU_MAGIC; a->abi = 1; a->clock_khz = 324000; a->tpcs = 1; a->graphics_ready = 1;
	return 0;
}
static int f_escape(void *v) { GFX_ESCAPE *x = v; MOCHA_GPU_STATE *s = x->data; if (x->adapter != 12 || x->type || s->magic != MOCHA_GPU_STATE_MAGIC || s->abi != 1) return -1; s->stops = 2; return 0; }
static int f_stat(void *v) { u32 *w = v; int i; if (w[0] != 5 || w[1] != 101) return -1; for (i = 6; i < 512; ++i) if (w[i]) return -2; ((u64 *)v)[3] = (u64)busy_ms * 10000; return 0; }
static int f_close(void *v) { if (*(u32 *)v < 11 || *(u32 *)v > 13) return -1; --handles; return 0; }
static void *fake_entry(const W *dll, const char *name) {
	static const struct { const char *n; int (*f)(void *); } t[] = {{"D3DKMTEnumAdapters2", f_enum}, {"D3DKMTQueryAdapterInfo", f_query}, {"D3DKMTEscape", f_escape}, {"D3DKMTQueryStatistics", f_stat}, {"D3DKMTCloseAdapter", f_close}};
	int i, k;
	for (i = 0; i < 5; ++i) { for (k = 0; name[k] && name[k] == t[i].n[k]; ++k) {} if (!name[k] && !t[i].n[k]) return (void *)t[i].f; }
	return entry(dll, name);
}
static int bad, done;
static void expect(int ok, const W *what) {
	W t[200];
	char c[200];
	u32 wr;
	int i, n = say(t, 200, L"%s %d\r\n", ok ? L"ok  " : L"FAIL", ++done);
	(void)what;
	for (i = 0; i < n; ++i) c[i] = (char)t[i];
	for (; *what && i < 198; ++what, ++i) c[i - 2] = (char)*what;
	c[i - 2] = '\r'; c[i - 1] = '\n';
	WriteFile(((H(*)(u32))entry(L"kernel32.dll", "GetStdHandle"))((u32)-11), c, (u32)i, &wr, 0);
	bad += !ok;
}
void start(void) {                                              /* the temperatures have no source yet */
	int i;
	read_battery();
	expect(d.battery && d.percent == 72 && d.mw == -3150 && d.mv == 3805 && !d.mains && d.kelvin10 == 3012 && d.full_mwh == 24800, L" battery: 72 percent, 3.15 W out");
	now_is.state = 5; now_is.rate = 2100; now_is.capacity = 24790; kelvin_is = 0;
	read_battery();
	expect(d.percent == 100 && d.mw == 2100 && d.mains && d.kelvin10 == NONE, L" charging, temperature refused");
	now_is.rate = (int)0x80000000; now_is.mv = ~0u;
	read_battery();
	expect(d.battery && d.mw == NONE && d.mv == 0, L" rate and voltage unknown");
	now_is.capacity = ~0u;
	read_battery();
	expect(!d.battery, L" level unknown: no battery on the screen rather than a wrong number");
	now_is.capacity = 1000; tag = 0;
	read_battery();
	expect(!d.battery && !opened, L" taken out: closed");
	tag = 9;
	read_battery();
	expect(d.battery && opened == 1 && d.percent == 4, L" back with another tag");
	there = 0;
	read_battery(); read_battery();
	expect(!d.battery && !opened && !sets, L" driver gone: nothing left open");
	read_graphics();
	expect(d.gpu && d.gpu_khz == 324000 && d.gpu_ready && d.gpu_units == 1 && d.gpu_restarts == 2 && d.gpu_use < 0 && !handles, L" graphics: ours of three, no usage yet, all closed");
	for (i = 0; i < 3; ++i) { Sleep(200); busy_ms += 100; read_graphics(); }
	expect(d.gpu_use > .3f && d.gpu_use < .55f && d.gpu_n == 3, L" half busy");
	busy_ms = 5;
	read_graphics();
	expect(d.gpu_use == -1, L" counter went backwards: no number");
	ours_there = 0;
	read_graphics();
	expect(!d.gpu && d.gpu_use == -1 && !handles, L" our adapter gone");
	d.cpu_temp = d.gpu_temp = NONE;
	d.battery = 1; d.percent = 9; d.mw = -3000; d.kelvin10 = 2732 + 471; d.driver[D_SOUND].state = S_BAD; d.driver[D_GPU].state = S_OK; d.ram = 2000ull << 20; d.ram_used = 1900ull << 20; d.disks = 1; copy_text(d.disk[0].letter, L"C:", 4); d.disk[0].free = 500ull << 20;
	run_checks();
	expect(d.checks == 6 && d.check[0].ok == 0 && d.check[1].ok == 0 && d.check[2].ok == 0 && d.check[3].ok == 0 && d.check[4].ok == 0 && d.check[5].ok == -1, L" checks: five things wrong, one unknown");
	ExitProcess((u32)bad);
}
void present(int a, int b, int c, int d) { (void)a; (void)b; (void)c; (void)d; }

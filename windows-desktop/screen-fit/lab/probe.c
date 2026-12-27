/* scratch: which other sizes does Windows accept on this display? prints raw results */
#include "win.h"
API(int, SetDisplayConfig, U, PATH *, U, MODE *, U);
API(int, SetProcessWindowStation, H);
void *memset(void *d, int c, U n) { B *p = d; while (n--) *p++ = (B)c; return d; }
void *memcpy(void *d, const void *s, U n) { B *p = d; const B *q = s; while (n--) *p++ = *q++; return d; }
static char out[8192]; static U used;
static void say(const char *s) { while (*s) out[used++] = *s++; }
static void num(int v) { char d[12]; int i = 0; U n = v < 0 ? (say("-"), (U)-v) : (U)v; do d[i++] = (char)('0' + n % 10); while (n /= 10); while (i) out[used++] = d[--i]; }
static PATH path[16]; static MODE mode[48];
static const U size[][2] = {{1152,1536},{1024,1365},{960,1280},{768,1024},{1024,768},{1280,1024},{800,600},{1080,1920},{1536,2048},{2048,1536}};
void start(void) {
	U n, np, nm, i, k; DEVMODE d; H h = GetStdHandle((U)-11);
	SetProcessDpiAwarenessContext((H)-3);
	say("raw modes:");
	for (i = 0;; ++i) { memset(&d, 0, sizeof(d)); d.size = sizeof(d); if (!EnumDisplaySettingsExW(0, i, &d, 6)) break;
		if (i < 24) { say(" "); num((int)d.width); say("x"); num((int)d.height); say("x"); num((int)d.bpp); say("@"); num((int)d.hz); say("/"); num((int)d.orientation); } }
	say("\r\n");
	for (k = 0; k < sizeof(size) / sizeof(*size); ++k) {
		num((int)size[k][0]); say("x"); num((int)size[k][1]);
		memset(&d, 0, sizeof(d)); d.size = sizeof(d); EnumDisplaySettingsExW(0, 0xffffffffu, &d, 0);
		d.fields = 0x180000; d.width = size[k][0]; d.height = size[k][1];
		say(" ChangeDisplaySettings test="); num(ChangeDisplaySettingsExW(0, &d, 0, 2, 0));
		for (i = 2; i <= 4; ++i) {                 /* centred, stretched, aspect */
			np = 16; nm = 48; QueryDisplayConfig(2, &np, path, &nm, mode, 0);
			mode[path[0].source.mode].body[0] = size[k][0]; mode[path[0].source.mode].body[1] = size[k][1]; path[0].target.scaling = i;
			say(" SetDisplayConfig/"); num((int)i); say("="); num(SetDisplayConfig(np, path, nm, mode, 0x20 | 0x40));
			say(","); num(SetDisplayConfig(np, path, nm, mode, 0x20 | 0x40 | 0x400));
		}
		/* "virtual mode": smaller desktop, scaled by the compositor to the full signal */
		np = 16; nm = 48; i = (U)QueryDisplayConfig(0x12, &np, path, &nm, mode, 0);
		say(" virtual q="); num((int)i); say(" modes="); num((int)nm); say(" flags="); num((int)path[0].flags);
		for (i = 0; i < nm; ++i) if (mode[i].type == 1) { mode[i].body[0] = size[k][0]; mode[i].body[1] = size[k][1]; }
		else if (mode[i].type == 3) { mode[i].body[6] = mode[i].body[7] = 0; mode[i].body[8] = size[k][0]; mode[i].body[9] = size[k][1]; }
		say(" set="); num(SetDisplayConfig(np, path, nm, mode, 0x20 | 0x40 | 0x8000)); say(","); num(SetDisplayConfig(np, path, nm, mode, 0x20 | 0x40 | 0x8000 | 0x400));
		say("\r\n");
	}
	WriteFile(h, out, used, &n, 0); ExitProcess(0);
}

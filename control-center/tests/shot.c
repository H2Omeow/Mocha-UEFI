/* Draws pages into .bmp files with made-up numbers, no window: shot.exe WIDTH HEIGHT PAGE FILE [SCROLL] [STATE], several times over.
 * Only for looking at the layout on this computer; never part of the program. */
#include "../src/win.h"
#include "../src/model.h"
#include "../src/icons.h"

static int told[8];
void present(int a, int b, int c, int d) { ++told[0]; told[1] += (c - a) * (d - b); }
void act(int what, int arg) { (void)what; (void)arg; }

#include "numbers.h"
static u32 value(const W **s) { u32 n = 0; while (**s == ' ') ++*s; while (**s >= '0' && **s <= '9') n = n * 10 + *(*s)++ - '0'; while (**s == ' ') ++*s; return n; }
void start(void) {
	const W *a = GetCommandLineW();
	while (*a && *a != ' ') ++a;
	for (;;) {
		static struct { u8 pad[2], bm[2]; u32 size, zero, at; BMIH h; } f;
		u32 w = value(&a), h, state, wr, y, down;
		i64 t0, t1, t2, t3;
		W name[260], line[200];
		int i = 0;
		H file;
		if (!w) break;
		h = value(&a);
		page = (int)value(&a);
		while (*a && *a != ' ' && i < 259) name[i++] = *a++;
		name[i] = 0;
		down = value(&a);
		state = value(&a);
		memset(&m, 0, sizeof(m));
		numbers((int)state % 10);
		canvas.w = (int)w; canvas.h = (int)h;
		canvas.px = grab(4ull * w * h);
		if (page == 99) {                               /* the icon alone on black and on white */
			clip_to(0, 0, (int)w, (int)h);
			for (y = 0; y < w * h; ++y) canvas.px[y] = y / (w * h / 2) ? 0xffffffff : 0xff000000;
			sc = 1; ox = oy = 0; painting = 1;
			app_icon(0, 0, (float)w); app_icon(0, (float)w, (float)w);
		} else {
			t0 = now_ms();
			ui_size((int)w, (int)h);
			t1 = now_ms();
			ui_update(1);
			t2 = now_ms();
			if (state >= 10) { ui_pointer(P_DOWN, (int)(state >= 20 ? w / 2 : w * 9 / 10), (int)(h * 3 / 5)); ui_pointer(P_UP, (int)(state >= 20 ? w / 2 : w * 9 / 10), (int)(h * 3 / 5)); }
			if (down) ui_wheel(-(int)down);
			told[0] = told[1] = 0;
			m.use = .37f; m.cpu_hist[HIST - 1] = .33f; m.percent -= state == 3 ? 0 : 1;
			t3 = now_ms();
			ui_update(0);
			say(line, 200, L"page %d %dx%d: background %d ms, page %d ms; after three new numbers %d pieces, %d pixels, %d ms\r\n", page, (int)w, (int)h, (int)(t1 - t0), (int)(t2 - t1), told[0], told[1], (int)(now_ms() - t3));
			for (i = 0; line[i]; ++i) ((char *)line)[i] = (char)line[i];
			WriteFile(((H(*)(u32))entry(L"kernel32.dll", "GetStdHandle"))((u32)-11), line, (u32)i, &wr, 0);
		}
		memset(&f, 0, sizeof(f));
		f.bm[0] = 'B'; f.bm[1] = 'M'; f.at = 54; f.size = 54 + 4 * w * h;
		f.h.size = 40; f.h.w = (int)w; f.h.h = -(int)h; f.h.planes = 1; f.h.bits = 32;
		file = CreateFileW(name, 0x40000000, 0, 0, 2, 0, 0);
		WriteFile(file, f.bm, 54, &wr, 0);
		WriteFile(file, canvas.px, 4 * w * h, &wr, 0);
		CloseHandle(file);
		drop(canvas.px);
	}
	ExitProcess(0);
}

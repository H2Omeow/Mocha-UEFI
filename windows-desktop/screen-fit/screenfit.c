/* ScreenFit: turn the picture and choose the text size on Windows 10 ARM32 15035, by tapping. No activation involved,
 * no administrator, no driver, nothing installed: it only calls the display settings interfaces Windows has anyway.
 *
 * Without arguments: a window with large buttons. With arguments (see usage[]): do it, say it in English, exit code
 * 0 done, 1 wrong arguments, 2 this display does not offer it, 3 Windows refused, 4 the display cannot be read.
 */
#include "win.h"

enum { ORIENT = 0x80, WIDTH = 0x80000, HEIGHT = 0x100000 };             /* DEVMODE.fields */
enum { TRY = 0, KEEP_IT = 1, ONLY_TEST = 2 };                           /* ChangeDisplaySettingsEx flags */
enum { ROTATED = 4 };                                                   /* EDS_ROTATEDMODE */
#define CURRENT 0xffffffffu
static const short percent[] = {100, 125, 150, 175, 200, 225, 250, 300, 350, 400, 450, 500};
enum { STEPS = sizeof(percent) / sizeof(*percent) };

void *memset(void *d, int c, U n) { B *p = d; while (n--) *p++ = (B)c; return d; }
void *memcpy(void *d, const void *s, U n) { B *p = d; const B *q = s; while (n--) *p++ = *q++; return d; }

/* ---- the display ---------------------------------------------------------------------------------------------- */

static DEVMODE now;                                                     /* what is on the screen */
static int step, low, high;                                             /* text size: indexes into percent[] */
static int can_scale;

static int read_mode(void) {
	memset(&now, 0, sizeof(now));
	now.size = sizeof(now);
	return EnumDisplaySettingsExW(0, CURRENT, &now, 0);
}
/* The unrotated panel is taller than wide. */
static int tall_panel(void) { return (now.height > now.width) ^ (now.orientation & 1); }

static int set_mode(U orientation, U flags) {
	DEVMODE d = now;
	d.fields = ORIENT | WIDTH | HEIGHT;
	if ((orientation ^ now.orientation) & 1) {
		d.width = now.height;
		d.height = now.width;
	}
	d.orientation = orientation;
	return ChangeDisplaySettingsExW(0, &d, 0, flags, 0);
}

/* The active path of the primary display (its desktop position is 0,0). */
static int main_path(PATH_SOURCE *out) {
	static PATH path[16];
	static MODE mode[48];
	U paths = 16, modes = 48, i;
	if (QueryDisplayConfig(2 /* only active */, &paths, path, &modes, mode, 0) || !paths)
		return 0;
	*out = path[0].source;
	for (i = 0; i < paths; ++i)
		if (path[i].source.mode < modes && !mode[path[i].source.mode].body[3] && !mode[path[i].source.mode].body[4])
			*out = path[i].source;
	return 1;
}
static int read_scale(void) {
	DPI_GET g = {.h = {.type = -3, .size = sizeof(g)}};
	PATH_SOURCE s;
	can_scale = 0;
	if (!main_path(&s))
		return 0;
	g.h.adapter = s.adapter;
	g.h.id = s.id;
	if (DisplayConfigGetDeviceInfo(&g.h) || g.min > 0 || g.max < 0)
		return 0;
	/* Windows counts from its recommended size; 100 % is g.min steps below that. */
	low = 0;
	high = g.max - g.min;
	if (high >= STEPS)
		high = STEPS - 1;
	step = g.cur - g.min;
	step = step < low ? low : step > high ? high : step;
	return can_scale = 1;
}
static int set_scale(int to) {
	DPI_GET g = {.h = {.type = -3, .size = sizeof(g)}};
	DPI_SET v = {.h = {.type = -4, .size = sizeof(v)}};
	PATH_SOURCE s;
	if (!main_path(&s))
		return 4;
	g.h.adapter = v.h.adapter = s.adapter;
	g.h.id = v.h.id = s.id;
	if (DisplayConfigGetDeviceInfo(&g.h))
		return 4;
	v.rel = to + g.min;
	return DisplayConfigSetDeviceInfo(&v.h) ? 3 : 0;
}
/* 0 upright, 1 on its side; +2 upside down, as the panel is built. */
static U orientation_for(int wide, int flipped) { return (U)((wide ^ !tall_panel()) + 2 * flipped); }
static int offered(U orientation) { return set_mode(orientation, ONLY_TEST) == 0; }

/* ---- the window ----------------------------------------------------------------------------------------------- */

enum { UPRIGHT, SIDEWAYS, UPRIGHT2, SIDEWAYS2, SMALLER, LARGER, BACK, CLOSE, YES, NO, BUTTONS, NONE = -1 };
static const W *const label[BUTTONS] = {
	L"竖屏", L"横屏", L"竖屏（倒过来）", L"横屏（倒过来）", L"字小一点", L"字大一点", L"还原", L"关闭", L"保留", L"不要，转回去",
};
static H window;
static int asking, seconds, pressed = NONE;                             /* asking: the picture was just turned */
static U before, first_orientation;
static int first_step;
static int allowed[4];
static W text[2][80];

static W *put(W *p, const W *s) { while (*s) *p++ = *s++; *p = 0; return p; }
static W *num(W *p, U n) {
	W d[10];
	int i = 0;
	do d[i++] = (W)('0' + n % 10); while (n /= 10);
	while (i) *p++ = d[--i];
	*p = 0;
	return p;
}
static U shrink(U pixels) { return (U)((float)pixels * 100.0f / (float)percent[step] + 0.5f); }

static void refresh_text(void) {
	W *p;
	p = put(text[0], now.width > now.height ? L"现在：横屏 " : L"现在：竖屏 ");
	num(put(num(p, now.width), L" × "), now.height);
	if (asking) {
		p = put(text[1], L"方向对吗？不点的话 ");
		put(num(p, (U)seconds), L" 秒后自动转回去");
	} else if (can_scale) {
		p = put(num(put(text[1], L"缩放 "), (U)percent[step]), L"%，看起来相当于 ");
		num(put(num(p, shrink(now.width)), L" × "), shrink(now.height));
	} else
		put(text[1], L"读不到缩放设置");
}
static void refresh(void) {
	read_mode();
	read_scale();
	refresh_text();
	InvalidateRect(window, 0, 0);
}
static int enabled(int b) {
	return b < SMALLER ? allowed[b] : b == SMALLER ? can_scale && step > low : b == LARGER ? can_scale && step < high : 1;
}
static int is_now(int b) { return b < SMALLER && now.orientation == orientation_for(b & 1, b >> 1); }

/* Two columns; the question takes the place of the four rows. */
static RECT place(int b) {
	RECT c, r;
	int gap, top, w, h, row = b >= YES ? 1 : b / 2;
	GetClientRect(window, &c);
	gap = c.right / 28;
	top = c.bottom / 4;
	w = (c.right - 3 * gap) / 2;
	h = (c.bottom - top - 4 * gap) / 4;
	r.left = gap + (b & 1) * (w + gap);
	r.top = top + row * (h + gap);
	r.right = r.left + w;
	r.bottom = r.top + h + (b >= YES ? h + gap : 0);
	return r;
}
static int hit(int lp) {
	int x = (short)lp, y = lp >> 16, b, from = asking ? YES : 0, to = asking ? BUTTONS : YES;
	for (b = from; b < to; ++b) {
		RECT r = place(b);
		if (x >= r.left && x < r.right && y >= r.top && y < r.bottom)
			return enabled(b) ? b : NONE;
	}
	return NONE;
}
static void write_text(H dc, const W *s, RECT r, int height, int bold, U color) {
	H font = CreateFontW(-height, 0, 0, 0, bold ? 700 : 400, 0, 0, 0, 1, 0, 0, 5, 0, L"Microsoft YaHei UI");
	H old = SelectObject(dc, font);
	SetTextColor(dc, color);
	DrawTextW(dc, s, -1, &r, 0x25 /* centred, one line */);
	SelectObject(dc, old);
	DeleteObject(font);
}
/* Drawn in memory and copied in one go, so that the seconds count down without flicker. */
static void paint(void) {
	PAINT p;
	RECT c, r;
	int b, size;
	H screen = BeginPaint(window, &p), dc = CreateCompatibleDC(screen), picture, blank, brush, old;
	GetClientRect(window, &c);
	picture = CreateCompatibleBitmap(screen, c.right, c.bottom);
	blank = SelectObject(dc, picture);
	SelectObject(dc, GetStockObject(8 /* no outline */));
	SetBkMode(dc, 1);
	PatBlt(dc, 0, 0, c.right, c.bottom, 0xff0062 /* white */);
	size = c.right / 20;
	r = c;
	r.top = c.bottom / 40;
	r.bottom = r.top + c.bottom / 9;
	write_text(dc, text[0], r, size * 5 / 4, 1, 0x202020);
	r.top = r.bottom;
	r.bottom += c.bottom / 12;
	write_text(dc, text[1], r, size * 4 / 5, 0, asking ? 0x2020c0 : 0x505050);
	for (b = asking ? YES : 0; b < (asking ? BUTTONS : YES); ++b) {
		U fill = is_now(b) || b == YES ? 0xb06018 : 0xf6e8dc, ink = is_now(b) || b == YES ? 0xffffff : 0x302010;
		if (!enabled(b)) {
			fill = 0xf0f0f0;
			ink = 0xb0b0b0;
		} else if (b == pressed)
			fill = 0xe0b080;
		r = place(b);
		brush = CreateSolidBrush(fill);
		old = SelectObject(dc, brush);
		RoundRect(dc, r.left, r.top, r.right, r.bottom, size, size);
		SelectObject(dc, old);
		DeleteObject(brush);
		write_text(dc, label[b], r, size, 0, ink);
	}
	BitBlt(screen, 0, 0, c.right, c.bottom, dc, 0, 0, 0xcc0020 /* copy */);
	SelectObject(dc, blank);
	DeleteObject(picture);
	DeleteDC(dc);
	EndPaint(window, &p);
}
/* Centre in the space the taskbar leaves, large enough for fingers in either direction. */
static void centre(void) {
	RECT a;
	int w, h;
	SystemParametersInfoW(0x30, 0, &a, 0);
	w = a.right - a.left;
	h = a.bottom - a.top;
	w = (w < h ? w : h) * 9 / 10;
	h = h * 9 / 10 < w ? h * 9 / 10 : w;
	SetWindowPos(window, 0, (a.left + a.right - w) / 2, (a.top + a.bottom - h) / 2, w, h, 0x14 /* no z-order, no focus */);
}
static void answer(int yes) {
	KillTimer(window, 1);
	asking = 0;
	if (yes)
		set_mode(now.orientation, KEEP_IT);
	else
		set_mode(before, KEEP_IT);
	refresh();
}
static void turn(U to) {
	if (to == now.orientation)
		return;
	before = now.orientation;
	if (set_mode(to, TRY) == 0) {                                   /* saved only after "keep" */
		asking = 1;
		seconds = 15;
		SetTimer(window, 1, 1000, 0);
	}
	refresh();
}
static void press(int b) {
	if (b < SMALLER)
		turn(orientation_for(b & 1, b >> 1));
	else if (b == YES || b == NO)
		answer(b == YES);
	else if (b == CLOSE)
		DestroyWindow(window);
	else {
		if (b == SMALLER || b == LARGER)
			set_scale(step + (b == LARGER ? 1 : -1));
		else {
			set_scale(first_step);
			if (now.orientation != first_orientation)
				set_mode(first_orientation, KEEP_IT);
		}
		refresh();
	}
}
static int proc(H w, U msg, U wp, int lp) {
	int b;
	switch (msg) {
	case 0x0f: paint(); return 0;
	case 0x7e: case 0x2e0: case 0x1a:                               /* the screen, its scale or the taskbar changed */
		centre();
		refresh();
		return 0;
	case 0x113:
		if (asking && --seconds <= 0)
			answer(0);
		else {
			RECT c;
			refresh_text();
			GetClientRect(w, &c);
			c.bottom /= 4;                                  /* only the line that counts down */
			InvalidateRect(w, &c, 0);
		}
		return 0;
	case 0x201:
		pressed = hit(lp);
		InvalidateRect(w, 0, 0);
		return 0;
	case 0x202:
		b = pressed;
		pressed = NONE;
		InvalidateRect(w, 0, 0);
		if (b != NONE && b == hit(lp))
			press(b);
		return 0;
	case 0x10:
		if (asking)
			answer(0);                                      /* closing is not "keep" */
		DestroyWindow(w);
		return 0;
	case 2: PostQuitMessage(0); return 0;
	}
	return DefWindowProcW(w, msg, wp, lp);
}
static int show(int turn_to) {
	WNDCLASS c = {.size = sizeof(c)};
	MSG m;
	int i;
	c.proc = proc;
	c.inst = GetModuleHandleW(0);
	c.cursor = LoadCursorW(0, (const W *)32512);
	c.brush = GetStockObject(0 /* white */);
	c.name = L"MochaScreenFit";
	RegisterClassExW(&c);
	window = CreateWindowExW(8 /* above the others: it must stay in reach after turning */, c.name, L"屏幕调整", 0xc80000, 0, 0,
				 600, 600, 0, 0, c.inst, 0);
	if (!window)
		return 3;
	first_orientation = now.orientation;
	first_step = step;
	for (i = 0; i < 4; ++i)
		allowed[i] = offered(orientation_for(i & 1, i >> 1));
	centre();
	refresh();
	ShowWindow(window, 5);
	SetForegroundWindow(window);
	if (turn_to >= 0)
		turn((U)turn_to);
	while (GetMessageW(&m, 0, 0, 0) > 0) {
		TranslateMessage(&m);
		DispatchMessageW(&m);
	}
	return 0;
}

/* ---- the command line ------------------------------------------------------------------------------------------ */

static char out[2048];
static U used;
static void say(const char *s) { while (*s && used < sizeof(out)) out[used++] = *s++; }
static void say_num(U n) {
	char d[10];
	int i = 0;
	do d[i++] = (char)('0' + n % 10); while (n /= 10);
	while (i && used < sizeof(out)) out[used++] = d[--i];
}
static void finish(int code) {
	H h = GetStdHandle((U)-11);
	U n;
	if (used) {
		if (!h || h == (H)-1) {                                 /* a window program gets no console of its own */
			AttachConsole((U)-1);
			h = GetStdHandle((U)-11);
		}
		WriteFile(h, out, used, &n, 0);
	}
	ExitProcess((U)code);
}
static const char usage[] =
	"ScreenFit                      window with buttons\r\n"
	"ScreenFit info                 what is set, what this display offers\r\n"
	"ScreenFit portrait|landscape|portrait2|landscape2 [/y]\r\n"
	"                               turn; without /y it turns back after 15 s unless confirmed\r\n"
	"ScreenFit scale 100|125|150|175|200|225|250|...\r\n";

static void say_size(U w, U h) { say_num(w); say("x"); say_num(h); }
static void info(void) {
	static DEVMODE d;
	U seen[32][2], n = 0, i, k;
	say("screen "); say_size(now.width, now.height);
	say(" turned "); say_num(now.orientation * 90);
	say("\r\nscale ");
	if (can_scale) {
		say_num((U)percent[step]); say("% possible "); say_num((U)percent[low]); say(".."); say_num((U)percent[high]);
	} else
		say("unreadable");
	say("\r\noffers");
	for (i = 0;; ++i) {
		memset(&d, 0, sizeof(d));
		d.size = sizeof(d);
		if (!EnumDisplaySettingsExW(0, i, &d, ROTATED))
			break;
		for (k = 0; k < n && (seen[k][0] != d.width || seen[k][1] != d.height); ++k);
		if (k == n && n < 32) {
			seen[n][0] = d.width;
			seen[n++][1] = d.height;
			say(" "); say_size(d.width, d.height);
		}
	}
	say(" ("); say_num(i); say(" modes)\r\nturning");
	for (i = 0; i < 4; ++i) {
		say(" "); say_num(i * 90); say(offered(i) ? "=yes" : "=no");
	}
	say("\r\n");
}
static int word(const W **p, const char *want) {
	const W *s = *p;
	while (*want && ((*s | 0x20) == *want || *s == *want)) ++s, ++want;
	if (*want || (*s && *s != ' '))
		return 0;
	while (*s == ' ') ++s;
	*p = s;
	return 1;
}
static int command(const W *p) {
	static const char *const way[] = {"portrait", "landscape", "portrait2", "landscape2"};
	int i;
	if (word(&p, "info") && !*p) {
		info();
		return 0;
	}
	if (word(&p, "scale")) {
		U n = 0;
		while (*p >= '0' && *p <= '9' && n < 1000) n = n * 10 + (U)(*p++ - '0');
		while (*p == ' ') ++p;
		for (i = 0; i < STEPS && (U)percent[i] != n; ++i);
		if (*p || i == STEPS)
			return 1;
		if (!can_scale)
			return 4;
		if (i > high) {
			say("not offered, highest is "); say_num((U)percent[high]); say("\r\n");
			return 2;
		}
		i = set_scale(i);
		say(i ? "refused\r\n" : "done\r\n");
		return i;
	}
	for (i = 0; i < 4; ++i)
		if (word(&p, way[i])) {
			U to = orientation_for(i & 1, i >> 1);
			if (!offered(to)) {
				say("this display does not offer that direction\r\n");
				return 2;
			}
			if (!*p)
				return show((int)to);
			if (!word(&p, "/y") || *p)
				return 1;
			i = set_mode(to, KEEP_IT);
			say(i ? "refused\r\n" : "done\r\n");
			return i ? 3 : 0;
		}
	return 1;
}
void start(void) {
	const W *p = GetCommandLineW();
	int quoted = 0, code;
	for (; *p && (quoted || *p != ' '); ++p) quoted ^= *p == '"';
	while (*p == ' ') ++p;
	SetProcessDpiAwarenessContext((H)-3);                           /* real pixels, not scaled ones */
	if (!read_mode()) {
		say("no display\r\n");
		finish(4);
	}
	read_scale();
	code = *p ? command(p) : show(-1);
	if (code == 1)
		say(usage);
	finish(code);
}

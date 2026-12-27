/* The window's contents. The home page follows the picture the user gave; its measures are the measures of that picture. */
#include "icons.h"
#include "model.h"

#define WHITE 0xfff4f7ffu
#define SOFT 0xffc5cee9u
#define DIM 0xff8d99c4u
#define FAINT 0xff64709cu
#define BLUE 0xff2f9bffu
#define GREEN 0xff34e58fu
#define VIOLET 0xff9560ffu
#define PINK 0xfff58bb0u
#define AMBER 0xffffb648u
#define RED 0xffff6b74u

Model m;
int page, maximised;
extern const Image *girl(void);                                 /* the cat girl, three pixels a unit */

static float UW = 1280, UH = 720;                               /* the window in units */
static int upright;                                             /* taller than wide */
static Image scene, sprite;
static float scroll, deepest;                                   /* of the page, units */
static float X0, X1;                                            /* the room for the pages */
#define TOP 184.0f

/* ---- what changed --------------------------------------------------------------------------------------------- */

enum { BOXES = 200, SPOTS = 96 };
typedef struct { int x0, y0, x1, y1; u32 sum; } Box;
static Box seen[BOXES], dirty[BOXES * 2];
static int boxes, known, dirts;
static int view0;                                               /* pixels: pages are only seen below this line */
static int moved;                                               /* the page was scrolled: all of it is painted anyway */
typedef struct { int x0, y0, x1, y1, what, arg, layer; } Spot;
static Spot spot[SPOTS];
static int spots, layer;
static int over_what, over_arg, over_x, held_what, held_arg, held_x; /* x tells two places apart that do the same */

static int pixel(float u, float o) { return ifloor(o + u * sc + 0.5f); }
static int size_of(const Box *b) { return (b->x1 - b->x0) * (b->y1 - b->y0); }
static void soil(int x0, int y0, int x1, int y1) {
	Box b = {x0, y0, x1, y1, 0};
	int i;
	if (x0 >= x1 || y0 >= y1)
		return;
	for (i = 0; i < dirts; ++i) {                           /* one place instead of two, unless that means much more to paint */
		Box *o = dirty + i, j = {b.x0 < o->x0 ? b.x0 : o->x0, b.y0 < o->y0 ? b.y0 : o->y0, b.x1 > o->x1 ? b.x1 : o->x1, b.y1 > o->y1 ? b.y1 : o->y1, 0};
		if (size_of(&j) <= size_of(&b) + size_of(o)) {
			b = j;
			*o = dirty[--dirts];
			i = -1;                                 /* it may reach others now */
		}
	}
	if (dirts < BOXES * 2)
		dirty[dirts++] = b;
}
/* Everything between box() and end() is repainted together when any of it is different from the last time. A box inside another one
 * counts for itself: what changes every second gets its own, and the large card around it is only painted where that one lies. */
static struct { u32 sum; int hidden, at; } outer[8];
static int deep;
static void box(float x, float y, float w, float h) {
	int at = boxes;
	Box b = {pixel(x, ox) - 2, pixel(y, oy) - 2, pixel(x + w, ox) + 2, pixel(y + h, oy) + 2, 0}, *o = seen + at;
	outer[deep].sum = sum;
	outer[deep].at = at;
	outer[deep++].hidden = hidden;
	if (painting) {
		hidden = hidden || !touches(x - 2 / sc, y - 2 / sc, w + 4 / sc, h + 4 / sc);
		return;
	}
	if (b.y0 < view0) b.y0 = view0;
	if (moved && view0) {
	} else if (at >= known)
		soil(b.x0, b.y0, b.x1, b.y1);
	else if (o->x0 != b.x0 || o->y0 != b.y0 || o->x1 != b.x1 || o->y1 != b.y1) {
		soil(o->x0, o->y0, o->x1, o->y1);
		soil(b.x0, b.y0, b.x1, b.y1);
	}
	b.sum = o->sum;
	*o = b;
	sum = 2166136261u;
	if (boxes < BOXES - 1)
		++boxes;
}
static void end(void) {
	Box *o = seen + outer[--deep].at;
	hidden = outer[deep].hidden;
	if (painting)
		return;
	if (outer[deep].at < known && o->sum != sum && !(moved && view0))
		soil(o->x0, o->y0, o->x1, o->y1);
	o->sum = sum;
	sum = outer[deep].sum;
}
/* A place that can be tapped. Returns 0, 1 with the mouse over it, 2 while it is held down. */
static int hot(int what, int arg, float x, float y, float w, float h) {
	int left = pixel(x, ox), is = held_what == what && held_arg == arg && held_x == left ? 2 : over_what == what && over_arg == arg && over_x == left && !held_what ? 1 : 0;
	if (spots < SPOTS) {
		Spot s = {left, pixel(y, oy), pixel(x + w, ox), pixel(y + h, oy), what, arg, layer};
		if (s.y0 < view0) s.y0 = view0;
		if (s.y0 < s.y1) spot[spots++] = s;
	}
	return is;
}

/* ---- parts ---------------------------------------------------------------------------------------------------- */

static void shade(float x, float y, float w, float h, u32 a, u32 b, u32 c) {
	rrect(x, y, w, h, 18);
	fill(lin3(x, y, x + w * 0.8f, y + h, a, 0.45f, b, c));
	ring(x, y, w, h, 18, 1.1f, lin(x, y, x + w * 0.5f, y + h, 0xff2c3c72, 0xff223060));
}
static void card(float x, float y, float w, float h) { shade(x, y, w, h, 0xf20f1d48, 0xf20b183d, 0xec0f1c46); }
static void dark_card(float x, float y, float w, float h) { shade(x, y, w, h, 0xf20e1b43, 0xf2091533, 0xec0b1738); }
static void head(float x, float y, int ic, u32 c, const W *s) { /* a card's title with a small icon; y: the card's top */
	icon(ic, x + 35, y + 31, 23, flat(c));
	text(s, x + 58, y + 37.5f, BOLD, 18, WHITE, LEFT);
}
/* A number that changes often: its own box, as wide as it can get. x, y: as for text(). */
static void live(const W *s, float x, float y, float room, int font, float size, u32 c, int align) {
	box(align == RIGHT ? x - room : x - 2, y - size, room + 2, size * 1.35f);
	text(s, x, y, font, size, c, align);
	end();
}
static float field(float x, float y, float w, const W *label, const W *value) {
	text(label, x, y, REGULAR, 15.5f, DIM, LEFT);
	live(value, x + w, y, w - 100, REGULAR, 15.5f, WHITE, RIGHT);
	return y + 29;
}
static void bar(float x, float y, float w, float h, float v, u32 a, u32 b) {
	v = v < 0 ? 0 : v > 1 ? 1 : v;
	v = (float)(int)(v * w * sc + 0.5f) / (w * sc);         /* less than a pixel is no change */
	box(x, y, w, h);
	rrect(x, y, w, h, h / 2);
	fill(lin(x, y, x + w, y, 0xff223263, 0xff32488a));
	if (v > 0.001f) {
		rrect(x, y, hi(w * v, h), h, h / 2);
		fill(lin(x, y, x + w * v, y, a, b));
	}
	end();
}
/* The newest value at the right end, one step per tick; the scale grows with the values, 25 % fills it at least. */
static void curve(float x, float y, float w, float h, float corner, const float *v, int n, u32 c) {
	float px[HIST], py[HIST], t[HIST], top = 0.25f, step = w / 41, bottom = y + h, d;
	int i, shown = n < 42 ? n : 42, from = HIST - shown, pass, keep = cx1;
	if (shown < 2)
		return;
	if (cx1 > pixel(x + w, ox)) cx1 = pixel(x + w, ox);     /* its round end stays inside the card */
	v += from;
	for (i = 0; i < shown; ++i) top = hi(top, v[i]);
	for (i = 0; i < shown; ++i) {
		float a = v[i ? i - 1 : 0], b = v[i], e = v[i < shown - 1 ? i + 1 : i];
		px[i] = x + w - step * (float)(shown - 1 - i);
		py[i] = bottom - 9 - (h - 17) * (a + 2 * b + e) / 4 / top;
	}
	for (i = 0; i < shown; ++i) {                           /* slopes: level at every peak, so nothing swings over */
		float l = i ? py[i] - py[i - 1] : 0, r = i < shown - 1 ? py[i + 1] - py[i] : 0;
		t[i] = l * r <= 0 ? 0 : 2 * l * r / (l + r);
	}
	for (pass = 0; pass < 3; ++pass) {
		move(px[0], py[0]);
		for (i = 1; i < shown; ++i)
			cubic(px[i - 1] + step / 3, py[i - 1] + t[i - 1] / 3, px[i] - step / 3, py[i] - t[i] / 3, px[i], py[i]);
		if (pass == 0) {
			d = x + w;
			line(d, bottom - corner);
			arc(d - corner, bottom - corner, corner, 0, 90);
			line(hi(px[0], x - 21 + corner), bottom);
			shut();
			fill(lin3(x, y, x, bottom, fade(c, 0.62f), 0.5f, fade(c, 0.26f), fade(c, 0.05f)));
		} else
			stroke(pass == 1 ? 6.5f : 2.3f, flat(fade(c, pass == 1 ? 0.13f : 1)));
	}
	cx1 = keep;
}
static int button(int what, int arg, float x, float y, float w, float h, const W *s, int main) {
	int is = hot(what, arg, x, y, w, h);
	float r = lo(h / 2, 11), size = lo(17, h * 0.42f);
	rrect(x, y, w, h, r);
	if (main)
		fill(lin(x, y, x + w * 0.7f, y + h, is == 2 ? 0xff1a5ad8 : is ? 0xff3a86ff : 0xff2676ff, is == 2 ? 0xff1149c4 : 0xff175ffa));
	else
		fill(flat(is == 2 ? 0xff1b2f6b : is ? 0xff22397c : 0xff182a60));
	ring(x, y, w, h, r, 1, flat(main ? 0xff4b93f5 : 0xff2f4584));
	text(s, x + w / 2, y + h / 2 + size * 0.36f, main ? BOLD : REGULAR, size, WHITE, MIDDLE);
	return is;
}
static void toggle(int what, int arg, float x, float y, int on) {
	int is = hot(what, arg, x - 12, y - 10, 74, 48);
	rrect(x, y, 50, 28, 14);
	fill(on ? lin(x, y, x + 50, y, 0xff1f6bff, 0xff2f9bff) : flat(0xff25346a));
	if (is) {
		rrect(x, y, 50, 28, 14);
		fill(flat(0x18ffffff));
	}
	circle(x + (on ? 36 : 14), y + 14, 10.4f);
	fill(flat(on ? 0xffffffff : 0xffaab5dc));
}
static void choice(int what, float x, float y, float w, float h, const W *const *s, int n, int now, int possible) {
	float step = w / (float)n;
	int i;
	rrect(x, y, w, h, 12);
	fill(flat(0xff0a1537));
	ring(x, y, w, h, 12, 1, flat(0xff263768));
	for (i = 0; i < n; ++i) {
		float X = x + step * (float)i;
		int can = possible >> i & 1, is = can ? hot(what, i, X, y, step, h) : 0;
		if (i == now) {
			rrect(X + 3, y + 3, step - 6, h - 6, 9.5f);
			fill(lin(X, y, X + step, y + h, 0xff2676ff, 0xff1558ee));
		} else if (is) {
			rrect(X + 3, y + 3, step - 6, h - 6, 9.5f);
			fill(flat(is == 2 ? 0xff1a2c64 : 0xff14234f));
		}
		text(s[i], X + step / 2, y + h / 2 + 6, i == now ? BOLD : REGULAR, 16, i == now ? WHITE : can ? SOFT : FAINT, MIDDLE);
	}
}
static void pill(float right, float cy, const W *s, u32 c) {
	float w = width(s, REGULAR, 14.5f) + 26;
	rrect(right - w, cy - 14, w, 28, 14);
	fill(flat(fade(c, 0.17f)));
	text(s, right - w / 2, cy + 5.2f, REGULAR, 14.5f, c, MIDDLE);
}
static const W *gigabytes(W *t, u64 bytes) {
	float g = (float)(u32)(bytes >> 20) / 1024;
	if (g >= 100) say(t, 24, L"%.0f GB", (double)g);
	else if (g >= 1) say(t, 24, L"%.1f GB", (double)g);
	else say(t, 24, L"%d MB", (int)(bytes >> 20));
	return t;
}
static const W none[] = L"暂无";

/* ---- the background, painted once per window size -------------------------------------------------------------- */

static void beam(float x0, float x1, float y0, float x2, float x3, float y1, Paint p) {
	move(x0, y0);
	line(x1, y0);
	line(x3, y1);
	line(x2, y1);
	shut();
	fill(p);
}
static void paint_scene(void) {
	float R = UW - 4, d = R - 1276, b = 180, x = 187;       /* d: the banner's pictures keep their distance to the right edge */
	rect(0, 0, UW, UH);
	fill(lin3(0, 0, UW, 0, 0xff01061c, 0.6f, 0xff02071e, 0xff050f30));
	rect(0, 0, UW, UH);
	fill(rad3(UW + 20, UH + 30, lo(UW, 900) * 0.52f, 330, 0xf23a6af0, 0.4f, 0x742652bc, 0x00183a90));
	beam(UW - 70, UW - 26, UH - 104, UW - 178, UW - 134, UH, flat(0x0c9fc0ff));
	beam(UW - 26, UW - 18, UH - 104, UW - 134, UW - 126, UH, flat(0x169fc0ff));
	/* title bar */
	rect(d + 700, 0, UW - d - 700, 42);
	fill(lin3(d + 700, 0, UW, 0, 0x00081840, 0.55f, 0xb0081842, 0x60061234));
	beam(d + 972, d + 1085, 0, d + 920, d + 1043, 42, lin3(d + 930, 0, d + 1070, 0, 0x5a3560c8, 0.7f, 0x823560c8, 0x5a3560c8));
	/* menu */
	rrect4(-1, -1, 188, UH - 7, 0, 0, 16, 16);
	fill(lin(0, 0, 0, UH, 0xff071335, 0xff10235c));
	rrect4(-1, -1, 188, UH - 7, 0, 0, 16, 16);
	fill(lin(0, 0, 187, 0, 0x00020a23, 0xc0020a23));
	rect(0, 0, 187, 60);
	fill(lin(0, 0, 0, 60, 0xb002081f, 0x0002081f));
	move(x + 14, 42);
	line(x + 10.5f, 42);
	arc(x + 10.5f, 52.5f, 10.5f, 270, 180);
	line(x, UH - 24);
	arc(x - 16, UH - 24, 16, 0, 90);
	line(15, UH - 8);
	arc(15, UH - 23, 15, 90, 180);
	line(0, 42);
	stroke(1.1f, lin3(0, UH, x, UH, 0xff2a3970, 0.6f, 0xff1b2850, 0xff233161));
	/* banner */
	rrect4(x, 42, R - x, b - 42, 10, 12, 0, 0);
	{
		Paint p = {1, 6, d + 187, 0, R, 0, {0, 0.24f, 0.47f, 0.61f, 0.72f, 1}, {0xff030a24, 0xff071339, 0xff0e2260, 0xff1e3e9c, 0xff3c63d2, 0xff2a56d8}};
		p.y1 = 40;                                      /* a little lighter downwards */
		fill(p);
	}
	rect(x, 42, R - x, b - 42);
	fill(rad3(d + 960, 60, 230, 120, 0x6a86a8ff, 0.4f, 0x2a6a90ff, 0x003a63d8));
	if (!upright) {
		beam(d + 577, d + 637, 42, d + 487, d + 537, b, lin(d + 555, 0, d + 600, 30, 0x002a50b0, 0x4a2a50b0));
		beam(d + 637, d + 688, 42, d + 537, d + 568, b, lin3(d + 600, 42, d + 590, b, 0x8a2f57bc, 0.5f, 0x5a2f57bc, 0x7a2f57bc));
	}
	beam(d + 930, d + 1040, 42, d + 778, d + 900, b, lin(d + 880, 60, d + 960, 120, 0x16a8c0ff, 0x0aa8c0ff));
	beam(d + 1232, d + 1256, 42, d + 1108, d + 1132, b, lin(d + 1232, 42, d + 1130, b, 0x3a5a8cff, 0x105a8cff));
	move(d + 1256, 42);
	line(R, 42);
	line(R, 62);
	line(d + 1170, b);
	line(d + 1132, b);
	shut();
	fill(lin(R, 42, d + 1150, b, 0x5a3f78ff, 0x285080ff));
	{                                                       /* waves */
		int i;
		for (i = 0; i < 2; ++i) {
			move(hi(d + 562, x), b);
			if (d + 562 < x) line(x, b - 30);
			else cubic(d + 600, b - 20, d + 630, b - 32, d + 667, b - 32);
			cubic(d + 715, b - 32, d + 745, b - 7, d + 792, b - 7);
			cubic(d + 835, b - 7, d + 855, b - 27, d + 897, b - 27);
			cubic(d + 940, b - 27, d + 960, b - 12, d + 1000, b - 12);
			if (!i) {
				line(d + 1100, b);
				shut();
				fill(lin3(d + 562, 0, d + 1100, 0, 0x501a3a9a, 0.6f, 0x482a4fc0, 0x003a60d0));
			} else
				stroke(1, lin3(d + 562, 0, d + 1000, 0, 0x007f9cf0, 0.35f, 0x4a7f9cf0, 0x307f9cf0));
		}
	}
	rect(x + 9, 42, R - x - 20, 1);
	fill(lin3(x, 0, R, 0, 0x305c78c8, 0.72f, 0xc0a8c4ff, 0x705c8cf8));
	rect(x, b - 0.6f, R - x, 1.2f);
	fill(lin3(x, 0, R, 0, 0x501c3066, 0.6f, 0xa03558b8, 0xc04a74e0));
	if (!upright)
		paw(d + 828.5f, 97.5f, 1, 0, 0xc05f72e0);
	paw(d + 1244.5f, 140, 0.86f, 10, 0x8c8a9cff);
	heart(upright ? d + 958 : d + 937, upright ? 80 : 96.5f, upright ? 0.85f : 1, lin(d + 925, 80, d + 945, 113, 0xffffb9cd, 0xfff796b8));
	picture(&sprite, d + 949, 25);
}

/* ---- frame: title bar and menu --------------------------------------------------------------------------------- */

static const W *const title_of[PAGES] = {L"Mocha Control Center", L"硬件信息", L"性能调节", L"驱动管理", L"设置中心", L"关于"};
static const W *const line_of[PAGES] = {
	L"小米平板 1 · 专注于硬件管理与性能优化", L"这台平板现在的样子，全部是读出来的", L"能调的都在这里，不能调的也说明原因",
	L"每个驱动是不是在正常工作", L"软件自己的设置，和 Windows 的常用入口", L"这个软件是什么，数字从哪里来",
};
static const int menu_icon[PAGES] = {I_HOME, I_CHIP, I_GAUGE, I_GEAR, I_NUT, I_INFO};

static void frame(void) {
	float x, y = UH - 720;
	int i, is;
	box(0, 0, 187, 42);
	app_icon(22, 8, 26.5f);
	text(title_of[HOME], 62, 27.3f, MEDIUM, 15.7f, WHITE, LEFT);
	end();
	box(188, 0, UW - 188 - 170, 42);                        /* the rest of the title when the window is upright */
	end();
	for (i = 0; i < 3; ++i) {
		static const float place[3] = {136.5f, 83.5f, 30};
		x = UW - place[i];
		box(x - 25, 0, 50, 41);
		is = hot(i == 0 ? A_MIN : i == 1 ? A_MAX : A_CLOSE, 0, x - 26, 0, i == 2 ? 56 : 52, 42);
		if (is) {
			rrect(x - 21, 5, 42, 31, 8);
			fill(flat(i == 2 ? (is == 2 ? 0xffb8323a : 0xffe0464e) : is == 2 ? 0x40ffffff : 0x26ffffff));
		}
		if (i == 0) {
			move(x - 6, 21);
			line(x + 6, 21);
		} else if (i == 1 && !maximised)
			rrect(x - 6.2f, 14.6f, 12.4f, 12.4f, 1.4f);
		else if (i == 1) {
			rrect(x - 6.6f, 17, 10, 10, 1.2f);
			stroke(1.7f, flat(WHITE));
			move(x - 3.4f, 14);
			line(x + 5.4f, 14);
			quad(x + 6.6f, 14, x + 6.6f, 15.2f);
			line(x + 6.6f, 23.6f);
		} else {
			move(x - 6, 15);
			line(x + 6, 27);
			move(x + 6, 15);
			line(x - 6, 27);
		}
		stroke(1.8f, flat(WHITE));
		end();
	}
	box(20, 70, 150, 90);
	logo(28, 78, 128);
	end();
	for (i = 0; i < PAGES; ++i) {
		float c = i ? 281 + 56.5f * (float)(i - 1) : 214;
		box(5, c - 30, 176, 60);
		is = hot(A_NAV, i, 6, c - 29, 172, 58);
		if (i == page) {
			rrect(6.5f, c - 29.5f, 172, 59, 13);
			fill(lin3(6, 0, 179, 0, 0xff1a6bff, 0.42f, 0xff104bbd, 0xff0c2f7c));
			ring(6.5f, c - 29.5f, 172, 59, 13, 1.2f, lin3(6, 0, 179, 0, 0xff48a6ff, 0.35f, 0xff2560d0, 0xff1a3f94));
		} else if (is) {
			rrect(6.5f, c - 27.5f, 172, 55, 13);
			fill(flat(is == 2 ? 0x384a78e0 : 0x204a78e0));
		}
		icon(menu_icon[i], 41.5f, c, i == HOME ? 31 : 29, flat(i == page ? 0xfff6faff : 0xffa9b5e2));
		text(i ? title_of[i] : L"主页", 76.5f, c + 6, i == page ? BOLD : MEDIUM, 16.6f, i == page ? 0xffffffff : 0xffb4bee2, LEFT);
		end();
	}
	box(12, y + 600, 170, 84);
	rect(22, y + 607, 146, 1);
	fill(flat(0xff2a3c74));
	rrect(26, y + 631, 26, 36, 4);
	glow(9, flat(0x50289cff));
	drop_path();
	icon(I_TABLET, 38.7f, y + 649, 38.5f, lin(24, y + 630, 54, y + 668, 0xff3fc0ff, 0xff2296ff));
	text(L"Xiaomi Mi Pad 1", 69.5f, y + 645, MEDIUM, 13.3f, WHITE, LEFT);
	text(L"Mocha", 69.5f, y + 666, MEDIUM, 13.6f, 0xffa4b0da, LEFT);
	end();
	box(189, 60, upright ? 400 : 640, 100);
	i = page != HOME;                                       /* Chinese titles are shorter: a little larger */
	text(title_of[page], 223.5f, 111.5f, BOLD, upright ? 29 : i ? 36 : 34, 0x60000820, LEFT);
	text(title_of[page], 222.5f, 110, BOLD, upright ? 29 : i ? 36 : 34, 0xffffffff, LEFT);
	text(line_of[page], 223, upright ? 140 : 143, MEDIUM, upright ? 15.8f : 19, 0xffc0cae8, LEFT);
	end();
}

/* ---- home page -------------------------------------------------------------------------------------------------- */

static void big(float x, float base, const W *a, const W *unit, float size, float small) {
	text(a, x, base, BOLD, size, WHITE, LEFT);
	text(unit, x + width(a, BOLD, size) + size * 0.24f, base, BOLD, small, WHITE, LEFT);
}
static void clock_card(int gpu, float x, float y, float w, float h) {
	float more = h - 173, o = more * 0.22f, deep = 56 + more * 0.62f, use = gpu ? m.gpu_use : m.use;
	int khz = gpu ? (m.gpu ? m.gpu_khz : NONE) : m.mhz * 1000, n = gpu ? m.gpu_n : m.cpu_n;
	W t[32], u[8] = L"GHz";
	int is;
	box(x, y, w, h);
	is = hot(A_NAV, HARDWARE, x, y, w, h);
	card(x, y, w, h);
	box(x + 18, y + h - deep - 3, w - 18, deep + 3);
	curve(x + 21, y + h - deep, w - 22, deep - 1, 17, gpu ? m.gpu_hist : m.cpu_hist, n, gpu ? 0xff35dc86 : 0xff2ba0fa);
	end();
	if (gpu) gpu_icon(x + 45, y + 45 + o, 0.98f);
	else cpu_icon(x + 47.5f, y + 45 + o, 1);
	text(gpu ? L"GPU (GK20A)" : L"CPU", x + 101, y + 44 + o, MEDIUM, 20, WHITE, LEFT);
	if (khz <= 0) {
		text(gpu ? L"驱动没有运行" : none, x + 101, y + 84 + o, BOLD, 25, SOFT, LEFT);
	} else {
		if (khz >= 1000000) say(t, 32, L"%.2f", (double)khz / 1e6);
		else {
			say(t, 32, L"%d", (khz + 500) / 1000);
			say(u, 8, L"MHz");
		}
		big(x + 100, y + 87 + o, t, u, 37, 29);
	}
	if (khz > 0 || !gpu) {
		if (use >= 0) say(t, 32, L"使用率 %d%%", (int)(use * 100 + 0.5f));
		else say(t, 32, L"使用率 %s", gpu ? none : L"—");
		live(t, x + 101, y + 121 + o, w - 106, MEDIUM, 19.2f, SOFT, LEFT);
	}
	if (is == 2) {
		rrect(x, y, w, h, 18);
		fill(flat(0x10ffffff));
	}
	end();
}
static void memory_card(float x, float y, float w, float h) {
	float o = (h - 173) * 0.5f, v = m.ram ? (float)(u32)(m.ram_used >> 20) / (float)(u32)(m.ram >> 20) : 0;
	W a[24], b[40];
	box(x, y, w, h);
	hot(A_NAV, SPEED, x, y, w, h);
	card(x, y, w, h);
	ram_icon(x + 50, y + 43.5f + o * 0.6f, 1);
	text(L"内存", x + 102, y + 45 + o * 0.6f, MEDIUM, 19.2f, WHITE, LEFT);
	if (m.ram) {
		say(a, 24, L"%.1f", (double)(u32)(m.ram_used >> 20) / 1024);
		say(b, 40, L"GB / %.1f GB", (double)(u32)(m.ram >> 20) / 1024);
		box(x + 98, y + 52 + o * 0.8f, w - 104, 44);
		big(x + 102, y + 86 + o * 0.8f, a, b, 36, 22);
		end();
		say(a, 24, L"%d%%", (int)(v * 100 + 0.5f));
		live(a, x + 102, y + 121 + o, 80, MEDIUM, 21.5f, WHITE, LEFT);
	}
	bar(x + 19, y + h - 35 - o * 0.35f, w - 38, 18, v, 0xff8a50fb, VIOLET);
	end();
}
static void battery_card(float x, float y, float w, float h) {
	float o = (h - 145) / 2, bx = w > 600 ? 230 : 198;
	int low = m.battery && m.percent <= 15 && m.mw <= 0;
	u32 a = low ? 0xffff9d5c : 0xff39e893, b = low ? 0xffff6b5c : 0xff27d884;
	W t[48];
	box(x, y, w, h);
	hot(A_NAV, HARDWARE, x, y, w, h);
	dark_card(x, y, w, h);
	battery_icon(x + 49.5f, y + 48.5f + o, 1, m.battery ? (float)m.percent / 100 : 0, m.battery && m.mw > 0, a, b);
	text(L"电池", x + 101, y + 43.5f + o, MEDIUM, 18.8f, WHITE, LEFT);
	if (!m.battery) {
		text(L"没有读到电池", x + 101, y + 86 + o, BOLD, 25, SOFT, LEFT);
		end();
		return;
	}
	say(t, 48, L"%d%%", m.percent);
	text(t, x + 100, y + 94 + o, BOLD, 39.5f, WHITE, LEFT);
	say(t, 48, L"%.2f V", (double)m.mv / 1000);
	live(t, x + 101, y + 126 + o, 90, MEDIUM, 19.4f, 0xffa9b4da, LEFT);
	bar(x + bx, y + 109 + o, w - bx - 28, 18, (float)m.percent / 100, a, b);
	if (m.mw != NONE) {                                     /* the picture has nothing here; whether it charges matters on this tablet */
		if (m.mw > 0) say(t, 48, L"正在充电 %.1f W", (double)m.mw / 1000);
		else if (m.mw < 0) say(t, 48, m.mains ? L"接着电源，但还在放电 %.1f W" : L"正在用电池 %.1f W", (double)-m.mw / 1000);
		else say(t, 48, L"没有充也没有放");
		live(t, x + w - 28, y + 98 + o, w - bx - 28, REGULAR, 15, m.mw > 0 ? GREEN : DIM, RIGHT);
	}
	end();
}
static int trouble(void) {
	int i, n = 0;
	for (i = 0; i < m.checks; ++i) n += m.check[i].ok == 0;
	return n;
}
static void status_card(float x, float y, float w, float h) {
	float o = (h - 145) / 2, r = x + w, b = y + h;
	int n = trouble(), done = m.hour >= 0, is;
	u32 c = !done ? 0xff8d99c4 : n ? AMBER : GREEN;
	W t[48];
	box(x, y, w, h);
	is = hot(A_CHECKS, 0, x, y, w, h);
	dark_card(x, y, w, h);
	/* light from the corner, and two beams, inside the card's round corners */
	rrect(x + 1, y + 1, w - 2, h - 2, 17);
	fill(rad3(r + 10, b + 14, 300, 185, 0xe82f55d2, 0.45f, 0x70203f9e, 0x00142c70));
	beam(r - 108, r - 81, y + 1, r - 263, r - 245, b - 1, flat(0x203a5cc0));
	beam(r - 16 - 60, r - 40, y + 1, r - 230, r - 195, b - 1, flat(0x0e7a98ff));
	circle(x + 60.5f, y + 61 + o, 30.5f);
	glow(10, flat(fade(c, 0.22f)));
	drop_path();
	circle(x + 60.5f, y + 61 + o, 30.5f);
	fill(lin(x + 40, y + 30 + o, x + 80, y + 92 + o, mix(c, 0xffffffff, 0.08f), mix(c, 0xff000000, 0.06f)));
	if (n && done) warn(x + 60.5f, y + 61 + o, 29, 6.4f, flat(0xff14204a));
	else check(x + 60.5f, y + 61 + o, 33, 7, flat(0xff0c1c40));
	text(L"系统状态", x + 117, y + 43.5f + o, MEDIUM, 18.8f, WHITE, LEFT);
	if (!done) say(t, 48, L"正在检查…");
	else if (n) say(t, 48, L"有 %d 项要看", n);
	else say(t, 48, L"运行正常");
	text(t, x + 116.5f, y + 90 + o, BOLD, 32.5f, c, LEFT);
	if (done) {
		say(t, 48, L"上次检查：%02d:%02d", m.hour, m.minute);
		text(t, x + 117, y + 124 + o, MEDIUM, 16.6f, 0xffa9b4da, LEFT);
	}
	circle(r - 66, y + 81 + o, 39);
	stroke(4.2f, lin(r - 70, y + 40 + o, r - 60, y + 124 + o, fade(c, 0.5f), fade(c, 0.85f)));
	if (n && done) warn(r - 66, y + 81 + o, 34, 6.6f, flat(fade(c, 0.9f)));
	else check(r - 66, y + 81 + o, 41, 6.6f, flat(fade(c, 0.88f)));
	if (is) {
		rrect(x, y, w, h, 18);
		fill(flat(is == 2 ? 0x14ffffff : 0x08ffffff));
	}
	end();
}
static void temperature(float x, float base, int tenth, const W *name) {
	W t[16];
	if (tenth == NONE)
		text(none, x, base, BOLD, 21, DIM, LEFT);
	else {
		say(t, 16, L"%d℃", (tenth + 5) / 10);
		text(t, x, base, BOLD, 24, WHITE, LEFT);
	}
	text(name, x, base + 27, MEDIUM, 17, 0xffb4bee2, LEFT);
}
static void temperature_card(float x, float y, float w, float h) {
	float o = (h - 116) / 2, k = w / 763;
	box(x, y, w, h);
	shade(x, y, w, h, 0xf20e1b45, 0xf2081232, 0xf0122054);
	icon(I_BARS, x + 33.5f, y + 27.5f + o * 0.7f, 28, lin(x + 20, y + 15, x + 40, y + 40, 0xff35a6ff, 0xff1f78ff));
	text(L"温度概览", x + 64, y + 35 + o * 0.7f, MEDIUM, 18.6f, WHITE, LEFT);
	icon(I_THERMO, x + 94 * k, y + 79.5f + o, 44, flat(PINK));
	temperature(x + 131 * k, y + 74 + o, m.cpu_temp, L"CPU");
	icon(I_CARD, x + 332 * k, y + 69 + o, 38, flat(0xff35df8b));
	temperature(x + 376 * k, y + 74 + o, m.gpu_temp, L"GPU");
	icon(I_BATTERY, x + 574.5f * k, y + 70 + o, 38, flat(0xff35df8b));
	temperature(x + 616 * k, y + 74 + o, m.battery ? m.kelvin10 == NONE ? NONE : m.kelvin10 - 2732 : NONE, L"电池");
	rect(x + 258 * k, y + 55 + o, 1.2f, 41);
	rect(x + 506 * k, y + 55 + o, 1.2f, 41);
	fill(flat(0xff2b3a6c));
	end();
}
static void settings_button(float x, float y, float w, float h) {
	int is;
	float c = x + w / 2, cy = y + h / 2;
	box(x - 12, y - 10, w + 24, h + 26);
	is = hot(A_NAV, SETTINGS, x, y, w, h);
	rrect(x + 4, y + 8, w - 8, h - 4, 16);
	glow(12, flat(0x50205cff));
	drop_path();
	rrect(x, y, w, h, 16);
	fill(lin3(x, y, x + w * 0.85f, y + h, is == 2 ? 0xff1d5fdc : 0xff2b7bff, 0.5f, is == 2 ? 0xff1650cc : is ? 0xff2a74ff : 0xff1c66fd, is == 2 ? 0xff1550cc : 0xff1b62ff));
	ring(x, y, w, h, 16, 1.3f, lin(x, y, x, y + h, 0xff5aa2ff, 0xff2f78f2));
	icon(I_GEAR, c - 62, cy, 31, flat(0xfff4f8ff));
	text(L"设置中心", c - 31, cy + 8, BOLD, 21.5f, 0xffffffff, LEFT);
	move(c + 80, cy - 8);
	line(c + 88, cy);
	line(c + 80, cy + 8);
	stroke(3, flat(0xffffffff));
	end();
}
static float home(void) {
	float y = 198, f, w = X1 - X0, h;
	if (!upright) {
		f = (UH - 198 - 33 - 54) / 434;
		f = f < 1 ? 1 : f > 1.5f ? 1.5f : f;
		h = 173 * f;
		clock_card(0, 216, y, 325, h);
		clock_card(1, 559, y, 325, h);
		memory_card(902, y, X1 - 902, h);
		y += h + 17;
		h = 145 * f;
		battery_card(216, y, 482, h);
		status_card(715, y, X1 - 715, h);
		y += h + 17;
		h = 116 * f;
		temperature_card(216, y, 763, h);
		settings_button(1000, y + h / 2 - 34 - 0 * f, X1 - 1000, 73);
		return y + h + 20;
	}
	f = (UH - 198 - 5 * 17 - 30) / 830;
	f = f < 1 ? 1 : f > 1.35f ? 1.35f : f;
	h = 183 * f;
	clock_card(0, X0, y, (w - 18) / 2, h);
	clock_card(1, X0 + (w + 18) / 2, y, (w - 18) / 2, h);
	y += h + 17;
	memory_card(X0, y, w, h = 173 * f);
	y += h + 17;
	battery_card(X0, y, w, h = 145 * f);
	y += h + 17;
	status_card(X0, y, w, h = 145 * f);
	y += h + 17;
	temperature_card(X0, y, w, h = 116 * f);
	y += h + 17;
	settings_button(X0, y, w, 68 * f);
	return y + 68 * f + 20;
}

/* ---- the other pages -------------------------------------------------------------------------------------------- */

/* Cards in columns: the next one goes where there is room first. */
static float column_y[2], column_w;
static int columns;
static void begin_columns(void) {
	columns = upright ? 1 : 2;
	column_w = (X1 - X0 - 18 * (float)(columns - 1)) / (float)columns;
	column_y[0] = column_y[1] = 200;
}
static float *place(float *x, float *y) {
	int c = columns == 2 && column_y[1] < column_y[0] - 0.5f;
	*x = X0 + (column_w + 18) * (float)c;
	*y = column_y[c];
	return column_y + c;
}
static float end_columns(void) { return hi(column_y[0], columns == 2 ? column_y[1] : 0) + 8; }

static void minutes(W *t, int n) {
	if (n >= 2 * 24 * 60) say(t, 48, L"%d 天 %d 小时", n / 1440, n / 60 % 24);
	else if (n >= 60) say(t, 48, L"%d 小时 %d 分", n / 60, n % 60);
	else say(t, 48, L"%d 分钟", n);
}
static float hardware(void) {
	float x, y, w, h, Y, *c;
	W t[80], u[40], v[40];
	int i, rows;
	begin_columns();
	w = column_w;

	c = place(&x, &y);
	rows = (m.cores + 1) / 2;
	h = 150 + 34 * (float)rows;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_CHIP, BLUE, L"处理器");
	if (m.use >= 0) say(t, 80, L"%d%%", (int)(m.use * 100 + 0.5f));
	else say(t, 80, L"—");
	live(t, x + w - 24, y + 39, 70, BOLD, 21, BLUE, RIGHT);
	Y = field(x + 24, y + 74, w - 48, L"型号", L"NVIDIA Tegra K1（Cortex-A15）");
	say(t, 80, L"%d 个", m.cores);
	Y = field(x + 24, Y, w - 48, L"核心", t);
	say(t, 80, L"%.2f GHz", (double)m.mhz / 1000);
	Y = field(x + 24, Y, w - 48, L"频率", m.mhz ? t : none);
	for (i = 0; i < m.cores; ++i) {
		float bx = x + 24 + (float)(i & 1) * (w - 48 + 20) / 2, by = Y - 10 + 34 * (float)(i / 2), bw = (w - 48 - 20) / 2;
		say(t, 80, L"%d", i + 1);
		text(t, bx, by + 14, REGULAR, 14.5f, DIM, LEFT);
		bar(bx + 16, by + 3, bw - 60, 11, m.core[i], 0xff1f7dff, 0xff34adff);
		say(t, 80, L"%d%%", (int)(m.core[i] * 100 + 0.5f));
		live(t, bx + bw, by + 14, 42, REGULAR, 14.5f, SOFT, RIGHT);
	}
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 220;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_CARD, 0xff62dc3a, L"显卡");
	if (m.gpu && m.gpu_use >= 0) {
		say(t, 80, L"%d%%", (int)(m.gpu_use * 100 + 0.5f));
		live(t, x + w - 24, y + 39, 70, BOLD, 21, 0xff62dc3a, RIGHT);
	}
	Y = field(x + 24, y + 74, w - 48, L"型号", L"NVIDIA GK20A（Kepler）");
	if (!m.gpu)
		paragraph(L"没有读到显卡驱动的回答。到“驱动管理”里看它的状态。", x + 24, Y + 2, w - 48, 25, REGULAR, 15.5f, SOFT);
	else {
		say(t, 80, L"%d MHz", (m.gpu_khz + 500) / 1000);
		Y = field(x + 24, Y, w - 48, L"频率", t);
		say(t, 80, L"%d 组", m.gpu_units);
		Y = field(x + 24, Y, w - 48, L"着色单元", t);
		Y = field(x + 24, Y, w - 48, L"3D 引擎", m.gpu_ready ? L"已经启动" : L"没有启动");
		say(t, 80, L"%d 次", m.gpu_restarts);
		Y = field(x + 24, Y, w - 48, L"出错后重启", t);
	}
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 220;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_BATTERY, GREEN, L"电池");
	if (m.battery) {
		int c10 = m.kelvin10 == NONE ? NONE : m.kelvin10 - 2732;
		say(t, 80, L"%d%%", m.percent);
		text(t, x + w - 24, y + 39, BOLD, 21, GREEN, RIGHT);
		say(t, 80, L"%.2f V", (double)m.mv / 1000);
		Y = field(x + 24, y + 74, w - 48, L"电压", t);
		if (m.mw == NONE) say(t, 80, none);
		else say(t, 80, m.mw > 0 ? L"充电 %.1f W" : L"放电 %.1f W", (double)(m.mw > 0 ? m.mw : -m.mw) / 1000);
		Y = field(x + 24, Y, w - 48, L"现在", t);
		if (c10 == NONE) say(t, 80, none);
		else say(t, 80, L"%.1f ℃", (double)c10 / 10);
		Y = field(x + 24, Y, w - 48, L"温度", t);
		say(t, 80, L"%.1f Wh（设计 %.1f Wh）", (double)m.full_mwh / 1000, (double)m.design_mwh / 1000);
		Y = field(x + 24, Y, w - 48, L"充满时的容量", m.full_mwh > 0 ? t : none);
		if (m.mw != NONE && m.mw < -200 && m.full_mwh > 0) minutes(t, (int)((float)m.full_mwh * (float)m.percent / 100 * 60 / (float)-m.mw));
		else say(t, 80, none);
		field(x + 24, Y, w - 48, L"照现在用还能用约", t);
	} else
		paragraph(L"没有读到电池。电量由触摸屏的驱动一起提供。", x + 24, y + 76, w - 48, 25, REGULAR, 15.5f, SOFT);
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 162;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_RAM, VIOLET, L"内存");
	Y = field(x + 24, y + 74, w - 48, L"总共", gigabytes(t, m.ram));
	say(t, 80, L"%s（%d%%）", gigabytes(u, m.ram_used), m.ram ? (int)((float)(u32)(m.ram_used >> 20) * 100 / (float)(u32)(m.ram >> 20) + 0.5f) : 0);
	Y = field(x + 24, Y, w - 48, L"正在使用", t);
	say(t, 80, L"%s / %s", gigabytes(u, m.commit), gigabytes(v, m.commit_max));
	field(x + 24, Y, w - 48, L"已提交 / 上限", t);
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 62 + 56 * (float)(m.disks ? m.disks : 1);
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_SD, AMBER, L"存储");
	for (i = 0; i < m.disks; ++i) {
		const Disk *d = m.disk + i;
		float by = y + 74 + 56 * (float)i;
		say(t, 80, L"%s %s", d->letter, d->name[0] ? d->name : d->fs);
		text_in(t, x + 24, by, w - 250, REGULAR, 15.5f, WHITE);
		say(t, 80, L"还剩 %s / %s", gigabytes(u, d->free), gigabytes(v, d->total));
		text(t, x + w - 24, by, REGULAR, 14.5f, SOFT, RIGHT);
		bar(x + 24, by + 12, w - 48, 10, d->total ? 1 - (float)(u32)(d->free >> 20) / (float)(u32)(d->total >> 20) : 0, 0xffff9f3d, AMBER);
	}
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 162;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_SCREEN, BLUE, L"屏幕");
	say(t, 80, L"%d × %d", m.wide, m.high);
	Y = field(x + 24, y + 74, w - 48, L"分辨率", t);
	say(t, 80, m.scale ? L"%s，%d%%" : L"%s", m.wide > m.high ? L"横屏" : L"竖屏", m.scale);
	Y = field(x + 24, Y, w - 48, L"方向和缩放", t);
	say(t, 80, L"%d Hz", m.hz);
	field(x + 24, Y, w - 48, L"刷新率", m.hz > 1 ? t : none);
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 133;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_WIFI, 0xff39c6ff, L"WiFi");
	Y = field(x + 24, y + 74, w - 48, L"状态", m.wifi == 2 ? L"已经连接" : m.wifi == 1 ? L"没有连接" : L"这次启动没有 WiFi");
	if (m.wifi == 2) say(t, 80, L"%d%% · %d Mbit/s", m.wifi_signal, m.wifi_mbit);
	field(x + 24, Y, w - 48, L"信号和速度", m.wifi == 2 ? t : none);
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 162;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_WINDOWS, 0xff4cc2ff, L"系统");
	Y = field(x + 24, y + 74, w - 48, L"Windows", m.os);
	say(t, 80, L"%s", m.firmware[0] ? m.firmware : none);
	Y = field(x + 24, Y, w - 48, L"固件", t);
	minutes(t, (int)m.up_minutes);
	field(x + 24, Y, w - 48, L"已经开机", t);
	end();
	*c += h + 18;
	return end_columns();
}

static const W *const plan_name[3] = {L"省电", L"平衡", L"高性能"};
static const W *const off_name[6] = {L"1 分", L"2 分", L"5 分", L"10 分", L"30 分", L"从不"};
const int off_choice[6] = {1, 2, 5, 10, 30, 0};
static float speed(void) {
	static const W *const fx_name[EFFECTS] = {L"窗口和菜单的动画", L"透明效果", L"窗口和鼠标的阴影", L"拖动时显示窗口内容"};
	static const W *const fx_why[EFFECTS] = {L"关掉以后打开、收起都是立刻的", L"开始菜单和任务栏的半透明", L"少画一圈柔光", L"关掉以后拖动时只有一个框"};
	float x, y, w, h, *c;
	W t[96], u[24];
	int i, now;
	begin_columns();
	w = column_w;

	c = place(&x, &y);
	h = 216;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_POWER, GREEN, L"电源方案");
	choice(A_PLAN, x + 24, y + 58, w - 48, 48, plan_name, 3, m.plan, m.plans);
	paragraph(L"它决定处理器核心多久休息、硬盘多久停转。处理器的频率现在由固件定死，所以三种方案的差别不大。",
		  x + 24, y + 136, w - 48, 25, REGULAR, 15, DIM);
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 216;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_GAUGE, BLUE, L"频率");
	say(t, 96, L"%.2f GHz · 固定", (double)m.mhz / 1000);
	field(x + 24, y + 76, w - 48, L"处理器", m.mhz ? t : none);
	say(t, 96, L"%d MHz · 固定", (m.gpu_khz + 500) / 1000);
	field(x + 24, y + 107, w - 48, L"显卡", m.gpu ? t : none);
	paragraph(L"频率在开机时由固件和驱动定好，还没有能在 Windows 里改它的驱动，所以这里只显示，不放假的开关。",
		  x + 24, y + 144, w - 48, 25, REGULAR, 15, DIM);
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 372;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_ROCKET, 0xffff8f6b, L"流畅度");
	for (i = 0; i < EFFECTS; ++i) {
		float by = y + 78 + 56 * (float)i;
		text(fx_name[i], x + 24, by, REGULAR, 16.5f, WHITE, LEFT);
		text(fx_why[i], x + 24, by + 22, REGULAR, 13.5f, DIM, LEFT);
		toggle(A_FX, i, x + w - 74, by - 9, m.fx[i]);
	}
	button(A_FX_FAST, 0, x + 24, y + h - 66, (w - 62) / 2, 46, L"流畅优先（全关）", 1);
	button(A_FX_ALL, 0, x + 38 + (w - 62) / 2, y + h - 66, (w - 62) / 2, 46, L"全部打开", 0);
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 62 + 46 * (float)(m.procs ? m.procs : 1) + 46;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_LIST, VIOLET, L"占内存最多的程序");
	for (i = 0; i < m.procs; ++i) {
		const Proc *p = m.proc + i;
		float by = y + 82 + 46 * (float)i;
		box(x + 20, by - 25, w - 40, 38);
		text_in(p->name, x + 24, by, w - 290, REGULAR, 16, WHITE);
		say(t, 96, L"%s", gigabytes(u, p->bytes));
		text(t, x + w - 178, by, REGULAR, 15, SOFT, RIGHT);
		say(t, 96, L"%d%%", (int)(p->use * 100 + 0.5f));
		text(t, x + w - 118, by, REGULAR, 15, DIM, RIGHT);
		if (p->system) text(L"系统", x + w - 62, by, REGULAR, 14.5f, FAINT, MIDDLE);
		else button(A_END, i, x + w - 100, by - 23, 76, 34, L"结束", 0);
		end();
	}
	say(t, 96, L"一共 %d 个程序在运行。右边是占用的内存和处理器。", m.running);
	text(t, x + 24, y + h - 22, REGULAR, 13.5f, DIM, LEFT);
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 150;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_SCREEN, AMBER, L"多久不碰就关屏幕");
	for (now = NONE, i = 0; i < 6; ++i)
		if (off_choice[i] == m.off_minutes) now = i;
	choice(A_OFF, x + 24, y + 58, w - 48, 48, off_name, 6, now, 63);
	if (now == NONE && m.off_minutes != NONE) {
		say(t, 96, L"现在是 %d 分钟。", m.off_minutes);
		text(t, x + 24, y + 131, REGULAR, 13.5f, DIM, LEFT);
	} else
		text(L"用电池和接电源时都按这个时间。", x + 24, y + 131, REGULAR, 13.5f, DIM, LEFT);
	end();
	*c += h + 18;
	return end_columns();
}

const W *const driver_name[DRIVERS] = {L"触摸屏、按键和电量", L"存储卡", L"WiFi 控制器", L"WiFi 网卡", L"WiFi 芯片的第二通道", L"显卡", L"扬声器", L"内部存储（eMMC）"};
static const int driver_icon[DRIVERS] = {I_TOUCH, I_SD, I_WIFI, I_WIFI, I_CHIP, I_CARD, I_SOUND, I_FLASH};
static const W *driver_state(int i, u32 *c) {
	switch (m.driver[i].state) {
	case S_OK: *c = GREEN; return L"正常";
	case S_BAD: *c = RED; return L"有问题";
	case S_OFF: *c = AMBER; return L"已停用";
	}
	*c = DIM;
	return L"没有";
}
int may_restart(int i) { return (i == D_WLAN || i == D_SOUND) && m.driver[i].state != S_NONE; }
static float drivers(void) {
	float y = 200, w = X1 - X0, h, bw = upright ? (w - 28) / 3 : 170;
	int i, there = 0, good = 0;
	W t[160];
	for (i = 0; i < DRIVERS; ++i) {
		there += m.driver[i].state != S_NONE;
		good += m.driver[i].state == S_OK;
	}
	box(X0, y, w, upright ? 98 : 48);
	say(t, 160, L"找到 %d 个自己的驱动，%d 个正常", there, good);
	text(t, X0 + 4, y + 30, BOLD, 18.5f, there == good ? WHITE : AMBER, LEFT);
	{
		float bx = upright ? X0 : X1 - 3 * bw - 28, by = upright ? y + 50 : y;
		button(A_RESCAN, 0, bx, by, bw, 46, L"重新查找设备", 0);
		button(A_LINK, 5, bx + bw + 14, by, bw, 46, L"设备管理器", 0);
		button(A_REPORT, 0, bx + 2 * bw + 28, by, bw, 46, L"导出报告", 1);
	}
	end();
	y += upright ? 114 : 64;
	h = 76;
	for (i = 0; i < DRIVERS; ++i) {
		const Driver *d = m.driver + i;
		u32 c;
		const W *s = driver_state(i, &c);
		int is;
		box(X0, y, w, h);
		is = hot(A_DRIVER, i, X0, y, w - (may_restart(i) ? 116 : 0), h);
		card(X0, y, w, h);
		if (is) {
			rrect(X0, y, w, h, 18);
			fill(flat(is == 2 ? 0x12ffffff : 0x08ffffff));
		}
		rrect(X0 + 18, y + 16, 44, 44, 12);
		fill(flat(fade(d->state == S_NONE ? DIM : BLUE, 0.16f)));
		icon(driver_icon[i], X0 + 40, y + 38, 25, flat(d->state == S_NONE ? FAINT : 0xff5fb4ff));
		text(driver_name[i], X0 + 78, y + 34, BOLD, 17, d->state == S_NONE ? SOFT : WHITE, LEFT);
		if (d->state == S_NONE)
			say(t, 160, i == D_EMMC ? L"还没有安装" : i == D_WIFI || i == D_WLAN || i == D_SDIO ? L"这次启动没有这个设备" : L"没有找到这个设备");
		else if (d->state == S_BAD)
			d->problem ? say(t, 160, L"Windows 报告代码 %d · 版本 %s", (int)d->problem, d->version[0] ? d->version : none)
				   : say(t, 160, L"没有启动 · 版本 %s", d->version[0] ? d->version : none);
		else
			say(t, 160, L"版本 %s%s%s", d->version[0] ? d->version : none, d->date[0] ? L" · " : L"", d->date);
		text_in(t, X0 + 78, y + 57, w - 330, REGULAR, 14.5f, DIM);
		pill(X1 - (may_restart(i) ? 128 : 22), y + 38, s, c);
		if (may_restart(i)) button(A_RESTART, i, X1 - 112, y + 18, 90, 40, L"重启", 0);
		end();
		y += h + 10;
	}
	return y + 10;
}

const W *const link_name[8] = {L"网络和 WiFi", L"显示", L"声音", L"电源和睡眠", L"应用和功能", L"设备管理器", L"任务管理器", L"磁盘管理"};
static float settings(void) {
	static const W *const every[3] = {L"1 秒", L"2 秒", L"5 秒"};
	static const W *const turn[4] = {L"竖屏", L"横屏", L"竖屏倒过来", L"横屏倒过来"};
	float x, y, w, h, *c;
	W t[64];
	int i;
	begin_columns();
	w = column_w;

	c = place(&x, &y);
	h = 246;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_NUT, BLUE, L"这个软件");
	text(L"多久更新一次数字", x + 24, y + 86, REGULAR, 16.5f, WHITE, LEFT);
	choice(A_EVERY, x + w - 24 - 210, y + 58, 210, 44, every, 3, m.every == 1 ? 0 : m.every == 2 ? 1 : 2, 7);
	text(L"登录 Windows 后自动打开", x + 24, y + 145, REGULAR, 16.5f, WHITE, LEFT);
	toggle(A_AUTOSTART, 0, x + w - 74, y + 126, m.autostart);
	text(L"打开时铺满屏幕", x + 24, y + 202, REGULAR, 16.5f, WHITE, LEFT);
	toggle(A_START_FULL, 0, x + w - 74, y + 183, m.start_full);
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 246;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_SCREEN, AMBER, L"屏幕方向和文字");
	for (i = 0; i < 4; ++i)
		button(A_TURN, i, x + 24 + (float)(i & 1) * (w - 34) / 2, y + 58 + 56 * (float)(i / 2), (w - 62) / 2, 46, turn[i], m.turned == i);
	if (m.scale) say(t, 64, L"文字和图标 %d%%", m.scale);
	else say(t, 64, L"文字和图标的大小");
	text(t, x + 24, y + 206, REGULAR, 16.5f, WHITE, LEFT);
	button(A_SMALLER, 0, x + w - 24 - 184, y + 178, 86, 44, L"小一点", 0);
	button(A_LARGER, 0, x + w - 24 - 86, y + 178, 86, 44, L"大一点", 0);
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = m.sizes > 1 ? 122 + 56 * (float)((m.sizes + 2) / 3) : 170;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_SCREEN, BLUE, L"分辨率");
	for (i = 0; i < m.sizes && m.sizes > 1; ++i) {
		int small = m.size[i].small, large = m.size[i].large, wide = m.wide > m.high;
		say(t, 64, L"%d × %d", wide ? large : small, wide ? small : large);
		button(A_SIZE, i, x + 24 + (float)(i % 3) * (w - 38) / 3, y + 58 + 56 * (float)(i / 3), (w - 68) / 3, 46, t, (wide ? m.wide : m.high) == large && (wide ? m.high : m.wide) == small);
	}
	if (m.sizes > 1)
		paragraph(L"小的没那么清楚，但要画的点少。黑屏了就等 15 秒，会自动换回来。", x + 24, y + h - 40, w - 48, 24, REGULAR, 14.5f, DIM);
	else
		paragraph(L"现在的屏幕驱动只有一种大小，所以没有别的可选。我们自己的屏幕驱动（mochadisp）工作时，这里会列出它的每一档，包括 Windows 设置里不显示的。", x + 24, y + 78, w - 48, 26, REGULAR, 15.5f, SOFT);
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 296;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_WINDOWS, 0xff4cc2ff, L"打开 Windows 的设置");
	for (i = 0; i < 8; ++i)
		button(A_LINK, i, x + 24 + (float)(i & 1) * (w - 34) / 2, y + 58 + 56 * (float)(i / 2), (w - 62) / 2, 46, link_name[i], 0);
	end();
	*c += h + 18;

	c = place(&x, &y);
	h = 296;
	box(x, y, w, h);
	card(x, y, w, h);
	head(x, y, I_REPORT, GREEN, L"设备报告");
	paragraph(L"把驱动状态、版本、电量、频率和检查结果写成一个文本文件，放在桌面上。有问题时发给帮你修的人就行。\n里面没有 WiFi 名称、密码、账户名和序列号。",
		  x + 24, y + 80, w - 48, 27, REGULAR, 16, SOFT);
	button(A_REPORT, 0, x + 24, y + h - 68, w - 48, 48, L"导出到桌面", 1);
	end();
	*c += h + 18;
	return end_columns();
}

const W version_text[] = L"1.1";
static float about(void) {
	static const W *const source[7][2] = {
		{L"处理器、内存、硬盘、程序", L"Windows 自己的统计"}, {L"显卡频率和 3D 引擎", L"平板的显卡驱动"}, {L"显卡使用率", L"Windows 的显卡统计"},
		{L"电量、电压、充放电、温度", L"触摸驱动读的电量芯片"}, {L"处理器和显卡温度", L"暂无：还没有驱动读传感器"},
		{L"改处理器和显卡频率", L"暂无：频率由固件定死"}, {L"驱动状态和版本", L"设备管理器用的同一套接口"},
	};
	float y = 200, w = X1 - X0, h;
	W t[64];
	int i;
	h = 178;
	box(X0, y, w, h);
	card(X0, y, w, h);
	logo(X0 + 22, y + 34, upright ? 150 : 176);
	text(title_of[HOME], X0 + (upright ? 190 : 224), y + 62, BOLD, upright ? 23 : 27, WHITE, LEFT);
	say(t, 64, L"版本 %s · 为小米平板 1（Mocha）做的", version_text);
	text(t, X0 + (upright ? 190 : 224), y + 94, REGULAR, 16, SOFT, LEFT);
	paragraph(L"所有数字都来自 Windows 和这台平板自己的驱动。读不到的写“暂无”，不编。", X0 + (upright ? 190 : 224), y + 126, w - (upright ? 214 : 250), 26, REGULAR, 15.5f, DIM);
	end();
	y += h + 18;
	h = 60 + 31 * 7 + 10;
	box(X0, y, w, h);
	card(X0, y, w, h);
	head(X0, y, I_SEARCH, BLUE, L"数字从哪里来");
	for (i = 0; i < 7; ++i) {
		text(source[i][0], X0 + 24, y + 78 + 31 * (float)i, REGULAR, 15.5f, SOFT, LEFT);
		text(source[i][1], X1 - 24, y + 78 + 31 * (float)i, REGULAR, 15.5f, i == 4 || i == 5 ? AMBER : WHITE, RIGHT);
	}
	end();
	y += h + 18;
	return y + 8;
}

/* ---- questions, answers, short messages ------------------------------------------------------------------------- */

enum { D_CLOSED, D_ASK, D_CHECKS, D_DRIVER };
static int dialog, ask_what, ask_arg, toast_left;
static W ask_title[64], ask_body[400], ask_yes[24], toast[96];

static void copy(W *d, const W *s, int max) { while (--max && *s) *d++ = *s++; *d = 0; }
static float lines(const W *s, float room, float size) {        /* height of a paragraph */
	int keep = painting, off = hidden;
	float y;
	painting = 1;
	hidden = 1;
	y = paragraph(s, 0, 0, room, 1, REGULAR, size, 0) + 1;
	painting = keep;
	hidden = off;
	return y;
}
static void explain(int i) {                                    /* the driver's own dialog */
	const Driver *d = m.driver + i;
	static const W *const role[DRIVERS] = {
		L"读触摸屏、音量键、电源键、三个触摸键和它们的灯，还有电量。停掉它就没有触摸了，所以这里不能重启它。",
		L"Windows 就装在这张卡上，所以这里不能停它。",
		L"接着 WiFi 芯片的那条线。用电脑临时启动的固件才有它。",
		L"真正上网的部分：找网络、连接、收发。",
		L"WiFi 芯片的另一半，要在才能给芯片装固件。",
		L"让显卡按时钟跑起来并画图。启动后 Windows 不允许停它。",
		L"内置扬声器。现在只有左边响，还有杂音，以后再修。",
		L"平板自己的存储。第一版只读，还没有装到平板上。",
	};
	W *p = ask_body;
	copy(ask_title, driver_name[i], 64);
	p += say(p, 400, L"%s\n", role[i]);
	if (d->state != S_NONE) {
		u32 c;
		p += say(p, 200, L"状态：%s", driver_state(i, &c));
		if (d->state == S_BAD) p += say(p, 60, L"（代码 %d）", (int)d->problem);
		p += say(p, 200, L"\n版本：%s  %s\n设备：%s", d->version[0] ? d->version : none, d->date, d->id);
	} else
		say(p, 200, L"状态：没有");
}
static void overlay(void) {
	float w = lo(UW - 120, 560), h, x = (UW - w) / 2, y;
	int i;
	if (dialog == D_CLOSED)
		return;
	layer = 1;
	view0 = 0;
	box(0, 0, UW, UH);
	hot(A_OVERLAY, 0, 0, 0, UW, UH);
	rect(0, 0, UW, UH);
	fill(flat(0xa8010512));
	h = dialog == D_CHECKS ? 160 + 46 * (float)m.checks : 160 + 27 * lines(ask_body, w - 64, 16.5f);
	y = (UH - h) / 2;
	rrect(x, y + 6, w, h, 22);
	glow(26, flat(0xa0000410));
	drop_path();
	rrect(x, y, w, h, 22);
	fill(lin(x, y, x + w * 0.5f, y + h, 0xff172858, 0xff0e1b44));
	ring(x, y, w, h, 22, 1.2f, flat(0xff35488a));
	text(dialog == D_CHECKS ? L"检查结果" : ask_title, x + 32, y + 50, BOLD, 22, WHITE, LEFT);
	if (dialog == D_CHECKS) {
		W t[48];
		for (i = 0; i < m.checks; ++i) {
			const Check *k = m.check + i;
			float cy = y + 92 + 46 * (float)i;
			u32 c = k->ok > 0 ? GREEN : k->ok ? DIM : AMBER;
			circle(x + 46, cy, 13);
			fill(flat(fade(c, 0.18f)));
			if (k->ok > 0) check(x + 46, cy, 15, 2.8f, flat(c));
			else if (k->ok) { move(x + 41, cy); line(x + 51, cy); stroke(2.6f, flat(c)); }
			else warn(x + 46, cy, 13, 2.8f, flat(c));
			text(k->what, x + 72, cy + 6, REGULAR, 16.5f, WHITE, LEFT);
			text_in(k->result, x + 190, cy + 6, w - 214, REGULAR, 15.5f, k->ok ? SOFT : AMBER);
		}
		if (m.hour >= 0) {
			say(t, 48, L"上次检查 %02d:%02d", m.hour, m.minute);
			text(t, x + 32, y + h - 38, REGULAR, 14.5f, DIM, LEFT);
		}
		button(A_CHECK_AGAIN, 0, x + w - 268, y + h - 66, 118, 46, L"再查一次", 0);
		button(A_DISMISS, 0, x + w - 138, y + h - 66, 106, 46, L"好", 1);
	} else {
		paragraph(ask_body, x + 32, y + 88, w - 64, 27, REGULAR, 16.5f, SOFT);
		if (ask_what) {
			button(ask_what == A_TURN_KEEP ? A_TURN_BACK : A_DISMISS, 0, x + w - 274, y + h - 66, 112, 46, L"不要", 0);
			button(ask_what, ask_arg, x + w - 150, y + h - 66, 118, 46, ask_yes, 1);
		} else
			button(A_DISMISS, 0, x + w - 138, y + h - 66, 106, 46, L"好", 1);
	}
	end();
}
static void message(void) {
	float w;
	if (!toast_left)
		return;
	w = width(toast, REGULAR, 16.5f) + 56;
	view0 = 0;
	box((UW + 187 - w) / 2 - 20, UH - 92, w + 40, 80);
	rrect((UW + 187 - w) / 2, UH - 72, w, 46, 23);
	glow(12, flat(0x90000410));
	drop_path();
	rrect((UW + 187 - w) / 2, UH - 72, w, 46, 23);
	fill(flat(0xff1b2f6c));
	ring((UW + 187 - w) / 2, UH - 72, w, 46, 23, 1, flat(0xff3f5db0));
	text(toast, (UW + 187) / 2, UH - 43, REGULAR, 16.5f, WHITE, MIDDLE);
	end();
}
void ui_toast(const W *s) {
	copy(toast, s, 96);
	toast_left = 4;
	ui_update(0);
}
void ui_ask(const W *title, const W *body, const W *yes, int what, int arg) {
	copy(ask_title, title, 64);
	copy(ask_body, body, 400);
	copy(ask_yes, yes, 24);
	ask_what = what;
	ask_arg = arg;
	dialog = D_ASK;
	ui_update(0);
}
void ui_tick(void) {
	if (toast_left && !--toast_left)
		ui_update(0);
}

/* ---- one pass over everything ------------------------------------------------------------------------------------ */

static float (*const body[PAGES])(void) = {home, hardware, speed, drivers, settings, about};
static float view(void) { return UH - TOP; }                    /* height of the room for the page */

static void pass(void) {
	int top = cy0, y0;
	float h;
	boxes = spots = layer = 0;
	ox = oy = 0;
	view0 = 0;
	frame();
	view0 = y0 = pixel(TOP, 0);
	oy = -scroll * sc;
	if (painting && cy0 < y0) cy0 = y0;
	if (!painting || cy0 < cy1) {
		h = body[page]();
		deepest = hi(0, h - UH);
	}
	oy = 0;
	cy0 = top;
	if (deepest > 0) {                                      /* where in the page */
		float l = view() - 16, k = l * view() / (view() + deepest), at = (l - k) * scroll / deepest;
		box(UW - 11, TOP + 4, 7, view() - 8);
		rrect(UW - 9.5f, TOP + 8 + at, 4, k, 2);
		fill(flat(0x708ea4e8));
		end();
	}
	overlay();
	message();
	hidden = 0;
}
static float shown;                                             /* the scroll position on the screen */
void ui_update(int all) {
	int i, n;
	if (!canvas.px || !scene.px)
		return;
	dirts = 0;
	if (all)
		known = 0;
	n = known;
	painting = 0;
	moved = scroll != shown;
	shown = scroll;
	pass();
	if (moved)
		soil(pixel(187, 0), pixel(TOP, 0), canvas.w, canvas.h);
	moved = 0;
	for (i = boxes; i < n; ++i)                             /* what is gone leaves a hole */
		soil(seen[i].x0, seen[i].y0, seen[i].x1, seen[i].y1);
	known = boxes;
	if (all) {
		dirts = 0;
		soil(0, 0, canvas.w, canvas.h);
	}
	painting = 1;
	for (i = 0; i < dirts; ++i) {
		int y, j, x0, y0, x1, y1;
		for (j = 0; j < i; ++j)                         /* inside one that is done already? */
			if (dirty[j].x0 <= dirty[i].x0 && dirty[j].y0 <= dirty[i].y0 && dirty[j].x1 >= dirty[i].x1 && dirty[j].y1 >= dirty[i].y1)
				break;
		if (j < i || !clip_to(dirty[i].x0, dirty[i].y0, dirty[i].x1, dirty[i].y1))
			continue;
		x0 = cx0; y0 = cy0; x1 = cx1; y1 = cy1;
		for (y = y0; y < y1; ++y)
			__builtin_memcpy(canvas.px + y * canvas.w + x0, scene.px + y * scene.w + x0, (unsigned)(x1 - x0) * 4);
		pass();
		present(x0, y0, x1, y1);
	}
}
void ui_size(int w, int h) {
	Image keep = canvas;
	upright = (float)w < (float)h * 1.05f;
	UW = upright ? 900 : 1280;
	sc = (float)w / UW;
	UH = (float)h / sc;
	X0 = 216;
	X1 = UW - 20;
	drop(scene.px);
	drop(sprite.px);
	sprite = shrink(girl(), (int)((float)girl()->w / 3 * sc + 0.5f), (int)((float)girl()->h / 3 * sc + 0.5f));
	scene.w = w;
	scene.h = h;
	scene.px = grab(4ull * (u64)w * (u64)h);
	if (!scene.px)
		return;
	canvas = scene;
	ox = oy = 0;
	painting = 1;
	hidden = 0;
	clip_to(0, 0, w, h);
	paint_scene();
	canvas = keep;
	known = 0;
	scroll = 0;
}

/* ---- finger, mouse, keys ----------------------------------------------------------------------------------------- */

static int find(int x, int y) {
	int i;
	for (i = spots - 1; i >= 0; --i)
		if (x >= spot[i].x0 && x < spot[i].x1 && y >= spot[i].y0 && y < spot[i].y1 && spot[i].layer >= (dialog != D_CLOSED))
			return i;
	return -1;
}
int ui_place(int x, int y) {
	int i = find(x, y);
	if (dialog != D_CLOSED)
		return 0;
	if (i >= 0)
		return spot[i].what == A_MAX ? 2 : 0;
	return (float)y < 42 * sc;
}
static void go(int to) {
	if (to < 0 || to >= PAGES)
		return;
	if (to != page) {
		page = to;
		scroll = 0;
		known = 0;
		act(A_NAV, to);                                 /* the platform reads what this page needs */
		ui_update(1);
	}
}
static void tap(int what, int arg) {
	switch (what) {
	case A_NAV: go(arg); return;
	case A_CHECKS: dialog = D_CHECKS; ui_update(0); return;
	case A_DRIVER:
		explain(arg);
		ask_what = 0;
		dialog = D_DRIVER;
		ui_update(0);
		return;
	case A_OVERLAY:                                         /* beside the window: closes what only tells something, not a question */
		if (dialog == D_ASK)
			return;
		/* fall through */
	case A_DISMISS: dialog = D_CLOSED; ui_update(0); return;
	}
	if (dialog == D_ASK)
		dialog = D_CLOSED;
	act(what, arg);
	ui_update(0);
}
static void slide(float by) {
	float s = scroll + by;
	s = s < 0 ? 0 : s > deepest ? deepest : s;
	if (s != scroll) {
		scroll = s;
		ui_update(0);
	}
}
void ui_pointer(int what, int x, int y) {
	static int down_y = -1, last_y, dragging;               /* down_y < 0: nothing is held down */
	int i = what == P_LEAVE ? -1 : find(x, y), w = i < 0 ? 0 : spot[i].what, a = i < 0 ? 0 : spot[i].arg;
	if (what == P_DOWN) {
		down_y = last_y = y;
		dragging = 0;
		held_what = w;
		held_arg = a;
		held_x = i < 0 ? 0 : spot[i].x0;
		over_what = 0;
	} else if (what == P_MOVE && down_y >= 0) {
		int far = (int)(9 * sc);
		if (!dragging && dialog == D_CLOSED && down_y > pixel(TOP, 0) && deepest > 0 && (y - down_y > far || down_y - y > far)) {
			dragging = 1;
			held_what = 0;                          /* it became a drag: no button any more */
			last_y = y;
		}
		if (dragging) {
			slide((float)(last_y - y) / sc);
			last_y = y;
			return;
		}
	} else if (what == P_MOVE) {
		over_what = w;
		over_arg = a;
		over_x = i < 0 ? 0 : spot[i].x0;
	} else if (what == P_UP) {
		int hw = held_what, ha = held_arg;
		down_y = -1;
		held_what = 0;
		over_what = 0;
		if (!dragging && hw && hw == w && ha == a) {
			tap(hw, ha);
			ui_update(0);
			return;
		}
		dragging = 0;
	} else {
		over_what = 0;
		if (held_what) held_what = 0;
		down_y = -1;
	}
	ui_update(0);
}
void ui_wheel(int d) { if (dialog == D_CLOSED) slide((float)-d / sc); }
void ui_key(int k) {
	if (k == K_BACK) {
		if (dialog != D_CLOSED) {
			if (ask_what == A_TURN_KEEP) tap(A_TURN_BACK, 0);
			dialog = D_CLOSED;
			ui_update(0);
		} else
			go(HOME);
	} else if (k == K_UP || k == K_DOWN)
		go(page + (k == K_DOWN ? 1 : -1));
	else if (k >= 1 && k <= PAGES)
		go(k - 1);
}

#include "draw.h"

Image canvas;
float sc = 1, ox, oy;
int painting = 1, hidden;
u32 sum;
int cx0, cy0, cx1, cy1;

void add(const void *data, int bytes) {
	const u8 *p = data;
	for (; bytes >= 4; bytes -= 4, p += 4) {
		u32 v = p[0] | p[1] << 8 | p[2] << 16 | (u32)p[3] << 24;
		sum = ((sum << 5 | sum >> 27) ^ v) * 0x9e3779b1u;
	}
	while (bytes-- > 0)
		sum = ((sum << 5 | sum >> 27) ^ *p++) * 0x9e3779b1u;
}
int clip_to(int x0, int y0, int x1, int y1) {
	cx0 = x0 < 0 ? 0 : x0;
	cy0 = y0 < 0 ? 0 : y0;
	cx1 = x1 > canvas.w ? canvas.w : x1;
	cy1 = y1 > canvas.h ? canvas.h : y1;
	return cx0 < cx1 && cy0 < cy1;
}
int touches(float x, float y, float w, float h) {
	return ox + (x + w) * sc > (float)cx0 && ox + x * sc < (float)cx1 && oy + (y + h) * sc > (float)cy0 && oy + y * sc < (float)cy1;
}

/* Sine by its series after folding into -90..90 degrees; good to six digits. */
float fsin(float d) {
	float x, q;
	d -= 360.0f * (float)ifloor((d + 180.0f) / 360.0f);
	if (d > 90) d = 180 - d;
	if (d < -90) d = -180 - d;
	x = d * 0.01745329252f;
	q = x * x;
	return x * (1 - q / 6 * (1 - q / 20 * (1 - q / 42 * (1 - q / 72))));
}
float fcos(float d) { return fsin(d + 90); }

/* ---- colours -------------------------------------------------------------------------------------------------- */

Paint flat(u32 c) { Paint p = {0}; p.c[0] = c; p.n = 1; return p; }
Paint lin(float x0, float y0, float x1, float y1, u32 a, u32 b) {
	Paint p = {1, 2, x0, y0, x1, y1, {0, 1}, {a, b}};
	return p;
}
Paint lin3(float x0, float y0, float x1, float y1, u32 a, float at, u32 m, u32 b) {
	Paint p = {1, 3, x0, y0, x1, y1, {0, at, 1}, {a, m, b}};
	return p;
}
Paint rad(float x, float y, float rx, float ry, u32 a, u32 b) {
	Paint p = {2, 2, x, y, rx, ry, {0, 1}, {a, b}};
	return p;
}
Paint rad3(float x, float y, float rx, float ry, u32 a, float at, u32 m, u32 b) {
	Paint p = {2, 3, x, y, rx, ry, {0, at, 1}, {a, m, b}};
	return p;
}
u32 mix(u32 a, u32 b, float t) {
	u32 r = 0;
	int i;
	for (i = 0; i < 32; i += 8) {
		float x = (float)(a >> i & 255), y = (float)(b >> i & 255);
		r |= (u32)(x + (y - x) * t + 0.5f) << i;
	}
	return r;
}
u32 fade(u32 c, float alpha) { return (c & 0xffffff) | (u32)((float)(c >> 24) * alpha + 0.5f) << 24; }

/* A paint made ready for a pass: 257 steps. A step is the colour multiplied by its alpha, in 8.8, and what stays of the pixel below
 * (0..256); lanes blue, green, red and one that always comes out as 255. All four are done at once: the tablet's processor has to do
 * this for millions of pixels. */
typedef u16 V4 __attribute__((vector_size(8)));
typedef u32 U4 __attribute__((vector_size(16)));
typedef u8 B4 __attribute__((vector_size(4)));
typedef struct { V4 s, stay; } Step;
static struct { int kind, solid, clear; Step c[259]; float ax, ay, b, rx, ry; } now;    /* step t is c[t + 1]; a spare one at both ends */
static u16 root[4100];                                          /* square root of 16 k, for circles */

static void prepare(const Paint *p) {
	int i, k = 0, j, n = p->n > 1 ? 257 : 1;
	now.kind = p->kind;
	now.solid = 1;
	for (i = 0; i < n; ++i) {
		float t = (float)i / 256.0f, f, a, b, v;
		Step *q = now.c + 1 + i;
		u32 stay;
		while (k < p->n - 2 && t > p->at[k + 1])
			++k;
		f = p->n < 2 ? 0 : (t - p->at[k]) / (p->at[k + 1] - p->at[k]);
		f = f < 0 ? 0 : f > 1 ? 1 : f;
		a = (float)(p->c[k] >> 24);
		b = p->n < 2 ? a : (float)(p->c[k + 1] >> 24);
		stay = (65536 - (u32)((a + (b - a) * f) * (65536.0f / 255.0f) + 0.5f)) >> 8;
		if (stay) now.solid = 0;
		for (j = 0; j < 3; ++j) {
			u32 e = p->n < 2 ? 0 : p->c[k + 1] >> 8 * j & 255;
			v = (float)(p->c[k] >> 8 * j & 255) * a;
			q->s[j] = (u16)((v + ((float)e * b - v) * f) * (256.0f / 255.0f) + 0.5f);
			q->stay[j] = (u16)stay;
		}
		q->s[3] = 0xff00;
		q->stay[3] = 0;
	}
	now.c[0] = now.c[1];
	now.c[n + 1] = now.c[n];
	now.clear = now.c[n].stay[0] == 256;
	if (p->kind == 1) {                                     /* t = ax x + ay y + b, pixels */
		float dx = (p->x1 - p->x0) * sc, dy = (p->y1 - p->y0) * sc, l = dx * dx + dy * dy;
		l = l > 0 ? 256.0f / l : 0;
		now.ax = dx * l;
		now.ay = dy * l;
		now.b = -((ox + p->x0 * sc) * now.ax + (oy + p->y0 * sc) * now.ay);
	} else if (p->kind == 2) {
		now.ax = ox + p->x0 * sc;
		now.ay = oy + p->y0 * sc;
		now.rx = 256.0f / (p->x1 * sc);
		now.ry = 256.0f / (p->y1 * sc);
		if (!root[4096])
			for (i = 0; i < 4100; ++i) root[i] = (u16)lo(256, fsqrt((float)i * 16 + 8) + 0.5f);
	}
}
/* Spread the lost fractions, or dark gradients show steps. */
#define D(v) {4 * v + 2, 4 * v + 2, 4 * v + 2, 0}
#define DD(a, b, c, d, e, f, g, h) {D(a), D(b), D(c), D(d), D(e), D(f), D(g), D(h)}
static const V4 dither[8][8] = {
	DD(0, 32, 8, 40, 2, 34, 10, 42), DD(48, 16, 56, 24, 50, 18, 58, 26), DD(12, 44, 4, 36, 14, 46, 6, 38), DD(60, 28, 52, 20, 62, 30, 54, 22),
	DD(3, 35, 11, 43, 1, 33, 9, 41), DD(51, 19, 59, 27, 49, 17, 57, 25), DD(15, 47, 7, 39, 13, 45, 5, 37), DD(63, 31, 55, 23, 61, 29, 53, 21),
};
static const V4 half[8] = {D(31.5), D(31.5), D(31.5), D(31.5), D(31.5), D(31.5), D(31.5), D(31.5)};
static inline u32 lay(u32 d, const Step *s, V4 spread) {        /* never more than 255 * 256 + 254: no lane runs over */
	V4 v = (s->s + __builtin_convertvector((B4)d, V4) * s->stay + spread) >> 8;
	return (u32)__builtin_convertvector(v, B4);
}
static inline u32 lay_part(u32 d, const Step *s, u32 c, V4 spread) {    /* c: 1..255 of 256 */
	V4 part = __builtin_convertvector((__builtin_convertvector(s->s, U4) * c) >> 8, V4);
	V4 stay = 256 - (((256 - s->stay) * (u16)c + 255) >> 8);
	V4 v = (part + __builtin_convertvector((B4)d, V4) * stay + spread) >> 8;
	return (u32)__builtin_convertvector(v, B4);
}
#define PUT(step) do { \
	u32 c_ = cover[i]; \
	if (c_ == 255) d[i] = lay(d[i], step, spread[(x + i) & 7]); \
	else if (c_) d[i] = lay_part(d[i], step, c_ + (c_ >> 7), spread[(x + i) & 7]); \
} while (0)
/* Pixels from..to of a row in one and the same step. cover: 0..255 per pixel, or none for "all of it". */
static void steady(u32 *d, int x, int from, int to, const u8 *cover, const Step *step, const V4 *spread) {
	const Step s = *step;
	int i;
	if (now.solid && !now.kind) {
		u32 all = (u32)__builtin_convertvector(s.s >> 8, B4);
		if (!cover)
			for (i = from; i < to; ++i) d[i] = all;
		else
			for (i = from; i < to; ++i) {
				u32 c = cover[i];
				if (c == 255) d[i] = all;
				else if (c) d[i] = lay_part(d[i], &s, c + (c >> 7), spread[0]);
			}
	} else if (!cover)
		for (i = from; i < to; ++i) d[i] = lay(d[i], &s, spread[(x + i) & 7]);
	else
		for (i = from; i < to; ++i) PUT(&s);
}
static int inside(float v, int n) { return v <= 0 ? 0 : v >= (float)n ? n : iceil(v); }
static void row(int y, int x, int n, const u8 *cover) {
	u32 *d = canvas.px + y * canvas.w + x;
	const V4 *spread = now.kind ? dither[y & 7] : half;
	int i, i0, i1;
	if (now.kind == 0) {
		steady(d, x, 0, n, cover, now.c + 1, spread);
	} else if (now.kind == 1) {                             /* before the first colour, between, after the last */
		float t = now.ax * ((float)x + 0.5f) + now.ay * ((float)y + 0.5f) + now.b + 0.5f, end = t + now.ax * (float)n;
		int q, step;
		if (fabs1(end - t) < 0.02f) {
			t = t < 0 ? 0 : t > 256 ? 256 : t;
			steady(d, x, 0, n, cover, now.c + 1 + (int)t, spread);
			return;
		}
		i0 = inside(((now.ax > 0 ? 0 : 256) - t) / now.ax, n);
		i1 = inside(((now.ax > 0 ? 256 : 0) - t) / now.ax, n);
		if (i1 < i0) i1 = i0;
		if (i0) steady(d, x, 0, i0, cover, now.c + (now.ax > 0 ? 1 : 257), spread);
		if (i1 < n) steady(d, x, i1, n, cover, now.c + (now.ax > 0 ? 257 : 1), spread);
		q = i0 < i1 ? (int)((t + now.ax * (float)i0 + 1) * 65536) : 0;
		step = i0 < i1 ? (int)(now.ax * 65536) : 0;
		if (cover)
			for (i = i0; i < i1; ++i, q += step) PUT(now.c + (q >> 16));
		else if (now.solid)
			for (i = i0; i < i1; ++i, q += step) d[i] = (u32)__builtin_convertvector((now.c[q >> 16].s + spread[(x + i) & 7]) >> 8, B4);
		else
			for (i = i0; i < i1; ++i, q += step) d[i] = lay(d[i], now.c + (q >> 16), spread[(x + i) & 7]);
	} else {
		float fy = ((float)y + 0.5f - now.ay) * now.ry, fx = ((float)x + 0.5f - now.ax) * now.rx, far = 65536 - fy * fy;
		fy *= fy;
		i0 = i1 = n;
		if (far > 0) {
			far = fsqrt(far);
			i0 = inside((-far - fx) / now.rx, n);
			i1 = inside((far - fx) / now.rx, n);
		}
		if (!now.clear) {
			steady(d, x, 0, i0, cover, now.c + 257, spread);
			steady(d, x, i1, n, cover, now.c + 257, spread);
		}
		for (i = i0; i < i1; ++i) {
			float a = fx + now.rx * (float)i;
			const Step *s = now.c + 1 + root[(int)((a * a + fy) * (1.0f / 16))];
			if (!cover) d[i] = lay(d[i], s, spread[(x + i) & 7]);
			else PUT(s);
		}
	}
}

/* ---- the path ------------------------------------------------------------------------------------------------- */

enum { POINTS = 20000, PARTS = 1024 };
static float px[POINTS], py[POINTS];                            /* pixels */
static int part[PARTS + 1], parts, points, cut;
static u8 closed[PARTS], inverse[PARTS];

void drop_path(void) { parts = points = cut = 0; }
void hole(void) { cut = 1; }
static void point(float x, float y) {
	if (points < POINTS) {
		px[points] = x;
		py[points++] = y;
	}
}
static int idle(const void *v, int bytes) {                     /* only adding up, or nothing to do at all */
	if (painting)
		return hidden;
	add(v, bytes);
	return 1;
}
void move(float x, float y) {
	float v[2] = {x, y};
	if (idle(v, sizeof(v)) || parts == PARTS)
		return;
	closed[parts] = 0;
	inverse[parts] = (u8)cut;
	cut = 0;
	part[parts++] = points;
	point(ox + x * sc, oy + y * sc);
	part[parts] = points;
}
void line(float x, float y) {
	float v[2] = {x, y};
	if (idle(v, sizeof(v)))
		return;
	point(ox + x * sc, oy + y * sc);
	part[parts] = points;
}
void cubic(float x1, float y1, float x2, float y2, float x, float y) {
	float v[6] = {x1, y1, x2, y2, x, y}, ax, ay, l;
	int i, n;
	if (idle(v, sizeof(v)) || !points)
		return;
	ax = px[points - 1];
	ay = py[points - 1];
	for (i = 0; i < 6; ++i)
		v[i] = (i & 1 ? oy : ox) + v[i] * sc;
	l = fabs1(v[0] - ax) + fabs1(v[1] - ay) + fabs1(v[2] - v[0]) + fabs1(v[3] - v[1]) + fabs1(v[4] - v[2]) + fabs1(v[5] - v[3]);
	n = 2 + (int)(fsqrt(l) * 1.1f);
	n = n > 60 ? 60 : n;
	for (i = 1; i <= n; ++i) {
		float t = (float)i / (float)n, u = 1 - t, a = u * u * u, b = 3 * u * u * t, c = 3 * u * t * t, d = t * t * t;
		point(a * ax + b * v[0] + c * v[2] + d * v[4], a * ay + b * v[1] + c * v[3] + d * v[5]);
	}
	part[parts] = points;
}
static float penx, peny;                                        /* where svg() and quad() are, units */
void quad(float x1, float y1, float x, float y) {
	float v[4] = {x1, y1, x, y}, ax, ay;
	if (idle(v, sizeof(v)) || !points)
		return;
	ax = (px[points - 1] - ox) / sc;
	ay = (py[points - 1] - oy) / sc;
	cubic(ax + (x1 - ax) * (2.0f / 3), ay + (y1 - ay) * (2.0f / 3), x + (x1 - x) * (2.0f / 3), y + (y1 - y) * (2.0f / 3), x, y);
}
static void ellipse(float x, float y, float rx, float ry, float from, float to, float turn, int skip) {
	int n = 2 + (int)(fsqrt((rx + ry) * sc) * fabs1(to - from) * (1.0f / 100)), i;
	float c = fcos(turn), s = fsin(turn);
	n = n > 120 ? 120 : n;
	for (i = skip; i <= n; ++i) {
		float a = from + (to - from) * (float)i / (float)n, u = rx * fcos(a), v = ry * fsin(a);
		point(ox + (x + u * c - v * s) * sc, oy + (y + u * s + v * c) * sc);
	}
	part[parts] = points;
}
void arc(float x, float y, float r, float from, float to) {
	float v[5] = {x, y, r, from, to};
	if (idle(v, sizeof(v)))
		return;
	if (!parts || closed[parts - 1])
		move(x + r * fcos(from), y + r * fsin(from));
	ellipse(x, y, r, r, from, to, 0, 0);
}
void shut(void) {
	if (!idle("z", 1) && parts)
		closed[parts - 1] = 1;
}
void rect(float x, float y, float w, float h) {
	move(x, y);
	line(x + w, y);
	line(x + w, y + h);
	line(x, y + h);
	shut();
}
void rrect4(float x, float y, float w, float h, float tl, float tr, float br, float bl) {
	float v[8] = {x, y, w, h, tl, tr, br, bl};
	if (idle(v, sizeof(v)))
		return;
	move(x + tl, y);
	line(x + w - tr, y);
	if (tr > 0) ellipse(x + w - tr, y + tr, tr, tr, -90, 0, 0, 1);
	line(x + w, y + h - br);
	if (br > 0) ellipse(x + w - br, y + h - br, br, br, 0, 90, 0, 1);
	line(x + bl, y + h);
	if (bl > 0) ellipse(x + bl, y + h - bl, bl, bl, 90, 180, 0, 1);
	line(x, y + tl);
	if (tl > 0) ellipse(x + tl, y + tl, tl, tl, 180, 270, 0, 1);
	shut();
}
void rrect(float x, float y, float w, float h, float r) {
	r = lo(r, lo(w, h) / 2);
	rrect4(x, y, w, h, r, r, r, r);
}
void circle(float x, float y, float r) {
	float v[3] = {x, y, r};
	if (idle(v, sizeof(v)))
		return;
	move(x + r, y);
	ellipse(x, y, r, r, 0, 360, 0, 1);
	shut();
}

void ring(float x, float y, float w, float h, float r, float width, Paint p) {
	rrect(x, y, w, h, r);
	hole();
	rrect(x + width, y + width, w - 2 * width, h - 2 * width, r - width);
	fill(p);
}

/* The arc of an SVG path: end points, radii and two flags to centre and angles (SVG 1.1, F.6.5). */
static float angle(float x, float y) {                          /* degrees of a vector, 0..360 */
	float a = fabs1(x), b = fabs1(y), q, t, d;
	if (a + b < 1e-9f)
		return 0;
	q = lo(a, b) / hi(a, b);
	t = q * q;
	d = q * (57.29578f * (1 + t * (-0.3333314f + t * (0.1999355f + t * (-0.1420890f + t * (0.1065626f + t * (-0.0752896f +
		t * (0.0429096f + t * (-0.0161657f + t * 0.0028662f)))))))));
	if (b > a) d = 90 - d;
	if (x < 0) d = 180 - d;
	return y < 0 ? 360 - d : d;
}
static void svg_arc(float X, float Y, float s, float x0, float y0, float rx, float ry, float turn, int large, int sweep, float x, float y) {
	float c = fcos(turn), n = fsin(turn), dx = (x0 - x) / 2, dy = (y0 - y) / 2, u = c * dx + n * dy, v = -n * dx + c * dy, l, q, cu, cv, a, b;
	l = u * u / (rx * rx) + v * v / (ry * ry);
	if (l > 1) {
		l = fsqrt(l);
		rx *= l;
		ry *= l;
	}
	q = rx * rx * ry * ry - rx * rx * v * v - ry * ry * u * u;
	q = fsqrt(q > 0 ? q / (rx * rx * v * v + ry * ry * u * u) : 0) * (large == sweep ? -1.0f : 1.0f);
	cu = q * rx * v / ry;
	cv = -q * ry * u / rx;
	a = angle((u - cu) / rx, (v - cv) / ry);
	b = angle((-u - cu) / rx, (-v - cv) / ry);
	if (sweep && b < a) b += 360;
	if (!sweep && b > a) b -= 360;
	ellipse(X + (c * cu - n * cv + (x0 + x) / 2) * s, Y + (n * cu + c * cv + (y0 + y) / 2) * s, rx * s, ry * s, a, b, turn, 1);
}
static const char *number(const char *p, float *v) {
	float n = 0, f = 0.1f, sign = 1;
	while (*p == ' ' || *p == ',') ++p;
	if (*p == '-') sign = -1, ++p;
	for (; *p >= '0' && *p <= '9'; ++p) n = n * 10 + (float)(*p - '0');
	if (*p == '.')
		for (++p; *p >= '0' && *p <= '9'; ++p, f *= 0.1f) n += f * (float)(*p - '0');
	*v = n * sign;
	return p;
}
void svg(const char *d, float X, float Y, float s) {
	static const char takes[] = "M2L2H1V1C6Q4A7";
	float a[7], sx = 0, sy = 0;
	char op = 'M';
	int i, n, rel;
	if (!painting) {
		float v[3] = {X, Y, s};
		add(v, sizeof(v));
		while (*d) add(d++, 1);
		return;
	}
	if (hidden)
		return;
	penx = peny = 0;
	while (*d) {
		while (*d == ' ' || *d == ',') ++d;
		if (!*d)
			break;
		if ((*d >= 'a' && *d <= 'z') || (*d >= 'A' && *d <= 'Z')) {
			op = *d++;
			if (op == 'z' || op == 'Z') {
				shut();
				penx = sx;
				peny = sy;
				continue;
			}
		}
		rel = op >= 'a';
		for (n = i = 0; takes[i]; i += 2)
			if (takes[i] == (op & ~32)) n = takes[i + 1] - '0';
		if (!n)
			return;
		for (i = 0; i < n; ++i) {
			d = number(d, a + i);
			if (rel && (op != 'a' || i > 4))
				a[i] += op == 'v' ? peny : op == 'h' ? penx : op == 'a' ? (i == 5 ? penx : peny) : i & 1 ? peny : penx;
		}
		switch (op & ~32) {
		case 'M':
			move(X + a[0] * s, Y + a[1] * s);
			sx = penx = a[0];
			sy = peny = a[1];
			op = rel ? 'l' : 'L';
			break;
		case 'L': line(X + a[0] * s, Y + a[1] * s); penx = a[0]; peny = a[1]; break;
		case 'H': line(X + a[0] * s, Y + peny * s); penx = a[0]; break;
		case 'V': line(X + penx * s, Y + a[0] * s); peny = a[0]; break;
		case 'C': cubic(X + a[0] * s, Y + a[1] * s, X + a[2] * s, Y + a[3] * s, X + a[4] * s, Y + a[5] * s); penx = a[4]; peny = a[5]; break;
		case 'Q': quad(X + a[0] * s, Y + a[1] * s, X + a[2] * s, Y + a[3] * s); penx = a[2]; peny = a[3]; break;
		case 'A':
			svg_arc(X, Y, s, penx, peny, a[0], a[1], a[2], a[3] > 0.5f, a[4] > 0.5f, a[5], a[6]);
			penx = a[5];
			peny = a[6];
			break;
		}
	}
}

/* ---- from the path to pixels ---------------------------------------------------------------------------------- */

/* Exact area coverage: every edge adds the area to its right to the row it crosses; the running sum of a row is the coverage.
 * Shapes of the same direction may overlap; a hole runs the other way. */
enum { CELLS = 1 << 16 };
typedef struct { int w, h; u8 cover[8192]; float cell[CELLS + 8]; } Band;       /* w + 2 cells per row */
static Band band[CORES];

static void edge(Band *z, float x0, float y0, float x1, float y1, float dir) {   /* y0 < y1, all inside the band */
	float dxdy = (x1 - x0) / (y1 - y0), x = x0;
	int y = (int)y0, last = iceil(y1);
	for (; y < last; ++y) {
		float *a = z->cell + y * (z->w + 2);
		float dy = lo((float)(y + 1), y1) - hi((float)y, y0), next = x + dxdy * dy, d = dy * dir, l = lo(x, next), r = hi(x, next);
		int li, ri;
		l = l < 0 ? 0 : l;
		r = r > (float)z->w ? (float)z->w : r;
		if (l > r) l = r;
		li = (int)l;
		ri = iceil(r);
		if (ri <= li + 1) {
			float m = 0.5f * (l + r) - (float)li;
			a[li] += d - d * m;
			a[li + 1] += d * m;
		} else {
			float s = 1 / (r - l), lf = l - (float)li, a0 = 0.5f * s * (1 - lf) * (1 - lf), rf = r - (float)ri + 1, am = 0.5f * s * rf * rf;
			a[li] += d * a0;
			if (ri == li + 2)
				a[li + 1] += d * (1 - a0 - am);
			else {
				float a1 = s * (1.5f - lf), a2;
				int i;
				a[li + 1] += d * (a1 - a0);
				for (i = li + 2; i < ri - 1; ++i) a[i] += d * s;
				a2 = a1 + (float)(ri - li - 3) * s;
				a[ri - 1] += d * (1 - a2 - am);
			}
			a[ri] += d * am;
		}
		x = next;
	}
}
static void side(Band *z, float x0, float y0, float x1, float y1) {      /* cut an edge to the band, which starts at 0,0 */
	float dir = 1, k, t;
	if (y0 == y1)
		return;
	if (y0 > y1) {
		t = x0; x0 = x1; x1 = t;
		t = y0; y0 = y1; y1 = t;
		dir = -1;
	}
	if (y1 <= 0 || y0 >= (float)z->h)
		return;
	k = (x1 - x0) / (y1 - y0);
	if (y0 < 0) { x0 -= y0 * k; y0 = 0; }
	if (y1 > (float)z->h) { x1 -= (y1 - (float)z->h) * k; y1 = (float)z->h; }
	/* what lies left of the band counts as standing on its left border, what lies right of it does not matter */
	if (x0 <= 0 && x1 <= 0) { edge(z, 0, y0, 0, y1, dir); return; }
	if (x0 >= (float)z->w && x1 >= (float)z->w)
		return;
	if (x0 < 0) { t = y0 - x0 / k; edge(z, 0, y0, 0, t, dir); x0 = 0; y0 = t; }
	else if (x1 < 0) { t = y0 - x0 / k; edge(z, 0, t, 0, y1, dir); x1 = 0; y1 = t; }
	if (y1 <= y0)
		return;
	if (x0 > (float)z->w) { t = y0 + ((float)z->w - x0) / k; x0 = (float)z->w; y0 = t; }
	else if (x1 > (float)z->w) { t = y0 + ((float)z->w - x0) / k; x1 = (float)z->w; y1 = t; }
	if (y1 > y0)
		edge(z, x0, y0, x1, y1, dir);
}
static float area_of(int k) {                                   /* its sign is the direction */
	float a = 0;
	int i, j = part[k + 1] - 1;
	for (i = part[k]; i < part[k + 1]; j = i++)
		a += (px[j] - px[part[k]]) * (py[i] - py[part[k]]) - (px[i] - px[part[k]]) * (py[j] - py[part[k]]);
	return a;
}
static int bounds(float grow, int *b) {                         /* pixels, cut to the clip */
	float x0 = 1e9f, y0 = 1e9f, x1 = -1e9f, y1 = -1e9f;
	int i;
	for (i = 0; i < points; ++i) {
		x0 = lo(x0, px[i]);
		x1 = hi(x1, px[i]);
		y0 = lo(y0, py[i]);
		y1 = hi(y1, py[i]);
	}
	if (!points || x1 + grow <= (float)cx0 || y1 + grow <= (float)cy0 || x0 - grow >= (float)cx1 || y0 - grow >= (float)cy1)
		return 0;
	b[0] = (int)hi((float)cx0, (float)ifloor(x0 - grow));
	b[1] = (int)hi((float)cy0, (float)ifloor(y0 - grow));
	b[2] = (int)lo((float)cx1, (float)iceil(x1 + grow));
	b[3] = (int)lo((float)cy1, (float)iceil(y1 + grow));
	return b[0] < b[2] && b[1] < b[3];
}
static struct { int b[4], pitch, oriented, step, next; u8 *out; } job;
static u8 flip[PARTS];
static inline u8 share(float s) { s = s < 0 ? -s : s; return s >= 1 ? 255 : (u8)(s * 255 + 0.5f); }
static void cover_band(Band *z, int top) {
	const int *b = job.b;
	int x, y, k, w = b[2] - b[0];
	z->w = w;
	z->h = b[3] - top < job.step ? b[3] - top : job.step;
	for (k = 0; k < parts; ++k) {
		int i, j;
		if (part[k + 1] - part[k] < 3)
			continue;
		for (i = part[k], j = part[k + 1] - 1; i < part[k + 1]; j = i++) {
			float X0 = px[j] - (float)b[0], Y0 = py[j] - (float)top, X1 = px[i] - (float)b[0], Y1 = py[i] - (float)top;
			if (flip[k]) side(z, X1, Y1, X0, Y0);
			else side(z, X0, Y0, X1, Y1);
		}
	}
	for (y = 0; y < z->h; ++y) {
		float *a = z->cell + y * (w + 2), s = 0;
		const u32 *bits = (const u32 *)a;
		u8 *c = job.out ? job.out + (top + y - b[1]) * job.pitch : z->cover;
		int from = 0;                                   /* painted up to here */
		for (x = 0; x < w;) {
			int e = x;
			u8 v;
			while (e + 4 <= w && !(bits[e] | bits[e + 1] | bits[e + 2] | bits[e + 3])) e += 4;
			if (e - x >= 8) {                       /* no edge for a while: all the same */
				v = share(s);
				if (job.out)
					__builtin_memset(c + x, v, (unsigned)(e - x));
				else if (v == 0 || v == 255) {
					if (x > from) row(top + y, b[0] + from, x - from, c + from);
					if (v) row(top + y, b[0] + x, e - x, 0);
					from = e;
				} else
					__builtin_memset(c + x, v, (unsigned)(e - x));
				x = e;
				continue;
			}
			for (e = e < x + 4 ? x + 4 : e, e = e > w ? w : e; x < e; ++x) {
				s += a[x];
				a[x] = 0;
				c[x] = share(s);
			}
		}
		a[w] = a[w + 1] = 0;
		if (!job.out && from < w)
			row(top + y, b[0] + from, w - from, c + from);
	}
}
static void cover_work(int who) {
	int top;
	while ((top = __atomic_fetch_add(&job.next, job.step, __ATOMIC_RELAXED)) < job.b[3]) cover_band(band + who, top);
}
static void cover_rows(const int *b, u8 *out, int pitch, int oriented) {        /* out: a whole mask, or none: paint */
	int k, w = b[2] - b[0], h = b[3] - b[1], rows = CELLS / (w + 2), pieces;
	for (k = 0; k < 4; ++k) job.b[k] = b[k];
	job.out = out;
	job.pitch = pitch;
	job.next = b[1];
	for (k = 0; k < parts; ++k) flip[k] = oriented && ((area_of(k) < 0) != inverse[k]);
	if (w * h < 60000) {
		job.step = rows;
		cover_work(0);
		return;
	}
	pieces = h / 12 < 8 ? 8 : h / 12;
	job.step = pieces < rows ? pieces : rows;
	together(cover_work);
}
static int skip_paint(const Paint *p, float w) {
	if (!painting) {
		add(p, sizeof(*p));
		add(&w, sizeof(w));
		return 1;
	}
	return hidden || !points;
}
void fill(Paint p) {
	int b[4];
	if (!skip_paint(&p, 0) && bounds(0, b)) {
		prepare(&p);
		cover_rows(b, 0, 0, 1);
	}
	drop_path();
}

enum { MASK = 1 << 20 };
static u8 mask[MASK], mask2[MASK];

/* A stroke is every pixel near enough to one of the lines: round ends and corners for free, no matter how the path bends. */
static void capsule(const int *b, int pitch, float ax, float ay, float bx, float by, float r) {
	float dx = bx - ax, dy = by - ay, l = dx * dx + dy * dy, q = l > 0 ? 1 / l : 0, out = r + 0.5f, out2 = out * out, in = r - 0.5f;
	int x0 = ifloor(lo(ax, bx) - out), x1 = iceil(hi(ax, bx) + out), y0 = ifloor(lo(ay, by) - out), y1 = iceil(hi(ay, by) + out), x, y;
	in = in > 0 ? in * in : -1;
	x0 = x0 < b[0] ? b[0] : x0;
	y0 = y0 < b[1] ? b[1] : y0;
	x1 = x1 > b[2] ? b[2] : x1;
	y1 = y1 > b[3] ? b[3] : y1;
	for (y = y0; y < y1; ++y) {
		u8 *m = mask + (y - b[1]) * pitch - b[0];
		float py1 = (float)y + 0.5f - ay;
		for (x = x0; x < x1; ++x) {
			float px1 = (float)x + 0.5f - ax, t = (px1 * dx + py1 * dy) * q, ex, ey, d;
			int v;
			t = t < 0 ? 0 : t > 1 ? 1 : t;
			ex = px1 - t * dx;
			ey = py1 - t * dy;
			d = ex * ex + ey * ey;
			if (d >= out2)
				continue;
			v = d <= in ? 255 : (int)((out - fsqrt(d)) * 255 + 0.5f);
			if (v > 255) v = 255;
			if (m[x] < v) m[x] = (u8)v;
		}
	}
}
void stroke(float w, Paint p) {
	int b[4], k, i, y, pitch, band, bottom;
	float r = w * sc / 2;
	if (!skip_paint(&p, w) && bounds(r + 1, b)) {
		prepare(&p);
		r = r < 0.5f ? 0.5f : r;
		pitch = b[2] - b[0];
		band = MASK / pitch;
		for (bottom = b[3]; b[1] < bottom; b[1] = b[3]) {
			b[3] = b[1] + band < bottom ? b[1] + band : bottom;
			__builtin_memset(mask, 0, (unsigned)(pitch * (b[3] - b[1])));
			for (k = 0; k < parts; ++k) {
				int from = part[k], to = part[k + 1];
				if (to - from == 1)
					capsule(b, pitch, px[from], py[from], px[from], py[from], r);
				for (i = from + 1; i < to; ++i)
					capsule(b, pitch, px[i - 1], py[i - 1], px[i], py[i], r);
				if (closed[k] && to - from > 1)
					capsule(b, pitch, px[to - 1], py[to - 1], px[from], py[from], r);
			}
			for (y = b[1]; y < b[3]; ++y)
				row(y, b[0], pitch, mask + (y - b[1]) * pitch);
		}
	}
	drop_path();
}
/* Three box blurs along the rows, writing the picture turned over; twice gives both directions. */
static void blur_turn(u8 *from, u8 *to, int w, int h, int r) {
	static u8 a[4096 + 512], t[4096 + 512];
	int x, y, pass, n = 2 * r + 1;
	u32 k = 65536u * 256u / (u32)n / 256u;
	for (y = 0; y < h; ++y) {
		__builtin_memcpy(a, from + y * w, (unsigned)w);
		for (pass = 0; pass < 3; ++pass) {
			u32 s = 0;
			for (x = 0; x < r && x < w; ++x) s += a[x];
			for (x = 0; x < w; ++x) {
				if (x + r < w) s += a[x + r];
				if (x > r) s -= a[x - r - 1];
				t[x] = (u8)(s * k >> 16);
			}
			__builtin_memcpy(a, t, (unsigned)w);
		}
		for (x = 0; x < w; ++x) to[x * h + y] = a[x];
	}
}
void glow(float radius, Paint p) {
	int b[4], keep[4] = {cx0, cy0, cx1, cy1}, r = (int)(radius * sc / 2.2f + 0.5f), w, h, y;
	if (skip_paint(&p, radius))
		return;
	r = r < 1 ? 1 : r;
	/* The light at the border of the clip comes from beyond it. */
	cx0 = keep[0] - 3 * r; cy0 = keep[1] - 3 * r; cx1 = keep[2] + 3 * r; cy1 = keep[3] + 3 * r;
	y = bounds((float)(3 * r), b);
	cx0 = keep[0]; cy0 = keep[1]; cx1 = keep[2]; cy1 = keep[3];
	w = b[2] - b[0];
	h = b[3] - b[1];
	if (!y || w * h > MASK || w > 4096 || h > 4096)
		return;
	cover_rows(b, mask, w, 1);
	blur_turn(mask, mask2, w, h, r);
	blur_turn(mask2, mask, h, w, r);
	prepare(&p);
	for (y = b[1] < cy0 ? cy0 : b[1]; y < b[3] && y < cy1; ++y) {
		int x0 = b[0] < cx0 ? cx0 : b[0], x1 = b[2] > cx1 ? cx1 : b[2];
		if (x0 < x1)
			row(y, x0, x1 - x0, mask + (y - b[1]) * w + (x0 - b[0]));
	}
}

/* ---- pictures ------------------------------------------------------------------------------------------------- */

void picture(const Image *im, float x, float y) {
	int X = ifloor(ox + x * sc + 0.5f), Y = ifloor(oy + y * sc + 0.5f), i, j;
	if (!painting || hidden || !im->px)
		return;
	for (j = Y < cy0 ? cy0 : Y; j < Y + im->h && j < cy1; ++j) {
		const u32 *s = im->px + (j - Y) * im->w - X;
		u32 *d = canvas.px + j * canvas.w;
		for (i = X < cx0 ? cx0 : X; i < X + im->w && i < cx1; ++i) {
			u32 p = s[i], a = p >> 24, q = d[i], ia = 255 - a;
			if (a == 255)
				d[i] = p;
			else if (a) {
				u32 rb = (q & 0xff00ff) * ia + 0x800080, g = (q >> 8 & 255) * ia + 128;
				rb = (rb + (rb >> 8 & 0xff00ff)) >> 8 & 0xff00ff;
				g = (g + (g >> 8)) >> 8;
				d[i] = 0xff000000u | (((p & 0xff00ff) + rb) & 0xff00ff) | ((((p >> 8 & 255) + g) & 255) << 8);
			}
		}
	}
}
/* Weighted means with a soft kernel; good for a third of the size as well as for a little enlarging. */
static float kernel(float x) {                                  /* Mitchell and Netravali, B = C = 1/3 */
	x = fabs1(x);
	return x < 1 ? (7 * x * x * x - 12 * x * x + 16.0f / 3) / 6 : x < 2 ? (-7.0f / 3 * x * x * x + 12 * x * x - 20 * x + 32.0f / 3) / 6 : 0;
}
typedef float F4 __attribute__((vector_size(16)));
typedef float F4u __attribute__((vector_size(16), aligned(4)));  /* the heap of a 32-bit Windows does not align to 16 */
static struct { const F4u *s; F4u *d; int w, h, to, next; } turn;
static void shrink_work(int who) {                              /* one column of the result is one row of what is written */
	float ratio = (float)turn.w / (float)turn.to, wide = ratio > 1 ? ratio : 1;
	int x, y, i;
	(void)who;
	while ((x = __atomic_fetch_add(&turn.next, 1, __ATOMIC_RELAXED)) < turn.to) {
		float c = ((float)x + 0.5f) * ratio - 0.5f, all = 0, k[64];
		int from = ifloor(c - 2 * wide) + 1, n = (int)(4 * wide) + 1, at[64];
		F4u *d = turn.d + x * turn.h;
		n = n > 64 ? 64 : n;
		for (i = 0; i < n; ++i) {
			all += k[i] = kernel((c - (float)(from + i)) / wide);
			at[i] = from + i < 0 ? 0 : from + i >= turn.w ? turn.w - 1 : from + i;
		}
		for (i = 0; i < n; ++i) k[i] /= all;
		for (y = 0; y < turn.h; ++y) {
			const F4u *s = turn.s + y * turn.w;
			F4 v = {0, 0, 0, 0};
			for (i = 0; i < n; ++i) v += s[at[i]] * k[i];
			d[y] = v;
		}
	}
}
static void shrink_rows(const float *s, float *d, int w, int h, int to) {       /* 4 floats a pixel; turns the picture over */
	turn.s = (const F4u *)s;
	turn.d = (F4u *)d;
	turn.w = w;
	turn.h = h;
	turn.to = to;
	turn.next = 0;
	together(shrink_work);
}
Image shrink(const Image *im, int w, int h) {
	Image r = {0, w, h};
	float *a = grab(16ull * (u64)im->w * (u64)im->h), *b = grab(16ull * (u64)w * (u64)im->h), *c = grab(16ull * (u64)w * (u64)h);
	int i, j;
	r.px = grab(4ull * (u64)w * (u64)h);
	if (a && b && c && r.px) {
		for (i = 0; i < im->w * im->h; ++i)
			for (j = 0; j < 4; ++j) a[4 * i + j] = (float)(im->px[i] >> 8 * j & 255);
		shrink_rows(a, b, im->w, im->h, w);
		shrink_rows(b, c, im->h, w, h);
		for (i = 0; i < w * h; ++i) {
			u32 v = 0, al = 0;
			for (j = 3; j >= 0; --j) {
				float f = c[4 * i + j] + 0.5f;
				u32 q = f < 0 ? 0 : f > 255 ? 255 : (u32)f;
				if (j == 3) al = q;
				v = v << 8 | (q > al ? al : q);
			}
			r.px[i] = v;
		}
	}
	drop(a);
	drop(b);
	drop(c);
	return r;
}

/* ---- text ----------------------------------------------------------------------------------------------------- */

/* The outline of a letter is fetched once, its pixels are kept for the sizes in use. Four positions between two pixels. */
enum { LETTERS = 2048, BITMAPS = 4096, OUTLINES = 1 << 18, STORE = 6 << 20 };
typedef struct { u32 key; float advance; int at, n; } Letter;
typedef struct { u64 key; int at; short x, y, w, h; } Bitmap;
static Letter letter[LETTERS];
static Bitmap bitmap[BITMAPS];
static float *oxy;                                              /* points of all outlines; behind them their kinds */
static u8 *okind, *store;
static int oused, bused, bcount, lcount;

static const Letter *letter_of(int font, W c) {
	u32 key = (u32)font << 16 | c | 0x80000000u, i = key * 0x9e3779b1u >> 21;
	Letter *l;
	if (!oxy) {
		oxy = grab(8ull * OUTLINES);
		okind = grab(OUTLINES);
	}
	while (letter[i].key && letter[i].key != key) i = (i + 1) & (LETTERS - 1);
	l = letter + i;
	if (l->key)
		return l;
	if (lcount > LETTERS * 3 / 4 || oused > OUTLINES - 4096) {      /* full: start over */
		__builtin_memset(letter, 0, sizeof(letter));
		lcount = oused = 0;
		l = letter + (key * 0x9e3779b1u >> 21);
	}
	++lcount;
	l->key = key;
	l->at = oused;
	l->n = outline(font, c, &l->advance, oxy + 2 * oused, okind + oused, OUTLINES - oused);
	oused += l->n;
	return l;
}
float width(const W *s, int font, float size) {
	float w = 0;
	for (; *s; ++s) w += letter_of(font, *s)->advance;
	return w * size;
}
static void trace(const Letter *l, float x, float y, float s) { /* the outline as a path, pixels */
	const float *q = oxy + 2 * l->at;
	const u8 *k = okind + l->at;
	float keep = sc, kx = ox, ky = oy;
	int i;
	sc = s;
	ox = x;
	oy = y;
	for (i = 0; i < l->n; ++i, q += 2) {
		if (k[i] == 0) { shut(); move(q[0], q[1]); }
		else if (k[i] == 1) line(q[0], q[1]);
		else if (i + 1 < l->n) { quad(q[0], q[1], q[2], q[3]); ++i; q += 2; }
	}
	shut();
	sc = keep;
	ox = kx;
	oy = ky;
}
static const Bitmap *bitmap_of(int font, W c, float s, int phase) {
	u32 si = (u32)(s * 8 + 0.5f);
	u64 key = 1ull << 63 | (u64)font << 40 | (u64)phase << 36 | (u64)si << 16 | c;
	u32 i = ((u32)key * 0x9e3779b1u ^ (u32)(key >> 32) * 0x85ebca6bu) >> 20;
	const Letter *l;
	Bitmap *b;
	int box[4], keep[4] = {cx0, cy0, cx1, cy1};
	static u8 thick[256];
	float r;
	if (!store)
		store = grab(STORE);
	while (bitmap[i].key && bitmap[i].key != key) i = (i + 1) & (BITMAPS - 1);
	b = bitmap + i;
	if (b->key)
		return b;
	l = letter_of(font, c);
	if (bcount > BITMAPS * 3 / 4 || bused > STORE - 300000) {
		__builtin_memset(bitmap, 0, sizeof(bitmap));
		bcount = bused = 0;
		b = bitmap + (((u32)key * 0x9e3779b1u ^ (u32)(key >> 32) * 0x85ebca6bu) >> 20);
	}
	++bcount;
	b->key = key;
	b->at = bused;
	b->w = b->h = 0;
	drop_path();
	trace(l, 1000 + (float)phase / 4, 1000, (float)si / 8);
	cx0 = cy0 = 0;
	cx1 = cy1 = 4000;
	r = font == MEDIUM ? s * 0.0145f : 0;
	if (bounds(r ? r + 1 : 0, box) && (box[2] - box[0]) * (box[3] - box[1]) < 300000) {
		int w = box[2] - box[0], h = box[3] - box[1], j, q, part_no;
		u8 *to = store + bused;
		b->x = (short)(box[0] - 1000);
		b->y = (short)(box[1] - 1000);
		b->w = (short)w;
		b->h = (short)h;
		cover_rows(box, mask, w, 0);
		for (part_no = 0; r && part_no < parts; ++part_no)
			for (q = part[part_no], j = part[part_no + 1] - 1; q < part[part_no + 1]; j = q++)
				capsule(box, w, px[j], py[j], px[q], py[q], r);
		if (!thick[255])                                /* light letters on dark look thin: x to the power of 0.8 or so */
			for (j = 1; j < 256; ++j) {
				float v = (float)j / 255, l = fsqrt(v);
				thick[j] = (u8)((0.3f * v + 0.7f * l * fsqrt(l)) * 255 + 0.5f);
			}
		for (j = 0; j < w * h; ++j) to[j] = thick[mask[j]];
		bused += w * h;
	}
	drop_path();
	cx0 = keep[0]; cy0 = keep[1]; cx1 = keep[2]; cy1 = keep[3];
	return b;
}
static float letters(const W *s, int n, float x, float base, int font, float size) {    /* pixels; paints in the prepared colour */
	int Y = ifloor(base + 0.5f);
	for (; n && *s; --n, ++s) {
		float fx = x * 4 + 0.5f;
		int q = ifloor(fx), X = q >> 2;
		const Bitmap *b;
		if (*s != ' ') {
			b = bitmap_of(font, *s, size, q & 3);
			if (b->w && X + b->x < cx1 && X + b->x + b->w > cx0 && Y + b->y < cy1 && Y + b->y + b->h > cy0) {
				int x0 = X + b->x, x1 = x0 + b->w, y0 = Y + b->y, y1 = y0 + b->h, y, l = x0 < cx0 ? cx0 : x0, r = x1 > cx1 ? cx1 : x1;
				for (y = y0 < cy0 ? cy0 : y0; y < y1 && y < cy1; ++y)
					row(y, l, r - l, store + b->at + (y - y0) * b->w + (l - x0));
			}
		}
		x += letter_of(font, *s)->advance * size;
	}
	return x;
}
static int text_idle(const W *s, const float *v, int n) {
	if (painting)
		return hidden;
	add(v, n);
	while (*s) add(s++, 2);
	return 1;
}
static void run(const W *s, int n, float x, float base, int font, float size, u32 c) {
	Paint p = flat(c);
	drop_path();
	prepare(&p);
	letters(s, n, ox + x * sc, oy + base * sc, font, size * sc);
}
void text(const W *s, float x, float base, int font, float size, u32 c, int align) {
	float v[6] = {x, base, (float)(font + 4 * align), size, (float)(c >> 16), (float)(c & 65535)};
	if (text_idle(s, v, sizeof(v)))
		return;
	if (align)
		x -= width(s, font, size) * (align == MIDDLE ? 0.5f : 1.0f);
	run(s, -1, x, base, font, size, c);
}
void text_in(const W *s, float x, float base, float room, int font, float size, u32 c) {
	static const W dots[] = {0x2026, 0};
	float w = 0, d;
	int n = 0;
	if (width(s, font, size) <= room || !painting) {
		text(s, x, base, font, size, c, LEFT);
		return;
	}
	if (hidden)
		return;
	d = width(dots, font, size);
	while (s[n] && w + letter_of(font, s[n])->advance * size <= room - d) w += letter_of(font, s[n++])->advance * size;
	run(s, n, x, base, font, size, c);
	run(dots, 1, x + w, base, font, size, c);
}
/* Chinese may break anywhere except before closing marks; words of letters and digits stay whole. */
static int word(W c) { return (c > ' ' && c < 0x7f) || c == 0xb7 || c == 0xb0 || c == 0x2103; }
static int closing(W c) { return c == 0x3002 || c == 0xff0c || c == 0x3001 || c == 0xff1b || c == 0xff1a || c == 0xff09 || c == 0x201d || c == 0xff1f || c == 0xff01; }
float paragraph(const W *s, float x, float base, float room, float step, int font, float size, u32 c) {
	float v[6] = {x, base, room, size, (float)(c >> 16), (float)(c & 65535)};
	int off = text_idle(s, v, sizeof(v));
	while (*s) {
		float w = 0;
		int n = 0, fit = 0;
		while (s[n] && s[n] != '\n') {
			w += letter_of(font, s[n])->advance * size;
			if (w > room && n)
				break;
			++n;
			if (!s[n] || s[n] == '\n' || (!closing(s[n]) && !(word(s[n - 1]) && word(s[n]))))
				fit = n;
		}
		if (!fit)
			fit = n;
		if (!off)
			run(s, fit, x, base, font, size, c);
		s += fit;
		while (*s == ' ') ++s;
		if (*s == '\n') ++s;
		if (*s)
			base += step;
	}
	return base;
}

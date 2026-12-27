/* What the painter and the rest want from Windows: memory, letters, registry, and the functions a compiler expects to find. */
#include "win.h"

int _fltused = 1;
void *memset(void *d, int c, UP n) { u8 *p = d; while (n && (UP)p & 3) *p++ = (u8)c, --n; { u32 v = (u8)c * 0x01010101u, *q = (u32 *)p; for (; n >= 4; n -= 4) *q++ = v; p = (u8 *)q; } while (n--) *p++ = (u8)c; return d; }
void *memcpy(void *d, const void *s, UP n) {
	u8 *p = d;
	const u8 *q = s;
	if (!(((UP)p | (UP)q) & 3)) {
		u32 *a = d;
		const u32 *b = s;
		for (; n >= 4; n -= 4) *a++ = *b++;
		p = (u8 *)a;
		q = (const u8 *)b;
	}
	while (n--) *p++ = *q++;
	return d;
}
void *memmove(void *d, const void *s, UP n) {
	u8 *p = d;
	const u8 *q = s;
	if (p <= q) return memcpy(d, s, n);
	while (n--) p[n] = q[n];
	return d;
}

void *grab(u64 n) { return n < 1u << 30 ? HeapAlloc(GetProcessHeap(), 8, (UP)n) : 0; }
void drop(void *p) { if (p) HeapFree(GetProcessHeap(), 0, p); }

/* Helpers on the other cores. Nobody waits for one that has not begun: with every core busy, the caller simply does it all. */
static void (*team_work)(int);
static H team_go[CORES], team_done;
static int tickets, finished;
static u32 helper(void *who) {
	int me = (int)(LP)who, t;
	for (;;) {
		WaitForSingleObject(team_go[me], ~0u);
		t = __atomic_load_n(&tickets, __ATOMIC_ACQUIRE);
		while (t > 0 && !__atomic_compare_exchange_n(&tickets, &t, t - 1, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {}
		if (t <= 0)
			continue;                               /* too late, it is done */
		team_work(me);
		__atomic_add_fetch(&finished, 1, __ATOMIC_ACQ_REL);
		SetEvent(team_done);
	}
	return 0;
}
void together(void (*work)(int who)) {
	static int helpers = -1;
	int i, took;
	if (helpers < 0) {
		SYSINFO s = {0};
		GetSystemInfo(&s);
		helpers = 0;
		team_done = CreateEventW(0, 0, 0, 0);
		for (i = 1; i < CORES && i < (int)s.cores && team_done; ++i) {
			H t;
			if (!(team_go[i] = CreateEventW(0, 0, 0, 0)) || !(t = CreateThread(0, 0, helper, (void *)(LP)i, 0, 0)))
				break;
			CloseHandle(t);
			helpers = i;
		}
	}
	team_work = work;
	finished = 0;
	__atomic_store_n(&tickets, helpers, __ATOMIC_RELEASE);
	for (i = 1; i <= helpers; ++i) SetEvent(team_go[i]);
	work(0);
	took = helpers - __atomic_exchange_n(&tickets, 0, __ATOMIC_ACQ_REL);
	while (__atomic_load_n(&finished, __ATOMIC_ACQUIRE) != took) WaitForSingleObject(team_done, ~0u);
}

/* Letters: the font's own outline at 2048 units an em, so that every size comes out of the same shape. */
int outline(int font, W c, float *advance, float *xy, u8 *kind, int max) {
	static H dc, face[FONTS];
	static u32 room[16384];
	static const MAT2 one = {{{0, 1}, {0, 0}, {0, 0}, {0, 1}}};
	METRICS g = {0};
	u32 bytes, at = 0;
	int n = 0;
	const float s = 1.0f / 2048;
	if (!dc) {
		int i;
		dc = CreateCompatibleDC(0);
		for (i = 0; i < FONTS; ++i) face[i] = CreateFontW(-2048, 0, 0, 0, i == BOLD ? 700 : 400, 0, 0, 0, 1, 7 /* TrueType only */, 0, 4, 0, L"Microsoft YaHei UI");
	}
	SelectObject(dc, face[font == BOLD]);
	*advance = 0.5f;
	bytes = GetGlyphOutlineW(dc, c, 0x102 /* native, not fitted to pixels */, &g, 0, 0, &one);
	if (bytes == ~0u)
		return 0;
	*advance = (float)g.dx * s;
	if (!bytes || bytes > sizeof(room) || GetGlyphOutlineW(dc, c, 0x102, &g, sizeof(room), room, &one) == ~0u)
		return 0;
#define X(p) ((float)(p).x.value * s)
#define Y(p) ((float)-(p).y.value * s)
#define PUT(a, b, k) (xy[2 * n] = (a), xy[2 * n + 1] = (b), kind[n++] = (u8)(k))
	while (at + sizeof(POLYHEAD) <= bytes) {
		const POLYHEAD *h = (const POLYHEAD *)((u8 *)room + at);
		u32 q = at + sizeof(POLYHEAD), stop = at + h->bytes;
		if (n + 1 > max || h->bytes < sizeof(POLYHEAD))
			break;
		PUT(X(h->start), Y(h->start), 0);
		while (q + 4 < stop && stop <= bytes) {
			const POLYCURVE *v = (const POLYCURVE *)((u8 *)room + q);
			int i;
			if (n + 2 * v->count > max)
				return n;
			if (v->type == 1)
				for (i = 0; i < v->count; ++i) PUT(X(v->p[i]), Y(v->p[i]), 1);
			else                                    /* off-curve points; between two of them lies one on the curve */
				for (i = 0; i + 1 < v->count; ++i) {
					float x = X(v->p[i + 1]), y = Y(v->p[i + 1]);
					if (i + 2 < v->count) {
						x = (x + X(v->p[i])) / 2;
						y = (y + Y(v->p[i])) / 2;
					}
					PUT(X(v->p[i]), Y(v->p[i]), 2);
					PUT(x, y, 3);
				}
			q += 4 + 8u * v->count;
		}
		at = stop;
	}
	return n;
#undef X
#undef Y
#undef PUT
}

/* ---- the picture: zlib stream of rows, each with a PNG filter byte in front ------------------------------------- */

extern const u8 girl_z[];
extern const u32 girl_bytes, girl_w, girl_h;
static const u8 *zp, *ze;
static u32 zb, zn;
static u32 bits(int n) {
	u32 v;
	while (zn < (u32)n) {
		zb |= (u32)(zp < ze ? *zp : 0) << zn;
		++zp;
		zn += 8;
	}
	v = zb & ((1u << n) - 1);
	zb >>= n;
	zn -= (u32)n;
	return v;
}
typedef struct { u16 count[16], symbol[288]; } Huff;
static void table(Huff *h, const u8 *l, int n) {
	u16 at[16];
	int i;
	memset(h->count, 0, sizeof(h->count));
	for (i = 0; i < n; ++i) ++h->count[l[i]];
	h->count[0] = 0;
	at[1] = 0;
	for (i = 1; i < 15; ++i) at[i + 1] = (u16)(at[i] + h->count[i]);
	for (i = 0; i < n; ++i)
		if (l[i]) h->symbol[at[l[i]]++] = (u16)i;
}
static int decode(const Huff *h) {
	int code = 0, first = 0, index = 0, l;
	for (l = 1; l < 16; ++l) {
		int c = h->count[l];
		code |= (int)bits(1);
		if (code - c < first) return h->symbol[index + (code - first)];
		index += c;
		first = (first + c) << 1;
		code <<= 1;
	}
	return 256;
}
static u32 inflate(const u8 *in, u32 bytes, u8 *out, u32 room) {
	static const u16 base[29] = {3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258};
	static const u8 more[29] = {0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0};
	static const u16 dist[30] = {1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577};
	static const u8 order[19] = {16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15};
	static Huff a, b;
	u32 n = 0, last;
	zp = in + 2;
	ze = in + bytes;
	zb = zn = 0;
	do {
		u8 l[320] = {0};
		u32 kind, i;
		last = bits(1);
		kind = bits(2);
		if (kind == 0) {
			u32 k;
			zb = zn = 0;
			k = zp[0] | (u32)zp[1] << 8;
			zp += 4;
			while (k-- && n < room && zp < ze) out[n++] = *zp++;
			continue;
		}
		if (kind == 1) {
			for (i = 0; i < 288; ++i) l[i] = i < 144 ? 8 : i < 256 ? 9 : i < 280 ? 7 : 8;
			table(&a, l, 288);
			for (i = 0; i < 30; ++i) l[i] = 5;
			table(&b, l, 30);
		} else {
			u32 nl = bits(5) + 257, nd = bits(5) + 1, nc = bits(4) + 4;
			for (i = 0; i < nc; ++i) l[order[i]] = (u8)bits(3);
			table(&a, l, 19);
			memset(l, 0, sizeof(l));
			for (i = 0; i < nl + nd && zp < ze + 8;) {
				int s = decode(&a);
				u32 k, v = 0;
				if (s < 16) { l[i++] = (u8)s; continue; }
				if (s == 16) { v = i ? l[i - 1] : 0; k = 3 + bits(2); }
				else if (s == 17) k = 3 + bits(3);
				else k = 11 + bits(7);
				while (k-- && i < sizeof(l)) l[i++] = (u8)v;
			}
			table(&b, l + nl, (int)nd);
			table(&a, l, (int)nl);
		}
		while (zp < ze + 8) {
			int s = decode(&a);
			u32 k, d;
			if (s < 256) { if (n < room) out[n++] = (u8)s; continue; }
			if (s == 256 || s > 285) break;
			k = base[s - 257] + bits(more[s - 257]);
			s = decode(&b);
			if (s > 29) return n;
			d = dist[s] + bits(s < 4 ? 0 : (s >> 1) - 1);
			if (d > n) return n;
			while (k-- && n < room) { out[n] = out[n - d]; ++n; }
		}
	} while (!last);
	return n;
}
const Image *girl(void) {
	static Image im;
	u32 row = girl_w * 4, x, y, size = (row + 1) * girl_h;
	u8 *raw, *p, *up = 0;
	if (im.px)
		return &im;
	raw = grab(size);
	im.px = grab(row * girl_h);
	im.w = (int)girl_w;
	im.h = (int)girl_h;
	if (!raw || !im.px || inflate(girl_z, girl_bytes, raw, size) != size)
		return &im;
	for (y = 0, p = raw; y < girl_h; ++y) {
		int f = *p++;
		for (x = 0; x < row; ++x) {
			int a = x > 3 ? p[x - 4] : 0, b = up ? up[x] : 0, c = up && x > 3 ? up[x - 4] : 0, v = 0;
			if (f == 1) v = a;
			else if (f == 2) v = b;
			else if (f == 3) v = (a + b) >> 1;
			else if (f == 4) {
				int e = a + b - c, pa = e > a ? e - a : a - e, pb = e > b ? e - b : b - e, pc = e > c ? e - c : c - e;
				v = pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
			}
			p[x] = (u8)(p[x] + v);
		}
		for (x = 0; x < girl_w; ++x) {                  /* r g b a, colours not yet multiplied */
			u32 a = p[4 * x + 3], q = p[4 * x] * a + 127, g = p[4 * x + 1] * a + 127, d = p[4 * x + 2] * a + 127;
			im.px[y * girl_w + x] = a << 24 | (q * 257 >> 16) << 16 | (g * 257 >> 16) << 8 | d * 257 >> 16;
		}
		up = p;
		p += row;
	}
	drop(raw);
	return &im;
}

/* ---- odds and ends ----------------------------------------------------------------------------------------------- */

static W lower(W c) { return c >= 'A' && c <= 'Z' ? (W)(c + 32) : c; }
int len(const W *s) { int n = 0; while (s[n]) ++n; return n; }
int same(const W *a, const W *b) { while (*a && lower(*a) == lower(*b)) ++a, ++b; return lower(*a) == lower(*b); }
int starts(const W *s, const W *w) { while (*w && lower(*s) == lower(*w)) ++s, ++w; return !*w; }
const W *find_text(const W *s, const W *w) { for (; *s; ++s) if (starts(s, w)) return s; return 0; }
W *copy_text(W *d, const W *s, int max) { W *p = d; while (--max && *s) *p++ = *s++; *p = 0; return d; }
i64 now_ms(void) { return (i64)GetTickCount64(); }
H key_open(H root, const W *path, int write) {
	H k = 0;
	if (write) return RegCreateKeyExW(root, path, 0, 0, 0, 0x2001f, 0, &k, 0) ? 0 : k;
	return RegOpenKeyExW(root, path, 0, 0x20019, &k) ? 0 : k;
}
int key_text(H k, const W *name, W *out, int max) {
	u32 type = 0, n = (u32)(max - 1) * 2;
	*out = 0;
	if (!k || RegQueryValueExW(k, name, 0, &type, out, &n) || (type != 1 && type != 2 && type != 7))
		return 0;
	out[n / 2] = 0;
	return *out != 0;
}
u32 key_number(H k, const W *name, u32 otherwise) {
	u32 type = 0, v = 0, n = 4;
	return !k || RegQueryValueExW(k, name, 0, &type, &v, &n) || type != 4 ? otherwise : v;
}
void *entry(const W *dll, const char *name) {
	H m = GetModuleHandleW(dll);
	if (!m) m = LoadLibraryExW(dll, 0, 0x800 /* only from System32 */);
	return m ? GetProcAddress(m, name) : 0;
}

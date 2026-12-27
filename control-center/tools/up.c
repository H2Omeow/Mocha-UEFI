/* Enlarge a small piece of line art: soften the JPEG noise, Lanczos, then pull the edges together (warp sharpening). raw RGB in, raw RGB out */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
typedef struct { int w, h; float *p; } Im;                      /* 3 floats per pixel */
static Im im(int w, int h) { Im i = {w, h, calloc((size_t)w * h * 3, 4)}; return i; }
static float *at(Im *i, int x, int y) { x = x < 0 ? 0 : x >= i->w ? i->w - 1 : x; y = y < 0 ? 0 : y >= i->h ? i->h - 1 : y; return i->p + 3 * (y * i->w + x); }
static Im bilateral(Im s, float ss, float sr) {
	Im o = im(s.w, s.h); int R = (int)ceilf(2 * ss);
	for (int y = 0; y < s.h; y++) for (int x = 0; x < s.w; x++) {
		float *c = at(&s, x, y), a[3] = {0}, w = 0;
		for (int j = -R; j <= R; j++) for (int i = -R; i <= R; i++) {
			float *q = at(&s, x + i, y + j), d = 0;
			for (int k = 0; k < 3; k++) d += (q[k] - c[k]) * (q[k] - c[k]);
			float g = expf(-(i * i + j * j) / (2 * ss * ss) - d / (2 * sr * sr)); w += g;
			for (int k = 0; k < 3; k++) a[k] += g * q[k];
		}
		for (int k = 0; k < 3; k++) at(&o, x, y)[k] = a[k] / w;
	}
	return o;
}
static float lan(float x) { x = fabsf(x); if (x < 1e-5f) return 1; if (x >= 3) return 0; float p = 3.14159265f * x; return 3 * sinf(p) * sinf(p / 3) / (p * p); }
static Im scale(Im s, int m) {
	Im t = im(s.w * m, s.h), o = im(s.w * m, s.h * m);
	for (int x = 0; x < t.w; x++) { float c = (x + .5f) / m - .5f; int b = (int)floorf(c); float k[6], n = 0; for (int i = 0; i < 6; i++) n += k[i] = lan(c - (b - 2 + i));
		for (int y = 0; y < s.h; y++) for (int i = 0; i < 6; i++) for (int q = 0; q < 3; q++) at(&t, x, y)[q] += k[i] / n * at(&s, b - 2 + i, y)[q]; }
	for (int y = 0; y < o.h; y++) { float c = (y + .5f) / m - .5f; int b = (int)floorf(c); float k[6], n = 0; for (int i = 0; i < 6; i++) n += k[i] = lan(c - (b - 2 + i));
		for (int x = 0; x < o.w; x++) for (int i = 0; i < 6; i++) for (int q = 0; q < 3; q++) at(&o, x, y)[q] += k[i] / n * at(&t, x, b - 2 + i)[q]; }
	/* no ringing: stay within the four nearest source pixels, a little loosened */
	for (int y = 0; y < o.h; y++) for (int x = 0; x < o.w; x++) { int bx = (int)floorf((x + .5f) / m - .5f), by = (int)floorf((y + .5f) / m - .5f);
		for (int q = 0; q < 3; q++) { float lo = 1e9f, hi = -1e9f; for (int j = 0; j < 2; j++) for (int i = 0; i < 2; i++) { float v = at(&s, bx + i, by + j)[q]; if (v < lo) lo = v; if (v > hi) hi = v; }
			float *v = at(&o, x, y) + q, e = (hi - lo) * .12f; *v = *v < lo - e ? lo - e : *v > hi + e ? hi + e : *v; } }
	free(t.p); return o;
}
static void blur1(float *a, int w, int h, float s) {
	int R = (int)ceilf(3 * s); float *k = malloc(4 * (R + 1)), n = 0, *t = malloc((size_t)4 * w * h);
	for (int i = 0; i <= R; i++) { k[i] = expf(-i * i / (2 * s * s)); n += i ? 2 * k[i] : k[i]; }
	for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) { float v = 0; for (int i = -R; i <= R; i++) { int q = x + i; q = q < 0 ? 0 : q >= w ? w - 1 : q; v += k[abs(i)] * a[y * w + q]; } t[y * w + x] = v / n; }
	for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) { float v = 0; for (int i = -R; i <= R; i++) { int q = y + i; q = q < 0 ? 0 : q >= h ? h - 1 : q; v += k[abs(i)] * t[q * w + x]; } a[y * w + x] = v / n; }
	free(k); free(t);
}
static Im warp(Im s, float sigma, float depth, float cap) {
	int w = s.w, h = s.h; float *e = malloc((size_t)4 * w * h); Im o = im(w, h);
	for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) { float m = 0; for (int q = 0; q < 3; q++) {
			float gx = at(&s, x + 1, y - 1)[q] + 2 * at(&s, x + 1, y)[q] + at(&s, x + 1, y + 1)[q] - at(&s, x - 1, y - 1)[q] - 2 * at(&s, x - 1, y)[q] - at(&s, x - 1, y + 1)[q];
			float gy = at(&s, x - 1, y + 1)[q] + 2 * at(&s, x, y + 1)[q] + at(&s, x + 1, y + 1)[q] - at(&s, x - 1, y - 1)[q] - 2 * at(&s, x, y - 1)[q] - at(&s, x + 1, y - 1)[q];
			m += sqrtf(gx * gx + gy * gy) / 8; }
		m /= 3; e[y * w + x] = m > cap ? cap : m; }
	blur1(e, w, h, sigma);
	for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
		int l = x ? x - 1 : 0, r = x < w - 1 ? x + 1 : x, u = y ? y - 1 : 0, d = y < h - 1 ? y + 1 : y;
		float dx = (e[y * w + r] - e[y * w + l]) * depth, dy = (e[d * w + x] - e[u * w + x]) * depth, L = sqrtf(dx * dx + dy * dy), M = 3;
		if (L > M) { dx *= M / L; dy *= M / L; }
		float fx = x - dx, fy = y - dy; int ix = (int)floorf(fx), iy = (int)floorf(fy); fx -= ix; fy -= iy;
		for (int q = 0; q < 3; q++) at(&o, x, y)[q] = (at(&s, ix, iy)[q] * (1 - fx) + at(&s, ix + 1, iy)[q] * fx) * (1 - fy) + (at(&s, ix, iy + 1)[q] * (1 - fx) + at(&s, ix + 1, iy + 1)[q] * fx) * fy;
	}
	free(e); return o;
}
int main(int c, char **v) {
	int w = atoi(v[3]), h = atoi(v[4]), m = atoi(v[5]); float depth = atof(v[6]); int times = atoi(v[7]); float sr = atof(v[8]);
	Im s = im(w, h); FILE *f = fopen(v[1], "rb"); for (int i = 0; i < w * h * 3; i++) s.p[i] = fgetc(f); fclose(f);
	if (sr > 0) s = bilateral(s, .8f, sr);
	Im o = scale(s, m);
	for (int i = 0; i < times; i++) o = warp(o, .55f * m, depth, 40);
	f = fopen(v[2], "wb"); for (int i = 0; i < o.w * o.h * 3; i++) { float q = o.p[i]; fputc(q < 0 ? 0 : q > 255 ? 255 : (int)(q + .5f), f); } fclose(f); return 0;
}

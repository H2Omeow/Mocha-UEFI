/* Cut the figure out of the enlarged piece: everything blue is background, the soft rim gets an alpha. raw RGB in, raw RGBA out */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
static int w, h, M; static unsigned char *s, *bg, *seen; static int *st;
#define P(x, y) (s + 3 * ((y) * w + (x)))
static float X0 = 930, Y0 = 14;
static unsigned char *ear;
static int isbg(int x, int y) {
	unsigned char *p = P(x, y); int r = p[0], b = p[2]; float X = X0 + (x + .5f) / M, Y = Y0 + (y + .5f) / M;
	if (Y < 44 && X > 1152) return 1;                       /* the buttons of the window */
	if (X < 957.5f && Y < 115) return 1;                    /* the heart */
	if (Y < 44.6f) return ear[y * w + x] < 128;             /* dark on dark: the outline was drawn by hand */
	return b > 138 && b - r > 88;
}
int main(int c, char **v) {
	w = atoi(v[3]); h = atoi(v[4]); M = atoi(v[5]); int n = w * h; s = malloc(n * 3); bg = calloc(n, 1); seen = calloc(n, 1); st = malloc(n * 4 + 4);
	FILE *f = fopen(v[1], "rb"); if (fread(s, 3, n, f) != (size_t)n) return 1; fclose(f);
	ear = malloc(n); f = fopen(v[6], "rb"); if (fread(ear, 1, n, f) != (size_t)n) return 1; fclose(f);
	/* below row e the picture is cut by the edge of the banner: continue row e, the sleeves come back at the end */
	int e0 = (int)((177.8f - Y0) * M); unsigned char *org = malloc(n * 3); memcpy(org, s, n * 3);
	for (int y = e0 + 1; y < h; y++) memcpy(P(0, y), P(0, e0), w * 3);
	for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) bg[y * w + x] = isbg(x, y);
	/* small islands change sides: a blue glint in the hair, a dark speck in the sky */
	for (int i = 0; i < n; i++) if (!seen[i]) { int k = 0, e = 0, t = bg[i]; st[e++] = i; seen[i] = 1;
		while (k < e) { int q = st[k++], x = q % w, y = q / w; int nb[4] = {x ? q - 1 : -1, x < w - 1 ? q + 1 : -1, y ? q - w : -1, y < h - 1 ? q + w : -1};
			for (int j = 0; j < 4; j++) if (nb[j] >= 0 && !seen[nb[j]] && bg[nb[j]] == t) seen[nb[j]] = 1, st[e++] = nb[j]; }
		if (e < (t ? 10 : 60) * M * M) for (k = 0; k < e; k++) bg[st[k]] = !t; }
	unsigned char *o = calloc(n, 4); int R = (int)(1.25f * M + .5f), F = 5 * M;
	for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
		int i = y * w + x, near = 0;                    /* how close is the other side? */
		for (int dy = -R; dy <= R && !near; dy++) for (int dx = -R; dx <= R; dx++) { int X = x + dx, Y = y + dy;
			if (dx * dx + dy * dy <= R * R && X >= 0 && Y >= 0 && X < w && Y < h && bg[Y * w + X] != bg[i]) { near = 1; break; } }
		unsigned char *p = P(x, y), *q = o + 4 * i;
		if (!near) { if (!bg[i]) { memcpy(q, p, 3); q[3] = 255; } continue; }
		float B[3] = {0}, W = 0; int dark = 1000, D[3] = {p[0], p[1], p[2]};
		for (int dy = -F; dy <= F; dy++) for (int dx = -F; dx <= F; dx++) { int X = x + dx, Y = y + dy; if (X < 0 || Y < 0 || X >= w || Y >= h) continue;
			unsigned char *t = P(X, Y); int d2 = dx * dx + dy * dy;
			if (bg[Y * w + X]) { /* clearly background: brightest blue counts most */ float g = expf(-d2 / (2.f * M * M * 2)); float l = t[0] + t[1] + t[2]; g *= 1e-4f + l * l * l * l; W += g; for (int k = 0; k < 3; k++) B[k] += g * t[k]; }
			else if (d2 <= (R + M / 2) * (R + M / 2)) { int l = t[0] + t[1] + t[2]; int bright = p[0] > 110 && !bg[i]; if (bright ? 0 : l < dark) dark = l, D[0] = t[0], D[1] = t[1], D[2] = t[2]; } }
		if (W > 0) for (int k = 0; k < 3; k++) B[k] /= W;
		if (Y0 + (y + .5f) / M < 44.6f) { for (int k = 0; k < 3; k++) q[k] = ear[i] > 250 ? p[k] : D[k]; q[3] = ear[i]; continue; }
		float a = 0, L = 0; for (int k = 0; k < 3; k++) { a += (p[k] - B[k]) * (D[k] - B[k]); L += (D[k] - B[k]) * (D[k] - B[k]); }
		a = L > 60 ? a / L : bg[i] ? 0 : 1; a = (a - .06f) / .88f; a = a < 0 ? 0 : a > 1 ? 1 : a;
		if (!bg[i] && a < .35f) a = .35f;
		for (int k = 0; k < 3; k++) { float u = a > .02f ? (p[k] - (1 - a) * B[k]) / a : D[k]; float m = a; u = u * m + D[k] * (1 - m); q[k] = u < 0 ? 0 : u > 255 ? 255 : (int)(u + .5f); }
		q[3] = (int)(a * 255 + .5f);
	}
	for (int y = e0 + 1; y < h; y++) for (int x = 0; x < w; x++) { unsigned char *q = o + 4 * (y * w + x), *t = org + 3 * (y * w + x); float Y = Y0 + (y + .5f) / M; int l = t[0];
		if (Y > 180.6f) memset(q, 0, 4);
		if (l > 96 && Y > 179.9f) { int a = (l - 96) * 6; memcpy(q, t, 3); if (a > 255) a = 255; if (a < q[3]) a = q[3]; q[3] = a; } }
	f = fopen(v[2], "wb"); fwrite(o, 4, n, f); fclose(f); return 0;
}

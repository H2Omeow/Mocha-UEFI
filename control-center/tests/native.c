#define _GNU_SOURCE
/* The painter and the pages as a Linux program, to see where the time goes (perf) and what the ARM build does (qemu-arm):
 * native FONT.ttc BOLD.ttc GIRL.rgba W H PAGE STATE [OUT.bmp]. Letters come from FreeType here; everything else is the program's own. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <signal.h>
#include <sys/time.h>
#include <ucontext.h>
#include <ft2build.h>
#include FT_FREETYPE_H
#include FT_OUTLINE_H
#include "../src/draw.h"
#include "../src/model.h"
#include "../src/icons.h"

static FT_Face face[2];
static Image pic;
void *grab(u64 n) { return calloc(1, n); }
void drop(void *p) { free(p); }
#include <pthread.h>
static void (*team_work)(int);
static void *member(void *who) { team_work((int)(long)who); return 0; }
void together(void (*work)(int)) {                              /* CORES_USED=1 for counting, 4 for looking whether it still fits together */
	static int n;
	pthread_t t[CORES];
	long i;
	if (!n) n = getenv("CORES_USED") ? atoi(getenv("CORES_USED")) : 1;
	team_work = work;
	for (i = 1; i < n; ++i) pthread_create(t + i, 0, member, (void *)i);
	work(0);
	for (i = 1; i < n; ++i) pthread_join(t[i], 0);
}
const Image *girl(void) { return &pic; }
static int told[2];
void present(int a, int b, int c, int d) { ++told[0]; told[1] += (c - a) * (d - b); }
void act(int what, int arg) { (void)what; (void)arg; }
W *copy_text(W *d, const W *s, int max) { W *r = d; while (--max && *s) *d++ = *s++; *d = 0; return r; }
typedef struct { float *xy; u8 *kind; int n; } Out;
static void put(Out *o, const FT_Vector *p, int k) { o->xy[2 * o->n] = (float)p->x / 2048 / 64; o->xy[2 * o->n + 1] = -(float)p->y / 2048 / 64; o->kind[o->n++] = (u8)k; }
static int f_move(const FT_Vector *a, void *u) { put(u, a, 0); return 0; }
static int f_line(const FT_Vector *a, void *u) { put(u, a, 1); return 0; }
static int f_conic(const FT_Vector *a, const FT_Vector *b, void *u) { put(u, a, 2); put(u, b, 3); return 0; }
static int f_cubic(const FT_Vector *a, const FT_Vector *b, const FT_Vector *c, void *u) { (void)a; (void)b; put(u, c, 1); return 0; }
int outline(int font, W c, float *advance, float *xy, u8 *kind, int max) {
	static const FT_Outline_Funcs f = {f_move, f_line, f_conic, f_cubic, 0, 0};
	FT_Face a = face[font == BOLD];
	Out o = {xy, kind, 0};
	(void)max;
	if (FT_Load_Char(a, c, FT_LOAD_NO_HINTING | FT_LOAD_NO_BITMAP)) return 0;
	*advance = (float)a->glyph->advance.x / 64 / 2048;
	FT_Outline_Decompose(&a->glyph->outline, &f, &o);
	return o.n;
}
#include "numbers.h"
/* where it is, a thousand times a second: written as addresses to the file named in SAMPLES */
static void *at[200000];
static int ats;
static void sample(int s, siginfo_t *i, void *u) {
	(void)s; (void)i;
#ifdef __x86_64__
	if (ats < 200000) at[ats++] = (void *)((ucontext_t *)u)->uc_mcontext.gregs[REG_RIP];
#else
	(void)u;
#endif
}
static void sampling(int on) {
	struct sigaction s = {.sa_sigaction = sample, .sa_flags = SA_SIGINFO | SA_RESTART};
	struct itimerval t = {{0, on ? 1000 : 0}, {0, on ? 1000 : 0}};
	if (!getenv("SAMPLES")) return;
	sigaction(SIGPROF, &s, 0);
	setitimer(ITIMER_PROF, &t, 0);
	if (!on) { FILE *f = fopen(getenv("SAMPLES"), "w"); int i; for (i = 0; i < ats; ++i) fprintf(f, "%p\n", at[i]); fclose(f); }
}
static double ms(void) { struct timespec t; clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t); return (double)t.tv_sec * 1e3 + (double)t.tv_nsec / 1e6; }
static int far_apart(u32 a, u32 b) {                             /* a rounding more or less does not count */
	int i, d, worst = 0;
	for (i = 0; i < 24; i += 8) { d = (int)(a >> i & 255) - (int)(b >> i & 255); d = d < 0 ? -d : d; worst = d > worst ? d : worst; }
	return worst > 2;
}
/* what was repainted in pieces has to look like one painted as a whole; 1 if not */
static int differs(const char *after) {
	size_t size = 4 * (size_t)canvas.w * (size_t)canvas.h, k;
	u32 *piecewise = malloc(size);
	int x0 = canvas.w, y0 = canvas.h, x1 = 0, y1 = 0, bad = 0;
	memcpy(piecewise, canvas.px, size);
	ui_update(1);
	for (k = 0; k < size / 4; ++k)
		if (far_apart(piecewise[k], canvas.px[k])) {
			int x = (int)(k % (size_t)canvas.w), y = (int)(k / (size_t)canvas.w);
			++bad;
			x0 = x < x0 ? x : x0; x1 = x > x1 ? x : x1; y0 = y < y0 ? y : y0; y1 = y > y1 ? y : y1;
		}
	if (bad) printf("  DIFFERENT from a whole repaint after %s: %d pixels in %d,%d - %d,%d\n", after, bad, x0, y0, x1, y1);
	if (bad && getenv("KEEP")) memcpy(canvas.px, piecewise, size);
	free(piecewise);
	return bad != 0;
}
/* one thing after the other, as in use, each compared; returns how many were wrong */
static int steps(void) {
	static const struct { const char *name; int what, a, b; } todo[] = {
		{"new numbers", 0, 0, 0}, {"scrolling down", 1, -120, 0}, {"scrolling on", 1, -240, 0}, {"new numbers, scrolled", 0, 0, 0}, {"the mouse over it", 2, 600, 400},
		{"the mouse elsewhere", 2, 1100, 330}, {"a message", 3, 0, 0}, {"scrolling under the message", 1, 180, 0}, {"the message gone", 4, 0, 0}, {"a question", 5, 0, 0},
		{"new numbers under the question", 0, 0, 0}, {"another size under the question", 7, 4, 0}, {"the question closed", 6, 0, 0}, {"the size back", 7, 0, 0}, {"scrolling to the end", 1, -2000, 0}, {"scrolling to the top", 1, 4000, 0}, {"new numbers, again", 0, 0, 0},
	};
	float s = (float)canvas.w / (canvas.w < canvas.h * 1.05f ? 900 : 1280);
	double t, scrolling = 0, all = 0;
	int i, k, bad = 0, scrolls = 0;
	for (i = 0; i < (int)(sizeof(todo) / sizeof(*todo)); ++i) {
		t = ms();
		switch (todo[i].what) {
		case 0:
			m.use = .3f + .02f * (float)i; m.cpu_hist[HIST - 1] = .3f + .03f * (float)i; m.gpu_hist[HIST - 1] = .1f; m.ram_used += 9 << 20; m.proc[1].bytes += 7 << 20; m.percent -= m.percent > 0;
			ui_update(0);
			break;
		case 1: ui_wheel(todo[i].a); break;
		case 2: ui_pointer(P_MOVE, (int)((float)todo[i].a * s), (int)((float)todo[i].b * s)); break;
		case 3: ui_toast(L"\x5df2\x7ecf\x653e\x5230\x684c\x9762"); break;
		case 4: for (k = 0; k < 60; ++k) ui_tick(); break;
		case 5: ui_ask(L"\x7ed3\x675f notepad.exe\xff1f", L"\x6ca1\x6709\x4fdd\x5b58\x7684\x5185\x5bb9\x4f1a\x4e22\x5931\x3002", L"\x7ed3\x675f", 0, 0); break;
		case 6: ui_key(K_BACK); break;
		case 7: if (m.sizes > todo[i].a) { m.wide = m.size[todo[i].a].small; m.high = m.size[todo[i].a].large; } ui_update(0); break;
		}
		t = ms() - t;
		all += t;
		if (todo[i].what == 1) { scrolling += t; ++scrolls; }
		bad += differs(todo[i].name);
	}
	printf("page %d %dx%d: %d steps, %d wrong; scrolling once %.1f ms\n", page, canvas.w, canvas.h, i, bad, scrolling / scrolls);
	return bad;
}
int main(int n, char **a) {
	FT_Library l;
	FILE *f;
	int w = atoi(a[4]), h = atoi(a[5]), state = atoi(a[7]), i, again = getenv("AGAIN") ? atoi(getenv("AGAIN")) : 1;
	const char *what = getenv("WHAT") ? getenv("WHAT") : "all";
	double t0, t1, t2, t3;
	FT_Init_FreeType(&l);
	if (FT_New_Face(l, a[1], 1, face) || FT_New_Face(l, a[2], 1, face + 1)) return 1;
	FT_Set_Pixel_Sizes(face[0], 2048, 2048);
	FT_Set_Pixel_Sizes(face[1], 2048, 2048);
	pic.w = 774; pic.h = 471; pic.px = malloc(4 * 774 * 471);
	f = fopen(a[3], "rb");
	if (!f || fread(pic.px, 4, 774 * 471, f) != 774 * 471) return 1;
	fclose(f);
	page = atoi(a[6]);
	numbers(state);
	canvas.w = w; canvas.h = h; canvas.px = calloc(4, (size_t)w * (size_t)h);
	if (again > 1 && strstr(what, "scene")) sampling(1);
	t0 = ms();
	for (i = 0; i < (strstr(what, "scene") ? again : 1); ++i) ui_size(w, h);
	t1 = ms();
	if (again > 1 && strstr(what, "scene")) sampling(0);
	if (again > 1 && strstr(what, "page")) { ui_update(1); t1 = ms(); sampling(1); }
	for (i = 0; i < (strstr(what, "page") ? again : 1); ++i) ui_update(1);
	t2 = ms();
	if (again > 1 && strstr(what, "page")) sampling(0);
	if (again > 1 && strstr(what, "tick")) sampling(1);
	for (i = 0; i < (strstr(what, "tick") ? again : 1); ++i) {
		m.use = .30f + .01f * (float)(i % 7); m.cpu_hist[HIST - 1] = .33f + .01f * (float)(i % 5); m.gpu_hist[HIST - 1] = .1f + .01f * (float)(i % 5); m.ram_used += 1 << 20;
		told[0] = told[1] = 0;
		ui_update(0);
	}
	t3 = ms();
	if (again > 1 && strstr(what, "tick")) sampling(0);
	printf("page %d %dx%d: background %.1f ms, page %.1f ms, tick %.1f ms (%d pieces, %d pixels)\n", page, w, h, t1 - t0, t2 - t1, t3 - t2, told[0], told[1]);
	if (!differs("three new numbers")) printf("  same as a whole repaint\n");
	if (strstr(what, "steps") && steps()) return 2;
	if (n > 8) {
		unsigned head[13] = {0};
		f = fopen(a[8], "wb");
		fwrite("BM", 2, 1, f);
		head[0] = 54 + 4u * (unsigned)w * (unsigned)h; head[2] = 54; head[3] = 40; head[4] = (unsigned)w; head[5] = (unsigned)-h; head[6] = 1 | 32 << 16;
		fwrite(head, 52, 1, f);
		fwrite(canvas.px, 4, (size_t)w * (size_t)h, f);
		fclose(f);
	}
	return 0;
}

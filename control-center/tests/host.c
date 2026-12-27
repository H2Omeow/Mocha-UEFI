/* Just enough of Windows to run an ARM32 test program (shot.exe) on this computer through qemu-arm, one program, no machine:
 *   qemu-arm host PROGRAM.exe LETTERS.bin CORES ARGUMENTS...
 * It loads the real .exe, gives it the few functions it asks for, and starts it. LETTERS.bin holds the glyph outlines that letters.exe
 * wrote under Wine, so both sides draw from the same shapes. A function that is missing here ends the run and is named. */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long long u64;
#define PCS __attribute__((pcs("aapcs-vfp")))

static int sys(int n, int a, int b, int c, int d, int e, int f) {
	register int r7 __asm__("r7") = n, r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c, r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f;
	__asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5) : "memory", "cc");
	return r0;
}
static void quit(int code) { for (;;) sys(248, code, 0, 0, 0, 0, 0); }
static void tell(const char *s) { int n = 0; while (s[n]) ++n; sys(4, 2, (int)s, n, 0, 0, 0); }
static int same(const char *a, const char *b) { while (*a && *a == *b) ++a, ++b; return *a == *b; }
void *memcpy(void *d, const void *s, u32 n) { u8 *p = d; const u8 *q = s; while (n--) { *p++ = *q++; __asm__ volatile(""); } return d; }
void *memset(void *d, int c, u32 n) { u8 *p = d; while (n--) { *p++ = (u8)c; __asm__ volatile(""); } return d; }
static void *pages(u32 at, u32 n) {                              /* zeroed; read, write, run */
	int r = sys(192, (int)at, (int)n, 7, at ? 0x32 : 0x22, -1, 0);
	if ((u32)r > 0xfffff000u) { tell("no memory\n"); quit(90); }
	return (void *)r;
}
static u8 *whole(const char *name, u32 *size) {
	int f = sys(5, (int)name, 0, 0, 0, 0, 0), r;
	u32 n = 0;
	u8 *p;
	if (f < 0) { tell("cannot open "); tell(name); tell("\n"); quit(91); }
	n = (u32)sys(19, f, 0, 2, 0, 0, 0);
	sys(19, f, 0, 0, 0, 0, 0);
	p = pages(0, n + 1);
	for (*size = 0; *size < n; *size += (u32)r)
		if ((r = sys(3, f, (int)(p + *size), (int)(n - *size), 0, 0, 0)) <= 0) quit(92);
	return p;
}

static u16 command[4096];
static u8 *letters;
static u32 letters_size, cores;

/* ---- the functions ---- */
static void *heap(void) { return (void *)1; }
static void *heap_alloc(void *h, u32 flags, u32 n) { u32 *p = pages(0, n + 8192); (void)h; (void)flags; p[0] = n + 8192; return (u8 *)p + 4096 + ((-n) & 8 /* only 8-aligned, as on Windows */); }
static int heap_free(void *h, u32 f, void *p) { u32 *q = (u32 *)((((u32)p) & ~4095u) - 4096); (void)h; (void)f; sys(91, (int)q, (int)q[0], 0, 0, 0, 0); return 1; }
static void info(u32 *s) { memset(s, 0, 36); s[1] = 4096; s[5] = cores; }
static u16 *command_line(void) { return command; }
static void leave(u32 c) { quit((int)c); }
static void *create(const u16 *w, u32 access, u32 share, void *sec, u32 how, u32 attr, void *t) {
	char name[300];
	int i;
	(void)access; (void)share; (void)sec; (void)how; (void)attr; (void)t;
	for (i = 0; w[i] && i < 299; ++i) name[i] = (char)w[i];
	name[i] = 0;
	return (void *)sys(5, (int)name, 01101, 0644, 0, 0, 0);
}
static int write_file(void *h, const u8 *p, u32 n, u32 *done, void *o) {
	int r = 0;
	(void)o;
	for (*done = 0; *done < n; *done += (u32)r)
		if ((r = sys(4, (int)h, (int)(p + *done), (int)(n - *done), 0, 0, 0)) <= 0) return 0;
	return 1;
}
static int close_it(void *h) { if ((u32)h > 2 && (u32)h < 1000) sys(6, (int)h, 0, 0, 0, 0, 0); return 1; }
static void *std(u32 which) { (void)which; return (void *)1; }
static int tick(u64 *t) { u32 v[2]; sys(263, 1, (int)v, 0, 0, 0, 0); *t = (u64)v[0] * 1000000 + v[1] / 1000u; return 1; }
static int per_second(u64 *t) { *t = 1000000; return 1; }
static u64 ticks(void) { u32 v[2]; sys(263, 1, (int)v, 0, 0, 0, 0); return (u64)v[0] * 1000 + v[1] / 1000000u; }

/* events and threads: an event is a word that a waiter turns from 1 to 0 */
static int events[64], event_count;
static void *event(void *s, int manual, int on, const u16 *n) { (void)s; (void)manual; (void)n; events[event_count] = on; return events + event_count++; }
static int set_event(int *e) { __atomic_store_n(e, 1, __ATOMIC_SEQ_CST); sys(240, (int)e, 1, 1, 0, 0, 0); return 1; }
static u32 wait_for(int *e, u32 time) { (void)time; while (!__atomic_exchange_n(e, 0, __ATOMIC_SEQ_CST)) sys(240, (int)e, 0, 0, 0, 0, 0); return 0; }
static void *thread(void *s, u32 stack, u32 (*f)(void *), void *a, u32 flags, u32 *id) {
	u32 *top = (u32 *)((u8 *)pages(0, 1 << 20) + (1 << 20) - 64);
	register int r0 __asm__("r0") = 0x50f00 | 0x40000, r1 __asm__("r1") = (int)top, r2 __asm__("r2") = 0, r3 __asm__("r3") = 0, r4 __asm__("r4") = 0, r7 __asm__("r7") = 120;
	(void)s; (void)stack; (void)flags; (void)id;
	top[0] = (u32)f;
	top[1] = (u32)a;
	__asm__ volatile("svc #0\n cmp r0, #0\n bne 1f\n ldr r1, [sp]\n ldr r0, [sp, #4]\n blx r1\n mov r0, #0\n mov r7, #1\n svc #0\n1:" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r7) : "memory", "cc", "lr", "r12");
	return r0 < 0 ? 0 : (void *)2000;
}

/* fonts: 1 regular, 2 bold */
static u32 font;
static void *dc(void *h) { (void)h; return (void *)1; }
static void *new_font(int h, int w, int e, int o, int weight, u32 a, u32 b, u32 c, u32 d, u32 f, u32 g, u32 i, u32 j, const u16 *n) {
	(void)h; (void)w; (void)e; (void)o; (void)a; (void)b; (void)c; (void)d; (void)f; (void)g; (void)i; (void)j; (void)n;
	return (void *)(weight > 500 ? 2 : 1);
}
static void *choose(void *d, void *what) { (void)d; font = (u32)what; return 0; }
static u32 glyph(void *d, u32 c, u32 form, u8 *metrics, u32 room, void *to, const void *turn) {
	u32 at = 0;
	(void)d; (void)form; (void)turn;
	while (at + 12 <= letters_size) {                       /* u16 font, u16 letter, u32 dx, u32 bytes, the outline */
		const u32 *p = (const u32 *)(letters + at);
		u32 n = p[2] == ~0u ? 0 : p[2];
		if (p[0] == (font | c << 16)) {
			*(short *)(metrics + 16) = (short)p[1];
			if (p[2] != ~0u && to) { if (room < n) return ~0u; memcpy(to, p + 3, n); }
			return p[2];
		}
		at += 12 + n;
	}
	tell("a letter is not in the file\n");
	return ~0u;
}
static void *library(const u16 *n, void *h, u32 f) { (void)n; (void)h; (void)f; return (void *)1; }
static void *find(const char *name);
static void *address(void *h, const char *name) { (void)h; return find(name); }

static const struct { const char *name; void *f; } known[] = {
	{"GetProcessHeap", heap}, {"HeapAlloc", heap_alloc}, {"HeapFree", heap_free}, {"GetSystemInfo", info}, {"GetCommandLineW", command_line}, {"ExitProcess", leave},
	{"CreateFileW", create}, {"WriteFile", write_file}, {"CloseHandle", close_it}, {"GetStdHandle", std}, {"QueryPerformanceCounter", tick}, {"QueryPerformanceFrequency", per_second},
	{"GetTickCount64", ticks}, {"CreateEventW", event}, {"SetEvent", set_event}, {"WaitForSingleObject", wait_for}, {"CreateThread", thread}, {"CreateCompatibleDC", dc},
	{"CreateFontW", new_font}, {"SelectObject", choose}, {"GetGlyphOutlineW", glyph}, {"LoadLibraryExW", library}, {"GetModuleHandleW", library}, {"GetProcAddress", address},
};
static void *find(const char *name) {
	u32 i;
	for (i = 0; i < sizeof(known) / sizeof(*known); ++i) if (same(known[i].name, name)) return known[i].f;
	return 0;
}
static const char *asked;
static void missing(void) { tell("a function that is not here was called\n"); (void)asked; quit(93); }

__attribute__((used)) static void begin(u32 *sp) {
	int n = (int)sp[0], i, k = 0;
	char **a = (char **)(sp + 1);
	u32 size, base;
	u8 *raw, *pe, *sect, *image;
	if (n < 4) quit(94);
	raw = whole(a[1], &size);
	letters = whole(a[2], &letters_size);
	cores = (u32)(a[3][0] - '0');
	for (i = 1; i < n; ++i) {                               /* its command line: the name, then what follows */
		const char *s = a[i];
		if (i == 2 || i == 3) continue;
		if (i > 1) command[k++] = ' ';
		else s = "shot";
		while (*s) command[k++] = (u8)*s++;
	}
	pe = raw + *(u32 *)(raw + 60);
	base = *(u32 *)(pe + 24 + 28);
	if (*(u16 *)(pe + 4) != 0x1c4) { tell("not an ARM32 program\n"); quit(95); }
	image = pages(base, *(u32 *)(pe + 24 + 56));
	sect = pe + 24 + *(u16 *)(pe + 20);
	for (i = 0; i < *(u16 *)(pe + 6); ++i, sect += 40) {
		u32 want = *(u32 *)(sect + 8), have = *(u32 *)(sect + 16);
		memcpy(image + *(u32 *)(sect + 12), raw + *(u32 *)(sect + 20), have < want ? have : want);
	}
	for (sect = image + *(u32 *)(pe + 24 + 96 + 8); *(u32 *)(sect + 12); sect += 20) {
		u32 *names = (u32 *)(image + *(u32 *)sect), *to = (u32 *)(image + *(u32 *)(sect + 16));
		for (; *names; ++names, ++to) { void *f = find((const char *)(image + *names + 2)); *to = (u32)(f ? f : (void *)missing); }
	}
	sys(0xf0002, (int)image, (int)(image + *(u32 *)(pe + 24 + 56)), 0, 0, 0, 0);
	((void (*)(void))(base + *(u32 *)(pe + 24 + 16)))();
	quit(0);
}
__attribute__((naked, used)) void _start(void) { __asm__("mov r0, sp\n bic sp, sp, #7\n b begin"); }

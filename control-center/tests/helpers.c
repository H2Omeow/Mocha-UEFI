/* The functions that arm.S, arm.c and sys.c hand to the compiler, tried with awkward numbers (on ARM32 through host.c; 64-bit as a control). */
#include "../src/win.h"
#include "../src/model.h"
void *memmove(void *d, const void *s, UP n);
static int bad, tried;
static void out(const W *s) { u32 n = 0, w; char b[200]; while (s[n]) { b[n] = (char)s[n]; ++n; } WriteFile(((H(*)(u32))entry(L"kernel32.dll", "GetStdHandle"))((u32)-11), b, n, &w, 0); }
static void ok(int fine, const W *what, u32 at) { W t[200]; ++tried; if (!fine && ++bad < 20) { say(t, 200, L"FAIL %s %x\n", what, at); out(t); } }
static u64 seed = 88172645463325252ull;
static u64 any(void) { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return seed; }
static __attribute__((noinline)) u32 deep_stack(u32 n) { volatile u8 room[70000]; u32 i, t = 0; for (i = 0; i < sizeof(room); i += 997) room[i] = (u8)(i + n); for (i = 0; i < sizeof(room); i += 997) t += room[i]; return t; }
void start(void) {
	static u8 a[600], b[600];
	W t[100];
	u32 i, k;
	for (i = 0; i < 20000; ++i) {
		volatile u64 n = any() >> (i % 61), v = (any() >> ((i * 7) % 63)) | 1;
		volatile i64 sn = (i64)n, sv = (i64)v;
		u64 q = n / v, r = n % v;
		i64 sq, sr;
		volatile u32 n32 = (u32)n, v32 = (u32)v | 1;
		volatile int m32 = (int)n32, w32 = (int)v32;
		ok(q * v + r == n && r < v, L"unsigned 64", i);
		if (i & 1) sn = -sn;
		if (i & 2) sv = -sv;
		sq = sn / sv; sr = sn % sv;
		ok(sq * sv + sr == sn && (sr < 0 ? -sr : sr) < (sv < 0 ? -sv : sv) && (!sr || (sr < 0) == (sn < 0)), L"signed 64", i);
		ok(n32 / v32 * v32 + n32 % v32 == n32 && n32 % v32 < v32, L"unsigned 32", i);
		if (w32 != -1) ok(m32 / w32 * w32 + m32 % w32 == m32, L"signed 32", i);
		{
			volatile double d = (double)(n >> 12);          /* 52 bits: must come back exactly */
			volatile double e = (double)(i & 1 ? -(i64)(n >> 12) : (i64)(n >> 12));
			volatile float f = (float)(n >> 41);
			ok((u64)d == n >> 12, L"to double and back", i);
			ok((i64)e == (i & 1 ? -(i64)(n >> 12) : (i64)(n >> 12)), L"signed to double and back", i);
			ok((u64)f == n >> 41 && (i64)f == (i64)(n >> 41), L"to float and back", i);
		}
	}
	for (i = 0; i < 3000; ++i) {
		u32 from = (u32)any() % 90, to = (u32)any() % 90, n = (u32)any() % 400;
		volatile UP size = n;
		for (k = 0; k < 600; ++k) a[k] = b[k] = (u8)any();
		memmove(a + to, a + from, size);
		for (k = 0; k < 600; ++k) if (a[k] != (k >= to && k < to + n ? b[k - to + from] : b[k])) break;
		ok(k == 600, L"moving memory", i);
		memset(a + to, (int)i, size);
		for (k = 0; k < n; ++k) if (a[to + k] != (u8)i) break;
		ok(k == n, L"filling memory", i);
	}
	ok(deep_stack(3) == deep_stack(3 + 256), L"a large stack frame", 0);
	say(t, 100, L"%d tried, %d wrong\n", tried, bad);
	out(t);
	ExitProcess(bad != 0);
}

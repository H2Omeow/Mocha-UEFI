/* cputest: asks mochacpu.sys for temperatures and speed, and lets all processors work meanwhile.
 *
 *   cputest          one answer
 *   cputest test     20 s of rest, 120 s with every processor busy, 60 s of rest. Each test says OK or NOT; the exit code is 1 with a NOT
 *   cputest hold     no test: keeps the screen on for ten minutes
 *   cputest ... log  writes everything to result.txt in the current folder as well, each line at once to the disk; the lines with the
 *                    registers then go only there
 *
 * The work stops at 80 degrees, long before anything can be harmed: Android begins to slow down at 73 or 84, by the board. Its
 * results are compared with the first one, so a processor that calculates wrongly is noticed. */
#include <ntddk.h>
#include <windef.h>
#include "mocha_cpu_abi.h"

__declspec(dllimport) HANDLE __stdcall GetStdHandle(ULONG);
__declspec(dllimport) int __stdcall WriteFile(HANDLE, const void *, ULONG, ULONG *, void *);
__declspec(dllimport) HANDLE __stdcall CreateFileW(const WCHAR *, ULONG, ULONG, void *, ULONG, ULONG, HANDLE);
__declspec(dllimport) int __stdcall DeviceIoControl(HANDLE, ULONG, void *, ULONG, void *, ULONG, ULONG *, void *);
__declspec(dllimport) ULONG __stdcall GetLastError(void);
__declspec(dllimport) void __stdcall ExitProcess(unsigned);
__declspec(dllimport) void __stdcall Sleep(ULONG);
__declspec(dllimport) ULONG __stdcall GetTickCount(void);
__declspec(dllimport) ULONG __stdcall SetThreadExecutionState(ULONG);
__declspec(dllimport) const WCHAR *__stdcall GetCommandLineW(void);
__declspec(dllimport) HANDLE __stdcall CreateThread(void *, SIZE_T, ULONG(__stdcall *)(void *), void *, ULONG, ULONG *);

#define NOBODY ((HANDLE)(LONG_PTR)-1)
#define TOO_HOT 80000
#define REST_S 20
#define WORK_S 120
#define COOL_S 60
#define EVERY_S 10
#define THREADS 4

typedef struct mocha_cpu_reading reading;

static HANDLE out, record, driver;
static ULONG failed;
static volatile LONG working, rounds, wrong;
static ULONG expected;

void *memset(void *d, int c, size_t n) { volatile unsigned char *p = d; while (n--) *p++ = (unsigned char)c; return d; }

/* ------------------------------------------------------------------ text */

static char line[400];
static ULONG at;
static int only_file;			/* lines of numbers that need no place in the window */

static void put(const char *s) { while (*s && at < sizeof(line) - 2) line[at++] = *s++; }

static void put_number(ULONG v, int least)
{
	char d[12];
	int n = 0;

	do
		d[n++] = (char)('0' + v % 10);
	while (v /= 10);
	while (least-- > n)
		put(" ");
	while (n && at < sizeof(line) - 2)
		line[at++] = d[--n];
}

static void put_hex(ULONG v)
{
	int k;

	for (k = 28; k >= 0 && at < sizeof(line) - 2; k -= 4)
		line[at++] = "0123456789abcdef"[v >> k & 15];
}

/* 1/1000 degree, as 41.5 */
static void put_degrees(int t)
{
	const ULONG v = (ULONG)(t < 0 ? -t : t);

	put(t < 0 ? "-" : "");
	put_number(v / 1000, t < 0 ? 2 : 3);
	put(".");
	put_number(v % 1000 / 100, 1);
}

static void end_line(void)
{
	ULONG wrote;

	line[at++] = '\r';
	line[at++] = '\n';
	if (!only_file || !record)
		WriteFile(out, line, at, &wrote, 0);
	if (record)
		WriteFile(record, line, at, &wrote, 0);
	at = 0;
}

static void say(const char *s) { put(s); end_line(); }

static void words(const char *name, const unsigned int *v, int n)
{
	int i;

	put(name);
	for (i = 0; i < n; ++i) {
		put(" ");
		put_hex(v[i]);
	}
	end_line();
}

static void test(const char *what, int good)
{
	failed += !good;
	put(good ? "OK   " : "NOT  ");
	say(what);
}

/* ------------------------------------------------------------------ driver */

static int ask(reading *r)
{
	ULONG got = 0;

	memset(r, 0, sizeof(*r));
	if (!DeviceIoControl(driver, MOCHA_CPU_READ, 0, 0, r, sizeof(*r), &got, 0)) {
		put("the driver does not answer, error ");
		put_number(GetLastError(), 1);
		end_line();
		return 0;
	}
	return got == sizeof(*r) && r->version == MOCHA_CPU_VERSION;
}

static int warmest(const reading *r)
{
	int i, t = -1000000;

	for (i = MOCHA_CPU0; i <= MOCHA_CPU3; ++i)
		if ((r->valid >> i & 1) && r->sensor[i] > t)
			t = r->sensor[i];
	return t;
}

static int coldest(const reading *r)
{
	int i, t = 1000000;

	for (i = MOCHA_CPU0; i <= MOCHA_CPU3; ++i)
		if ((r->valid >> i & 1) && r->sensor[i] < t)
			t = r->sensor[i];
	return t;
}

static void show(const reading *r, ULONG seconds, const char *what)
{
	ULONG i;

	put_number(seconds, 3);
	put(" s ");
	put(what);
	put(" CPU");
	for (i = MOCHA_CPU0; i <= MOCHA_CPU3; ++i)
		put_degrees(r->sensor[i]);
	put("  GPU");
	put_degrees(r->sensor[MOCHA_GPU]);
	put("  RAM");
	put_degrees(r->sensor[MOCHA_MEM0]);
	put("  PLL");
	put_degrees(r->sensor[MOCHA_PLLX]);
	put("  MHz");
	put_number((r->khz + 500) / 1000, 5);
	put(" counted");
	for (i = 0; i < r->processors; ++i)
		put_number((r->counted_khz[i] + 500) / 1000, 5);
	if (r->rail >= 0) {
		put("  mV");
		put_number(r->rail_mv[1], 5);
	}
	end_line();
}

static void details(const reading *r)
{
	const unsigned int states[] = { (unsigned)r->thermal, (unsigned)r->thermal_at, r->valid, (unsigned)r->clocks, (unsigned)r->counted,
					(unsigned)r->rail };

	only_file = 1;
	words("states ", states, 6);
	words("clocks ", r->clock, MOCHA_CLOCKS);
	words("fuses  ", r->fuse, MOCHA_FUSE_SENSOR);
	words("factory", r->fuse + MOCHA_FUSE_SENSOR, MOCHA_SENSORS);
	words("made   ", r->calibration, MOCHA_SENSORS);
	words("raw    ", r->raw, MOCHA_SENSORS);
	words("zones  ", (const unsigned int *)r->zone, MOCHA_ZONES);
	words("supply ", r->rail_register, 4);
	only_file = 0;
}

/* ------------------------------------------------------------------ work */

/* Whole numbers and floating point, in and out of 16 KB. Always the same result. */
__declspec(noinline) static ULONG work(ULONG *m)
{
	ULONG i, k, x = 0x2545f491;
	double d = 1.0;

	for (k = 0; k < 40; ++k)
		for (i = 0; i < 4096; ++i) {
			x ^= x << 13;
			x ^= x >> 17;
			x ^= x << 5;
			m[i] = (k ? m[i] : i) * 0x9e3779b1u + x;
			d = d * 1.0000001 + (double)(m[i] >> 20) * 0.0009765625;
			if (d > 1000000.0)
				d *= 0.0001;
		}
	for (i = 0; i < 4096; ++i)
		x = (x << 7 | x >> 25) ^ m[i];
	return x + (ULONG)(LONG)(d * 16.0);
}

static ULONG __stdcall busy(void *own)
{
	while (working) {
		if (work(own) != expected)
			InterlockedIncrement(&wrong);
		InterlockedIncrement(&rounds);
	}
	return 0;
}

/* Asks again and again for some seconds. 0: no answer, or too hot where that is a reason to stop. */
static int phase(const char *what, ULONG from, ULONG seconds, reading *r, int *top, int stop)
{
	const ULONG begin = GetTickCount();
	ULONG next = EVERY_S, now;

	do {
		Sleep(500);
		if (!ask(r))
			return 0;
		if (warmest(r) > *top)
			*top = warmest(r);
		now = (GetTickCount() - begin) / 1000;
		if (now >= next || now >= seconds) {
			show(r, from + now, what);
			next = now + EVERY_S;
		}
		if (stop && warmest(r) >= TOO_HOT) {
			show(r, from + now, "HOT ");
			return 0;
		}
	} while (now < seconds);
	return 1;
}

static int same_speed(const reading *r)
{
	ULONG i, good = r->clocks >= 0 && r->counted >= 0 && r->processors == 4;

	for (i = 0; i < r->processors; ++i)
		good &= r->counted_khz[i] > r->khz - r->khz / 50 && r->counted_khz[i] < r->khz + r->khz / 50;
	return (int)good;
}

static void all_tests(void)
{
	static ULONG memory[THREADS][4096];
	static reading first, rest, load, after;
	int top = -1000000, i, fine;

	if (!ask(&first)) {
		test("the driver answers", 0);
		return;
	}
	details(&first);
	test("all eight sensors have a temperature", first.thermal >= 0 && first.valid == 0xff);
	if (first.thermal < 0)
		return;
	show(&first, 0, "rest");
	fine = phase("rest", 0, REST_S, &rest, &top, 1);
	test("at rest every processor has between 10 and 70 degrees", fine && coldest(&rest) >= 10000 && warmest(&rest) <= 70000);
	test("at rest the four differ by less than 15 degrees", fine && warmest(&rest) - coldest(&rest) < 15000);
	test("the clock registers say 1020 MHz", rest.clocks >= 0 && rest.khz == 1020000);
	test("each of four processors counts the same, within 2 %", same_speed(&rest));
	if (!fine)
		return;

	expected = work(memory[0]);
	working = 1;
	for (i = 0; i < THREADS; ++i)
		if (!CreateThread(0, 0, busy, memory[i], 0, 0)) {
			test("four threads", 0);
			break;
		}
	fine = phase("work", REST_S, WORK_S, &load, &top, 1);
	working = 0;
	test("two minutes of work without 80 degrees", fine);
	put("work done: ");
	put_number((ULONG)rounds, 1);
	put(" rounds, wrong: ");
	put_number((ULONG)wrong, 1);
	end_line();
	test("every result was right", rounds > 0 && !wrong);
	test("the work made it warmer, by 2 degrees or more", warmest(&load) >= warmest(&rest) + 2000);
	test("the same speed with all of them at work", same_speed(&load));
	fine = phase("rest", REST_S + WORK_S, COOL_S, &after, &top, 0);
	test("at rest it became cooler again", fine && warmest(&after) < warmest(&load));
	details(&after);
	put("warmest: ");
	put_degrees(top);
	end_line();
	say(first.rail >= 0 ? "supply: read" : "supply: not read (needs the graphics driver with the shared lock)");
}

/* ------------------------------------------------------------------ start */

static int word(const WCHAR *in, const WCHAR *what)
{
	const WCHAR *p;
	int n;

	for (p = in; *p; ++p) {
		for (n = 0; what[n] && p[n] == what[n]; ++n)
			;
		if (!what[n] && (p == in || p[-1] == ' ') && (!p[n] || p[n] == ' '))
			return 1;
	}
	return 0;
}

void start(void)
{
	const WCHAR *line_of_command = GetCommandLineW();
	static reading r;

	out = GetStdHandle((ULONG)-11);
	SetThreadExecutionState(0x80000003);		/* until this ends: system and screen stay on */
	if (word(line_of_command, L"hold")) {
		Sleep(600000);
		ExitProcess(0);
	}
	if (word(line_of_command, L"log")) {
		record = CreateFileW(L"result.txt", FILE_APPEND_DATA, FILE_SHARE_READ, 0, 4 /* a new one if there is none */,
				     0x80000000 /* write through */, 0);
		if (record == NOBODY)
			record = 0;
	}
	driver = CreateFileW(L"\\\\.\\MochaCpu", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, 0, 3 /* only if it exists */, 0, 0);
	if (driver == NOBODY) {
		put("the driver is not there, error ");
		put_number(GetLastError(), 1);
		end_line();
		test("the driver is there", 0);
		ExitProcess(1);
	}
	if (word(line_of_command, L"test")) {
		all_tests();
	} else if (ask(&r)) {
		show(&r, 0, "now ");
		details(&r);
	}
	put(failed ? "NOT ALL GOOD, failed: " : "ALL GOOD, failed: ");
	put_number(failed, 1);
	end_line();
	ExitProcess(failed != 0);
}

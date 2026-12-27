/* cputest: asks mochacpu.sys for temperatures and speed, and tries its higher speeds while all processors work.
 *
 *   cputest          one answer
 *   cputest test     about 26 minutes: rest; one minute of work at 1020 MHz, ten at 1224 and ten at 1428; rest; and a try whether the
 *                    driver goes back by itself when it gets too warm, with a limit just above the temperature at that moment.
 *                    Each test says OK or NOT; the exit code is 1 with a NOT
 *   cputest hold     no test: keeps the screen on for forty minutes
 *   cputest ... log  writes everything to result.txt in the current folder as well, each line at once to the disk; the lines with the
 *                    registers then go only there
 *
 * It ends early when a result is wrong or the driver goes back. However it ends, the driver goes back to 1020 MHz with it. The
 * results of the work are compared with the first one, made at 1020 MHz, so a processor that calculates wrongly is noticed. */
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
#define FIRST_S 60			/* of work at 1020 MHz, to compare with */
#define WORK_S 600
#define COOL_S 60
#define LIMIT_S 180
#define ABOVE 4000			/* the limit for the last try, above the warmest sensor; the driver wants 3000 at least */
#define EVERY_S 20
#define THREADS 4
#define WORDS 262144			/* 1 MB for each thread */

typedef struct mocha_cpu_reading reading;

static HANDLE out, record, driver;
static ULONG failed;
static volatile LONG working, alive, rounds, wrong;
static ULONG begun, warm;			/* the time when the test began; the warmest sensor so far */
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

/* 0: done. Otherwise Windows' number for the error. */
static ULONG set_speed(ULONG mhz, int limit)
{
	struct mocha_cpu_request q;
	ULONG got = 0;

	q.version = MOCHA_CPU_VERSION;
	q.khz = mhz * 1000;
	q.limit = limit;
	return DeviceIoControl(driver, MOCHA_CPU_SET, &q, sizeof(q), 0, 0, &got, 0) ? 0 : GetLastError();
}

static int warmest(const reading *r)
{
	int i, t = -1000000;

	for (i = MOCHA_CPU0; i <= MOCHA_CPU3; ++i)
		if ((r->valid >> i & 1) && r->sensor[i] > t)
			t = r->sensor[i];
	return t;
}

/* Of all eight, as the driver sees it. */
static int hottest(const reading *r)
{
	int i, t = -1000000;

	for (i = 0; i < MOCHA_SENSORS; ++i)
		if (r->sensor[i] > t)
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

	put_number(seconds, 4);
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
	const unsigned int levels[] = { (unsigned)r->level, r->level_at, r->level_khz, r->back, r->changes, (unsigned)r->limit,
					(unsigned)r->hottest, (unsigned)r->trip, r->l2, r->stall_us };

	only_file = 1;
	words("states ", states, 6);
	words("speed  ", levels, 10);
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

typedef unsigned int u4 __attribute__((vector_size(16)));
typedef float f4 __attribute__((vector_size(16)));

/* Whole numbers and floating point in 16 KB, the first cache; the vector unit in 256 KB, the second cache; and 1 MB with wide steps,
 * which is too much for both when four threads do it. Always the same result, whatever was in the memory. */
__declspec(noinline) static ULONG work(ULONG *m)
{
	ULONG i, k, x = 0x2545f491;
	double d = 1.0;
	u4 *const wide = (u4 *)m, v = { 0x2545f491, 0x6c078965, 0x9908b0df, 0x5d588b65 };
	f4 f = { 1.0f, 2.0f, 3.0f, 4.0f };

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

	for (k = 0; k < 2; ++k)
		for (i = 0; i < 16384; ++i) {
			v ^= v << 13;
			v ^= v >> 17;
			v ^= v << 5;
			wide[i] = k ? wide[i] * 0x9e3779b1u + v : v + (unsigned)i;
			f = f * 0.9990234375f + __builtin_convertvector(wide[i] >> 20, f4) * 0.0009765625f;
		}
	for (i = 0; i < 65536; i += 16)
		wide[i] = v + (unsigned)i;
	for (i = 0; i < 65536; i += 16)
		v = (v << 7 | v >> 25) ^ wide[i];
	for (i = 0; i < 16384; ++i)
		v = (v << 7 | v >> 25) ^ wide[i];
	for (i = 0; i < 4; ++i)
		x = (x << 7 | x >> 25) ^ v[i] ^ (ULONG)(LONG)(f[i] * 16.0f);
	return x + (ULONG)(LONG)(d * 16.0);
}

static ULONG __stdcall busy(void *own)
{
	while (working) {
		if (work(own) != expected)
			InterlockedIncrement(&wrong);
		InterlockedIncrement(&rounds);
	}
	InterlockedDecrement(&alive);
	return 0;
}

static ULONG since(ULONG then) { return (GetTickCount() - then) / 1000; }

/* Why the driver went back; MOCHA_BACK_... */
static const char *reason(unsigned int back)
{
	static const char *const names[] = { "nobody told why", "too hot", "no temperature or no switch-off", "the handle was closed",
					     "the clock did not lock", "not the right speed", "Windows shuts down" };

	return names[back < RTL_NUMBER_OF(names) ? back : 0];
}

/* Asks again and again for some seconds. 0: no answer, another speed than khz, a wrong result, or much too hot. */
static int phase(const char *what, ULONG seconds, ULONG khz, reading *r)
{
	const ULONG begin = GetTickCount();
	ULONG next = EVERY_S, now;

	do {
		Sleep(500);
		if (!ask(r))
			return 0;
		if (warmest(r) > (int)warm)
			warm = (ULONG)warmest(r);
		now = since(begin);
		if (now >= next || now >= seconds || r->level_khz != khz) {
			show(r, since(begun), what);
			next = now + EVERY_S;
		}
		if (r->level_khz != khz) {
			put("the driver went back to ");
			put_number(r->level_khz / 1000, 1);
			put(" MHz: ");
			say(reason(r->back));
			return 0;
		}
		if (wrong || warmest(r) >= TOO_HOT)
			return 0;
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

static int start_work(void)
{
	static ULONG memory[THREADS][WORDS] __attribute__((aligned(64)));
	int i;

	if (!expected) {
		expected = work(memory[0]);
		if (!expected || work(memory[0]) != expected)
			return 0;
	}
	rounds = 0;
	working = 1;
	for (i = 0; i < THREADS; ++i) {
		InterlockedIncrement(&alive);
		if (!CreateThread(0, 0, busy, memory[i], 0, 0)) {
			InterlockedDecrement(&alive);
			return 0;
		}
	}
	return 1;
}

/* Their memory is used again: all of them have to be through. */
static void stop_work(void)
{
	working = 0;
	while (alive)
		Sleep(10);
}

/* All processors work at this speed. rate: rounds in ten seconds. */
static int work_at(ULONG mhz, ULONG seconds, reading *r, ULONG *rate)
{
	const ULONG begin = GetTickCount();
	ULONG error = 0, ms;
	int fine;

	put("--- ");
	put_number(mhz, 1);
	put(" MHz, all processors at work for ");
	put_number(seconds / 60, 1);
	say(seconds < 120 ? " minute" : " minutes");
	if (mhz != 1020) {
		error = set_speed(mhz, 0);
		if (error) {
			put("the driver refuses, error ");
			put_number(error, 1);
			end_line();
			if (ask(r))
				details(r);
			test("the driver sets this speed", 0);
			return 0;
		}
	}
	if (!start_work()) {
		stop_work();
		test("four threads, and the same result twice", 0);
		return 0;
	}
	fine = phase("work", seconds, mhz * 1000, r);
	stop_work();
	ms = GetTickCount() - begin;
	*rate = (ULONG)((double)rounds * 10000.0 / (double)(ms + 1));
	put("work done: ");
	put_number((ULONG)rounds, 1);
	put(" rounds, ");
	put_number(*rate, 1);
	put(" in ten seconds, wrong: ");
	put_number((ULONG)wrong, 1);
	end_line();
	details(r);
	test("it went on to the end at this speed", fine);
	test("every result was right", rounds > 0 && !wrong);
	test("the registers say this speed, and each of four processors counts it", r->clocks >= 0 && r->khz == mhz * 1000 && same_speed(r));
	return fine && !failed;
}

static void all_tests(void)
{
	static reading r;
	ULONG first, second, third, limit;
	int fine;

	begun = GetTickCount();
	if (!ask(&r)) {
		test("the driver answers", 0);
		return;
	}
	details(&r);
	test("all eight sensors have a temperature", r.thermal >= 0 && r.valid == 0xff);
	test("the chip switches the tablet off by itself at 97 degrees", r.trip >= 0);
	test("the clocks are as the driver knows them", r.level >= 0);
	if (failed)
		return;
	show(&r, 0, "rest");
	fine = phase("rest", REST_S, 1020000, &r);
	test("at rest every processor has between 10 and 60 degrees", fine && coldest(&r) >= 10000 && warmest(&r) <= 60000);
	test("at rest the four differ by less than 15 degrees", fine && warmest(&r) - coldest(&r) < 15000);
	if (failed || !work_at(1020, FIRST_S, &r, &first) || !work_at(1224, WORK_S, &r, &second))
		return;
	test("1224 MHz does more work than 1020, by 8 % or more", second > first + first / 100 * 8);
	if (!work_at(1428, WORK_S, &r, &third))
		return;
	test("1428 MHz does more work than 1020, by 16 % or more", third > first + first / 100 * 16);

	say("--- back to 1020 MHz, rest");
	test("the driver goes back when it is asked", !set_speed(1020, 0));
	fine = phase("rest", COOL_S, 1020000, &r);
	test("the registers say 1020 MHz, and each of four processors counts it", fine && r.khz == 1020000 && same_speed(&r));
	if (!fine)
		return;

	limit = (ULONG)hottest(&r) + ABOVE;
	put("--- 1428 MHz with a limit of ");
	put_degrees((int)limit);
	say(" degrees, all processors at work");
	fine = !set_speed(1428, (int)limit) && start_work() && !phase("work", LIMIT_S, 1428000, &r);
	stop_work();
	test("the driver goes back by itself when it gets too warm", fine && r.back == MOCHA_BACK_HOT && r.level_khz == 1020000 && !wrong);
	fine = phase("rest", REST_S, 1020000, &r);
	test("afterwards 1020 MHz again", fine && r.khz == 1020000 && same_speed(&r));
	details(&r);
	put("warmest: ");
	put_degrees((int)warm);
	end_line();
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
		Sleep(2400000);
		ExitProcess(0);
	}
	if (word(line_of_command, L"log")) {
		record = CreateFileW(L"result.txt", FILE_APPEND_DATA, FILE_SHARE_READ, 0, 4 /* a new one if there is none */,
				     0x80000000 /* write through */, 0);
		if (record == NOBODY)
			record = 0;
	}
	driver = CreateFileW(L"\\\\.\\MochaCpu", GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, 0, 3 /* only if it exists */, 0, 0);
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

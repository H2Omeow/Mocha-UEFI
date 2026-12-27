/* emmctest: does Windows on the tablet read the internal storage as Android does? It opens the disk for reading only and has nothing that writes to it.
 *
 *   emmctest on      switches the controller on first, as the device manager does (as administrator)
 *   emmctest log     writes everything to result.txt in the current folder as well, every line at once to the disk
 *   emmctest hold    no test: waits for ten minutes, so that the screen stays on
 *
 * Each test says OK or NOT; the last line counts them. PARTITIONS comes from ../program.py: names and sizes as Android has them. */
#include <ntddk.h>
#include <windef.h>
#include <ntdddisk.h>

#define API __declspec(dllimport)
API HANDLE __stdcall GetStdHandle(ULONG);
API int __stdcall WriteFile(HANDLE, const void *, ULONG, ULONG *, void *);
API int __stdcall ReadFile(HANDLE, void *, ULONG, ULONG *, void *);
API int __stdcall SetFilePointerEx(HANDLE, LARGE_INTEGER, LARGE_INTEGER *, ULONG);
API int __stdcall DeviceIoControl(HANDLE, ULONG, void *, ULONG, void *, ULONG, ULONG *, void *);
API HANDLE __stdcall CreateFileW(const WCHAR *, ULONG, ULONG, void *, ULONG, ULONG, HANDLE);
API ULONG __stdcall GetLastError(void);
API void __stdcall ExitProcess(unsigned);
API void __stdcall Sleep(ULONG);
API ULONG __stdcall SetThreadExecutionState(ULONG);
API const WCHAR *__stdcall GetCommandLineW(void);
API int __stdcall QueryPerformanceFrequency(LARGE_INTEGER *);
API int __stdcall QueryPerformanceCounter(LARGE_INTEGER *);
API void *__stdcall VirtualAlloc(void *, SIZE_T, ULONG, ULONG);
API ULONG __stdcall CM_Locate_DevNodeW(ULONG *, const WCHAR *, ULONG);
API ULONG __stdcall CM_Get_DevNode_Status(ULONG *, ULONG *, ULONG, ULONG);
API ULONG __stdcall CM_Get_DevNode_PropertyW(ULONG, const void *, ULONG *, void *, ULONG *, ULONG);
API ULONG __stdcall CM_Enable_DevNode(ULONG, ULONG);
API ULONG __stdcall CM_Get_Child(ULONG *, ULONG, ULONG);
API ULONG __stdcall CM_Get_Device_IDW(ULONG, WCHAR *, ULONG, ULONG);

#define COUNT_OF(a) (sizeof(a) / sizeof((a)[0]))
#define NO_FILE ((HANDLE)(LONG_PTR)-1)
enum { MIB = 1 << 20, IN_A_ROW = 64, HERE_AND_THERE = 500, SWITCHED_OFF = 0x16, STARTED = 8 };

static HANDLE out, record;
static ULONG tests, failed, at, ticks, error, error_at;
static ULONG *buffer;                   /* 1 MiB */
static char line[400];

void *memset(void *d, int c, size_t n) { volatile unsigned char *p = d; while (n--) *p++ = (unsigned char)c; return d; }
void *memcpy(void *d, const void *s, size_t n) { volatile unsigned char *p = d; const unsigned char *q = s; while (n--) *p++ = *q++; return d; }

/* ---- output ---- */

static void letter(char c) { if (at < sizeof(line) - 2) line[at++] = c; }
static void text(const char *s) { while (*s) letter(*s++); }
static void wide(const WCHAR *s, ULONG most) { for (; most-- && *s; ++s) letter(*s > 31 && *s < 127 ? (char)*s : '?'); }
static void hex(ULONG v) { int i; for (i = 28; i >= 0; i -= 4) letter("0123456789abcdef"[v >> i & 15]); }

static void number(ULONG v)
{
	char digits[10];
	int n = 0;

	do digits[n++] = (char)('0' + v % 10); while (v /= 10);
	while (n) letter(digits[--n]);
}

static void end(void)
{
	ULONG n;

	line[at++] = '\r';
	line[at++] = '\n';
	WriteFile(out, line, at, &n, 0);
	if (record) WriteFile(record, line, at, &n, 0);
	at = 0;
}

static int test(int good, const char *what)
{
	++tests;
	failed += !good;
	text(good ? "OK   " : "NOT  ");
	text(what);
	end();
	return good;
}

/* ---- the device ---- */

/* What the device manager would show. */
static void problem_of(const char *what, ULONG node)
{
	static const struct { GUID set; ULONG id; } status_behind = { { 0x4340a6c5, 0x93fa, 0x4706, { 0x97, 0x2c, 0x7b, 0x64, 0x80, 0x08, 0xa5, 0xa7 } }, 12 };
	ULONG state = 0, problem = 0, status = 0, type, bytes = 4;

	CM_Get_DevNode_Status(&state, &problem, node, 0);
	if (CM_Get_DevNode_PropertyW(node, &status_behind, &type, &status, &bytes, 0)) status = 0;
	text("     "); text(what); text(": state "); hex(state); text(", code "); number(problem); text(", "); hex(status);
	end();
}

static int runs(ULONG node, ULONG *problem)
{
	ULONG state = 0;

	*problem = 0;
	return !CM_Get_DevNode_Status(&state, problem, node, 0) && !*problem && state & STARTED;
}

static int controller(ULONG *node, int on)
{
	ULONG problem, answer = 0, i;

	if (!test(!CM_Locate_DevNodeW(node, L"ACPI\\MOCH0004\\4", 0), "the controller is there")) return 0;
	if (!runs(*node, &problem) && problem == SWITCHED_OFF && on) {
		text("     it was switched off, now it is being switched on"); end();
		answer = CM_Enable_DevNode(*node, 0);
	}
	for (i = 0; !runs(*node, &problem) && !answer && i < 40; ++i) Sleep(250);
	if (test(!problem && !answer, "it works")) return 1;
	if (answer) { text("     Windows does not switch it on: "); number(answer); end(); }
	problem_of("controller", *node);
	return 0;
}

/* The controller has the chip below it, and the chip has the disk. */
static HANDLE disk_of(ULONG controller)
{
	static WCHAR id[200], path[260];
	ULONG chip, disk, i, n, last, half, why = 0;
	HANDLE h;

	for (half = 0; half < 180; ++half) {
		if (!CM_Get_Child(&chip, controller, 0) && !CM_Get_Child(&disk, chip, 0) && !CM_Get_Device_IDW(disk, id, COUNT_OF(id), 0)) {
			static const WCHAR front[] = L"\\\\?\\", kind[] = L"#{53f56307-b6bf-11d0-94f2-00a0c91efb8b}";

			for (n = 0; front[n]; ++n) path[n] = front[n];
			for (i = last = 0; id[i]; ++i) { if (id[i] == '\\') last = i; path[n++] = id[i] == '\\' ? '#' : id[i]; }
			for (i = 0; i < COUNT_OF(kind); ++i) path[n++] = kind[i];
			h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, 0, 3 /* only if it exists */, 0x20000000 /* not through the cache */, 0);
			if (h != NO_FILE) {
				test(1, "its disk is there");
				text("     "); wide(id, last); text(", after "); number(half / 2); text(" seconds"); end();       /* what follows in the name is the number of the chip: nobody's business */
				return h;
			}
			why = GetLastError();
		}
		Sleep(500);
	}
	test(0, "its disk is there");
	if (CM_Get_Child(&chip, controller, 0)) { text("     Windows has found no chip"); end(); return 0; }
	problem_of("chip", chip);
	if (CM_Get_Child(&disk, chip, 0)) { text("     Windows has found no disk"); end(); return 0; }
	problem_of("disk", disk);
	text("     it cannot be opened: "); number(why); end();
	return 0;
}

/* ---- the disk ---- */

static int ask(HANDLE disk, ULONG code, void *answer, ULONG room, ULONG *n) { return DeviceIoControl(disk, code, 0, 0, answer, room, n, 0); }

static int get(HANDLE disk, ULONG sector, ULONG bytes)
{
	LARGE_INTEGER from, before, after;
	ULONG n = 0;
	int good;

	from.QuadPart = (LONGLONG)sector << 9;
	QueryPerformanceCounter(&before);
	good = SetFilePointerEx(disk, from, 0, 0) && ReadFile(disk, buffer, bytes, &n, 0) && n == bytes;
	QueryPerformanceCounter(&after);
	ticks += (ULONG)(after.QuadPart - before.QuadPart);
	if (!good && !error) { error = GetLastError(); error_at = sector; if (!error) error = 1; }
	return good;
}

static ULONG milliseconds(void)
{
	LARGE_INTEGER f;
	ULONG t = ticks;

	ticks = 0;
	QueryPerformanceFrequency(&f);
	t /= (ULONG)f.QuadPart / 1000;
	return t ? t : 1;
}

static int no_error(const char *what)
{
	ULONG e = error;

	error = 0;
	if (test(!e, what)) return 1;
	text("     error "); number(e); text(" at sector "); number(error_at); end();
	return 0;
}

static ULONG sum(ULONG bytes)
{
	ULONG a = 1, i;

	for (i = 0; i < bytes / 4; ++i) a = ((a << 5 | a >> 27) ^ buffer[i]) * 0x9e3779b1u;
	return a;
}

static ULONG chance(void)
{
	static ULONG x = 20261227;

	x ^= x << 13; x ^= x >> 17; x ^= x << 5;
	return x;
}

/* Everything is read twice: what does not stay the same was not read well. */
static void twice(HANDLE disk, ULONG sectors, const char *what, ULONG count, ULONG bytes, int in_a_row)
{
	static ULONG places[HERE_AND_THERE], sums[HERE_AND_THERE];
	ULONG first = sectors / 2 & ~2047u, i, other = 0, nothing = 0, ms;
	int round;

	ticks = 0;
	for (round = 0; round < 2; ++round)
		for (i = 0; i < count; ++i) {
			ULONG s;

			if (!round) places[i] = in_a_row ? first + i * (bytes / 512) : chance() % (sectors - bytes / 512);
			if (!get(disk, places[i], bytes)) continue;
			s = sum(bytes);
			if (!round) sums[i] = s;
			else if (sums[i] != s) ++other;
			if (!buffer[0] && !buffer[bytes / 4 - 1]) ++nothing;
		}
	ms = milliseconds();
	if (!no_error(what)) return;
	test(!other, "and both times the same came back");
	text("     "); number(2 * count); text(" times "); number(bytes >> 10); text(" KB in "); number(ms); text(" ms: ");
	if (in_a_row) { ULONG v = 2 * count * (bytes >> 10) / 1024 * 10000 / ms; number(v / 10); letter('.'); number(v % 10); text(" MB per second"); }
	else { ULONG v = ms * 10 / (2 * count); number(v / 10); letter('.'); number(v % 10); text(" ms each"); }
	text(", "); number(nothing); text(" began and ended with zeros"); end();
}

/* ---- the partitions ---- */

static const struct { const char *name; ULONG sectors; } android[] = { PARTITIONS };

static int same(const WCHAR *a, const char *b)
{
	while (*b && *a == (WCHAR)*b) ++a, ++b;
	return !*a && !*b;
}

/* Gives the place and the size of the partition that the tablet starts from. */
static int partitions(HANDLE disk, ULONG *boot, ULONG *boot_sectors)
{
	DRIVE_LAYOUT_INFORMATION_EX *l = (void *)buffer;
	ULONG n, i, k, shown = 0, good = 0;

	*boot_sectors = 0;
	if (!test(ask(disk, IOCTL_DISK_GET_DRIVE_LAYOUT_EX, l, MIB, &n) && l->PartitionStyle == PARTITION_STYLE_GPT, "Windows understands its partition table")) return 0;
	for (i = 0; i < l->PartitionCount; ++i) {
		const PARTITION_INFORMATION_EX *p = l->PartitionEntry + i;
		ULONG size = (ULONG)(p->PartitionLength.QuadPart >> 9);

		if (!size) continue;
		++shown;
		for (k = 0; k < COUNT_OF(android) && !same(p->Gpt.Name, android[k].name); ++k) ;
		if (k < COUNT_OF(android) && android[k].sectors == size) ++good;
		else {
			text("     not as in Android: "); wide(p->Gpt.Name, 36); text(", "); number(size); text(" sectors");
			if (k < COUNT_OF(android)) { text(" instead of "); number(android[k].sectors); }
			end();
		}
		if (same(p->Gpt.Name, "LNX")) { *boot = (ULONG)(p->StartingOffset.QuadPart >> 9); *boot_sectors = size; }
	}
	/* The driver cannot show one that lies where Windows sees the table, and the last one may be a little shorter. */
	test(shown <= COUNT_OF(android) && good + 2 >= COUNT_OF(android), "the partitions are those of Android");
	text("     "); number(shown); text(" partitions, "); number(good); text(" of them with the name and the size that Android says (it has "); number(COUNT_OF(android)); letter(')'); end();
	return 1;
}

static ULONG turn(ULONG v, int n) { return v >> n | v << (32 - n); }

static void sha256(ULONG *h, const ULONG *data)
{
	static const ULONG k[64] = {
		0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
		0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
		0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
		0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2 };
	ULONG w[64], s[8], i, a, b;

	for (i = 0; i < 16; ++i) w[i] = __builtin_bswap32(data[i]);
	for (; i < 64; ++i) w[i] = w[i - 16] + w[i - 7] + (turn(w[i - 15], 7) ^ turn(w[i - 15], 18) ^ w[i - 15] >> 3) + (turn(w[i - 2], 17) ^ turn(w[i - 2], 19) ^ w[i - 2] >> 10);
	for (i = 0; i < 8; ++i) s[i] = h[i];
	for (i = 0; i < 64; ++i) {
		a = s[7] + (turn(s[4], 6) ^ turn(s[4], 11) ^ turn(s[4], 25)) + ((s[4] & s[5]) ^ (~s[4] & s[6])) + k[i] + w[i];
		b = (turn(s[0], 2) ^ turn(s[0], 13) ^ turn(s[0], 22)) + ((s[0] & s[1]) ^ (s[0] & s[2]) ^ (s[1] & s[2]));
		s[7] = s[6]; s[6] = s[5]; s[5] = s[4]; s[4] = s[3] + a; s[3] = s[2]; s[2] = s[1]; s[1] = s[0]; s[0] = a + b;
	}
	for (i = 0; i < 8; ++i) h[i] += s[i];
}

/* The computer knows this number from Android, which has read the same partition. */
static void fingerprint(HANDLE disk, ULONG first, ULONG sectors)
{
	ULONG h[8] = { 0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19 }, tail[16] = { 0x80 }, i, k, n;

	for (i = 0; i < sectors; i += n) {
		n = sectors - i < 2048 ? sectors - i : 2048;
		if (!get(disk, first + i, n * 512)) break;
		for (k = 0; k < n * 128; k += 16) sha256(h, buffer + k);
	}
	if (!no_error("the boot partition LNX can be read")) return;
	tail[14] = __builtin_bswap32(sectors >> 20);
	tail[15] = __builtin_bswap32(sectors << 12);
	sha256(h, tail);
	text("     SHA-256 "); for (i = 0; i < 8; ++i) hex(h[i]); end();
}

/* ---- all together ---- */

static int word(const WCHAR *w)
{
	const WCHAR *p;
	int i;

	for (p = GetCommandLineW(); *p; ++p) {
		for (i = 0; w[i] && p[i] == w[i]; ++i) ;
		if (!w[i] && p > GetCommandLineW() && p[-1] == ' ' && (!p[i] || p[i] == ' ')) return 1;
	}
	return 0;
}

static void look(HANDLE disk)
{
	GET_LENGTH_INFORMATION length;
	ULONG n = 0, sectors, boot = 0, boot_sectors = 0;

	length.Length.QuadPart = 0;
	if (!test(ask(disk, IOCTL_DISK_GET_LENGTH_INFO, &length, sizeof(length), &n) && length.Length.QuadPart >> 30 > 3, "its size makes sense")) return;
	sectors = (ULONG)(length.Length.QuadPart >> 9);
	text("     "); number(sectors); text(" sectors, "); number(sectors >> 11); text(" MB"); end();
	test(!ask(disk, IOCTL_DISK_IS_WRITABLE, 0, 0, &n) && GetLastError() == 19, "Windows takes it for write-protected");
	if (partitions(disk, &boot, &boot_sectors) && boot_sectors) fingerprint(disk, boot, boot_sectors);
	twice(disk, sectors, "64 MB in a row can be read", IN_A_ROW, MIB, 1);
	twice(disk, sectors, "500 small pieces here and there can be read", HERE_AND_THERE, 4096, 0);
	if (get(disk, sectors - 1, 512)) test(buffer[0] == 0x20494645 && buffer[1] == 0x54524150, "the last sector has the second table");
	no_error("the last sector can be read");
}

void start(void)
{
	ULONG node;
	HANDLE disk;

	out = GetStdHandle((ULONG)-11);
	SetThreadExecutionState(0x80000003 /* until this ends, the system and the display are needed */);
	if (word(L"hold")) { Sleep(600000); ExitProcess(0); }
	if (word(L"log")) {
		record = CreateFileW(L"result.txt", FILE_APPEND_DATA, FILE_SHARE_READ, 0, 4 /* a new one if there is none */, 0x80000000 /* write through */, 0);
		if (record == NO_FILE) record = 0;
	}
	text("EMMCTEST 1"); end();
	buffer = VirtualAlloc(0, MIB, 0x3000, 4);
	if (buffer && controller(&node, word(L"on")) && (disk = disk_of(node)) != 0) look(disk);
	text("FINISHED: "); number(tests); text(" tests, "); number(failed); text(" failed"); end();
	ExitProcess(failed != 0 || !tests);
}

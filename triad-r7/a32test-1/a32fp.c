/* What a32test.exe leaves open: floating point and unaligned access in A32 code on Windows 10 ARM32.
   Writes a32fp.log in the current directory. No C runtime; build.py checks that it has no floating point code of its own. */
typedef unsigned int u32;
typedef unsigned char u8;
#define IN __declspec(dllimport)
IN void *CreateFileA(const char *, u32, u32, void *, u32, u32, void *);
IN int WriteFile(void *, const void *, u32, u32 *, void *);
IN int FlushFileBuffers(void *);
IN void *GetStdHandle(u32);
IN void *VirtualAlloc(void *, u32, u32, u32);
IN int VirtualProtect(void *, u32, u32, u32 *);
IN void *GetCurrentProcess(void);
IN int FlushInstructionCache(void *, const void *, u32);
IN void *CreateThread(void *, u32, u32 (*)(void *), void *, u32, u32 *);
IN u32 WaitForSingleObject(void *, u32);
IN int CloseHandle(void *);
IN void *AddVectoredExceptionHandler(u32, int (*)(void *));
IN void GetSystemInfo(void *);
IN u32 GetTickCount(void);
IN void Sleep(u32);
IN int SetThreadPriority(void *, int);
IN void *GetCurrentThread(void);
IN void ExitProcess(u32);

enum { PIECE = 64, LOOP = 9, COUNT = 60000, SECONDS = 20 };

#include "snippets.h"					/* a32[], t32[] */

typedef u32 (*code)(const void *, u32);
struct context { u32 flags, r[13], sp, lr, pc, cpsr; };
struct record { u32 code, flags; struct record *next; u32 address; };

static void *log_file;
static u8 *arm, *thumb;					/* the executable copies */
static volatile u32 caught, caught_at, caught_cpsr;
static volatile int stop;
static u8 data[64] __attribute__((aligned(16)));

static void out(const char *s)
{
	u32 n = 0, done;

	while (s[n])
		n++;
	WriteFile(GetStdHandle(-11), s, n, &done, 0);
	WriteFile(log_file, s, n, &done, 0);
}

static void hex(u32 v)
{
	char s[9];

	for (int i = 0; i < 8; i++)
		s[i] = "0123456789ABCDEF"[v >> (28 - 4 * i) & 15];
	s[8] = 0;
	out(s);
}

static void dec(u32 v)
{
	char s[11], *p = s + 10;

	*p = 0;
	do
		*--p = '0' + v % 10;
	while (v /= 10);
	out(p);
}

static code piece(int a32, int n)
{
	return a32 ? (code)(arm + n * PIECE) : (code)(thumb + n * PIECE + 1);
}

/* An exception inside one of the pieces: note it and leave the piece as if it had returned 0. */
static int handler(void *info)
{
	struct record *r = ((void **)info)[0];
	struct context *c = ((void **)info)[1];
	u32 pc = c->pc & ~1, in_arm = pc - (u32)arm, in_thumb = pc - (u32)thumb;

	if (in_arm >= sizeof a32 && in_thumb >= sizeof t32)
		return 0;
	caught = r->code;
	caught_at = (in_arm < sizeof a32 ? in_arm : in_thumb) % PIECE;
	caught_cpsr = c->cpsr;
	c->r[0] = 0;
	c->pc = c->lr;
	c->cpsr |= 0x20;
	return -1;
}

struct job { int a32, primed, piece; const void *at; u32 result; };

static u32 once(void *arg)
{
	struct job *j = arg;

	if (j->primed)
		piece(0, 0)(data, 0);			/* one Thumb VFP instruction switches the unit on for this thread */
	j->result = piece(j->a32, j->piece)(j->at, 0);
	return 0;
}

/* Runs one piece in a new thread; true when the result is right. */
static int try(int a32, int primed, int n, const void *at, u32 right, const char *what)
{
	struct job j = { a32, primed, n, at, 0 };
	void *t;

	caught = 0;
	t = CreateThread(0, 0, once, &j, 0, 0);
	WaitForSingleObject(t, -1);
	CloseHandle(t);
	out(a32 ? "  A32   " : "  Thumb ");
	out(what);
	if (caught) {
		out(": exception ");
		hex(caught);
		out(" at +");
		dec(caught_at);
		out(caught_cpsr & 0x20 ? " T=1\r\n" : " T=0\r\n");
		return 0;
	}
	out(j.result == right ? ": ok\r\n" : ": WRONG RESULT\r\n");
	return j.result == right;
}

struct worker { int a32; u32 seed, right, runs, wrong; void *thread; };

static u32 work(void *arg)
{
	struct worker *w = arg;

	while (!stop) {
		w->wrong += piece(w->a32, LOOP)((void *)COUNT, w->seed) != w->right;
		w->runs++;
	}
	return 0;
}

static u32 mix(const u8 *p)
{
	u32 v = 0;

	for (int i = 0; i < 4; i++)
		v |= (u32)(p[i] ^ p[i + 4]) << 8 * i;
	return v;
}

static u8 *executable(const u8 *from, u32 size)
{
	u8 *p = VirtualAlloc(0, size, 0x3000, 4);
	u32 old;

	for (u32 i = 0; i < size; i++)
		((volatile u8 *)p)[i] = from[i];
	VirtualProtect(p, size, 0x20, &old);
	FlushInstructionCache(GetCurrentProcess(), p, size);
	return p;
}

void start(void)
{
	static const char *const first[] = { "vmov.f64 (VFP)", "vldr (VFP)", "vmoveq.f64 (VFP with a condition)", "vld1 (NEON load)", "vmov.i32 (NEON)" };
	static const char *const odd[] = { "ldr", "vldr", "ldrd", "ldm" };
	static struct worker w[8];
	u32 info[9], cpus, fresh = 0, primed = 0, unaligned[2] = { 0, 0 }, runs = 0, wrong = 0, began;
	int n;

	log_file = CreateFileA("a32fp.log", 0x40000000, 1, 0, 2, 0, 0);
	AddVectoredExceptionHandler(1, handler);
	GetSystemInfo(info);
	cpus = info[5];
	arm = executable(a32, sizeof a32);
	thumb = executable(t32, sizeof t32);
	((u32 *)data)[1] = 0x3ff00000;			/* the double 1.0 */
	for (int i = 8; i < 64; i++)
		data[i] = (u8)(i * 37 + 11);
	out("a32fp 1  cpus=");
	dec(cpus);
	out("\r\n[first] the first floating point instruction of a new thread\r\n");
	for (int i = 0; i < 5; i++)
		fresh += try(1, 0, i, data, 2, first[i]);
	for (int i = 0; i < 5; i++)
		try(0, 0, i, data, 2, first[i]);
	out("[primed] the same after one Thumb VFP instruction in that thread\r\n");
	for (int i = 0; i < 5; i++)
		primed += try(1, 1, i, data, 2, first[i]);
	out("[unaligned] address + 2\r\n");
	for (int a = 1; a >= 0; a--)
		for (int i = 0; i < 4; i++)
			unaligned[a] += try(a, 1, 5 + i, data + 18, mix(data + 18), odd[i]);
	FlushFileBuffers(log_file);

	out("[soak] doubles and NEON in A32 and Thumb threads at the same time, 20 s\r\n");
	n = cpus + 2 > 6 ? 6 : cpus + 2;			/* more threads than processors; two of them run Thumb code */
	for (int i = 0; i < n; i++) {
		w[i].a32 = i >= 2 || n < 4;
		w[i].seed = 3 + 7 * i;
		piece(0, 0)(data, 0);
		w[i].right = piece(0, LOOP)((void *)COUNT, w[i].seed);
	}
	SetThreadPriority(GetCurrentThread(), 2);
	for (int i = 0; i < n; i++)
		w[i].thread = CreateThread(0, 0, work, &w[i], 0, 0);
	for (began = GetTickCount(); GetTickCount() - began < SECONDS * 1000;)
		Sleep(1);
	stop = 1;
	for (int i = 0; i < n; i++) {
		WaitForSingleObject(w[i].thread, -1);
		out(w[i].a32 ? "  A32   " : "  Thumb ");
		dec(w[i].runs);
		out(" runs, wrong ");
		dec(w[i].wrong);
		out("\r\n");
		runs += w[i].a32 ? w[i].runs : 0;
		wrong += w[i].wrong;
	}
	out("SUMMARY first=");
	dec(fresh);
	out("/5 primed=");
	dec(primed);
	out("/5 unaligned A32=");
	dec(unaligned[1]);
	out("/4 Thumb=");
	dec(unaligned[0]);
	out("/4 soak=");
	out(runs && !wrong && !caught ? "PASS" : "FAIL");
	out("\r\nEND\r\n");
	FlushFileBuffers(log_file);
	ExitProcess(0);
}

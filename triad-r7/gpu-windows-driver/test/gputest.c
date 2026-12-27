/* gputest: calls the graphics kernel directly, the way a user-mode driver does, and lets the GPU store, copy and draw. Each
 * test says OK or NOT; the last line counts them. For the virtual machine and for the tablet:
 *
 *   gputest          what must work
 *   gputest all      and what must not take Windows down: an address that is not there, and a buffer that never ends
 *   gputest on       switches the device on first, as the device manager does (as administrator)
 *   gputest later    waits for 40 seconds first: longer than the driver takes until it calls its start a success
 *   gputest log      writes everything to result.txt in the current folder as well, every line at once to the disk
 *   gputest hold     no test: waits for ten minutes
 *
 * Windows does not switch the screen off while this program runs. The tablet does so after a minute without a touch, and a
 * screen that goes dark in the middle of the test would look like a failure.
 *
 * The words that it submits are for the engine of the driver that is loaded: those of the GK20A, or the few that
 * ../km/soft.c understands. */
#include <ntddk.h>
#include <windef.h>
typedef struct tagPALETTEENTRY PALETTEENTRY;	/* wingdi.h is not in the kernel kit; only a pointer to it is used */
#include <d3dkmthk.h>
#include "../include/mocha_gpu_abi.h"

__declspec(dllimport) HANDLE __stdcall GetStdHandle(ULONG);
__declspec(dllimport) int __stdcall WriteFile(HANDLE, const void *, ULONG, ULONG *, void *);
__declspec(dllimport) int __stdcall ReadFile(HANDLE, void *, ULONG, ULONG *, void *);
__declspec(dllimport) HANDLE __stdcall CreateFileW(const WCHAR *, ULONG, ULONG, void *, ULONG, ULONG, HANDLE);
__declspec(dllimport) int __stdcall CloseHandle(HANDLE);
__declspec(dllimport) ULONG __stdcall GetLastError(void);
__declspec(dllimport) void __stdcall ExitProcess(unsigned);
__declspec(dllimport) void __stdcall Sleep(ULONG);
__declspec(dllimport) ULONG __stdcall GetTickCount(void);
__declspec(dllimport) ULONG __stdcall SetThreadExecutionState(ULONG);
__declspec(dllimport) const WCHAR *__stdcall GetCommandLineW(void);
__declspec(dllimport) int __stdcall QueryPerformanceFrequency(LARGE_INTEGER *);
__declspec(dllimport) ULONG __stdcall CM_Locate_DevNodeW(ULONG *, const WCHAR *, ULONG);
__declspec(dllimport) ULONG __stdcall CM_Get_DevNode_Status(ULONG *, ULONG *, ULONG, ULONG);
__declspec(dllimport) ULONG __stdcall CM_Get_DevNode_PropertyW(ULONG, const void *, ULONG *, void *, ULONG *, ULONG);
__declspec(dllimport) ULONG __stdcall CM_Enable_DevNode(ULONG, ULONG);

#define BYTES 0x10000u
#define COUNT_OF(a) (sizeof(a) / sizeof((a)[0]))

static HANDLE out, record;
static ULONG tests, failed;

void *memset(void *d, int c, size_t n) { volatile unsigned char *p = d; while (n--) *p++ = (unsigned char)c; return d; }

/* ------------------------------------------------------------------ output */

/* name, then numbers */
static void say(const char *name, int n, const ULONG *v)
{
	char line[256];
	ULONG at = 0, wr;
	int i, k;

	while (*name && at < 100)
		line[at++] = *name++;
	for (i = 0; i < n; ++i) {
		line[at++] = ' ';
		for (k = 28; k >= 0; k -= 4)
			line[at++] = "0123456789abcdef"[v[i] >> k & 15];
	}
	line[at++] = '\r';
	line[at++] = '\n';
	WriteFile(out, line, at, &wr, 0);
	if (record)
		WriteFile(record, line, at, &wr, 0);
}

static NTSTATUS step(const char *name, NTSTATUS s)
{
	ULONG v = (ULONG)s;

	if (s < 0 || s == STATUS_PENDING)
		say(name, 1, &v);
	return s;
}

static void words64(const char *name, UINT64 a, UINT64 b)
{
	ULONG v[4] = { (ULONG)(a >> 32), (ULONG)a, (ULONG)(b >> 32), (ULONG)b };

	say(name, 4, v);
}

static int test(const char *name, int good)
{
	char line[80] = "NOT ";
	ULONG at = 4;

	++tests;
	failed += !good;
	if (good)
		line[0] = 'O', line[1] = 'K', line[2] = ' ', line[3] = ' ';
	while (*name && at < sizeof(line) - 1)
		line[at++] = *name++;
	line[at] = 0;
	say(line, 0, 0);
	return good;
}

/* What the device manager would show: found, state bits (8 = started), problem code, the status behind it. */
static void node(const char *name, const WCHAR *id)
{
	static const struct { GUID set; ULONG id; } problem_status = {
		{ 0x4340a6c5, 0x93fa, 0x4706, { 0x97, 0x2c, 0x7b, 0x64, 0x80, 0x08, 0xa5, 0xa7 } }, 12
	};
	ULONG v[5] = { 0, 0, 0, 0, 0 }, at = 0, type = 0, bytes = 4;

	v[0] = CM_Locate_DevNodeW(&at, id, 0);
	if (!v[0]) {
		v[1] = CM_Get_DevNode_Status(&v[2], &v[3], at, 0);
		if (CM_Get_DevNode_PropertyW(at, &problem_status, &type, &v[4], &bytes, 0))
			v[4] = 0;
	}
	say(name, 5, v);
}

/* The latch of ../km/record.c, as it is on the disk. */
static void latch(void)
{
	HANDLE file = CreateFileW(L"\\\\?\\GLOBALROOT\\SystemRoot\\System32\\drivers\\mochagpu.dat", GENERIC_READ,
				  FILE_SHARE_READ | FILE_SHARE_WRITE, 0, 3 /* only if it exists */, 0, 0);
	ULONG v[6], n = 0;

	if (file == (HANDLE)(LONG_PTR)-1) {
		v[0] = GetLastError();
		say("latch: no file", 1, v);
		return;
	}
	if (ReadFile(file, v, sizeof(v), &n, 0) && n == sizeof(v))
		say("latch: magic, build, unfinished starts, at, proven, refused", 6, v);
	CloseHandle(file);
}

/* As the device manager does it with a device that was installed switched off. */
static void switch_on(const WCHAR *id)
{
	ULONG at = 0, v[3], state = 0, problem = 0;

	if (!test("the device is there", !CM_Locate_DevNodeW(&at, id, 0)))
		return;
	CM_Get_DevNode_Status(&state, &problem, at, 0);
	if (!problem) {
		say("it is switched on already", 0, 0);
		return;
	}
	v[0] = problem;
	test("it is switched off", problem == 0x16);
	v[1] = CM_Enable_DevNode(at, 0);
	Sleep(1000);
	CM_Get_DevNode_Status(&state, &problem, at, 0);
	v[2] = problem;
	say("problem before (16: disabled), answer, problem after", 3, v);
	test("it can be switched on", !v[1] && !problem);
	v[0] = state & 0x2000;
	say("can it be switched off again (2000: yes)", 1, v);
}

/* ------------------------------------------------------------------ what a program needs before it can submit */

typedef struct {
	D3DKMT_HANDLE handle;
	UINT64 va;
	ULONG *cpu;
} MEMORY;

static D3DKMT_HANDLE adapter, device, queue, context, sync;
static volatile UINT64 *paging, *fence;		/* the graphics kernel writes these, they are mapped for us to read */
static UINT64 value;
static MOCHA_GPU_ADAPTER info;

static int reached(volatile UINT64 *at, UINT64 want, ULONG ms)
{
	ULONG t = GetTickCount();

	while (*at < want && GetTickCount() - t < ms)
		Sleep(0);
	return *at >= want;
}

static int resident(const D3DKMT_HANDLE *handle)
{
	D3DDDI_MAKERESIDENT r;
	NTSTATUS s;

	memset(&r, 0, sizeof(r));
	r.hPagingQueue = queue;
	r.NumAllocations = 1;
	r.AllocationList = handle;
	s = D3DKMTMakeResident(&r);
	if (s != STATUS_PENDING)
		return step("MakeResident", s) >= 0;
	return reached(paging, r.PagingFenceValue, 5000);
}

static int allocate(MEMORY *m, UINT64 bytes)
{
	MOCHA_GPU_ALLOCATION private;
	D3DDDI_ALLOCATIONINFO2 one;
	D3DKMT_CREATEALLOCATION c;
	D3DDDI_MAPGPUVIRTUALADDRESS g;
	D3DKMT_LOCK2 l;
	NTSTATUS s;

	memset(&private, 0, sizeof(private));
	private.magic = MOCHA_GPU_ALLOCATION_MAGIC;
	private.abi = MOCHA_GPU_ABI;
	private.bytes = bytes;
	private.flags = MOCHA_GPU_ALLOC_CPU;
	memset(&one, 0, sizeof(one));
	one.pPrivateDriverData = &private;
	one.PrivateDriverDataSize = sizeof(private);
	memset(&c, 0, sizeof(c));
	c.hDevice = device;
	c.NumAllocations = 1;
	c.pAllocationInfo2 = &one;
	if (step("CreateAllocation2", D3DKMTCreateAllocation2(&c)) < 0)
		return 0;
	m->handle = one.hAllocation;
	if (!resident(&m->handle))
		return 0;
	memset(&g, 0, sizeof(g));
	g.hPagingQueue = queue;
	g.MaximumAddress = 1ull << 36;
	g.hAllocation = m->handle;
	g.SizeInPages = bytes >> 12;
	g.Protection.Write = 1;
	s = D3DKMTMapGpuVirtualAddress(&g);
	if (s == STATUS_PENDING ? !reached(paging, g.PagingFenceValue, 5000) : step("MapGpuVirtualAddress", s) < 0)
		return 0;
	m->va = g.VirtualAddress;
	memset(&l, 0, sizeof(l));
	l.hDevice = device;
	l.hAllocation = m->handle;
	if (step("Lock2", D3DKMTLock2(&l)) < 0)
		return 0;
	m->cpu = l.pData;
	return 1;
}

static MEMORY code, data, more;

static int open(void)
{
	D3DKMT_CREATEDEVICE d;
	D3DKMT_CREATEPAGINGQUEUE q;
	D3DKMT_CREATECONTEXTVIRTUAL c;
	D3DKMT_CREATESYNCHRONIZATIONOBJECT2 o;

	value = 0;
	memset(&d, 0, sizeof(d));
	d.hAdapter = adapter;
	if (step("CreateDevice", D3DKMTCreateDevice(&d)) < 0)
		return 0;
	device = d.hDevice;
	memset(&q, 0, sizeof(q));
	q.hDevice = device;
	q.Priority = D3DDDI_PAGINGQUEUE_PRIORITY_NORMAL;
	if (step("CreatePagingQueue", D3DKMTCreatePagingQueue(&q)) < 0)
		return 0;
	queue = q.hPagingQueue;
	paging = q.FenceValueCPUVirtualAddress;
	if (!allocate(&code, BYTES) || !allocate(&data, BYTES) || !allocate(&more, BYTES))
		return 0;
	memset(&c, 0, sizeof(c));
	c.hDevice = device;
	c.EngineAffinity = 1;
	c.ClientHint = D3DKMT_CLIENTHINT_DX10;
	if (step("CreateContextVirtual", D3DKMTCreateContextVirtual(&c)) < 0)
		return 0;
	context = c.hContext;
	memset(&o, 0, sizeof(o));
	o.hDevice = device;
	o.Info.Type = D3DDDI_MONITORED_FENCE;
	o.Info.MonitoredFence.EngineAffinity = 1;
	if (step("CreateSynchronizationObject2", D3DKMTCreateSynchronizationObject2(&o)) < 0)
		return 0;
	sync = o.hSyncObject;
	fence = o.Info.MonitoredFence.FenceValueCPUVirtualAddress;
	return 1;
}

static void close(void)
{
	D3DKMT_DESTROYCONTEXT c;
	D3DKMT_DESTROYDEVICE d;

	memset(&c, 0, sizeof(c));
	c.hContext = context;
	if (context)
		step("DestroyContext", D3DKMTDestroyContext(&c));
	memset(&d, 0, sizeof(d));
	d.hDevice = device;
	if (device)
		step("DestroyDevice", D3DKMTDestroyDevice(&d));
	context = device = 0;
}

/* ------------------------------------------------------------------ words for the engine */

static ULONG used;			/* words in the buffer */

static void put(ULONG v) { code.cpu[used++] = v; }
static int soft(void) { return info.engine == MOCHA_GPU_ENGINE_SOFT; }

/* The GK20A takes a header with subchannel, first method and count, then the values. */
static void method(ULONG sub, ULONG m, ULONG n) { put(0x20000000u | n << 16 | sub << 13 | m >> 2); }

static void begin(void)
{
	used = 0;
	if (soft())
		put(0x5447504d);
}

static void group(ULONG op, UINT64 va, ULONG v)
{
	put(op);
	put((ULONG)va);
	put((ULONG)(va >> 32));
	put(v);
}

/* The semaphore methods of the command unit (cla06f.h): 2 = store four bytes, 1 = wait until they are equal. */
static void semaphore(UINT64 va, ULONG v, ULONG what)
{
	method(0, 0x10, 4);
	put((ULONG)(va >> 32));
	put((ULONG)va);
	put(v);
	put(what);
}

static void store(UINT64 va, ULONG v)
{
	if (soft())
		group(1, va, v);
	else
		semaphore(va, v, 0x01000002);
}

/* What stands at from goes to to: whole lines of up to 4 KiB by the copy class A0B5 (cla0b5.h). The engine for tests has
 * no copy, it compares and stores the first word. */
static void copy(UINT64 to, UINT64 from, ULONG bytes, ULONG first)
{
	ULONG line = bytes < 4096 ? bytes : 4096;

	if (soft()) {
		group(2, from, first);
		group(1, to, first);
		return;
	}
	method(4, 0, 1);
	put(0xa0b5);
	method(4, 0x400, 8);
	put((ULONG)(from >> 32));
	put((ULONG)from);
	put((ULONG)(to >> 32));
	put((ULONG)to);
	put(line);
	put(line);
	put(line);
	put(bytes / line);
	method(4, 0x300, 1);
	put(0x386);
}

static int submit(ULONG ms)
{
	D3DKMT_SUBMITCOMMAND c;
	D3DKMT_SIGNALSYNCHRONIZATIONOBJECTFROMGPU g;

	if (soft())
		put(0);
	memset(&c, 0, sizeof(c));
	c.Commands = code.va;
	c.CommandLength = used * 4;
	c.BroadcastContextCount = 1;
	c.BroadcastContext[0] = context;
	if (step("SubmitCommand", D3DKMTSubmitCommand(&c)) < 0)
		return 0;
	memset(&g, 0, sizeof(g));
	++value;
	g.hContext = context;
	g.ObjectCount = 1;
	g.ObjectHandleArray = &sync;
	g.MonitoredFenceValueArray = &value;
	if (step("SignalFromGpu", D3DKMTSignalSynchronizationObjectFromGpu(&g)) < 0)
		return 0;
	if (!reached(fence, value, ms)) {
		words64("fence", value, *fence);
		return 0;
	}
	return *fence == value ? 1 : -1;		/* all ones: the device is lost */
}

/* ------------------------------------------------------------------ the tests */

static ULONG device_state(D3DKMT_GETDEVICESTATE *st, D3DKMT_DEVICESTATE_TYPE type)
{
	memset(st, 0, sizeof(*st));
	st->hDevice = device;
	st->StateType = type;
	return step("GetDeviceState", D3DKMTGetDeviceState(st)) < 0 ? 0 : st->ExecutionState;
}

static void stores(const char *name, ULONG salt)
{
	begin();
	store(data.va, salt + 1);
	store(data.va + 0x1000, salt + 2);
	store(data.va + BYTES - 4, salt + 3);
	test(name, submit(5000) > 0 && data.cpu[0] == salt + 1 && data.cpu[0x400] == salt + 2 && data.cpu[BYTES / 4 - 1] == salt + 3);
}

/* The memory goes out of the GPU's reach and comes back, and what was in it is still there. */
static void out_and_back(void)
{
	D3DKMT_EVICT e;
	ULONG i;

	for (i = 0; i < BYTES / 4; ++i)
		data.cpu[i] = i * 3 + 7;
	memset(&e, 0, sizeof(e));
	e.hDevice = device;
	e.NumAllocations = 1;
	e.AllocationList = &data.handle;
	test("evict", D3DKMTEvict(&e) >= 0);
	Sleep(100);
	if (!test("resident again", resident(&data.handle)))
		return;
	begin();
	copy(more.va, data.va, BYTES, 7);
	i = submit(5000) > 0 ? 0 : BYTES;
	if (soft())
		test("same words", !i && more.cpu[0] == 7);
	else {
		while (i < BYTES / 4 && more.cpu[i] == i * 3 + 7)
			++i;
		test("copy of 64 KiB, every word", i == BYTES / 4);
	}
}

/* 16 MiB: more page table entries than one buffer of the memory manager holds. */
static void large(void)
{
	MEMORY big;
	ULONG i;

	if (!test("16 MiB", allocate(&big, 16u << 20)))
		return;
	for (i = 0; i < 4096; ++i)
		big.cpu[i * 1024] = i * 7 + 1;
	begin();
	copy(data.va, big.va + 4095ull * 4096, 4096, 4095 * 7 + 1);
	copy(data.va + 4096, big.va + 2048ull * 4096, 4096, 2048 * 7 + 1);
	store(big.va + 100ull * 4096, 0x99990000);
	test("its last page, one in the middle, a store", submit(5000) > 0 && data.cpu[0] == 4095 * 7 + 1 &&
	     data.cpu[1024] == 2048 * 7 + 1 && big.cpu[100 * 1024] == 0x99990000);
}

static void many(void)
{
	ULONG i, bad = 0, t = GetTickCount();

	for (i = 0; i < 200; ++i) {
		begin();
		store(data.va + 4 * (i & 63), i + 0x100);
		if (submit(5000) <= 0 || data.cpu[i & 63] != i + 0x100)
			++bad;
	}
	t = GetTickCount() - t;
	say("milliseconds for 200 buffers, one after the other", 1, &t);
	test("200 buffers", !bad);
}

/* The 3D class A297: a surface of 64 by 64 pixels, lines of 256 bytes, A8R8G8B8. A rectangle in it becomes red, and one in
 * the rectangle blue; the picture around them stays. (The same methods as in ../hw/start.c.) */
static void draw(void)
{
	const ULONG one = 0x3f800000, red = 0xffff0000, blue = 0xff0000ff, wide = 64, high = 64;
	ULONG i, x, y, want, wrong = 0, v[3] = { 0, 0, 0 };

	for (i = 0; i < BYTES / 4; ++i)
		data.cpu[i] = 0x11223344 + i;
	begin();
	method(0, 0x0000, 1); put(0xa297);
	method(0, 0x121c, 1); put(1);				/* one color target */
	method(0, 0x0800, 9); put((ULONG)(data.va >> 32)); put((ULONG)data.va); put(wide * 4); put(high);
		put(0xcf); put(1 << 12); put(1); put(0); put(0);
	method(0, 0x1538, 1); put(0);				/* no depth */
	method(0, 0x15d0, 1); put(0);				/* one sample */
	method(0, 0x10f8, 1); put(0);
	method(0, 0x1558, 1); put(1);
	method(0, 0x0ff4, 2); put(32 << 16 | 8); put(40 << 16 | 4);	/* 32 wide at 8, 40 high at 4 */
	method(0, 0x0d80, 4); put(one); put(0); put(0); put(one);
	method(0, 0x19d0, 1); put(0x3c);
	method(0, 0x0ff4, 2); put(16 << 16 | 16); put(20 << 16 | 14);
	method(0, 0x0d80, 4); put(0); put(0); put(one); put(one);
	method(0, 0x19d0, 1); put(0x3c);
	method(0, 0x0110, 1); put(0);				/* wait until all is drawn */
	if (!test("drawing ends", submit(5000) > 0))
		return;
	for (i = 0; i < BYTES / 4; ++i) {
		x = i % wide;
		y = i / wide;
		want = y >= high ? 0x11223344 + i : x - 16 < 16 && y - 14 < 20 ? blue : x - 8 < 32 && y - 4 < 40 ? red :
		       0x11223344 + i;
		if (data.cpu[i] != want && !wrong++) {
			v[0] = i;
			v[1] = data.cpu[i];
		}
	}
	v[2] = wrong;
	if (wrong)
		say("first wrong pixel, its value, how many", 3, v);
	test("two rectangles, every pixel", !wrong);
}

/* The first context takes over the first state of the graphics unit, so two at the same time are a test, too. */
static void second_context(void)
{
	D3DKMT_CREATECONTEXTVIRTUAL c;
	D3DKMT_DESTROYCONTEXT d;
	D3DKMT_HANDLE first = context;

	memset(&c, 0, sizeof(c));
	c.hDevice = device;
	c.EngineAffinity = 1;
	c.ClientHint = D3DKMT_CLIENTHINT_DX10;
	if (!test("second context", step("CreateContextVirtual", D3DKMTCreateContextVirtual(&c)) >= 0))
		return;
	context = c.hContext;
	stores("stores in it", 0x2000);
	context = first;
	stores("and in the first", 0x3000);
	memset(&d, 0, sizeof(d));
	d.hContext = c.hContext;
	test("without the second", step("DestroyContext", D3DKMTDestroyContext(&d)) >= 0);
	stores("the first goes on", 0x4000);
}

static void clock(void)
{
	D3DKMT_QUERYCLOCKCALIBRATION a, b;
	UINT64 gpu, cpu;
	LARGE_INTEGER f;

	memset(&a, 0, sizeof(a));
	a.hAdapter = adapter;
	b = a;
	if (step("QueryClockCalibration", D3DKMTQueryClockCalibration(&a)) < 0) {
		test("clock", 0);
		return;
	}
	Sleep(200);
	D3DKMTQueryClockCalibration(&b);
	QueryPerformanceFrequency(&f);
	gpu = b.ClockData.GpuClockCounter - a.ClockData.GpuClockCounter;
	cpu = b.ClockData.CpuClockCounter - a.ClockData.CpuClockCounter;
	words64("GPU clock: hertz, ticks in 0.2 s", b.ClockData.GpuFrequency, gpu);
	words64("CPU clock: hertz, ticks in the same time", (UINT64)f.QuadPart, cpu);
	test("the GPU's clock agrees within 1/64", b.ClockData.GpuFrequency && gpu && cpu && f.QuadPart &&
	     gpu * (UINT64)f.QuadPart - cpu * b.ClockData.GpuFrequency + cpu * b.ClockData.GpuFrequency / 64 <
	     cpu * b.ClockData.GpuFrequency / 32);
}

static void state(const char *name)
{
	static MOCHA_GPU_STATE s;
	D3DKMT_ESCAPE e;
	ULONG v[8];

	memset(&s, 0, sizeof(s));
	s.magic = MOCHA_GPU_STATE_MAGIC;
	s.abi = MOCHA_GPU_ABI;
	s.bytes = sizeof(s);
	memset(&e, 0, sizeof(e));
	e.hAdapter = adapter;
	e.Type = D3DKMT_ESCAPE_DRIVERPRIVATE;
	e.pPrivateDriverData = &s;
	e.PrivateDriverDataSize = sizeof(s);
	if (step("Escape", D3DKMTEscape(&e)) < 0)
		return;
	v[0] = s.on;
	v[1] = s.graphics;
	v[2] = s.starts;
	v[3] = s.stops;
	v[4] = s.interrupts;
	v[5] = s.at;
	v[6] = s.error;
	v[7] = s.last;
	say(name, 8, v);
}

/* An address where nothing is. The program loses its device, Windows starts the GPU anew, all others go on. */
/* Windows empties the queue before it gives the device up, so for a moment the fence may look as if all had gone well. */
static ULONG lost(D3DKMT_GETDEVICESTATE *st)
{
	ULONG v, i;

	for (i = 0; (v = device_state(st, D3DKMT_DEVICESTATE_EXECUTION)) == D3DKMT_DEVICEEXECUTION_ACTIVE && i < 100; ++i)
		Sleep(100);
	return v;
}

static void nowhere(void)
{
	D3DKMT_GETDEVICESTATE st;
	ULONG v[4];

	begin();
	store(0x123456000ull, 1);
	test("a store to nowhere is ended", submit(30000) != 0);
	v[0] = lost(&st);
	device_state(&st, D3DKMT_DEVICESTATE_PAGE_FAULT);
	v[1] = st.PageFaultState.PageFaultFlags;
	v[2] = (ULONG)(st.PageFaultState.FaultedVirtualAddress >> 32);
	v[3] = (ULONG)st.PageFaultState.FaultedVirtualAddress;
	say("state of the device; flags and address, if Windows kept them", 4, v);
	test("the program has lost its device", v[0] == D3DKMT_DEVICEEXECUTION_RESET ||
	     v[0] == D3DKMT_DEVICEEXECUTION_ERROR_DMAPAGEFAULT);
}

static void forever(void)
{
	D3DKMT_GETDEVICESTATE st;
	ULONG v;

	begin();
	if (soft())
		group(3, 0, 0);
	else {
		data.cpu[0] = 0;
		semaphore(data.va, 1, 0x00001001);
	}
	test("a buffer without an end is ended", submit(30000) != 0);
	v = lost(&st);
	say("state of the device", 1, &v);
	test("Windows noticed that it hung", v && v != D3DKMT_DEVICEEXECUTION_ACTIVE);
}

static void again(const char *name, ULONG salt)
{
	close();
	if (test("a new device", open()))
		stores(name, salt);
}

static int word(const WCHAR *line, const WCHAR *w)
{
	const WCHAR *p;
	int i;

	for (p = line; *p; ++p) {
		for (i = 0; w[i] && p[i] == w[i]; ++i)
			;
		if (!w[i] && p > line && p[-1] == ' ' && (!p[i] || p[i] == ' '))
			return 1;
	}
	return 0;
}

static int find(void)
{
	static D3DKMT_ADAPTERINFO list[16];
	D3DKMT_ENUMADAPTERS2 e;
	D3DKMT_QUERYADAPTERINFO q;
	ULONG i, v[4];

	e.NumAdapters = COUNT_OF(list);
	e.pAdapters = list;
	if (step("EnumAdapters2", D3DKMTEnumAdapters2(&e)) < 0)
		return 0;
	for (i = 0; i < e.NumAdapters; ++i) {
		memset(&info, 0, sizeof(info));
		memset(&q, 0, sizeof(q));
		q.hAdapter = list[i].hAdapter;
		q.Type = KMTQAITYPE_UMDRIVERPRIVATE;
		q.pPrivateDriverData = &info;
		q.PrivateDriverDataSize = sizeof(info);
		v[0] = i;
		v[1] = list[i].NumOfSources;
		v[2] = (ULONG)D3DKMTQueryAdapterInfo(&q);
		v[3] = info.magic;
		say("adapter, screens, answer, name", 4, v);
		if ((NTSTATUS)v[2] >= 0 && info.magic == MOCHA_GPU_MAGIC && info.abi == MOCHA_GPU_ABI) {
			adapter = list[i].hAdapter;
			return 1;
		}
	}
	return 0;
}

void start(void)
{
	int all = word(GetCommandLineW(), L"all");
	ULONG v[4];

	out = GetStdHandle((ULONG)-11);
	SetThreadExecutionState(0x80000003 /* until this ends, the system and the display are needed */);
	if (word(GetCommandLineW(), L"hold")) {
		Sleep(600000);
		ExitProcess(0);
	}
	if (word(GetCommandLineW(), L"log")) {
		record = CreateFileW(L"result.txt", FILE_APPEND_DATA, FILE_SHARE_READ, 0, 4 /* a new one if there is none */,
				     0x80000000 /* write through */, 0);
		if (record == (HANDLE)(LONG_PTR)-1)
			record = 0;
		say("GPUTEST", 0, 0);
	}
	if (word(GetCommandLineW(), L"later"))
		Sleep(40000);
	if (word(GetCommandLineW(), L"on"))
		switch_on(L"ACPI\\MOCH0016\\0");
	node("the device: found, state, problem, status", L"ACPI\\MOCH0016\\0");
	latch();
	if (test("the adapter is there", find())) {
		v[0] = info.engine;
		v[1] = info.boot0;
		v[2] = info.graphics_ready;
		v[3] = info.clock_khz;
		say("engine, chip, graphics, kHz", 4, v);
		state("on graphics starts stops interrupts at error last");
		if (test("device, context, memory", open())) {
			stores("stores", 0x1000);
			out_and_back();
			large();
			many();
			if (!soft())
				test("the graphics unit is ready", info.graphics_ready != 0);
			if (info.graphics_ready && !soft())
				draw();
			second_context();
			clock();
			if (all) {
				nowhere();
				state("after nowhere");
				again("stores after that", 0x5000);
				forever();
				state("after forever");
				again("stores after that", 0x6000);
				if (find() && info.graphics_ready && !soft())
					draw();
			}
		}
		close();
		state("on graphics starts stops interrupts at error last");
		latch();
	}
	v[0] = tests;
	v[1] = failed;
	say("FINISHED: tests, failed", 2, v);
	ExitProcess(failed != 0);
}

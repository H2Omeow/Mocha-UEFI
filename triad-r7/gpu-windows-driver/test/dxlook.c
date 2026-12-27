/* What ordinary programs see: the adapters that DXGI lists, and what Direct3D 11, 12 and 9 give them. For the virtual machine,
 * once with the driver and once without: what a program gets by default must be the same.
 *
 * As long as there is no user mode part for the GPU, Direct3D must refuse this one adapter in a clean way (887A0004,
 * DXGI_ERROR_UNSUPPORTED). The libraries are not part of the small Windows of the virtual machine; pe.py --d3d lends them. */
#include <ntddk.h>
#include <windef.h>

__declspec(dllimport) HANDLE __stdcall GetStdHandle(ULONG);
__declspec(dllimport) int __stdcall WriteFile(HANDLE, const void *, ULONG, ULONG *, void *);
__declspec(dllimport) void __stdcall ExitProcess(unsigned);
__declspec(dllimport) HMODULE __stdcall LoadLibraryW(const WCHAR *);
__declspec(dllimport) void *__stdcall GetProcAddress(HMODULE, const char *);
__declspec(dllimport) ULONG __stdcall GetLastError(void);

typedef struct { void **method; } OBJECT;
#define CALL(o, n, ...) ((__VA_ARGS__)(o)->method[n])

typedef struct {					/* DXGI_ADAPTER_DESC1 */
	WCHAR Description[128];
	UINT Vendor, Device, SubSys, Revision;
	SIZE_T Dedicated, DedicatedSystem, Shared;
	LUID Luid;
	UINT Flags;
} DESC1;

typedef HRESULT (__stdcall *CREATE11)(void *, UINT, HMODULE, UINT, const UINT *, UINT, UINT, OBJECT **, UINT *, OBJECT **);
typedef HRESULT (__stdcall *CREATE12)(void *, UINT, const GUID *, OBJECT **);

static const GUID factory1 = { 0x770aae78, 0xf26f, 0x4dba, { 0xa8, 0x29, 0x25, 0x3c, 0x83, 0xd1, 0xb3, 0x87 } };
static const GUID dxgi_device = { 0x54ec77fa, 0x1377, 0x44e6, { 0x8c, 0x32, 0x88, 0xfd, 0x5f, 0x44, 0xc8, 0x4c } };
static const GUID device12 = { 0x189819f1, 0x1db6, 0x4b57, { 0xbe, 0x54, 0x18, 0x21, 0x33, 0x9b, 0x85, 0xf7 } };
static HANDLE out;

void *memset(void *d, int c, size_t n) { volatile unsigned char *p = d; while (n--) *p++ = (unsigned char)c; return d; }

/* a text, a name if there is one, then numbers */
static void say(const char *what, const WCHAR *name, int n, const ULONG *v)
{
	char line[400];
	ULONG at = 0, wr;
	int i, k;

	while (*what)
		line[at++] = *what++;
	if (name) {
		line[at++] = '"';
		for (; *name && at < 250; ++name)
			line[at++] = *name < 127 ? (char)*name : '?';
		line[at++] = '"';
	}
	for (i = 0; i < n; ++i) {
		line[at++] = ' ';
		for (k = 28; k >= 0; k -= 4)
			line[at++] = "0123456789abcdef"[v[i] >> k & 15];
	}
	line[at++] = '\r';
	line[at++] = '\n';
	WriteFile(out, line, at, &wr, 0);
}

static void create(CREATE11 f, const char *what, void *adapter, UINT type)
{
	OBJECT *device = 0, *dxgi = 0, *a = 0;
	ULONG v[2] = { 0, 0 };
	DESC1 d;

	v[0] = (ULONG)f(adapter, type, 0, 0, 0, 0, 7, &device, (UINT *)&v[1], 0);
	memset(&d, 0, sizeof(d));
	if (device && CALL(device, 0, HRESULT (__stdcall *)(OBJECT *, const GUID *, OBJECT **))(device, &dxgi_device, &dxgi) >= 0 &&
	    CALL(dxgi, 7, HRESULT (__stdcall *)(OBJECT *, OBJECT **))(dxgi, &a) >= 0)
		CALL(a, 8, HRESULT (__stdcall *)(OBJECT *, DESC1 *))(a, &d);
	say(what, d.Description, 2, v);
}

static ULONG adapters(HMODULE dxgi, OBJECT **a, ULONG most)
{
	HRESULT (__stdcall *f)(const GUID *, OBJECT **) = (HRESULT (__stdcall *)(const GUID *, OBJECT **))
							  GetProcAddress(dxgi, "CreateDXGIFactory1");
	OBJECT *factory = 0, *output;
	ULONG v[7], n = 0;
	DESC1 d;

	v[0] = (ULONG)f(&factory1, &factory);
	say("CreateDXGIFactory1", 0, 1, v);
	while (factory && n < most) {
		v[0] = (ULONG)CALL(factory, 12, HRESULT (__stdcall *)(OBJECT *, UINT, OBJECT **))(factory, n, &a[n]);
		if (v[0]) {
			say("  no more", 0, 1, v);
			break;
		}
		memset(&d, 0, sizeof(d));
		CALL(a[n], 10, HRESULT (__stdcall *)(OBJECT *, DESC1 *))(a[n], &d);
		output = 0;
		v[0] = n;
		v[1] = d.Vendor;
		v[2] = d.Device;
		v[3] = d.Flags;
		v[4] = (ULONG)d.Dedicated;
		v[5] = (ULONG)d.Shared;
		v[6] = (ULONG)CALL(a[n], 7, HRESULT (__stdcall *)(OBJECT *, UINT, OBJECT **))(a[n], 0, &output);
		say("  adapter: number vendor device flags dedicated shared, first output ", d.Description, 7, v);
		++n;
	}
	return n;
}

static void nine(HMODULE d9)
{
	static struct { char Driver[512], Description[512], DeviceName[32]; LARGE_INTEGER Version; ULONG Rest[12]; } id;
	static WCHAR name[101];
	OBJECT *(__stdcall *f)(UINT) = (OBJECT *(__stdcall *)(UINT))GetProcAddress(d9, "Direct3DCreate9");
	OBJECT *d3d = f(32);
	ULONG count = d3d ? CALL(d3d, 4, UINT (__stdcall *)(OBJECT *))(d3d) : 0, i, k, r;

	say("D3D9 adapters", 0, 1, &count);
	for (i = 0; i < count && i < 4; ++i) {
		r = (ULONG)CALL(d3d, 5, HRESULT (__stdcall *)(OBJECT *, UINT, ULONG, void *))(d3d, i, 0, &id);
		for (k = 0; k < 100 && id.Description[k]; ++k)
			name[k] = (WCHAR)id.Description[k];
		name[k] = 0;
		say("  D3D9 adapter ", name, 1, &r);
	}
}

void start(void)
{
	HMODULE dxgi, d11, d9, d12;
	CREATE11 eleven;
	CREATE12 twelve;
	OBJECT *a[8], *device;
	ULONG v[4], i, n;

	out = GetStdHandle((ULONG)-11);
	dxgi = LoadLibraryW(L"dxgi.dll");
	v[0] = dxgi ? 0 : GetLastError();
	d11 = LoadLibraryW(L"d3d11.dll");
	v[1] = d11 ? 0 : GetLastError();
	d9 = LoadLibraryW(L"d3d9.dll");
	v[2] = d9 ? 0 : GetLastError();
	d12 = LoadLibraryW(L"d3d12.dll");
	v[3] = d12 ? 0 : GetLastError();
	say("libraries: dxgi d3d11 d3d9 d3d12", 0, 4, v);
	n = dxgi ? adapters(dxgi, a, 8) : 0;
	eleven = d11 ? (CREATE11)GetProcAddress(d11, "D3D11CreateDevice") : 0;
	if (eleven) {
		create(eleven, "D3D11 default, hardware ", 0, 1);
		create(eleven, "D3D11 default, warp ", 0, 5);
		for (i = 0; i < n; ++i)
			create(eleven, "D3D11 on an adapter ", a[i], 0);
	}
	twelve = d12 ? (CREATE12)GetProcAddress(d12, "D3D12CreateDevice") : 0;
	if (twelve) {
		device = 0;
		v[0] = (ULONG)twelve(0, 0xb000, &device12, &device);
		say("D3D12 default", 0, 1, v);
		for (i = 0; i < n; ++i) {
			device = 0;
			v[0] = (ULONG)twelve(a[i], 0xb000, &device12, &device);
			say("D3D12 on an adapter", 0, 1, v);
		}
	}
	if (d9)
		nine(d9);
	say("END", 0, 0, 0);
	ExitProcess(0);
}

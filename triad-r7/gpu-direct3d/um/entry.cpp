/* mochaum.dll: what Windows' Direct3D asks first. In place of Mesa's Adapter.cpp.
 *
 * Which programs may use the GPU is written in %SystemRoot%\System32\mochaum.ini, one name of a program file per line; '*' is
 * every program outside the Windows folder. Without the file only our own test program may. Everybody else is told that this
 * GPU has no Direct3D, and Windows draws for them with the processor as before: a fault of this driver never takes the
 * desktop with it. The line "log" writes what happens to mochaum-<process>.log in the user's temporary folder. */
#include "DriverIncludes.h"
#include "Device.h"
#include "State.h"
#include "mocha_winsys.h"
#include "mocha_trace.h"
#include <wchar.h>

static const wchar_t *const never[] = { L"dwm.exe", L"csrss.exe", L"winlogon.exe", L"logonui.exe", L"consent.exe" };
static const wchar_t own_test[] = L"mochad3d.exe";

static bool same(const wchar_t *a, const char *b, size_t n)
{
   size_t i;

   for (i = 0; i < n; ++i)
      if (!a[i] || towlower(a[i]) != (wint_t)tolower((unsigned char)b[i]))
         return false;
   return !a[n];
}

static bool program_allowed(void)
{
   static int answer;                  /* 0: not looked yet, 1: yes, 2: no */
   wchar_t path[MAX_PATH], windows[MAX_PATH], *name;
   char text[4096], *at, *end;
   DWORD got = 0, n;
   bool yes, system_program;
   HANDLE file;

   if (answer)
      return answer == 1;
   answer = 2;
   n = GetModuleFileNameW(NULL, path, MAX_PATH);
   if (!n || n >= MAX_PATH)
      return false;
   name = wcsrchr(path, L'\\');
   name = name ? name + 1 : path;
   for (n = 0; n < ARRAYSIZE(never); ++n)
      if (!_wcsicmp(name, never[n]))
         return false;
   yes = !_wcsicmp(name, own_test);
   n = GetWindowsDirectoryW(windows, MAX_PATH);
   if (!n || n + 24 >= MAX_PATH)
      return false;
   system_program = !_wcsnicmp(path, windows, n) && path[n] == L'\\';
   wcscpy(windows + n, L"\\System32\\mochaum.ini");
   file = CreateFileW(windows, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, 0, NULL);
   if (file != INVALID_HANDLE_VALUE) {
      if (!ReadFile(file, text, sizeof(text) - 1, &got, NULL))
         got = 0;
      CloseHandle(file);
   }
   for (at = text; at < text + got; at = end + 1) {
      size_t length;

      for (end = at; end < text + got && *end != '\n'; ++end)
         ;
      while (at < end && (*at == ' ' || *at == '\t' || (unsigned char)*at >= 0x80))    /* also the mark of UTF-8 */
         ++at;
      for (length = end - at; length && (unsigned char)at[length - 1] <= ' '; --length)
         ;
      if (!length || *at == '#' || *at == ';')
         continue;
      if (length == 1 && *at == '*')
         yes = yes || !system_program;
      else if (length == 3 && !_strnicmp(at, "log", 3))
         trace_open(name);
      else
         yes = yes || same(name, at, length);
   }
   answer = yes ? 1 : 2;
   TRACE("%ls: %s", name, yes ? "may use the GPU" : "is not in mochaum.ini");
   return yes;
}

static HRESULT APIENTRY close_adapter(D3D10DDI_HADAPTER adapter)
{
   TRACE("CloseAdapter");
   free(CastAdapter(adapter));
   return S_OK;
}

static const UINT64 versions[] = { D3D10_0_DDI_SUPPORTED, D3D10_0_x_DDI_SUPPORTED, D3D10_0_7_DDI_SUPPORTED };

static HRESULT APIENTRY supported_versions(D3D10DDI_HADAPTER adapter, UINT32 *entries, UINT64 *list)
{
   if (list && *entries < ARRAYSIZE(versions))
      return E_OUTOFMEMORY;
   *entries = ARRAYSIZE(versions);
   if (list)
      memcpy(list, versions, sizeof(versions));
   return S_OK;
}

static HRESULT APIENTRY get_caps(D3D10DDI_HADAPTER adapter, const D3D10_2DDIARG_GETCAPS *p)
{
   TRACE("GetCaps %u, %u bytes", p->Type, p->DataSize);
   memset(p->pData, 0, p->DataSize);
   if (p->Type == D3D11DDICAPS_3DPIPELINESUPPORT && p->DataSize >= sizeof(D3D11DDI_3DPIPELINESUPPORT_CAPS))
      ((D3D11DDI_3DPIPELINESUPPORT_CAPS *)p->pData)->Caps = D3D11DDI_ENCODE_3DPIPELINESUPPORT_CAP(D3D11DDI_3DPIPELINELEVEL_10_0);
   return S_OK;
}

static HRESULT open_adapter(D3D10DDIARG_OPENADAPTER *p)
{
   D3DDDICB_QUERYADAPTERINFO q = {};
   MOCHA_GPU_ADAPTER info = {};
   Adapter *a;
   HRESULT hr;

   if (!program_allowed())
      return E_NOINTERFACE;
   q.pPrivateDriverData = &info;
   q.PrivateDriverDataSize = sizeof(info);
   hr = p->pAdapterCallbacks->pfnQueryAdapterInfoCb(p->hRTAdapter.handle, &q);
   TRACE("OpenAdapter interface %x version %x: %lx, magic %x abi %u engine %u ready %u", p->Interface, p->Version, hr, info.magic,
         info.abi, info.engine, info.graphics_ready);
   if (FAILED(hr))
      return hr;
   if (info.magic != MOCHA_GPU_MAGIC || info.abi != MOCHA_GPU_ABI || info.engine != MOCHA_GPU_ENGINE_GK20A || !info.graphics_ready)
      return E_NOINTERFACE;
   a = (Adapter *)calloc(1, sizeof(*a));
   if (!a)
      return E_OUTOFMEMORY;
   a->info = info;
   p->hAdapter.pDrvPrivate = a;
   p->pAdapterFuncs->pfnCalcPrivateDeviceSize = CalcPrivateDeviceSize;
   p->pAdapterFuncs->pfnCreateDevice = CreateDevice;
   p->pAdapterFuncs->pfnCloseAdapter = close_adapter;
   return S_OK;
}

EXTERN_C HRESULT APIENTRY OpenAdapter10(D3D10DDIARG_OPENADAPTER *p)
{
   switch (p->Interface) {
   case D3D10_0_DDI_INTERFACE_VERSION:
   case D3D10_0_x_DDI_INTERFACE_VERSION:
   case D3D10_0_7_DDI_INTERFACE_VERSION:
      return open_adapter(p);
   default:
      return E_NOINTERFACE;
   }
}

EXTERN_C HRESULT APIENTRY OpenAdapter10_2(D3D10DDIARG_OPENADAPTER *p)
{
   HRESULT hr = open_adapter(p);

   if (SUCCEEDED(hr)) {
      p->pAdapterFuncs_2->pfnGetSupportedVersions = supported_versions;
      p->pAdapterFuncs_2->pfnGetCaps = get_caps;
   }
   return hr;
}

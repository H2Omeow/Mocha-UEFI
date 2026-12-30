/* mochaum.dll: what Windows' Direct3D asks first. In place of Mesa's Adapter.cpp.
 *
 * If the screen belongs to the GPU (version 3 of the kernel driver), the desktop program and all others may use it: there is
 * nobody else who could draw for them. If not, %SystemRoot%\System32\mochaum.ini says who may, one name of a program file per
 * line; '*' is every program outside the Windows folder. Without the file only our own test program may, and everybody else is
 * told that this GPU has no Direct3D: Windows draws for them with the processor.
 *
 * In both cases a line with '-' before the name keeps the program away from the GPU, and the line "log" writes what happens to
 * mochaum-<program>.log in the temporary folder of the user, or of Windows.
 *
 * Direct3D 10.1 is for every program outside the Windows folder that may use the GPU. The desktop and what else comes with Windows
 * stay at 10.0. In mochaum.ini, '+' before a name lets the program use the GPU, with 10.1, wherever it lies ('+*': every program outside
 * the Windows folder), '=' before a name takes 10.1 away from it, and '=*' from all but those named with '+'. */
#include "DriverIncludes.h"
#include "Device.h"
#include "State.h"
#include "mocha_winsys.h"
#include "mocha_trace.h"
#include <wchar.h>

static const wchar_t *const never[] = { L"dwm.exe", L"csrss.exe", L"winlogon.exe", L"logonui.exe", L"consent.exe" };
static const wchar_t own_test[] = L"mochad3d.exe", desktop_program[] = L"dwm.exe";
static bool level_10_1;                /* said by program_allowed() */

static const wchar_t *program_name(const wchar_t *path)
{
   const wchar_t *name = wcsrchr(path, L'\\');

   return name ? name + 1 : path;
}

bool mocha_is_desktop(void)
{
   static int answer;                  /* 0: not looked yet, 1: yes, 2: no */
   wchar_t path[MAX_PATH];
   DWORD n;

   if (!answer) {
      n = GetModuleFileNameW(NULL, path, MAX_PATH);
      answer = n && n < MAX_PATH && !_wcsicmp(program_name(path), desktop_program) ? 1 : 2;
   }
   return answer == 1;
}

static bool same(const wchar_t *a, const char *b, size_t n)
{
   size_t i;

   for (i = 0; i < n; ++i)
      if (!a[i] || towlower(a[i]) != (wint_t)tolower((unsigned char)b[i]))
         return false;
   return !a[n];
}

static bool program_allowed(bool has_desktop)
{
   static int answer;                  /* 0: not looked yet, 1: yes, 2: no */
   wchar_t path[MAX_PATH], windows[MAX_PATH];
   const wchar_t *name;
   char text[4096], *at, *end;
   DWORD got = 0, n;
   bool yes, system_program, named = false, never_new = false, none_new = false;
   HANDLE file;

   if (answer)
      return answer == 1;
   answer = 2;
   n = GetModuleFileNameW(NULL, path, MAX_PATH);
   if (!n || n >= MAX_PATH)
      return false;
   name = program_name(path);
   for (n = 0; n < ARRAYSIZE(never) && !has_desktop; ++n)
      if (!_wcsicmp(name, never[n]))
         return false;
   yes = has_desktop || !_wcsicmp(name, own_test);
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
      if (*at == '-') {
         if (same(name, at + 1, length - 1)) {
            yes = false;
            break;
         }
      } else if (*at == '+') {
         if (same(name, at + 1, length - 1))
            yes = named = true;
         else if (length == 2 && at[1] == '*')
            yes = yes || !system_program;
      } else if (*at == '=') {
         if (same(name, at + 1, length - 1))
            never_new = true;
         else if (length == 2 && at[1] == '*')
            none_new = true;
      } else if (length == 1 && *at == '*')
         yes = yes || !system_program;
      else if (length == 3 && !_strnicmp(at, "log", 3))
         trace_open(name);
      else
         yes = yes || same(name, at, length);
   }
   level_10_1 = !never_new && (named || (!system_program && !none_new));
   answer = yes ? 1 : 2;
   TRACE("%ls: %s%s", name, yes ? "may use the GPU" : "may not use the GPU (mochaum.ini)", yes && level_10_1 ? ", Direct3D 10.1" : "");
   return yes;
}

static HRESULT APIENTRY close_adapter(D3D10DDI_HADAPTER adapter)
{
   TRACE("CloseAdapter");
   free(CastAdapter(adapter));
   return S_OK;
}

static const UINT64 versions[] = { D3D10_0_DDI_SUPPORTED, D3D10_0_x_DDI_SUPPORTED, D3D10_0_7_DDI_SUPPORTED,
                                   D3D10_1_DDI_SUPPORTED, D3D10_1_x_DDI_SUPPORTED, D3D10_1_7_DDI_SUPPORTED };

static HRESULT APIENTRY supported_versions(D3D10DDI_HADAPTER adapter, UINT32 *entries, UINT64 *list)
{
   UINT32 n = CastAdapter(adapter)->level_10_1 ? ARRAYSIZE(versions) : 3;

   if (list && *entries < n)
      return E_OUTOFMEMORY;
   *entries = n;
   if (list)
      memcpy(list, versions, n * sizeof(versions[0]));
   return S_OK;
}

static HRESULT APIENTRY get_caps(D3D10DDI_HADAPTER adapter, const D3D10_2DDIARG_GETCAPS *p)
{
   TRACE("GetCaps %u, %u bytes", p->Type, p->DataSize);
   memset(p->pData, 0, p->DataSize);
   if (p->Type == D3D11DDICAPS_3DPIPELINESUPPORT && p->DataSize >= sizeof(D3D11DDI_3DPIPELINESUPPORT_CAPS))
      ((D3D11DDI_3DPIPELINESUPPORT_CAPS *)p->pData)->Caps = D3D11DDI_ENCODE_3DPIPELINESUPPORT_CAP(D3D11DDI_3DPIPELINELEVEL_10_0) |
         (CastAdapter(adapter)->level_10_1 ? D3D11DDI_ENCODE_3DPIPELINESUPPORT_CAP(D3D11DDI_3DPIPELINELEVEL_10_1) : 0);
   return S_OK;
}

static HRESULT open_adapter(D3D10DDIARG_OPENADAPTER *p)
{
   D3DDDICB_QUERYADAPTERINFO q = {};
   MOCHA_GPU_ADAPTER info = {};
   Adapter *a;
   HRESULT hr;

   q.pPrivateDriverData = &info;
   q.PrivateDriverDataSize = sizeof(info);
   hr = p->pAdapterCallbacks->pfnQueryAdapterInfoCb(p->hRTAdapter.handle, &q);
   if (!program_allowed(SUCCEEDED(hr) && info.magic == MOCHA_GPU_MAGIC && info.features & MOCHA_GPU_FEATURE_DESKTOP))
      return E_NOINTERFACE;
   TRACE("OpenAdapter interface %x version %x: %lx, magic %x abi %u engine %u ready %u features %x", p->Interface, p->Version, hr,
         info.magic, info.abi, info.engine, info.graphics_ready, info.features);
   if (FAILED(hr))
      return hr;
   if (info.magic != MOCHA_GPU_MAGIC || info.abi != MOCHA_GPU_ABI || info.engine != MOCHA_GPU_ENGINE_GK20A || !info.graphics_ready)
      return E_NOINTERFACE;
   a = (Adapter *)calloc(1, sizeof(*a));
   if (!a)
      return E_OUTOFMEMORY;
   a->info = info;
   a->level_10_1 = level_10_1;
   p->hAdapter.pDrvPrivate = a;
   p->pAdapterFuncs->pfnCalcPrivateDeviceSize = CalcPrivateDeviceSize;
   p->pAdapterFuncs->pfnCreateDevice = CreateDevice;
   p->pAdapterFuncs->pfnCloseAdapter = close_adapter;
   return S_OK;
}

EXTERN_C HRESULT APIENTRY OpenAdapter10(D3D10DDIARG_OPENADAPTER *p)
{
   HRESULT hr;

   switch (p->Interface) {
   case D3D10_0_DDI_INTERFACE_VERSION:
   case D3D10_0_x_DDI_INTERFACE_VERSION:
   case D3D10_0_7_DDI_INTERFACE_VERSION:
      return open_adapter(p);
   case D3D10_1_DDI_INTERFACE_VERSION:
   case D3D10_1_x_DDI_INTERFACE_VERSION:
   case D3D10_1_7_DDI_INTERFACE_VERSION:
      hr = open_adapter(p);
      if (SUCCEEDED(hr) && !CastAdapter(p->hAdapter)->level_10_1) {
         close_adapter(p->hAdapter);
         return E_NOINTERFACE;
      }
      return hr;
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

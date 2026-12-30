/* window-test: does the desktop show what a program has put into its window, all of it, also when no further picture follows?
 *
 * On 2026-12-28 the last picture of mochad3d's window was wrong in one of three places and stayed so for three seconds
 * (../gpu-card-9, "yellow"). This program looks at the whole window and at every place on the way:
 *
 *   desktop    what the desktop program has put on the screen (the screen is read back)
 *   own        the memory of the window itself, from which the desktop program takes it (the window is read back)
 *   later      the desktop once more, a moment later
 *   moved      ... after the window has moved: the desktop is put together anew, but nothing is fetched anew
 *   touched    ... after one dot in a corner was painted: only that dot is fetched anew
 *   again      ... after the program has shown the same picture again
 *
 * It needs Direct3D 11 and writes window-test.txt into the folder in which it is started. One minute. */
#define COBJMACROS
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_2.h>

#ifndef GPU_NAME
#define GPU_NAME L"GK20A"                          /* another one: test.py */
#endif
#ifndef ROUNDS
#define ROUNDS 10
#endif
#ifndef SPOIL
#define SPOIL 0                                    /* only for test.py: 1 a strip of the window is painted over, 2 the picture is not shown */
#endif

enum { WIDE = 760, HIGH = 580, EDGE = 3, CLOSE = 9 };
enum { DESKTOP, OWN, LATER, MOVED, TOUCHED, AGAIN, PLACES };
static const char *const places[PLACES] = { "desktop", "own", "later", "moved", "touched", "again" };
static const COLORREF palette[4] = { RGB(255, 153, 0), RGB(0, 51, 255), RGB(0, 204, 85), RGB(204, 0, 204) };

typedef struct {
   const char *name, *text;
   int d3d, resize, painted, wait, flip;
} KIND;

static const KIND kinds[] = {
   { "resized", "a new size, then one picture, as in D3D-TEST", 1, 1, 1, 0, 0 },
   { "waited", "the same, but the program waits for the GPU before it shows the picture", 1, 1, 1, 1, 0 },
   { "last", "some pictures without a new size; the last one counts", 1, 0, 1, 0, 0 },
   { "fresh", "a new size, in a window that was never painted by the processor", 1, 1, 0, 0, 0 },
   { "flip", "a new size, pictures handed over without a copy", 1, 1, 0, 0, 1 },
   { "gdi", "painted by the processor, without Direct3D", 0, 1, 1, 0, 0 },
};

static HANDLE out, record = INVALID_HANDLE_VALUE;
static ID3D11Device *dev;
static ID3D11DeviceContext *ctx;
static IDXGIFactory2 *factory;
static DWORD *shot;
static HDC shot_dc;
static int maps;
int _fltused;                                      /* the compiler asks for it as soon as there are floats */

#pragma function(memset, memcpy)
void *__cdecl memset(void *p, int c, size_t n) { volatile char *d = p; while (n--) *d++ = (char)c; return p; }
void *__cdecl memcpy(void *p, const void *q, size_t n) { volatile char *d = p; const char *s = q; while (n--) *d++ = *s++; return p; }

static void say(const char *format, ...)
{
   char line[1100];                                /* wvsprintf never writes more than 1024 */
   va_list a;
   DWORD n;
   int l;

   va_start(a, format);
   l = wvsprintfA(line, format, a);
   va_end(a);
   line[l++] = '\r';
   line[l++] = '\n';
   WriteFile(out, line, l, &n, NULL);
   if (record != INVALID_HANDLE_VALUE) {
      WriteFile(record, line, l, &n, NULL);
      FlushFileBuffers(record);
   }
}

static LRESULT CALLBACK proc(HWND w, UINT m, WPARAM a, LPARAM b)
{
   if (m == WM_CLOSE)
      return 0;
   if (m == WM_PAINT)
      ValidateRect(w, NULL);
   return m == WM_PAINT || m == WM_ERASEBKGND ? 1 : DefWindowProcW(w, m, a, b);
}

static void rest(DWORD ms)
{
   DWORD start = GetTickCount();
   MSG m;

   do {
      while (PeekMessageW(&m, NULL, 0, 0, PM_REMOVE))
         DispatchMessageW(&m);
      Sleep(10);
   } while (GetTickCount() - start < ms);
}

static int open(void)
{
   static const GUID id = { 0x50c83a1c, 0xe072, 0x4c48, { 0x87, 0xb0, 0x36, 0x30, 0xfa, 0x36, 0xa6, 0xd0 } };   /* IDXGIFactory2 */
   static const D3D_FEATURE_LEVEL level = D3D_FEATURE_LEVEL_10_0;
   HMODULE d3d = LoadLibraryW(L"d3d11.dll"), dxgi = LoadLibraryW(L"dxgi.dll");
   PFN_D3D11_CREATE_DEVICE create = d3d ? (PFN_D3D11_CREATE_DEVICE)(void *)GetProcAddress(d3d, "D3D11CreateDevice") : NULL;
   HRESULT (WINAPI *make)(REFIID, void **) = dxgi ? (void *)GetProcAddress(dxgi, "CreateDXGIFactory1") : NULL;
   IDXGIAdapter1 *a, *found = NULL;
   DXGI_ADAPTER_DESC1 d;
   HRESULT hr;
   UINT i, k, n;

   if (!create || !make || FAILED(make(&id, (void **)&factory)))
      return 0;
   for (i = 0; !found && IDXGIFactory2_EnumAdapters1(factory, i, &a) == S_OK; ++i) {
      if (SUCCEEDED(IDXGIAdapter1_GetDesc1(a, &d)))
         for (k = 0; k < 100 && !found; ++k) {
            for (n = 0; GPU_NAME[n] && k + n < 128 && d.Description[k + n] == GPU_NAME[n]; ++n)
               ;
            if (!GPU_NAME[n])
               found = a;
         }
      if (!found)
         IDXGIAdapter1_Release(a);
   }
   if (!found)
      return 0;
   hr = create((IDXGIAdapter *)found, D3D_DRIVER_TYPE_UNKNOWN, NULL, 0, &level, 1, D3D11_SDK_VERSION, &dev, NULL, &ctx);
   IDXGIAdapter1_Release(found);
   say("Direct3D 11 on the graphics driver: %08lx", hr);
   return SUCCEEDED(hr);
}

static int near_to(DWORD have, COLORREF want)
{
   int r = (int)(have >> 16 & 255) - GetRValue(want), g = (int)(have >> 8 & 255) - GetGValue(want), b = (int)(have & 255) - GetBValue(want);

   return r < CLOSE && r > -CLOSE && g < CLOSE && g > -CLOSE && b < CLOSE && b > -CLOSE;
}

/* Reads w x h dots of the window back and counts those that have not the color want. */
static int look(HWND win, int place, int w, int h, COLORREF want, COLORREF old, int tell)
{
   int x, y, wrong = 0, x0 = w, x1 = -1, y0 = h, y1 = -1, was_old = 0, black = 0, white = 0;
   DWORD first = 0;
   HDC dc = GetDC(place == OWN ? win : NULL);
   POINT p = { 0, 0 };

   if (place != OWN)
      ClientToScreen(win, &p);
   for (x = 0; x < WIDE * HIGH; ++x)
      shot[x] = 0x123456;
   if (!BitBlt(shot_dc, 0, 0, w, h, dc, p.x, p.y, SRCCOPY))
      say("  the %s cannot be read: %lu", places[place], GetLastError());
   ReleaseDC(place == OWN ? win : NULL, dc);
   GdiFlush();
   for (y = EDGE; y < h - EDGE; ++y)
      for (x = EDGE; x < w - EDGE; ++x) {
         DWORD c = shot[y * WIDE + x];

         if (near_to(c, want))
            continue;
         if (!wrong++)
            first = c & 0xffffff;
         was_old += near_to(c, old);
         black += near_to(c, 0);
         white += near_to(c, 0xffffff);
         x0 = x < x0 ? x : x0, x1 = x > x1 ? x : x1;
         y0 = y < y0 ? y : y0, y1 = y > y1 ? y : y1;
      }
   if (tell && !wrong)
      say("    %-8s right", places[place]);
   if (tell && wrong) {
      say("    %-8s %d of %d dots wrong: columns %d to %d, lines %d to %d; %d the old color, %d black, %d white; the first is %06lx", places[place],
          wrong, (w - 2 * EDGE) * (h - 2 * EDGE), x0, x1, y0, y1, was_old, black, white, first);
      if (place == DESKTOP && maps < 6) {          /* 48 x 16 places of it: . right, o the old color, # black, w white, ? another */
         char line[49];

         ++maps;
         for (y = 0; y < 16; ++y) {
            for (x = 0; x < 48; ++x) {
               DWORD c = shot[(EDGE + (h - 2 * EDGE - 1) * y / 15) * WIDE + EDGE + (w - 2 * EDGE - 1) * x / 47];

               line[x] = near_to(c, want) ? '.' : near_to(c, old) ? 'o' : near_to(c, 0) ? '#' : near_to(c, 0xffffff) ? 'w' : '?';
            }
            line[48] = 0;
            say("      %s", line);
         }
      }
   }
   return wrong;
}

static ID3D11RenderTargetView *target(IDXGISwapChain1 *s)
{
   static const GUID texture = { 0x6f15aaf2, 0xd208, 0x4e89, { 0x9a, 0xb4, 0x48, 0x95, 0x35, 0xd3, 0x4f, 0x9c } };
   ID3D11RenderTargetView *v = NULL;
   ID3D11Texture2D *t = NULL;

   if (SUCCEEDED(IDXGISwapChain1_GetBuffer(s, 0, &texture, (void **)&t))) {
      ID3D11Device_CreateRenderTargetView(dev, (ID3D11Resource *)t, NULL, &v);
      ID3D11Texture2D_Release(t);
   }
   return v;
}

static void finish(void)
{
   static const D3D11_QUERY_DESC d = { D3D11_QUERY_EVENT, 0 };
   DWORD start = GetTickCount();
   ID3D11Query *q = NULL;
   BOOL done = FALSE;

   if (FAILED(ID3D11Device_CreateQuery(dev, &d, &q)))
      return;
   ID3D11DeviceContext_End(ctx, (ID3D11Asynchronous *)q);
   while (ID3D11DeviceContext_GetData(ctx, (ID3D11Asynchronous *)q, &done, sizeof(done), 0) != S_OK && GetTickCount() - start < 2000)
      Sleep(1);
   ID3D11Query_Release(q);
}

static HRESULT show(IDXGISwapChain1 *s, COLORREF c, int wait)
{
   const float color[4] = { GetRValue(c) / 255.0f, GetGValue(c) / 255.0f, GetBValue(c) / 255.0f, 1 };
   ID3D11RenderTargetView *v = target(s);

   if (!v)
      return E_FAIL;
   ID3D11DeviceContext_ClearRenderTargetView(ctx, v, color);
   if (wait)
      finish();
   ID3D11DeviceContext_ClearState(ctx);
   ID3D11RenderTargetView_Release(v);
   return IDXGISwapChain1_Present(s, 0, 0);
}

static void paint(HWND win, int x, int y, int w, int h, COLORREF c)
{
   RECT r = { x, y, x + w, y + h };
   HBRUSH b = CreateSolidBrush(c);
   HDC dc = GetDC(win);

   FillRect(dc, &r, b);
   ReleaseDC(win, dc);
   DeleteObject(b);
}

/* How many of the rounds left something wrong on the desktop; -1: this kind cannot be tried. */
static int run(const KIND *k)
{
   static const short sizes[][2] = { { 640, 480 }, { 480, 360 }, { 720, 540 }, { 352, 288 }, { 560, 420 }, { 500, 500 }, { 260, 200 } };
   DXGI_SWAP_CHAIN_DESC1 d = { 640, 480, DXGI_FORMAT_B8G8R8A8_UNORM, FALSE, { 1, 0 }, DXGI_USAGE_RENDER_TARGET_OUTPUT, k->flip ? 2 : 1,
                               DXGI_SCALING_STRETCH, k->flip ? DXGI_SWAP_EFFECT_FLIP_SEQUENTIAL : DXGI_SWAP_EFFECT_DISCARD, DXGI_ALPHA_MODE_UNSPECIFIED, 0 };
   int i, j, w = 640, h = 480, bad = 0, wrong[PLACES] = { 0 }, left[PLACES], x;
   IDXGISwapChain1 *s = NULL;
   HRESULT hr = S_OK;
   HWND win;
   RECT r = { 0, 0, w + 4, h + 1 };

   say("");
   say("== %s: %s", k->name, k->text);
   AdjustWindowRect(&r, WS_OVERLAPPEDWINDOW, FALSE);
   win = CreateWindowExW(WS_EX_TOPMOST, L"window-test", L"Mocha: window test", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 16, 16, r.right - r.left,
                         r.bottom - r.top, NULL, NULL, GetModuleHandleW(NULL), NULL);
   if (!win)
      return -1;
   rest(200);
   if (k->painted)
      paint(win, 0, 0, w + 4, h + 1, palette[3]);
   if (k->d3d) {
      hr = IDXGIFactory2_CreateSwapChainForHwnd(factory, (IUnknown *)dev, win, &d, NULL, NULL, &s);
      if (FAILED(hr)) {
         say("  CreateSwapChainForHwnd: %08lx", hr);
         DestroyWindow(win);
         return -1;
      }
      show(s, palette[0], 0);
   }
   rest(200);
   for (i = 0; i < ROUNDS && SUCCEEDED(hr); ++i) {
      const COLORREF old = palette[i & 3], want = palette[(i + 1) & 3];

      if (k->resize) {
         w = sizes[(i + 1) % (sizeof(sizes) / sizeof(sizes[0]))][0];
         h = sizes[(i + 1) % (sizeof(sizes) / sizeof(sizes[0]))][1];
         r.left = r.top = 0, r.right = w + 4, r.bottom = h + 1;
         AdjustWindowRect(&r, WS_OVERLAPPEDWINDOW, FALSE);
         SetWindowPos(win, NULL, 16, 16, r.right - r.left, r.bottom - r.top, SWP_NOZORDER);
         if (s)
            hr = IDXGISwapChain1_ResizeBuffers(s, 0, w, h, DXGI_FORMAT_UNKNOWN, 0);
      }
      if (s && !k->resize)
         for (j = 0; j < 6; ++j)
            show(s, j & 1 ? old : palette[(i + 2) & 3], 0);
      if (!s)
         paint(win, 0, 0, w, h, want);
      else if (SUCCEEDED(hr) && !(SPOIL == 2 && i == 4))
         hr = show(s, want, k->wait);
      if (SPOIL == 1 && i == 4)
         paint(win, 0, 0, w, h / 3, old);
      if (FAILED(hr))
         break;
      rest(300);
      for (x = 0; x < PLACES; ++x)
         left[x] = 0;
      left[DESKTOP] = look(win, DESKTOP, w, h, want, old, 0);
      if (!k->flip)                                /* such a window has no memory of its own */
         left[OWN] = look(win, OWN, w, h, want, old, 0);
      if (left[DESKTOP] || left[OWN]) {
         ++bad;
         say("  round %d, %d x %d:", i + 1, w, h);
         look(win, DESKTOP, w, h, want, old, 1);
         if (!k->flip)
            look(win, OWN, w, h, want, old, 1);
         rest(500);
         left[LATER] = look(win, LATER, w, h, want, old, 1);
         SetWindowPos(win, NULL, 26, 22, 0, 0, SWP_NOZORDER | SWP_NOSIZE);
         rest(300);
         left[MOVED] = look(win, MOVED, w, h, want, old, 1);
         paint(win, w + 2, h, 1, 1, want);
         rest(300);
         left[TOUCHED] = look(win, TOUCHED, w, h, want, old, 1);
         if (s)
            show(s, want, k->wait);
         else
            paint(win, 0, 0, w, h, want);
         rest(300);
         left[AGAIN] = look(win, AGAIN, w, h, want, old, 1);
      }
      for (x = 0; x < PLACES; ++x)
         wrong[x] += left[x] != 0;
   }
   if (FAILED(hr))
      say("  round %d: %08lx, the device says %08lx", i + 1, hr, ID3D11Device_GetDeviceRemovedReason(dev));
   if (s)
      IDXGISwapChain1_Release(s);
   if (ctx) {
      ID3D11DeviceContext_ClearState(ctx);
      ID3D11DeviceContext_Flush(ctx);
   }
   DestroyWindow(win);
   rest(100);
   say("%s %-8s %d of %d rounds wrong; still wrong: own %d, later %d, moved %d, touched %d, again %d", bad || FAILED(hr) ? "NOT" : "OK ", k->name, bad, i,
       wrong[OWN], wrong[LATER], wrong[MOVED], wrong[TOUCHED], wrong[AGAIN]);
   return bad || FAILED(hr);
}

/* WINDOW-TEST.cmd starts this with "go" and shows the end in color. Whoever has started the program itself would see its window vanish. */
static void leave(int code)
{
   const WCHAR *line = GetCommandLineW();
   int n = 0;

   while (line[n])
      ++n;
   while (n && line[n - 1] == ' ')
      --n;
   if (n < 3 || line[n - 3] != ' ' || line[n - 2] != 'g' || line[n - 1] != 'o') {
      say("");
      say(code ? "NOT ALL GOOD, code %d. Please take a photo of this window, then close it." : "ALL GOOD. Please take a photo of this window, then close it.", code);
      Sleep(INFINITE);
   }
   ExitProcess(code);
}

void __cdecl start(void)
{
   BITMAPINFO info = { { sizeof(BITMAPINFOHEADER), WIDE, -HIGH, 1, 32, BI_RGB } };
   WNDCLASSW c = { 0, proc, 0, 0, GetModuleHandleW(NULL), NULL, LoadCursorW(NULL, (LPCWSTR)IDC_ARROW), NULL, NULL, L"window-test" };
   int i, n = 0, bad = 0, seen;
   HBITMAP b;

   out = GetStdHandle(STD_OUTPUT_HANDLE);
   record = CreateFileW(L"window-test.txt", GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
   SetThreadExecutionState(ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED);
   say("window-test 3");
   /* The tablet shows everything at 200 %. Without this Windows gives us halved places, and reading the screen takes them for real dots: version 2
    * looked at the title bar of its own window and called it wrong, even when the processor had painted it. */
   if (!SetProcessDPIAware())
      say("  Windows does not take it that this program knows about enlarged windows");
   if (record == INVALID_HANDLE_VALUE)
      say("  window-test.txt cannot be written: %lu", GetLastError());
   RegisterClassW(&c);
   shot_dc = CreateCompatibleDC(NULL);
   b = CreateDIBSection(NULL, &info, DIB_RGB_COLORS, (void **)&shot, NULL, 0);
   if (!shot_dc || !b || !SelectObject(shot_dc, b)) {
      say("NOT no memory for pictures");
      leave(3);
   }
   say("screen %d x %d as programs see it", GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN));
   if (!open()) {
      say("NOT no Direct3D 11 on our driver");
      leave(3);
   }
   for (i = 0; i < (int)(sizeof(kinds) / sizeof(kinds[0])); ++i) {
      seen = run(&kinds[i]);
      if (seen < 0)
         say("--- %s: not tried", kinds[i].name);
      else
         ++n, bad += seen;
   }
   say("");
   say("%d kinds, %d wrong", n, bad);
   leave(bad != 0);
}

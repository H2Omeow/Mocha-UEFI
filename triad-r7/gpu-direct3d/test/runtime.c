/* The scenes through Windows' own Direct3D 11. */
#include "gfx.h"

#ifndef GPU_NAME
#define GPU_NAME L"GK20A"                          /* another one: wine.py */
#endif

static ID3D11Device *dev;
static ID3D11DeviceContext *ctx;
static IDXGISwapChain *chain;

/* p: where the call has put it. Not the thing itself: the compiler may read that before the call. */
static void *made(const char *what, HRESULT hr, void *p)
{
   if (FAILED(hr) || !*(void **)p)
      say("  %s: %08lx", what, hr);
   return FAILED(hr) ? NULL : *(void **)p;
}

/* The adapter with our driver: Windows lists it like any other. */
static IDXGIAdapter1 *find(void)
{
   static const GUID factory1 = { 0x770aae78, 0xf26f, 0x4dba, { 0xa8, 0x29, 0x25, 0x3c, 0x83, 0xd1, 0xb3, 0x87 } };
   HMODULE dxgi = LoadLibraryW(L"dxgi.dll");
   HRESULT (WINAPI *create)(REFIID, void **) = dxgi ? (void *)GetProcAddress(dxgi, "CreateDXGIFactory1") : NULL;
   IDXGIFactory1 *f = NULL;
   IDXGIAdapter1 *a, *found = NULL;
   DXGI_ADAPTER_DESC1 d;
   UINT i;

   if (!create || FAILED(create(&factory1, (void **)&f)))
      return NULL;
   for (i = 0; !found && IDXGIFactory1_EnumAdapters1(f, i, &a) == S_OK; ++i) {
      if (SUCCEEDED(IDXGIAdapter1_GetDesc1(a, &d))) {
         say("  adapter %u: %ls, flags %x", i, d.Description, d.Flags);
         if (wcsstr(d.Description, GPU_NAME))
            found = a;
      }
      if (!found)
         IDXGIAdapter1_Release(a);
   }
   IDXGIFactory1_Release(f);
   return found;
}

static int open(void)
{
   HMODULE d3d = LoadLibraryW(L"d3d11.dll");
   PFN_D3D11_CREATE_DEVICE create = d3d ? (PFN_D3D11_CREATE_DEVICE)GetProcAddress(d3d, "D3D11CreateDevice") : NULL;
   static const D3D_FEATURE_LEVEL levels[] = { D3D_FEATURE_LEVEL_10_0 };
   IDXGIAdapter1 *a = find();
   D3D_FEATURE_LEVEL got = 0;
   HRESULT hr;

   if (!create || !a) {
      say("  no d3d11.dll or no adapter with our name");
      return 0;
   }
   hr = create((IDXGIAdapter *)a, D3D_DRIVER_TYPE_UNKNOWN, NULL, 0, levels, 1, D3D11_SDK_VERSION, &dev, &got, &ctx);
   say("  D3D11CreateDevice: %08lx, level %x", hr, got);
   IDXGIAdapter1_Release(a);
   return SUCCEEDED(hr);
}

static void close(void)
{
   if (chain)
      IDXGISwapChain_Release(chain);
   if (ctx) {
      ID3D11DeviceContext_ClearState(ctx);
      ID3D11DeviceContext_Flush(ctx);
      ID3D11DeviceContext_Release(ctx);
   }
   if (dev)
      ID3D11Device_Release(dev);
   chain = NULL, ctx = NULL, dev = NULL;
}

static int alive(void) { return dev && ID3D11Device_GetDeviceRemovedReason(dev) == S_OK; }

static void *texture(UINT w, UINT h, DXGI_FORMAT f, UINT bind, const void *data, UINT pitch)
{
   D3D11_TEXTURE2D_DESC d = { w, h, 1, 1, f, { 1, 0 }, bind ? D3D11_USAGE_DEFAULT : D3D11_USAGE_STAGING, bind,
                              bind ? 0 : D3D11_CPU_ACCESS_READ, 0 };
   D3D11_SUBRESOURCE_DATA s = { data, pitch, 0 };
   ID3D11Texture2D *t = NULL;

   return made("texture", ID3D11Device_CreateTexture2D(dev, &d, data ? &s : NULL, &t), &t);
}

static void *buffer(UINT bytes, UINT bind, const void *data)
{
   int constants = bind == D3D11_BIND_CONSTANT_BUFFER;
   D3D11_BUFFER_DESC d = { bytes, constants ? D3D11_USAGE_DYNAMIC : D3D11_USAGE_DEFAULT, bind, constants ? D3D11_CPU_ACCESS_WRITE : 0 };
   D3D11_SUBRESOURCE_DATA s = { data };
   ID3D11Buffer *b = NULL;

   return made("buffer", ID3D11Device_CreateBuffer(dev, &d, data ? &s : NULL, &b), &b);
}

static void *target(void *t) { ID3D11RenderTargetView *v = NULL; return made("target", ID3D11Device_CreateRenderTargetView(dev, t, NULL, &v), &v); }
static void *depth_view(void *t) { ID3D11DepthStencilView *v = NULL; return made("depth view", ID3D11Device_CreateDepthStencilView(dev, t, NULL, &v), &v); }
static void *view(void *t) { ID3D11ShaderResourceView *v = NULL; return made("view", ID3D11Device_CreateShaderResourceView(dev, t, NULL, &v), &v); }

static void *vertex_shader(const UINT *words, const UINT *file, UINT bytes)
{
   ID3D11VertexShader *s = NULL;

   return made("vertex shader", ID3D11Device_CreateVertexShader(dev, file, bytes, NULL, &s), &s);
}

static void *pixel_shader(const UINT *words, const UINT *file, UINT bytes)
{
   ID3D11PixelShader *s = NULL;

   return made("pixel shader", ID3D11Device_CreatePixelShader(dev, file, bytes, NULL, &s), &s);
}

static void *geometry_shader(const UINT *words, const UINT *file, UINT bytes)
{
   ID3D11GeometryShader *s = NULL;

   return made("geometry shader", ID3D11Device_CreateGeometryShader(dev, file, bytes, NULL, &s), &s);
}

static void *layout(const UINT *file, UINT bytes, UINT first)
{
   static const D3D11_INPUT_ELEMENT_DESC e[] = {
      { "POSITION", 0, DXGI_FORMAT_R32G32B32A32_FLOAT, 0, 0, D3D11_INPUT_PER_VERTEX_DATA, 0 },
      { "VALUE", 0, DXGI_FORMAT_R32G32B32A32_FLOAT, 0, 16, D3D11_INPUT_PER_VERTEX_DATA, 0 },
   };
   ID3D11InputLayout *l = NULL;

   return made("layout", ID3D11Device_CreateInputLayout(dev, e, 2, file, bytes, &l), &l);
}

static void *sampler(int smooth)
{
   D3D11_SAMPLER_DESC d = { smooth ? D3D11_FILTER_MIN_MAG_MIP_LINEAR : D3D11_FILTER_MIN_MAG_MIP_POINT, D3D11_TEXTURE_ADDRESS_CLAMP,
                            D3D11_TEXTURE_ADDRESS_CLAMP, D3D11_TEXTURE_ADDRESS_CLAMP, 0, 1, D3D11_COMPARISON_NEVER, { 0 }, 0, 1000 };
   ID3D11SamplerState *s = NULL;

   return made("sampler", ID3D11Device_CreateSamplerState(dev, &d, &s), &s);
}

static void *blend(int on)
{
   D3D11_BLEND_DESC d = { 0 };
   ID3D11BlendState *s = NULL;

   d.RenderTarget[0].BlendEnable = on;
   d.RenderTarget[0].SrcBlend = D3D11_BLEND_SRC_ALPHA;
   d.RenderTarget[0].DestBlend = D3D11_BLEND_INV_SRC_ALPHA;
   d.RenderTarget[0].BlendOp = D3D11_BLEND_OP_ADD;
   d.RenderTarget[0].SrcBlendAlpha = D3D11_BLEND_ONE;
   d.RenderTarget[0].DestBlendAlpha = D3D11_BLEND_ZERO;
   d.RenderTarget[0].BlendOpAlpha = D3D11_BLEND_OP_ADD;
   d.RenderTarget[0].RenderTargetWriteMask = 15;
   return made("blend state", ID3D11Device_CreateBlendState(dev, &d, &s), &s);
}

static void *depth(int on)
{
   D3D11_DEPTH_STENCIL_DESC d = { on, on ? D3D11_DEPTH_WRITE_MASK_ALL : D3D11_DEPTH_WRITE_MASK_ZERO, D3D11_COMPARISON_LESS };
   ID3D11DepthStencilState *s = NULL;

   d.FrontFace.StencilFailOp = d.FrontFace.StencilDepthFailOp = d.FrontFace.StencilPassOp = D3D11_STENCIL_OP_KEEP;
   d.FrontFace.StencilFunc = D3D11_COMPARISON_ALWAYS;
   d.BackFace = d.FrontFace;
   return made("depth state", ID3D11Device_CreateDepthStencilState(dev, &d, &s), &s);
}

static void *raster(void)
{
   D3D11_RASTERIZER_DESC d = { D3D11_FILL_SOLID, D3D11_CULL_NONE, FALSE, 0, 0, 0, TRUE };
   ID3D11RasterizerState *s = NULL;

   return made("raster state", ID3D11Device_CreateRasterizerState(dev, &d, &s), &s);
}

static void *query(int what)
{
   D3D11_QUERY_DESC d = { what ? D3D11_QUERY_OCCLUSION : D3D11_QUERY_EVENT, 0 };
   ID3D11Query *q = NULL;

   return made("query", ID3D11Device_CreateQuery(dev, &d, &q), &q);
}

static void set(const STATE *s)
{
   static const float factor[4];
   D3D11_VIEWPORT v = { 0, 0, (float)s->width, (float)s->height, 0, 1 };
   ID3D11ShaderResourceView *none[2] = { NULL, NULL };
   UINT zero = 0;

   ID3D11DeviceContext_PSSetShaderResources(ctx, 0, 2, none);
   ID3D11DeviceContext_OMSetRenderTargets(ctx, 1, (ID3D11RenderTargetView *const *)&s->target, s->depth_view);
   ID3D11DeviceContext_RSSetViewports(ctx, 1, &v);
   ID3D11DeviceContext_RSSetState(ctx, s->raster);
   ID3D11DeviceContext_OMSetBlendState(ctx, s->blend, factor, ~0u);
   ID3D11DeviceContext_OMSetDepthStencilState(ctx, s->depth, 0);
   ID3D11DeviceContext_VSSetShader(ctx, s->vs, NULL, 0);
   ID3D11DeviceContext_GSSetShader(ctx, s->gs, NULL, 0);
   ID3D11DeviceContext_PSSetShader(ctx, s->ps, NULL, 0);
   ID3D11DeviceContext_VSSetConstantBuffers(ctx, 0, 1, (ID3D11Buffer *const *)&s->constants);
   ID3D11DeviceContext_IASetInputLayout(ctx, s->layout);
   ID3D11DeviceContext_IASetPrimitiveTopology(ctx, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
   ID3D11DeviceContext_IASetVertexBuffers(ctx, 0, 1, (ID3D11Buffer *const *)&s->vertices, &s->stride, &zero);
   if (s->indices)
      ID3D11DeviceContext_IASetIndexBuffer(ctx, s->indices, DXGI_FORMAT_R16_UINT, 0);
   if (s->picture)
      ID3D11DeviceContext_PSSetShaderResources(ctx, s->slot, 1, (ID3D11ShaderResourceView *const *)&s->picture);
   if (s->sampler)
      ID3D11DeviceContext_PSSetSamplers(ctx, 0, 1, (ID3D11SamplerState *const *)&s->sampler);
}

static void clear(void *t, const float *c) { if (t) ID3D11DeviceContext_ClearRenderTargetView(ctx, t, c); }
static void clear_depth(void *t, float d) { if (t) ID3D11DeviceContext_ClearDepthStencilView(ctx, t, D3D11_CLEAR_DEPTH, d, 0); }

static void update(void *b, const void *data, UINT bytes)
{
   D3D11_MAPPED_SUBRESOURCE m;

   if (b && SUCCEEDED(ID3D11DeviceContext_Map(ctx, b, 0, D3D11_MAP_WRITE_DISCARD, 0, &m))) {
      memcpy(m.pData, data, bytes);
      ID3D11DeviceContext_Unmap(ctx, b, 0);
   }
}

static void draw(UINT count, UINT first) { ID3D11DeviceContext_Draw(ctx, count, first); }
static void draw_indexed(UINT count, UINT first, int base) { ID3D11DeviceContext_DrawIndexed(ctx, count, first, base); }
static void begin(void *q) { if (q) ID3D11DeviceContext_Begin(ctx, q); }
static void end(void *q) { if (q) ID3D11DeviceContext_End(ctx, q); }
static int answer(void *q, UINT64 *v) { *v = 0; return q && ID3D11DeviceContext_GetData(ctx, q, v, ID3D11Query_GetDataSize((ID3D11Query *)q), 0) == S_OK; }
static void copy(void *to, void *from) { if (to && from) ID3D11DeviceContext_CopyResource(ctx, to, from); }

static const void *map(void *t, UINT *pitch)
{
   D3D11_MAPPED_SUBRESOURCE m = { 0 };
   HRESULT hr = t ? ID3D11DeviceContext_Map(ctx, t, 0, D3D11_MAP_READ, 0, &m) : E_POINTER;

   *pitch = m.RowPitch;
   return made("map", hr, &m.pData);
}

static void unmap(void *t) { ID3D11DeviceContext_Unmap(ctx, t, 0); }
static void flush(void) { ID3D11DeviceContext_Flush(ctx); }

const GFX runtime = { "Direct3D 11", open, close, alive, texture, buffer, target, depth_view, view, vertex_shader, pixel_shader,
                      geometry_shader, layout, sampler, blend, depth, raster, query, set, clear, clear_depth, update, draw, draw_indexed, begin,
                      end, answer, copy, map, unmap, flush };

/* ------------------------------------------------------------------ the window */

static LRESULT CALLBACK proc(HWND w, UINT m, WPARAM a, LPARAM b)
{
   if (m == WM_CLOSE || m == WM_LBUTTONDOWN || (m == WM_KEYDOWN && a == VK_ESCAPE)) {
      PostQuitMessage(0);
      return 0;
   }
   return DefWindowProcW(w, m, a, b);
}

/* What Windows does when a program wants to show its pictures the usual way. Only the answers are of interest: whether this
 * can work at all depends on the kernel half. */
static void try_chain(HWND w, UINT width, UINT height)
{
   static const GUID dxgi_device = { 0x54ec77fa, 0x1377, 0x44e6, { 0x8c, 0x32, 0x88, 0xfd, 0x5f, 0x44, 0xc8, 0x4c } };
   static const GUID factory = { 0x7b7166ec, 0x21c7, 0x44ae, { 0xb2, 0x1a, 0xc9, 0xae, 0x32, 0x1a, 0xe3, 0x69 } };
   static const GUID texture2d = { 0x6f15aaf2, 0xd208, 0x4e89, { 0x9a, 0xb4, 0x48, 0x95, 0x35, 0xd3, 0x4f, 0x9c } };
   static const float green[4] = { 0, 0.6f, 0, 1 };
   DXGI_SWAP_CHAIN_DESC d = { { width, height, { 0, 1 }, DXGI_FORMAT_B8G8R8A8_UNORM }, { 1, 0 }, DXGI_USAGE_RENDER_TARGET_OUTPUT,
                              1, w, TRUE, DXGI_SWAP_EFFECT_DISCARD, 0 };
   IDXGIDevice *dx = NULL;
   IDXGIAdapter *a = NULL;
   IDXGIFactory *f = NULL;
   ID3D11Texture2D *back = NULL;
   void *t;
   HRESULT hr = ID3D11Device_QueryInterface(dev, &dxgi_device, (void **)&dx);

   if (SUCCEEDED(hr))
      hr = IDXGIDevice_GetAdapter(dx, &a);
   if (SUCCEEDED(hr))
      hr = IDXGIAdapter_GetParent(a, &factory, (void **)&f);
   if (SUCCEEDED(hr)) {
      hr = IDXGIFactory_CreateSwapChain(f, (IUnknown *)dev, &d, &chain);
      say("  CreateSwapChain: %08lx", hr);
   }
   if (SUCCEEDED(hr)) {
      hr = IDXGISwapChain_GetBuffer(chain, 0, &texture2d, (void **)&back);
      say("  GetBuffer: %08lx", hr);
   }
   if (SUCCEEDED(hr) && (t = target(back))) {
      clear(t, green);
      hr = IDXGISwapChain_Present(chain, 0, 0);
      say("  Present: %08lx, device %s", hr, alive() ? "alive" : "lost");
      ID3D11RenderTargetView_Release((ID3D11RenderTargetView *)t);
   }
   if (back)
      ID3D11Texture2D_Release(back);
   if (chain)
      IDXGISwapChain_Release(chain);
   chain = NULL;
   if (f)
      IDXGIFactory_Release(f);
   if (a)
      IDXGIAdapter_Release(a);
   if (dx)
      IDXGIDevice_Release(dx);
}

void window_show(void (*draw_one)(void *, UINT, UINT, double), double length)
{
   const UINT w = 640, h = 480;
   WNDCLASSW c = { 0, proc, 0, 0, GetModuleHandleW(NULL), NULL, NULL, NULL, NULL, L"mochad3d" };
   BITMAPINFO info = { { sizeof(BITMAPINFOHEADER), w, -(LONG)h, 1, 32, BI_RGB } };
   RECT r = { 0, 0, w, h };
   DWORD *dots = zeroed(w * h * 4);
   void *picture, *t, *read;
   const BYTE *p;
   HWND win;
   HDC dc;
   MSG m;
   UINT pitch, y, frames = 0;
   double start, now;
   int go = 1;

   RegisterClassW(&c);
   AdjustWindowRect(&r, WS_OVERLAPPEDWINDOW, FALSE);
   win = CreateWindowExW(WS_EX_TOPMOST, L"mochad3d", L"Mocha: drawn by the GPU", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 60, 60,
                         r.right - r.left, r.bottom - r.top, NULL, NULL, c.hInstance, NULL);
   if (!win) {
      say("  no window: %lu", GetLastError());
      return;
   }
   while (PeekMessageW(&m, NULL, 0, 0, PM_REMOVE))
      DispatchMessageW(&m);
   picture = texture(w, h, DXGI_FORMAT_B8G8R8A8_UNORM, D3D11_BIND_RENDER_TARGET, NULL, 0);
   read = texture(w, h, DXGI_FORMAT_B8G8R8A8_UNORM, 0, NULL, 0);
   t = picture ? target(picture) : NULL;
   start = seconds();
   while (go && t && read && (now = seconds() - start) < length) {
      while (PeekMessageW(&m, NULL, 0, 0, PM_REMOVE)) {
         if (m.message == WM_QUIT)
            go = 0;
         TranslateMessage(&m);
         DispatchMessageW(&m);
      }
      draw_one(t, w, h, now);
      copy(read, picture);
      p = map(read, &pitch);
      if (!p)
         break;
      for (y = 0; y < h; ++y)
         memcpy(dots + y * w, p + y * pitch, w * 4);
      unmap(read);
      dc = GetDC(win);
      SetDIBitsToDevice(dc, 0, 0, w, h, 0, 0, 0, h, dots, &info, DIB_RGB_COLORS);
      ReleaseDC(win, dc);
      ++frames;
   }
   now = seconds() - start;
   say("  %u pictures of %u x %u in the window in %d ms", frames, w, h, (int)(now * 1000));
   try_chain(win, w, h);
   DestroyWindow(win);
}

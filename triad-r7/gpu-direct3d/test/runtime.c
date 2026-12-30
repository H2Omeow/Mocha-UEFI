/* The scenes through Windows' own Direct3D 11. */
#include "gfx.h"

int asks_for_less;                                 /* 1: only 10.0 is asked for, as many programs do, whatever there is */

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
         say("  adapter %u: %ls, flags %x, %04x:%04x", i, d.Description, d.Flags, d.VendorId, d.DeviceId);
         if (wcsstr(d.Description, GPU_NAME))
            found = a;
      }
      if (!found)
         IDXGIAdapter1_Release(a);
   }
   IDXGIFactory1_Release(f);
   return found;
}

static void close(void);
static int alive(void);
static void *texture(UINT w, UINT h, DXGI_FORMAT f, UINT bind, const void *data, UINT pitch);
static void *target(void *t);
static void clear(void *t, const float *c);
static void copy(void *to, void *from);
static const void *map(void *t, UINT *pitch);
static void unmap(void *t);

static int open(void)
{
   HMODULE d3d = LoadLibraryW(L"d3d11.dll");
   PFN_D3D11_CREATE_DEVICE create = d3d ? (PFN_D3D11_CREATE_DEVICE)GetProcAddress(d3d, "D3D11CreateDevice") : NULL;
   static const D3D_FEATURE_LEVEL levels[] = { D3D_FEATURE_LEVEL_10_1, D3D_FEATURE_LEVEL_10_0 };
   int from = asks_for_less;
   IDXGIAdapter1 *a = find();
   D3D_FEATURE_LEVEL got = 0;
   HRESULT hr;

   if (!create || !a) {
      say("  no d3d11.dll or no adapter with our name");
      return 0;
   }
   hr = create((IDXGIAdapter *)a, D3D_DRIVER_TYPE_UNKNOWN, NULL, 0, levels + from, ARRAYSIZE(levels) - from, D3D11_SDK_VERSION, &dev, &got, &ctx);
   say("  D3D11CreateDevice: %08lx, level %x", hr, got);
   IDXGIAdapter1_Release(a);
   return SUCCEEDED(hr);
}

/* Programs ask in many ways: for the best there is, or for 10.0 alone. Each gets a device and draws a dot. For the small levels of old GPUs
 * Windows wants a driver for Direct3D 9, which we have not: what comes of that is only written down. */
int other_ways(void)
{
   static const struct {
      const char *what;
      UINT count;
      D3D_FEATURE_LEVEL list[7];
   } ways[] = {
      { "without a list", 0, { 0 } },
      { "10.0 alone", 1, { D3D_FEATURE_LEVEL_10_0 } },
      { "11.0 down to 9.1", 6, { D3D_FEATURE_LEVEL_11_0, D3D_FEATURE_LEVEL_10_1, D3D_FEATURE_LEVEL_10_0, D3D_FEATURE_LEVEL_9_3, D3D_FEATURE_LEVEL_9_2,
                                 D3D_FEATURE_LEVEL_9_1 } },
      { "9.3 alone (not needed)", 1, { D3D_FEATURE_LEVEL_9_3 } },
   };
   static const float colour[4] = { 0.2f, 0.4f, 0.6f, 1 };
   HMODULE d3d = LoadLibraryW(L"d3d11.dll");
   PFN_D3D11_CREATE_DEVICE create = d3d ? (PFN_D3D11_CREATE_DEVICE)GetProcAddress(d3d, "D3D11CreateDevice") : NULL;
   IDXGIAdapter1 *a = create ? find() : NULL;
   int good = a != NULL;
   UINT i;

   for (i = 0; a && i < ARRAYSIZE(ways); ++i) {
      D3D_FEATURE_LEVEL got = 0;
      const D3D_FEATURE_LEVEL one = ways[i].count == 1 ? ways[i].list[0] : 0;
      HRESULT hr = create((IDXGIAdapter *)a, D3D_DRIVER_TYPE_UNKNOWN, NULL, 0, ways[i].count ? ways[i].list : NULL, ways[i].count, D3D11_SDK_VERSION, &dev, &got, &ctx);
      const BYTE *p = NULL;
      UINT pitch, dot = 0;

      if (SUCCEEDED(hr)) {
         void *t = texture(16, 16, DXGI_FORMAT_R8G8B8A8_UNORM, D3D11_BIND_RENDER_TARGET, NULL, 0), *read = texture(16, 16, DXGI_FORMAT_R8G8B8A8_UNORM, 0, NULL, 0);
         void *v = t ? target(t) : NULL;

         if (v && read) {
            clear(v, colour);
            copy(read, t);
            p = map(read, &pitch);
            if (p) {
               memcpy(&dot, p + 15 * pitch + 60, 4);
               unmap(read);
            }
         }
         if (v)
            ID3D11RenderTargetView_Release((ID3D11RenderTargetView *)v);
         if (t)
            ID3D11Texture2D_Release((ID3D11Texture2D *)t);
         if (read)
            ID3D11Texture2D_Release((ID3D11Texture2D *)read);
      }
      say("  %s: %08lx, level %x, a dot %08x", ways[i].what, hr, got, dot);
      good &= one == D3D_FEATURE_LEVEL_9_3 || (SUCCEEDED(hr) && (one ? got == one : got >= D3D_FEATURE_LEVEL_10_0) && dot == 0xff996633 && alive());
      close();
   }
   if (a)
      IDXGIAdapter1_Release(a);
   return good;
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

   d.RenderTarget[0].BlendEnable = on == 1;
   d.RenderTarget[0].SrcBlend = D3D11_BLEND_SRC_ALPHA;
   d.RenderTarget[0].DestBlend = D3D11_BLEND_INV_SRC_ALPHA;
   d.RenderTarget[0].BlendOp = D3D11_BLEND_OP_ADD;
   d.RenderTarget[0].SrcBlendAlpha = D3D11_BLEND_ONE;
   d.RenderTarget[0].DestBlendAlpha = D3D11_BLEND_ZERO;
   d.RenderTarget[0].BlendOpAlpha = D3D11_BLEND_OP_ADD;
   d.RenderTarget[0].RenderTargetWriteMask = on == 2 ? 0 : 15;
   return made("blend state", ID3D11Device_CreateBlendState(dev, &d, &s), &s);
}

static void *depth(int what)
{
   D3D11_DEPTH_STENCIL_DESC d = { what == 1, what == 1 ? D3D11_DEPTH_WRITE_MASK_ALL : D3D11_DEPTH_WRITE_MASK_ZERO, D3D11_COMPARISON_LESS };
   ID3D11DepthStencilState *s = NULL;

   d.FrontFace.StencilFailOp = d.FrontFace.StencilDepthFailOp = d.FrontFace.StencilPassOp = D3D11_STENCIL_OP_KEEP;
   d.FrontFace.StencilFunc = what == 3 ? D3D11_COMPARISON_EQUAL : D3D11_COMPARISON_ALWAYS;
   if (what == 2)
      d.FrontFace.StencilPassOp = D3D11_STENCIL_OP_REPLACE;
   d.BackFace = d.FrontFace;
   d.StencilEnable = what >= 2;
   d.StencilReadMask = d.StencilWriteMask = 0xff;
   return made("depth state", ID3D11Device_CreateDepthStencilState(dev, &d, &s), &s);
}

static void *raster(int cut)
{
   D3D11_RASTERIZER_DESC d = { D3D11_FILL_SOLID, D3D11_CULL_NONE, FALSE, 0, 0, 0, TRUE, cut };
   ID3D11RasterizerState *s = NULL;

   return made("raster state", ID3D11Device_CreateRasterizerState(dev, &d, &s), &s);
}

/* ------------------------------------------------------------------ Direct3D 10.1 */

static int newer(void) { return dev && ID3D11Device_GetFeatureLevel(dev) >= D3D_FEATURE_LEVEL_10_1; }

static void *picture(const PICTURE *p)
{
   D3D11_TEXTURE2D_DESC d = { p->w, p->h, p->levels ? p->levels : 1, p->layers ? p->layers : 1, p->format, { p->samples ? p->samples : 1, 0 },
                              D3D11_USAGE_DEFAULT, p->bind, 0, p->cubes ? D3D11_RESOURCE_MISC_TEXTURECUBE : 0 };
   D3D11_SUBRESOURCE_DATA s[24] = { { 0 } };
   ID3D11Texture2D *t = NULL;
   UINT i;

   for (i = 0; p->data && i < d.ArraySize && i < ARRAYSIZE(s); ++i)
      s[i].pSysMem = p->data[i], s[i].SysMemPitch = p->pitch;
   return made("picture", ID3D11Device_CreateTexture2D(dev, &d, p->data ? s : NULL, &t), &t);
}

static void *blend_first(void)
{
   D3D11_BLEND_DESC d = { FALSE, TRUE };
   ID3D11BlendState *s = NULL;
   int i;

   for (i = 0; i < 8; ++i) {
      d.RenderTarget[i].BlendEnable = !i;
      d.RenderTarget[i].SrcBlend = D3D11_BLEND_SRC_ALPHA;
      d.RenderTarget[i].DestBlend = D3D11_BLEND_INV_SRC_ALPHA;
      d.RenderTarget[i].BlendOp = d.RenderTarget[i].BlendOpAlpha = D3D11_BLEND_OP_ADD;
      d.RenderTarget[i].SrcBlendAlpha = D3D11_BLEND_ONE;
      d.RenderTarget[i].DestBlendAlpha = D3D11_BLEND_ZERO;
      d.RenderTarget[i].RenderTargetWriteMask = 15;
   }
   return made("blend state for two", ID3D11Device_CreateBlendState(dev, &d, &s), &s);
}

static void resolve(void *to, void *from, DXGI_FORMAT format) { if (to && from) ID3D11DeviceContext_ResolveSubresource(ctx, to, 0, from, 0, format); }
static void convert(void *to, void *from, int whole)
{
   if (to && from && whole)
      ID3D11DeviceContext_CopyResource(ctx, to, from);
   else if (to && from)
      ID3D11DeviceContext_CopySubresourceRegion(ctx, to, 0, 0, 0, 0, from, 0, NULL);
}

static UINT quality(DXGI_FORMAT format, UINT samples)
{
   UINT n = 0, can = 0;

   ID3D11Device_CheckFormatSupport(dev, format, &can);
   if (FAILED(ID3D11Device_CheckMultisampleQualityLevels(dev, format, samples, &n)) || !n)
      return 0;
   if (!(can & D3D11_FORMAT_SUPPORT_MULTISAMPLE_RENDERTARGET)) {
      say("  format %u may have %u samples, but its support bits do not say so: %08x", format, samples, can);
      return 0;
   }
   return n;
}

/* ------------------------------------------------------------------ */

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
   ID3D11RenderTargetView *targets[2] = { s->target, s->second };
   UINT zero = 0;

   ID3D11DeviceContext_PSSetShaderResources(ctx, 0, 2, none);
   ID3D11DeviceContext_OMSetRenderTargets(ctx, s->second ? 2 : 1, targets, s->depth_view);
   ID3D11DeviceContext_RSSetViewports(ctx, 1, &v);
   ID3D11DeviceContext_RSSetState(ctx, s->raster);
   ID3D11DeviceContext_OMSetBlendState(ctx, s->blend, factor, s->keep ? s->keep : ~0u);
   ID3D11DeviceContext_OMSetDepthStencilState(ctx, s->depth, s->mark);
   if (s->frame)
      ID3D11DeviceContext_RSSetScissorRects(ctx, 1, (const D3D11_RECT *)s->frame);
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
static void clear_marks(void *t, UINT mark) { if (t) ID3D11DeviceContext_ClearDepthStencilView(ctx, t, D3D11_CLEAR_STENCIL, 0, (UINT8)mark); }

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
                      geometry_shader, layout, sampler, blend, depth, raster, query, set, clear, clear_depth, clear_marks, update, draw, draw_indexed, begin,
                      end, answer, copy, map, unmap, flush, NULL, NULL, NULL, newer, picture, blend_first, resolve, convert, quality };

/* ------------------------------------------------------------------ the window */

static LRESULT CALLBACK proc(HWND w, UINT m, WPARAM a, LPARAM b)
{
   if (m == WM_CLOSE || m == WM_LBUTTONDOWN || (m == WM_KEYDOWN && a == VK_ESCAPE)) {
      PostQuitMessage(0);
      return 0;
   }
   return DefWindowProcW(w, m, a, b);
}

/* What the desktop shows at three places of the window: does the picture get there? Windows needs a moment for it. */
static int seen(HWND w, UINT width, UINT height, COLORREF want)
{
   COLORREF have[4] = { 0 };
   POINT p[4];
   int i, k, good = 0;
   HDC dc;

   for (i = 0; i < 30 && good < 3; ++i) {
      Sleep(100);
      dc = GetDC(NULL);
      for (k = 1, good = 0; k < 4; ++k) {
         p[k].x = (LONG)width * k / 4, p[k].y = (LONG)height * k / 4;
         ClientToScreen(w, &p[k]);
         have[k] = GetPixel(dc, p[k].x, p[k].y);
         good += have[k] != CLR_INVALID && abs((int)GetRValue(have[k]) - GetRValue(want)) < 9 && abs((int)GetGValue(have[k]) - GetGValue(want)) < 9 &&
                 abs((int)GetBValue(have[k]) - GetBValue(want)) < 9;
      }
      ReleaseDC(NULL, dc);
   }
   if (good < 3)
      for (k = 1; k < 4; ++k)
         say("  at %ld, %ld the desktop shows %06lx; %06lx is right (blue, green, red)", p[k].x, p[k].y, have[k], want);
   return good == 3;
}

static void *back_of(IDXGISwapChain *s, ID3D11Texture2D **back)
{
   static const GUID texture2d = { 0x6f15aaf2, 0xd208, 0x4e89, { 0x9a, 0xb4, 0x48, 0x95, 0x35, 0xd3, 0x4f, 0x9c } };
   HRESULT hr = IDXGISwapChain_GetBuffer(s, 0, &texture2d, (void **)back);

   if (FAILED(hr))
      say("  GetBuffer: %08lx", hr);
   return SUCCEEDED(hr) ? target(*back) : NULL;
}

static void drop_back(ID3D11Texture2D **back, void **t)
{
   ID3D11DeviceContext_ClearState(ctx);
   if (*t)
      ID3D11RenderTargetView_Release((ID3D11RenderTargetView *)*t);
   if (*back)
      ID3D11Texture2D_Release(*back);
   *t = NULL;
   *back = NULL;
}

/* The way of every program: Windows gives a picture to draw on, and Present brings it to the window. Returns how far it came:
 * SHOW_CHAIN, SHOW_SEEN, SHOW_RESIZED. */
static int by_chain(HWND w, UINT width, UINT height, void (*draw_one)(void *, UINT, UINT, double), double length)
{
   static const GUID dxgi_device = { 0x54ec77fa, 0x1377, 0x44e6, { 0x8c, 0x32, 0x88, 0xfd, 0x5f, 0x44, 0xc8, 0x4c } };
   static const GUID factory = { 0x7b7166ec, 0x21c7, 0x44ae, { 0xb2, 0x1a, 0xc9, 0xae, 0x32, 0x1a, 0xe3, 0x69 } };
   static const float orange[4] = { 1, 0.6f, 0, 1 }, blue[4] = { 0, 0.2f, 1, 1 };
   DXGI_SWAP_CHAIN_DESC d = { { width, height, { 0, 1 }, DXGI_FORMAT_B8G8R8A8_UNORM }, { 1, 0 }, DXGI_USAGE_RENDER_TARGET_OUTPUT,
                              1, w, TRUE, DXGI_SWAP_EFFECT_DISCARD, 0 };
   IDXGIDevice *dx = NULL;
   IDXGIAdapter *a = NULL;
   IDXGIFactory *f = NULL;
   ID3D11Texture2D *back = NULL;
   void *t = NULL;
   UINT frames = 0;
   double start, now = 0;
   int came = 0;
   RECT r = { 0, 0, 0, 0 };
   MSG m;
   HRESULT hr = ID3D11Device_QueryInterface(dev, &dxgi_device, (void **)&dx);

   if (SUCCEEDED(hr))
      hr = IDXGIDevice_GetAdapter(dx, &a);
   if (SUCCEEDED(hr))
      hr = IDXGIAdapter_GetParent(a, &factory, (void **)&f);
   if (SUCCEEDED(hr)) {
      hr = IDXGIFactory_CreateSwapChain(f, (IUnknown *)dev, &d, &chain);
      say("  CreateSwapChain: %08lx", hr);
   }
   if (SUCCEEDED(hr) && (t = back_of(chain, &back))) {
      start = seconds();
      while (SUCCEEDED(hr) && (now = seconds() - start) < length) {
         while (PeekMessageW(&m, NULL, 0, 0, PM_REMOVE))
            DispatchMessageW(&m);
         draw_one(t, width, height, now);
         hr = IDXGISwapChain_Present(chain, 0, 0);
         ++frames;
      }
      say("  Present: %08lx, device %s; %u pictures of %u x %u through Windows in %d ms", hr, alive() ? "alive" : "lost", frames, width, height,
          (int)(now * 1000));
      if (hr == S_OK && alive())
         came |= SHOW_CHAIN;
      clear(t, orange);
      if (IDXGISwapChain_Present(chain, 0, 0) == S_OK && seen(w, width, height, RGB(255, 153, 0)))
         came |= SHOW_SEEN;

      /* another size: the old pictures go while the GPU still has them */
      clear(t, blue);
      IDXGISwapChain_Present(chain, 0, 0);
      drop_back(&back, &t);
      width = width * 3 / 4, height = height * 3 / 4;
      r.right = width, r.bottom = height;
      AdjustWindowRect(&r, WS_OVERLAPPEDWINDOW, FALSE);
      SetWindowPos(w, NULL, 0, 0, r.right - r.left, r.bottom - r.top, SWP_NOMOVE | SWP_NOZORDER);
      hr = IDXGISwapChain_ResizeBuffers(chain, 1, width, height, DXGI_FORMAT_B8G8R8A8_UNORM, 0);
      say("  ResizeBuffers: %08lx", hr);
      if (SUCCEEDED(hr) && (t = back_of(chain, &back))) {
         clear(t, blue);
         if (IDXGISwapChain_Present(chain, 0, 0) == S_OK && seen(w, width, height, RGB(0, 51, 255)) && alive())
            came |= SHOW_RESIZED;
      }
   }
   drop_back(&back, &t);
   if (chain)
      IDXGISwapChain_Release(chain);
   chain = NULL;
   if (f)
      IDXGIFactory_Release(f);
   if (a)
      IDXGIAdapter_Release(a);
   if (dx)
      IDXGIDevice_Release(dx);
   return came;
}

/* First as a program without a swap chain would: the picture is read back and painted. Then the usual way. */
int window_show(void (*draw_one)(void *, UINT, UINT, double), double length)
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
   int go = 1, came;

   /* The tablet shows everything at 200 %. Without this Windows gives us halved places, and reading the screen takes them for real dots:
    * from 2026-12-28 on the test found a mistake in a resized window that was not there. */
   SetProcessDPIAware();
   RegisterClassW(&c);
   AdjustWindowRect(&r, WS_OVERLAPPEDWINDOW, FALSE);
   win = CreateWindowExW(WS_EX_TOPMOST, L"mochad3d", L"Mocha: drawn by the GPU", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 60, 60,
                         r.right - r.left, r.bottom - r.top, NULL, NULL, c.hInstance, NULL);
   if (!win) {
      say("  no window: %lu", GetLastError());
      return 0;
   }
   while (PeekMessageW(&m, NULL, 0, 0, PM_REMOVE))
      DispatchMessageW(&m);
   picture = texture(w, h, DXGI_FORMAT_B8G8R8A8_UNORM, D3D11_BIND_RENDER_TARGET, NULL, 0);
   read = texture(w, h, DXGI_FORMAT_B8G8R8A8_UNORM, 0, NULL, 0);
   t = picture ? target(picture) : NULL;
   start = seconds();
   while (go && t && read && (now = seconds() - start) < length / 3) {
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
   say("  %u pictures of %u x %u read back and painted in %d ms", frames, w, h, (int)(now * 1000));
   came = by_chain(win, w, h, draw_one, length * 2 / 3);
   DestroyWindow(win);
   return came;
}

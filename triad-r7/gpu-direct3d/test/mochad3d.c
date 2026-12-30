/* mochad3d: does the GPU draw what Direct3D asks for? Every scene is drawn, read back and compared with what must come out.
 *
 *   mochad3d              the driver file alone, the same with Direct3D 10.1, then Windows' Direct3D 11, then a window with a turning cube
 *   mochad3d direct       only the first of these ("newer", "runtime", "window": only that one)
 *   mochad3d runtime old  through Windows' Direct3D 11 as a program that asks for 10.0 and nothing more, as many do
 *
 * Everything it says is written to mochad3d.txt in the user's temporary folder as well, every line at once to the disk. Windows does not switch the
 * screen off while it runs. */
#include "gfx.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include "shaders.h"

static HANDLE out, record = INVALID_HANDLE_VALUE;
static int tests, failed, running, stopped;    /* stopped: the GPU, in this scene */
static const GFX *g;

void say(const char *format, ...)
{
   char line[512];
   va_list a;
   DWORD n;
   int l;

   va_start(a, format);
   l = _vsnprintf(line, sizeof(line) - 3, format, a);
   va_end(a);
   if (l < 0 || l > (int)sizeof(line) - 3)
      l = sizeof(line) - 3;
   line[l++] = '\r';
   line[l++] = '\n';
   WriteFile(out, line, l, &n, NULL);
   if (record != INVALID_HANDLE_VALUE) {
      WriteFile(record, line, l, &n, NULL);
      FlushFileBuffers(record);
   }
}

void out_of_memory(void)
{
   say("out of memory");
   ExitProcess(3);
}

double seconds(void)
{
   static LARGE_INTEGER per;
   LARGE_INTEGER now;

   if (!per.QuadPart)
      QueryPerformanceFrequency(&per);
   QueryPerformanceCounter(&now);
   return (double)now.QuadPart / (double)per.QuadPart;
}

static int test(const char *name, int good)
{
   int i;

   if (stopped) {
      say("--- %s: %s: not tried", g->name, name);
      return 0;
   }
   ++tests;
   failed += !good;
   say("%s %s: %s", good ? "OK " : "NOT", g->name, name);
   if (!good && running) {
      for (i = 0; i < 30 && g->alive(); ++i)       /* Windows needs a moment to notice it */
         Sleep(100);
      if (!g->alive()) {
         stopped = 1;
         say("  the GPU stopped here. Its words:");
         gpu_words();
      }
   }
   return good;
}

/* ------------------------------------------------------------------ the scenes */

#define COUNT(a) (sizeof(a) / sizeof((a)[0]))
#define RGBA DXGI_FORMAT_R8G8B8A8_UNORM

static const float unit[16] = { 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1 };
static void *vs, *vs_n, *vs_m, *ps_c, *ps_p, *ps_s, *ps_f, *ps_l, *ps_e, *ps_w, *ps_i, *gs_p, *lay, *lay_m, *no_blend, *do_blend, *no_colour, *no_depth, *do_depth, *do_mark, *do_ask, *rast, *rast_cut, *constants, *point, *smooth;

static int prepare(void)
{
   vs = g->vertex_shader(vs_words, vs_file, sizeof(vs_file));
   ps_c = g->pixel_shader(ps_colour_words, ps_colour_file, sizeof(ps_colour_file));
   ps_p = g->pixel_shader(ps_picture_words, ps_picture_file, sizeof(ps_picture_file));
   ps_s = g->pixel_shader(ps_sums_words, ps_sums_file, sizeof(ps_sums_file));
   ps_f = g->pixel_shader(ps_flow_words, ps_flow_file, sizeof(ps_flow_file));
   ps_l = g->pixel_shader(ps_lookup_words, ps_lookup_file, sizeof(ps_lookup_file));
   gs_p = g->geometry_shader(gs_words, gs_file, sizeof(gs_file));
   vs_n = g->vertex_shader(vs_number_words, vs_number_file, sizeof(vs_number_file));
   vs_m = g->vertex_shader(vs_mixed_words, vs_mixed_file, sizeof(vs_mixed_file));
   ps_e = g->pixel_shader(ps_side_words, ps_side_file, sizeof(ps_side_file));
   ps_w = g->pixel_shader(ps_which_words, ps_which_file, sizeof(ps_which_file));
   ps_i = g->pixel_shader(ps_face_words, ps_face_file, sizeof(ps_face_file));
   lay = g->layout(vs_file, sizeof(vs_file), 0);
   lay_m = g->layout(vs_mixed_file, sizeof(vs_mixed_file), 1);
   no_blend = g->blend(0), do_blend = g->blend(1);
   no_colour = g->blend(2);
   no_depth = g->depth(0), do_depth = g->depth(1), do_mark = g->depth(2), do_ask = g->depth(3);
   rast = g->raster(0), rast_cut = g->raster(1);
   constants = g->buffer(64, D3D11_BIND_CONSTANT_BUFFER, unit);
   point = g->sampler(0), smooth = g->sampler(1);
   return vs && ps_c && ps_p && ps_s && ps_f && ps_l && gs_p && vs_n && vs_m && ps_e && ps_w && ps_i && lay && lay_m && no_blend && do_blend && no_depth &&
          no_colour && do_depth && do_mark && do_ask && rast && rast_cut && constants && point && smooth;
}

typedef struct { void *texture, *target, *read; UINT w, h; DXGI_FORMAT format; } CANVAS;

static int canvas(CANVAS *c, UINT w, UINT h, DXGI_FORMAT format)
{
   c->w = w, c->h = h, c->format = format;
   c->texture = g->texture(w, h, format, D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE, NULL, 0);
   c->read = g->texture(w, h, format, 0, NULL, 0);
   c->target = c->texture ? g->target(c->texture) : NULL;
   return c->target && c->read;
}

static STATE usual(const CANVAS *c, void *vertices, void *ps)
{
   STATE s = { c->target, NULL, vs, ps, lay, vertices, NULL, constants, NULL, NULL, no_blend, no_depth, rast, 32, c->w, c->h };

   return s;
}

/* How many of the asked dots are not as they must be; says the first of them. dots: x, y, colour (red lowest). */
static int look(const CANVAS *c, const UINT (*dots)[3], UINT count, int off)
{
   const BYTE *p;
   UINT pitch, i, k;
   int bad = 0;

   g->copy(c->read, c->texture);
   p = g->map(c->read, &pitch);
   if (!p)
      return count;
   for (i = 0; i < count; ++i) {
      UINT have = *(const UINT *)(p + dots[i][1] * pitch + dots[i][0] * 4);

      for (k = 0; k < 32; k += 8)
         if (abs((int)(have >> k & 255) - (int)(dots[i][2] >> k & 255)) > off) {
            if (!bad++)
               say("  dot %u,%u is %08x and not %08x", dots[i][0], dots[i][1], have, dots[i][2]);
            break;
         }
   }
   g->unmap(c->read);
   return bad;
}

/* two triangles; the value runs over them from (0,0) to (1,1), or is one colour */
static void *rectangle(float x0, float y0, float x1, float y1, float z, const float *colour)
{
   float v[6][8];
   static const int corner[6][2] = { { 0, 0 }, { 1, 0 }, { 0, 1 }, { 0, 1 }, { 1, 0 }, { 1, 1 } };
   int i;

   for (i = 0; i < 6; ++i) {
      v[i][0] = corner[i][0] ? x1 : x0;
      v[i][1] = corner[i][1] ? y1 : y0;
      v[i][2] = z;
      v[i][3] = 1;
      if (colour)
         memcpy(&v[i][4], colour, 16);
      else {
         v[i][4] = (float)corner[i][0];
         v[i][5] = (float)corner[i][1];
         v[i][6] = 0;
         v[i][7] = 1;
      }
   }
   return g->buffer(sizeof(v), D3D11_BIND_VERTEX_BUFFER, v);
}

static const float black[4] = { 0, 0, 0, 1 }, red[4] = { 1, 0, 0, 1 }, green[4] = { 0, 1, 0, 1 }, half_blue[4] = { 0, 0, 1, 0.5f };

static void scene_clear(void)
{
   static const float c[4] = { 0.25f, 0.5f, 0.75f, 1 };
   static const UINT dots[][3] = { { 0, 0, 0xffbf8040 }, { 63, 0, 0xffbf8040 }, { 31, 40, 0xffbf8040 }, { 0, 63, 0xffbf8040 }, { 63, 63, 0xffbf8040 } };
   CANVAS a;

   if (!test("a picture to draw on", canvas(&a, 64, 64, RGBA)))
      return;
   g->clear(a.target, c);
   test("clear it", !look(&a, dots, COUNT(dots), 1));
}

static void scene_triangle(void)
{
   static const float v[3][8] = { { -0.5f, 0.5f, 0, 1, 1, 0, 0, 1 }, { 0.5f, 0.5f, 0, 1, 1, 0, 0, 1 }, { -0.5f, -0.5f, 0, 1, 1, 0, 0, 1 } };
   static const float w[3][8] = { { -1, 1, 0, 1, 1, 0, 0, 1 }, { 3, 1, 0, 1, 1, 2, 0, 1 }, { -1, -3, 0, 1, 1, 0, 2, 1 } };
   static const UINT dots[][3] = { { 66, 66, 0xff0000ff }, { 100, 100, 0xff0000ff }, { 180, 66, 0xff0000ff }, { 60, 60, 0xff000000 }, { 180, 180, 0xff000000 },
                                   { 10, 128, 0xff000000 }, { 250, 250, 0xff000000 } };
   static const UINT ramp[][3] = { { 0, 0, 0xff0000ff }, { 128, 0, 0xff0080ff }, { 255, 0, 0xff00ffff }, { 0, 128, 0xff8000ff }, { 128, 128, 0xff8080ff }, { 255, 255, 0xffffffff } };
   CANVAS a;
   STATE s;

   if (!canvas(&a, 256, 256, RGBA))
      return;
   s = usual(&a, g->buffer(sizeof(v), D3D11_BIND_VERTEX_BUFFER, v), ps_c);
   g->clear(a.target, black);
   g->set(&s);
   g->draw(3, 0);
   test("a triangle", !look(&a, dots, COUNT(dots), 1));
   s.vertices = g->buffer(sizeof(w), D3D11_BIND_VERTEX_BUFFER, w);
   g->set(&s);
   g->draw(3, 0);
   test("colours that run over it", !look(&a, ramp, COUNT(ramp), 2));
}

static void scene_sums(void)
{
   CANVAS a;
   STATE s;
   const BYTE *p;
   UINT pitch, x, y, k;
   int bad = 0;

   if (!canvas(&a, 32, 32, DXGI_FORMAT_R32G32B32A32_FLOAT))
      return;
   s = usual(&a, rectangle(-1, 1, 1, -1, 0, NULL), ps_s);
   g->clear(a.target, red);
   g->set(&s);
   g->draw(6, 0);
   g->copy(a.read, a.texture);
   p = g->map(a.read, &pitch);
   for (y = 0; p && y < 32; ++y)
      for (x = 0; x < 32; ++x) {
         const float *v = (const float *)(p + y * pitch) + x * 4;

         for (k = 0; k < 3; ++k)
            if (!(fabsf(v[k]) < 1e-3f)) {
               if (!bad++)
                  say("  sum %u at %u,%u is off by %d millionths", k, x, y, (int)(v[k] * 1e6f));
            }
         bad += v[3] != 1;
      }
   if (p)
      g->unmap(a.read);
   test("a shader with a loop, branches, division, root, power, logarithm and sine", p && !bad);
}

static float allowed = 1e-3f;                  /* so much may a number be off */

/* Draws the whole of a picture of 32 x 32 with four numbers per dot and compares it with what must be there. */
static int numbers(const STATE *s, const CANVAS *a, void (*must)(UINT x, UINT y, float v[4]))
{
   const BYTE *p;
   UINT pitch, x, y, k;
   float v[4];
   int bad = 0;

   g->clear(a->target, red);
   g->set(s);
   g->draw(6, 0);
   g->copy(a->read, a->texture);
   p = g->map(a->read, &pitch);
   for (y = 0; p && y < 32; ++y)
      for (x = 0; x < 32; ++x) {
         const float *have = (const float *)(p + y * pitch) + x * 4;

         must(x, y, v);
         for (k = 0; k < 4; ++k)
            if (!(fabsf(have[k] - v[k]) < allowed) && !bad++)
               say("  number %u at %u,%u is %d and not %d thousandths", k, x, y, (int)(have[k] * 1e3f), (int)(v[k] * 1e3f));
      }
   if (p)
      g->unmap(a->read);
   return p && !bad;
}

static void flow_must(UINT x, UINT y, float v[4])
{
   static const float first[8] = { 10, 20, 20, 35, 5, 99, 60, 99 };
   UINT k = x & 7;

   v[0] = first[k];
   v[1] = 38.f + k;
   v[2] = y >= 16 ? 0 : (x & 3) == 3 ? k : 3.f + 2 * (x & 3);
   v[3] = y >= 16 ? 0 : k * k + 1.f;
}

static UINT small_dot(UINT x, UINT y) { return (x * 50 + 10) | (y * 40 + x + 20) << 8 | (200 - x * 16 - y * 3) << 16 | 0xff000000u; }

static void lookup_must(UINT x, UINT y, float v[4])
{
   UINT here = small_dot(x & 3, y & 3), right = small_dot((x & 3) < 3 ? (x & 3) + 1 : 3, y & 3);

   v[0] = (here >> 16 & 255) / 255.f;
   v[1] = (right >> 8 & 255) / 255.f;
   v[2] = (here & 255) / 255.f;
   v[3] = 4041;
}

static void scene_programs(void)
{
   static const float v[3][8] = { { -0.5f, 0.5f, 0, 1, 1, 0, 0, 1 }, { 0.5f, 0.5f, 0, 1, 1, 0, 0, 1 }, { -0.5f, -0.5f, 0, 1, 1, 0, 0, 1 } };
   static const UINT dots[][3] = { { 66, 66, 0xff0000ff }, { 188, 188, 0xff0000ff }, { 66, 188, 0xff0000ff }, { 188, 66, 0xff0000ff }, { 60, 60, 0xff000000 },
                                   { 196, 196, 0xff000000 }, { 250, 10, 0xff000000 } };
   UINT four[4][4], x, y;
   CANVAS a, b;
   STATE s;
   void *t;

   if (!canvas(&a, 32, 32, DXGI_FORMAT_R32G32B32A32_FLOAT) || !canvas(&b, 256, 256, RGBA))
      return;
   s = usual(&a, rectangle(-1, 1, 1, -1, 0, NULL), ps_f);
   test("a shader with switches, an early return and tables", numbers(&s, &a, flow_must));
   for (y = 0; y < 4; ++y)
      for (x = 0; x < 4; ++x)
         four[y][x] = small_dot(x, y);
   t = g->texture(4, 4, RGBA, D3D11_BIND_SHADER_RESOURCE, four, 16);
   s.ps = ps_l;
   s.picture = t ? g->view(t) : NULL;
   s.sampler = point;
   s.slot = 1;
   test("a picture asked in every way", s.picture && numbers(&s, &a, lookup_must));
   s = usual(&b, g->buffer(sizeof(v), D3D11_BIND_VERTEX_BUFFER, v), ps_c);
   s.gs = gs_p;
   g->clear(b.target, black);
   g->set(&s);
   g->draw(3, 0);
   test("a geometry shader", !look(&b, dots, COUNT(dots), 1));
}

static void scene_corners(void)
{
   static const float v[4][8] = { { 9, 9, 9, 1, 9, 9, 9, 9 }, { -1, 1, 0, 1, 0.5f, 0, 0, 1 }, { 3, 1, 0, 1, 0.375f, 0, 0, 1 }, { -1, -3, 0, 1, 0.25f, 0, 0, 1 } };
   static const UINT ramp[][3] = { { 0, 0, 0xff0000ff }, { 128, 0, 0xff0080ff }, { 255, 0, 0xff00ffff }, { 0, 128, 0xff8000ff }, { 128, 128, 0xff8080ff } };
   static const UINT whole[][3] = { { 0, 0, 0xff000080 }, { 128, 128, 0xff000080 }, { 255, 0, 0xff000080 }, { 0, 255, 0xff000080 }, { 255, 255, 0xff000080 } };
   CANVAS a;
   STATE s;

   if (!canvas(&a, 256, 256, RGBA))
      return;
   s = usual(&a, NULL, ps_c);
   s.vs = vs_n;
   s.layout = NULL;
   g->clear(a.target, black);
   g->set(&s);
   g->draw(3, 8);                                             /* the count begins with 0 all the same */
   test("a triangle from nothing but the numbers of its corners", !look(&a, ramp, COUNT(ramp), 2));
   s.vs = vs_m;
   s.layout = lay_m;
   s.vertices = g->buffer(sizeof(v), D3D11_BIND_VERTEX_BUFFER, v);
   g->clear(a.target, black);
   g->set(&s);
   g->draw(3, 1);
   test("numbers and data of the corners together", !look(&a, whole, COUNT(whole), 1));
}

/* Two triangles, the second seen from behind; keep: which colours the shader is to give. */
static void sides(const char *name, void *ps, UINT keep)
{
   static const float w[6][8] = { { -1, 1, 0, 1 }, { 0, 1, 0, 1 }, { -1, -1, 0, 1 }, { 1, 1, 0, 1 }, { 0, 1, 0, 1 }, { 1, -1, 0, 1 } };
   static const UINT all[][3] = { { 4, 4, 0xff00ff40 }, { 100, 4, 0xff00ff40 }, { 251, 4, 0xffff0080 }, { 155, 4, 0xffff0080 }, { 4, 200, 0xff00ff40 },
                                  { 251, 200, 0xffff0080 }, { 128, 250, 0xff000000 } };
   UINT dots[COUNT(all)][3], i;
   CANVAS a;
   STATE s;

   if (!canvas(&a, 256, 256, RGBA))
      return;
   memcpy(dots, all, sizeof(all));
   for (i = 0; i < COUNT(all); ++i)
      dots[i][2] &= 0xff000000 | keep;
   s = usual(&a, g->buffer(sizeof(w), D3D11_BIND_VERTEX_BUFFER, w), ps);
   g->clear(a.target, black);
   g->set(&s);
   g->draw(6, 0);
   test(name, !look(&a, (const UINT (*)[3])dots, COUNT(dots), 1));
}

static void scene_which(void) { sides("which triangle it is", ps_w, 0xff); }
static void scene_face(void) { sides("which side of it is seen", ps_i, 0xffff00); }
static void scene_both(void) { sides("which triangle it is and which side of it is seen", ps_e, 0xffffff); }

static UINT noise(UINT x, UINT y) { return (x * 73856093u ^ y * 19349663u ^ (x * y + 12345u) * 83492791u) | 0xff000000u; }

static void scene_pictures(void)
{
   enum { W = 200, H = 120 };
   static UINT data[H][W];
   static const UINT four[4] = { 0xff0000ff, 0xff00ff00, 0xffff0000, 0xffffffff };
   static const UINT dots[][3] = { { 15, 15, 0xff0000ff }, { 48, 15, 0xff00ff00 }, { 15, 48, 0xffff0000 }, { 48, 48, 0xffffffff }, { 31, 31, 0xff0000ff }, { 32, 32, 0xffffffff } };
   static const UINT soft[][3] = { { 0, 0, 0xff0000ff }, { 63, 63, 0xffffffff }, { 32, 0, 0xff00837c } };
   CANVAS a, b;
   STATE s;
   const BYTE *p;
   UINT x, y, pitch;
   int bad = 0;
   void *t;

   if (!canvas(&a, 64, 64, RGBA) || !canvas(&b, W, H, RGBA))
      return;
   s = usual(&a, rectangle(-1, 1, 1, -1, 0, NULL), ps_p);
   t = g->texture(2, 2, RGBA, D3D11_BIND_SHADER_RESOURCE, four, 8);
   s.picture = t ? g->view(t) : NULL;
   s.sampler = point;
   if (!test("a picture to draw with", s.picture != NULL))
      return;
   g->clear(a.target, black);
   g->set(&s);
   g->draw(6, 0);
   test("four dots drawn large", !look(&a, dots, COUNT(dots), 1));
   s.sampler = smooth;
   g->set(&s);
   g->draw(6, 0);
   test("the same, smooth", !look(&a, soft, COUNT(soft), 6));
   for (y = 0; y < H; ++y)
      for (x = 0; x < W; ++x)
         data[y][x] = noise(x, y);
   t = g->texture(W, H, RGBA, D3D11_BIND_SHADER_RESOURCE, data, W * 4);
   s = usual(&b, s.vertices, ps_p);
   s.picture = t ? g->view(t) : NULL;
   s.sampler = point;
   if (!s.picture)
      return;
   g->set(&s);
   g->draw(6, 0);
   g->copy(b.read, b.texture);
   p = g->map(b.read, &pitch);
   for (y = 0; p && y < H; ++y)
      for (x = 0; x < W; ++x)
         if (((const UINT *)(p + y * pitch))[x] != data[y][x] && !bad++)
            say("  dot %u,%u is %08x and not %08x", x, y, ((const UINT *)(p + y * pitch))[x], data[y][x]);
   if (p)
      g->unmap(b.read);
   test("24000 different dots, one to one", p && !bad);
}

static void scene_depth(void)
{
   static const UINT dots[][3] = { { 16, 32, 0xff0000ff }, { 32, 32, 0xff0000ff }, { 56, 32, 0xff00ff00 } };
   static const UINT without[][3] = { { 16, 32, 0xff0000ff }, { 32, 32, 0xff00ff00 }, { 56, 32, 0xff00ff00 } };
   CANVAS a;
   STATE s;
   void *near_one = rectangle(-1, 1, 0.5f, -1, 0.25f, red), *far_one = rectangle(-0.25f, 1, 1, -1, 0.75f, green), *t, *d;

   if (!canvas(&a, 64, 64, RGBA))
      return;
   t = g->texture(64, 64, DXGI_FORMAT_D24_UNORM_S8_UINT, D3D11_BIND_DEPTH_STENCIL, NULL, 0);
   d = t ? g->depth_view(t) : NULL;
   if (!test("a depth buffer", d != NULL))
      return;
   s = usual(&a, near_one, ps_c);
   s.depth_view = d;
   s.depth = do_depth;
   g->clear(a.target, black);
   g->clear_depth(d, 1);
   g->set(&s);
   g->draw(6, 0);
   s.vertices = far_one;
   g->set(&s);
   g->draw(6, 0);
   test("the nearer one stays in front", !look(&a, dots, COUNT(dots), 1));
   g->clear(a.target, black);
   s.depth = no_depth;
   s.vertices = near_one;
   g->set(&s);
   g->draw(6, 0);
   s.vertices = far_one;
   g->set(&s);
   g->draw(6, 0);
   test("without depth the later one does", !look(&a, without, COUNT(without), 1));
}

/* As programs cut out what they draw: first the shape goes into the stencil and nothing into the colours, then only that place is drawn. */
static void scene_stencil(void)
{
   static const UINT inside[][3] = { { 32, 32, 0xff00ff00 }, { 17, 17, 0xff00ff00 }, { 46, 46, 0xff00ff00 }, { 14, 32, 0xff000000 }, { 32, 49, 0xff000000 }, { 0, 0, 0xff000000 } };
   static const UINT none[][3] = { { 32, 32, 0xff000000 }, { 0, 0, 0xff000000 }, { 63, 63, 0xff000000 } }, all[][3] = { { 32, 32, 0xff00ff00 }, { 0, 0, 0xff00ff00 }, { 63, 63, 0xff00ff00 } };
   static const UINT framed[][3] = { { 8, 4, 0xff0000ff }, { 39, 23, 0xff0000ff }, { 7, 4, 0xff000000 }, { 8, 3, 0xff000000 }, { 40, 23, 0xff000000 }, { 39, 24, 0xff000000 } };
   static const LONG frame[4] = { 8, 4, 40, 24 };
   void *shape = rectangle(-0.5f, 0.5f, 0.5f, -0.5f, 0.5f, red), *whole = rectangle(-1, 1, 1, -1, 0.5f, green), *t, *d;
   CANVAS a;
   STATE s;
   int good;

   if (!canvas(&a, 64, 64, RGBA))
      return;
   t = g->texture(64, 64, DXGI_FORMAT_D24_UNORM_S8_UINT, D3D11_BIND_DEPTH_STENCIL, NULL, 0);
   d = t ? g->depth_view(t) : NULL;
   if (d) {
      s = usual(&a, shape, ps_c);
      s.depth_view = d;
      s.depth = do_mark;
      s.blend = no_colour;
      s.mark = 5;
      g->clear(a.target, black);
      g->clear_depth(d, 1);
      g->clear_marks(d, 1);
      g->set(&s);
      g->draw(6, 0);
      test("a shape that writes no colour", !look(&a, none, COUNT(none), 0));
      s.vertices = whole;
      s.depth = do_ask;
      s.blend = no_blend;
      g->set(&s);
      g->draw(6, 0);
      test("only inside the shape in the stencil", !look(&a, inside, COUNT(inside), 1));
      g->clear(a.target, black);
      g->clear_marks(d, 7);
      g->set(&s);
      g->draw(6, 0);
      good = !look(&a, none, COUNT(none), 1);
      s.mark = 7;
      g->set(&s);
      g->draw(6, 0);
      test("the stencil can be cleared", !look(&a, all, COUNT(all), 1) && good);
   }
   s = usual(&a, rectangle(-1, 1, 1, -1, 0, red), ps_c);
   s.raster = rast_cut;
   s.frame = frame;
   g->clear(a.target, black);
   g->set(&s);
   g->draw(6, 0);
   test("only inside a frame", !look(&a, framed, COUNT(framed), 1));
}

static void scene_blend(void)
{
   static const UINT dots[][3] = { { 5, 5, 0xff0000ff }, { 32, 32, 0x80800080 } };
   CANVAS a;
   STATE s;

   if (!canvas(&a, 64, 64, RGBA))
      return;
   s = usual(&a, rectangle(-0.5f, 0.5f, 0.5f, -0.5f, 0, half_blue), ps_c);
   s.blend = do_blend;
   g->clear(a.target, red);
   g->set(&s);
   g->draw(6, 0);
   test("half through", !look(&a, dots, COUNT(dots), 1));
}

/* The same corners in four places: the constants change between the draws of one batch. */
static void scene_constants(void)
{
   static const UINT dots[][3] = { { 16, 16, 0xff00ff00 }, { 48, 16, 0xff00ff00 }, { 16, 48, 0xff00ff00 }, { 48, 48, 0xff00ff00 }, { 32, 32, 0xff000000 },
                                   { 2, 2, 0xff000000 } };
   static const float v[4][8] = { { -0.25f, 0.25f, 0, 1, 0, 1, 0, 1 }, { 0.25f, 0.25f, 0, 1, 0, 1, 0, 1 }, { -0.25f, -0.25f, 0, 1, 0, 1, 0, 1 },
                                  { 0.25f, -0.25f, 0, 1, 0, 1, 0, 1 } };
   static const USHORT i[6] = { 0, 1, 2, 2, 1, 3 };
   CANVAS a;
   STATE s;
   float m[16];
   int k;

   if (!canvas(&a, 64, 64, RGBA))
      return;
   s = usual(&a, g->buffer(sizeof(v), D3D11_BIND_VERTEX_BUFFER, v), ps_c);
   s.indices = g->buffer(sizeof(i), D3D11_BIND_INDEX_BUFFER, i);
   g->clear(a.target, black);
   g->set(&s);
   memcpy(m, unit, sizeof(m));
   for (k = 0; k < 4; ++k) {
      m[3] = k & 1 ? 0.5f : -0.5f;
      m[7] = k & 2 ? 0.5f : -0.5f;
      g->update(constants, m, sizeof(m));
      g->draw_indexed(6, 0, 0);
   }
   g->update(constants, unit, sizeof(unit));
   test("one rectangle in four places", !look(&a, dots, COUNT(dots), 1));
}

static void scene_queries(void)
{
   CANVAS a;
   STATE s;
   void *count, *done;
   UINT64 v = 0;
   double t;

   if (!canvas(&a, 128, 128, RGBA))
      return;
   s = usual(&a, rectangle(-0.5f, 0.5f, 0.5f, -0.5f, 0, red), ps_c);
   count = g->query(1), done = g->query(0);
   if (!count || !done)
      return;
   g->set(&s);
   g->begin(count);
   g->draw(6, 0);
   g->end(count);
   g->end(done);
   g->flush();
   for (t = seconds(); !g->answer(done, &v) && seconds() - t < 3;)
      Sleep(1);
   test("the GPU says when it is done", v != 0);
   for (t = seconds(); !g->answer(count, &v) && seconds() - t < 3;)
      Sleep(1);
   if (!test("and how many dots it drew", v == 64 * 64))
      say("  %u and not 4096", (UINT)v);
}

/* ------------------------------------------------------------------ Direct3D 10.1 */

static void *vs_h, *ps_ga, *ps_lo, *ps_ab, *ps_sa, *ps_nu, *ps_pl, *ps_co, *ps_ma, *ps_cu, *ps_tw, *lay_h, *blend_1;

static int prepare_new(void)
{
   vs_h = g->vertex_shader(vs_high_words, vs_high_file, sizeof(vs_high_file));
   ps_ga = g->pixel_shader(ps_gather_words, ps_gather_file, sizeof(ps_gather_file));
   ps_lo = g->pixel_shader(ps_lod_words, ps_lod_file, sizeof(ps_lod_file));
   ps_ab = g->pixel_shader(ps_about_words, ps_about_file, sizeof(ps_about_file));
   ps_sa = g->pixel_shader(ps_samples_words, ps_samples_file, sizeof(ps_samples_file));
   ps_nu = g->pixel_shader(ps_number_words, ps_number_file, sizeof(ps_number_file));
   ps_pl = g->pixel_shader(ps_place_words, ps_place_file, sizeof(ps_place_file));
   ps_co = g->pixel_shader(ps_covered_words, ps_covered_file, sizeof(ps_covered_file));
   ps_ma = g->pixel_shader(ps_mask_words, ps_mask_file, sizeof(ps_mask_file));
   ps_cu = g->pixel_shader(ps_cube_words, ps_cube_file, sizeof(ps_cube_file));
   ps_tw = g->pixel_shader(ps_two_words, ps_two_file, sizeof(ps_two_file));
   lay_h = g->layout(vs_high_file, sizeof(vs_high_file), 20);
   blend_1 = g->blend_first();
   return vs_h && ps_ga && ps_lo && ps_ab && ps_sa && ps_nu && ps_pl && ps_co && ps_ma && ps_cu && ps_tw && lay_h && blend_1;
}

/* Where the four samples of a dot lie, seen from its middle: Microsoft's usual places. */
static const float places[4][2] = { { -0.125f, -0.375f }, { 0.375f, -0.125f }, { -0.375f, 0.125f }, { 0.125f, 0.375f } };

static UINT clamp3(int v) { return v < 0 ? 0 : v > 3 ? 3 : (UINT)v; }
static UINT gather_dot(UINT x, UINT y) { return (x * 40 + y * 11 + 7) | 0x123400 | 0xff000000u; }
static float gather_red(int x, int y) { return (gather_dot(clamp3(x), clamp3(y)) & 255) / 255.f; }

static void gather_must(UINT x, UINT y, float v[4])
{
   int i = x & 3, j = y & 3, k;
   float a[4] = { gather_red(i, j + 1), gather_red(i + 1, j + 1), gather_red(i + 1, j), gather_red(i, j) };
   float b[4] = { gather_red(i + 1, j), gather_red(i + 2, j), gather_red(i + 2, j - 1), gather_red(i + 1, j - 1) };

   for (k = 0; k < 4; ++k)
      v[k] = a[k] + 10 * b[3 - k];
}

static void lod_must(UINT x, UINT y, float v[4]) { v[0] = v[1] = 1, v[2] = 3, v[3] = 4; }

static void about_must(UINT x, UINT y, float v[4])
{
   v[0] = 4, v[1] = 1;
   v[2] = y < 16 ? places[x & 3][0] : 0;
   v[3] = y < 16 ? places[x & 3][1] : 0;
}

static void about_two_must(UINT x, UINT y, float v[4])
{
   v[0] = 2, v[1] = 1;
   v[2] = v[3] = y < 16 && (x & 3) < 2 ? (x & 1 ? 0.25f : -0.25f) : 0;
}

/* A picture with four samples for each dot, or two, and what is needed to draw on it and to ask it */
typedef struct { void *picture, *target, *view; } SAMPLES;

static int several(SAMPLES *m, UINT samples)
{
   PICTURE p = { 32, 32, 1, 1, samples, D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE, 0, RGBA };

   m->picture = g->picture(&p);
   m->target = m->picture ? g->target(m->picture) : NULL;
   m->view = m->picture ? g->view(m->picture) : NULL;
   return m->target && m->view;
}

static void scene_ask(void)
{
   PICTURE sizes = { 64, 64, 1, 4, 1, D3D11_BIND_SHADER_RESOURCE, 0, RGBA };
   UINT four[4][4], x, y;
   SAMPLES m, two;
   CANVAS a;
   STATE s;
   void *t;

   if (!canvas(&a, 32, 32, DXGI_FORMAT_R32G32B32A32_FLOAT))
      return;
   for (y = 0; y < 4; ++y)
      for (x = 0; x < 4; ++x)
         four[y][x] = gather_dot(x, y);
   t = g->texture(4, 4, RGBA, D3D11_BIND_SHADER_RESOURCE, four, 16);
   s = usual(&a, rectangle(-1, 1, 1, -1, 0, NULL), ps_ga);
   s.picture = t ? g->view(t) : NULL;
   s.sampler = point;
   s.slot = 1;
   test("four neighbours at once", s.picture && numbers(&s, &a, gather_must));
   t = g->picture(&sizes);
   s.ps = ps_lo;
   s.picture = t ? g->view(t) : NULL;
   s.sampler = smooth;
   s.slot = 0;
   allowed = 0.02f;
   test("which size of a picture fits", s.picture && numbers(&s, &a, lod_must));
   allowed = 1e-3f;
   s.ps = ps_ab;
   if (test("a picture with four samples for each dot", several(&m, 4))) {
      s.picture = m.view;
      g->clear(m.target, black);
      test("how many samples there are and where they lie", numbers(&s, &a, about_must));
   }
   if (test("a picture with two samples for each dot", several(&two, 2))) {
      s.picture = two.view;
      g->clear(two.target, black);
      test("the same with two", numbers(&s, &a, about_two_must));
   }
}

/* from dot x0,y0 to dot x1,y1 of a picture of 32 x 32; the value is the place there, from 0 to 1 */
static void *region(float x0, float y0, float x1, float y1, float z, const float *colour)
{
   float v[6][8];
   static const int corner[6][2] = { { 0, 0 }, { 1, 0 }, { 0, 1 }, { 0, 1 }, { 1, 0 }, { 1, 1 } };
   int i;

   for (i = 0; i < 6; ++i) {
      float x = corner[i][0] ? x1 : x0, y = corner[i][1] ? y1 : y0, place[4] = { x / 32, y / 32, 0, 1 };

      v[i][0] = x / 16 - 1;
      v[i][1] = 1 - y / 16;
      v[i][2] = z;
      v[i][3] = 1;
      memcpy(&v[i][4], colour ? colour : place, 16);
   }
   return g->buffer(sizeof(v), D3D11_BIND_VERTEX_BUFFER, v);
}

static int within(UINT x, UINT y, int k, float x0, float y0, float x1, float y1)
{
   float px = x + 0.5f + places[k][0], py = y + 0.5f + places[k][1];

   return px >= x0 && px < x1 && py >= y0 && py < y1;
}

/* All that lies left of x1, as one triangle. A dot on the seam of two belongs to both, and each of them asks for its value at a place of its own. */
static void *left_of(float x1)
{
   float v[3][8];
   const float corner[3][2] = { { x1, -48 }, { x1, 80 }, { -48, 16 } };
   int i;

   for (i = 0; i < 3; ++i) {
      const float x = corner[i][0], y = corner[i][1], all[8] = { x / 16 - 1, 1 - y / 16, 0, 1, x / 32, y / 32, 0, 1 };

      memcpy(v[i], all, sizeof(all));
   }
   return g->buffer(sizeof(v), D3D11_BIND_VERTEX_BUFFER, v);
}

static void edges_must(UINT x, UINT y, float v[4]) { int k; for (k = 0; k < 4; ++k) v[k] = (float)within(x, y, k, 8, 8, 16.5f, 16.25f); }
static void kept_must(UINT x, UINT y, float v[4]) { v[0] = v[2] = 1, v[1] = v[3] = 0; }
static void mask_must(UINT x, UINT y, float v[4]) { int k; for (k = 0; k < 4; ++k) v[k] = (float)((x & 3) == (UINT)k); }
static void near_must(UINT x, UINT y, float v[4]) { int k; for (k = 0; k < 4; ++k) v[k] = (float)within(x, y, k, 0, 0, 16.5f, 32); }
static void number_must(UINT x, UINT y, float v[4]) { int k; for (k = 0; k < 4; ++k) v[k] = 0.2f * (k + 1); }
static void place_must(UINT x, UINT y, float v[4]) { int k; for (k = 0; k < 4; ++k) v[k] = 0.5f + places[k][0]; }
static void covered_must(UINT x, UINT y, float v[4]) { int k; for (k = 0; k < 4; ++k) v[k] = x < 16 ? 0.5f : x == 16 && k == 2 ? 0.125f : 0; }

static void scene_samples(void)
{
   static const float c[4] = { 0.25f, 0.5f, 0.75f, 1 };
   static const UINT flat[][3] = { { 0, 0, 0xffbf8040 }, { 31, 0, 0xffbf8040 }, { 15, 20, 0xffbf8040 }, { 0, 31, 0xffbf8040 }, { 31, 31, 0xffbf8040 } };
   static const UINT edge[][3] = { { 10, 10, 0xff0000ff }, { 16, 10, 0xff000080 }, { 10, 16, 0xff000040 }, { 16, 16, 0xff000040 }, { 7, 10, 0xff000000 }, { 20, 20, 0xff000000 } };
   static const UINT edge_two[][3] = { { 10, 10, 0xff0000ff }, { 16, 10, 0xff000080 }, { 10, 16, 0xff000080 }, { 16, 16, 0xff000080 }, { 7, 10, 0xff000000 }, { 20, 20, 0xff000000 } };
   PICTURE depth = { 32, 32, 1, 1, 4, D3D11_BIND_DEPTH_STENCIL, 0, DXGI_FORMAT_D24_UNORM_S8_UINT };
   void *all = region(0, 0, 32, 32, 0, NULL), *all_red = region(0, 0, 32, 32, 0, red), *t, *d;
   SAMPLES m, two;
   CANVAS a, b, on;
   STATE s, r;

   if (!canvas(&a, 32, 32, DXGI_FORMAT_R32G32B32A32_FLOAT) || !canvas(&b, 32, 32, RGBA))
      return;
   if (several(&two, 2)) {
      g->clear(two.target, c);
      g->resolve(b.texture, two.picture, RGBA);
      test("two samples become one", !look(&b, flat, COUNT(flat), 1));
      s = usual(&b, region(8, 8, 16.5f, 16.5f, 0, red), ps_c);
      s.target = two.target;
      g->clear(two.target, black);
      g->set(&s);
      g->draw(6, 0);
      g->resolve(b.texture, two.picture, RGBA);
      test("soft edges with two", !look(&b, edge_two, COUNT(edge_two), 2));
   }
   if (!several(&m, 4))
      return;
   on = b;
   on.target = m.target;
   r = usual(&a, all, ps_sa);
   r.picture = m.view;
   g->clear(m.target, c);
   g->resolve(b.texture, m.picture, RGBA);
   test("four samples become one", !look(&b, flat, COUNT(flat), 1));

   s = usual(&on, region(8, 8, 16.5f, 16.25f, 0, red), ps_c);
   g->clear(m.target, black);
   g->set(&s);
   g->draw(6, 0);
   test("edges between the samples", numbers(&r, &a, edges_must));
   g->resolve(b.texture, m.picture, RGBA);
   test("soft edges", !look(&b, edge, COUNT(edge), 2));

   s = usual(&on, all_red, ps_c);
   s.keep = 5;
   g->clear(m.target, black);
   g->set(&s);
   g->draw(6, 0);
   test("only some samples are written", numbers(&r, &a, kept_must));
   s.keep = 0;
   s.ps = ps_ma;
   g->clear(m.target, black);
   g->set(&s);
   g->draw(6, 0);
   test("the shader says which ones", numbers(&r, &a, mask_must));

   t = g->picture(&depth);
   d = t ? g->depth_view(t) : NULL;
   if (test("a depth buffer with four samples", d != NULL)) {
      s = usual(&on, region(0, 0, 16.5f, 32, 0.25f, red), ps_c);
      s.depth_view = d;
      s.depth = do_depth;
      g->clear(m.target, black);
      g->clear_depth(d, 1);
      g->set(&s);
      g->draw(6, 0);
      s.vertices = region(0, 0, 32, 32, 0.75f, green);
      g->set(&s);
      g->draw(6, 0);
      test("the nearer one stays in front in every sample", numbers(&r, &a, near_must));
   }

   s = usual(&on, all, ps_nu);
   g->clear(m.target, black);
   g->set(&s);
   g->draw(6, 0);
   test("the shader runs for each sample", numbers(&r, &a, number_must));
   s.ps = ps_pl;
   g->clear(m.target, black);
   g->set(&s);
   g->draw(6, 0);
   allowed = 0.01f;
   test("a value at the place of each sample", numbers(&r, &a, place_must));
   s.ps = ps_co;
   s.vertices = left_of(16.25f);
   g->clear(m.target, black);
   g->set(&s);
   g->draw(3, 0);
   allowed = 0.13f;
   test("a value at a place that is covered", numbers(&r, &a, covered_must));
   allowed = 1e-3f;
}

static UINT cube_dot(UINT layer) { return (layer * 20 + 5) | (255 - layer * 20) << 8 | (layer * 3) << 16 | 0xff000000u; }

static void cubes_must(UINT x, UINT y, float v[4])
{
   UINT face = y & 7, dot = face < 6 ? cube_dot((x & 1) * 6 + face) : 0, k;

   for (k = 0; k < 4; ++k)
      v[k] = (dot >> 8 * k & 255) / 255.f;
}

static void scene_new_pictures(void)
{
   static const DXGI_FORMAT usual_ones[] = { RGBA, DXGI_FORMAT_R8G8B8A8_UNORM_SRGB, DXGI_FORMAT_B8G8R8A8_UNORM, DXGI_FORMAT_R8_UNORM, DXGI_FORMAT_R8G8_UNORM,
                                             DXGI_FORMAT_R10G10B10A2_UNORM, DXGI_FORMAT_R11G11B10_FLOAT, DXGI_FORMAT_R16_FLOAT, DXGI_FORMAT_R16G16B16A16_FLOAT,
                                             DXGI_FORMAT_R32_FLOAT, DXGI_FORMAT_D24_UNORM_S8_UINT, DXGI_FORMAT_D32_FLOAT, DXGI_FORMAT_D16_UNORM };
   static const UINT through[][3] = { { 5, 5, 0xff0000ff }, { 32, 32, 0x80800080 } }, whole[][3] = { { 5, 5, 0xff0000ff }, { 32, 32, 0x80ff0000 } };
   static const float v[3][8] = { { -0.5f, 0.5f, 0, 1, 1, 0, 0, 1 }, { 0.5f, 0.5f, 0, 1, 1, 0, 0, 1 }, { -0.5f, -0.5f, 0, 1, 1, 0, 0, 1 } };
   static const UINT corner[][3] = { { 18, 18, 0xff0000ff }, { 40, 18, 0xff0000ff }, { 14, 14, 0xff000000 }, { 46, 46, 0xff000000 } };
   PICTURE cubes = { 2, 2, 12, 1, 1, D3D11_BIND_SHADER_RESOURCE, 1, RGBA }, packed = { 16, 16, 1, 1, 1, D3D11_BIND_SHADER_RESOURCE, 0, DXGI_FORMAT_BC1_UNORM },
           blocks = { 4, 4, 1, 1, 1, D3D11_BIND_SHADER_RESOURCE, 0, DXGI_FORMAT_R16G16B16A16_UINT };
   UINT sides[12][4], i, k, missing[2] = { 0, 0 }, dots[16][3], pitch;
   USHORT block[4][4][4];
   const void *each[12], *one[1] = { block };
   const BYTE *p;
   CANVAS a, b, c;
   STATE s;
   void *t, *n, *back, *read;
   int good;

   for (k = 0; k < 2; ++k)
      for (i = 0; i < COUNT(usual_ones); ++i)
         if (!g->quality(usual_ones[i], 4 >> k) && !missing[k]++)
            say("  format %u is the first without %u samples", usual_ones[i], 4 >> k);
   test("four samples for the usual formats", !missing[0]);
   test("two samples for the usual formats", !missing[1]);
   if (!canvas(&a, 32, 32, DXGI_FORMAT_R32G32B32A32_FLOAT) || !canvas(&b, 64, 64, RGBA) || !canvas(&c, 64, 64, RGBA))
      return;

   for (i = 0; i < 12; ++i) {
      for (k = 0; k < 4; ++k)
         sides[i][k] = cube_dot(i);
      each[i] = sides[i];
   }
   cubes.data = each, cubes.pitch = 8;
   t = g->picture(&cubes);
   s = usual(&a, rectangle(-1, 1, 1, -1, 0, NULL), ps_cu);
   s.picture = t ? g->view(t) : NULL;
   s.sampler = point;
   if (test("two cubes in one picture", s.picture != NULL))
      test("all their sides", numbers(&s, &a, cubes_must));

   s = usual(&b, rectangle(-0.5f, 0.5f, 0.5f, -0.5f, 0, half_blue), ps_tw);
   s.second = c.target;
   s.blend = blend_1;
   g->clear(b.target, red);
   g->clear(c.target, red);
   g->set(&s);
   g->draw(6, 0);
   good = !look(&b, through, COUNT(through), 1);
   test("two targets, one half through and one not", !look(&c, whole, COUNT(whole), 1) && good);

   s = usual(&b, g->buffer(sizeof(v), D3D11_BIND_VERTEX_BUFFER, v), ps_c);
   s.vs = vs_h;
   s.layout = lay_h;
   g->clear(b.target, black);
   g->set(&s);
   g->draw(3, 0);
   test("corners with more than sixteen registers", !look(&b, corner, COUNT(corner), 1));

   for (i = 0; i < 16; ++i) {                                 /* a block of one colour: five bits red, all of blue */
      UINT five = (i % 4) * 8 + i / 4 * 2;

      block[i / 4][i % 4][0] = (USHORT)(five << 11 | 31);
      block[i / 4][i % 4][1] = 0;
      block[i / 4][i % 4][2] = block[i / 4][i % 4][3] = 0;
      dots[i][0] = i % 4 * 16 + 8;
      dots[i][1] = i / 4 * 16 + 8;
      dots[i][2] = 0xffff0000u | five << 3 | five >> 2;
   }
   blocks.data = one, blocks.pitch = 32;
   n = g->picture(&blocks);
   blocks.data = NULL;
   t = g->picture(&packed), back = g->picture(&blocks), read = g->texture(4, 4, DXGI_FORMAT_R16G16B16A16_UINT, 0, NULL, 0);
   if (!test("a compressed picture", n && t && back && read))
      return;
   g->convert(t, n, 0);
   g->convert(back, t, 1);
   g->copy(read, back);
   p = g->map(read, &pitch);
   for (good = p != NULL, i = 0; p && good && i < 32; ++i) {
      UINT is = ((const UINT *)(p + i / 8 * pitch))[i % 8];

      good = is == ((UINT *)block)[i];
      if (!good)
         say("  word %u is %08x and not %08x", i, is, ((UINT *)block)[i]);
   }
   if (p)
      g->unmap(read);
   test("numbers become a compressed picture and numbers again", good);
   s = usual(&b, rectangle(-1, 1, 1, -1, 0, NULL), ps_p);
   s.picture = g->view(t);
   s.sampler = point;
   g->clear(b.target, black);
   g->set(&s);
   g->draw(6, 0);
   test("and it can be drawn with", !look(&b, (const UINT (*)[3])dots, 16, 2));
}

/* ------------------------------------------------------------------ a cube, for the speed and for the eye */

static void *cube_corners, *cube_indices, *cube_picture, *cube_depth;
static UINT cube_w, cube_h;

static int cube_make(UINT w, UINT h)
{
   static const float side[6][3][3] = {        /* middle, to the right, up */
      { { 0, 0, -1 }, { 1, 0, 0 }, { 0, 1, 0 } }, { { 0, 0, 1 }, { -1, 0, 0 }, { 0, 1, 0 } }, { { -1, 0, 0 }, { 0, 0, -1 }, { 0, 1, 0 } },
      { { 1, 0, 0 }, { 0, 0, 1 }, { 0, 1, 0 } }, { { 0, 1, 0 }, { 1, 0, 0 }, { 0, 0, 1 } }, { { 0, -1, 0 }, { 1, 0, 0 }, { 0, 0, -1 } } };
   static UINT dots[64][64];
   float v[24][8];
   USHORT i[36];
   int s, c, k, x, y;
   void *t;

   for (s = 0; s < 6; ++s) {
      static const USHORT order[6] = { 0, 1, 2, 2, 1, 3 };

      for (c = 0; c < 4; ++c) {
         float u = c & 1 ? 1.f : -1.f, w2 = c & 2 ? -1.f : 1.f;

         for (k = 0; k < 3; ++k)
            v[s * 4 + c][k] = side[s][0][k] + u * side[s][1][k] + w2 * side[s][2][k];
         v[s * 4 + c][3] = 1;
         v[s * 4 + c][4] = c & 1 ? 1.f : 0.f;
         v[s * 4 + c][5] = c & 2 ? 1.f : 0.f;
         v[s * 4 + c][6] = 0;
         v[s * 4 + c][7] = 1;
      }
      for (k = 0; k < 6; ++k)
         i[s * 6 + k] = (USHORT)(s * 4 + order[k]);
   }
   for (y = 0; y < 64; ++y)
      for (x = 0; x < 64; ++x) {
         int edge = x < 3 || y < 3 || x > 60 || y > 60, field = (x / 8 + y / 8) & 1;

         dots[y][x] = edge ? 0xffffffff : field ? 0xff000000u | (UINT)(255 - x * 3) << 16 | 0x8000 | (UINT)(y * 3) : 0xff203040u;
      }
   cube_corners = g->buffer(sizeof(v), D3D11_BIND_VERTEX_BUFFER, v);
   cube_indices = g->buffer(sizeof(i), D3D11_BIND_INDEX_BUFFER, i);
   t = g->texture(64, 64, RGBA, D3D11_BIND_SHADER_RESOURCE, dots, 256);
   cube_picture = t ? g->view(t) : NULL;
   t = g->texture(w, h, DXGI_FORMAT_D24_UNORM_S8_UINT, D3D11_BIND_DEPTH_STENCIL, NULL, 0);
   cube_depth = t ? g->depth_view(t) : NULL;
   cube_w = w, cube_h = h;
   return cube_corners && cube_indices && cube_picture && cube_depth;
}

static void cube_draw(void *target, UINT w, UINT h, double at)
{
   static const float night[4] = { 0.05f, 0.05f, 0.15f, 1 };
   STATE s = { target, cube_depth, vs, ps_p, lay, cube_corners, cube_indices, constants, cube_picture, smooth, no_blend, do_depth, rast, 32, w, h };
   float a = (float)(at * 1.1), b = (float)(at * 0.7), ca = cosf(a), sa = sinf(a), cb = cosf(b), sb = sinf(b);
   float turn[3][3] = { { ca, 0, sa }, { sa * sb, cb, -ca * sb }, { -sa * cb, sb, ca * cb } };
   float m[16], f = 1.6f, zn = 1, zf = 10, away = 4.5f;
   int k;

   for (k = 0; k < 3; ++k) {
      m[k] = turn[0][k] * f * h / w;
      m[4 + k] = turn[1][k] * f;
      m[8 + k] = turn[2][k] * zf / (zf - zn);
      m[12 + k] = turn[2][k];
   }
   m[3] = m[7] = 0;
   m[11] = (away - zn) * zf / (zf - zn);
   m[15] = away;
   g->clear(target, night);
   g->clear_depth(cube_depth, 1);
   g->update(constants, m, sizeof(m));
   g->set(&s);
   g->draw_indexed(36, 0, 0);
}

static void scene_speed(void)
{
   enum { W = 1536, H = 2048 };
   const char *few = GetEnvironmentVariableA("MOCHA_FEW", NULL, 0) ? "few" : NULL;   /* the check on the other computer */
   UINT frames = few ? 3 : 200, many = few ? 300 : 20000, i, last[1][3] = { { 0, 0, 0xff260d0d } };
   CANVAS a;
   STATE s;
   double t, u;

   if (!test("a picture of the size of the screen", canvas(&a, W, H, RGBA) && cube_make(W, H)))
      return;
   t = seconds();
   for (i = 0; i < frames; ++i) {
      cube_draw(a.target, W, H, i / 60.);
      g->flush();
   }
   test("a cube, many times", !look(&a, last, 1, 1));
   t = seconds() - t;
   if (!stopped)
      say("  %u pictures of %u x %u in %d ms: %d in a second", frames, W, H, (int)(t * 1000), (int)(frames / t));
   s = usual(&a, rectangle(-1, 1, -0.99f, 0.99f, 0, green), ps_c);
   g->update(constants, unit, sizeof(unit));
   g->set(&s);
   t = seconds();
   for (i = 0; i < many; ++i) {
      g->set(&s);
      g->draw(6, 0);
   }
   u = seconds() - t;
   last[0][2] = 0xff00ff00;
   test("many small ones", !look(&a, last, 1, 1));
   t = seconds() - t;
   if (!stopped)
      say("  %u draws in %d ms, %d ms of them the processor", many, (int)(t * 1000), (int)(u * 1000));
}

/* ------------------------------------------------------------------ */

static int open_again(void)
{
   int i;

   for (i = 0; i < 10; ++i) {
      Sleep(1000);                                 /* the GPU is started anew, which takes about two seconds */
      if (g->open() && (prepare() || g == &runtime) && (!g->newer() || prepare_new() || g == &runtime))
         return 1;
      g->close();
   }
   return 0;
}

/* What Windows does with the picture then, only the window at the end can show. */
static void scene_window(void)
{
   if (g->window)
      test("a picture for a window", g->window());
   if (g->turned && !stopped)
      test("pictures for a turned screen", g->turned());
}

static int is_desktop, scenes_of_screen;

/* Only for check.py: on the tablet the screen belongs to the desktop program. */
static void scene_screen(void)
{
   static const float w[3][8] = { { -1, 1, 0, 1, 0, 0, 0, 0 }, { 3, 1, 0, 1, 2, 0, 0, 0 }, { -1, -3, 0, 1, 0, 2, 0, 0 } };
   CANVAS a;
   STATE s;

   if (!canvas(&a, 64, 64, RGBA))
      return;
   s = usual(&a, g->buffer(sizeof(w), D3D11_BIND_VERTEX_BUFFER, w), ps_p);
   s.sampler = point;
   test("pictures for the screen", g->screen(&s, is_desktop));
}

/* If the GPU stops, this scene is over, and the next one gets a new device: one error does not hide the others. */
static void run(const GFX *which, int scenes, int window)
{
   static void (*const all[])(void) = { scene_clear, scene_triangle, scene_sums, scene_programs, scene_corners, scene_which, scene_face, scene_both,
                                        scene_pictures, scene_depth, scene_stencil, scene_blend, scene_constants, scene_queries, scene_window, scene_speed,
                                        /* from here on Direct3D 10.1 */ scene_ask, scene_samples, scene_new_pictures };
   enum { OLD = COUNT(all) - 3 };
   int before = failed, stops = 0;
   UINT i = scenes ? 0 : COUNT(all), last = OLD;

   g = which;
   say("");
   say("== %s%s", g->name, g == &runtime && asks_for_less ? ", for a program that asks for 10.0" : "");
   running = stopped = 0;
   if (g == &runtime && scenes && !asks_for_less)
      test("whichever way a program asks for a device", other_ways());
   /* Direct3D takes it well if something is missing, and the rest is worth a try; the driver alone does not */
   if (test("open", g->open()) && (test("shaders and states are made", prepare()) || g == &runtime)) {
      running = 1;
      if (g == &runtime && asks_for_less)
         test("this is Direct3D 10.0, as asked for", !g->newer());
      else if (g != &direct && test("this is Direct3D 10.1", g->newer()) && scenes && (test("shaders and states for it are made", prepare_new()) || g == &runtime))
         last = COUNT(all);
      for (;;) {
         for (; i < last && !stopped; ++i) {
            if (all[i] == scene_speed && g == &direct_new)       /* the same as before */
               continue;
            all[i]();
            if (!stopped && !g->alive())
               test("the GPU goes on after this", 0);
         }
         if (!stopped && scenes_of_screen)
            scene_screen();
         if (!stopped)
            test("the device is alive at the end", g->alive());
         if (!stopped)
            break;
         stopped = running = 0;
         g->close();
         if (++stops > 8) {
            say("  the GPU stops too often, the rest is not tried");
            break;
         }
         if (!test("open again", open_again()))
            break;
         running = 1;
      }
      if (window && running && cube_make(640, 480)) {
         int came = window_show(cube_draw, 15);

         test("Windows takes the pictures for its window", came & SHOW_CHAIN);
         test("they are seen on the desktop", came & SHOW_SEEN);
         test("and in a window of another size", came & SHOW_RESIZED);
      }
   }
   g->close();
   if (stops)
      say("== %s: the GPU stopped %d times", g->name, stops);
   say("== %s: %d wrong", g->name, failed - before);
}

static int has(const WCHAR *line, const WCHAR *word) { return wcsstr(line, word) != NULL; }

void __cdecl start(void)
{
   WCHAR path[MAX_PATH + 16], *line = GetCommandLineW(), *end = wcsrchr(line, L'"');
   int d, e, r, w;
   DWORD n = GetTempPathW(MAX_PATH, path);

   /* the name of the program itself is not one of the words */
   end = end ? end : wcschr(line, L' ');
   line = end ? end : line + wcslen(line);
   d = has(line, L"direct"), e = has(line, L"newer"), r = has(line, L"runtime"), w = has(line, L"window");
   out = GetStdHandle(STD_OUTPUT_HANDLE);
   if (n && n < MAX_PATH) {
      wcscpy(path + n, L"mochad3d.txt");
      record = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
   }
   SetThreadExecutionState(ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED);
   say("mochad3d");
   asks_for_less = has(line, L"old");
   if (has(line, L"screen")) {
      is_desktop = has(line, L"desktop");
      scenes_of_screen = 1;
   }
   if (d || !(e || r || w))
      run(&direct, !has(line, L"alone"), 0);
   if (e || !(d || r || w))
      run(&direct_new, 1, 0);
   if (r || w || !(d || e))
      run(&runtime, r || !w, w || !r);
   say("");
   say("%d tests, %d wrong", tests, failed);
   ExitProcess(failed != 0);
}

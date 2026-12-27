/* mochad3d: does the GPU draw what Direct3D asks for? Every scene is drawn, read back and compared with what must come out.
 *
 *   mochad3d              the driver file alone, then Windows' Direct3D 11, then a window with a turning cube
 *   mochad3d direct       only the first of these ("runtime", "window": only that one)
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
static void *vs, *vs_n, *vs_m, *ps_c, *ps_p, *ps_s, *ps_f, *ps_l, *ps_e, *ps_w, *ps_i, *gs_p, *lay, *lay_m, *no_blend, *do_blend, *no_depth, *do_depth, *rast, *constants, *point, *smooth;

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
   no_depth = g->depth(0), do_depth = g->depth(1);
   rast = g->raster();
   constants = g->buffer(64, D3D11_BIND_CONSTANT_BUFFER, unit);
   point = g->sampler(0), smooth = g->sampler(1);
   return vs && ps_c && ps_p && ps_s && ps_f && ps_l && gs_p && vs_n && vs_m && ps_e && ps_w && ps_i && lay && lay_m && no_blend && do_blend && no_depth &&
          do_depth && rast && constants && point && smooth;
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
            if (!(fabsf(have[k] - v[k]) < 1e-3f) && !bad++)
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
      if (g->open() && (prepare() || g == &runtime))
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
}

/* If the GPU stops, this scene is over, and the next one gets a new device: one error does not hide the others. */
static void run(const GFX *which, int scenes, int window)
{
   static void (*const all[])(void) = { scene_clear, scene_triangle, scene_sums, scene_programs, scene_corners, scene_which, scene_face, scene_both,
                                        scene_pictures, scene_depth, scene_blend, scene_constants, scene_queries, scene_window, scene_speed };
   int before = failed, stops = 0;
   UINT i = scenes ? 0 : COUNT(all);

   g = which;
   say("");
   say("== %s", g->name);
   running = stopped = 0;
   /* Direct3D takes it well if something is missing, and the rest is worth a try; the driver alone does not */
   if (test("open", g->open()) && (test("shaders and states are made", prepare()) || g == &runtime)) {
      running = 1;
      for (;;) {
         for (; i < COUNT(all) && !stopped; ++i) {
            all[i]();
            if (!stopped && !g->alive())
               test("the GPU goes on after this", 0);
         }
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
      if (window && running && cube_make(640, 480))
         window_show(cube_draw, 15);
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
   int d, r, w;
   DWORD n = GetTempPathW(MAX_PATH, path);

   /* the name of the program itself is not one of the words */
   end = end ? end : wcschr(line, L' ');
   line = end ? end : line + wcslen(line);
   d = has(line, L"direct"), r = has(line, L"runtime"), w = has(line, L"window");
   out = GetStdHandle(STD_OUTPUT_HANDLE);
   if (n && n < MAX_PATH) {
      wcscpy(path + n, L"mochad3d.txt");
      record = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
   }
   SetThreadExecutionState(ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED);
   say("mochad3d");
   if (d || !(r || w))
      run(&direct, 1, 0);
   if (r || w || !d)
      run(&runtime, r || !(d || w), w || !(d || r));
   say("");
   say("%d tests, %d wrong", tests, failed);
   ExitProcess(failed != 0);
}

/* What the test scenes need of a graphics interface. Two interfaces give it: runtime.c is Windows' own Direct3D 11, as any
 * program uses it; direct.c calls our driver file without Direct3D in between, so that it can be told which of the two
 * is to blame. */
#pragma once
#define COBJMACROS
#include <windows.h>
#include <d3d11.h>

typedef struct {
   void *target, *depth_view, *vs, *ps, *layout, *vertices, *indices, *constants, *picture, *sampler, *blend, *depth, *raster;
   UINT stride, width, height, slot;         /* slot: the number of the picture, 0 or 1 */
   void *gs;
   void *second;                             /* another target beside the first */
   UINT keep;                                /* the samples that may be written; 0: all */
   UINT mark;                                /* what the stencil is marked with, or asked for */
   const LONG *frame;                        /* left, top, right, bottom, for a raster state that cuts */
} STATE;

/* A picture with more than one size, layer or sample. data: one for each layer, all of them for the largest size. */
typedef struct { UINT w, h, layers, levels, samples, bind; int cubes; DXGI_FORMAT format; const void *const *data; UINT pitch; } PICTURE;

typedef struct {
   const char *name;
   int (*open)(void);                        /* 1: there is a device */
   void (*close)(void);
   int (*alive)(void);
   void *(*texture)(UINT w, UINT h, DXGI_FORMAT f, UINT bind, const void *data, UINT pitch);   /* bind 0: only to be read */
   void *(*buffer)(UINT bytes, UINT bind, const void *data);                                  /* constants: may be written */
   void *(*target)(void *texture);
   void *(*depth_view)(void *texture);
   void *(*view)(void *texture);
   void *(*vertex_shader)(const UINT *words, const UINT *file, UINT bytes);
   void *(*pixel_shader)(const UINT *words, const UINT *file, UINT bytes);
   void *(*geometry_shader)(const UINT *words, const UINT *file, UINT bytes);
   void *(*layout)(const UINT *file, UINT bytes, UINT first); /* eight floats per corner: place, value; first: the register of the place */
   void *(*sampler)(int smooth);
   void *(*blend)(int on);                   /* 0: no, 1: half through, 2: no colour is written */
   void *(*depth)(int what);                 /* 0: no, 1: the nearer one stays, 2: marks the stencil, 3: only where it is marked */
   void *(*raster)(int cut);
   void *(*query)(int what);                                  /* 0: everything is drawn, 1: count of dots */
   void (*set)(const STATE *s);
   void (*clear)(void *target, const float *colour);
   void (*clear_depth)(void *depth_view, float depth);
   void (*clear_marks)(void *depth_view, UINT mark);
   void (*update)(void *constants, const void *data, UINT bytes);
   void (*draw)(UINT count, UINT first);
   void (*draw_indexed)(UINT count, UINT first, int base);
   void (*begin)(void *query);
   void (*end)(void *query);
   int (*answer)(void *query, UINT64 *value);                 /* 1: it is there */
   void (*copy)(void *to, void *from);
   const void *(*map)(void *texture, UINT *pitch);
   void (*unmap)(void *texture);
   void (*flush)(void);
   int (*window)(void);                      /* a picture goes to the memory of a window, without a window; NULL: cannot be asked */
   int (*screen)(const STATE *drawing, int desktop);      /* pictures for the screen, as Windows changes them; desktop: this program draws it */
   int (*turned)(void);                      /* pictures of programs that know nothing of it, on a turned screen */

   /* Direct3D 10.1 */
   int (*newer)(void);                       /* 1: this device has it */
   void *(*picture)(const PICTURE *p);
   void *(*blend_first)(void);               /* the first target lets half through, the second one does not */
   void (*resolve)(void *to, void *from, DXGI_FORMAT format);
   void (*convert)(void *to, void *from, int whole);    /* a compressed picture, and one that has a dot for each of its blocks */
   UINT (*quality)(DXGI_FORMAT format, UINT samples);
} GFX;

extern const GFX direct, direct_new, runtime;
extern int asks_for_less;                          /* of runtime.c, like the next one */
int other_ways(void);                              /* 1: every way to ask for a device gives one that draws */
void gpu_words(void);                       /* what the kernel driver noted about the last error */

void say(const char *format, ...);
double seconds(void);
void out_of_memory(void);
static inline void *zeroed(size_t n)
{
   void *p = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, n ? n : 1);

   if (!p)
      out_of_memory();
   return p;
}

/* runtime.c: a window that shows the picture that draw() makes, for some seconds. Returns what came true of these: */
enum { SHOW_CHAIN = 1, SHOW_SEEN = 2, SHOW_RESIZED = 4 };
int window_show(void (*draw)(void *target, UINT w, UINT h, double at), double length);

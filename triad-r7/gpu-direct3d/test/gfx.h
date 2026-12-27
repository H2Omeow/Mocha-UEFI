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
} STATE;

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
   void *(*blend)(int on);
   void *(*depth)(int on);
   void *(*raster)(void);
   void *(*query)(int what);                                  /* 0: everything is drawn, 1: count of dots */
   void (*set)(const STATE *s);
   void (*clear)(void *target, const float *colour);
   void (*clear_depth)(void *depth_view, float depth);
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
} GFX;

extern const GFX direct, runtime;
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

/* runtime.c: a window that shows the picture that draw() makes, for some seconds */
void window_show(void (*draw)(void *target, UINT w, UINT h, double at), double length);

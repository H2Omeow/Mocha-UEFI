/* A small painter for a machine without graphics acceleration: smooth shapes, gradients, glow, pictures and text into a 32-bit
 * picture in memory. Nothing in here knows Windows, except that glyph outlines come from outline() in text.c.
 *
 * Coordinates are design units (the picture this program is modelled on is 1280 x 720 of them); `sc` is pixels per unit.
 *
 * The same calls serve two purposes. painting = 1: they paint inside the clip rectangle. painting = 0: they only add up what they
 * would paint, so that ui.c finds out which boxes changed since the last time. */
#pragma once
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long long u64;
typedef long long i64;
typedef u16 W;                                                  /* a UTF-16 unit, as Windows wants it */

typedef struct { u32 *px; int w, h; } Image;                    /* top row first; 0xAARRGGBB, colours already multiplied by A */
typedef struct { int kind, n; float x0, y0, x1, y1, at[6]; u32 c[6]; } Paint;

extern Image canvas;
extern float sc, ox, oy;                                        /* pixels per unit; where the origin lies, in pixels */
extern int painting, hidden;                                    /* hidden: inside a box that the clip does not touch */
extern u32 sum;
extern int cx0, cy0, cx1, cy1;                                  /* clip, pixels */

void add(const void *data, int bytes);                          /* to the sum */
int clip_to(int x0, int y0, int x1, int y1);                    /* 0: nothing left */
int touches(float x, float y, float w, float h);                /* does the clip touch this box (units)? */

Paint flat(u32 c);
Paint lin(float x0, float y0, float x1, float y1, u32 a, u32 b);
Paint lin3(float x0, float y0, float x1, float y1, u32 a, float at, u32 m, u32 b);
Paint rad(float x, float y, float rx, float ry, u32 a, u32 b);  /* a in the middle */
Paint rad3(float x, float y, float rx, float ry, u32 a, float at, u32 m, u32 b);
u32 mix(u32 a, u32 b, float t);
u32 fade(u32 c, float alpha);

/* the path: shapes are added until it is filled or stroked, which clears it */
void move(float x, float y);
void line(float x, float y);
void quad(float x1, float y1, float x, float y);
void cubic(float x1, float y1, float x2, float y2, float x, float y);
void arc(float x, float y, float r, float from, float to);      /* degrees, clockwise from three o'clock; joins on */
void shut(void);
void rect(float x, float y, float w, float h);
void rrect(float x, float y, float w, float h, float r);
void rrect4(float x, float y, float w, float h, float tl, float tr, float br, float bl);
void circle(float x, float y, float r);
void ring(float x, float y, float w, float h, float r, float width, Paint p);    /* paints the rim of a rounded box, inside of it */
void hole(void);                                                /* the next shape is cut out of the others */
void svg(const char *d, float x, float y, float s);             /* M L H V C Q A Z, both cases; s units per path unit */
void fill(Paint p);
void stroke(float width, Paint p);                              /* round ends and corners */
void glow(float radius, Paint p);                               /* the shape as a soft light; keeps the path */
void drop_path(void);

void picture(const Image *im, float x, float y);                /* top left corner in units, pixels as they are */
Image shrink(const Image *im, int w, int h);                    /* a new picture of another size */

enum { REGULAR, BOLD, MEDIUM, FONTS };                          /* MEDIUM: the regular letters, a little thicker */
enum { LEFT, MIDDLE, RIGHT };
float width(const W *s, int font, float size);
void text(const W *s, float x, float base, int font, float size, u32 c, int align);
void text_in(const W *s, float x, float base, float room, int font, float size, u32 c);         /* with ... when too long */
float paragraph(const W *s, float x, float base, float room, float step, int font, float size, u32 c);   /* the last base line */

/* from the system */
int outline(int font, W c, float *advance, float *xy, u8 *kind, int max);       /* em = 1, y down; kind: 0 start, 1 line, 2 curve control; number of points */
void *grab(u64 bytes);                                          /* zeroed */
void drop(void *p);
enum { CORES = 4 };
void together(void (*work)(int who));                            /* work(0), and work(1..3) on other cores that are free; back when all are done */

static inline float fsqrt(float x) { return __builtin_sqrtf(x); }
static inline float fabs1(float x) { return x < 0 ? -x : x; }
static inline float lo(float a, float b) { return a < b ? a : b; }
static inline float hi(float a, float b) { return a > b ? a : b; }
static inline int ifloor(float x) { int i = (int)x; return i - (x < (float)i); }
static inline int iceil(float x) { int i = (int)x; return i + (x > (float)i); }
float fsin(float degrees);
float fcos(float degrees);

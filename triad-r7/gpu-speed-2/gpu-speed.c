/* gpu-speed: does the GPU of this tablet count right at every speed, how much faster is it, and does it stay cool enough? For the tablet, with
 * version 9 of the graphics driver. An ordinary program: Windows' own Direct3D 11, no administrator rights.
 *
 *   gpu-speed.exe FILE    everything that it says goes to FILE, too, every line at once to the disk
 *   gpu-speed.exe         the file is speed.txt where GPU-SPEED.cmd has it, and the window stays open. Windows shows the program and the script
 *                         with the same name, and on 2026-12-29 the program was opened: nothing was written down and the window vanished
 *
 *   part 1   the same pictures at each speed, one after the other; the first speed is that of all the days before, so its pictures are the
 *            measure. A single wrong bit in any of the sums gives another colour (shaders.py).
 *   part 2   four minutes of as much work as the GPU can do, at the speed that the driver chooses by itself
 *
 * Its end: 0 all is good, 1 something is wrong, 2 it could not be tried and the last lines say why. */
#define window_show static no_window               /* that part of it is not needed */
#include "../gpu-direct3d/test/runtime.c"          /* the way through Direct3D 11, its device among others */
#undef window_show
#include "clock.h"
#include "shaders.h"
#include <stdio.h>
#include <stdlib.h>

#define RGBA DXGI_FORMAT_R8G8B8A8_UNORM
#define PICTURE_SIDE 1024
enum { COUNTING, FETCHING, KINDS };
enum { GOOD, WRONG, NOT_TRIED };

static HANDLE out, record = INVALID_HANDLE_VALUE;
static int bad;
static MOCHA_GPU_CLOCK now;
static void *shader[KINDS], *vs, *canvas, *canvas_view, *back, *done[2];
static STATE state[KINDS];
static BYTE *right[KINDS];
static double first[KINDS];                        /* seconds for a piece of work at the first speed */
static const char *const kind_name[KINDS] = { "counting", "fetching" };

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
   say("NOT enough memory");
   ExitProcess(WRONG);
}

static int test(int good, const char *format, ...)
{
   char line[400];
   va_list a;

   va_start(a, format);
   _vsnprintf(line, sizeof(line) - 1, format, a);
   line[sizeof(line) - 1] = 0;
   va_end(a);
   bad += !good;
   say("%s %s", good ? "OK " : "NOT", line);
   return good;
}

/* ------------------------------------------------------------------ the driver's words */

static int ask(unsigned wish) { return clock_ask(&now, wish); }

static void why(void)
{
   if (now.held & MOCHA_GPU_HELD_CHIP)
      say("    this chip may not have more than %u MHz with the voltage that it has", now.chip_mhz);
   if (now.held & MOCHA_GPU_HELD_SETTING)
      say("    a setting says: not more than %u MHz", now.set_most);
   if (now.held & MOCHA_GPU_HELD_SESSION) {
      say("    Windows did not end well the last time, or the desktop is not drawn by the GPU. So the driver stays slow this time.");
      say("    WHAT TO DO: shut Windows down with the start menu, start it again, and start this test again.");
   }
   if (now.held & MOCHA_GPU_HELD_ERRORS)
      say("    there were %u errors at a high speed. The driver stays slow until the next start of Windows.", now.errors);
   if (now.held & MOCHA_GPU_HELD_NO_HEAT) {
      say("    nobody measures the temperature. That is what the driver of the processors does, and it does not run yet.");
      say("    WHAT TO DO: right-click C:\\MochaCpu\\CPU-TEST.cmd, \"Run as administrator\", wait until it is green (12 minutes),");
      say("    and then start this test again.");
   }
   if (now.held & MOCHA_GPU_HELD_HOT)
      say("    the tablet is warm now: %d degrees", now.heat / 1000);
}

/* ------------------------------------------------------------------ work */

/* One piece: some pictures one over the other, all of them the same. */
static void piece(int kind, void *end_of_it)
{
   UINT i;

   for (i = 0; i < pieces; ++i)
      draw(3, 0);
   end(end_of_it);
   flush();
}

static int wait_for(void *end_of_it, double most)
{
   const double from = seconds();
   UINT64 v;

   while (!answer(end_of_it, &v)) {
      if (seconds() - from > most || !alive()) {
         say("    the GPU %s", alive() ? "does not come to an end" : "stopped");
         return 0;
      }
      Sleep(0);
   }
   return 1;
}

/* How many bytes of what has been drawn are not those of the first speed. ~0: nothing could be read. */
static UINT wrong_in(int kind, int is_first)
{
   UINT pitch, y, x, n = 0;
   const BYTE *p;
   BYTE *line = right[KINDS - 1] + side * side * 4;

   copy(back, canvas);
   p = map(back, &pitch);
   if (!p)
      return ~0u;
   for (y = 0; y < side; ++y) {
      memcpy(line, p + y * pitch, side * 4);
      looked_at(line, side * 4);
      if (is_first)
         memcpy(right[kind] + y * side * 4, line, side * 4);
      else if (memcmp(right[kind] + y * side * 4, line, side * 4))
         for (x = 0; x < side * 4; ++x)
            n += line[x] != right[kind][y * side * 4 + x];
   }
   unmap(back);
   return n;
}

static int prepare(void)
{
   static UINT dots[PICTURE_SIDE * PICTURE_SIDE];
   void *noise, *rast = raster(0), *no_blend = blend(0), *no_depth = depth(0);
   UINT i, v = 0x12345678;
   int k;

   for (i = 0; i < ARRAYSIZE(dots); ++i)
      dots[i] = v = v * 1664525 + 1013904223;
   vs = vertex_shader(vs_number_words, vs_number_file, sizeof(vs_number_file));
   shader[COUNTING] = pixel_shader(ps_count_words, ps_count_file, sizeof(ps_count_file));
   shader[FETCHING] = pixel_shader(ps_fetch_words, ps_fetch_file, sizeof(ps_fetch_file));
   noise = texture(PICTURE_SIDE, PICTURE_SIDE, RGBA, D3D11_BIND_SHADER_RESOURCE, dots, PICTURE_SIDE * 4);
   canvas = texture(side, side, RGBA, D3D11_BIND_RENDER_TARGET, NULL, 0);
   back = texture(side, side, RGBA, 0, NULL, 0);
   canvas_view = canvas ? target(canvas) : NULL;
   done[0] = query(0), done[1] = query(0);
   for (k = 0; k < KINDS; ++k) {
      STATE s = { canvas_view, NULL, vs, shader[k], NULL, NULL, NULL, NULL, noise ? view(noise) : NULL, NULL, no_blend, no_depth, rast, 0, side, side };

      state[k] = s;
      right[k] = zeroed(side * side * 4 + side * 4);
   }
   return vs && shader[COUNTING] && shader[FETCHING] && noise && canvas_view && back && done[0] && done[1] && rast && no_blend && no_depth;
}

/* ------------------------------------------------------------------ part 1 */

typedef struct { double best[KINDS]; UINT pictures, wrong_pictures, wrong_bytes; int stopped, slower; unsigned counted; int heat; } RESULT;

/* That speed for some seconds. 0: the driver does not go there. */
static int at_speed(unsigned mhz, double length, RESULT *r)
{
   double from = 0, begun;
   UINT n;
   int k = COUNTING, tries;

   memset(r, 0, sizeof(*r));
   r->best[COUNTING] = r->best[FETCHING] = 1e9;
   /* the driver changes the speed before a piece of work; when it is warm, it may take a while until it may */
   for (tries = 0;; ++tries) {
      ask(mhz);
      set(&state[COUNTING]);
      piece(COUNTING, done[0]);
      if (!wait_for(done[0], 5)) {
         r->stopped = 1;
         return 1;
      }
      took(0);
      ask(mhz);
      if (now.mhz == mhz)
         break;
      if (tries == 90 || (!(now.held & MOCHA_GPU_HELD_HOT) && tries > 3))
         return 0;
      rest(now.held & MOCHA_GPU_HELD_HOT ? 1000 : 50);
   }
   from = seconds();
   do {
      k = r->pictures % 4 == 3 ? FETCHING : COUNTING;
      ask(mhz);
      if (now.mhz != mhz) {                        /* it got too warm on the way */
         r->slower = 1;
         break;
      }
      set(&state[k]);
      begun = seconds();
      piece(k, done[0]);
      if (!wait_for(done[0], 5)) {
         r->stopped = 1;
         break;
      }
      begun = took(seconds() - begun);
      if (begun < r->best[k])
         r->best[k] = begun;
      n = wrong_in(k, !first[k]);
      if (!first[k])
         first[k] = begun;
      if (n == ~0u) {
         r->stopped = 1;
         break;
      }
      ++r->pictures;
      r->wrong_pictures += n != 0;
      r->wrong_bytes += n;
   } while (seconds() - from < length || r->pictures < 8);
   ask(mhz);
   r->heat = now.heat;
   for (k = 0; k < MOCHA_GPU_LEVELS; ++k)
      if (now.level[k].mhz == mhz)
         r->counted = now.level[k].counted_khz;
   return 1;
}

static int part_1(void)
{
   unsigned mhz[MOCHA_GPU_LEVELS], allowed, i;
   RESULT r;
   int not_reached = 0, whole;
   double faster, fetches, should;

   say("");
   say("== part 1: the same pictures at every speed, about a minute");
   for (i = 0; i < MOCHA_GPU_LEVELS; ++i)
      mhz[i] = now.level[i].mhz;
   allowed = now.chip_mhz;
   if (now.set_most && now.set_most < allowed)
      allowed = now.set_most;
   for (i = 0; i < MOCHA_GPU_LEVELS && mhz[i] <= allowed; ++i) {
      if (!at_speed(mhz[i], 5, &r)) {
         say("    %u MHz: the driver stays at %u MHz", mhz[i], now.mhz);
         why();
         ++not_reached;
         if (!(now.held & MOCHA_GPU_HELD_HOT))
            return not_reached;
         continue;
      }
      if (r.stopped) {
         test(0, "%u MHz: the GPU does not go on after %u pieces of work", mhz[i], r.pictures);
         return not_reached;
      }
      if (!i)
         first[COUNTING] = r.best[COUNTING], first[FETCHING] = r.best[FETCHING];
      faster = first[COUNTING] / r.best[COUNTING];
      fetches = first[FETCHING] / r.best[FETCHING];
      should = (double)mhz[i] / mhz[0];
      whole = (int)(faster * 100 + 0.5);
      test(!r.wrong_pictures, "%u MHz: %u pictures, %u wrong; %u.%02u times as fast (memory %u.%02u), counted %u.%u MHz, %d degrees, %u mV needed", mhz[i],
           r.pictures, r.wrong_pictures, whole / 100, whole % 100, (int)(fetches * 100 + 0.5) / 100, (int)(fetches * 100 + 0.5) % 100, r.counted / 1000,
           r.counted / 100 % 10, r.heat / 1000, now.level[i].needs_mv);
      if (r.wrong_pictures) {
         say("    %u bytes of them are wrong. This speed is too much for this chip.", r.wrong_bytes);
         return not_reached;                       /* the next one would not be better */
      }
      if (!r.slower)
         test(faster > should * 0.75 && faster < should * 1.3, "    and the time fits to the speed: %u.%02u times expected", (int)(should * 100 + 0.5) / 100,
              (int)(should * 100 + 0.5) % 100);
   }
   return not_reached;
}

/* ------------------------------------------------------------------ part 2 */

static void slow_again(void)
{
   ask(0);
   rest(5000);                                      /* a wish lasts three seconds, and after one without work it goes down */
   ask(0);
   test(now.mhz <= 540, "without work the speed goes down: %u MHz", now.mhz);
}

static void part_2(double length)
{
   double from, last, t, mean, work = 0;
   UINT n = 0, looked = 0, wrong = 0, w, lowest = ~0u, highest = 0;
   int k = 0, hottest = 0, finished = 0, tenths;

   say("");
   say("== part 2: as much work as possible for %d minutes, the driver chooses the speed", (int)(length / 60));
   slow_again();
   set(&state[COUNTING]);
   from = last = seconds();
   piece(COUNTING, done[1]);
   for (;;) {
      piece(COUNTING, done[k]);                    /* one is always waiting, so the GPU has no pause */
      if (!wait_for(done[!k], 5))
         break;
      k = !k;
      took(0);
      ++n;
      ask(0);
      t = seconds() - from;
      if (t > 1 && now.mhz < lowest)
         lowest = now.mhz;
      highest = max(highest, now.mhz);
      hottest = max(hottest, now.heat);
      if (n % 64 == 0) {
         if (!wait_for(done[!k], 5))
            break;
         ++n;
         w = wrong_in(COUNTING, 0);
         ++looked;
         wrong += w != 0;
         if (w == ~0u)
            break;
         set(&state[COUNTING]);
         piece(COUNTING, done[!k]);
      }
      if (seconds() - last >= 15) {
         last = seconds();
         say("    %3d s: %u MHz, %d degrees, busy %u %%", (int)t, now.mhz, now.heat / 1000, now.load / 10);
      }
      if (t > length) {
         finished = wait_for(done[!k], 5);
         break;
      }
   }
   t = seconds() - from;
   if (!test(finished, "the GPU works until the end"))
      return;
   work = n * first[COUNTING];
   mean = work / t;
   tenths = (int)(mean * 100 + 0.5);
   test(!wrong && looked, "%u pictures looked at, %u wrong", looked, wrong);
   test(now.errors == 0 && alive(), "no errors");
   test(hottest < 90000, "%d degrees at most", hottest / 1000);
   test(highest > 396 || highest == now.chip_mhz || highest == now.set_most, "between %u and %u MHz", lowest, highest);
   say("    in these minutes it has done %u.%02u times as much as at %u MHz", tenths / 100, tenths % 100, now.level[0].mhz);
   slow_again();
}

/* ------------------------------------------------------------------ */

static void of_the_adapter(LUID *luid)
{
   static const GUID dxgi_device = { 0x54ec77fa, 0x1377, 0x44e6, { 0x8c, 0x32, 0x88, 0xfd, 0x5f, 0x44, 0xc8, 0x4c } };
   IDXGIDevice *dx = NULL;
   IDXGIAdapter *a = NULL;
   DXGI_ADAPTER_DESC d;

   memset(luid, 0, sizeof(*luid));
   if (SUCCEEDED(ID3D11Device_QueryInterface(dev, &dxgi_device, (void **)&dx)) && SUCCEEDED(IDXGIDevice_GetAdapter(dx, &a)) &&
       SUCCEEDED(IDXGIAdapter_GetDesc(a, &d)))
      *luid = d.AdapterLuid;
}

static int whole(void)
{
   MOCHA_GPU_CLOCK at_first;
   LUID luid;
   int i, not_reached;

   say("== the GPU of this tablet and its speed");
   if (!open()) {
      say("    Windows gives this program no Direct3D device. That is so when the desktop is not drawn by the GPU.");
      say("    WHAT TO DO: right-click C:\\MochaGpu\\DESKTOP-ON.cmd, \"Run as administrator\", start Windows again, and start this test again.");
      return NOT_TRIED;
   }
   if (!test(prepare(), "shaders and pictures are made"))
      return WRONG;
   of_the_adapter(&luid);
   if (!clock_open(&luid) || !ask(0)) {
      say("    the graphics driver does not know this question. It is older than version 9.");
      return NOT_TRIED;
   }
   /* the driver looks at the temperature when there is work */
   set(&state[COUNTING]);
   for (i = 0; i < 3; ++i) {
      piece(COUNTING, done[0]);
      if (!wait_for(done[0], 5) || !ask(0)) {
         test(0, "the GPU works");
         return WRONG;
      }
      rest(120);
   }
   at_first = now;
   say("    chip %x, speedo %u, leakage %u: up to %u MHz without more voltage; now %u MHz, allowed %u", now.sku, now.speedo, now.leakage, now.chip_mhz, now.mhz,
       now.most_mhz);
   why();
   if (now.held & (MOCHA_GPU_HELD_SESSION | MOCHA_GPU_HELD_ERRORS | MOCHA_GPU_HELD_NO_HEAT))
      return NOT_TRIED;
   not_reached = part_1();
   if (!bad && !not_reached)
      part_2(240);
   else if (!bad)
      say("    part 2 is left out");
   ask(0);
   say("");
   say("    at the end: %u MHz, %d degrees, %d at most; %u changes of speed, the longest %u us; %u errors", now.mhz, now.heat / 1000, now.hottest / 1000,
       now.changes - at_first.changes, now.change_most_us, now.errors);
   return bad ? WRONG : not_reached ? NOT_TRIED : GOOD;
}

void __cdecl start(void)
{
   static WCHAR usual[MAX_PATH + 16];
   WCHAR *line = GetCommandLineW(), *path;
   int result, alone;
   DWORD n;

   out = GetStdHandle(STD_OUTPUT_HANDLE);
   if (*line == L'"') {                            /* the name of the program itself */
      path = wcschr(line + 1, L'"');
      path = path ? path + 1 : line + wcslen(line);
   } else {
      path = wcschr(line, L' ');
      path = path ? path : line + wcslen(line);
   }
   while (*path == L' ' || *path == L'"')
      ++path;
   if (wcschr(path, L'"'))
      *wcschr(path, L'"') = 0;
   alone = !*path;
   if (alone) {
      n = ExpandEnvironmentStringsW(L"%LOCALAPPDATA%\\MochaGpu", usual, MAX_PATH);
      if (n && n <= MAX_PATH) {
         CreateDirectoryW(usual, NULL);
         memcpy(usual + n - 1, L"\\speed.txt", sizeof(L"\\speed.txt"));
         path = usual;
      }
      say("   The GPU works at every speed for some seconds, and then as hard as it can for four minutes. Please leave the tablet alone for six minutes.");
   }
   if (*path)
      record = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
   SetThreadExecutionState(ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED);
   result = whole();
   close();
   say("");
   say(result == GOOD ? "ALL GOOD" : result == WRONG ? "%d NOT GOOD" : "NOTHING WRONG, BUT NOT EVERYTHING COULD BE TRIED. See above.", bad);
   if (alone) {
      say("");
      say("   Please take a photo of this window, then close it. All lines are also written down for the computer.");
      Sleep(INFINITE);
   }
   ExitProcess(result);
}

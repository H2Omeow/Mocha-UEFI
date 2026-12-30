/* A tablet played on another computer, for test.py: how fast the driver would run, how warm it would get, and what may be wrong with it. The
 * pictures are really drawn, by whatever Direct3D there is; only the time is made up. The environment says which tablet: PLAYED=... */
#include "clock.h"
#include <stdlib.h>

const UINT side = 16, pieces = 1;
static const unsigned speeds[MOCHA_GPU_LEVELS] = { 252, 324, 396, 468, 540, 612, 684, 756, 804, 852 };
static double t = 100, heat = 40, worked = -100, wished = -100, moved = -100;
static unsigned level, want, changes, hottest, errors;
static WCHAR scene[40];

static int is(const WCHAR *what) { return wcsstr(scene, what) != NULL; }

static void go(double s, int working)
{
   const double limit = is(L"warm") ? 100 : 70;

   t += s;
   heat += ((working ? 38 + (limit - 38) * speeds[level] / 852 : 38) - heat) * (s > 20 ? 1 : s / 20);
   hottest = max(hottest, (unsigned)(heat * 1000));
}

int clock_open(const LUID *adapter)
{
   GetEnvironmentVariableW(L"PLAYED", scene, ARRAYSIZE(scene));
   return 1;
}

static unsigned top(MOCHA_GPU_CLOCK *c)
{
   unsigned most = 9, cool = heat < 73 ? 9 : heat >= 82 ? 0 : (unsigned)(82 - heat) + 1;

   c->chip_mhz = is(L"slow chip") ? 684 : 852;
   c->held = is(L"slow chip") ? MOCHA_GPU_HELD_CHIP : 0;
   most = is(L"slow chip") ? 6 : most;
   if (is(L"setting"))
      c->set_most = 600, most = 4, c->held |= MOCHA_GPU_HELD_SETTING;
   if (is(L"no heat") || is(L"session"))
      most = 0, c->held |= is(L"session") ? MOCHA_GPU_HELD_SESSION : MOCHA_GPU_HELD_NO_HEAT;
   if (cool < most)
      most = cool, c->held |= MOCHA_GPU_HELD_HOT;
   return most;
}

int clock_ask(MOCHA_GPU_CLOCK *c, unsigned wish)
{
   unsigned i;

   if (is(L"old driver"))
      return 0;
   memset(c, 0, sizeof(*c));
   if (wish)
      for (want = 0, wished = t; want < 9 && speeds[want + 1] <= wish; ++want)
         ;
   c->most_mhz = speeds[top(c)];
   c->mhz = speeds[level];
   c->sku = 0x27, c->speedo = 1991, c->leakage = 811;
   c->heat_known = !is(L"no heat");
   c->heat = (int)(heat * 1000);
   c->hottest = hottest;
   c->load = t - worked < 0.5 ? 990 : 0;
   c->changes = changes;
   c->change_most_us = 180;
   c->errors = errors;
   for (i = 0; i < MOCHA_GPU_LEVELS; ++i)
      c->level[i].mhz = speeds[i], c->level[i].counted_khz = speeds[i] * 1000, c->level[i].needs_mv = 1000;
   return 1;
}

static void change(unsigned to)
{
   changes += to != level;
   level = to;
}

double seconds(void) { return t += 1e-7; }

void rest(unsigned ms)
{
   go(ms / 1000., 0);
   if (ms >= 1000 && t - wished > 3)
      change(is(L"stays fast") ? level : 0);
}

double took(double s)
{
   static const double at_252 = 0.3;
   MOCHA_GPU_CLOCK c = { 0 };
   const unsigned most = top(&c), now = t - wished < 3 ? want : 9;

   s = at_252 * 252 / (is(L"lies") ? 252 : speeds[level]);
   worked = t;
   go(s, 1);
   if (now <= most || t - moved > 1 || level > most) {
      change(min(now, most));
      moved = t;
   }
   return s;
}

void looked_at(BYTE *dots, UINT bytes)
{
   static unsigned rows;

   if (is(L"too fast") && speeds[level] >= 756 && ++rows % 97 == 0)
      dots[rows % bytes] ^= 0x10;
   if (is(L"soak") && t > 260 && ++rows % 211 == 0)
      dots[rows % bytes] ^= 0x01;
}

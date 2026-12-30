/* The driver's words about its speed: DxgkDdiEscape of mochagpu.sys, open to every program. */
#include "clock.h"
typedef LONG NTSTATUS;
#include <d3dkmthk.h>

const UINT side = 256, pieces = 4;
static D3DKMT_HANDLE adapter;

int clock_open(const LUID *luid)
{
   D3DKMT_OPENADAPTERFROMLUID o = { *luid };

   if (D3DKMTOpenAdapterFromLuid(&o) < 0)
      return 0;
   adapter = o.hAdapter;
   return 1;
}

int clock_ask(MOCHA_GPU_CLOCK *c, unsigned wish)
{
   D3DKMT_ESCAPE e = { adapter };

   memset(c, 0, sizeof(*c));
   c->magic = MOCHA_GPU_CLOCK_MAGIC;
   c->abi = MOCHA_GPU_ABI;
   c->bytes = sizeof(*c);
   c->wish_mhz = wish;
   e.Type = D3DKMT_ESCAPE_DRIVERPRIVATE;
   e.pPrivateDriverData = c;
   e.PrivateDriverDataSize = sizeof(*c);
   return D3DKMTEscape(&e) >= 0;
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

void rest(unsigned ms) { Sleep(ms); }
double took(double s) { return s; }
void looked_at(BYTE *dots, UINT bytes) { }

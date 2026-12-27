/* cardio STEPS: use the SD disk of the test machine past every cache and say how each step ended.
   QEMU guest only: it overwrites that disk. No C runtime. Every line is flushed, because Windows may crash next.

   One letter per step: n writes pieces of four sizes, reads them back and compares; r reads and w writes 1 MiB pieces
   until one fails or needs more than 5 s, at most 40. vm_test.py disturbs these from outside; step k uses the sectors
   from STEP * k. After each step the program looks for the disk again, up to 90 s, and compares what its card holds:
   the card says its number in sector CARD, and the four pieces from KEPT are a pattern made from that number. */
typedef unsigned char B; typedef unsigned short W; typedef unsigned int U; typedef unsigned long long Q;
#define IN __declspec(dllimport)
IN void *CreateFileW(const W *, U, U, void *, U, U, void *); IN int CloseHandle(void *);
IN int ReadFile(void *, void *, U, U *, void *); IN int WriteFile(void *, const void *, U, U *, void *);
IN int SetFilePointerEx(void *, Q, Q *, U); IN int DeviceIoControl(void *, U, void *, U, void *, U, U *, void *);
IN int FlushFileBuffers(void *); IN void *GetStdHandle(U); IN const W *GetCommandLineW(void);
IN void *VirtualAlloc(void *, U, U, U); IN U GetTickCount(void); IN U GetLastError(void); IN void Sleep(U); IN void ExitProcess(U);

enum { PIECE = 2048, CARD = 0xf000, KEPT = 0x10000, KEPT_PIECES = 4, STEP = 0x100000 };       /* sectors */
static void *disk; static U *data, card, error; static char out[256]; static U n;

static void say(const char *s) { while (*s) out[n++] = *s++; }
static void num(const char *name, U v)
{
    char d[10]; U i = 0;
    say(name);
    do d[i++] = (char)('0' + v % 10); while (v /= 10);
    while (i) out[n++] = d[--i];
}
static void line(void)
{
    U wrote; void *to = GetStdHandle((U)-11);
    say("\r\n"); WriteFile(to, out, n, &wrote, 0); FlushFileBuffers(to); n = 0;
}

static int move(int write, U sector, U sectors)     /* error says why not */
{
    U done = 0;
    error = 0;
    if (!SetFilePointerEx(disk, (Q)sector * 512, 0, 0) ||
        !(write ? WriteFile(disk, data, sectors * 512, &done, 0) : ReadFile(disk, data, sectors * 512, &done, 0)))
        error = GetLastError();
    else if (done != sectors * 512) error = 0xffff;
    return !error;
}
static U word(U sector, U i) { return (sector + card * 0x01000000) * 0x9e3779b1u ^ i * 0x01000193u; }
static void fill(U sector, U sectors) { U s, i; for (s = 0; s < sectors; ++s) for (i = 0; i < 128; ++i) data[s * 128 + i] = word(sector + s, i); }
static int same(U sector, U sectors)
{
    U s, i, bad = 0;
    for (s = 0; s < sectors; ++s) for (i = 0; i < 128; ++i) bad |= data[s * 128 + i] ^ word(sector + s, i);
    return !bad;
}

static int find(void)                               /* the disk on an SD bus; it has another number after every insertion */
{
    W name[] = L"\\\\.\\PhysicalDrive0"; U ask[3] = {0}, tell[64], got, i; Q bytes;
    if (disk) { CloseHandle(disk); disk = 0; }
    for (i = 0; i < 10; ++i) {
        name[17] = (W)('0' + i);
        disk = CreateFileW(name, 0xc0000000, 3, 0, 3, 0xa0000000, 0);          /* no buffering, write through */
        if (disk == (void *)-1) { error = GetLastError(); disk = 0; continue; }
        if (DeviceIoControl(disk, 0x2d1400, ask, sizeof(ask), tell, sizeof(tell), &got, 0) && tell[7] == 12 &&    /* BusTypeSd */
            DeviceIoControl(disk, 0x7405c, 0, 0, &bytes, sizeof(bytes), &got, 0) && bytes && move(0, CARD, 1)) {
            card = data[0];
            return 1;
        }
        CloseHandle(disk); disk = 0;
    }
    return 0;
}
static void back(U step)
{
    U i, good = 0, tries = 0, began = GetTickCount();
    card = 0;
    for (;;) {
        if (find()) for (i = good = 0; i < KEPT_PIECES && move(0, KEPT + i * PIECE, PIECE); ++i) good += same(KEPT + i * PIECE, PIECE);
        ++tries;
        if (good == KEPT_PIECES || GetTickCount() - began > 90000) break;
        Sleep(1000);
    }
    num("BACK ", step); num(" card=", card); num(" same=", good); num(" error=", good == KEPT_PIECES ? 0 : error);
    num(" tries=", tries); num(" ms=", GetTickCount() - began); line();
}
static void normal(U step)
{
    static const U size[] = {1, 8, 128, PIECE}; U i, good = 0, first = 0, began = GetTickCount();
    for (i = 0; i < 12; ++i) {
        U at = STEP * step + i * PIECE, many = size[i % 4];
        fill(at, many);
        if (move(1, at, many)) { data[0] = ~data[0]; data[many * 128 - 1] = ~data[many * 128 - 1]; if (move(0, at, many)) good += same(at, many); }
        if (error && !first) first = error;
    }
    num("STEP ", step); num(" normal good=", good); num(" of=", i); num(" error=", first); num(" ms=", GetTickCount() - began); line();
}
static void disturbed(U step, int write)
{
    U i, good = 0, ms = 0, at;
    fill(STEP * step, PIECE);
    for (i = 0; i < 40; ++i) {
        at = GetTickCount();
        good += move(write, STEP * step + i * PIECE, PIECE);
        ms = GetTickCount() - at;
        if (error || ms > 5000) break;
    }
    num("STEP ", step); say(write ? " write" : " read"); num(" good=", good); num(" stopped=", i < 40); num(" error=", error); num(" ms=", ms); line();
}

void start(void)
{
    const W *arg = GetCommandLineW(); U step, began = GetTickCount();
    while (*arg && *arg != ' ') ++arg;
    while (*arg == ' ') ++arg;
    data = VirtualAlloc(0, PIECE * 512, 0x3000, 4);
    while (!find() && GetTickCount() - began < 120000) Sleep(1000);
    num("FOUND card=", card); num(" ms=", GetTickCount() - began); line();
    for (step = 1; disk && *arg > ' '; ++step, ++arg) {
        if (*arg == 'n') normal(step); else disturbed(step, *arg == 'w');
        back(step);
    }
    say("END"); line();
    ExitProcess(0);
}

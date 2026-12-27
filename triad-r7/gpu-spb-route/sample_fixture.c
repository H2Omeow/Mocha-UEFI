/* Offline host test: no device, bus, voltage, firmware handoff or hardware D0
 * grant is observed. Ordinary C objects stand in for independent identities. */
#include "sample_route.h"
#include "../gpu-pmic-connection/open.h"
#include "../gpu-smps45-state/spb_read.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct WDFDEVICE__ { unsigned token; };
struct _FILE_OBJECT { unsigned token; };
struct WDFIOTARGET__ { WDFDEVICE parent; PFILE_OBJECT file; };
static struct WDFDEVICE__ child, controller, other_child, other_controller;
static struct _FILE_OBJECT opened_file, other_file;
static unsigned translated;
static const unsigned char wire[] = {
#ifdef MOCHA_TEST_CRS_BYTES
    MOCHA_TEST_CRS_BYTES
#else
    0x8e,0x19,0,2,0,1,2,0,0,1,6,0,0x80,0x1a,6,0,0x58,0,
    0x5c,'_','S','B','.','I','2','C','5',0
#endif
};
enum { Six = 6 };
static const unsigned char regs[Six] = {0x44,0x28,0x2b,0x2b,0x28,0x44};
static const unsigned char stable[Six] = {0x01,0x76,0x93,0x93,0x76,0x01};
static const MOCHA_SMPS45_VIEW good = {2,3,1,1,19,1,1260000}, zero = {0};
static MOCHA_PMIC_REQUEST request;
static struct { MOCHA_PMIC_BINDING b; int held, reply; } board;
static struct { MOCHA_PMIC_REQUEST ticket; PFILE_OBJECT file; int held, reply; } connected;
static struct {
    struct WDFIOTARGET__ targets[64]; /* a different handle for each successful open */
    WDFIOTARGET live;
    WDFDEVICE parent;
    PFILE_OBJECT file;
    int open_reply, fail_at;
    unsigned at;
    unsigned char bytes[Six];
} io;
static struct {
    unsigned cases, observed, route_rejected, outer_pins, outer_grants, outer_unpins;
    unsigned open_attempts, opens, closes, inner_pins, leases, unpins, reads, read_faults;
} total;
static const char *label;
static char logbuf[32];
static unsigned nlog;

static void fail(const char *expr, int line)
{
    fprintf(stderr, "sample_fixture:%d: %s: %s (trace=%s, reads=%u)\n",
            line, label, expr, logbuf, io.at);
    exit(EXIT_FAILURE);
}
#define CHECK(e) do { if (!(e)) fail(#e, __LINE__); } while (0)
#define COUNT(a) (sizeof(a) / sizeof((a)[0]))
static void event(char tag)
{
    CHECK(nlog + 1 < sizeof(logbuf));
    logbuf[nlog++] = tag;
    logbuf[nlog] = 0;
}
static int same_request(const MOCHA_PMIC_REQUEST *a, const MOCHA_PMIC_REQUEST *b)
{
    return a->Client == b->Client && a->Controller == b->Controller &&
           a->EpochLow == b->EpochLow && a->EpochHigh == b->EpochHigh;
}
static int same_view(const MOCHA_SMPS45_VIEW *a, const MOCHA_SMPS45_VIEW *b)
{
    return a->ActiveMode == b->ActiveMode && a->StatusField == b->StatusField &&
           a->SleepMode == b->SleepMode && a->RoofFloor == b->RoofFloor &&
           a->Selector == b->Selector && a->DoubleRange == b->DoubleRange &&
           a->NominalUv == b->NominalUv;
}

static int outer_pin(void *cookie, MOCHA_PMIC_BINDING *out)
{
    event('B'); ++total.outer_pins;
    CHECK(cookie == &board && out && !board.held && !connected.held && !io.live);
    *out = board.b;
    if (board.reply == 1) { board.held = 1; ++total.outer_grants; }
    return board.reply;
}
static void outer_unpin(void *cookie)
{
    event('U'); ++total.outer_unpins;
    CHECK(cookie == &board && board.held && !connected.held && !io.live);
    board.held = 0;
}
static const MOCHA_PMIC_OWNER owner = {outer_pin, outer_unpin};

int MochaPmicOpenAssigned(void *device, void *list, unsigned low, unsigned high, void **out)
{
    event('O'); ++total.open_attempts;
    CHECK(board.held && !connected.held && !io.live && out && !*out);
    CHECK(device == &child && list == &translated && low == 0xa1b2c3d4u && high == 0x7153u);
    if (io.open_reply != 1) return io.open_reply;
    CHECK(total.opens < COUNT(io.targets));
    io.live = &io.targets[total.opens++];
    *io.live = (struct WDFIOTARGET__){io.parent, io.file};
    *out = io.live;
    return 1;
}
WDFDEVICE WdfIoTargetGetDevice(WDFIOTARGET target)
{
    event('D');
    CHECK(board.held && !connected.held && target && target == io.live);
    return target->parent;
}
PFILE_OBJECT WdfIoTargetWdmGetTargetFileObject(WDFIOTARGET target)
{
    event('F');
    CHECK(board.held && !connected.held && target && target == io.live && target->parent == &child);
    return target->file;
}
void MochaPmicCloseAssigned(void *target)
{
    if (!target) return;
    event('C'); ++total.closes;
    CHECK(board.held && !connected.held && target == io.live);
    io.live = NULL;
}

static int route_pin(void *cookie, const MOCHA_PMIC_REQUEST *r,
                     PFILE_OBJECT opened, PFILE_OBJECT *out)
{
    CHECK(opened == io.live->file);
    event('P'); ++total.inner_pins;
    CHECK(cookie == &connected && out && board.held && !connected.held && io.live && r);
    CHECK(same_request(r, &board.b.Current));
    if (!same_request(r, &connected.ticket)) return 0;
    *out = connected.file; /* Independent of the client file, even on failure. */
    if (connected.reply == 1) { connected.held = 1; ++total.leases; }
    return connected.reply;
}
static void route_unpin(void *cookie)
{
    event('L'); ++total.unpins;
    CHECK(cookie == &connected && board.held && io.live && connected.held);
    connected.held = 0;
}
static const MOCHA_CONNECTED_FILE route = {route_pin, route_unpin};

int MochaSmps45ReadByte(void *target, unsigned reg, unsigned char *out)
{
    event('R'); ++total.reads;
    CHECK(board.held && connected.held && io.live && io.live == target && out);
    CHECK(io.live->file && io.live->file == connected.file && io.live->parent == &child);
    unsigned i = io.at++;
    CHECK(i < Six && reg == regs[i]);
    if ((int)i == io.fail_at) { ++total.read_faults; return 0; }
    *out = io.bytes[i];
    return 1;
}

/* B/U = board pin/unpin, O/C = open/close, D/F = client device/file,
 * P/L = inner pin/unpin. '*' denotes exactly the expected number of R events. */
static int matches(const char *pattern, unsigned reads)
{
    unsigned pos = 0;
    for (; *pattern; ++pattern) {
        unsigned n = *pattern == '*' ? reads : 1;
        char want = *pattern == '*' ? 'R' : *pattern;
        while (n--) if (pos >= nlog || logbuf[pos++] != want) return 0;
    }
    return pos == nlog;
}
struct arguments {
    const MOCHA_PMIC_OWNER *owner;
    const MOCHA_PMIC_REQUEST *request;
    const MOCHA_CONNECTED_FILE *route;
    int no_output;
};
static struct arguments normal(void) { return (struct arguments){&owner, &request, &route, 0}; }
static void exercise(const char *name, struct arguments args, int want, const char *pattern, unsigned reads)
{
    static const MOCHA_SMPS45_VIEW poison = {17,19,23,29,31,37,41};
    struct { unsigned left; MOCHA_SMPS45_VIEW view; unsigned right; } slot = {0xace0u, poison, 0xfedbu};
    label = name;
    nlog = io.at = 0; logbuf[0] = 0;
    int status = MochaPmicSampleRouted(args.owner, &board, args.request, args.route, &connected,
                                       args.no_output ? NULL : &slot.view);
    CHECK(status == want && io.at == reads && matches(pattern, reads));
    CHECK(same_view(&slot.view, args.no_output ? &poison : want == SmpsObserved ? &good : &zero));
    CHECK(slot.left == 0xace0u && slot.right == 0xfedbu);
    CHECK(!board.held && !connected.held && !io.live);
    CHECK(total.outer_grants == total.outer_unpins && total.opens == total.closes && total.leases == total.unpins);
    ++total.cases;
    total.observed += status == SmpsObserved;
    total.route_rejected += status == PmicSampleRouteRejected;
}
static void run(const char *name, int want, const char *pattern, unsigned reads)
{
    exercise(name, normal(), want, pattern, reads);
}
static void setup(void)
{
    request = (MOCHA_PMIC_REQUEST){&child, &controller, 7, 19};
    board.b = (MOCHA_PMIC_BINDING){request, &translated, 0xa1b2c3d4u, 0x7153u,
                                   0x7000d000u, 0x100, 1, wire, sizeof(wire)};
    connected.ticket = request;
    connected.file = io.file = &opened_file;
    board.reply = io.open_reply = connected.reply = 1;
    io.parent = &child; io.fail_at = -1;
    memcpy(io.bytes, stable, sizeof(stable));
}
static void admission(void)
{
    struct arguments a = normal();
    a.no_output = 1; exercise("null output", a, PmicSampleInvalid, "", 0);
    a = normal(); a.owner = NULL; exercise("null owner", a, PmicSampleInvalid, "", 0);
    a = normal(); a.request = NULL; exercise("null request", a, PmicSampleInvalid, "", 0);
    MOCHA_PMIC_OWNER o = owner; a = normal(); a.owner = &o;
    o.Pin = NULL; exercise("missing outer pin", a, PmicSampleInvalid, "", 0);
    o = owner; o.Unpin = NULL; exercise("missing outer unpin", a, PmicSampleInvalid, "", 0);
    a = normal(); a.route = NULL; exercise("null route", a, PmicSampleInvalid, "", 0);
    MOCHA_CONNECTED_FILE r = route; a.route = &r;
    r.Pin = NULL; exercise("missing inner pin", a, PmicSampleInvalid, "", 0);
    r = route; r.Unpin = NULL; exercise("missing inner unpin", a, PmicSampleInvalid, "", 0);
    request.Client = NULL; run("null client", PmicSampleInvalid, "", 0); request = board.b.Current;
    request.Controller = NULL; run("null controller", PmicSampleInvalid, "", 0); request = board.b.Current;
    request.Controller = request.Client; run("aliased roles", PmicSampleInvalid, "", 0); request = board.b.Current;
    request.EpochHigh = request.EpochLow = 0; run("zero epoch", PmicSampleInvalid, "", 0); request = board.b.Current;
    const int refuse[] = {0, -1, 2};
    for (unsigned i = 0; i < COUNT(refuse); ++i) {
        board.reply = refuse[i]; run("board refused", PmicSampleUnavailable, "B", 0);
    }
    board.reply = 1;
    request.Client = &other_child; run("stale child", PmicSampleStale, "BU", 0); request = board.b.Current;
    request.Controller = &other_controller; run("stale controller", PmicSampleStale, "BU", 0); request = board.b.Current;
    ++request.EpochLow; run("stale low epoch", PmicSampleStale, "BU", 0); request = board.b.Current;
    ++request.EpochHigh; run("stale high epoch", PmicSampleStale, "BU", 0); request = board.b.Current;
}
static void malformed(void)
{
    const MOCHA_PMIC_BINDING saved = board.b;
#define BAD(field, val) do { board.b.field = (val); run(#field, PmicSampleWrongBinding, "BU", 0); board.b = saved; } while (0)
    BAD(Translated, NULL);
    board.b.IdLow = 0; BAD(IdHigh, 0);
    BAD(ControllerBase, 0x7000c000u); BAD(ControllerLength, 0xff); BAD(RegisterBytes, 2);
    BAD(Descriptor, NULL); BAD(DescriptorBytes, sizeof(wire)-1);
    unsigned char altered[sizeof(wire)+1];
    memcpy(altered, wire, sizeof(wire)); altered[sizeof(wire)] = 0x79;
    board.b.Descriptor = altered; BAD(DescriptorBytes, sizeof(altered));
#undef BAD
    board.b.Descriptor = altered;
    for (unsigned i = 0; i < sizeof(wire); ++i) {
        altered[i] ^= 1;
        run("damaged descriptor byte", PmicSampleWrongBinding, "BU", 0);
        altered[i] ^= 1;
    }
    board.b = saved;
}
static void route_tests(void)
{
    const int refuse[] = {0, -1, 2};
    for (unsigned i = 0; i < COUNT(refuse); ++i) {
        io.open_reply = refuse[i]; run("open refusal", PmicSampleRouteRejected, "BOU", 0); io.open_reply = 1;
        connected.reply = refuse[i]; run("lease refused", PmicSampleRouteRejected, "BODFPCU", 0); connected.reply = 1;
    }
    io.parent = &other_child; run("wrong target parent", PmicSampleRouteRejected, "BODCU", 0); io.parent = &child;
    io.file = NULL; run("no open file", PmicSampleRouteRejected, "BODFCU", 0); io.file = &opened_file;
    connected.file = NULL; run("lease without file", PmicSampleRouteRejected, "BODFPLCU", 0);
    connected.file = &other_file; run("same ID and ticket but other file", PmicSampleRouteRejected, "BODFPLCU", 0);
    connected.file = &opened_file;
    connected.ticket.Controller = &other_controller;
    run("route callback for another controller", PmicSampleRouteRejected, "BODFPCU", 0);
    connected.ticket = request;
}
static void rails(void)
{
    const char *read_path = "BODFP*LCU";
    run("stable six-byte observation", SmpsObserved, read_path, Six);
    for (int i = 0; i < Six; ++i) {
        io.fail_at = i;
        run("read failed", SmpsReadFailed, read_path, (unsigned)i+1);
    }
    io.fail_at = -1;
    io.bytes[0] |= 0x20; run("other topology", SmpsOtherTopology, read_path, 1); io.bytes[0] = stable[0];
    io.bytes[4] ^= 1; run("changed control", SmpsChanged, read_path, Six); io.bytes[4] = stable[4];
    io.bytes[2] = io.bytes[3] = 0; run("no setpoint", SmpsNoSetpoint, read_path, Six);
    io.bytes[2] = io.bytes[3] = 0x7f; run("reserved selector", SmpsReservedSelector, read_path, Six);
    io.bytes[2] = io.bytes[3] = 1; run("outside board range", SmpsOutsideBoardRange, read_path, Six);
    memcpy(io.bytes, stable, sizeof(stable));
    run("fresh valid observation after rejection", SmpsObserved, read_path, Six);
}
int main(void)
{
    setup(); admission(); malformed(); route_tests(); rails();
    printf("{\"cases\":%u,\"observed\":%u,\"route_rejected\":%u,\"outer_pins\":%u,"
           "\"outer_grants\":%u,\"outer_unpins\":%u,\"open_attempts\":%u,\"opens\":%u,\"closes\":%u,"
           "\"inner_pins\":%u,\"leases\":%u,\"unpins\":%u,\"reads\":%u,\"read_faults\":%u}\n",
           total.cases, total.observed, total.route_rejected, total.outer_pins, total.outer_grants,
           total.outer_unpins, total.open_attempts, total.opens, total.closes, total.inner_pins,
           total.leases, total.unpins, total.reads, total.read_faults);
    return 0;
}

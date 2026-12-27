/* Offline boundary test. client.c and controller.c are separate production TUs. */
#include "route.h"
#include "../gpu-pmic-connection/open.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum driver { Harness, Client, Controller };
struct WDFDEVICE__ { enum driver driver; };
struct _FILE_OBJECT { unsigned extra_refs; }; /* Not the framework's own open reference. */
struct WDFIOTARGET__ { WDFDEVICE device; PFILE_OBJECT file; int open; };
struct WDFFILEOBJECT__ { WDFDEVICE device; PFILE_OBJECT file; };
struct SPBTARGET__ { WDFFILEOBJECT file; };

struct peer {
    struct WDFDEVICE__ client, controller;
    unsigned translated, id_low, id_high;
    MOCHA_PMIC_REQUEST ticket;
    struct _FILE_OBJECT file;
    struct WDFFILEOBJECT__ wrapper;
    struct SPBTARGET__ spb;
};
/* The board lookup has NO client I/O target or borrowed client file. */
struct lookup { MOCHA_PMIC_REQUEST ticket; PFILE_OBJECT connected; int leased; };
static struct {
    const char *name;
    enum driver driver;
    struct peer peer[2], *client_peer, *controller_peer;
    struct _FILE_OBJECT other_open;
    struct WDFIOTARGET__ io;
    SPBTARGET callback_target;
    struct lookup board;
    int open_result, pin_result, use_result, null_open, null_pin;
    char client_log[32], controller_log[32];
} f;
static struct {
    unsigned controller_cases, client_cases, open_attempts, opens, closes;
    unsigned pin_attempts, leases, unpins, uses, references, dereferences;
} total;

static void fail(int line, const char *expr)
{
    fprintf(stderr, "host_fixture:%d: %s: %s (client=%s controller=%s)\n",
            line, f.name, expr, f.client_log, f.controller_log);
    exit(EXIT_FAILURE);
}
#define CHECK(e) do { if (!(e)) fail(__LINE__, #e); } while (0)

/* Client: Open, Device, File, Pin, Use, unpin (L), Close.
 * Controller: Spb file, Device, kernel File, object reference (+/-). */
static void event(enum driver driver, char ch)
{
    CHECK(f.driver == driver);
    char *s = driver == Client ? f.client_log : f.controller_log;
    size_t n = strlen(s);
    CHECK(n + 1 < sizeof(f.client_log));
    s[n] = ch;
    s[n + 1] = 0;
}

static void setup(const char *name, unsigned selected)
{
    memset(&f, 0, sizeof(f));
    f.name = name;
    for (unsigned i = 0; i < 2; ++i) {
        struct peer *p = &f.peer[i];
        p->client.driver = Client;
        p->controller.driver = Controller;
        /* Same numbers on both peers; neither an ID nor an epoch names a device. */
        p->id_low = 0x89abcdefu; p->id_high = 0x12345678u;
        p->ticket = (MOCHA_PMIC_REQUEST){&p->client, &p->controller, 19, 7};
        p->wrapper = (struct WDFFILEOBJECT__){&p->controller, &p->file};
        p->spb.file = &p->wrapper;
    }
    f.client_peer = f.controller_peer = &f.peer[selected];
    f.board.ticket = f.controller_peer->ticket;
    f.io = (struct WDFIOTARGET__){&f.client_peer->client, &f.client_peer->file, 0};
    f.open_result = f.pin_result = f.use_result = 1;
}

static void clean(void)
{
    CHECK(f.driver == Harness && !f.callback_target && !f.io.open);
    CHECK(!f.board.leased && !f.board.connected);
    CHECK(!f.peer[0].file.extra_refs && !f.peer[1].file.extra_refs && !f.other_open.extra_refs);
    CHECK(total.opens == total.closes && total.leases == total.unpins);
    CHECK(total.references == total.dereferences);
}

WDFFILEOBJECT SpbTargetGetFileObject(SPBTARGET target)
{
    event(Controller, 'S');
    CHECK(target && target == f.callback_target);
    return target->file;
}
WDFDEVICE WdfFileObjectGetDevice(WDFFILEOBJECT file)
{
    event(Controller, 'D');
    CHECK(f.callback_target && file && file == f.callback_target->file);
    return file->device;
}
PFILE_OBJECT WdfFileObjectWdmGetFileObject(WDFFILEOBJECT file)
{
    event(Controller, 'F');
    CHECK(f.callback_target && file && file == f.callback_target->file);
    return file->file;
}
intptr_t ObReferenceObject(void *object)
{
    event(Controller, '+');
    CHECK(f.callback_target && f.callback_target->file);
    CHECK(object && object == f.callback_target->file->file);
    ++total.references;
    return ++((PFILE_OBJECT)object)->extra_refs;
}
intptr_t ObDereferenceObject(void *object)
{
    event(Controller, '-');
    CHECK(object == &f.peer[0].file || object == &f.peer[1].file || object == &f.other_open);
    CHECK(((PFILE_OBJECT)object)->extra_refs > 0);
    ++total.dereferences;
    return --((PFILE_OBJECT)object)->extra_refs;
}

static NTSTATUS connect_file(WDFDEVICE expected, WDFDEVICE device, SPBTARGET target, PFILE_OBJECT *out)
{
    enum driver caller = f.driver;
    f.driver = Controller;
    f.callback_target = target;
    NTSTATUS status = MochaI2c5ReferenceFile(expected, device, target, out);
    f.callback_target = NULL;
    f.driver = caller;
    return status;
}
static void drop_file(PFILE_OBJECT file)
{
    enum driver caller = f.driver;
    f.driver = Controller;
    MochaI2c5DereferenceFile(file);
    f.driver = caller;
}

int MochaPmicOpenAssigned(void *device, void *list, unsigned low, unsigned high, void **out)
{
    struct peer *p = f.client_peer, *c = f.controller_peer;
    event(Client, 'O');
    ++total.open_attempts;
    CHECK(device == &p->client && list == &p->translated && low == p->id_low && high == p->id_high);
    CHECK(out && !*out && !f.io.open && !f.board.connected && !f.board.leased);
    if (f.open_result != 1 || f.null_open) return f.open_result;
    /* Simulate a connect during open. The callback gets its OWN SPBTARGET;
     * its kernel FILE_OBJECT is not taken from the returning client target. */
    (void)connect_file(&c->controller, &c->controller, &c->spb, &f.board.connected);
    f.io.open = 1;
    *out = &f.io;
    ++total.opens;
    return 1;
}
WDFDEVICE WdfIoTargetGetDevice(WDFIOTARGET target)
{
    event(Client, 'D');
    CHECK(target == &f.io && target->open);
    return target->device;
}
PFILE_OBJECT WdfIoTargetWdmGetTargetFileObject(WDFIOTARGET target)
{
    event(Client, 'F');
    CHECK(target == &f.io && target->open);
    return target->file;
}
void MochaPmicCloseAssigned(void *target)
{
    if (!target) return; /* Per the imported close contract. */
    event(Client, 'C');
    CHECK(target == &f.io && f.io.open && !f.board.leased);
    f.io.open = 0;
    ++total.closes;
    if (f.board.connected) {
        drop_file(f.board.connected);
        f.board.connected = NULL;
    }
}

static int same_ticket(const MOCHA_PMIC_REQUEST *a, const MOCHA_PMIC_REQUEST *b)
{
    return a->Client == b->Client && a->Controller == b->Controller &&
           a->EpochLow == b->EpochLow && a->EpochHigh == b->EpochHigh;
}
static int pin(void *cookie, const MOCHA_PMIC_REQUEST *request,
               PFILE_OBJECT opened, PFILE_OBJECT *out)
{
    CHECK(opened == f.io.file);
    struct lookup *b = cookie;
    event(Client, 'P');
    ++total.pin_attempts;
    CHECK(b == &f.board && request && out && !*out && f.io.open && !b->leased);
    if (!b->connected || !same_ticket(request, &b->ticket)) return 0;
    CHECK(b->connected->extra_refs == 1);
    if (!f.null_pin) *out = b->connected; /* Even a failed Pin can leave a value, but no lease. */
    if (f.pin_result == 1) { b->leased = 1; ++total.leases; }
    return f.pin_result;
}
static void unpin(void *cookie)
{
    struct lookup *b = cookie;
    event(Client, 'L');
    CHECK(b == &f.board && b->leased && b->connected && b->connected->extra_refs == 1 && f.io.open);
    b->leased = 0;
    ++total.unpins;
}
static int use(void *cookie, WDFIOTARGET target)
{
    struct lookup *b = cookie;
    event(Client, 'U');
    CHECK(b == &f.board && b->leased && b->connected && b->connected->extra_refs == 1);
    CHECK(target == &f.io && target->open && target->device == &f.client_peer->client);
    CHECK(!f.null_pin && target->file == b->connected);
    ++total.uses;
    return f.use_result;
}
static const MOCHA_ROUTE_OPS ops = {pin, unpin, use};

static void controller_case(const char *name, WDFDEVICE expected, WDFDEVICE device,
                            SPBTARGET target, int null_out, const char *trace, PFILE_OBJECT want)
{
    /* A prefilled slot must be cleared on failure; never leak a prior reference. */
    PFILE_OBJECT out = &f.other_open;
    f.name = name;
    f.controller_log[0] = 0;
    NTSTATUS s = connect_file(expected, device, target, null_out ? NULL : &out);
    if (want) {
        CHECK(s == STATUS_SUCCESS && out == want && out->extra_refs == 1);
        drop_file(out);
    } else {
        CHECK(!NT_SUCCESS(s) && (null_out || !out));
    }
    CHECK(strcmp(f.controller_log, trace) == 0);
    ++total.controller_cases;
    clean();
}
static void controller_tests(void)
{
    setup("controller", 0);
    struct peer *p = &f.peer[0];
    WDFDEVICE c = &p->controller;
    SPBTARGET t = &p->spb;
    controller_case("null output", c, c, t, 1, "", NULL);
    controller_case("null expected", NULL, c, t, 0, "", NULL);
    controller_case("null callback device", c, NULL, t, 0, "", NULL);
    controller_case("null callback target", c, c, NULL, 0, "", NULL);
    controller_case("other callback device", c, &f.peer[1].controller, t, 0, "", NULL);
    t->file = NULL;
    controller_case("no SpbCx file", c, c, t, 0, "S", NULL);
    t->file = &f.peer[1].wrapper;
    controller_case("file belongs to other controller", c, c, t, 0, "SD", NULL);
    t->file = &p->wrapper;
    t->file->device = NULL;
    controller_case("file has no device", c, c, t, 0, "SD", NULL);
    t->file->device = c;
    t->file->file = NULL;
    controller_case("no kernel file", c, c, t, 0, "SDF", NULL);
    t->file->file = &p->file;
    controller_case("reference and release", c, c, t, 0, "SDF+-", &p->file);
    f.controller_log[0] = 0;
    drop_file(NULL);
    CHECK(!f.controller_log[0]);
    ++total.controller_cases;
    clean();
}

static MOCHA_PMIC_BINDING binding(void)
{
    static const unsigned char descriptor[] = {
        0x8e,0x19,0,2,0,1,2,0,0,1,6,0,0x80,0x1a,6,0,0x58,0,
        0x5c,'_','S','B','.','I','2','C','5',0
    };
    struct peer *p = f.client_peer;
    return (MOCHA_PMIC_BINDING){p->ticket, &p->translated, p->id_low, p->id_high,
                                SmpsBusBase, 0x100, SmpsRegisterBytes, descriptor, sizeof(descriptor)};
}
static void route_case(const char *name, const MOCHA_PMIC_BINDING *b,
                       const MOCHA_ROUTE_OPS *callbacks, int wanted, const char *trace)
{
    f.name = name;
    f.client_log[0] = f.controller_log[0] = 0;
    f.driver = Client;
    int result = MochaPmicUseAssignedRoute(b, callbacks, &f.board);
    f.driver = Harness;
    CHECK(result == wanted && strcmp(f.client_log, trace) == 0);
    ++total.client_cases;
    clean();
}
static void malformed(void)
{
    setup("admission", 0);
    MOCHA_PMIC_BINDING b = binding();
    route_case("null binding", NULL, &ops, 0, "");
    route_case("null callbacks", &b, NULL, 0, "");
    MOCHA_ROUTE_OPS o = ops; o.Pin = NULL;
    route_case("null Pin", &b, &o, 0, "");
    o = ops; o.Unpin = NULL;
    route_case("null Unpin", &b, &o, 0, "");
    o = ops; o.Use = NULL;
    route_case("null Use", &b, &o, 0, "");
    b.Current.Client = NULL;
    route_case("null client", &b, &ops, 0, "");
    b = binding(); b.Current.Controller = NULL;
    route_case("null controller", &b, &ops, 0, "");
    b.Current.Controller = b.Current.Client;
    route_case("aliased roles", &b, &ops, 0, "");
    b = binding(); b.Current.EpochHigh = b.Current.EpochLow = 0;
    route_case("no epoch", &b, &ops, 0, "");
    b = binding(); b.Translated = NULL;
    route_case("no translated resources", &b, &ops, 0, "");
    b = binding(); b.IdLow = b.IdHigh = 0;
    route_case("no connection ID", &b, &ops, 0, "");
}

static void run_route(const char *name, int expected, const char *trace)
{
    MOCHA_PMIC_BINDING b = binding();
    route_case(name, &b, &ops, expected, trace);
}
static void client_tests(void)
{
    static const int failures[] = {0, -1, 2}; /* Nonzero is not necessarily success. */
    const char *full = "ODFPULC";
    setup("client", 0);
    run_route("same kernel file", 1, full);
    for (size_t i = 0; i < sizeof(failures)/sizeof(failures[0]); ++i) {
        f.open_result = failures[i]; run_route("open rejected", 0, "O"); f.open_result = 1;
        f.pin_result = failures[i]; run_route("Pin refused", 0, "ODFPC"); f.pin_result = 1;
        f.use_result = failures[i]; run_route("Use failed", 0, full); f.use_result = 1;
    }
    f.null_open = 1;
    run_route("open reports success without a target", 0, "O");
    f.null_open = 0;
    f.io.device = NULL;
    run_route("client target without owner", 0, "ODC");
    f.io.device = &f.peer[1].client;
    run_route("client target owned by peer", 0, "ODC");
    f.io.device = &f.peer[0].controller;
    run_route("client target owned by controller", 0, "ODC");
    f.io.device = &f.peer[0].client;
    f.io.file = NULL;
    run_route("client target without kernel file", 0, "ODFC");
    f.io.file = &f.peer[0].file;
    f.null_pin = 1;
    run_route("lease with no returned file", 0, "ODFPLC");
    f.null_pin = 0;
    f.peer[0].wrapper.file = NULL;
    run_route("no registered controller file", 0, "ODFPC");
    f.peer[0].wrapper.file = &f.other_open;
    run_route("same devices, ID and epoch but a different open file", 0, "ODFPLC");
    f.peer[0].wrapper.file = &f.peer[0].file;
    run_route("fresh match after mismatch", 1, full);

    /* Even if the file is shared, a lease for another peer or epoch is not ours. */
    f.controller_peer = &f.peer[1];
    f.board.ticket = f.peer[1].ticket;
    f.io.file = &f.peer[1].file;
    run_route("same ID and epoch, different client and controller", 0, "ODFPC");
    f.board.ticket.Client = f.peer[0].ticket.Client;
    run_route("same client and epoch, different controller", 0, "ODFPC");
    setup("stale ticket", 0);
    f.board.ticket.Client = &f.peer[1].client;
    run_route("same controller and epoch, different client", 0, "ODFPC");
    f.board.ticket = f.peer[0].ticket; ++f.board.ticket.EpochLow;
    run_route("stale low epoch", 0, "ODFPC");
    f.board.ticket = f.peer[0].ticket; ++f.board.ticket.EpochHigh;
    run_route("stale high epoch", 0, "ODFPC");

    setup("second peer", 1);
    run_route("independent peer, identical ID and epoch", 1, full);
    f.client_peer->id_high = 0; f.board.ticket.EpochHigh = f.client_peer->ticket.EpochHigh = 0;
    run_route("nonzero low halves only", 1, full);
    setup("high halves", 0);
    f.client_peer->id_low = 0; f.board.ticket.EpochLow = f.client_peer->ticket.EpochLow = 0;
    run_route("nonzero high halves only", 1, full);
}

int main(void)
{
    controller_tests();
    malformed();
    client_tests();
    printf("{\"controller_cases\":%u,\"client_cases\":%u,\"open_attempts\":%u,\"opens\":%u,"
           "\"closes\":%u,\"pin_attempts\":%u,\"leases\":%u,\"unpins\":%u,\"uses\":%u,"
           "\"references\":%u,\"dereferences\":%u}\n",
           total.controller_cases, total.client_cases, total.open_attempts, total.opens, total.closes,
           total.pin_attempts, total.leases, total.unpins, total.uses, total.references, total.dereferences);
    return 0;
}

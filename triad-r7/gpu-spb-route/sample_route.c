#include "sample_route.h"
#include "../gpu-smps45-state/spb_read.h"

/* One audited candidate _CRS item, not a Windows Resource Hub response.
 * Fail on variants until they have been independently reviewed. */
static const unsigned char wire[] = {
    0x8e,0x19,0,2,0,1,2,0,0,1,6,0,0x80,0x1a,6,0,0x58,0,
    0x5c,'_','S','B','.','I','2','C','5',0
};

static int admitted(const MOCHA_PMIC_BINDING *b)
{
    if (!b->Translated || !(b->IdLow | b->IdHigh) || b->ControllerBase != SmpsBusBase ||
        b->ControllerLength != 0x100 || b->RegisterBytes != SmpsRegisterBytes ||
        !b->Descriptor || b->DescriptorBytes != sizeof(wire)) return 0;
    for (unsigned i = 0; i < sizeof(wire); ++i)
        if (b->Descriptor[i] != wire[i]) return 0;
    return 1;
}

typedef struct {
    const MOCHA_CONNECTED_FILE *Route;
    void *Cookie;
    MOCHA_SMPS45_VIEW *View;
    int Result;
} ROUTED_SAMPLE;

static int pin(void *cookie, const MOCHA_PMIC_REQUEST *request,
               PFILE_OBJECT opened, PFILE_OBJECT *file)
{
    ROUTED_SAMPLE *s = cookie;
    return s->Route->Pin(s->Cookie, request, opened, file);
}

static void unpin(void *cookie)
{
    ROUTED_SAMPLE *s = cookie;
    s->Route->Unpin(s->Cookie);
}

/* The sampler borrows this already admitted target. Its Release does not
 * drop the outer device grants or inner lease; the route owns both the
 * inner lease and the lifetime of this open until Use returns. */
static int borrow(void *target, MOCHA_SMPS45_TARGET *id)
{
    if (!target) return 0;
    *id = (MOCHA_SMPS45_TARGET){ SmpsBusBase, SmpsAddress, SmpsAddressBits, SmpsRegisterBytes };
    return 1;
}
static void end_borrow(void *target) { (void)target; }

static int sample_open_file(void *cookie, WDFIOTARGET target)
{
    static const MOCHA_SMPS45_OPS rail = { borrow, MochaSmps45ReadByte, end_borrow };
    ROUTED_SAMPLE *s = cookie;
    s->Result = MochaSmps45Observe(&rail, target, s->View);
    return s->Result == SmpsObserved;
}

int MochaPmicSampleRouted(const MOCHA_PMIC_OWNER *owner, void *owner_cookie,
                          const MOCHA_PMIC_REQUEST *request, const MOCHA_CONNECTED_FILE *route,
                          void *route_cookie, MOCHA_SMPS45_VIEW *out)
{
    static const MOCHA_ROUTE_OPS ops = { pin, unpin, sample_open_file };
    MOCHA_PMIC_BINDING b = {0};
    MOCHA_SMPS45_VIEW view = {0};
    ROUTED_SAMPLE s = { route, route_cookie, &view, PmicSampleRouteRejected };
    if (!out) return PmicSampleInvalid;
    *out = view;
    if (!owner || !owner->Pin || !owner->Unpin || !route || !route->Pin || !route->Unpin ||
        !request || !request->Client || !request->Controller || request->Client == request->Controller ||
        !(request->EpochLow | request->EpochHigh)) return PmicSampleInvalid;
    if (owner->Pin(owner_cookie, &b) != 1) return PmicSampleUnavailable;
    if (b.Current.Client != request->Client || b.Current.Controller != request->Controller ||
        b.Current.EpochLow != request->EpochLow || b.Current.EpochHigh != request->EpochHigh)
        s.Result = PmicSampleStale;
    else if (!admitted(&b)) s.Result = PmicSampleWrongBinding;
    else {
        /* Use sets the detailed rail status only if it actually ran. A refused
         * open/owner/file comparison leaves RouteRejected and the output zero. */
        (void)MochaPmicUseAssignedRoute(&b, &ops, &s);
    }
    owner->Unpin(owner_cookie);
    if (s.Result == SmpsObserved) *out = view;
    return s.Result;
}

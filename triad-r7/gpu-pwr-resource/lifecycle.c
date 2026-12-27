#include "prepare.h"

typedef struct { MOCHA_PWR_RANGE Assigned; } MOCHA_PWR_CONTEXT;
WDF_DECLARE_CONTEXT_TYPE_WITH_NAME(MOCHA_PWR_CONTEXT, MochaPwrGetContext)

static EVT_WDF_DEVICE_PREPARE_HARDWARE Prepare;
static EVT_WDF_DEVICE_RELEASE_HARDWARE Release;

static NTSTATUS Prepare(WDFDEVICE device, WDFCMRESLIST raw, WDFCMRESLIST translated)
{
    MOCHA_PWR_CONTEXT *ctx = device ? MochaPwrGetContext(device) : NULL;
    if (!ctx) return STATUS_INVALID_DEVICE_STATE;
    return MochaPwrCollectAssigned(raw, translated, &ctx->Assigned);
}

static NTSTATUS Release(WDFDEVICE device, WDFCMRESLIST translated)
{
    MOCHA_PWR_CONTEXT *ctx = device ? MochaPwrGetContext(device) : NULL;
    UNREFERENCED_PARAMETER(translated);
    if (!ctx) return STATUS_INVALID_DEVICE_STATE;
    ctx->Assigned.Low = ctx->Assigned.High = ctx->Assigned.Length = 0;
    return STATUS_SUCCESS;
}

/* New, initialized records for a single private FDO. The caller must still
 * register the callbacks and use these attributes in WdfDeviceCreate. No
 * ranges are published to other callbacks or to the GPU device. */
NTSTATUS MochaPwrConfigureCallbacks(WDF_PNPPOWER_EVENT_CALLBACKS *pnp, WDF_OBJECT_ATTRIBUTES *attrs)
{
    if (!pnp || !attrs || pnp->Size != sizeof(*pnp) || attrs->Size != sizeof(*attrs) ||
        pnp->EvtDevicePrepareHardware || pnp->EvtDeviceReleaseHardware ||
        attrs->ContextTypeInfo || attrs->ContextSizeOverride) return STATUS_INVALID_PARAMETER;
    WDF_OBJECT_ATTRIBUTES_SET_CONTEXT_TYPE(attrs, MOCHA_PWR_CONTEXT);
    pnp->EvtDevicePrepareHardware = Prepare;
    pnp->EvtDeviceReleaseHardware = Release;
    return STATUS_SUCCESS;
}

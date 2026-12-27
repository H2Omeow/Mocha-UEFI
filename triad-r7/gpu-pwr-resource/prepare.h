#ifndef MOCHA_PWR_PREPARE_H
#define MOCHA_PWR_PREPARE_H
#include "resource.h"
#include <wdf.h>

/* Call only from the separately bound board function, in EvtDevicePrepareHardware.
 * Its serialized per-device storage must be invalidated at release or failed start.
 * This internal helper is not a registered PnP callback, an IOCTL or an MMIO API. */
_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaPwrCollectAssigned(WDFCMRESLIST raw, WDFCMRESLIST translated, MOCHA_PWR_RANGE *out);

/* Configure only unused fields of initialized private-device records. */
NTSTATUS MochaPwrConfigureCallbacks(WDF_PNPPOWER_EVENT_CALLBACKS *pnp, WDF_OBJECT_ATTRIBUTES *attrs);
#endif

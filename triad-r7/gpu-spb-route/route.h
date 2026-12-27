#ifndef MOCHA_SPB_ROUTE_H
#define MOCHA_SPB_ROUTE_H
#include <ntddk.h>
#include <wdf.h>
#include <spbcx.h>
#include "../gpu-pmic-connection/sample.h"

/* Controller driver only: expected is its independently bound, live controller.
 * Call during its target connect, before that target can disappear. A successful
 * reference preserves a FILE_OBJECT, not an open, a power state or a target. */
_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaI2c5ReferenceFile(WDFDEVICE expected, WDFDEVICE controller,
                                SPBTARGET target, PFILE_OBJECT *out);
_IRQL_requires_(PASSIVE_LEVEL)
void MochaI2c5DereferenceFile(PFILE_OBJECT file);

typedef struct {
    /* The board owner looks up a *connected* target on the expected controller
     * in this live session. Exactly 1 takes a disconnect-safe lease on it.
     * The open file is a lookup key only. Return the independently registered
     * file. Unpin before closing the open. */
    int (*Pin)(void *cookie, const MOCHA_PMIC_REQUEST *request,
               PFILE_OBJECT opened, PFILE_OBJECT *file);
    void (*Unpin)(void *cookie);
    int (*Use)(void *cookie, WDFIOTARGET target); /* synchronous, no retained target */
} MOCHA_ROUTE_OPS;

/* Client driver only; the outer owner ALREADY holds the devices, exact assigned
 * binding, bus and power grants across open through close. Never give callbacks
 * a mutable binding, permit concurrent close, or hold a controller completion
 * lock across this operation. Equality is necessary here; never fall back to
 * address, ID, filename, connection tag, or matching controller resources. */
_IRQL_requires_(PASSIVE_LEVEL)
int MochaPmicUseAssignedRoute(const MOCHA_PMIC_BINDING *b, const MOCHA_ROUTE_OPS *ops,
                              void *cookie);
#endif

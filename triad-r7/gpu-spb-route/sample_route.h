#ifndef MOCHA_PMIC_SAMPLE_ROUTE_H
#define MOCHA_PMIC_SAMPLE_ROUTE_H
#include "route.h"

typedef struct {
    int (*Pin)(void *cookie, const MOCHA_PMIC_REQUEST *request,
               PFILE_OBJECT opened, PFILE_OBJECT *file);
    void (*Unpin)(void *cookie);
} MOCHA_CONNECTED_FILE;

enum { PmicSampleRouteRejected = PmicSampleOpenFailed + 1 };

/* Stable, non-overlapping storage at PASSIVE_LEVEL. The outer owner must hold
 * both devices and all board/firmware grants through close. The inner owner
 * leases a live connected file independently of the client's open. Neither a
 * pointer comparison nor a successful read establishes either owner's grants. */
_IRQL_requires_(PASSIVE_LEVEL)
int MochaPmicSampleRouted(const MOCHA_PMIC_OWNER *owner, void *owner_cookie,
                          const MOCHA_PMIC_REQUEST *request, const MOCHA_CONNECTED_FILE *route,
                          void *route_cookie, MOCHA_SMPS45_VIEW *out);
#endif

#ifndef MOCHA_GPU_BINDING_H
#define MOCHA_GPU_BINDING_H

#include "probe.h"
#include <cfgmgr32.h>

/* Same-process witnesses, never file/log fields or reusable authorization. */
struct board_binding {
    LUID luid;
    DEVINST dev;
    WCHAR instance[MAX_DEVICE_ID_LEN];
    WCHAR path[128];
};
int board_bound(LUID luid, const struct board_binding *previous, struct board_binding *out);

#endif

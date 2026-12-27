#ifndef MOCHA_FIELD_PNP_H
#define MOCHA_FIELD_PNP_H
#include "check.h"
#include <setupapi.h>
#include <cfgmgr32.h>

enum PnpRole { PNP_HOST, PNP_F1, PNP_F2 };
typedef struct { BOOL attempted; CONFIGRET cr; DWORD flags, problem; } PnpSample;
void pnp_detail(HDEVINFO set, SP_DEVINFO_DATA *dev, enum PnpRole role, PnpSample cm);
#endif

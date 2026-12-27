#include "route.h"
#include "../gpu-pmic-connection/open.h"

int MochaPmicUseAssignedRoute(const MOCHA_PMIC_BINDING *b, const MOCHA_ROUTE_OPS *ops,
                              void *cookie)
{
    void *opened = NULL;
    PFILE_OBJECT client_file, controller_file = NULL;
    int used = 0;
    if (!b || !ops || !ops->Pin || !ops->Unpin || !ops->Use ||
        !b->Current.Client || !b->Current.Controller || b->Current.Client == b->Current.Controller ||
        !(b->Current.EpochLow | b->Current.EpochHigh) || !b->Translated || !(b->IdLow | b->IdHigh))
        return 0;
    if (MochaPmicOpenAssigned(b->Current.Client, b->Translated, b->IdLow, b->IdHigh, &opened) != 1)
        return 0;
    WDFIOTARGET target = (WDFIOTARGET)opened;
    if (target && WdfIoTargetGetDevice(target) == (WDFDEVICE)b->Current.Client) {
        client_file = WdfIoTargetWdmGetTargetFileObject(target);
        if (client_file && ops->Pin(cookie, &b->Current, client_file, &controller_file) == 1) {
            if (client_file == controller_file) used = ops->Use(cookie, target) == 1;
            ops->Unpin(cookie);
        }
    }
    MochaPmicCloseAssigned(opened);
    return used;
}

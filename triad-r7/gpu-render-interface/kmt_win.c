/* User-mode client, linked only to the three public GDI thunks. The WDK
 * view supplies their official declarations on this trimmed build host. */
#include "capability.h"
int MochaCheckRenderPath(PCWSTR path, UINT cch, LUID expected) {
    D3DKMT_ADAPTERTYPE type={.Value=0};
    return MochaQueryInterfaceRender(D3DKMTOpenAdapterFromDeviceName, D3DKMTQueryAdapterInfo,
                                     D3DKMTCloseAdapter, path, cch, expected, &type);
}

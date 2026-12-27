#ifndef MOCHA_RENDER_INTERFACE_CAPABILITY_H
#define MOCHA_RENDER_INTERFACE_CAPABILITY_H

#ifndef _D3DKMTHK_H_
#ifdef _KERNEL_MODE
/* The trimmed WDK has the thunk declarations but not the SDK umbrella. */
#include <ntddk.h>
#include <windef.h>
typedef struct tagPALETTEENTRY PALETTEENTRY;
#else
#include <windows.h>
#endif
#include <d3dkmthk.h>
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* Local read bound, not an interface-name format or OS discovery limit. */
enum { MOCHA_RENDER_MAX_PATH_CCH = 32767 };

enum mocha_render_result {
    MOCHA_RENDER_OK = 0,
    MOCHA_RENDER_ARGUMENT,
    MOCHA_RENDER_OPEN_FAILED,
    MOCHA_RENDER_BAD_OPEN,
    MOCHA_RENDER_LUID_MISMATCH,
    MOCHA_RENDER_QUERY_FAILED,
    MOCHA_RENDER_BAD_QUERY,
    MOCHA_RENDER_NOT_HARDWARE_RENDER,
    MOCHA_RENDER_CLOSE_FAILED
};

/* Same-process Windows ARM32 client, synchronous calls only. The caller
 * independently establishes active interface ownership and the expected LUID;
 * never infer either from this query. path_cch is the exact readable length
 * in WCHARs INCLUDING the final NUL, not the capacity. Keep the path stable
 * and separate from the aligned, writable output. Only OK replaces *out_type;
 * its previous contents need not be zero. No handle is transferred. */
enum mocha_render_result MochaQueryInterfaceRender(
    PFND3DKMT_OPENADAPTERFROMDEVICENAME open_adapter,
    PFND3DKMT_QUERYADAPTERINFO query_adapter,
    PFND3DKMT_CLOSEADAPTER close_adapter, PCWSTR path, UINT path_cch,
    LUID expected, D3DKMT_ADAPTERTYPE *out_type);

#ifdef __cplusplus
}
#endif
#endif

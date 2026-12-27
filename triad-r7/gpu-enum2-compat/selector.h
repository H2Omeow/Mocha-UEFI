#ifndef MOCHA_GPU_ENUM2_SELECTOR_H
#define MOCHA_GPU_ENUM2_SELECTOR_H

/* Windows ARM32 user-mode client. A caller which already included the WDK
 * thunk header need not include the Windows SDK umbrella a second time. */
#ifndef _D3DKMTHK_H_
#include <windows.h>
#include <d3dkmthk.h>
#endif

/* A local work bound, not an operating-system limit on EnumAdapters2. */
enum { MOCHA_ENUM2_LIMIT = 16 };

enum mocha_enum2_result {
    MOCHA_ENUM2_TAKEN = 0,
    MOCHA_ENUM2_ARGUMENT,
    MOCHA_ENUM2_COUNT_FAILED,
    MOCHA_ENUM2_LIMIT_EXCEEDED,
    MOCHA_ENUM2_FILL_FAILED,
    MOCHA_ENUM2_BATCH_CHANGED,
    MOCHA_ENUM2_MALFORMED,
    MOCHA_ENUM2_DUPLICATE,
    MOCHA_ENUM2_NO_MATCH,
    MOCHA_ENUM2_NO_DISPLAY_SOURCE,
    MOCHA_ENUM2_CLOSE_FAILED
};

/* board must be the same-process, independently board-bound LUID; Enum2 is
 * not identity evidence. Call serially, with synchronous genuine thunks (or
 * mocks), and an initially zero owned slot. Only TAKEN transfers an open
 * handle; the caller then closes it once. A nonempty slot is left untouched. */
enum mocha_enum2_result MochaEnum2TakeDisplay(PFND3DKMT_ENUMADAPTERS2 enumerate,
    PFND3DKMT_CLOSEADAPTER close_adapter, LUID board, D3DKMT_HANDLE *owned);

#endif

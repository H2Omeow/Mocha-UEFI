#include "selector.h"
#include <stddef.h>

_Static_assert(sizeof(void *) == 4 && sizeof(LUID) == 8 && sizeof(D3DKMT_HANDLE) == 4,
               "Windows ARM32 required");
_Static_assert(sizeof(D3DKMT_ENUMADAPTERS2) == 8 &&
               offsetof(D3DKMT_ENUMADAPTERS2, NumAdapters) == 0 &&
               offsetof(D3DKMT_ENUMADAPTERS2, pAdapters) == 4, "Enum2 packet");
_Static_assert(sizeof(D3DKMT_ADAPTERINFO) == 20 &&
               offsetof(D3DKMT_ADAPTERINFO, hAdapter) == 0 &&
               offsetof(D3DKMT_ADAPTERINFO, AdapterLuid) == 4 &&
               offsetof(LUID, LowPart) == 0 && offsetof(LUID, HighPart) == 4 &&
               offsetof(D3DKMT_ADAPTERINFO, NumOfSources) == 12 &&
               offsetof(D3DKMT_ADAPTERINFO, bPresentMoveRegionsPreferred) == 16,
               "Enum2 row");
_Static_assert(sizeof(D3DKMT_CLOSEADAPTER) == 4 &&
               offsetof(D3DKMT_CLOSEADAPTER, hAdapter) == 0, "close packet");

static int same_luid(LUID a, LUID b) {
    return a.LowPart == b.LowPart && a.HighPart == b.HighPart;
}

static int seen_handle(const D3DKMT_ADAPTERINFO *rows, ULONG i) {
    for (ULONG j = 0; j < i; ++j)
        if (rows[j].hAdapter == rows[i].hAdapter) return 1;
    return 0;
}

static enum mocha_enum2_result select_row(const D3DKMT_ADAPTERINFO *rows, ULONG n,
                                          LUID board, D3DKMT_HANDLE *candidate) {
    for (ULONG i = 0; i < n; ++i) {
        const D3DKMT_ADAPTERINFO *row = &rows[i];
        if (!row->hAdapter || (!row->AdapterLuid.LowPart && !row->AdapterLuid.HighPart))
            return MOCHA_ENUM2_MALFORMED;
        if (seen_handle(rows, i)) return MOCHA_ENUM2_DUPLICATE;
        for (ULONG j = 0; j < i; ++j)
            if (same_luid(row->AdapterLuid, rows[j].AdapterLuid)) return MOCHA_ENUM2_DUPLICATE;
    }
    for (ULONG i = 0; i < n; ++i) {
        if (!same_luid(rows[i].AdapterLuid, board)) continue;
        if (!rows[i].NumOfSources) return MOCHA_ENUM2_NO_DISPLAY_SOURCE;
        *candidate = rows[i].hAdapter;
        return MOCHA_ENUM2_TAKEN;
    }
    return MOCHA_ENUM2_NO_MATCH;
}

static NTSTATUS close_one(PFND3DKMT_CLOSEADAPTER close_adapter, D3DKMT_HANDLE handle) {
    D3DKMT_CLOSEADAPTER packet = { handle };
    return close_adapter(&packet);
}

enum mocha_enum2_result MochaEnum2TakeDisplay(PFND3DKMT_ENUMADAPTERS2 enumerate,
    PFND3DKMT_CLOSEADAPTER close_adapter, LUID board, D3DKMT_HANDLE *owned) {
    D3DKMT_ENUMADAPTERS2 call = {0, NULL};
    D3DKMT_ADAPTERINFO rows[MOCHA_ENUM2_LIMIT];
    D3DKMT_HANDLE candidate = 0;
    enum mocha_enum2_result result;
    int close_failed = 0;

    if (!owned || *owned || !enumerate || !close_adapter || (!board.LowPart && !board.HighPart))
        return MOCHA_ENUM2_ARGUMENT;
    if (enumerate(&call) != 0) return MOCHA_ENUM2_COUNT_FAILED;
    if (call.pAdapters != NULL) return MOCHA_ENUM2_MALFORMED;
    const ULONG capacity = call.NumAdapters;
    if (!capacity) return MOCHA_ENUM2_NO_MATCH;
    if (capacity > MOCHA_ENUM2_LIMIT) return MOCHA_ENUM2_LIMIT_EXCEEDED;

    for (ULONG i = 0; i < capacity; ++i) rows[i] = (D3DKMT_ADAPTERINFO){0};
    call.pAdapters = rows;
    if (enumerate(&call) != 0) return MOCHA_ENUM2_FILL_FAILED;

    /* A successful call grants only the reported prefix in our supplied
     * array. Never follow a rewritten pointer, stale tail or oversized count. */
    const ULONG n = call.NumAdapters < capacity ? call.NumAdapters : capacity;
    if (call.pAdapters != rows) result = MOCHA_ENUM2_MALFORMED;
    else if (call.NumAdapters != capacity) result = MOCHA_ENUM2_BATCH_CHANGED;
    else result = select_row(rows, n, board, &candidate);

    for (ULONG i = 0; i < n; ++i) {
        D3DKMT_HANDLE h = rows[i].hAdapter;
        if (!h || h == candidate || seen_handle(rows, i)) continue;
        if (close_one(close_adapter, h) != 0) close_failed = 1;
    }
    if (close_failed) {
        /* A failed close has uncertain disposition. Don't retry it or transfer
         * the candidate after partial cleanup. */
        if (candidate) (void)close_one(close_adapter, candidate);
        return MOCHA_ENUM2_CLOSE_FAILED;
    }
    if (result == MOCHA_ENUM2_TAKEN) *owned = candidate;
    return result;
}

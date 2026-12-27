#include "capability.h"
#include <stddef.h>

_Static_assert(sizeof(void *) == 4 && sizeof(WCHAR) == 2 && sizeof(D3DKMT_HANDLE) == 4 &&
               sizeof(NTSTATUS) == 4 && sizeof(LUID) == 8 && offsetof(LUID, LowPart) == 0 &&
               offsetof(LUID, HighPart) == 4, "Windows ARM32 ABI required");
_Static_assert(sizeof(D3DKMT_OPENADAPTERFROMDEVICENAME) == 16 &&
               offsetof(D3DKMT_OPENADAPTERFROMDEVICENAME, pDeviceName) == 0 &&
               offsetof(D3DKMT_OPENADAPTERFROMDEVICENAME, hAdapter) == 4 &&
               offsetof(D3DKMT_OPENADAPTERFROMDEVICENAME, AdapterLuid) == 8, "open packet");
_Static_assert(sizeof(D3DKMT_QUERYADAPTERINFO) == 16 &&
               offsetof(D3DKMT_QUERYADAPTERINFO, hAdapter) == 0 &&
               offsetof(D3DKMT_QUERYADAPTERINFO, Type) == 4 &&
               offsetof(D3DKMT_QUERYADAPTERINFO, pPrivateDriverData) == 8 &&
               offsetof(D3DKMT_QUERYADAPTERINFO, PrivateDriverDataSize) == 12 &&
               KMTQAITYPE_ADAPTERTYPE == 15 && sizeof(D3DKMT_ADAPTERTYPE) == 4 &&
               offsetof(D3DKMT_ADAPTERTYPE, Value) == 0, "adapter type query");
_Static_assert(sizeof(D3DKMT_CLOSEADAPTER) == 4 &&
               offsetof(D3DKMT_CLOSEADAPTER, hAdapter) == 0, "close packet");

static int valid_buffers(PCWSTR path, UINT cch, D3DKMT_ADAPTERTYPE *out) {
    const ULONG_PTR p = (ULONG_PTR)path, o = (ULONG_PTR)out;
    if (!p || p % sizeof(WCHAR) || !o || o % sizeof(*out) ||
        cch < 2 || cch > MOCHA_RENDER_MAX_PATH_CCH) return 0;
    const ULONG_PTR bytes = cch * sizeof(WCHAR);
    if (p > ~(ULONG_PTR)0 - (bytes - 1)) return 0;
    /* The output is an aligned word, so its last byte cannot wrap. */
    if (p <= o + sizeof(*out) - 1 && o <= p + (bytes - 1)) return 0;
    for (UINT i = 0; i < cch - 1; ++i)
        if (!path[i]) return 0;
    return path[cch - 1] == 0;
}

static enum mocha_render_result query_type(PFND3DKMT_QUERYADAPTERINFO query_adapter,
                                           D3DKMT_HANDLE granted, UINT *value) {
    D3DKMT_ADAPTERTYPE type = { .Value = 0 };
    D3DKMT_QUERYADAPTERINFO q = { granted, KMTQAITYPE_ADAPTERTYPE, &type, sizeof(type) };
    if (query_adapter(&q) != 0) return MOCHA_RENDER_QUERY_FAILED;
    if (q.hAdapter != granted || q.Type != KMTQAITYPE_ADAPTERTYPE ||
        q.pPrivateDriverData != &type || q.PrivateDriverDataSize != sizeof(type))
        return MOCHA_RENDER_BAD_QUERY;
    if (!type.RenderSupported || type.SoftwareDevice) return MOCHA_RENDER_NOT_HARDWARE_RENDER;
    *value = type.Value;
    return MOCHA_RENDER_OK;
}

enum mocha_render_result MochaQueryInterfaceRender(
    PFND3DKMT_OPENADAPTERFROMDEVICENAME open_adapter,
    PFND3DKMT_QUERYADAPTERINFO query_adapter,
    PFND3DKMT_CLOSEADAPTER close_adapter, PCWSTR path, UINT path_cch,
    LUID expected, D3DKMT_ADAPTERTYPE *out_type) {
    if (!open_adapter || !query_adapter || !close_adapter ||
        (!expected.LowPart && !expected.HighPart) || !valid_buffers(path, path_cch, out_type))
        return MOCHA_RENDER_ARGUMENT;

    D3DKMT_OPENADAPTERFROMDEVICENAME opened = { .pDeviceName = path };
    if (open_adapter(&opened) != 0) return MOCHA_RENDER_OPEN_FAILED;
    const D3DKMT_HANDLE granted = opened.hAdapter;
    if (!granted) return MOCHA_RENDER_BAD_OPEN;

    enum mocha_render_result result;
    UINT value = 0;
    if (opened.pDeviceName != path || (!opened.AdapterLuid.LowPart && !opened.AdapterLuid.HighPart))
        result = MOCHA_RENDER_BAD_OPEN;
    else if (opened.AdapterLuid.LowPart != expected.LowPart || opened.AdapterLuid.HighPart != expected.HighPart)
        result = MOCHA_RENDER_LUID_MISMATCH;
    else
        result = query_type(query_adapter, granted, &value);

    /* Every grant reaches this one attempt, using the open result, not the
     * query packet. A failed close has uncertain disposition: never retry. */
    D3DKMT_CLOSEADAPTER close = { .hAdapter = granted };
    if (close_adapter(&close) != 0 || close.hAdapter != granted) return MOCHA_RENDER_CLOSE_FAILED;
    if (result == MOCHA_RENDER_OK) out_type->Value = value;
    return result;
}

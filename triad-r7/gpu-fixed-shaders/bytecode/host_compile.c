/* Host-only adapter for the public vkd3d D3DCompile/D3DDisassemble APIs.
 * No D3D device is created. No Windows loader, guest, Wine prefix or SDK headers.
 * The declarations below are the x86-64 vkd3d-utils ABI (D3DCompiler + ID3DBlob).
 */
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#if !defined(__linux__) || !defined(__x86_64__)
#error "This adapter targets the pinned native x86-64 Linux vkd3d libraries."
#endif
#define WINAPI __attribute__((ms_abi))

typedef int32_t HRESULT;
typedef struct ID3DBlob ID3DBlob;
struct ID3DBlob {
    const struct {
        HRESULT  (WINAPI *QueryInterface)(ID3DBlob *, const void *, void **);
        uint32_t (WINAPI *AddRef)(ID3DBlob *);
        uint32_t (WINAPI *Release)(ID3DBlob *);
        void *   (WINAPI *GetBufferPointer)(ID3DBlob *);
        size_t   (WINAPI *GetBufferSize)(ID3DBlob *);
    } *lpVtbl;
};

typedef HRESULT (WINAPI *Compile)(const void *, size_t, const char *, const void *,
        void *, const char *, const char *, uint32_t, uint32_t, ID3DBlob **, ID3DBlob **);
typedef HRESULT (WINAPI *Disassemble)(const void *, size_t, uint32_t, const char *, ID3DBlob **);

static int dump_blob(FILE *f, ID3DBlob *b)
{
    size_t n = b->lpVtbl->GetBufferSize(b);
    return fwrite(b->lpVtbl->GetBufferPointer(b), 1, n, f) == n && fflush(f) == 0;
}

int main(int argc, char **argv)
{
    unsigned char input[65536];
    ID3DBlob *result = NULL, *diagnostic = NULL;
    void *utils = NULL;
    size_t size;
    HRESULT hr;
    if (argc != 5) {
        fprintf(stderr, "usage: %s SHADER_SO CORE_SO UTILS_SO vs_4_0|ps_4_0|disassemble\n", argv[0]);
        return 2;
    }
    /* Steam's runtime stores versioned objects without soname symlinks. Loading
     * them by full path in dependency order keeps the host loader on this build. */
    for (int i = 1; i <= 3; ++i) {
        utils = dlopen(argv[i], RTLD_NOW | RTLD_LOCAL);
        if (!utils) { fprintf(stderr, "%s\n", dlerror()); return 2; }
    }
    size = fread(input, 1, sizeof(input), stdin);
    if (!size || size == sizeof(input) || ferror(stdin)) {
        fprintf(stderr, "expected a non-empty shader smaller than %zu bytes\n", sizeof(input));
        return 2;
    }
    if (!strcmp(argv[4], "disassemble")) {
        Disassemble disassemble = (Disassemble)dlsym(utils, "D3DDisassemble");
        if (!disassemble) { fprintf(stderr, "%s\n", dlerror()); return 2; }
        hr = disassemble(input, size, 0, NULL, &result);
    } else if (!strcmp(argv[4], "vs_4_0") || !strcmp(argv[4], "ps_4_0")) {
        Compile compile = (Compile)dlsym(utils, "D3DCompile");
        if (!compile) { fprintf(stderr, "%s\n", dlerror()); return 2; }
        hr = compile(input, size, NULL, NULL, NULL, "main", argv[4], 0, 0, &result, &diagnostic);
        if (diagnostic) { dump_blob(stderr, diagnostic); diagnostic->lpVtbl->Release(diagnostic); }
    } else {
        fprintf(stderr, "unknown compiler operation: %s\n", argv[4]);
        return 2;
    }
    if (hr < 0 || !result) {
        fprintf(stderr, "%s: HRESULT 0x%08x\n", argv[4], (unsigned int)hr);
        return 1;
    }
    int ok = dump_blob(stdout, result);
    result->lpVtbl->Release(result);
    return !ok;
}

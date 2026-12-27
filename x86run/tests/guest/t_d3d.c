/* Direct3D 9 里两边大小不同的结构：系统不能写出 x86 程序的缓冲区 */
#include "g.h"
typedef s32 (STD *fn_id)(void *, u32, u32, void *);
void start(void) {
    HANDLE m = LoadLibraryA("d3d9.dll");
    void *(STD *make)(u32) = m ? GetProcAddress(m, "Direct3DCreate9") : 0;
    s32 (STD *makex)(u32, void **) = m ? GetProcAddress(m, "Direct3DCreate9Ex") : 0;
    void *d = make ? make(32) : 0, *x = 0;
    u32 b[0x480 / 4];
    if (makex) makex(32, &x);
    hex((u32)d); hex((u32)x); put("\r\n");
    for (u32 pass = 0; pass < 2; pass++) {
        void *o = pass ? x : d;
        for (u32 k = 0; k < 0x480 / 4; k++) b[k] = 0xabcdef01;
        if (!o) { put("no d3d9 here\r\n"); continue; }
        s32 r = ((fn_id)(*(void ***)o)[5])(o, 0, 0, b);
        hex(r); hex(b[0x428 / 4]); hex(b[0x42c / 4]); put((char *)b + 512); put("\r\n");
        check("GetAdapterIdentifier", r >= 0 && b[0] != 0xabcdef01);
        check("nothing written past the end", b[0x44c / 4] == 0xabcdef01 && b[0x450 / 4] == 0xabcdef01);
    }
    put(nbad ? "FAILED\r\n" : "ALL OK\r\n");
    ExitProcess(nbad);
}

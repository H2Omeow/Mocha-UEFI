/* 系统的签名验证：同一份代码编成 x86（经 x86run）和 ARM（tests/vm/trust.c，直接跑），两边结果应该一样 */
#include "g.h"
#ifdef _M_ARM
IMP HANDLE LoadLibraryExW(const wchar *, HANDLE, u32);
#define LoadLibraryA(x) LoadLibraryExW(L##x, 0, 0)
#endif
static void one(s32 (STD *verify)(HANDLE, const void *, void *), const wchar *path) {
    static const u32 action[4] = { 0x00aac56b, 0x11d0cd44, 0xc000c28c, 0xee95c24f };
    u32 file[4] = { 16, (u32)path, 0, 0 }, data[12] = { 48, 0, 0, 2, 0, 1, (u32)file, 1, 0, 0, 0x1000, 0 };      /* 不弹窗、不查吊销、不联网 */
    s32 r = verify((HANDLE)-1, action, data);
    for (const wchar *p = path; *p; p++) { char c[2] = { (char)*p, 0 }; put(c); }
    put(" -> "); hex(r); put("\r\n");
    data[7] = 2; verify((HANDLE)-1, action, data);
}
void start(void) {
    HANDLE m = LoadLibraryA("wintrust.dll");
    void *f = m ? GetProcAddress(m, "WinVerifyTrust") : 0;
    if (!f) { put("no WinVerifyTrust\r\n"); ExitProcess(1); }
    one(f, L"D:\\KuGou.exe"); one(f, L"D:\\bad.exe"); one(f, L"D:\\nosig.exe");
    ExitProcess(0);
}
#ifdef _M_ARM
void mainCRTStartup(void) { start(); }
#endif

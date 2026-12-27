/* 列出内核模块的地址（NtQuerySystemInformation 11），给 tools/prof.py 认内核里的热点用 */
#include "../../src/win/win.h"
static u32 buf[40000];
void mainCRTStartup(void) {
    s32 (*q)(u32, void *, u32, u32 *) = (void *)GetProcAddress(LoadLibraryExW(L"ntdll.dll", 0, 0), "NtQuerySystemInformation");
    HANDLE out = GetStdHandle((u32)-11);
    u32 n = 0, w;
    if (q(11, buf, sizeof buf, &n) < 0) ExitProcess(1);
    for (u32 k = 0; k < buf[0]; k++) {
        const u8 *m = (const u8 *)&buf[1] + k * 284;       /* RTL_PROCESS_MODULE_INFORMATION */
        char line[300];
        u32 at = 0, v[2] = { *(const u32 *)(m + 8), *(const u32 *)(m + 12) };
        for (u32 j = 0; j < 2; j++) { for (int i = 28; i >= 0; i -= 4) line[at++] = "0123456789abcdef"[v[j] >> i & 15]; line[at++] = ' '; }
        for (const char *s = (const char *)m + 28 + *(const u16 *)(m + 26); *s; s++) line[at++] = *s;
        line[at++] = '\r'; line[at++] = '\n';
        WriteFile(out, line, at, &w, 0);
    }
    ExitProcess(0);
}

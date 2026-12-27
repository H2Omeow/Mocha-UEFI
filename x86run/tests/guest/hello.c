#include "g.h"
void start(void) {
    char b[300];
    put("hello from x86\r\n");
    put(GetCommandLineA()); put("\r\n");
    GetModuleFileNameA(0, b, 300); put(b); put("\r\n");
    hex(GetModuleHandleA(0)); hex(GetVersion()); put("\r\n");
    u32 s = 0; u64 a, e, f; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&a);
    for (u32 k = 0; k < 1000000; k++) s = s * 31 + (k ^ s >> 3);
    QueryPerformanceCounter(&e);
    hex(s); dec((u32)(e - a) / ((u32)f / 1000)); put("ms\r\n");
    ExitProcess(7);
}

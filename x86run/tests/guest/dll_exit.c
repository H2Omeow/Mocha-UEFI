#include "g.h"
typedef struct { u32 w[6]; } CS;
IMP void STD InitializeCriticalSection(CS *); IMP void STD EnterCriticalSection(CS *); IMP void STD LeaveCriticalSection(CS *); IMP void STD DeleteCriticalSection(CS *);
IMP HANDLE STD GetProcessHeap(void); IMP void *STD HeapAlloc(HANDLE, u32, u32); IMP s32 STD HeapFree(HANDLE, u32, void *);
static CS a, own;
static volatile u32 alive;
__declspec(dllexport) void STD work(void) {
    EnterCriticalSection(&a); if (!alive) RaiseException(0xe0000001, 1, 0, 0);      /* 已经收尾了还有人在用 */
    void *p = HeapAlloc(GetProcessHeap(), 0, 100); HeapFree(GetProcessHeap(), 0, p);
    LeaveCriticalSection(&a);
}
s32 STD DllMain(HANDLE h, u32 why, void *r) {
    if (why == 1) { InitializeCriticalSection(&a); InitializeCriticalSection(&own); alive = 1; }
    if (why == 0) { alive = 0; Sleep(30); EnterCriticalSection(&own); LeaveCriticalSection(&own); put("detach\r\n"); }
    return 1;
}

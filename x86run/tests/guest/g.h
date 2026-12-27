/* x86 测试程序共用：不依赖 C 运行库 */
typedef unsigned int u32; typedef unsigned short u16, wchar; typedef unsigned char u8; typedef int s32; typedef unsigned long long u64; typedef long long s64;
typedef void *HANDLE;
#define STD __attribute__((stdcall))
#define IMP __declspec(dllimport)
IMP HANDLE STD GetStdHandle(u32); IMP s32 STD WriteFile(HANDLE, const void *, u32, u32 *, void *); IMP void STD ExitProcess(u32) __attribute__((noreturn));
IMP char *STD GetCommandLineA(void); IMP u32 STD GetModuleFileNameA(HANDLE, char *, u32); IMP HANDLE STD GetModuleHandleA(const char *); IMP u32 STD GetTickCount(void);
IMP u32 STD GetVersion(void); IMP u32 STD GetLastError(void); IMP void STD SetLastError(u32); IMP void *STD VirtualAlloc(void *, u32, u32, u32); IMP s32 STD VirtualFree(void *, u32, u32);
IMP s32 STD VirtualProtect(void *, u32, u32, u32 *); IMP HANDLE STD CreateThread(void *, u32, u32 (STD *)(void *), void *, u32, u32 *); IMP u32 STD WaitForSingleObject(HANDLE, u32);
IMP void STD RaiseException(u32, u32, u32, const u32 *); IMP HANDLE STD LoadLibraryA(const char *); IMP void *STD GetProcAddress(HANDLE, const char *); IMP void STD Sleep(u32);
IMP u32 STD TlsAlloc(void); IMP s32 STD TlsSetValue(u32, void *); IMP void *STD TlsGetValue(u32); IMP HANDLE STD CreateFileA(const char *, u32, u32, void *, u32, u32, HANDLE);
IMP s32 STD CloseHandle(HANDLE); IMP s32 STD QueryPerformanceCounter(u64 *); IMP s32 STD QueryPerformanceFrequency(u64 *); IMP void STD RtlUnwind(void *, void *, void *, void *);
void *memset(void *d, int c, unsigned n) { u8 *a = d; while (n--) { *a++ = (u8)c; __asm__ volatile(""); } return d; }
void *memcpy(void *d, const void *s, unsigned n) { u8 *a = d; const u8 *b = s; while (n--) { *a++ = *b++; __asm__ volatile(""); } return d; }
static u32 slen(const char *s) { u32 n = 0; while (s[n]) n++; return n; }
static void put(const char *s) { u32 k; WriteFile(GetStdHandle((u32)-11), s, slen(s), &k, 0); }
static void num(u32 v, u32 base) { char t[12], o[14]; u32 n = 0, k = 0; do t[n++] = "0123456789abcdef"[v % base]; while (v /= base); while (n) o[k++] = t[--n]; o[k++] = ' '; o[k] = 0; put(o); }
#define hex(v) num((u32)(v), 16)
#define dec(v) num((u32)(v), 10)
static u32 nbad;
static void check(const char *what, int ok) { put(ok ? "ok   " : "FAIL "); put(what); put("\r\n"); if (!ok) nbad++; }

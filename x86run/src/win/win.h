/* 用到的 Windows 类型和函数。没有 SDK，自己按公开布局声明；所有结构都是 32 位布局，x86 和 ARM32 相同。 */
#ifndef WIN_H
#define WIN_H
#include "base.h"

typedef u16 wchar;
typedef void *HANDLE;
typedef s32 BOOL;
#define IMPORT __declspec(dllimport)
#define CB __attribute__((used))
#define INVALID_HANDLE ((HANDLE)(uptr)-1)
#define STATIC_ASSERT_OFF(t, m, o) _Static_assert(__builtin_offsetof(t, m) == (o), #t "." #m)

enum { MEM_COMMIT = 0x1000, MEM_RESERVE = 0x2000, MEM_DECOMMIT = 0x4000, MEM_RELEASE = 0x8000, MEM_FREE = 0x10000, MEM_PRIVATE = 0x20000, MEM_MAPPED = 0x40000,
       MEM_TOP_DOWN = 0x100000, MEM_IMAGE = 0x1000000 };
enum { PAGE_NOACCESS = 1, PAGE_READONLY = 2, PAGE_READWRITE = 4, PAGE_WRITECOPY = 8, PAGE_EXECUTE = 0x10, PAGE_EXECUTE_READ = 0x20, PAGE_EXECUTE_READWRITE = 0x40,
       PAGE_EXECUTE_WRITECOPY = 0x80, PAGE_GUARD = 0x100 };
enum { DLL_PROCESS_DETACH, DLL_PROCESS_ATTACH, DLL_THREAD_ATTACH, DLL_THREAD_DETACH };
enum { ERROR_FILE_NOT_FOUND = 2, ERROR_PATH_NOT_FOUND = 3, ERROR_ACCESS_DENIED = 5, ERROR_NOT_ENOUGH_MEMORY = 8, ERROR_INVALID_PARAMETER = 87, ERROR_CALL_NOT_IMPLEMENTED = 120,
       ERROR_INSUFFICIENT_BUFFER = 122, ERROR_MOD_NOT_FOUND = 126, ERROR_PROC_NOT_FOUND = 127, ERROR_BAD_EXE_FORMAT = 193, ERROR_EXE_MACHINE_TYPE_MISMATCH = 216, ERROR_DLL_INIT_FAILED = 1114 };
#define STATUS_GUARD_PAGE 0x80000001u
#define STATUS_MISALIGNED 0x80000002u
#define STATUS_BREAKPOINT 0x80000003u
#define STATUS_SINGLE_STEP 0x80000004u
#define STATUS_ACCESS_VIOLATION 0xc0000005u
#define STATUS_IN_PAGE_ERROR 0xc0000006u
#define STATUS_ILLEGAL_INSTRUCTION 0xc000001du
#define STATUS_PRIVILEGED 0xc0000096u
#define STATUS_STACK_OVERFLOW 0xc00000fdu
#define CP_ACP 0

struct dos_header { u16 magic, x[29]; u32 lfanew; };
struct data_dir { u32 rva, size; };
struct nt_headers {
    u32 sig;
    u16 machine, sections; u32 stamp, symtab, nsyms; u16 opt_size, flags;
    u16 magic; u8 lmaj, lmin; u32 code, idata, udata, entry, base_code, base_data, image_base, sect_align, file_align;
    u16 os_maj, os_min, img_maj, img_min, sub_maj, sub_min; u32 win32ver, image_size, headers_size, checksum; u16 subsystem, dll_flags;
    u32 stack_reserve, stack_commit, heap_reserve, heap_commit, loader_flags, ndirs;
    struct data_dir dir[16];
};
STATIC_ASSERT_OFF(struct nt_headers, image_base, 0x34);
STATIC_ASSERT_OFF(struct nt_headers, dir, 0x78);
struct section { u8 name[8]; u32 vsize, rva, raw_size, raw, relocs, lines; u16 nrel, nlin; u32 flags; };
enum { DIR_EXPORT, DIR_IMPORT, DIR_RESOURCE, DIR_EXCEPTION, DIR_SECURITY, DIR_RELOC, DIR_DEBUG, DIR_ARCH, DIR_GP, DIR_TLS, DIR_CONFIG, DIR_BOUND, DIR_IAT, DIR_DELAY, DIR_COM };
struct export_dir { u32 flags, stamp, ver, name, base, nfuncs, nnames, funcs, names, ords; };
struct import_desc { u32 thunks, stamp, forward, name, iat; };
struct tls_dir { u32 start, end, index, callbacks, zero, flags; };

struct exception_record { u32 code, flags; struct exception_record *next; void *addr; u32 nparams, params[15]; };
struct arm_context {
    u32 flags, r[13], sp, lr, pc, cpsr, fpscr, pad;
    u64 d[32];
    u32 bvr[8], bcr[8], wvr[1], wcr[1], pad2[2];
} ALIGNED(8);
STATIC_ASSERT_OFF(struct arm_context, pc, 0x40);
STATIC_ASSERT_OFF(struct arm_context, d, 0x50);
struct exception_pointers { struct exception_record *rec; struct arm_context *ctx; };
struct x86_context {
    u32 flags, dr0, dr1, dr2, dr3, dr6, dr7;
    u32 fcw, fsw, ftw, fip, fcs, fdp, fds; u8 fregs[80]; u32 cr0npx;
    u32 gs, fs, es, ds, edi, esi, ebx, edx, ecx, eax, ebp, eip, cs, eflags, esp, ss;
    u8 ext[512];
};
STATIC_ASSERT_OFF(struct x86_context, eip, 0xb8);
_Static_assert(sizeof(struct x86_context) == 0x2cc, "x86 CONTEXT");

struct unicode_string { u16 len, max; wchar *s; };
struct list { struct list *next, *prev; };
struct ldr_entry {                                         /* LDR_DATA_TABLE_ENTRY 开头公开的部分 */
    struct list load, mem, init; u8 *base; void *entry; u32 size; struct unicode_string full, name; u32 flags; u16 load_count, tls; struct list hash; u32 stamp;
};
STATIC_ASSERT_OFF(struct ldr_entry, base, 0x18);
STATIC_ASSERT_OFF(struct ldr_entry, name, 0x2c);
struct peb_ldr { u32 size; u8 init; void *ss; struct list load, mem, initl; };
struct proc_params { u32 max, len, flags, dflags; HANDLE console; u32 cflags; HANDLE in, out, err; struct unicode_string cwd; HANDLE cwdh; struct unicode_string dllpath, image, cmdline; wchar *env; };
STATIC_ASSERT_OFF(struct proc_params, image, 0x38);
struct peb { u8 inh, read_opts, debugged, bits; HANDLE mutant; u8 *image_base; struct peb_ldr *ldr; struct proc_params *params; void *sub, *heap; };
struct teb { void *seh, *stack_base, *stack_limit, *sub, *fiber, *arb; struct teb *self; void *env; u32 pid, tid; void *rpc; void **tls; struct peb *peb; u32 last_error; };
STATIC_ASSERT_OFF(struct teb, last_error, 0x34);
enum { TEB_LAST_ERROR = 0x34, TEB_DEALLOC_STACK = 0xe0c, TEB_TLS_SLOTS = 0xe10 };
#if defined(__arm__) || defined(_M_ARM)
INLINE struct teb *cur_teb(void) { struct teb *t; __asm__("mrc p15, 0, %0, c13, c0, 2" : "=r"(t)); return t; }
#endif

struct memory_info { void *base, *alloc_base; u32 alloc_protect, size, state, protect, type; };
struct startup_info { u32 cb; wchar *r, *desktop, *title; u32 x, y, w, h, cw, ch, fill, flags; u16 show, cb2; void *r2; HANDLE in, out, err; };
struct process_info { HANDLE process, thread; u32 pid, tid; };
struct critsec { void *debug; s32 lock, rec; HANDLE owner, sem; u32 spin; };
struct find_data { u32 attr; u32 t[6]; u32 size_hi, size_lo, r0, r1; wchar name[260]; wchar alt[14]; };
struct system_info { u16 arch, res; u32 page; void *min, *max; u32 mask, count, type, gran; u16 level, rev; };
struct actctx { u32 cb, flags; const wchar *source; u16 arch, lang; const wchar *dir, *res, *app; HANDLE module; };
struct file_time { u32 lo, hi; };

typedef u32 (*thread_fn)(void *);
typedef s32 (*veh_fn)(struct exception_pointers *);

IMPORT void ExitProcess(u32) __attribute__((noreturn));
IMPORT void ExitThread(u32) __attribute__((noreturn));
IMPORT BOOL TerminateProcess(HANDLE, u32);
IMPORT u32 GetLastError(void);
IMPORT void SetLastError(u32);
IMPORT HANDLE GetStdHandle(u32);
IMPORT BOOL WriteFile(HANDLE, const void *, u32, u32 *, void *);
IMPORT BOOL ReadFile(HANDLE, void *, u32, u32 *, void *);
IMPORT HANDLE CreateFileW(const wchar *, u32, u32, void *, u32, u32, HANDLE);
IMPORT BOOL CloseHandle(HANDLE);
IMPORT u32 GetFileSize(HANDLE, u32 *);
IMPORT u32 SetFilePointer(HANDLE, s32, s32 *, u32);
IMPORT u32 GetFileAttributesW(const wchar *);
IMPORT BOOL DeleteFileW(const wchar *);
IMPORT u32 GetTempPathW(u32, wchar *);
IMPORT u32 GetTempFileNameW(const wchar *, const wchar *, u32, wchar *);
IMPORT u32 GetFullPathNameW(const wchar *, u32, wchar *, wchar **);
IMPORT u32 GetSystemDirectoryW(wchar *, u32);
IMPORT u32 GetCurrentDirectoryW(u32, wchar *);
IMPORT u32 SearchPathW(const wchar *, const wchar *, const wchar *, u32, wchar *, wchar **);
IMPORT u32 GetEnvironmentVariableW(const wchar *, wchar *, u32);
IMPORT BOOL SetEnvironmentVariableW(const wchar *, const wchar *);
IMPORT wchar *GetCommandLineW(void);
IMPORT HANDLE GetModuleHandleW(const wchar *);
IMPORT u32 GetModuleFileNameW(HANDLE, wchar *, u32);
IMPORT HANDLE LoadLibraryExW(const wchar *, HANDLE, u32);
IMPORT BOOL FreeLibrary(HANDLE);
IMPORT void *GetProcAddress(HANDLE, const char *);
IMPORT void *VirtualAlloc(void *, u32, u32, u32);
IMPORT void *VirtualAllocEx(HANDLE, void *, u32, u32, u32);
IMPORT BOOL VirtualFree(void *, u32, u32);
IMPORT BOOL VirtualProtect(void *, u32, u32, u32 *);
IMPORT u32 VirtualQuery(const void *, struct memory_info *, u32);
IMPORT u32 VirtualQueryEx(HANDLE, const void *, struct memory_info *, u32);
IMPORT BOOL ReadProcessMemory(HANDLE, const void *, void *, u32, u32 *);
IMPORT BOOL WriteProcessMemory(HANDLE, void *, const void *, u32, u32 *);
IMPORT BOOL FlushInstructionCache(HANDLE, const void *, u32);
IMPORT BOOL CreateProcessW(const wchar *, wchar *, void *, void *, BOOL, u32, void *, const wchar *, struct startup_info *, struct process_info *);
IMPORT void GetStartupInfoW(struct startup_info *);
IMPORT BOOL GetExitCodeProcess(HANDLE, u32 *);
IMPORT u32 ResumeThread(HANDLE);
IMPORT u32 WaitForSingleObject(HANDLE, u32);
IMPORT HANDLE CreateThread(void *, u32, thread_fn, void *, u32, u32 *);
IMPORT u32 SetThreadAffinityMask(HANDLE, u32);
IMPORT BOOL SetThreadPriority(HANDLE, s32);
IMPORT s32 GetThreadPriority(HANDLE);
IMPORT BOOL SwitchToThread(void);
IMPORT BOOL SetProcessAffinityMask(HANDLE, u32);
IMPORT BOOL GetProcessAffinityMask(HANDLE, u32 *, u32 *);
IMPORT u32 GetCurrentProcessorNumber(void);
IMPORT u32 GetCurrentThreadId(void);
IMPORT u32 TlsAlloc(void);
IMPORT void *TlsGetValue(u32);
IMPORT BOOL TlsSetValue(u32, void *);
IMPORT u32 FlsAlloc(void (*)(void *));
IMPORT BOOL FlsSetValue(u32, void *);
IMPORT void *AddVectoredExceptionHandler(u32, veh_fn);
IMPORT void InitializeCriticalSection(struct critsec *);
IMPORT void EnterCriticalSection(struct critsec *);
IMPORT void LeaveCriticalSection(struct critsec *);
IMPORT void DeleteCriticalSection(struct critsec *);
IMPORT void AcquireSRWLockExclusive(void **);
IMPORT void ReleaseSRWLockExclusive(void **);
IMPORT u8 TryAcquireSRWLockExclusive(void **);
IMPORT BOOL TryEnterCriticalSection(struct critsec *);
IMPORT BOOL HeapLock(HANDLE);
IMPORT BOOL TerminateThread(HANDLE, u32);
IMPORT BOOL HeapUnlock(HANDLE);
IMPORT s32 NtGetContextThread(HANDLE, void *);
IMPORT u8 RtlDllShutdownInProgress(void);
IMPORT void Sleep(u32);
IMPORT u32 GetTickCount(void);
IMPORT BOOL QueryPerformanceCounter(u64 *);
IMPORT BOOL QueryPerformanceFrequency(u64 *);
IMPORT int MultiByteToWideChar(u32, u32, const char *, int, wchar *, int);
IMPORT int WideCharToMultiByte(u32, u32, const wchar *, int, char *, int, const char *, BOOL *);
IMPORT void GetSystemInfo(struct system_info *);
IMPORT HANDLE CreateActCtxW(const struct actctx *);
IMPORT BOOL ActivateActCtx(HANDLE, u32 *);
IMPORT HANDLE FindResourceW(HANDLE, const wchar *, const wchar *);
IMPORT HANDLE GetConsoleWindow(void);
IMPORT BOOL WriteConsoleW(HANDLE, const void *, u32, u32 *, void *);
IMPORT BOOL GetConsoleMode(HANDLE, u32 *);

IMPORT HANDLE GetProcessHeap(void);
IMPORT HANDLE HeapCreate(u32, u32, u32);
IMPORT void *MapViewOfFileEx(HANDLE, u32, u32, u32, u32, void *);
IMPORT HANDLE CreateFileMappingW(HANDLE, void *, u32, u32, u32, const wchar *);
IMPORT BOOL UnmapViewOfFile(const void *);
IMPORT HANDLE CreateMutexW(void *, BOOL, const wchar *);
IMPORT BOOL ReleaseMutex(HANDLE);
IMPORT BOOL GetThreadTimes(HANDLE, void *, void *, void *, void *);
IMPORT BOOL GetFileTime(HANDLE, void *, void *, void *);
IMPORT void *LoadResource(HANDLE, HANDLE);
IMPORT void *LockResource(void *);
IMPORT u32 SizeofResource(HANDLE, HANDLE);
IMPORT HANDLE OpenThread(u32, BOOL, u32);
IMPORT BOOL GetModuleHandleExW(u32, const wchar *, HANDLE *);
IMPORT u32 GetCurrentProcessId(void);
IMPORT BOOL VirtualFreeEx(HANDLE, void *, u32, u32);
IMPORT BOOL VirtualProtectEx(HANDLE, void *, u32, u32, u32 *);
IMPORT u32 GetShortPathNameW(const wchar *, wchar *, u32);
IMPORT void *HeapAlloc(HANDLE, u32, u32);
IMPORT BOOL HeapFree(HANDLE, u32, void *);
IMPORT u32 GetProcessId(HANDLE);
IMPORT u32 GetThreadId(HANDLE);
IMPORT u32 SuspendThread(HANDLE);
IMPORT u32 SetErrorMode(u32);
IMPORT BOOL SetConsoleCtrlHandler(void *, BOOL);
IMPORT BOOL IsProcessorFeaturePresent(u32);
IMPORT u32 GetVersion(void);
IMPORT u32 GetEnvironmentVariableA(const char *, char *, u32);
IMPORT BOOL SetEvent(HANDLE);
IMPORT HANDLE CreateEventW(void *, BOOL, BOOL, const wchar *);
IMPORT void *SetUnhandledExceptionFilter(void *);
IMPORT HANDLE FindFirstFileW(const wchar *, struct find_data *);
IMPORT BOOL FindClose(HANDLE);

IMPORT s32 NtQueryInformationProcess(HANDLE, u32, void *, u32, u32 *);
IMPORT s32 NtTerminateProcess(HANDLE, u32);
IMPORT s32 NtContinue(struct arm_context *, BOOL);
IMPORT void RtlUnwind(void *, void *, struct exception_record *, void *);
IMPORT void RtlCaptureContext(struct arm_context *);
IMPORT s32 NtFlushInstructionCache(HANDLE, const void *, u32);
#define CURRENT_PROCESS INVALID_HANDLE
#define CURRENT_THREAD ((HANDLE)(uptr)-2)
#endif

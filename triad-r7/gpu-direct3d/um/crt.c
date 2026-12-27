/* What Microsoft's start-up library would do for a DLL. Everything else of the C library is ucrtbase.dll, a part of Windows. */
#include <windows.h>
#include <stdlib.h>
#include <string.h>

typedef void (__cdecl *start)(void);
typedef int (__cdecl *start_int)(void);

#pragma section(".CRT$XIA", long, read)
#pragma section(".CRT$XIZ", long, read)
#pragma section(".CRT$XCA", long, read)
#pragma section(".CRT$XCZ", long, read)
__declspec(allocate(".CRT$XIA")) const start_int xi_a = 0;
__declspec(allocate(".CRT$XIZ")) const start_int xi_z = 0;
__declspec(allocate(".CRT$XCA")) const start xc_a = 0;
__declspec(allocate(".CRT$XCZ")) const start xc_z = 0;

/* thread-local variables */
#pragma section(".tls", long, read, write)
#pragma section(".tls$ZZZ", long, read, write)
#pragma section(".rdata$T", long, read)
__declspec(allocate(".tls")) char _tls_start = 0;
__declspec(allocate(".tls$ZZZ")) char _tls_end = 0;
ULONG _tls_index;
__declspec(allocate(".rdata$T")) const IMAGE_TLS_DIRECTORY _tls_used = {
   (ULONG_PTR)&_tls_start, (ULONG_PTR)&_tls_end, (ULONG_PTR)&_tls_index, 0, 0, { 0 }
};


static start leave[64];
static LONG leaving;

int __cdecl atexit(start f)
{
   LONG n = InterlockedIncrement(&leaving) - 1;

   if (n >= (LONG)ARRAYSIZE(leave))
      return -1;
   leave[n] = f;
   return 0;
}

BOOL WINAPI mocha_dll_main(HINSTANCE self, DWORD why, void *process_ends)
{
   if (why == DLL_PROCESS_ATTACH) {
      const start_int *i;
      const start *c;

      for (i = &xi_a; i < &xi_z; ++i)
         if (*i && (*i)())
            return FALSE;
      for (c = &xc_a; c < &xc_z; ++c)
         if (*c)
            (*c)();
   } else if (why == DLL_PROCESS_DETACH && !process_ends) {
      LONG n = min(leaving, (LONG)ARRAYSIZE(leave));

      while (n-- > 0)
         if (leave[n])
            leave[n]();
   }
   return TRUE;
}

/* the names without an underscore */
char *__cdecl strdup(const char *s) { return _strdup(s); }
int __cdecl stricmp(const char *a, const char *b) { return _stricmp(a, b); }

/* The division and conversion routines come from Microsoft's kit. They were compiled to check a mark on the stack. */
uintptr_t __security_cookie = 0xbb40e64e;
void __cdecl __security_check_cookie(uintptr_t cookie)
{
   if (cookie != __security_cookie)
      abort();
}

/* Windows puts another number into the mark at every start. */
const IMAGE_LOAD_CONFIG_DIRECTORY32 _load_config_used = {
   .Size = 0x48,
   .SecurityCookie = (ULONG_PTR)&__security_cookie,
};

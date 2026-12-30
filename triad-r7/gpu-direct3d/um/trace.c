#include <windows.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include "mocha_trace.h"

bool trace_on;
static HANDLE file = INVALID_HANDLE_VALUE;
static LONG lines;

#define MOST 20000                     /* lines of one run; a card is not for endless files */
#define FULL (4 << 20)                 /* bytes: then the desktop program's begins anew */

/* The desktop program has no temporary folder of its own, and it is started again if it fails: then the next one must not
 * overwrite what the last one had to say. It also lets go of the driver and takes it again, and then it is the same program with
 * the same number: in the black starts of 2026-12-28 each time emptied the log of the time before, which would have told why. So
 * its log only grows, up to a size, and each time begins with a line of its own. */
void trace_open(const wchar_t *program)
{
   wchar_t folder[MAX_PATH], path[2 * MAX_PATH], number[16] = L"";
   const bool grows = !_wcsicmp(program, L"dwm.exe");
   FILETIME now;
   DWORD n;
   int i;

   if (grows)
      _snwprintf(number, ARRAYSIZE(number) - 1, L"-%lu", GetCurrentProcessId());
   for (i = 0; i < 2 && !trace_on; ++i) {
      n = i ? GetWindowsDirectoryW(folder, MAX_PATH) : GetTempPathW(MAX_PATH, folder);
      if (!n || n >= MAX_PATH)
         continue;
      _snwprintf(path, ARRAYSIZE(path) - 1, L"%ls%ls\\mochaum-%ls%ls.log", folder, i ? L"\\Temp" : L"", program, number);
      path[ARRAYSIZE(path) - 1] = 0;
      file = CreateFileW(path, FILE_APPEND_DATA | FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, grows ? OPEN_ALWAYS : CREATE_ALWAYS,
                         0, NULL);
      if (grows && file != INVALID_HANDLE_VALUE && GetFileSize(file, NULL) > FULL) {
         CloseHandle(file);
         file = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, CREATE_ALWAYS, 0, NULL);
      }
      trace_on = file != INVALID_HANDLE_VALUE;
   }
   if (trace_on && grows) {
      GetSystemTimeAsFileTime(&now);
      trace_line("===== the driver is loaded, seconds since 1601: %llu",
                 (((unsigned long long)now.dwHighDateTime << 32) | now.dwLowDateTime) / 10000000);
   }
}

static void line(const char *format, va_list ap)
{
   char text[512];
   DWORD done;
   int n, m;

   if (InterlockedIncrement(&lines) > MOST)
      return;
   n = sprintf(text, "%10lu %5lu ", GetTickCount(), GetCurrentThreadId());
   m = vsnprintf(text + n, sizeof(text) - n - 2, format, ap);
   n = m < 0 || m > (int)sizeof(text) - n - 3 ? (int)sizeof(text) - 3 : n + m;
   while (n && (text[n - 1] == '\n' || text[n - 1] == '\r'))
      --n;
   text[n++] = '\r';
   text[n++] = '\n';
   WriteFile(file, text, n, &done, NULL);
}

void trace_line(const char *format, ...)
{
   va_list ap;

   va_start(ap, format);
   line(format, ap);
   va_end(ap);
}

/* in place of Mesa's Debug.cpp */
void DebugPrintf(const char *format, ...)
{
   va_list ap;

   if (!trace_on)
      return;
   va_start(ap, format);
   line(format, ap);
   va_end(ap);
}

void CheckHResult(HRESULT hr, const char *function, unsigned at)
{
   if (FAILED(hr))
      DebugPrintf("%s: %u: %08lx", function, at, hr);
}

void AssertFail(const char *expr, const char *source, unsigned at, const char *function)
{
   DebugPrintf("%s:%u: %s: %s", source, at, function, expr);
}

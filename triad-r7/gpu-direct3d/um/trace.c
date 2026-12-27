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

void trace_open(const wchar_t *program)
{
   wchar_t path[MAX_PATH + 64];
   DWORD n = GetTempPathW(MAX_PATH, path);

   if (trace_on || !n || n > MAX_PATH)
      return;
   _snwprintf(path + n, ARRAYSIZE(path) - n - 1, L"mochaum-%ls.log", program);
   path[ARRAYSIZE(path) - 1] = 0;
   file = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, CREATE_ALWAYS, 0, NULL);
   trace_on = file != INVALID_HANDLE_VALUE;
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

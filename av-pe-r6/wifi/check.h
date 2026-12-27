#ifndef MOCHA_FIELD_CHECK_H
#define MOCHA_FIELD_CHECK_H
#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0602
#define WINVER 0x0602
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>

/* OK means this stage completed, not that the product passed. */
enum { OK = 0, FAIL = 1, UNTESTABLE = 2 };
typedef struct { int code; const char *reason; } Result;
#define RESULT(c,s) ((Result){(c),(s)})
#define NEXT RESULT(OK, "stage complete")
void line(const char *s);
void detail(const char *stage, DWORD code);
Result board(GUID *id);
Result transfer(const GUID *id);
Result radio(const GUID *id, HMODULE api);
Result state_of(const wchar_t *service, DWORD *state);
BOOL peer_pair(ULONG source, ULONG dest, ULONG prefix);
BOOL echo_evidence(DWORD count, ULONG status, ULONG actual, ULONG wanted, const void *reply,
                   size_t reply_size, const void *data, size_t length, const BYTE nonce[32]);
#endif

#ifndef MOCHA_FIELD_JOIN_H
#define MOCHA_FIELD_JOIN_H
#define WIN32_LEAN_AND_MEAN
#define UNICODE
#define _UNICODE
#define WINVER 0x0602
#define _WIN32_WINNT 0x0602
#include <windows.h>
#include <wlanapi.h>
#include "protocol.h"

typedef struct { HANDLE wlan; GUID id; } JoinSession;
/* detail is numeric only; messages must never contain any SSID, profile XML or key. */
enum join_state { J_STOP, J_PENDING, J_LINK };
typedef struct { enum join_state state; const wchar_t *message; DWORD detail; } Result;
static inline Result stop(const wchar_t *s, DWORD code) { return (Result){J_STOP, s, code}; }
Result join_clicked(JoinSession *s, const Ticket *t);
Result observe_link(const JoinSession *s, const Ticket *t);
void close_session(JoinSession *s);
#endif

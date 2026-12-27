#pragma once
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <stddef.h>

enum check_status { CHECK_OK, CHECK_NO_DEVICE = 2, CHECK_UNAVAILABLE, CHECK_FAILED,
                    CHECK_NO_TARGET, CHECK_USAGE = 64 };
void line(const char *format, ...);
void wide_field(const char *key, const WCHAR *value);
int native_error(const char *operation, DWORD error);
enum check_channel { CHECK_BOTH, CHECK_LEFT, CHECK_RIGHT };
int audio_list(void);
int render(DWORD index, enum check_channel channel);
int wifi(int argc, WCHAR **argv);
BOOL index_arg(const WCHAR *s, DWORD *index);

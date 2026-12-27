/* Microsoft's way to find the arguments behind the last named one is to go on from its address. Clang keeps no such promise
 * and has its own. */
#pragma once
#include <vadefs.h>
#undef __crt_va_start
#undef __crt_va_start_a
#undef __crt_va_arg
#undef __crt_va_end
#undef _crt_va_start
#undef _crt_va_arg
#undef _crt_va_end
#define __crt_va_start(ap, x) __builtin_va_start(ap, x)
#define __crt_va_arg(ap, t) __builtin_va_arg(ap, t)
#define __crt_va_end(ap) __builtin_va_end(ap)
#define _crt_va_start(ap, x) __builtin_va_start(ap, x)
#define _crt_va_arg(ap, t) __builtin_va_arg(ap, t)
#define _crt_va_end(ap) __builtin_va_end(ap)

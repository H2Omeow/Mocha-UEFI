/* What the compiler's shader classes need of the C++ library. There are no exceptions: without memory the program ends. */
#include <stdlib.h>
#include <new>

void *__cdecl operator new(size_t n)
{
   void *p = malloc(n ? n : 1);

   if (!p)
      abort();
   return p;
}

void *__cdecl operator new[](size_t n) { return operator new(n); }
void __cdecl operator delete(void *p) noexcept { free(p); }
void __cdecl operator delete[](void *p) noexcept { free(p); }
void __cdecl operator delete(void *p, size_t) noexcept { free(p); }
void __cdecl operator delete[](void *p, size_t) noexcept { free(p); }

namespace std {
[[noreturn]] void __cdecl _Xlength_error(const char *) { abort(); }
[[noreturn]] void __cdecl _Xout_of_range(const char *) { abort(); }
}

/* 测试程序用的最小 Linux 环境：不用 C 库，直接系统调用。i386 和 ARM 各一份。 */
#ifndef LINUX32_H
#define LINUX32_H
#include "base.h"

#if defined(__i386__)
enum { NR_exit = 1, NR_read = 3, NR_write = 4, NR_open = 5, NR_close = 6, NR_sigaltstack = 186, NR_rt_sigaction = 174, NR_mmap2 = 192, NR_mprotect = 125, NR_munmap = 91, NR_clock_gettime = 265, NR_exit_group = 252 };
INLINE s32 sys6(s32 n, u32 a, u32 b, u32 c, u32 d, u32 e, u32 f) {
    s32 r;
    __asm__ volatile("push %%ebp; mov %[f], %%ebp; int $0x80; pop %%ebp" : "=a"(r) : "a"(n), "b"(a), "c"(b), "d"(c), "S"(d), "D"(e), [f] "m"(f) : "memory");
    return r;
}
#else
enum { NR_exit = 1, NR_read = 3, NR_write = 4, NR_open = 5, NR_close = 6, NR_sigaltstack = 186, NR_rt_sigaction = 174, NR_mmap2 = 192, NR_mprotect = 125, NR_munmap = 91, NR_clock_gettime = 263, NR_exit_group = 248 };
INLINE s32 sys6(s32 n, u32 a, u32 b, u32 c, u32 d, u32 e, u32 f) {
    register u32 r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c, r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f, r6 __asm__("r6") = (u32)n;
    __asm__ volatile("push {r7}; mov r7, r6; svc 0; pop {r7}" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r6) : "memory");
    return (s32)r0;
}
#endif
#define sys_write(fd, p, n) sys6(NR_write, (u32)(fd), (u32)(uptr)(p), (u32)(n), 0, 0, 0)
#define sys_read(fd, p, n) sys6(NR_read, (u32)(fd), (u32)(uptr)(p), (u32)(n), 0, 0, 0)
#define sys_open(path, fl, mode) sys6(NR_open, (u32)(uptr)(path), (u32)(fl), (u32)(mode), 0, 0, 0)
#define sys_exit(c) sys6(NR_exit_group, (u32)(c), 0, 0, 0, 0, 0)
#define sys_mmap(a, n, prot, fl) sys6(NR_mmap2, (u32)(a), (u32)(n), (u32)(prot), (u32)(fl), (u32)-1, 0)
#define sys_mprotect(a, n, prot) sys6(NR_mprotect, (u32)(a), (u32)(n), (u32)(prot), 0, 0, 0)
enum { PROT_R = 1, PROT_W = 2, PROT_X = 4, MAP_PRIVATE_ = 2, MAP_FIXED_ = 0x10, MAP_ANON_ = 0x20 };

void print(const char *fmt, ...);
u32 now_us(void);
void clear_cache(void *a, void *b);
#endif

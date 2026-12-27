/* 宿主浮点环境：SSE 的四则运算直接用宿主的标量浮点指令做，舍入方式和冲零方式要跟 MXCSR 一致。 */
#ifndef HOSTFP_H
#define HOSTFP_H
#include "base.h"

#if defined(__arm__) || defined(_M_ARM)
INLINE u32 get_fpscr(void) { u32 v; __asm__ volatile("vmrs %0, fpscr" : "=r"(v)); return v; }
INLINE void set_fpscr(u32 v) { __asm__ volatile("vmsr fpscr, %0" ::"r"(v)); }
/* x86：0 最近 1 向下 2 向上 3 截断；ARM：0 最近 1 向上 2 向下 3 截断 */
INLINE void host_set_fpmode(u32 mxcsr) {
    u32 rc = mxcsr >> 13 & 3, arm = rc == 1 ? 2 : rc == 2 ? 1 : rc;
    set_fpscr(arm << 22 | (mxcsr & 0x8000 ? 1u << 24 : 0));
}
INLINE void host_default_fpmode(void) { set_fpscr(0); }
INLINE u32 host_get_fpflags(void) {                       /* IOC DZC OFC UFC IXC IDC -> IE ZE OE UE PE DE */
    u32 v = get_fpscr();
    return (v & 1) | (v >> 1 & 1) << 2 | (v >> 2 & 1) << 3 | (v >> 3 & 1) << 4 | (v >> 4 & 1) << 5 | (v >> 7 & 1) << 1;
}
INLINE void host_clear_fpflags(void) { set_fpscr(get_fpscr() & ~0x9fu); }
#elif defined(__i386__)
INLINE void host_set_fpmode(u32 mxcsr) { u32 v = (mxcsr & 0xffc0) | 0x1f80; __asm__ volatile("ldmxcsr %0" ::"m"(v)); }
INLINE void host_default_fpmode(void) { host_set_fpmode(0x1f80); }
INLINE u32 host_get_fpflags(void) { u32 v; __asm__ volatile("stmxcsr %0" : "=m"(v)); return v & 0x3f; }
INLINE void host_clear_fpflags(void) { u32 v; __asm__ volatile("stmxcsr %0" : "=m"(v)); v &= ~0x3fu; __asm__ volatile("ldmxcsr %0" ::"m"(v)); }
#else
#error 不支持的宿主
#endif
#endif

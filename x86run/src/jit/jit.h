/* 把一个 x86 基本块翻译成 Thumb-2 代码。和平台无关，Linux 上的对照测试也用同一份。 */
#ifndef JIT_H
#define JIT_H
#include "cpu.h"

struct jslot { u32 host, stub, guest; struct jslot *next; };            /* 直接跳转槽，放在代码末尾；host 是现在的去处 */
struct jcache { u32 pc, host; };
enum { NJCACHE = 4096 };
#define JHASH(pc) (((pc) ^ (pc) >> 10) & (NJCACHE - 1))

struct jcode {
    u32 entry;                                             /* 带 Thumb 位 */
    u32 size;
    struct jslot *slot[2];
    u32 slow;                                              /* 有几条交给解释器 */
    u16 *map;                                              /* map[k] = 第 k 条指令的代码偏移；map[n+1+k] = 它访问内存时哪些 XMM 只在 q 寄存器里 */
};
/* buf：可写可执行；map：2n+2 个 u16。返回用掉的字节数，0 = 放不下 */
u32 jit_compile(const struct insn *i, u32 n, u32 next, u8 *buf, u32 room, u16 *map, struct jcode *out);
/* 执行翻译好的代码，直到需要回到 C；返回事件（EV_NONE = 接着找 c->eip） */
u32 jit_enter(struct cpu *c, u32 entry);
extern void jit_miss(void);
extern void jit_host(void);                                /* src/win/entry.S：r0 = 服务号，直接调系统函数 */
extern u32 g_jit_host;                                     /* 它的地址；0 = 退出翻译代码再调 */
extern u32 g_jit_div;                                      /* 有硬件除法 */
extern u32 g_jit_fpexc;                                    /* 有程序打开了 SIMD 浮点异常；改成 1 之后要丢掉已有的翻译 */
/* 翻译代码在第 k 条的内存访问上出错：把只留在 ARM 条件码里的标志换算回 c */
void jit_flags_back(struct cpu *c, const struct insn *i, u32 n, u32 k, u32 cpsr);
/* 平台提供：安全地取 pc 起的 16 字节用来预看，读不到返回 0 */
int jit_peek(u32 pc, u8 buf[16]);
int jit_may_peek(u32 pc);                                  /* 那里的代码以后会不会背着正在翻译的这一块改掉；会就不能预看 */
void jit_forget(void);                                     /* 有代码被改掉了：预看的结果作废 */
#endif

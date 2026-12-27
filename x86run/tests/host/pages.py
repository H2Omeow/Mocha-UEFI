#!/usr/bin/env python3
"""检查“程序改了自己的代码，旧翻译必须作废”：把 run.c 里登记块、写保护、作废的那一段和 over.c 里改内存属性的几个函数原样取出来，
配上假的页保护，在电脑上随机地翻译、改写、换保护、释放再分配，每一步都核对：还有效的块必须和内存里的字节一样。
页是专门挑的：好几页相隔 128 MB 的整数倍，在链表里会撞在一起。
用法：python3 -B tests/host/pages.py [源码目录]      给旧版的目录可以看它错在哪里"""
import pathlib, subprocess, sys
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import build as B
SRC = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / 'src'
run, over, hdr = (SRC / 'win/run.c').read_text(), (SRC / 'win/over.c').read_text(), (SRC / 'win/x86run.h').read_text()
cut = lambda s, a, b: s[s.index(a):s.index(b, s.index(a))]
blk = cut(hdr, 'struct block {', '\n};') + '\n};\n' + cut(hdr, 'enum { PG_X = 1', '\n') + '\n'
pre = cut(run, 'enum { NHASH = ', 'static void *code_lock') 
pages = cut(run, 'u32 page_is_native(u32 addr) {', 'const struct block *call_block(u32 ret)')
mem = cut(over, 'static u32 strip(u32 p)', 'O(VirtualAlloc) {') + cut(over, 'static u32 v_free(', 'O(VirtualFree) {') + cut(over, 'static u32 widen_prot(', 'O(VirtualProtect) {')
mock = r'''
#include "linux32.h"
#include "cpu.h"
#define ARRAY_SIZE(a) (sizeof(a) / sizeof *(a))
#define LOG(...) ((void)0)
typedef u32 BOOL; typedef void *HANDLE;
enum { PAGE_NOACCESS = 1, PAGE_READONLY = 2, PAGE_READWRITE = 4, PAGE_WRITECOPY = 8, PAGE_EXECUTE_READ = 0x20, PAGE_EXECUTE_READWRITE = 0x40, PAGE_EXECUTE_WRITECOPY = 0x80, PAGE_GUARD = 0x100,
       MEM_COMMIT = 0x1000, MEM_RESERVE = 0x2000, ERROR_INVALID_PARAMETER = 87 };
struct memory_info { void *base, *alloc_base; u32 alloc_protect, size, state, protect, type; };
struct jslot; struct thread { u32 decoding; };
'''
mock2 = r'''
static u8 g_page[1 << 20], g_page_hits[1 << 20];
static u8 prot[1 << 20];                                   /* 假的页保护，0 = 没有提交 */
static void *code_lock; static struct thread T;
static u32 now_locked, alloc_at;
static void AcquireSRWLockExclusive(void **l) { if (*l) { print("锁重入\n"); sys_exit(9); } *l = (void *)1; }
static void ReleaseSRWLockExclusive(void **l) { if (!*l) { print("没锁就放\n"); sys_exit(9); } *l = 0; }
static void SetLastError(u32 e) {} static u32 GetProcessId(HANDLE h) { return 1; } static u32 GetCurrentProcessId(void) { return 1; }
static u32 other;                                          /* 不为 0：别的线程趁机翻译这个地址 */
static struct block *translate(struct thread *t, u32 pc);
static void meddle(void) { u32 pc = other; other = 0; if (pc && !code_lock && prot[pc >> 12] > 1) translate(&T, pc); }
static BOOL VirtualProtect(void *a, u32 n, u32 p, u32 *old) {
    meddle(); u32 f = (u32)a >> 12, e = ((u32)a + n - 1) >> 12;
    for (u32 k = f; k <= e; k++) if (!prot[k]) return 0;
    *old = prot[f]; for (u32 k = f; k <= e; k++) prot[k] = (u8)p; return 1;
}
static u32 VirtualQuery(const void *a, struct memory_info *m, u32 n) {
    u32 f = (u32)a >> 12; m->base = (void *)(f << 12); m->alloc_base = (void *)((u32)a & ~0x3fffu); m->size = 4096; m->protect = prot[f]; m->state = prot[f] ? MEM_COMMIT : 0x10000; return n;
}
static void *VirtualAlloc(void *a, u32 n, u32 type, u32 p) { meddle(); u32 r = a ? (u32)a : alloc_at; for (u32 k = r >> 12; k <= (r + n - 1) >> 12; k++) { if (!prot[k]) memset((void *)(k << 12), 0, 4096); prot[k] = (u8)p; } return (void *)r; }
static BOOL VirtualFree(void *a, u32 n, u32 type) { meddle(); if (!n) { a = (void *)((u32)a & ~0x3fffu); n = 0x4000; } for (u32 k = (u32)a >> 12; k <= ((u32)a + n - 1) >> 12; k++) prot[k] = 0; return 1; }
static u8 pool[64 << 20]; static u32 used; static u8 *arena;
static void *arena_get(u32 size) { size = (size + 7) & ~7u; if (used + size > sizeof pool) used = 0; void *p = pool + used; used += size; arena = pool + used; return p; }
static void arena_back(u8 *top, void *end) { u32 k = (((u32)end + 7) & ~7u) - (u32)pool; if (arena == top) used = k; arena = pool + used; }
static void jit_forget(void) {} static void jit_unlink(struct block *b) { b->code = 0; }
static int safe_read(u32 a, u32 *v) { if (prot[a >> 12] < 2 || prot[(a + 3) >> 12] < 2) return 0; *v = *(u32 *)a; return 1; }
'''
test = r'''
static u32 rs = 1; static u32 rnd(u32 n) { rs ^= rs << 13; rs ^= rs >> 17; rs ^= rs << 5; return rs % n; }
/* 每组四页连着，组和组相隔 128 MB 或 256 MB */
static const u32 group[] = { 0x18e9c000, 0x20e9c000, 0x30e9c000, 0x23e00000, 0x3be00000 };
static u32 page_at(void) { return group[rnd(ARRAY_SIZE(group))] + rnd(4) * 4096; }
/* 有效的块必须和内存一致；VERIFY 的块每次执行前自己会比，不算 */
static struct block *stale(void) {
    for (u32 h = 0; h < ARRAY_SIZE(group) * 4; h++) {
        u32 p = (group[h / 4] >> 12) + h % 4;
        for (u32 off = 0; off < 4096; off += 32) {
            u32 pc = (p << 12) + (off ? off : 0);
            for (u32 d = 0; d < 32; d += 8) for (struct block *b = tab[HASH(pc + d)]; b; b = b->next) if (b->pc == pc + d && !(b->flags & (BF_DEAD | BF_VERIFY))) {
                for (u32 k = 0, a = b->pc; k < b->n; k++) {
                    struct insn x;
                    if (!prot[a >> 12]) return b;
                    if (!x86_decode(&x, (const u8 *)a, a, 15) || x.len != b->i[k].len || x.op != b->i[k].op || x.imm != b->i[k].imm || x.disp != b->i[k].disp) return b;
                    a += x.len;
                }
            }
        }
    }
    return 0;
}
static void put(u32 a) {                                   /* x86 程序写一个字节：只读页先出错 */
    if (prot[a >> 12] < 2) return;
    if (prot[a >> 12] == PAGE_READONLY) { if (!smc_fault(a)) return; }
    if (prot[a >> 12] == PAGE_READONLY) { print("放开以后还是只读 %x\n", a); sys_exit(8); }
    static const u8 op[] = { 0x90, 0x40, 0x41, 0xb8, 0x05, 0x8b, 0x45, 0xc3, 0x01, 0xe8 };
    *(u8 *)a = op[rnd(sizeof op)];
}
int main(int argc, char **argv) {
    for (u32 g = 0; g < ARRAY_SIZE(group); g++) { sys_mmap(group[g], 0x5000, PROT_R | PROT_W, MAP_PRIVATE_ | MAP_ANON_ | MAP_FIXED_); v_alloc(group[g], 0x4000, MEM_COMMIT, PAGE_EXECUTE_READWRITE); memset((void *)group[g], 0x90, 0x4000); }
    u32 bad = 0, seeds = 60, steps = 400, races = argc > 1;
    for (u32 s = 1; s <= seeds; s++) {
        rs = s * 2654435761u | 1;
        for (u32 k = 0; k < steps; k++) {
            u32 p = page_at(), a = p + rnd(512) * 8, what = rnd(100), old;
            if (races && !rnd(3)) other = p + rnd(500) * 8;        /* 改保护的中途，别的线程来翻译同一页 */
            if (what < 55) { if (prot[p >> 12] > 1) translate(&T, a); }
            else if (what < 90) { for (u32 j = rnd(6) + 1; j; j--) put(a + rnd(64)); }
            else if (what < 95) v_protect(p, 4096, rnd(4) ? PAGE_EXECUTE_READWRITE : PAGE_EXECUTE_READ, &old);
            else if (what < 98) { v_free(p, 4096, 0x4000); v_alloc(p, 4096, MEM_COMMIT, PAGE_EXECUTE_READWRITE); }
            else { u32 g = p & ~0x3fffu; v_free(g, 0, 0x8000); alloc_at = g; v_alloc(0, 0x4000, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE); }
            other = 0;
            for (u32 q = 0; q < ARRAY_SIZE(group); q++) for (u32 j = 0; j < 4; j++) if (prot[(group[q] >> 12) + j] == PAGE_EXECUTE_READ) prot[(group[q] >> 12) + j] = PAGE_READONLY;
            struct block *b = k % 4 == 3 ? stale() : 0;
            if (b) { if (bad++ < 3) print("种子 %u 第 %u 步：%x 的翻译已经过期，还在用（页标志 %x）\n", s, k, b->pc, g_page[b->pc >> 12]);
                     for (u32 q = 0; q < ARRAY_SIZE(group); q++) code_invalidate(group[q], 0x4000); memset(tab, 0, sizeof tab); memset(ptab, 0, sizeof ptab); break; }
        }
    }
    print("%s：%u 轮里 %u 轮出现过期的翻译\n", races ? "有别的线程插进来" : "单线程", seeds, bad);
    return bad != 0;
}
'''
d = B.OUT / 'host/pages'
d.mkdir(parents=True, exist_ok=True)
(d / 'pages.c').write_text(mock + blk + pre + mock2 + pages + mem + test)
flags, emul = B.HOST['i386']
base = [f for f in B.BASE if f not in ('-Wall', '-Wextra')]
objs = []
for f in (str(d / 'pages.c'), 'src/host/linux32.c', 'src/cpu/decode.c'):
    o = d / (pathlib.Path(f).stem + '.o')
    B.run([B.CLANG, *flags, *base, '-w', '-Isrc', '-Isrc/cpu', '-Isrc/host', '-c', f, '-o', o])
    objs.append(str(o))
B.run([B.LLVM / 'ld.lld', '-m', emul, '-static', '-o', d / 'pages', *objs])
r = [subprocess.run([d / 'pages', *x]).returncode for x in ([], ['race'])]
print('== 全部通过' if not any(r) else '== 没通过')
sys.exit(any(r))

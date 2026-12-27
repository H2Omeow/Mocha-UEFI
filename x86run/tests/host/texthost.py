#!/usr/bin/env python3
"""检查系统回调 x86 程序的 ITextHost（无窗口富文本的宿主）时参数怎么摆：把 com.c 整个和 call.c 里的
method_sig、learn_in、guest_callback 原样取出来，配上假的执行部分，编成 i386 Linux 程序在电脑上跑。
用法：python3 -B tests/host/texthost.py [源码目录]      默认是现在的 src；给旧版的目录可以看它错在哪里"""
import pathlib, subprocess, sys
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import build as B
SRC = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / 'src'
call, com = (SRC / 'win/call.c').read_text(), (SRC / 'win/com.c').read_text()
cut = lambda s, a, b: s[s.index(a):s.index(b)]
real = com.replace('#include "x86run.h"', '').replace('#include "sigs.inc"', f'#include "{SRC}/win/sigs.inc"')
real += cut(call, 'static u32 iface_id(', 'static u64 invoke(') + cut(call, 'static void learn_in(', '/* 最近的系统调用') + \
    cut(call, 'static const char *method_sig(', 'void direct_call(') + cut(call, 'enum { FR_CORE = 20', '/* 系统函数里出的')
mock = r'''
#include "linux32.h"
#include "cpu.h"
#define ARRAY_SIZE(a) (sizeof(a) / sizeof *(a))
#define LOG(...) ((void)0)
enum { DLL_THREAD_ATTACH = 2 };
static u32 g_trace, g_exiting;
struct teb { void *stack_base; u32 last_error; };
struct native { int x; };
struct thread { struct cpu c; void *teb; const struct native *busy; u32 attached; };
static struct thread T; static struct teb nt, gt;
static u8 *mem;                                            /* 0x1000 起的一段能读；前一半当 x86 代码，后一半是数据；"系统代码"在 0x70000000 */
static int safe_read(u32 a, u32 *v) { if (a < (u32)mem || a > (u32)mem + 0xfffc) return 0; *v = *(u32 *)a; return 1; }
static u32 page_is_native(u32 a) { return a >= 0x70000000; }
static void AcquireSRWLockExclusive(void **l) { if (*l) { print("锁重入了\n"); sys_exit(9); } *l = (void *)1; }
static void ReleaseSRWLockExclusive(void **l) { *l = 0; }
static int scmp(const char *a, const char *b) { while (*a && *a == *b) a++, b++; return *a - *b; }
static struct thread *cur_thread(void) { return &T; }
static struct teb *cur_teb(void) { return &nt; }
static struct thread *thread_new(u32 n) { return &T; }
static void tls_setup(struct thread *t) {} static void modules_thread(struct thread *t, u32 w) {} static void exit_park(void) {}
u32 iface_this_in_ecx(u32); int iface_host_again(u32, u32); u32 iface_of_vtable(u32); u32 iface_by_iid(u32); u32 iface_count_of(u32); const char *iface_method(u32, u32); const char *iface_name(u32); void iface_learn(u32, u32); const char *sig_find(const char *, const char *);
static u64 pop_double(struct cpu *c) { return 0; }
static u32 got_n, got[20], got_ecx, got_pc;
static u64 guest_call(struct thread *t, u32 pc, const u32 *a, u32 n) { got_pc = pc; got_n = n; got_ecx = t->c.r[ECX]; for (u32 k = 0; k < n && k < 20; k++) got[k] = a[k]; return 0; }
'''
test = r'''
static int bad;
#define CHECK(c, what) do { if (!(c)) { print("没通过：%s（ecx=%x，栈上 %x %x %x）\n", what, got_ecx, got[0], got[1], got[2]); bad++; } } while (0)
static void back(u32 target, u32 a, u32 b, u32 c, u32 d) {
    static u32 frame[60]; memset(frame, 0, sizeof frame);
    frame[FR_CORE] = a; frame[FR_CORE + 1] = b; frame[FR_CORE + 2] = c; frame[FR_CORE + 3] = d;
    nt.stack_base = &frame[60]; T.c.r[ECX] = 0xeeeeeeee; memset(got, 0, sizeof got);
    guest_callback(target, frame);
}
int main(int argc, char **argv) {
    mem = (u8 *)sys_mmap(0x20000000, 0x10000, PROT_R | PROT_W, MAP_PRIVATE_ | MAP_ANON_ | MAP_FIXED_);
    u32 *derived = (u32 *)(mem + 0x8000), *basevt = (u32 *)(mem + 0x9000), *other = (u32 *)(mem + 0xa000), *obj = (u32 *)(mem + 0xb000), *obj2 = (u32 *)(mem + 0xb100), *serv = (u32 *)(mem + 0xb200), *svt = (u32 *)(mem + 0xb300);
    T.teb = &gt;
    for (u32 k = 0; k < 64; k++) { derived[k] = (u32)mem + 0x100 + 7 * k; basevt[k] = (u32)mem + 0x1000 + 5 * k; other[k] = (u32)mem + 0x2000 + 3 * k; svt[k] = 0x70000001 + 16 * k; }
    obj[0] = (u32)derived; obj2[0] = (u32)other; serv[0] = (u32)svt;
    const char *cts = sig_find("msftedit.dll", "CreateTextServices");
    CHECK(cts, "参数表里有 CreateTextServices");
    learn_in(cts, (u32[3]){ 0, (u32)obj, (u32)&serv[4] });
    const u32 bits = 37;                                   /* ITextHost::TxGetPropertyBits(掩码, 指针) */
    back(derived[bits], (u32)obj, 0x60, 0x1234, 7);
    CHECK(got_ecx == (u32)obj && got_n == 2 && got[0] == 0x60 && got[1] == 0x1234, "原来的虚表：this 在 ecx");
    obj[0] = (u32)basevt;                                  /* 析构函数把虚表换成基类的 */
    back(basevt[bits], (u32)obj, 0x60, 0x1234, 7);
    CHECK(got_ecx == (u32)obj && got_n == 2 && got[0] == 0x60 && got[1] == 0x1234, "析构时换成基类的虚表：this 仍在 ecx");
    back(basevt[bits], (u32)obj, 0x60, 0x1234, 7);
    CHECK(got_ecx == (u32)obj && got[1] == 0x1234, "再来一次");
    back(basevt[2], (u32)obj, 1, 2, 3);
    CHECK(got_ecx == 0xeeeeeeee && got[0] == (u32)obj, "IUnknown 的方法 this 在栈上");
    back(other[bits], (u32)obj2, 5, 6, 7);
    CHECK(got_ecx == 0xeeeeeeee && got[0] == (u32)obj2 && got[1] == 5 && got[2] == 6, "没见过的对象照普通函数传");
    u32 *third = (u32 *)(mem + 0xc000); for (u32 k = 0; k < 64; k++) third[k] = (u32)mem + 0x3000 + 3 * k;
    obj[0] = (u32)third;
    back((u32)mem + 0x3801, (u32)obj, 5, 6, 7);
    CHECK(got_ecx == 0xeeeeeeee && got[0] == (u32)obj && !iface_of_vtable((u32)third), "地址相同但不是在调它的方法：不认");
    for (u32 k = 0; k < 300; k++) { u32 *o = (u32 *)(mem + 0xd000 + 8 * k); o[0] = (u32)derived; learn_in(cts, (u32[3]){ 0, (u32)o, (u32)&serv[4] }); }
    u32 *last = (u32 *)(mem + 0xd000 + 8 * 299), *fourth = (u32 *)(mem + 0xe000); for (u32 k = 0; k < 64; k++) fourth[k] = (u32)mem + 0x4000 + 3 * k;
    last[0] = (u32)fourth; back(fourth[bits], (u32)last, 0x60, 0x1234, 7);
    CHECK(got_ecx == (u32)last && got[1] == 0x1234, "很多个之后，最近的还认得");
    print(bad ? "== 有 %u 项没通过\n" : "== 全部通过\n", bad);
    return bad != 0;
}
'''
d = B.OUT / 'host/texthost'
d.mkdir(parents=True, exist_ok=True)
(d / 'texthost.c').write_text(mock + real + test)
flags, emul = B.HOST['i386']
base = [f for f in B.BASE if f not in ('-Wall', '-Wextra')]
objs = []
for s in (str(d / 'texthost.c'), 'src/host/linux32.c'):
    o = d / (pathlib.Path(s).stem + '.o')
    B.run([B.CLANG, *flags, *base, '-w', '-Isrc', '-Isrc/cpu', '-Isrc/host', '-c', s, '-o', o])
    objs.append(str(o))
B.run([B.LLVM / 'ld.lld', '-m', emul, '-static', '-o', d / 'texthost', *objs])
sys.exit(subprocess.run([d / 'texthost']).returncode)

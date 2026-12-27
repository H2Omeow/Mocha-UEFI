#!/usr/bin/env python3
"""单独检查崩溃记录（src/win/call.c 的 crash_open / crash_report）：把这两个函数和 rt.c 的 format 原样取出来，
配上假的系统函数，编成 i386 Linux 程序在电脑上跑。不需要虚拟机。用法：python3 -B tests/host/crash.py"""
import pathlib, re, subprocess, sys
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import build as B
call, rt = (ROOT / 'src/win/call.c').read_text(), (ROOT / 'src/win/rt.c').read_text()
cut = lambda s, a, b: s[s.index(a):s.index(b)]
real = cut(rt, 'static u32 format(', 'void log_text(') + cut(call, 'static int after_call(', 'void dump_threads(') + cut(call, 'static const wchar *crash_open(', '/* a：第一个参数的地址 */')
mock = r'''
#include "linux32.h"
typedef u16 wchar; typedef void *HANDLE; typedef int BOOL;
#define ARRAY_SIZE(a) (sizeof(a) / sizeof *(a))
#define INVALID_HANDLE ((HANDLE)-1)
#define VERSION L"test"
enum { PG_X = 1, PG_RO = 128 };
static u8 g_page[1 << 20];
struct module { struct module *next; u8 *base; u32 size; const wchar *name; } *g_modules;
struct thread { u32 stack_lo, stack_hi; };
struct memory_info { void *base, *alloc_base; u32 alloc_protect, size, state, protect, type; };
enum { STATUS_ACCESS_VIOLATION = 0xc0000005u };
static u32 VirtualQuery(const void *p, struct memory_info *m, u32 n) { m->base = (void *)((u32)p & ~0xffffu); m->size = 0x4000; m->state = 0x10000; return n; }
static u32 stale; static u32 code_check(u32 a) { return a == stale ? 2 : a >> 16 == 0x2002; }
struct exception_record { u32 code, flags; void *rec, *addr; u32 nparams, params[15]; };
struct x86_context { u32 eax, ecx, edx, ebx, esp, ebp, esi, edi; };
static struct { wchar exe[520], log[260]; } g_launch;
static wchar g_self[520];
static HANDLE g_log;
static u32 lo_ok, hi_ok, opened, existing, deny;
static wchar last[600];
static char out[65536]; static u32 nout;
static const wchar *base_name(const wchar *s) { const wchar *b = s; for (; *s; s++) if (*s == '\\') b = s + 1; return b; }
static void wcpy(wchar *d, const wchar *s, u32 n) { while (--n && *s) *d++ = *s++; *d = 0; }
static void wcat(wchar *d, const wchar *s, u32 n) { while (*d) { d++; n--; } wcpy(d, s, n); }
static u32 GetTempPathW(u32 n, wchar *p) { wcpy(p, L"T:\\tmp\\", n); return 7; }
static u32 truncated;
static HANDLE CreateFileW(const wchar *p, u32 acc, u32 sh, void *s, u32 how, u32 fl, void *t) { if (deny) { deny--; return INVALID_HANDLE; } if (how == 2) { existing = 0; truncated++; } wcpy(last, p, 600); opened++; return (HANDLE)1; }
static u32 GetFileSize(HANDLE f, u32 *h) { return existing; }
static BOOL CloseHandle(HANDLE h) { return 1; }
static u32 bom;
static BOOL WriteFile(HANDLE f, const void *p, u32 n, u32 *w, void *o) { bom += n == 3 && *(const u8 *)p == 0xef; return 1; }
static int safe_read(u32 a, u32 *v) { if (a < lo_ok || a > hi_ok - 4) return 0; *v = *(u32 *)a; return 1; }
static struct module *module_at(u32 a) { for (struct module *m = g_modules; m; m = m->next) if (a - (u32)m->base < m->size) return m; return 0; }
static void log_text(const char *f, ...);
#define LOG(...) do { if (g_log) log_text(__VA_ARGS__); } while (0)
static void dump_threads(u32 all) { LOG("[线程]"); }
static void dump_recent(void) { LOG("[调用]"); }
'''
test = r'''
static void log_text(const char *f, ...) { __builtin_va_list ap; __builtin_va_start(ap, f); nout += format(out + nout, sizeof out - nout - 2, f, ap); __builtin_va_end(ap); out[nout++] = '\n'; out[nout] = 0; }
static int has(const char *s) { for (u32 k = 0; k < nout; k++) { u32 j = 0; while (s[j] && out[k + j] == s[j]) j++; if (!s[j]) return 1; } return 0; }
static int bad;
#define CHECK(c, what) do { if (!(c)) { print("没通过：%s\n", what); bad++; } } while (0)
static int same(const wchar *a, const wchar *b) { while (*a && *a == *b) a++, b++; return *a == *b; }
int main(int argc, char **argv) {
    u8 *m = (u8 *)sys_mmap(0x20000000, 0x40000, PROT_R | PROT_W, MAP_PRIVATE_ | MAP_ANON_ | MAP_FIXED_);
    lo_ok = (u32)m; hi_ok = lo_ok + 0x40000;
    /* 0x20000000 模块（前 0x10000 代码，后 0x10000 只读数据）；0x20020000 脚本引擎生成的代码；0x20030000 栈 */
    struct module mod = { 0, m, 0x20000, L"infra.dll" };
    g_modules = &mod;
    for (u32 k = 0; k < 16; k++) { g_page[0x20000 + k] = PG_X | PG_RO; g_page[0x20010 + k] = PG_RO; g_page[0x20020 + k] = PG_X; }
    m[0x1234 - 5] = 0xe8; m[0x2345 - 2] = 0xff; m[0x2345 - 1] = 0xd0; m[0x20100 - 5] = 0xe8;
    memcpy(m + 0x10040, "Not a Smi", 10); memcpy(m + 0x10080, "v8::Object::GetAligned()", 25); memcpy(m + 0x1fffb, "abcde", 5);
    u32 *s = (u32 *)(m + 0x3f000), top = (u32)m + 0x40000;
    struct thread t = { (u32)m + 0x30000, top };
    struct x86_context x = { 0x66, 2, 3, 4, (u32)s, (u32)s, 7, 1 };
    s[0] = (u32)&s[8]; s[1] = (u32)m + 0x1234;                    /* 第一层 */
    s[2] = (u32)m + 0x10080; s[3] = (u32)m + 0x10040;             /* 两个字符串参数 */
    s[4] = (u32)m + 0x2345;                                       /* 不在 ebp 链上，但前面是 call eax */
    s[5] = (u32)m + 0x3456;                                       /* 指向代码，前面不是 call：不能列出来 */
    s[6] = (u32)m + 0x1fffb;                                      /* 贴着模块末尾的字符串 */
    s[8] = (u32)&s[16]; s[9] = (u32)m + 0x20100;                  /* 第二层在动态代码里 */
    s[16] = 5; s[17] = (u32)m + 0x1234;                           /* 链在这里断掉（下一个 ebp 往回走） */
    s[20] = 0x71717171; memcpy(&s[24], "secret-user-data", 17); s[30] = (u32)&s[24];      /* 栈里的内容不能出现在记录里 */
    struct exception_record r = { 0x80000003, 0, 0, m + 0x9999, 1, { 0, 0 } };
    wcpy(g_self, L"C:\\x86run\\x86run.exe", 520); wcpy(g_launch.exe, L"C:\\Users\\someone\\KuGou.exe", 520); wcpy(g_launch.log, L"D:\\log.txt", 260);
    const wchar *p = crash_open();
    CHECK(p && same(p, L"C:\\x86run\\崩溃记录.txt") && bom == 1, "放在程序旁边，新文件带 BOM");
    crash_report(&t, &r, &x);
    print("%s", out);
    CHECK(has("  * +4  infra.dll+1234\n"), "ebp 链第一层");
    CHECK(has("字符串“v8::Object::GetAligned()”") && has("字符串“Not a Smi”"), "只读数据里的字符串");
    CHECK(has("    +10  infra.dll+2345\n"), "间接调用的返回地址");
    CHECK(!has("+3456"), "不是返回地址的不列");
    CHECK(has("字符串“abcde"), "贴着末尾的字符串");
    CHECK(has("  * +24  动态代码 20020100\n"), "动态代码");
    CHECK(has("  * +44  infra.dll+1234\n"), "ebp 链第三层");
    CHECK(!has("secret") && !has("someone") && !has("71717171"), "不带出栈里的内容和用户文件夹名");
    CHECK(has("[线程]") && has("[调用]") && has("20000000-20020000 infra.dll"), "后面几段");
    CHECK(has("代码 20009999（页标志 81，没有翻译）：") && has(" 00 00 00>00 00 00"), "出错处的代码");
    CHECK(has("返回到 20020100（页标志 1，翻译和内存一致）") && has(" e8 00 00 00 00>00"), "返回到的动态代码");
    CHECK(!has("数据地址"), "不是读写错误就没有数据地址");
    nout = 0; stale = (u32)m + 0x200ff; r.code = 0xc0000005; r.nparams = 2; r.params[1] = 0x3396b9c8; r.addr = m + 0x3fffc; crash_report(&t, &r, &x);
    CHECK(has("翻译已经过期") && has("数据地址 3396b9c8：状态 10000 保护 0") && has("33960000 起 4000 字节"), "过期的翻译和数据地址");
    CHECK(has(">00 00 00 00 -- -- --"), "代码后面读不到");
    r.addr = (void *)3; nout = 0; crash_report(&t, &r, &x); CHECK(has(" --> --") || has("-->--"), "跳到了不能读的地址");
    nout = 0; x.esp = top - 4; x.ebp = 0xfffffffc; crash_report(&t, &r, &x); CHECK(has("[调用]"), "栈顶边上");
    nout = 0; x.esp = 3; x.ebp = 0; crash_report(&t, &r, &x); CHECK(has("[调用]"), "栈指针是坏的");
    g_log = 0; existing = 500; bom = 0; p = crash_open(); CHECK(p && !bom && !truncated, "已有文件接着写");
    g_log = 0; existing = 2u << 20; p = crash_open(); CHECK(p && truncated == 1 && bom == 1, "太大就重新开始");
    g_log = 0; deny = 1; p = crash_open(); CHECK(p && same(p, L"T:\\tmp\\崩溃记录.txt"), "写不了就放临时目录");
    g_log = 0; deny = 2; CHECK(!crash_open() && !g_log, "哪里都写不了");
    g_log = (HANDLE)5; CHECK(same(crash_open(), L"D:\\log.txt"), "开了日志就写进日志");
    print(bad ? "== 有 %u 项没通过\n" : "== 全部通过\n", bad);
    return bad != 0;
}
'''
d = B.OUT / 'host/crash'
d.mkdir(parents=True, exist_ok=True)
(d / 'crash.c').write_text(mock + real + test)
flags, emul = B.HOST['i386']
base = [f for f in B.BASE if f not in ('-Wall', '-Wextra')]
objs = []
for s in (str(d / 'crash.c'), 'src/host/linux32.c'):
    o = d / (pathlib.Path(s).stem + '.o')
    B.run([B.CLANG, *flags, *base, '-fshort-wchar', '-w', '-Isrc', '-Isrc/host', '-c', s, '-o', o])
    objs.append(str(o))
B.run([B.LLVM / 'ld.lld', '-m', emul, '-static', '-o', d / 'crash', *objs])
sys.exit(subprocess.run([d / 'crash']).returncode)

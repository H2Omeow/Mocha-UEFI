/* 各部分之间的公共声明 */
#ifndef X86RUN_H
#define X86RUN_H
#include "win.h"
#include "cpu.h"

/* ---------------------------------------------------------------- rt.c */
extern HANDLE g_log;
extern u32 g_trace;                                        /* 1 = 记录每次系统调用 */
void log_text(const char *f, ...);                         /* %s %S(宽) %x %08x %d %u %c %% */
#define LOG(...) do { if (UNLIKELY(g_log != 0)) log_text(__VA_ARGS__); } while (0)
void *alloc(u32 n);                                        /* 清零；没有内存就结束进程 */
void release(void *p);
void die(u32 code, const char *f, ...) __attribute__((noreturn));   /* 给用户看原因，然后结束 */
u32 wlen(const wchar *s);
u32 slen(const char *s);
wchar lower(wchar c);
int wicmp(const wchar *a, const wchar *b);
int scmp(const char *a, const char *b);
int sicmp(const char *a, const char *b);
void wcpy(wchar *d, const wchar *s, u32 max);              /* 总是带结尾 0 */
void wcat(wchar *d, const wchar *s, u32 max);
void widen(wchar *d, const char *s, u32 max);              /* 按系统代码页 */
void narrow(char *d, const wchar *s, u32 max);
const wchar *base_name(const wchar *path);
wchar *wdup(const wchar *s);

/* ---------------------------------------------------------------- entry.S */
u32 run_guarded(void *arg, u32 (*fn)(void *), void **guard_sp);
void guard_jump(void *guard_sp, u32 code) __attribute__((noreturn));
void guard_out(void);
u64 call_native(void *fn, const u32 core[4], const u32 *stack, u32 stack_bytes, double *vfp);
void cb_entry(void);
u32 safe_read(u32 addr, u32 *out);                         /* 读不到返回 0，不产生异常 */
void safe_load(void);
void safe_fail(void);

/* ---------------------------------------------------------------- run.c：执行 x86 代码 */
struct jslot;
struct block {
    struct block *next, *pnext[2];
    u32 pc;
    u16 n, bytes;
    u16 flags, hits;                                       /* hits：解释执行过几次，够多就翻译成 ARM 代码 */
    u32 code;                                              /* 翻译出的代码入口，0 = 没有 */
    struct jslot *in;                                      /* 直接跳到这里的跳转槽 */
    struct insn i[];
};

/* 每从系统代码进入一次 x86 代码就有一层 */
struct activation { void *guard_sp; struct activation *up; u32 lo, hi; };

struct thread {
    struct cpu c;
    struct activation *act;
    u32 in_guest;                                          /* 正在解释执行，此时的内存错误是客户程序的 */
    u32 one;                                               /* 下一条单独执行（刚解除写保护） */
    u32 smc;                                               /* 这次错误是写了翻译过的页 */
    u32 decoding;                                          /* 正在读代码字节 */
    struct exception_record fault;
    struct insn tmp;
    u8 *teb;                                               /* 客户看到的 TEB */
    u32 stack_lo, stack_hi, stack_guard;
    void **tls;
    struct thread *next;
    u32 tid, attached;
    u32 start, param;
    u32 audio, audio_last, audio_from, audio_used, audio_gap;      /* 放声音的线程，见 over.c：状态、上次写数据、这一段的起点和已用处理器时间、最长间隔 */
    s32 prio;                                              /* 程序自己设的优先级（audio 不为 0 时有效） */
    struct jcache *jc;                                     /* 间接跳转查找表 */
    const struct native *busy;                             /* 正在执行的系统函数，NULL = 在跑 x86 代码 */
#ifdef STATS
    u32 ms, ncall;                                         /* 上次汇报时用掉的处理器时间；这段时间的系统调用次数 */
#endif
};
extern u32 g_jit;                                          /* 0 = 全部解释执行（查错用） */
extern u32 g_tls;
extern struct thread *g_threads;
INLINE struct thread *cur_thread(void) { return *(struct thread **)((u8 *)cur_teb() + TEB_TLS_SLOTS + 4 * g_tls); }

enum { R_DONE = 100, R_RUN, R_FAULT };
enum { PG_X = 1, PG_CODE = 2, PG_WP = 4, PG_VERIFY = 8, PG_WC = 16, PG_NATIVE = 32, PG_GUEST = 64, PG_RO = 128 };     /* PG_RO：确定 x86 程序不能写 */
extern u8 g_page[1 << 20];
extern u8 g_page_hits[1 << 20];

void run_init(void);
void tls_clear(u32 k);                                     /* 新分到的线程槽，在每个线程里清零 */
/* shell.c */
void *sys_fn(const wchar *dll, const char *name);
int message(const wchar *text, u32 flags);
int special_folder(u32 csidl, wchar *out);
int make_shortcut(const wchar *lnk, const wchar *target, const wchar *args, const wchar *dir, const wchar *icon, const wchar *about);
int pick_program(wchar *path, u32 max);
int needs_admin(const wchar *path);
int is_admin(void);
int run_as_admin(const wchar *path, const wchar *params, const wchar *dir, u32 show, HANDLE *process);

void each_thread(void (*f)(struct thread *));
void pin_thread(void);                                     /* 把当前线程固定到本进程的核心 */
struct thread *thread_new(u32 stack_size);                 /* 给当前系统线程建立 x86 环境 */
void thread_free(struct thread *t);
u64 guest_call(struct thread *t, u32 target, const u32 *args, u32 n);
void raise_guest(struct thread *t, const struct exception_record *r);
void code_hold(int on);                                    /* 改内存属性期间不让别的线程翻译 */
void code_drop(u32 addr, u32 size, u32 fresh);
void code_invalidate(u32 addr, u32 size);                  /* 丢掉范围内的翻译，恢复原来的保护 */
void save_context(struct cpu *c, struct x86_context *x);
void load_context(struct cpu *c, const struct x86_context *x);
u32 code_check(u32 pc);                                    /* 0 没有翻译，1 和内存一致，2 过期 */
u32 page_is_native(u32 addr);
const struct block *call_block(u32 ret);                   /* 正好在 ret 处结束的块，也就是刚执行的那次调用 */

/* ---------------------------------------------------------------- call.c：调用系统函数 */
typedef u64 (*over_fn)(struct thread *t, u32 *a);
struct native {
    void *fn;                                              /* 系统函数，或替换它的 C 函数 */
    const char *sig;                                       /* 见 tools/gen_sigs.py；NULL 表示不知道 */
    const char *dll, *name;
    u16 words, pop;
    u8 plain;                                              /* 参数全是普通整数 */
    u8 over, missing, iface;                               /* iface：参数或返回值里有接口指针 */
    u32 stub;                                              /* 客户看到的地址 */
#ifdef STATS
    u32 calls, seen;                                       /* 被调用的次数；上次汇报时的次数 */
#endif
};
/* 给 x86 一侧用的内部服务号；256 以上是系统函数表下标 + 256 */
enum { HC_RETURN = 1, HC_CONTINUE, HC_UNWOUND, HC_UNHANDLED, HC_CAPTURE, HC_LOG, HC_TLSGET, HC_FIRST = 256 };
extern u32 g_return_stub;
void call_init(void);
struct native *native_new(void *fn, const char *sig, const char *dll, const char *name, u32 over);
struct native *native_at(u32 id);
void host_call(struct thread *t, u32 id);
void direct_call(struct thread *t);                        /* 直接跳到了系统代码里 */
u64 guest_callback(u32 target, u32 *frame);
s32 native_seh(struct exception_record *rec, void *frame, struct arm_context *ctx, void *dc);
void *stub_alloc(u32 n);

/* ---------------------------------------------------------------- com.c：接口表 */
const char *sig_find(const char *dll, const char *name);   /* name 可以是 "#123" */
u32 iface_by_iid(u32 iid_ptr);                             /* 0 = 不认识，否则下标 + 1 */
u32 iface_of_vtable(u32 vt);
void iface_learn(u32 obj, u32 iface);
int iface_host_again(u32 obj, u32 target);                 /* 记过的 ITextHost 换了虚表：认下新的，返回 1 */
u32 iface_count_of(u32 iface);
const char *iface_method(u32 iface, u32 slot);
const char *iface_name(u32 iface);
u32 iface_this_in_ecx(u32 iface);                          /* 除前三个方法外，this 用 ecx 传 */

/* ---------------------------------------------------------------- loader.c */
struct module {
    struct module *next;
    u8 *base;
    u32 size, entry;
    s32 refs;
    u8 is_exe, is_rt, inited, quiet, by_kernel;            /* quiet：不要线程通知；by_kernel：系统按映像映射的 */
    u32 tls_index;                                         /* 加 1，0 表示没有 */
    u32 tls_data, tls_size, tls_zero, tls_cb;
    struct module **dep;                                   /* 它的导入用到的 x86 库，初始化时要排在它前面 */
    u32 ndep, order;                                       /* order：第几个初始化的 */
    wchar path[520];
    const wchar *name;
};
extern struct module *g_modules, *g_exe, *g_rt;
extern wchar g_x86dir[520];
void loader_init(void);
struct module *module_at(u32 addr);
struct module *module_named(const wchar *name);
struct module *load_exe(const wchar *path);
u32 load_dll(const wchar *name, const struct module *from, u32 flags);          /* 返回模块地址，0 = 失败，错误码在 LastError */
u32 get_proc(u32 module, const char *name);                /* 名字或序号（<65536） */
u32 rt_proc(const char *name);
void module_release(struct module *m);
u32 run_dll_inits(struct thread *t, u32 base);              /* 初始化这个库和它依赖的库；0 = 程序本身依赖的 */
void modules_thread(struct thread *t, u32 reason);
void modules_detach(struct thread *t);
void tls_setup(struct thread *t);
u32 pe_machine(const wchar *path, u32 *subsystem, u32 *is_net);       /* 不是 PE 返回 0 */

/* ---------------------------------------------------------------- over.c */
struct over { const char *name, *sig; over_fn fn; };
const struct over *over_find(const char *name);
void over_init(void);
over_fn com_fix(const char *iface, u32 slot);              /* 两边结构大小不同的接口方法；调用时 cpu.eip 是系统方法的地址 */

/* ---------------------------------------------------------------- main.c */
BOOL launch(const wchar *exe, const wchar *cmdline, void *psa, void *tsa, BOOL inherit, u32 flags, void *env, const wchar *cwd,
            struct startup_info *si, struct process_info *pi);
extern struct launch { u32 magic, trace, smp, nojit, base, size, stop;     /* stop：--limit 到期的时刻，0 = 不限 */
    wchar exe[520], log[260], x86dir[260]; } g_launch;
extern wchar g_self[520];
extern u32 g_exiting, g_exit_code;                         /* 正在让进程退出的线程，0 = 没有 */
void exit_park(void);                                      /* 别的线程在这里停住 */
void lock_code(int on), lock_calls(int on), lock_com(int on), lock_loader(int on), lock_log(int on);      /* 退出时停掉别的线程之前，先把自己的锁都拿到手 */
void dump_threads(u32 all);                                /* 每个线程在做什么 */
void dump_system_threads(void);                            /* 没进过 x86 代码的系统线程停在哪里 */
void prepare_exe(struct module *m);                        /* 映射好之后、绑定导入之前 */
void thread_retire(struct thread *t);                      /* 等系统线程真正结束后再释放 */
#endif

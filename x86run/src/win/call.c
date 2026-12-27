/* x86 代码和系统 ARM 代码互相调用 */
#include "x86run.h"

u32 g_return_stub;
static struct native **natives;
static u32 nnatives, capnatives;
static void *native_lock;
static u8 *stub_mem;
static u32 stub_left;

void *stub_alloc(u32 n) {                                  /* 客户看得见的小段代码 */
    n = (n + 15) & ~15u;
    AcquireSRWLockExclusive(&native_lock);
    if (stub_left < n) {
        stub_mem = VirtualAlloc(0, 0x10000, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
        if (!stub_mem) die(ERROR_NOT_ENOUGH_MEMORY, "桩代码申请不到内存");
        for (u32 p = (u32)stub_mem >> 12, k = 0; k < 16; k++) g_page[p + k] |= PG_X | PG_GUEST;
        stub_left = 0x10000;
    }
    u8 *p = stub_mem;
    stub_mem += n; stub_left -= n;
    ReleaseSRWLockExclusive(&native_lock);
    return p;
}

/* 只有整数参数、但返回浮点的函数 */
static int returns_float(const char *sig) { for (; *sig; sig++) if (*sig == '>') return sig[1] == 'F' || sig[1] == 'D'; return 0; }
static int has_iface(const char *s) { for (; *s; s++) if (*s == 'I' || *s == 'O' || *s == 'P') return 1; return 0; }
static void parse(struct native *n) {
    const char *s = n->sig;
    n->plain = 1;
    if (!s) return;
    if (*s == 'V') { n->words = 16; n->pop = 0; return; }
    u32 w = 0;
    for (const char *p = s + 1; *p && *p != '>'; p++) {
        if (*p == 'j' || *p == 'd') { w += 2; n->plain = 0; }
        else { w++; if (*p == 'f') n->plain = 0; if (*p == 'I' || *p == 'O') p += 2; }
    }
    n->words = (u16)w;
    n->pop = *s == 'S' ? (u16)(4 * w) : 0;
    if (returns_float(s)) n->plain = 0;
    n->iface = !n->over && has_iface(s);
}
struct native *native_new(void *fn, const char *sig, const char *dll, const char *name, u32 over) {
    struct native *n = alloc(sizeof *n);
    char *copy;
    n->fn = fn; n->sig = sig; n->over = (u8)over;
    copy = alloc(slen(dll) + slen(name) + 2);
    memcpy(copy, dll, slen(dll)); n->dll = copy;
    copy += slen(dll) + 1;
    memcpy(copy, name, slen(name)); n->name = copy;
    parse(n);
    /* 开头仿照系统函数的样子，给改前 5 个字节的挂钩程序用；都是跟位置无关的指令 */
    u8 *p = stub_alloc(16);
    AcquireSRWLockExclusive(&native_lock);
    if (nnatives == capnatives) {
        struct native **m = alloc((capnatives + 1024) * 2 * sizeof *m);
        if (natives) memcpy(m, natives, nnatives * sizeof *m);
        capnatives = (capnatives + 1024) * 2;
        natives = m;                                       /* 旧表不释放：别的线程可能正在读 */
    }
    u32 id = nnatives + HC_FIRST;
    natives[nnatives++] = n;
    ReleaseSRWLockExclusive(&native_lock);
    static const u8 head[8] = { 0x8b, 0xff, 0x55, 0x8b, 0xec, 0x5d, 0x0f, 0x3f };
    code_invalidate((u32)p, 16);
    memcpy(p, head, 8);
    st32((u32)p + 8, id);
    p[12] = n->pop ? 0xc2 : 0xc3; p[13] = (u8)n->pop; p[14] = (u8)(n->pop >> 8);
    n->stub = (u32)p;
    return n;
}
struct native *native_at(u32 id) { return natives[id - HC_FIRST]; }

void call_init(void) {
    u8 *p = stub_alloc(16);
    p[0] = 0x0f; p[1] = 0x3f; st32((u32)p + 2, HC_RETURN);
    g_return_stub = (u32)p;
}

/* ---------------------------------------------------------------- 浮点返回值 */
static void push_double(struct cpu *c, u64 v) {
    f80 r = { 0, 0, { 0 } };
    u32 e = (u32)(v >> 52) & 0x7ff, s = (u32)(v >> 63) << 15;
    u64 m = v << 12 >> 1;                                  /* 小数部分对齐到 62..11 */
    if (e == 0x7ff) { r.se = (u16)(s | 0x7fff); r.m = 1ull << 63 | m; }
    else if (e) { r.se = (u16)(s | (e - 1023 + 16383)); r.m = 1ull << 63 | m; }
    else if (m) { u32 z = (u32)__builtin_clzll(m); r.se = (u16)(s | (1 - 1023 + 16383 - z)); r.m = m << z; }
    else r.se = (u16)s;
    c->top = (c->top - 1) & 7;
    c->st[c->top] = r;
    c->empty[c->top] = 0;
}
static u64 pop_double(struct cpu *c) {
    f80 a = c->st[c->top];
    c->empty[c->top] = 1; c->top = (c->top + 1) & 7;
    u64 s = (u64)(a.se >> 15) << 63;
    s32 e = (a.se & 0x7fff) - 16383 + 1023;
    if (!a.m || e < -52) return s;
    if ((a.se & 0x7fff) == 0x7fff || e >= 0x7ff) return s | 0x7ffull << 52 | (a.m << 1 >> 12);
    u32 sh = 11;
    if (e <= 0) { sh += (u32)(1 - e); e = 0; }
    u64 m = a.m >> sh, rest = a.m << (64 - sh), half = 1ull << 63;
    if (rest > half || (rest == half && m & 1)) m++;
    return s | (((u64)(u32)e << 52) + (e ? m - (1ull << 52) : m));
}

/* ---------------------------------------------------------------- x86 -> 系统 */
static u32 iface_id(const char *p) { return ((u32)(u8)p[1] & 127) << 7 | ((u32)(u8)p[2] & 127); }

static u64 invoke(struct thread *t, struct native *n, u32 *a) {
    if (n->over) { u32 core[4] = { (u32)t, (u32)a, 0, 0 }; return call_native(n->fn, core, 0, 0, 0); }
    if (n->plain) {
        u32 extra = n->words > 4 ? n->words - 4u : 0;
        return call_native(n->fn, a, a + 4, ((extra + 1) & ~1u) * 4, 0);
    }
    union { double d[8]; float f[16]; u32 w[16]; u64 q[8]; } v;
    u32 core[4], stk[80], nc = 0, ns = 0, sreg = 0, k = 0;
    u64 used = 0;
    memset(&v, 0, sizeof v);
    for (const char *p = n->sig + 1; *p && *p != '>'; p++) {
        if (*p == 'j') {
            nc = (nc + 1) & ~1u;
            if (nc < 4) { core[nc] = a[k]; core[nc + 1] = a[k + 1]; nc += 2; }
            else { ns = (ns + 1) & ~1u; stk[ns] = a[k]; stk[ns + 1] = a[k + 1]; ns += 2; }
            k += 2;
        } else if (*p == 'f') {
            for (sreg = 0; sreg < 16 && used >> sreg & 1; sreg++) ;
            if (sreg < 16) { v.w[sreg] = a[k]; used |= 1ull << sreg; } else stk[ns++] = a[k];
            k++;
        } else if (*p == 'd') {
            for (sreg = 0; sreg < 16 && used >> sreg & 3; sreg += 2) ;
            if (sreg < 16) { v.w[sreg] = a[k]; v.w[sreg + 1] = a[k + 1]; used |= 3ull << sreg; }
            else { ns = (ns + 1) & ~1u; stk[ns] = a[k]; stk[ns + 1] = a[k + 1]; ns += 2; }
            k += 2;
        } else {
            if (nc < 4) core[nc++] = a[k]; else stk[ns++] = a[k];
            k++;
            if (*p == 'I' || *p == 'O') p += 2;
        }
    }
    u64 r = call_native(n->fn, core, stk, ((ns + 1) & ~1u) * 4, v.d);
    const char *e = n->sig;
    while (*e && *e != '>') e++;
    if (e[0] && e[1] == 'F') { double d = (double)v.f[0]; u64 q; memcpy(&q, &d, 8); push_double(&t->c, q); }
    if (e[0] && e[1] == 'D') push_double(&t->c, v.q[0]);
    return r;
}

static void learn_in(const char *s, const u32 *a) {
    u32 k = 0;
    for (const char *p = s + 1; *p && *p != '>'; p++) {
        if (*p == 'j' || *p == 'd') { k += 2; continue; }
        if (*p == 'I') { u32 id = iface_id(p); if (a[k] && id) iface_learn(a[k], id + 1); }
        if (*p == 'I' || *p == 'O') p += 2;
        k++;
    }
}
static void learn_out(const char *s, const u32 *a, u32 ret) {
    u32 k = 0, iid = 0, obj;
    const char *p = s + 1;
    for (; *p && *p != '>'; p++) {
        if (*p == 'j' || *p == 'd') { k += 2; continue; }
        if (*p == 'R') iid = a[k];
        else if (*p == 'P' && iid && (s32)ret >= 0 && a[k] && safe_read(a[k], &obj) && obj) {
            u32 f = iface_by_iid(iid);
            if (f) iface_learn(obj, f);
            else { u32 g[4] = { 0 }; for (u32 j = 0; j < 4; j++) safe_read(iid + 4 * j, &g[j]); LOG("不认识的接口编号 %08x-%08x-%08x-%08x", g[0], g[1], g[2], g[3]); iface_learn(obj, iface_by_iid((u32)"\0\0\0\0\0\0\0\0\xc0\0\0\0\0\0\0\x46")); }
        } else if (*p == 'O') { u32 id = iface_id(p); if ((s32)ret >= 0 && a[k] && safe_read(a[k], &obj) && obj) iface_learn(obj, id + 1); }
        if (*p == 'I' || *p == 'O') p += 2;
        k++;
    }
    if (*p == '>' && p[1] == 'I' && ret) iface_learn(ret, iface_id(p + 1) + 1);
}

/* 最近的系统调用，出错时写进日志 */
static struct { const char *dll, *name; u32 tid, caller, a[4], ret, sp; } recent[64];
static u32 nrecent;
static int after_call(u32 v) {                             /* v 前面是不是一条 call */
    u8 b[8];
    u32 lo, hi;
    if (v < 0x10000 || !(g_page[v >> 12] & PG_X) || !safe_read(v - 8, &lo) || !safe_read(v - 4, &hi)) return 0;
    memcpy(b, &lo, 4); memcpy(b + 4, &hi, 4);
    if (b[3] == 0xe8) return 1;
    for (u32 k = 2; k <= 7; k++) if (b[8 - k] == 0xff && (b[9 - k] >> 3 & 7) == 2) return 1;
    return 0;
}
void dump_threads(u32 all) {
    if (all) LOG("各线程现在的位置：");
    for (struct thread *t = g_threads; t; t = t->next) {
        if (!all && t->next) continue;                       /* 最早的一个就是主线程 */
        u64 tm[4] = { 0 };
        const struct native *n = t->busy;
        HANDLE h = OpenThread(0x800, 0, t->tid);             /* THREAD_QUERY_LIMITED_INFORMATION */
        s32 prio = 0;
        if (h) { GetThreadTimes(h, &tm[0], &tm[1], &tm[2], &tm[3]); prio = GetThreadPriority(h); CloseHandle(h); }
        struct module *s = t->start ? module_at(t->start) : 0;
        LOG("  线程 %x：已用处理器 %u 毫秒（内核 %u），优先级 %d，起点 %S+%x，eip=%08x，%s%s", t->tid, (u32)((tm[2] + tm[3]) / 10000), (u32)(tm[2] / 10000), prio, s ? s->name : L"", s ? t->start - (u32)s->base : t->start, t->c.eip,
            n ? "在系统函数里：" : t->c.eip ? "在 x86 代码里" : "在等系统回调", n ? n->name : "");
        if (t->audio_last) LOG("    放声音的线程（状态 %u），%u 毫秒前写过数据，两次之间最长隔了 %u 毫秒", t->audio, GetTickCount() - t->audio_last, t->audio_gap);
        for (u32 p = t->c.r[ESP] & ~3u, k = 0, v; k < 14 && p < t->stack_hi && p - t->c.r[ESP] < 0x3000 && safe_read(p, &v); p += 4) {
            struct module *m;
            if (after_call(v) && (m = module_at(v))) { LOG("     %S+%x", m->name, v - (u32)m->base); k++; }
        }
    }
}
#ifdef STATS
/* 这段时间里哪些线程忙、优先级多高、哪些系统函数调得最多 */
void stat_calls(void) {
    s32 (*prio)(HANDLE) = (void *)GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "GetThreadPriority");
    u32 (*cls)(HANDLE) = (void *)GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "GetPriorityClass");
    LOG("忙的线程（进程优先级 %x）：", cls(CURRENT_PROCESS));
    for (struct thread *t = g_threads; t; t = t->next) {
        u64 tm[4] = { 0 };
        HANDLE h = OpenThread(0x840, 0, t->tid);
        if (!h) continue;
        GetThreadTimes(h, &tm[0], &tm[1], &tm[2], &tm[3]);
        u32 ms = (u32)((tm[2] + tm[3]) / 10000);
        if (ms - t->ms > 200) {
            LOG("  线程 %x 用了 %u 毫秒，系统调用 %u 次，优先级 %d，起点 %08x，eip=%08x %s", t->tid, ms - t->ms, t->ncall, prio(h), t->start, t->c.eip, t->busy ? t->busy->name : "");
            for (u32 p = t->c.r[ESP] & ~3u, k = 0, v; k < 10 && p < t->stack_hi && p - t->c.r[ESP] < 0x3000 && safe_read(p, &v); p += 4) { struct module *m; if (after_call(v) && (m = module_at(v))) { LOG("     %S+%x", m->name, v - (u32)m->base); k++; } }
        }
        t->ms = ms; t->ncall = 0;
        CloseHandle(h);
    }
    for (u32 k = 0; k < 16; k++) {
        struct native *b = 0;
        for (u32 j = 0; j < nnatives; j++) if (!b || natives[j]->calls - natives[j]->seen > b->calls - b->seen) b = natives[j];
        if (!b || b->calls - b->seen < 100) break;
        LOG("  调用 %u 次 %s!%s", b->calls - b->seen, b->dll, b->name);
        b->seen = b->calls;
    }
    for (u32 j = 0; j < nnatives; j++) natives[j]->seen = natives[j]->calls;
}
#endif
/* 没有进过 x86 代码的系统线程（线程池等）停在哪里 */
void dump_system_threads(void) {
    struct { u32 size, usage, tid, pid; s32 base, delta; u32 flags; } e = { .size = sizeof e };
    HANDLE k = GetModuleHandleW(L"kernel32.dll");
    HANDLE (*snap)(u32, u32) = (void *)GetProcAddress(k, "CreateToolhelp32Snapshot");
    BOOL (*step)(HANDLE, void *) = (void *)GetProcAddress(k, "Thread32First"), (*more)(HANDLE, void *) = (void *)GetProcAddress(k, "Thread32Next");
    HANDLE s = snap && step && more ? snap(4, 0) : INVALID_HANDLE;
    static struct arm_context x;
    for (BOOL ok = s != INVALID_HANDLE && step(s, &e); ok; ok = more(s, &e)) {
        struct thread *t = g_threads;
        while (t && t->tid != e.tid) t = t->next;
        if (e.pid != GetCurrentProcessId() || e.tid == GetCurrentThreadId() || t) continue;
        HANDLE h = OpenThread(0x1f, 0, e.tid);
        if (!h) continue;
        SuspendThread(h);
        memset(&x, 0, sizeof x); x.flags = 0x200003;
        u32 st = NtGetContextThread(h, &x);
        ResumeThread(h);
        CloseHandle(h);
        LOG("  系统线程 %x：pc=%08x lr=%08x sp=%08x r0-r3=%08x %08x %08x %08x（%x）", e.tid, x.pc, x.lr, x.sp, x.r[0], x.r[1], x.r[2], x.r[3], st);
        for (u32 a = x.sp & ~3u, n = 0, v; n < 12 && a - x.sp < 0x800 && safe_read(a, &v); a += 4) {
            struct memory_info mi;
            wchar name[260];
            if (v & 1 && v > 0x10000 && VirtualQuery((void *)v, &mi, sizeof mi) && mi.type == MEM_IMAGE && GetModuleFileNameW(mi.alloc_base, name, 260)) { LOG("     %S+%x", base_name(name), v - (u32)mi.alloc_base); n++; }
        }
    }
    if (s != INVALID_HANDLE) CloseHandle(s);
}
void dump_recent(void) {
    LOG("最近的系统调用（从旧到新）：");
    for (u32 k = 0; k < 64; k++) {
        u32 j = (nrecent + k) & 63;
        if (recent[j].name) LOG("  [%x] %s!%s(%08x %08x %08x %08x) = %08x <- %08x esp=%08x", recent[j].tid, recent[j].dll, recent[j].name, recent[j].a[0], recent[j].a[1], recent[j].a[2], recent[j].a[3], recent[j].ret, recent[j].caller, recent[j].sp);
    }
}

/* 程序崩溃时把现场存下来，没开日志也存：x86run.exe 旁边的“崩溃记录.txt”，那里写不了就放临时目录。
   只记位置、寄存器和程序文件里的固定字符串，不记堆和栈里的内容（可能有用户的数据） */
static const wchar *crash_open(void) {
    static wchar path[600];
    if (g_log) return g_launch.log;
    for (u32 k = 0; k < 2; k++) {
        if (k) { if (!GetTempPathW(300, path)) return 0; } else { wcpy(path, g_self, 520); path[base_name(path) - path] = 0; }
        wcat(path, L"崩溃记录.txt", ARRAY_SIZE(path));
        HANDLE f = CreateFileW(path, 4, 7, 0, 4, 0x80, 0);
        if (f != INVALID_HANDLE && GetFileSize(f, 0) > 1u << 20) { CloseHandle(f); f = CreateFileW(path, 0x40000000, 7, 0, 2, 0x80, 0); }
        if (f == INVALID_HANDLE) continue;
        u32 n;
        if (!GetFileSize(f, 0)) WriteFile(f, "\xef\xbb\xbf", 3, &n, 0);
        g_log = f;
        return path;
    }
    return 0;
}
/* a 前后的代码字节；和翻译好的是否一致 */
static void crash_code(const char *what, u32 a, u32 ran) {     /* ran：执行过的那条指令在哪里 */
    static const char hex[] = "0123456789abcdef";
    char b[3 * 48 + 2];
    u32 n = 0, w, st = code_check(ran);
    for (u32 p = a - 16; p != a + 32; p++) {
        b[n++] = p == a ? '>' : ' ';
        if (safe_read(p & ~3u, &w)) { w >>= (p & 3) * 8; b[n++] = hex[w >> 4 & 15]; b[n++] = hex[w & 15]; } else { b[n++] = '-'; b[n++] = '-'; }
    }
    b[n] = 0;
    LOG("%s %08x（页标志 %x，%s）：%s", what, a, g_page[a >> 12], !st ? "没有翻译" : st == 1 ? "翻译和内存一致" : "翻译已经过期", b);
}
static void crash_report(struct thread *t, const struct exception_record *r, const struct x86_context *x) {
    LOG("======== x86run %S 崩溃记录：%S ========", VERSION, base_name(g_launch.exe));
    LOG("异常 %08x，地址 %08x，参数 %u 个：%08x %08x", r->code, (u32)r->addr, r->nparams, r->params[0], r->params[1]);
    LOG("eax=%08x ecx=%08x edx=%08x ebx=%08x esp=%08x ebp=%08x esi=%08x edi=%08x", x->eax, x->ecx, x->edx, x->ebx, x->esp, x->ebp, x->esi, x->edi);
    crash_code("代码", (u32)r->addr, (u32)r->addr);
    if (r->code == STATUS_ACCESS_VIOLATION && r->nparams > 1) {
        struct memory_info mi;
        memset(&mi, 0, sizeof mi);
        VirtualQuery((void *)r->params[1], &mi, sizeof mi);
        LOG("数据地址 %08x：状态 %x 保护 %x 类型 %x，这一段 %08x 起 %x 字节，分配起点 %08x，页标志 %x", r->params[1], mi.state, mi.protect, mi.type, (u32)mi.base, mi.size, (u32)mi.alloc_base, g_page[r->params[1] >> 12]);
    }
    LOG("栈（* 是沿 ebp 链找到的，最可靠）：");
    u32 bp = x->ebp, v, next, ncode = 0;
    for (u32 p = x->esp & ~3u, k = 0; k < 160 && p >= t->stack_lo && p < t->stack_hi && safe_read(p, &v); p += 4) {
        struct module *m = module_at(v);
        int chain = p == bp + 4;
        if (chain && safe_read(bp, &next) && next > bp) bp = next;
        if (chain || after_call(v)) {
            if (m) LOG("  %c +%x  %S+%x", chain ? '*' : ' ', p - x->esp, m->name, v - (u32)m->base); else LOG("  %c +%x  动态代码 %08x", chain ? '*' : ' ', p - x->esp, v);
            if (!m && chain && ncode < 6) { ncode++; crash_code("      返回到", v, v - 1); }
            k++;
        } else if (m && p - x->esp < 0x200 && g_page[v >> 12] & PG_RO && !(g_page[v >> 12] & PG_X)) {
            char b[120];
            u32 n = 0, w;
            while (n < sizeof b - 1 && safe_read((v + n) & ~3u, &w) && (u8)((w >> ((v + n) & 3) * 8) - 32) < 95) { b[n] = (char)(w >> ((v + n) & 3) * 8); n++; }
            b[n] = 0;
            if (n >= 5) LOG("    +%x  字符串“%s”", p - x->esp, b);
        }
    }
    LOG("载入的库：");
    for (struct module *m = g_modules; m; m = m->next) LOG("  %08x-%08x %S", (u32)m->base, (u32)m->base + m->size, m->name);
    dump_threads(1);
    dump_recent();
}

/* a：第一个参数的地址 */
static void do_call(struct thread *t, struct native *n, u32 *a) {
    struct cpu *c = &t->c;
    struct teb *nt = cur_teb(), *g = (struct teb *)t->teb;
    if (UNLIKELY(n->missing)) die(ERROR_PROC_NOT_FOUND, "程序用到了 %s 里的 %s，这个系统没有这个函数。", n->dll, n->name);
    if (UNLIKELY(g_trace)) {
        u32 v[6] = { 0 };
        for (u32 k = 0; k < 6; k++) if (!safe_read((u32)&a[k], &v[k])) break;
        LOG("%s!%s(%08x %08x %08x %08x %08x %08x) <- %08x", n->dll, n->name, v[0], v[1], v[2], v[3], v[4], v[5], a[-1]);
    }
    u32 sig_if = n->iface;
    u32 keep[24];
    if (UNLIKELY(sig_if)) { u32 w = n->words < 24 ? n->words : 24; for (u32 k = 0; k < w; k++) keep[k] = a[k]; learn_in(n->sig, keep); }
    nt->last_error = g->last_error;
    u32 slot;
    {                                                      /* 一直记着，崩溃时才写得出来 */
        slot = nrecent++ & 63;
        recent[slot].dll = n->dll; recent[slot].name = n->name; recent[slot].tid = t->tid; recent[slot].caller = a[-1]; recent[slot].sp = (u32)(a - 1);
        for (u32 k = 0; k < 4; k++) recent[slot].a[k] = (u32)&a[k] < t->stack_hi ? a[k] : 0;
    }
    if (UNLIKELY(g_exiting)) exit_park();
    if (UNLIKELY(g_exiting) && n->name && n->words >= 1) {  /* 退出时，锁还在已经停掉的线程手里就不会再放开了：系统遇到这种情况直接结束进程 */
        if (!scmp(n->name, "EnterCriticalSection") || !scmp(n->name, "RtlEnterCriticalSection")) { if (!TryEnterCriticalSection((void *)a[0])) NtTerminateProcess(CURRENT_PROCESS, g_exit_code); LeaveCriticalSection((void *)a[0]); }
        else if (!scmp(n->name, "AcquireSRWLockExclusive") || !scmp(n->name, "AcquireSRWLockShared")) { if (!TryAcquireSRWLockExclusive((void *)a[0])) NtTerminateProcess(CURRENT_PROCESS, g_exit_code); ReleaseSRWLockExclusive((void *)a[0]); }
    }
    if (g_log && n->name && n->name[0] == 'M' && (!scmp(n->name, "MessageBoxA") || !scmp(n->name, "MessageBoxW") || !scmp(n->name, "MessageBoxExA") || !scmp(n->name, "MessageBoxExW")) && a[1]) {      /* 程序弹的提示是最好的线索，记进日志 */
        u32 v;
        if (safe_read(a[1], &v)) LOG(n->name[slen(n->name) - 1] == 'W' ? "弹出消息框：%S" : "弹出消息框：%s", a[1]);
    }
    const struct native *outer = t->busy;
    t->busy = n;
    u64 r = invoke(t, n, a);
    if (UNLIKELY(g_exiting)) exit_park();
    t->busy = outer;
    g->last_error = nt->last_error;
    c->r[EAX] = (u32)r; c->r[EDX] = (u32)(r >> 32);
    recent[slot].ret = (u32)r;
    if (UNLIKELY(sig_if)) learn_out(n->sig, keep, (u32)r);
    if (UNLIKELY(g_trace)) LOG("  %s = %08x（错误 %u）", n->name, (u32)r, g->last_error);
}

/* 客户栈已经退到 sp 以上：丢掉里层的系统代码栈，从外层接着跑 */
static void unwind_to(struct thread *t, u32 sp) {
    struct activation *a = t->act;
    while (a->up && sp >= a->hi) a = a->up;
    if (a == t->act) return;
    t->act = a;
    t->busy = NULL;
    guard_jump(a->guard_sp, R_RUN);
}

/* 不知道签名时，从调用处的代码猜参数个数。ret：返回地址 */
static u32 guess_words(u32 ret) {
    const struct block *b = call_block(ret);
    u32 n = 0, v, sub = 0, style = 0;
    /* GCC 把参数直接写进 [esp+N]，被调方清栈之后马上用 sub esp,N 补回来 */
    if (safe_read(ret, &v) && (v & 0xffff) == 0xec83 && !(v & 0x830000)) sub = v >> 18 & 0x1f;
    for (u32 k = 0; b && k < b->n; k++) {
        const struct insn *i = &b->i[k];
        if (i->op == OP_PUSH) { n++; style = 1; } else if (i->op == OP_POP && n) n--;
        else if (i->op == OP_MOV && i->mem && i->form != F_R_RM && i->base == ESP) style = 2;
    }
    if (style != 1) return sub;
    return n > 16 ? 16 : n;
}

#ifdef STATS
u32 g_stat_host;
#endif
void host_call(struct thread *t, u32 id) {
    struct cpu *c = &t->c;
#ifdef STATS
    g_stat_host++;
#endif
    if (LIKELY(id >= HC_FIRST)) {
        if (UNLIKELY(id - HC_FIRST >= nnatives)) { die(1, "内部错误：服务号 %x，地址 %08x", id, c->eip); }
        struct native *n = natives[id - HC_FIRST];
        u32 *a = (u32 *)(c->r[ESP] + 4);
#ifdef STATS
        n->calls++; t->ncall++;
#endif
        if (UNLIKELY(!n->sig && !n->over && !n->missing)) {
            u32 ret = ld32(c->r[ESP]), w = guess_words(ret);
            LOG("不知道 %s!%s 的参数个数，按 %u 个处理", n->dll, n->name, w);
            n->words = (u16)w;
            do_call(t, n, a);
            c->eip = ret; c->r[ESP] += 4 + 4 * w;
            return;
        }
        do_call(t, n, a);
        return;
    }
    switch (id) {
    case HC_CONTINUE: load_context(c, (const struct x86_context *)c->r[EAX]); unwind_to(t, c->r[ESP]); break;
    case HC_UNWOUND: unwind_to(t, c->r[EAX]); break;
    case HC_CAPTURE: t->in_guest = 1; save_context(c, (struct x86_context *)c->r[EAX]); t->in_guest = 0; break;      /* 写的是 x86 栈，可能正好用完 */
    case HC_TLSGET: c->r[EAX] = (u32)TlsGetValue(c->r[EAX]); ((struct teb *)t->teb)->last_error = cur_teb()->last_error; break;   /* 成功是 0，槽号不对是 87 */
    case HC_LOG: LOG("x86: %s", (const char *)c->r[EAX]); break;
    case HC_UNHANDLED: {
        struct exception_record *r = (struct exception_record *)c->r[EAX];
        struct x86_context *x = (struct x86_context *)c->r[EDX];
        struct module *m = module_at((u32)r->addr);
        const wchar *file = crash_open();
        crash_report(t, r, x);
        die(r->code, "程序出错并退出。\n异常 %08x，位置 %S+%x（%08x），数据地址 %08x\neax=%08x ecx=%08x edx=%08x ebx=%08x\nesp=%08x ebp=%08x esi=%08x edi=%08x\n详细记录：%S", r->code,
            m ? m->name : L"?", m ? (u32)r->addr - (u32)m->base : 0, (u32)r->addr, r->nparams > 1 ? r->params[1] : 0, x->eax, x->ecx, x->edx, x->ebx, x->esp, x->ebp, x->esi, x->edi, file ? file : L"没有存成");
    }
    default: die(1, "内部错误：服务号 %u", id);
    }
}

/* ---------------------------------------------------------------- 直接跳进系统代码（接口方法、自己解析导出表得到的地址） */
enum { NADDR = 4096 };
static struct { u32 addr; struct native *n; } byaddr[NADDR];

static struct native *native_by_export(u32 addr) {
    struct memory_info mi;
    if (!VirtualQuery((void *)addr, &mi, sizeof mi) || mi.type != MEM_IMAGE) return NULL;
    const u8 *b = mi.alloc_base;
    const struct nt_headers *h = (const struct nt_headers *)(b + ((const struct dos_header *)b)->lfanew);
    if (!h->dir[DIR_EXPORT].rva) return NULL;
    const struct export_dir *e = (const struct export_dir *)(b + h->dir[DIR_EXPORT].rva);
    const u32 *f = (const u32 *)(b + e->funcs), *nm = (const u32 *)(b + e->names);
    const u16 *o = (const u16 *)(b + e->ords);
    char dll[64], num[12];
    const char *s = (const char *)b + e->name;
    u32 k;
    for (k = 0; s[k] && k < 63; k++) dll[k] = (char)lower((u8)s[k]);
    dll[k] = 0;
    for (k = 0; k < e->nfuncs; k++) if (((u32)b + f[k]) == addr || ((u32)b + f[k]) == (addr | 1)) {
        for (u32 j = 0; j < e->nnames; j++) if (o[j] == k) {
            const char *name = (const char *)b + nm[j];
            const struct over *v = over_find(name);
            if (v) return native_new((void *)v->fn, v->sig, dll, name, 1);
            const char *sig = sig_find(dll, name);
            if (sig) return native_new((void *)(addr | 1), sig, dll, name, 0);
        }
        u32 v = k + e->base, d = 0;
        num[d++] = '#';
        for (u32 p = 10000; p; p /= 10) if (v >= p || p == 1) num[d++] = (char)('0' + v / p % 10);
        num[d] = 0;
        const char *sig = sig_find(dll, num);
        if (sig) return native_new((void *)(addr | 1), sig, dll, num, 0);
    }
    return NULL;
}

/* 从刚执行的调用指令找虚表下标：call [reg+disp]，或者前面有 mov reg,[x+disp] 的 call reg */
static s32 slot_hint(u32 ret) {
    const struct block *b = call_block(ret);
    if (!b || !b->n) return -1;
    const struct insn *i = &b->i[b->n - 1];
    if (i->op != OP_CALLI && i->op != OP_JMPI) return -1;
    if (i->mem) return i->base != NOREG && i->index == NOREG && !(i->disp & 3) && i->disp < 0x4000 ? (s32)(i->disp >> 2) : -1;
    for (s32 k = b->n - 2; k >= 0; k--) {
        const struct insn *j = &b->i[k];
        if (j->op == OP_MOV && j->form == F_R_RM && j->reg == i->rm) return j->mem && j->base != NOREG && j->index == NOREG && !(j->disp & 3) && j->disp < 0x4000 ? (s32)(j->disp >> 2) : -1;
    }
    return -1;
}
static const char *method_sig(u32 self, u32 target, s32 hint, u32 *iface, u32 *slot) {
    u32 vt, v;
    if (!self || self & 3 || !safe_read(self, &vt) || vt & 3) return NULL;
    u32 f = iface_of_vtable(vt), n = f ? iface_count_of(f) : 3;
    *iface = f;
    if (hint >= 0 && safe_read(vt + 4 * (u32)hint, &v) && ((v ^ target) & ~1u) == 0) {
        *slot = (u32)hint;
        if (!f && hint < 3) f = iface_by_iid((u32)"\0\0\0\0\0\0\0\0\xc0\0\0\0\0\0\0\x46");
        return f ? iface_method(f, (u32)hint) : NULL;
    }
    for (u32 k = 0; k < n; k++) if (safe_read(vt + 4 * k, &v) && ((v ^ target) & ~1u) == 0) {
        *slot = k;
        if (!f) f = iface_by_iid((u32)"\0\0\0\0\0\0\0\0\xc0\0\0\0\0\0\0\x46");
        return iface_method(f, k);
    }
    return NULL;
}

void direct_call(struct thread *t) {
    struct cpu *c = &t->c;
    u32 target = c->eip, esp = c->r[ESP], ret = ld32(esp), *a = (u32 *)(esp + 4), iface = 0, slot = 0, self = 0, h = (target >> 1) & (NADDR - 1);
    struct native *n = NULL, tmp;
    s32 hint = slot_hint(ret);
    u32 vt, moved[26];
    const char *sig = NULL;
    if (safe_read(c->r[ECX], &vt) && iface_this_in_ecx(iface_of_vtable(vt)) && (sig = method_sig(c->r[ECX], target, hint, &iface, &slot)) && slot >= 3) {
        moved[0] = ret; moved[1] = c->r[ECX];
        for (u32 k = 0; k < 24; k++) if (!safe_read((u32)&a[k], &moved[2 + k])) moved[2 + k] = 0;
        a = &moved[1];                                     /* 补成 this 在最前的样子 */
    } else {
        safe_read((u32)a, &self);
        sig = method_sig(self, target, hint, &iface, &slot);
    }
    if (!sig) {
        if (byaddr[h].addr == target) n = byaddr[h].n;
        else if ((n = native_by_export(target))) { byaddr[h].addr = 0; byaddr[h].n = n; __sync_synchronize(); byaddr[h].addr = target; }
    }
    if (!n) {
        memset(&tmp, 0, sizeof tmp);
        n = &tmp;
        n->fn = (void *)(target | 1); n->sig = sig; n->dll = iface_name(iface); n->name = "方法";
        parse(n);
        if (!sig) {
            n->words = (u16)guess_words(ret); n->pop = n->words * 4;
            LOG("不知道系统地址 %08x 的签名（对象 %08x 接口 %s 下标 %d，来自 %08x），按 %u 个参数处理", target, self, iface_name(iface), hint, ret, n->words);
        } else {
            over_fn f = iface ? com_fix(iface_name(iface), slot) : NULL;
            if (UNLIKELY(f != NULL)) { n->fn = (void *)f; n->over = 1; n->iface = 0; }
            if (g_trace) LOG("接口 %s 第 %u 个方法", iface_name(iface), slot);
        }
    }
    do_call(t, n, a);
    c->eip = ret;
    c->r[ESP] = esp + 4 + n->pop - (a == &moved[1] ? 4 : 0);
}

/* ---------------------------------------------------------------- 系统 -> x86 */
enum { FR_CORE = 20, FR_STACK = 24 };                      /* struct cbframe 里 r0-r3 和栈参数的位置（字） */
u64 guest_callback(u32 target, u32 *f) {
    struct thread *t = cur_thread();
    struct teb *nt = cur_teb();
    u32 args[20], n = 0, iface = 0, slot = 0, room = ((u32)nt->stack_base - (u32)&f[FR_CORE]) / 4;
    if (UNLIKELY(g_exiting)) exit_park();
    if (!t) {
        LOG("系统线程第一次进入 x86 代码 %08x", target);
        t = thread_new(0); tls_setup(t); modules_thread(t, DLL_THREAD_ATTACH); t->attached = 1;
    }
    ((struct teb *)t->teb)->last_error = nt->last_error;
    const char *sig = method_sig(f[FR_CORE], target, -1, &iface, &slot);
    if (!iface && iface_host_again(f[FR_CORE], target)) sig = method_sig(f[FR_CORE], target, -1, &iface, &slot);
    if (sig && iface) {                                    /* 接口方法：按签名把 ARM 的摆法换成 x86 的 */
        u32 nc = 0, ns = 0, sreg;
        u64 used = 0;
        for (const char *p = sig + 1; *p && *p != '>' && n < 18; p++) {
            if (*p == 'j') {
                nc = (nc + 1) & ~1u;
                if (nc < 4) { args[n] = f[FR_CORE + nc]; args[n + 1] = f[FR_CORE + nc + 1]; nc += 2; }
                else { ns = (ns + 1) & ~1u; args[n] = f[FR_STACK + ns]; args[n + 1] = f[FR_STACK + ns + 1]; ns += 2; }
                n += 2;
            } else if (*p == 'f') {
                for (sreg = 0; sreg < 16 && used >> sreg & 1; sreg++) ;
                if (sreg < 16) { args[n++] = f[sreg]; used |= 1ull << sreg; } else args[n++] = f[FR_STACK + ns++];
            } else if (*p == 'd') {
                for (sreg = 0; sreg < 16 && used >> sreg & 3; sreg += 2) ;
                if (sreg < 16) { args[n] = f[sreg]; args[n + 1] = f[sreg + 1]; used |= 3ull << sreg; }
                else { ns = (ns + 1) & ~1u; args[n] = f[FR_STACK + ns]; args[n + 1] = f[FR_STACK + ns + 1]; ns += 2; }
                n += 2;
            } else {
                args[n++] = nc < 4 ? f[FR_CORE + nc++] : f[FR_STACK + ns++];
                if (*p == 'I' || *p == 'O') p += 2;
            }
        }
        learn_in(sig, args);
    } else {
        sig = NULL;
        n = room < 16 ? room : 16;
        for (u32 k = 0; k < n; k++) args[k] = f[FR_CORE + k];
    }
    if (g_trace) LOG("系统回调 %08x(%08x %08x %08x %08x) %s", target, args[0], args[1], args[2], args[3], sig ? iface_name(iface) : "");
    u32 in_ecx = sig && slot >= 3 && iface_this_in_ecx(iface);
    if (in_ecx) t->c.r[ECX] = args[0];
    const struct native *outer = t->busy;
    t->busy = NULL;                                        /* 这段时间是在跑 x86 代码 */
    u64 r = guest_call(t, target, args + in_ecx, n - in_ecx);
    t->busy = outer;
    if (sig) {
        const char *e = sig;
        learn_out(sig, args, (u32)r);
        while (*e && *e != '>') e++;
        if (*e && (e[1] == 'F' || e[1] == 'D')) {
            u64 q = pop_double(&t->c);
            if (e[1] == 'D') memcpy(f, &q, 8); else { double d; float s; memcpy(&d, &q, 8); s = (float)d; memcpy(f, &s, 4); }
        }
    }
    nt->last_error = ((struct teb *)t->teb)->last_error;
    if (g_trace) LOG("  回调 %08x 返回 %08x", target, (u32)r);
    return r;
}

/* 系统函数里出的、系统自己没处理的异常：交给 x86 程序的处理函数。
 * 它们要是决定接手，会在里面直接跳走（unwind_to 丢掉这一段系统栈），不会回到这里。 */
s32 native_seh(struct exception_record *rec, void *frame, struct arm_context *ctx, void *dc) {
    if (rec->flags & 6) return 1;
    struct thread *t = cur_thread();
    if (!t) return 1;
    static u32 entry;
    if (!entry) entry = rt_proc("DispatchNative");
    struct cpu *c = &t->c;
    u32 esp = c->r[ESP], sp = esp - (u32)(sizeof(struct x86_context) + sizeof *rec);
    LOG("系统代码里的异常 %08x 地址 %08x 参数 %08x %08x", rec->code, (u32)rec->addr, rec->nparams > 0 ? rec->params[0] : 0, rec->nparams > 1 ? rec->params[1] : 0);
    t->in_guest = 0;
    struct x86_context *x = (struct x86_context *)(sp & ~15u);
    struct exception_record *r = (struct exception_record *)(x + 1);
    save_context(c, x);
    *r = *rec; r->next = 0;
    c->r[ESP] = (u32)x;
    u32 args[2] = { (u32)r, (u32)x };
    u32 v = (u32)guest_call(t, entry, args, 2);
    c->r[ESP] = esp;
    return v && !(rec->flags & 1) ? 0 : 1;
}
void lock_calls(int on) { if (on) AcquireSRWLockExclusive(&native_lock); else ReleaseSRWLockExclusive(&native_lock); }

/* 需要替换的系统函数：跟模块、线程、内存属性、处理器型号、启动进程有关的。 */
#include "x86run.h"

#define O(name) static u64 o_##name(struct thread *t, u32 *a)
#define W(k) ((wchar *)a[k])
#define A(k) ((char *)a[k])
#define P(k) ((void *)a[k])
#define P2(v) ((void *)(v))

/* ---------------------------------------------------------------- 模块 */
static u32 handle_of(const wchar *name) {
    if (!name) return (u32)g_exe->base;
    struct module *m = module_named(name);
    if (m) return (u32)m->base;
    wchar b[280];
    wcpy(b, base_name(name), 280);
    if (lower(b[0]) == 'm' && lower(b[1]) == 's' && lower(b[2]) == 'v' && lower(b[3]) == 'c') { SetLastError(ERROR_MOD_NOT_FOUND); return 0; }
    return (u32)GetModuleHandleW(name);
}
O(GetModuleHandleW) { return handle_of(W(0)); }
O(GetModuleHandleA) { wchar w[520]; if (!a[0]) return (u32)g_exe->base; widen(w, A(0), 520); return handle_of(w); }
static u64 handle_ex(u32 fl, const wchar *w, u32 addr, u32 *out) {
    u32 h;
    struct module *m;
    if (fl & 4) { m = module_at(addr); if (m) h = (u32)m->base; else return (u64)GetModuleHandleExW(fl, (const wchar *)addr, (HANDLE *)out); }
    else h = handle_of(w);
    *out = h;
    if (h && !(fl & 2) && (m = module_at(h)) && m->refs > 0) { if (fl & 1) m->refs = -1; else m->refs++; }
    return h != 0;
}
O(GetModuleHandleExW) { return handle_ex(a[0], W(1), a[1], P(2)); }
O(GetModuleHandleExA) { wchar w[520]; if (!(a[0] & 4) && a[1]) widen(w, A(1), 520); return handle_ex(a[0], a[1] ? w : 0, a[1], P(2)); }
static u32 file_name(u32 h, wchar *w) {
    struct module *m = h ? module_at(h) : g_exe;
    if (m) { wcpy(w, m->path, 520); return wlen(w); }
    return GetModuleFileNameW((HANDLE)h, w, 520);
}
O(GetModuleFileNameW) {
    wchar w[520];
    u32 n = file_name(a[0], w);
    if (!n || !a[2]) return 0;
    wcpy(W(1), w, a[2]);
    if (n >= a[2]) { SetLastError(ERROR_INSUFFICIENT_BUFFER); return a[2]; }
    SetLastError(0);
    return n;
}
O(GetModuleFileNameA) {
    wchar w[520];
    char s[1100];
    if (!file_name(a[0], w) || !a[2]) return 0;
    narrow(s, w, sizeof s);
    u32 n = slen(s), k;
    for (k = 0; k < n && k + 1 < a[2]; k++) A(1)[k] = s[k];
    A(1)[k] = 0;
    if (n >= a[2]) { SetLastError(ERROR_INSUFFICIENT_BUFFER); return a[2]; }
    SetLastError(0);
    return n;
}
static u32 do_load(struct thread *t, const wchar *w, u32 fl) {
    if (fl & 0x62) return (u32)LoadLibraryExW(w, 0, fl);   /* 只当数据 */
    u32 h = load_dll(w, NULL, fl & 0x1f08);
    u32 e = GetLastError();
    LOG("LoadLibrary(%S) = %08x（%u）", w, h, h ? 0 : e);
    if (h && !run_dll_inits(t, h)) { struct module *m = module_at(h); if (m) module_release(m); SetLastError(ERROR_DLL_INIT_FAILED); return 0; }
    if (!h) SetLastError(e);
    return h;
}
O(LoadLibraryW) { return do_load(t, W(0), 0); }
O(LoadLibraryA) { wchar w[520]; widen(w, A(0), 520); return do_load(t, w, 0); }
O(LoadLibraryExW) { return do_load(t, W(0), a[2]); }
O(LoadLibraryExA) { wchar w[520]; widen(w, A(0), 520); return do_load(t, w, a[2]); }
O(FreeLibrary) { struct module *m = module_at(a[0]); if (m) { module_release(m); return 1; } return (u64)FreeLibrary(P(0)); }
O(DisableThreadLibraryCalls) { struct module *m = module_at(a[0]); if (m) m->quiet = 1; return 1; }
O(GetProcAddress) {
    u32 r = get_proc(a[0] ? a[0] : (u32)g_exe->base, A(1));
    if (g_log) { if (a[1] < 65536) LOG("GetProcAddress(%08x, #%u) = %08x", a[0], a[1], r); else LOG("GetProcAddress(%08x, %s) = %08x", a[0], A(1), r); }
    return r;
}
O(LdrLoadDll) {
    struct unicode_string *s = P(2);
    wchar w[520];
    u32 n = s->len / 2 < 519 ? s->len / 2 : 519;
    memcpy(w, s->s, n * 2); w[n] = 0;
    u32 h = do_load(t, w, 0);
    *(u32 *)P(3) = h;
    return h ? 0 : 0xc0000135;
}
O(LdrGetDllHandle) {
    struct unicode_string *s = P(2);
    wchar w[520];
    u32 n = s->len / 2 < 519 ? s->len / 2 : 519;
    memcpy(w, s->s, n * 2); w[n] = 0;
    u32 h = handle_of(w);
    *(u32 *)P(3) = h;
    return h ? 0 : 0xc0000135;
}
O(LdrGetProcedureAddress) {
    struct { u16 len, max; char *s; } *s = P(1);
    char n[256];
    if (s) { u32 k = s->len < 255 ? s->len : 255; memcpy(n, s->s, k); n[k] = 0; }
    u32 r = get_proc(a[0], s ? n : (const char *)a[2]);
    *(u32 *)P(3) = r;
    return r ? 0 : 0xc0000139;
}
O(RtlPcToFileHeader) {
    struct module *m = module_at(a[0]);
    struct memory_info mi;
    u32 b = m ? (u32)m->base : 0;
    if (!m && VirtualQuery(P(0), &mi, sizeof mi) && mi.type == MEM_IMAGE) b = (u32)mi.alloc_base;
    *(u32 *)P(1) = b;
    return b;
}

/* ---------------------------------------------------------------- 线程 */
struct start { u32 fn, param, size; };
static u32 thread_main(void *arg) {
    struct start s = *(struct start *)arg;
    release(arg);
    struct thread *t = thread_new(s.size);
    t->start = s.fn; t->param = s.param;
    tls_setup(t);
    modules_thread(t, DLL_THREAD_ATTACH);
    LOG("线程开始 %08x(%08x) 栈 %08x-%08x", s.fn, s.param, t->stack_lo, t->stack_hi);
    u32 r = (u32)guest_call(t, s.fn, &s.param, 1);
    modules_thread(t, DLL_THREAD_DETACH);
    thread_retire(t);
    LOG("线程结束，返回 %u", r);
    return r;
}
static HANDLE new_thread(void *sa, u32 size, u32 fn, u32 param, u32 flags, u32 *tid) {
    struct start *s = alloc(sizeof *s);
    s->fn = fn; s->param = param; s->size = size;
    HANDLE h = CreateThread(sa, 0x100000, thread_main, s, (flags & 4) | 0x10000, tid);
    if (!h) release(s);
    return h;
}
/* ---------------------------------------------------------------- 放声音的线程
   真电脑上，界面忙的时候放音乐的线程在别的核心上照常跑。这里一个进程的 x86 线程共用一个核心（见 pin_thread），
   Windows 又偏向前台窗口的线程，窗口一到前台，往声卡送数据的线程就轮不上，声音断断续续。
   所以谁往声卡写数据，就给谁最高的普通优先级，它做完一小段就去等，占不了多少时间。
   三种情况不提或者放回去：自己有可见窗口的线程；占用太多处理器的（当时放回去，几秒后再试）；两秒没再写数据的。
   程序看到的仍然是它自己设的优先级 */
enum { AUDIO_NO, AUDIO_UP, AUDIO_REST, AUDIO_PRIO = 15 };
static u32 audio_watching;
static u32 thread_ms(HANDLE h) { u64 tm[4] = { 0 }; GetThreadTimes(h, &tm[0], &tm[1], &tm[2], &tm[3]); return (u32)((tm[2] + tm[3]) / 10000); }
static void audio_check(struct thread *t) {
    if (!t->audio) return;
    u32 now = GetTickCount(), span = now - t->audio_from, quiet = now - t->audio_last > 2000 && (s32)(now - t->audio_last) > 0;
    if (!quiet && span < 4000) return;
    HANDLE h = OpenThread(0x60, 0, t->tid);                /* 读写线程信息 */
    if (!h) return;
    u32 ms = thread_ms(h), busy = (ms - t->audio_used) * 100 / (span ? span : 1);
    if (quiet) { if (t->audio == AUDIO_UP) SetThreadPriority(h, t->prio); t->audio = AUDIO_NO; }
    else if (t->audio == AUDIO_REST) { SetThreadPriority(h, AUDIO_PRIO); t->audio = AUDIO_UP; }
    else if (busy > 70) { SetThreadPriority(h, t->prio); t->audio = AUDIO_REST; LOG("放声音的线程 %x 用了处理器的 %u%%，先放回原来的优先级", t->tid, busy); }
    t->audio_from = now; t->audio_used = ms;
    CloseHandle(h);
}
static u32 audio_live;
static void audio_count(struct thread *t) { audio_live += t->audio != AUDIO_NO; }
static u32 audio_watch(void *p) {
    for (u32 idle = 0;;) {
        Sleep(500);
        each_thread(audio_check);
        audio_live = 0; each_thread(audio_count);
        if (audio_live) { idle = 0; continue; }
        if (++idle < 20) continue;
        audio_watching = 0; __sync_synchronize();          /* 不留着，免得程序的线程都结束了进程还在 */
        audio_live = 0; each_thread(audio_count);
        if (!audio_live || __sync_lock_test_and_set(&audio_watching, 1)) return 0;
        idle = 0;
    }
}
static BOOL one_window(HANDLE w, u32 *found) {
    static BOOL (*vis)(HANDLE);
    if (!vis) vis = (void *)GetProcAddress(GetModuleHandleW(L"user32.dll"), "IsWindowVisible");
    if (vis && vis(w)) *found = 1;
    return !*found;
}
static u32 has_window(void) {
    HANDLE u = GetModuleHandleW(L"user32.dll");
    BOOL (*each)(u32, BOOL (*)(HANDLE, u32 *), u32 *) = u ? (void *)GetProcAddress(u, "EnumThreadWindows") : 0;
    u32 found = 0;
    if (each) each(GetCurrentThreadId(), one_window, &found);
    return found;
}
static void audio_thread(struct thread *t) {               /* 当前线程正要往声卡写数据 */
    u32 now = GetTickCount(), gap = now - t->audio_last;
    if (t->audio && gap > t->audio_gap) t->audio_gap = gap;
    t->audio_last = now;
    if (t->audio || g_launch.smp || has_window()) return;
    s32 p = GetThreadPriority(CURRENT_THREAD);
    if (p >= AUDIO_PRIO) return;                           /* 程序自己已经设到最高 */
    if (!__sync_lock_test_and_set(&audio_watching, 1)) {
        HANDLE h = CreateThread(0, 0x10000, audio_watch, 0, 0x10000, 0);
        if (!h) { audio_watching = 0; return; }
        CloseHandle(h);
    }
    t->prio = p; t->audio_from = now; t->audio_used = thread_ms(CURRENT_THREAD);
    SetThreadPriority(CURRENT_THREAD, AUDIO_PRIO);
    __sync_synchronize();
    t->audio = AUDIO_UP;
    LOG("线程 %x 在放声音，优先级 %d 提到 %d", t->tid, p, AUDIO_PRIO);
}
static struct thread *audio_of(struct thread *t, u32 h) {
    if (!audio_watching) return 0;
    u32 id = P2(h) == CURRENT_THREAD ? t->tid : GetThreadId(P2(h));
    for (struct thread *o = g_threads; o; o = o->next) if (o->tid == id) return o->audio == AUDIO_UP ? o : 0;
    return 0;
}
O(SetThreadPriority) {
    struct thread *o = (s32)a[1] >= -15 && (s32)a[1] <= 15 ? audio_of(t, a[0]) : 0;
    if (o) { o->prio = (s32)a[1]; return 1; }
    return SetThreadPriority(P(0), (s32)a[1]);
}
O(GetThreadPriority) { struct thread *o = audio_of(t, a[0]); return (u32)(o ? o->prio : GetThreadPriority(P(0))); }
/* 只让一下（0 毫秒）轮不到优先级低的线程。提过优先级的线程要是这样等别的线程放锁，会一直等下去 */
O(Sleep) { Sleep(!a[0] && t->audio == AUDIO_UP ? 1 : a[0]); return 0; }
O(SwitchToThread) { if (t->audio == AUDIO_UP) { Sleep(1); return 1; } return SwitchToThread(); }
O(waveOutWrite) {
    static u32 (*fn)(u32, u32, u32);
    if (!fn) fn = (void *)GetProcAddress(LoadLibraryExW(L"winmm.dll", 0, 0), "waveOutWrite");
    audio_thread(t);
    return fn(a[0], a[1], a[2]);
}
O(ds_lock) {                                               /* IDirectSoundBuffer::Lock */
    audio_thread(t);
    return ((u32 (*)(u32, u32, u32, u32, u32, u32, u32, u32))(t->c.eip | 1))(a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]);
}
O(render_buffer) {                                         /* IAudioRenderClient::GetBuffer */
    audio_thread(t);
    return ((u32 (*)(u32, u32, u32))(t->c.eip | 1))(a[0], a[1], a[2]);
}
/* 系统的 RtlQueueWorkItem 会查回调属于哪个登记过的模块，查不到（x86 模块就是）时什么也不做，却返回成功。交给它一个自己的函数转一道 */
struct work { u32 (*fn)(u32); u32 param; };
static u32 work_item(void *p) {
    struct work w = *(struct work *)p;
    release(p);
    return w.fn(w.param);                                  /* x86 地址：和别的系统回调一样从异常处转进来 */
}
static u32 queue_work(const wchar *dll, const char *name, u32 *a) {
    u32 (*q)(void *, void *, u32) = (void *)GetProcAddress(GetModuleHandleW(dll), name);
    struct work *w = alloc(sizeof *w);
    w->fn = P(0); w->param = a[1];
    return q(work_item, w, a[2]);
}
O(QueueUserWorkItem) { return queue_work(L"kernel32.dll", "QueueUserWorkItem", a); }
O(RtlQueueWorkItem) { return queue_work(L"ntdll.dll", "RtlQueueWorkItem", a); }
O(CreateThread) { return (u32)new_thread(P(0), a[1], a[2], a[3], a[4], P(5)); }
O(CreateRemoteThread) { if (GetProcessId(P(0)) != GetCurrentProcessId()) { SetLastError(ERROR_ACCESS_DENIED); return 0; } return (u32)new_thread(P(1), a[2], a[3], a[4], a[5], P(6)); }
O(ExitThread) { modules_thread(t, DLL_THREAD_DETACH); thread_retire(t); ExitThread(a[0]); }
O(FreeLibraryAndExitThread) { struct module *m = module_at(a[0]); if (m) module_release(m); return o_ExitThread(t, a + 1); }
/* 收尾之前先让别的 x86 线程停下，不然它们还在用已经清掉的东西（系统也是先停线程再收尾）。
 * 不能用 NtTerminateProcess(0) 一次全停：有的线程正在系统装载器的中间，停掉后系统自己的 ExitProcess 会一直等它。
 * 所以只停掉正在跑 x86 代码的；在系统函数里的让它走完，回到 x86 之前由 exit_park 拦住。最后的清场交给系统。
 * 停之前把自己的几把锁和进程堆都拿到手，保证没有哪把锁留在被停掉的线程手里。 */
u32 g_exiting, g_exit_code;
void exit_park(void) { while (g_exiting != GetCurrentThreadId()) Sleep(~0u); }
static void stop_others(u32 code) {
    struct arm_context *x = alloc(sizeof *x + 16);
    struct arm_context *ctx = (struct arm_context *)(((u32)x + 15) & ~15u);
    lock_loader(1); lock_code(1); lock_calls(1); lock_com(1); lock_log(1);
    HeapLock(GetProcessHeap());
    g_exit_code = code;
    g_exiting = GetCurrentThreadId();
    for (struct thread *o = g_threads; o; o = o->next) {
        HANDLE h = o->tid == g_exiting ? 0 : OpenThread(0x1f, 0, o->tid);      /* 终止、挂起、读写上下文 */
        if (!h) continue;
        if (SuspendThread(h) != ~0u) {
            ctx->flags = 0x200001;
            NtGetContextThread(h, ctx);                    /* 挂起是异步的，读一次上下文保证它真的停了 */
            if (o->busy) ResumeThread(h); else TerminateThread(h, code);
        }
        CloseHandle(h);
    }
    HeapUnlock(GetProcessHeap());
    lock_log(0); lock_com(0); lock_calls(0); lock_code(0); lock_loader(0);
}
O(ExitProcess) {
    LOG("ExitProcess(%u)", a[0]);
    if (g_exiting) ExitProcess(a[0]);                      /* 收尾过程中又调用了一次 */
    stop_others(a[0]);
    modules_detach(t);
    ExitProcess(a[0]);
}
O(RtlDllShutdownInProgress) { return g_exiting || RtlDllShutdownInProgress(); }
O(TlsAlloc) { u32 k = TlsAlloc(); if (k < 64) tls_clear(k); return k; }
O(TlsSetValue) { if (a[0] == g_tls) return 0; if (a[0] < 64) ((u32 *)(t->teb + TEB_TLS_SLOTS))[a[0]] = a[1]; return (u64)TlsSetValue(a[0], P(1)); }
O(GetThreadContext) {
    u32 id = GetThreadId(P(0));
    struct x86_context *x = P(1), tmp;
    for (struct thread *o = g_threads; o; o = o->next) if (o->tid == id) {
        u32 f = x->flags;
        save_context(&o->c, &tmp);
        if (o == t) { tmp.eip = a[-1]; tmp.esp = (u32)(a + 2); }
        memcpy(x, &tmp, (f & 0x20) == 0x20 ? sizeof tmp : sizeof tmp - 512);
        x->flags = f;
        return 1;
    }
    SetLastError(ERROR_INVALID_PARAMETER);
    return 0;
}
O(SetThreadContext) {
    u32 id = GetThreadId(P(0));
    for (struct thread *o = g_threads; o; o = o->next) if (o->tid == id && o != t) { load_context(&o->c, P(1)); return 1; }
    SetLastError(ERROR_INVALID_PARAMETER);
    return 0;
}

/* ---------------------------------------------------------------- 内存 */
static u32 strip(u32 p) { return p & 0xf0 ? (p & ~0xf0u) | (p & 0x30 ? PAGE_READONLY : p & 0x40 ? PAGE_READWRITE : PAGE_WRITECOPY) : p; }
static void mark(u32 addr, u32 size, u32 prot) {
    if (!size) return;
    for (u32 p = addr >> 12, e = (addr + size - 1) >> 12; p <= e; p++) { g_page[p] = (u8)((g_page[p] & ~(PG_X | PG_VERIFY | PG_NATIVE | PG_RO)) | PG_GUEST | (prot & 0xf0 ? PG_X : 0) | (prot & 0xcc ? 0 : PG_RO)); g_page_hits[p] = 0; }
}
static int self_process(u32 h) { return h == ~0u || GetProcessId((HANDLE)h) == GetCurrentProcessId(); }
static u32 v_alloc(u32 addr, u32 size, u32 type, u32 prot) {
    code_hold(1);
    if (addr && type & (MEM_COMMIT | 0x80000)) code_drop(addr, size, 0);
    u32 r = (u32)VirtualAlloc((void *)addr, size, type & ~0x20000000u, strip(prot));
    if (r && !addr && type & MEM_COMMIT) code_drop(r, size, 1);        /* 这段地址以前可能是系统释放的堆，里面有过代码 */
    if (r && type & MEM_COMMIT) mark(addr ? addr : r, size, prot);
    code_hold(0);
    return r;
}
O(VirtualAlloc) { return v_alloc(a[0], a[1], a[2], a[3]); }
O(VirtualAllocEx) { if (self_process(a[0])) return v_alloc(a[1], a[2], a[3], a[4]); return (u32)VirtualAllocEx(P(0), P(1), a[2], a[3], a[4]); }
static u32 v_free(u32 addr, u32 size, u32 type) {
    struct memory_info mi;
    u32 n = size, p = addr;
    if (!n) while (VirtualQuery((void *)p, &mi, sizeof mi) && (u32)mi.alloc_base == addr) { p += mi.size; n = p - addr; }
    code_hold(1);
    if (n) { code_drop(addr, n, 0); for (u32 q = addr >> 12, e = (addr + n - 1) >> 12; q <= e; q++) g_page[q] = 0; }
    u32 r = (u32)VirtualFree((void *)addr, size, type);
    code_hold(0);
    return r;
}
O(VirtualFree) { return v_free(a[0], a[1], a[2]); }
O(VirtualFreeEx) { if (self_process(a[0])) return v_free(a[1], a[2], a[3]); return (u32)VirtualFreeEx(P(0), P(1), a[2], a[3]); }
static u32 widen_prot(u32 addr, u32 p) {
    u8 g = g_page[addr >> 12];
    if (g & PG_WP) p = (p & ~2u) | (g & PG_WC ? PAGE_WRITECOPY : PAGE_READWRITE);
    if (g & PG_X) p = p & 2 ? PAGE_EXECUTE_READ : p & 4 ? PAGE_EXECUTE_READWRITE : p & 8 ? PAGE_EXECUTE_WRITECOPY : p;
    return p;
}
static u32 v_protect(u32 addr, u32 size, u32 prot, u32 *old) {
    u32 o, was = 0;
    if (!size) { SetLastError(ERROR_INVALID_PARAMETER); return 0; }
    code_hold(1);
    code_drop(addr, size, 0);
    if (!VirtualProtect((void *)addr, size, strip(prot), &o) && (strip(prot) != PAGE_READWRITE || !VirtualProtect((void *)addr, size, PAGE_WRITECOPY, &o))) { code_hold(0); return 0; }    /* 共享映射的库只能写时复制 */
    was = widen_prot(addr, o);
    mark(addr, size, prot);
    code_hold(0);
    LOG("VirtualProtect(%08x, %x, %x) 原来 %x", addr, size, prot, was);
    if (old) *old = was;
    return 1;
}
O(VirtualProtect) { return v_protect(a[0], a[1], a[2], P(3)); }
O(VirtualProtectEx) { if (self_process(a[0])) return v_protect(a[1], a[2], a[3], P(4)); return (u32)VirtualProtectEx(P(0), P(1), a[2], a[3], P(4)); }
static u32 v_query(u32 addr, struct memory_info *m, u32 n) {
    struct memory_info x;
    if (n < sizeof *m || !VirtualQuery((void *)addr, m, sizeof *m)) return 0;
    if (m->state != MEM_COMMIT) return sizeof *m;
    /* 系统看到的保护和 x86 程序设的不一样（去掉了可执行，代码页临时只读），所以分段要按后者重新划 */
    u32 p = (u32)m->base >> 12, end = p + (m->size >> 12), sys = m->protect, prot = widen_prot(p << 12, sys), q = p;
    for (;;) {
        while (q < end && widen_prot(q << 12, sys) == prot) q++;
        if (q < end || q >= 0xfffff || !VirtualQuery((void *)(q << 12), &x, sizeof x) || x.alloc_base != m->alloc_base || x.state != m->state) break;
        end = q + (x.size >> 12);
        sys = x.protect;
    }
    m->protect = prot;
    m->size = (q - p) << 12;
    if (module_at(addr)) m->type = MEM_IMAGE;
    return sizeof *m;
}
O(VirtualQuery) { return v_query(a[0], P(1), a[2]); }
O(VirtualQueryEx) { if (self_process(a[0])) return v_query(a[1], P(2), a[3]); return VirtualQueryEx(P(0), P(1), P(2), a[3]); }
O(HeapCreate) { return (u32)HeapCreate(a[0] & ~0x40000u, a[1], a[2]); }
O(MapViewOfFile) { return (u32)MapViewOfFileEx(P(0), a[1] & ~0x20u, a[2], a[3], a[4], 0); }
O(MapViewOfFileEx) { return (u32)MapViewOfFileEx(P(0), a[1] & ~0x20u, a[2], a[3], a[4], P(5)); }
O(FlushInstructionCache) { if (self_process(a[0]) && a[1]) code_invalidate(a[1], a[2]); return 1; }

/* ---------------------------------------------------------------- 处理器和系统信息 */
/* x86 的内存读写没有加屏障，所以一个进程里跑 x86 代码的线程都固定在同一个核上，彼此看到的先后顺序就和 x86 一样。
   不同进程轮流分到不同的核：多进程程序（浏览器内核之类）才用得上多核。进程之间靠管道、事件等系统对象同步，那些自带屏障 */
void pin_thread(void) {
    static u32 mine;
    if (g_launch.smp) return;
    if (!mine) {
        u32 pm = 1, sm = 1, n = 0, k = 0;
        GetProcessAffinityMask(CURRENT_PROCESS, &pm, &sm);
        for (u32 b = pm; b; b &= b - 1) n++;
        if (n > 1) {
            HANDLE h = CreateFileMappingW(INVALID_HANDLE, 0, PAGE_READWRITE, 0, 4096, L"Local\\x86run-core");      /* 不关：最后一个进程退出后重新从头数 */
            u32 *v = h ? MapViewOfFileEx(h, 2, 0, 0, 0, 0) : 0;
            /* 从第二个核开始，第一个核留到最后：设备中断大多在它上面处理，别和程序的主进程挤在一起 */
            for (k = v ? (__sync_fetch_and_add(v, 1) + 1) % n : 1; k; k--) pm &= pm - 1;
        }
        mine = pm & -pm;
        LOG("固定在核心 %x（可用的有 %u 个）", mine, n);
    }
    SetThreadAffinityMask(CURRENT_THREAD, mine);
}
/* 程序看到的是只有一个核的电脑，自己改不了 */
O(SetThreadAffinityMask) { return g_launch.smp ? SetThreadAffinityMask(P(0), a[1]) : a[1] & 1; }
O(SetProcessAffinityMask) { return g_launch.smp ? SetProcessAffinityMask(P(0), a[1]) : a[1] & 1; }
O(GetProcessAffinityMask) {
    if (g_launch.smp) return GetProcessAffinityMask(P(0), P(1), P(2));
    *(u32 *)P(1) = *(u32 *)P(2) = 1;
    return 1;
}
O(SetThreadGroupAffinity) { u32 *old = P(2); if (old) { old[0] = 1; old[1] = old[2] = 0; } return 1; }
O(GetThreadGroupAffinity) { u32 *old = P(1); old[0] = 1; old[1] = old[2] = 0; return 1; }
O(GetCurrentProcessorNumber) { return g_launch.smp ? GetCurrentProcessorNumber() : 0; }
O(GetCurrentProcessorNumberEx) { *(u32 *)P(0) = g_launch.smp ? GetCurrentProcessorNumber() << 16 : 0; return 0; }
O(GetActiveProcessorCount) { struct system_info s; GetSystemInfo(&s); return g_launch.smp ? s.count : 1; }
O(GetSystemInfo) {
    struct system_info *s = P(0);
    GetSystemInfo(s);
    s->arch = 0; s->type = 586; s->level = 6; s->rev = 0x0f0b;
    if (!g_launch.smp) { s->count = 1; s->mask = 1; }
    return 0;
}
O(IsWow64Process) { if (a[1]) *(u32 *)P(1) = 0; return 1; }
O(IsProcessorFeaturePresent) { return a[0] < 32 ? 0x0000254c >> a[0] & 1 : 0; }     /* CMPXCHG8B MMX SSE RDTSC SSE2 SSE3 */

O(GetEnabledXStateFeatures) { return 3; }                 /* x87 和 SSE */
O(SetXStateFeaturesMask) { return !(a[2] | a[3]); }
O(LocateXStateFeature) { return 0; }

/* ---------------------------------------------------------------- 启动进程 */
/* 从命令行里取出程序路径，按 CreateProcess 的规则逐个空格试 */
static int find_exe(const wchar *app, const wchar *cmd, wchar *out) {
    if (app) { GetFullPathNameW(app, 520, out, 0); return GetFileAttributesW(out) != ~0u; }
    wchar tok[520];
    if (!cmd) return 0;
    while (*cmd == ' ') cmd++;
    if (*cmd == '"') { u32 n = 0; for (cmd++; *cmd && *cmd != '"' && n < 519; cmd++) tok[n++] = *cmd; tok[n] = 0; return SearchPathW(0, tok, L".exe", 520, out, 0) != 0; }
    for (u32 n = 0; n < 519; n++) {
        if (cmd[n] == ' ' || !cmd[n]) { tok[n] = 0; if (SearchPathW(0, tok, L".exe", 520, out, 0) && !(GetFileAttributesW(out) & 16)) return 1; if (!cmd[n]) return 0; }
        tok[n] = cmd[n];
    }
    return 0;
}
static u32 create(const wchar *app, wchar *cmd, void *psa, void *tsa, u32 inh, u32 fl, void *env, const wchar *cwd, struct startup_info *si, struct process_info *pi) {
    wchar path[520];
    u32 net = 0;
    int found = find_exe(app, cmd, path);
    u32 mc = found ? pe_machine(path, 0, &net) : 0;
    LOG("CreateProcess(%S, %S) -> %S 机器类型 %x", app ? app : L"", cmd ? cmd : L"", found ? path : L"?", mc);
    if (mc == 0x14c && !net) return (u32)launch(path, cmd, psa, tsa, (BOOL)inh, fl, env, cwd, si, pi);
    return (u32)CreateProcessW(app, cmd, psa, tsa, (BOOL)inh, fl, env, cwd, si, pi);
}
O(CreateProcessW) {
    wchar *cmd = a[1] ? alloc((wlen(W(1)) + 1) * 2 + 1024) : 0;
    if (cmd) wcpy(cmd, W(1), wlen(W(1)) + 1);
    u32 r = create(W(0), cmd, P(2), P(3), a[4], a[5], P(6), W(7), P(8), P(9));
    release(cmd);
    return r;
}
O(CreateProcessA) {
    wchar app[520], cwd[520], title[260];
    wchar *cmd = 0;
    struct startup_info si;
    if (a[0]) widen(app, A(0), 520);
    if (a[7]) widen(cwd, A(7), 520);
    if (a[1]) { u32 n = slen(A(1)) + 1; cmd = alloc(n * 2 + 1024); widen(cmd, A(1), n); }
    memcpy(&si, P(8), sizeof si);
    si.desktop = 0;
    if (si.title) { widen(title, (const char *)si.title, 260); si.title = title; }
    u32 r = create(a[0] ? app : 0, cmd, P(2), P(3), a[4], a[5], P(6), a[7] ? cwd : 0, &si, P(9));
    release(cmd);
    return r;
}
O(WinExec) {
    u32 n = slen(A(0)) + 1;
    wchar *cmd = alloc(n * 2 + 1024);
    struct startup_info si;
    struct process_info pi;
    widen(cmd, A(0), n);
    memset(&si, 0, sizeof si);
    si.cb = sizeof si; si.flags = 1; si.show = (u16)a[1];
    u32 r = create(0, cmd, 0, 0, 0, 0, 0, 0, &si, &pi);
    release(cmd);
    if (!r) return GetLastError() == ERROR_BAD_EXE_FORMAT ? 11 : 2;
    CloseHandle(pi.process); CloseHandle(pi.thread);
    return 33;
}
struct shell_info { u32 cb, mask; HANDLE hwnd; const wchar *verb, *file, *params, *dir; u32 show; HANDLE inst; void *idl; const wchar *cls; HANDLE key; u32 hot; HANDLE mon, process; };
/* 返回 0：不归这里管，1：运行了，2：要管理员权限但用户没同意（错误码已设好） */
static u32 shell_exe(const wchar *verb, const wchar *file, const wchar *params, const wchar *dir, u32 show, HANDLE *process) {
    wchar path[520];
    if (!file || (verb && *verb && wicmp(verb, L"open") && wicmp(verb, L"runas"))) return 0;
    if (!SearchPathW(dir && *dir ? dir : 0, file, L".exe", 520, path, 0) && !SearchPathW(0, file, L".exe", 520, path, 0)) return 0;
    u32 net = 0;
    if (pe_machine(path, 0, &net) != 0x14c || net) return 0;
    if (((verb && !wicmp(verb, L"runas")) || needs_admin(path)) && !is_admin()) return run_as_admin(path, params, dir, show, process) ? 1 : 2;
    u32 n = wlen(path) + (params ? wlen(params) : 0) + 8;
    wchar *cmd = alloc(n * 2);
    wcpy(cmd, L"\"", n); wcat(cmd, path, n); wcat(cmd, L"\"", n);
    if (params && *params) { wcat(cmd, L" ", n); wcat(cmd, params, n); }
    struct startup_info si;
    struct process_info pi;
    memset(&si, 0, sizeof si);
    si.cb = sizeof si; si.flags = 1; si.show = (u16)show;
    u32 r = (u32)launch(path, cmd, 0, 0, 0, 0, 0, dir && *dir ? dir : 0, &si, &pi);
    release(cmd);
    if (!r) return 0;
    CloseHandle(pi.thread);
    if (process) *process = pi.process; else CloseHandle(pi.process);
    return 1;
}
static void *shell_fn(const char *n) { return GetProcAddress(LoadLibraryExW(L"shell32.dll", 0, 0), n); }
O(ShellExecuteW) {
    u32 r = shell_exe(W(1), W(2), W(3), W(4), a[5], 0);
    if (r) return r == 1 ? 42 : 5;
    return ((u32 (*)(u32, u32, u32, u32, u32, u32))shell_fn("ShellExecuteW"))(a[0], a[1], a[2], a[3], a[4], a[5]);
}
static wchar *wide_dup(const char *s) { if (!s) return 0; u32 n = slen(s) + 1; wchar *w = alloc(n * 2); widen(w, s, n); return w; }
O(ShellExecuteA) {
    wchar *v[4];
    for (u32 k = 0; k < 4; k++) v[k] = wide_dup(A(k + 1));
    u32 b[6] = { a[0], (u32)v[0], (u32)v[1], (u32)v[2], (u32)v[3], a[5] }, r = (u32)o_ShellExecuteW(t, b);
    for (u32 k = 0; k < 4; k++) release(v[k]);
    return r;
}
O(ShellExecuteExW) {
    struct shell_info *s = P(0);
    HANDLE h = 0;
    u32 r = s->mask & 0xc ? 0 : shell_exe(s->verb, s->file, s->params, s->dir, s->show, s->mask & 0x40 ? &h : 0);
    if (r) { s->inst = (HANDLE)(r == 1 ? 42 : 5); if (s->mask & 0x40) s->process = h; return r == 1; }
    return ((u32 (*)(void *))shell_fn("ShellExecuteExW"))(s);
}
O(ShellExecuteExA) {
    struct shell_info *s = P(0);
    HANDLE h = 0;
    wchar *v[4] = { wide_dup((const char *)s->verb), wide_dup((const char *)s->file), wide_dup((const char *)s->params), wide_dup((const char *)s->dir) };
    u32 r = s->mask & 0xc ? 0 : shell_exe(v[0], v[1], v[2], v[3], s->show, s->mask & 0x40 ? &h : 0), err = GetLastError();
    if (r) { s->inst = (HANDLE)(r == 1 ? 42 : 5); if (s->mask & 0x40) s->process = h; }
    for (u32 k = 0; k < 4; k++) release(v[k]);
    SetLastError(err);
    return r ? r == 1 : ((u32 (*)(void *))shell_fn("ShellExecuteExA"))(s);
}

/* ---------------------------------------------------------------- 窗口挂钩：模块句柄必须是系统认识的 */
static u32 hook(const char *fn, u32 *a) {
    HANDLE u = GetModuleHandleW(L"user32.dll");
    extern u8 __ImageBase[];
    u32 mod = a[2] && module_at(a[2]) ? (a[3] ? 0 : (u32)__ImageBase) : a[2];
    return ((u32 (*)(u32, u32, u32, u32))GetProcAddress(u, fn))(a[0], a[1], mod, a[3]);
}
O(SetWindowsHookExA) { return hook("SetWindowsHookExA", a); }
O(SetWindowsHookExW) { return hook("SetWindowsHookExW", a); }

/* ---------------------------------------------------------------- 两边大小不同的结构 */
/* d3d9types.h、d3d8types.h 只在 x86 上按 4 字节对齐。带 64 位成员的结构在 ARM 上更大，系统会写出 x86 程序给的缓冲区，
   踩坏它的栈（酷狗的 video_decoder.dll 就是这样退出的）。先让系统写到自己的缓冲区，再按 x86 的样子抄过去 */
O(d3d9_adapter_id) {                                       /* this, 序号, 标志, D3DADAPTER_IDENTIFIER9 *：0x44c / 0x450 */
    s32 (*fn)(u32, u32, u32, void *) = (void *)(t->c.eip | 1);
    u64 b[0x450 / 8];
    if (!a[3]) return (u32)fn(a[0], a[1], a[2], 0);
    memset(b, 0, sizeof b);
    s32 r = fn(a[0], a[1], a[2], b);
    if (r >= 0) memcpy(P(3), b, 0x44c);
    return (u32)r;
}
O(d3d8_adapter_id) {                                       /* D3DADAPTER_IDENTIFIER8：0x42c / 0x430 */
    s32 (*fn)(u32, u32, u32, void *) = (void *)(t->c.eip | 1);
    u64 b[0x430 / 8];
    if (!a[3]) return (u32)fn(a[0], a[1], a[2], 0);
    memset(b, 0, sizeof b);
    s32 r = fn(a[0], a[1], a[2], b);
    if (r >= 0) memcpy(P(3), b, 0x42c);
    return (u32)r;
}
O(d3d9_present_stats) {                                    /* this, D3DPRESENTSTATS *：三个 u32 后面是两个 u64，ARM 上多 4 字节空隙 */
    s32 (*fn)(u32, void *) = (void *)(t->c.eip | 1);
    u32 b[8] ALIGNED(8);
    if (!a[1]) return (u32)fn(a[0], 0);
    memset(b, 0, sizeof b);
    s32 r = fn(a[0], b);
    if (r >= 0) { memcpy(P(1), b, 12); memcpy((u8 *)P(1) + 12, &b[4], 16); }
    return (u32)r;
}
over_fn com_fix(const char *iface, u32 slot) {
    static const struct { const char *iface; u32 slot; over_fn fn; } fix[] = {
        { "IDirect3D9", 5, o_d3d9_adapter_id }, { "IDirect3D9Ex", 5, o_d3d9_adapter_id }, { "IDirect3D8", 5, o_d3d8_adapter_id },
        { "IDirect3DSwapChain9Ex", 11, o_d3d9_present_stats },
        { "IDirectSoundBuffer", 11, o_ds_lock }, { "IDirectSoundBuffer8", 11, o_ds_lock }, { "IAudioRenderClient", 3, o_render_buffer },
    };
    for (u32 k = 0; k < ARRAY_SIZE(fix); k++) if (fix[k].slot == slot && !scmp(fix[k].iface, iface)) return fix[k].fn;
    return NULL;
}

#define E(name, sig) { #name, sig, o_##name }
static const struct over table[] = {
    E(CreateProcessA, "Siiiiiiiiii"), E(CreateProcessW, "Siiiiiiiiii"), E(CreateRemoteThread, "Siiiiiii"), E(CreateThread, "Siiiiii"),
    E(DisableThreadLibraryCalls, "Si"), E(RtlDllShutdownInProgress, "S"), E(ExitProcess, "Si"), E(ExitThread, "Si"), E(FlushInstructionCache, "Siii"), E(FreeLibrary, "Si"),
    E(FreeLibraryAndExitThread, "Sii"), E(GetModuleFileNameA, "Siii"), E(GetModuleFileNameW, "Siii"), E(GetModuleHandleA, "Si"),
    E(GetModuleHandleExA, "Siii"), E(GetModuleHandleExW, "Siii"), E(GetModuleHandleW, "Si"), { "GetNativeSystemInfo", "Si", o_GetSystemInfo },
    E(GetProcAddress, "Sii"), E(GetSystemInfo, "Si"), E(GetThreadContext, "Sii"), E(HeapCreate, "Siii"), E(IsProcessorFeaturePresent, "Si"),
    E(GetEnabledXStateFeatures, "S>j"), E(SetXStateFeaturesMask, "Sij"), E(LocateXStateFeature, "Siii"),
    E(IsWow64Process, "Sii"), E(LdrGetDllHandle, "Siiii"), E(LdrGetProcedureAddress, "Siiii"), E(LdrLoadDll, "Siiii"), E(LoadLibraryA, "Si"),
    E(LoadLibraryExA, "Siii"), E(LoadLibraryExW, "Siii"), E(LoadLibraryW, "Si"), E(MapViewOfFile, "Siiiii"), E(MapViewOfFileEx, "Siiiiii"),
    E(SetThreadAffinityMask, "Sii"), E(SetProcessAffinityMask, "Sii"), E(GetProcessAffinityMask, "Siii"), E(SetThreadGroupAffinity, "Siii"), E(GetThreadGroupAffinity, "Sii"),
    E(SetThreadPriority, "Sii"), E(GetThreadPriority, "Si"), E(Sleep, "Si"), E(SwitchToThread, "S"), E(waveOutWrite, "Siii"),
    E(QueueUserWorkItem, "Siii"), E(RtlQueueWorkItem, "Siii"),
    E(GetCurrentProcessorNumber, "S"), { "NtGetCurrentProcessorNumber", "S", o_GetCurrentProcessorNumber }, { "RtlGetCurrentProcessorNumber", "S", o_GetCurrentProcessorNumber },
    E(GetCurrentProcessorNumberEx, "Si"), { "RtlGetCurrentProcessorNumberEx", "Si", o_GetCurrentProcessorNumberEx },
    E(GetActiveProcessorCount, "Si"), { "GetMaximumProcessorCount", "Si", o_GetActiveProcessorCount },
    { "RtlExitUserThread", "Si", o_ExitThread }, E(RtlPcToFileHeader, "Sii"), { "RtlIsProcessorFeaturePresent", "Si", o_IsProcessorFeaturePresent },
    E(SetThreadContext, "Sii"), E(SetWindowsHookExA, "Siiii"), E(SetWindowsHookExW, "Siiii"), E(ShellExecuteA, "Siiiiii"), E(ShellExecuteExA, "Si"),
    E(ShellExecuteExW, "Si"), E(ShellExecuteW, "Siiiiii"), E(TlsAlloc, "S"), E(TlsSetValue, "Sii"), E(VirtualAlloc, "Siiii"), E(VirtualAllocEx, "Siiiii"),
    E(VirtualFree, "Siii"), E(VirtualFreeEx, "Siiii"), E(VirtualProtect, "Siiii"), E(VirtualProtectEx, "Siiiii"), E(VirtualQuery, "Siii"),
    E(VirtualQueryEx, "Siiii"), E(WinExec, "Sii"),
};
const struct over *over_find(const char *name) {
    for (u32 k = 0; k < ARRAY_SIZE(table); k++) if (table[k].name[0] == name[0] && !scmp(table[k].name, name)) return &table[k];
    return NULL;
}
void over_init(void) {}

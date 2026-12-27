/* 启动器和子进程入口。
 *
 * 启动器总是再开一个自己的进程来跑程序：子进程一开始是挂起的，启动器趁它还没运行，
 * 先把 x86 程序要求的地址范围占住（多数老程序只能放在 0x400000），再把参数写进它的 g_launch。
 */
#include "x86run.h"

#define MAGIC 0x36387852
struct launch g_launch = { .magic = 1 };                   /* 非零，保证放在 .data 里 */
wchar g_self[520];
extern u8 __ImageBase[];

static u32 env_var(const wchar *n, wchar *out, u32 max) { u32 k = GetEnvironmentVariableW(n, out, max); if (k >= max) k = 0; out[k] = 0; return k; }

BOOL launch(const wchar *exe, const wchar *cmdline, void *psa, void *tsa, BOOL inherit, u32 flags, void *env, const wchar *cwd,
            struct startup_info *si, struct process_info *pi) {
    wchar host[520];
    u32 sub = 0, n = 0;
    struct nt_headers h;
    struct dos_header d;
    HANDLE f = CreateFileW(exe, 0x80000000, 5, 0, 3, 0, 0);
    if (f == INVALID_HANDLE) return 0;
    BOOL ok = ReadFile(f, &d, sizeof d, &n, 0) && n == sizeof d && SetFilePointer(f, (s32)d.lfanew, 0, 0) == d.lfanew && ReadFile(f, &h, sizeof h, &n, 0) && n == sizeof h;
    CloseHandle(f);
    if (!ok) { SetLastError(ERROR_BAD_EXE_FORMAT); return 0; }
    sub = h.subsystem;
    wcpy(host, g_self, 520);
    host[base_name(host) - host] = 0;
    wcat(host, sub == 3 ? L"x86run.exe" : L"x86runw.exe", 520);
    u32 len = (cmdline ? wlen(cmdline) : 0) + wlen(exe) + 8;
    wchar *cmd = alloc(len * 2);
    struct launch *g = alloc(sizeof *g);
    *g = g_launch;
    g->magic = MAGIC; g->base = h.image_base; g->size = (h.image_size + 4095) & ~4095u;
    GetFullPathNameW(exe, 520, g->exe, 0);
    BOOL r = 0;
    for (u32 tries = 0; tries < 12 && !r; tries++) {
        if (cmdline) wcpy(cmd, cmdline, len); else { wcpy(cmd, L"\"", len); wcat(cmd, exe, len); wcat(cmd, L"\"", len); }
        if (!CreateProcessW(host, cmd, psa, tsa, inherit, flags | 4, env, cwd, si, pi)) { LOG("启动 %S 失败，错误 %u", host, GetLastError()); break; }
        u32 pbi[6], base = 0, got;
        r = NtQueryInformationProcess(pi->process, 0, pbi, sizeof pbi, 0) >= 0 && ReadProcessMemory(pi->process, (void *)(pbi[1] + 8), &base, 4, &got);
        int fixed = h.flags & 1 || !h.dir[DIR_RELOC].rva;
        if (r && !VirtualAllocEx(pi->process, (void *)g->base, g->size, MEM_RESERVE, PAGE_READWRITE)) { if (fixed) r = 0; else g->base = 0; }
        if (r) r = WriteProcessMemory(pi->process, (void *)(base + (u32)((u8 *)&g_launch - __ImageBase)), g, sizeof *g, &got);
        if (r) { if (!(flags & 4)) ResumeThread(pi->thread); break; }
        u32 e = GetLastError();
        TerminateProcess(pi->process, 1);                  /* 这次地址被占了，换一个进程重来 */
        CloseHandle(pi->process); CloseHandle(pi->thread);
        SetLastError(e);
    }
    release(cmd); release(g);
    return r;
}

/* 让系统把这个进程当成那个 x86 程序：取模块名、资源、图标都从它那里取 */
static void impersonate(struct module *m) {
    struct teb *t = cur_teb();
    struct peb *p = t->peb;
    struct ldr_entry *e = (struct ldr_entry *)p->ldr->load.next;
    u32 old;
    VirtualProtect(p, 0x200, PAGE_READWRITE, &old);
    p->image_base = m->base;
    e->base = m->base; e->size = m->size;
    wchar *s = wdup(m->path);
    e->full.s = s; e->full.len = (u16)(wlen(s) * 2); e->full.max = (u16)(e->full.len + 2);
    wchar *b = wdup(m->name);
    e->name.s = b; e->name.len = (u16)(wlen(b) * 2); e->name.max = (u16)(e->name.len + 2);
    p->params->image = e->full;
}
static const char manifest[] =
    "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\r\n<assembly xmlns=\"urn:schemas-microsoft-com:asm.v1\" manifestVersion=\"1.0\">\r\n"
    "<dependency><dependentAssembly><assemblyIdentity type=\"win32\" name=\"Microsoft.Windows.Common-Controls\" version=\"6.0.0.0\" processorArchitecture=\"*\" "
    "publicKeyToken=\"6595b64144ccf1df\" language=\"*\"/></dependentAssembly></dependency>\r\n</assembly>\r\n";
static int contains(const u8 *p, u32 n, const char *s) { u32 k = slen(s); for (u32 i = 0; i + k <= n; i++) if (p[i] == (u8)s[0] && !memcmp(p + i, s, k)) return 1; return 0; }
void prepare_exe(struct module *m) {
    impersonate(m);
    /* 程序清单要求新版通用控件时照办；它写的是 x86 架构，系统里只有 ARM 版，所以换成自己写的一份 */
    HANDLE r = FindResourceW(m->base, (const wchar *)1, (const wchar *)24);
    if (!r) return;
    const u8 *p = LockResource(LoadResource(m->base, r));
    if (!p || !contains(p, SizeofResource(m->base, r), "Common-Controls")) return;
    wchar dir[300], file[330];
    u32 k, tok;
    GetTempPathW(300, dir);
    if (!GetTempFileNameW(dir, L"x86", 0, file)) return;
    HANDLE f = CreateFileW(file, 0x40000000, 1, 0, 2, 0x100, 0);
    if (f == INVALID_HANDLE) return;
    WriteFile(f, manifest, sizeof manifest - 1, &k, 0);
    CloseHandle(f);
    struct actctx a;
    memset(&a, 0, sizeof a);
    a.cb = sizeof a; a.source = file;
    HANDLE h = CreateActCtxW(&a);
    LOG("新版通用控件：%s（%u）", h != INVALID_HANDLE ? "可用" : "不可用", h != INVALID_HANDLE ? 0 : GetLastError());
    if (h != INVALID_HANDLE) ActivateActCtx(h, &tok);
    DeleteFileW(file);
}

/* 有时间限制又写日志时，快到时间前记下每个线程在做什么：分得清是在算、在等，还是卡住了 */
static u32 watch(void *p) {
    for (;;) {
        s32 left = (s32)(g_launch.stop - 8000 - GetTickCount());
        if (left <= 0) break;
        Sleep(left < 30000 ? (u32)left : 30000);
        dump_threads(0);
#ifdef STATS
        extern void stat_calls(void);
        stat_calls();
#endif
    }
#ifdef STATS
    extern void jit_dump(void);
    jit_dump();
#endif
    dump_threads(1);
    dump_system_threads();
    return 0;
}
static void child(void) {
    if (g_launch.log[0]) {
        g_log = CreateFileW(g_launch.log, 4, 7, 0, 4, 0x80, 0);
        if (g_log == INVALID_HANDLE) g_log = 0;
        g_trace = g_launch.trace;
    }
    wcpy(g_x86dir, g_launch.x86dir, 520);
    g_jit = !g_launch.nojit;
    SetErrorMode(4);                                       /* 让系统自己修正未对齐访问 */
    run_init();
    call_init();
    loader_init();
    if (g_log && g_launch.stop) CloseHandle(CreateThread(0, 0x10000, watch, 0, 0, 0));
    struct thread *t = thread_new(0x100000);
    LOG("运行 %S", g_launch.exe);
    struct module *m = load_exe(g_launch.exe);
    if (!m) die(GetLastError(), "打不开 %S，错误 %u", g_launch.exe, GetLastError());
    u32 want = ((struct nt_headers *)(m->base + ((struct dos_header *)m->base)->lfanew))->stack_reserve;
    if (want > 0x110000) { thread_free(t); t = thread_new(want); }
    tls_setup(t);
    if (!run_dll_inits(t, 0)) die(ERROR_DLL_INIT_FAILED, "%S 需要的某个库初始化失败", m->name);
    if (m->tls_cb) for (u32 p = m->tls_cb, f; (f = ld32(p)); p += 4) { u32 a[3] = { (u32)m->base, DLL_PROCESS_ATTACH, 0 }; guest_call(t, f, a, 3); }
    LOG("进入程序入口 %08x", m->entry);
    t->c.r[EAX] = m->entry; t->c.r[EBX] = (u32)cur_teb()->peb;
    u32 a = (u32)cur_teb()->peb, r = (u32)guest_call(t, m->entry, &a, 1);
    LOG("程序入口返回 %u", r);
    modules_thread(t, DLL_THREAD_DETACH);
    ExitThread(r);
}

static const wchar *skip_arg(const wchar *s, wchar *out, u32 max) {
    u32 n = 0;
    while (*s == ' ' || *s == '\t') s++;
    if (*s == '"') { for (s++; *s && *s != '"'; s++) if (n + 1 < max) out[n++] = *s; if (*s) s++; }
    else for (; *s && *s != ' ' && *s != '\t'; s++) if (n + 1 < max) out[n++] = *s;
    out[n] = 0;
    while (*s == ' ' || *s == '\t') s++;
    return s;
}
/* 在桌面上放一个双击就能运行的图标 */
static void desktop_shortcut(const wchar *path) {
    wchar lnk[600], dir[520], arg[530], self[520];
    if (!special_folder(0x10, lnk)) die(1, "找不到桌面文件夹");
    wcat(lnk, L"\\", 600); wcat(lnk, base_name(path), 600);
    u32 n = wlen(lnk);
    if (n > 4 && lnk[n - 4] == '.') lnk[n - 4] = 0;
    wcat(lnk, L".lnk", 600);
    wcpy(dir, path, 520); dir[base_name(dir) - dir] = 0;
    wcpy(arg, L"\"", 530); wcat(arg, path, 530); wcat(arg, L"\"", 530);
    wcpy(self, g_self, 510); wcpy(self + (base_name(self) - self), L"x86runw.exe", 16);
    if (!make_shortcut(lnk, self, arg, dir, path, L"用 x86run 运行")) die(1, "没能建立快捷方式 %S", lnk);
}
void mainCRTStartup(void) {
    extern u32 g_hwdiv;
    g_hwdiv = 0;
    if (g_launch.magic == MAGIC) { GetModuleFileNameW(0, g_self, 520); child(); return; }
    GetModuleFileNameW(0, g_self, 520);
    wchar arg[520], path[520];
    const wchar *s = skip_arg(GetCommandLineW(), arg, 520);
    u32 wait = 1, limit = ~0u, shortcut = 0;
    memset(&g_launch, 0, sizeof g_launch);
    g_launch.magic = 1;
    env_var(L"X86RUN_LOG", g_launch.log, 260);
    if (env_var(L"X86RUN_TRACE", arg, 520)) g_launch.trace = arg[0] != '0';
    for (;;) {
        const wchar *n = skip_arg(s, arg, 520);
        if (!wicmp(arg, L"--log")) { n = skip_arg(n, arg, 520); GetFullPathNameW(arg, 260, g_launch.log, 0); }
        else if (!wicmp(arg, L"--trace")) g_launch.trace = 1;
        else if (!wicmp(arg, L"--smp")) g_launch.smp = 1;
        else if (!wicmp(arg, L"--nojit")) g_launch.nojit = 1;          /* 全部解释执行，查错用 */
        else if (!wicmp(arg, L"--nowait")) wait = 0;
        else if (!wicmp(arg, L"--shortcut")) shortcut = 1;
        else if (!wicmp(arg, L"--limit")) { n = skip_arg(n, arg, 520); limit = 0; for (u32 k = 0; arg[k] >= '0' && arg[k] <= '9'; k++) limit = limit * 10 + (u32)(arg[k] - '0'); limit *= 1000; g_launch.stop = (GetTickCount() + limit) | 1; }
        else if (!wicmp(arg, L"--x86dir")) { n = skip_arg(n, arg, 520); GetFullPathNameW(arg, 260, g_launch.x86dir, 0); }
        else break;
        s = n;
    }
    if (g_launch.log[0]) { GetFullPathNameW(g_launch.log, 260, path, 0); wcpy(g_launch.log, path, 260); g_log = CreateFileW(g_launch.log, 4, 7, 0, 4, 0x80, 0); if (g_log == INVALID_HANDLE) g_log = 0; }
    if (!g_launch.x86dir[0]) { wcpy(g_launch.x86dir, g_self, 260); g_launch.x86dir[base_name(g_launch.x86dir) - g_launch.x86dir] = 0; wcat(g_launch.x86dir, L"x86", 260); }
    const u8 *me = (const u8 *)GetModuleHandleW(0);
    if (!arg[0] && ((const struct nt_headers *)(me + ((const struct dos_header *)me)->lfanew))->subsystem == 2 && !pick_program(arg, 520)) ExitProcess(0);      /* 双击 x86runw.exe */
    if (!arg[0]) die(1, "用法：x86run [--log 文件] [--trace] [--smp] [--nojit] [--nowait] [--limit 秒] 程序.exe [参数…]\n　　　x86run --shortcut 程序.exe　在桌面上建立快捷方式\n在 ARM32 版 Windows 10 上运行 32 位 x86 程序。");
    if (!SearchPathW(0, arg, L".exe", 520, path, 0)) die(ERROR_FILE_NOT_FOUND, "找不到 %S", arg);
    if (shortcut) { wcpy(arg, path, 520); GetFullPathNameW(arg, 520, path, 0); desktop_shortcut(path); ExitProcess(0); }
    u32 sub = 0, net = 0, mc = pe_machine(path, &sub, &net);
    struct startup_info si;
    struct process_info pi;
    GetStartupInfoW(&si);
    BOOL ok;
    if (mc == 0x14c && !net && needs_admin(path) && !is_admin()) {
        if (!run_as_admin(path, s, 0, 1, &pi.process)) { if (GetLastError() == 1223) ExitProcess(1223); die(GetLastError(), "%S 需要管理员权限，没能取得，错误 %u", path, GetLastError()); }
        ok = 1;
    } else if (mc == 0x14c && !net) ok = launch(path, s, 0, 0, 1, 0, 0, 0, &si, &pi);
    else if (mc == 0x14c || mc == 0x1c4) { u32 n = wlen(s) + 1; wchar *c = alloc(n * 2); wcpy(c, s, n); ok = CreateProcessW(path, c, 0, 0, 1, 0, 0, 0, &si, &pi); }
    else die(ERROR_BAD_EXE_FORMAT, mc == 0x8664 ? "%S 是 64 位程序，32 位系统上不能运行。" : "%S 不是能运行的 Windows 程序。", path);
    if (!ok) die(GetLastError(), "启动 %S 失败，错误 %u", path, GetLastError());
    u32 code = 0;
    if (wait && GetConsoleWindow()) { SetConsoleCtrlHandler(0, 1); if (WaitForSingleObject(pi.process, limit)) TerminateProcess(pi.process, 258); GetExitCodeProcess(pi.process, &code); }
    ExitProcess(code);
}

/* x86run 的安装和卸载程序。
 *   x86run-setup.exe            装到本用户的 AppData\Local\Programs\x86run
 *   x86run-setup.exe /S         不问，直接装
 *   uninstall.exe [/S]          卸载（装好后放在同一个文件夹，也登记在“应用和功能”里）
 * 只写本用户自己的文件夹和 HKEY_CURRENT_USER：不要管理员权限，不碰系统文件，不装驱动和服务，不改任何安全设置，也不改双击 .exe 的行为。
 * 要装的文件接在本程序末尾：[内容…][目录 count 项][u32 目录位置][u32 count]["X86RPAK1"]。 */
#include "../win/x86run.h"

wchar g_self[520];
struct item { wchar name[64]; u32 at, size; };
struct tail { u32 dir, count; char magic[8]; };
#define KEY_VERB L"Software\\Classes\\exefile\\shell\\x86run"
#define KEY_LINK L"Software\\Classes\\exefile\\shell\\x86run.link"
#define KEY_PATH L"Software\\Microsoft\\Windows\\CurrentVersion\\App Paths\\x86run.exe"
#define KEY_GONE L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\x86run"
static u32 silent;
/* 装过的所有文件：卸载时只删这些 */
static const wchar *const files[] = { L"x86run.exe", L"x86runw.exe", L"x86run.ico", L"说明.txt", L"x86\\msvcrt.dll", L"x86\\ucrtbase.dll", L"x86\\opengl32.dll", L"x86\\glu32.dll", L"x86\\Wine-LGPL-2.1.txt",
    L"崩溃记录.txt" };                                      /* 不是装进去的，是程序崩溃时 x86run 写的 */

#define wprint(b, ...) print16(b, ARRAY_SIZE(b), __VA_ARGS__)
static void print16(wchar *b, u32 max, const wchar *const *part, u32 n) { b[0] = 0; for (u32 k = 0; k < n; k++) wcat(b, part[k], max); }
#define JOIN(b, ...) do { const wchar *p_[] = { __VA_ARGS__ }; wprint(b, p_, ARRAY_SIZE(p_)); } while (0)
static __attribute__((noreturn)) void fail(const wchar *what, const wchar *which) {
    wchar b[900];
    JOIN(b, what, which ? L"\n\n" : L"", which ? which : L"");
    if (!silent) message(b, 0x10);
    ExitProcess(1);
}

/* ---------------------------------------------------------------- 注册表，都在 HKEY_CURRENT_USER 下 */
#define HKCU ((HANDLE)0x80000001)
static void reg_set(const wchar *key, const wchar *name, const wchar *text, u32 number) {
    s32 (*mk)(HANDLE, const wchar *, u32, wchar *, u32, u32, void *, HANDLE *, u32 *) = sys_fn(L"advapi32.dll", "RegCreateKeyExW");
    s32 (*set)(HANDLE, const wchar *, u32, u32, const void *, u32) = sys_fn(L"advapi32.dll", "RegSetValueExW");
    s32 (*cl)(HANDLE) = sys_fn(L"advapi32.dll", "RegCloseKey");
    HANDLE h;
    if (mk(HKCU, key, 0, 0, 0, 2, 0, &h, 0)) fail(L"写不了注册表：", key);
    s32 r = text ? set(h, name, 0, 1, text, (wlen(text) + 1) * 2) : set(h, name, 0, 4, &number, 4);
    cl(h);
    if (r) fail(L"写不了注册表：", key);
}
static void reg_drop(const wchar *key) { s32 (*del)(HANDLE, const wchar *) = sys_fn(L"advapi32.dll", "RegDeleteTreeW"); del(HKCU, key); }
static void reg_drop_empty(const wchar *key) {             /* 安装时顺带建出来的上级键：里面什么都没有才删 */
    s32 (*open)(HANDLE, const wchar *, u32, u32, HANDLE *) = sys_fn(L"advapi32.dll", "RegOpenKeyExW"), (*cl)(HANDLE) = sys_fn(L"advapi32.dll", "RegCloseKey"), (*del)(HANDLE, const wchar *) = sys_fn(L"advapi32.dll", "RegDeleteKeyW");
    s32 (*info)(HANDLE, void *, void *, void *, u32 *, void *, void *, u32 *, void *, void *, void *, void *) = sys_fn(L"advapi32.dll", "RegQueryInfoKeyW");
    HANDLE h;
    u32 keys = 1, values = 1;
    if (open(HKCU, key, 0, 1, &h)) return;
    s32 r = info(h, 0, 0, 0, &keys, 0, 0, &values, 0, 0, 0, 0);
    cl(h);
    if (!r && !keys && !values) del(HKCU, key);
}
static void refresh(void) { void (*f)(u32, u32, const void *, const void *) = sys_fn(L"shell32.dll", "SHChangeNotify"); if (f) f(0x08000000, 0, 0, 0); }

/* ---------------------------------------------------------------- 文件 */
static BOOL (*mkdir)(const wchar *, void *), (*rmdir)(const wchar *), (*move)(const wchar *, const wchar *, u32);
static void load_fns(void) {
    const wchar *k = L"kernel32.dll";
    mkdir = sys_fn(k, "CreateDirectoryW"); rmdir = sys_fn(k, "RemoveDirectoryW"); move = sys_fn(k, "MoveFileExW");
}
static void put_file(const wchar *path, const void *data, u32 size) {      /* 先写新文件再换上去，中途失败不会留下半个 */
    wchar tmp[600];
    u32 n = 0;
    JOIN(tmp, path, L".new");
    HANDLE f = CreateFileW(tmp, 0x40000000, 0, 0, 2, 0x80, 0);
    if (f == INVALID_HANDLE) fail(L"写不了文件：", path);
    BOOL ok = WriteFile(f, data, size, &n, 0) && n == size;
    CloseHandle(f);
    if (!ok) { DeleteFileW(tmp); fail(L"写不了文件，磁盘可能满了：", path); }
    if (!move(tmp, path, 1)) { DeleteFileW(tmp); fail(L"换不了这个文件。请先关掉正在用 x86run 运行的程序，再装一次：", path); }
}
static void places(wchar *dir, wchar *menu) {
    if (!special_folder(0x1c, dir) || !special_folder(2, menu)) fail(L"找不到本用户的文件夹", 0);
    wcat(dir, L"\\Programs", 400); mkdir(dir, 0);
    wcat(dir, L"\\x86run", 400);
    wcat(menu, L"\\x86run.lnk", 400);
}

static int gone(const wchar *path) { return GetFileAttributesW(path) == ~0u; }
/* 动手之前先看有没有文件正在使用：要么全部换掉（删掉），要么一个都不动 */
static void must_be_free(const wchar *dir, const wchar *what) {
    BOOL (*set)(HANDLE, u32, void *, u32) = sys_fn(L"kernel32.dll", "SetFileInformationByHandle");
    wchar b[900];
    for (u32 k = 0; k < ARRAY_SIZE(files); k++) {
        JOIN(b, dir, L"\\", files[k]);
        if (gone(b)) continue;
        u8 yes = 1, no = 0;
        HANDLE f = CreateFileW(b, 0x40010000, 0, 0, 3, 0, 0);
        BOOL ok = f != INVALID_HANDLE && (!set || (set(f, 4, &yes, 1) && set(f, 4, &no, 1)));        /* 标成“关闭时删除”再取消：正在运行的程序标不上 */
        if (f != INVALID_HANDLE) CloseHandle(f);
        if (!ok) fail(what, b);
    }
}

static void install(const u8 *me, u32 size) {
    const struct tail *t = (const struct tail *)(me + size - sizeof *t);
    const struct item *it = (const struct item *)(me + t->dir);
    wchar dir[400], menu[400], b[900], q[900];
    u32 total = 0;
    places(dir, menu);
    JOIN(b, L"把 x86run 安装到：\n", dir, L"\n\n它让这台 ARM32 电脑能运行 32 位 x86 程序。只装给当前用户，不改系统文件，不装驱动，不改安全设置，随时可以在“应用和功能”里卸载。\n\n现在安装吗？");
    if (!silent && message(b, 0x41) != 1) ExitProcess(2);
    must_be_free(dir, L"x86run 正在使用，什么都没有改。请先关掉正在用 x86run 运行的程序，再装一次：");
    mkdir(dir, 0);
    JOIN(b, dir, L"\\x86"); mkdir(b, 0);
    for (u32 k = 0; k < t->count; k++) { JOIN(b, dir, L"\\", it[k].name); put_file(b, me + it[k].at, it[k].size); total += it[k].size; }
    JOIN(b, dir, L"\\uninstall.exe"); put_file(b, me, it[0].at);          /* 卸载程序就是不带内容的本程序 */
    JOIN(q, L"\"", b, L"\"");
    reg_set(KEY_GONE, L"UninstallString", q, 0);
    JOIN(q, L"\"", b, L"\" /S");
    reg_set(KEY_GONE, L"QuietUninstallString", q, 0);
    reg_set(KEY_GONE, L"DisplayName", L"x86run（x86 程序兼容层）", 0);
    reg_set(KEY_GONE, L"DisplayVersion", VERSION, 0);
    reg_set(KEY_GONE, L"Publisher", L"x86run", 0);
    reg_set(KEY_GONE, L"InstallLocation", dir, 0);
    JOIN(b, dir, L"\\x86run.ico");
    reg_set(KEY_GONE, L"DisplayIcon", b, 0);
    reg_set(KEY_GONE, L"EstimatedSize", 0, total >> 10);
    reg_set(KEY_GONE, L"NoModify", 0, 1); reg_set(KEY_GONE, L"NoRepair", 0, 1);
    /* 右键菜单：只是多两项，双击 .exe 时做什么不变 */
    reg_set(KEY_VERB, 0, L"用 x86run 运行", 0); reg_set(KEY_VERB, L"Icon", b, 0);
    reg_set(KEY_LINK, 0, L"用 x86run 运行：放到桌面", 0); reg_set(KEY_LINK, L"Icon", b, 0);
    JOIN(q, L"\"", dir, L"\\x86runw.exe\" \"%1\" %*"); reg_set(KEY_VERB L"\\command", 0, q, 0);
    JOIN(q, L"\"", dir, L"\\x86runw.exe\" --shortcut \"%1\""); reg_set(KEY_LINK L"\\command", 0, q, 0);
    JOIN(q, dir, L"\\x86run.exe"); reg_set(KEY_PATH, 0, q, 0); reg_set(KEY_PATH, L"Path", dir, 0);
    JOIN(q, dir, L"\\x86runw.exe");
    int link = make_shortcut(menu, q, 0, 0, b, L"选择一个 x86 程序来运行");
    refresh();
    JOIN(b, L"装好了。\n\n在 x86 程序上点右键（平板上长按），选“用 x86run 运行”。\n", link ? L"也可以从开始菜单打开 x86run，再选择程序。" : L"（开始菜单里的图标没能建立，不影响使用。）");
    if (!silent) message(b, 0x40);
    ExitProcess(link ? 0 : 3);
}

/* ---------------------------------------------------------------- 卸载 */
/* 正在运行的程序删不掉自己：先复制到临时文件夹，由副本来删；副本最后交给 cmd 删 */
static void run_copy(void) {
    wchar tmp[300], exe[400], cmd[900];
    places(exe, cmd);
    must_be_free(exe, L"x86run 正在使用，什么都没有删。请先关掉正在用 x86run 运行的程序，再卸载一次：");
    struct startup_info si;
    struct process_info pi;
    GetTempPathW(260, tmp);
    JOIN(exe, tmp, L"x86run-uninstall.exe");
    HANDLE f = CreateFileW(g_self, 0x80000000, 1, 0, 3, 0, 0);
    u32 size = GetFileSize(f, 0), n;
    u8 *data = alloc(size);
    if (f == INVALID_HANDLE || !ReadFile(f, data, size, &n, 0)) fail(L"读不了卸载程序", 0);
    CloseHandle(f);
    put_file(exe, data, size);
    JOIN(cmd, L"\"", exe, L"\" /remove", silent ? L" /S" : L"");
    memset(&si, 0, sizeof si); si.cb = sizeof si;
    if (!CreateProcessW(exe, cmd, 0, 0, 0, 0, 0, tmp, &si, &pi)) fail(L"启动不了卸载程序：", exe);
    ExitProcess(0);
}
static void remove_all(void) {
    wchar dir[400], menu[400], b[900], left[900] = L"";
    places(dir, menu);
    must_be_free(dir, L"x86run 正在使用，什么都没有删。请先关掉正在用 x86run 运行的程序，再卸载一次：");
    for (u32 k = 0; k <= ARRAY_SIZE(files) && !left[0]; k++) {          /* 卸载程序排在最后：前面有删不掉的就留着它 */
        JOIN(b, dir, L"\\", k < ARRAY_SIZE(files) ? files[k] : L"uninstall.exe");
        for (u32 n = 0; n < 40 && !gone(b) && !DeleteFileW(b); n++) Sleep(k == ARRAY_SIZE(files) ? 250 : 25);      /* 原来的卸载程序要等它退出 */
        if (!gone(b)) { wcat(left, b, 800); wcat(left, L"\n", 800); }
    }
    if (left[0]) fail(L"有文件正在使用，没有删掉。请关掉正在用 x86run 运行的程序，再卸载一次：", left);      /* 登记还留着，可以再来 */
    JOIN(b, dir, L"\\x86"); rmdir(b); rmdir(dir);          /* 里面有用户自己放的文件时不会删 */
    DeleteFileW(menu);
    reg_drop(KEY_VERB); reg_drop(KEY_LINK); reg_drop(KEY_PATH); reg_drop(KEY_GONE);
    reg_drop_empty(L"Software\\Classes\\exefile\\shell"); reg_drop_empty(L"Software\\Classes\\exefile");
    refresh();
    if (!silent) { JOIN(b, L"x86run 已经卸载。", gone(dir) ? L"" : L"\n\n这个文件夹里还有您自己放的文件，没有动：\n", gone(dir) ? L"" : dir, L"\n\n桌面上用它建立的程序图标不会自动删除，不需要时请自己删。"); message(b, 0x40); }
    wchar sys[300], cmd[900];
    struct startup_info si;
    struct process_info pi;
    GetSystemDirectoryW(sys, 260);
    JOIN(b, sys, L"\\cmd.exe");
    JOIN(cmd, L"cmd.exe /d /c ping -n 3 127.0.0.1 >nul & del /q \"", g_self, L"\"");
    memset(&si, 0, sizeof si); si.cb = sizeof si;
    CreateProcessW(b, cmd, 0, 0, 0, 0x08000000, 0, sys, &si, &pi);
    ExitProcess(0);
}

void mainCRTStartup(void) {
    u32 removing = 0, n;
    GetModuleFileNameW(0, g_self, 520);
    load_fns();
    for (const wchar *p = GetCommandLineW(); *p; p++) {
        if (p[0] == ' ' && p[1] == '/' && (p[2] == 'S' || p[2] == 's') && (!p[3] || p[3] == ' ')) silent = 1;
        if (p[0] == ' ' && p[1] == '/' && p[2] == 'r' && p[3] == 'e') removing = 1;
    }
    if (removing) remove_all();
    HANDLE f = CreateFileW(g_self, 0x80000000, 1, 0, 3, 0, 0);
    u32 size = f == INVALID_HANDLE ? 0 : GetFileSize(f, 0);
    u8 *me = size ? VirtualAlloc(0, size, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE) : 0;
    if (!me || !ReadFile(f, me, size, &n, 0) || n != size) fail(L"读不了安装程序自己", 0);
    CloseHandle(f);
    const struct tail *t = (const struct tail *)(me + size - sizeof *t);
    if (!memcmp(t->magic, "X86RPAK1", 8)) install(me, size);
    if (!silent && message(L"要卸载 x86run 吗？\n\n您的 x86 程序和它们的数据不会动，只是不能再用 x86run 运行。", 0x24) != 6) ExitProcess(2);
    run_copy();
}

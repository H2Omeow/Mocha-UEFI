/* 和桌面打交道的部分：快捷方式、选择程序的窗口、需要管理员的程序。主程序和安装程序共用。
   用到的系统库都是临时载入的：不该让每个 x86 程序都背上 shell32。 */
#include "x86run.h"

void *sys_fn(const wchar *dll, const char *name) { HANDLE h = LoadLibraryExW(dll, 0, 0x800); return h ? GetProcAddress(h, name) : NULL; }      /* 只从 System32 找 */

int message(const wchar *text, u32 flags) {
    int (*box)(HANDLE, const wchar *, const wchar *, u32) = sys_fn(L"user32.dll", "MessageBoxW");
    return box ? box(0, text, L"x86run", flags) : 0;
}
/* 常用目录：0x1c 本用户程序数据，2 开始菜单\程序，0x10 桌面。没有就建 */
int special_folder(u32 csidl, wchar *out) {
    s32 (*get)(HANDLE, u32, HANDLE, u32, wchar *) = sys_fn(L"shell32.dll", "SHGetFolderPathW");
    out[0] = 0;
    return get && !get(0, csidl | 0x8000, 0, 0, out) && out[0];
}

struct guid4 { u32 d[4]; };
#define VT(o, k) ((*(void ***)(o))[k])
/* 按类编号建对象；注册表里没登记（精简系统）时直接找实现它的库要 */
static s32 create_object(const struct guid4 *cls, const struct guid4 *iid, const wchar *dll, void **out) {
    static const struct guid4 iid_factory = { { 1, 0, 0xc0, 0x46000000 } };
    s32 (*create)(const void *, void *, u32, const void *, void **) = sys_fn(L"ole32.dll", "CoCreateInstance");
    s32 r = create ? create(cls, 0, 1, iid, out) : -1;
    if (r >= 0) return r;
    s32 (*get)(const void *, const void *, void **) = sys_fn(dll, "DllGetClassObject");
    void *f = 0;
    if (!get || get(cls, &iid_factory, &f) < 0) return r;
    r = ((s32 (*)(void *, void *, const void *, void **))VT(f, 3))(f, 0, iid, out);
    ((u32 (*)(void *))VT(f, 2))(f);
    return r;
}
int make_shortcut(const wchar *lnk, const wchar *target, const wchar *args, const wchar *dir, const wchar *icon, const wchar *about) {
    static const struct guid4 cls = { { 0x00021401, 0, 0xc0, 0x46000000 } }, iid_link = { { 0x000214f9, 0, 0xc0, 0x46000000 } }, iid_file = { { 0x0000010b, 0, 0xc0, 0x46000000 } };
    s32 (*init)(void *, u32) = sys_fn(L"ole32.dll", "CoInitializeEx");
    void (*uninit)(void) = sys_fn(L"ole32.dll", "CoUninitialize");
    typedef s32 (*set)(void *, const wchar *);
    void *link = 0, *file = 0;
    if (!init || !uninit) return 0;
    s32 co = init(0, 2), r = create_object(&cls, &iid_link, L"windows.storage.dll", &link);
    if (r < 0) r = create_object(&cls, &iid_link, L"shell32.dll", &link);
    if (r >= 0) {
        ((set)VT(link, 20))(link, target);
        if (args) ((set)VT(link, 11))(link, args);
        if (dir) ((set)VT(link, 9))(link, dir);
        if (about) ((set)VT(link, 7))(link, about);
        if (icon) ((s32 (*)(void *, const wchar *, s32))VT(link, 17))(link, icon, 0);
        r = ((s32 (*)(void *, const void *, void **))VT(link, 0))(link, &iid_file, &file);
        if (r >= 0) { r = ((s32 (*)(void *, const wchar *, BOOL))VT(file, 6))(file, lnk, 1); ((u32 (*)(void *))VT(file, 2))(file); }
        ((u32 (*)(void *))VT(link, 2))(link);
    }
    if (co >= 0) uninit();
    SetLastError((u32)r);
    return r >= 0;
}

/* 没给程序就让用户挑一个。返回 0：取消了 */
int pick_program(wchar *path, u32 max) {
    struct { u32 size; HANDLE owner, inst; const wchar *filter; wchar *custom; u32 ncustom, index; wchar *file; u32 nfile; wchar *title; u32 ntitle; const wchar *dir, *caption; u32 flags; u16 off, ext; const wchar *def; void *data, *hook; const wchar *tmpl; void *r1; u32 r2, ex; } o;
    BOOL (*open)(void *) = sys_fn(L"comdlg32.dll", "GetOpenFileNameW");
    if (!open) return 0;
    memset(&o, 0, sizeof o);
    path[0] = 0;
    o.size = sizeof o; o.filter = L"Windows 程序 (*.exe)\0*.exe\0所有文件\0*.*\0"; o.file = path; o.nfile = max;
    o.caption = L"选择要用 x86run 运行的程序"; o.flags = 0x00081804;        /* 资源管理器样式，文件必须存在，不显示“只读” */
    return open(&o);
}

/* 程序的清单里写着要管理员权限 */
int needs_admin(const wchar *path) {
    int yes = 0;
    HANDLE m = LoadLibraryExW(path, 0, 2);                 /* 只当数据载入 */
    if (!m) return 0;
    for (u32 id = 1; id <= 3 && !yes; id++) {
        HANDLE r = FindResourceW(m, (const wchar *)(uptr)id, (const wchar *)24);
        const char *p = r ? LockResource(LoadResource(m, r)) : 0, *want = "requireAdministrator";
        u32 n = r ? SizeofResource(m, r) : 0, w = slen(want);
        for (u32 k = 0; p && !yes && k + w <= n; k++) yes = p[k] == 'r' && !memcmp(p + k, want, w);
    }
    FreeLibrary(m);
    return yes;
}
int is_admin(void) {
    BOOL (*open)(HANDLE, u32, HANDLE *) = sys_fn(L"advapi32.dll", "OpenProcessToken"), (*info)(HANDLE, u32, void *, u32, u32 *) = sys_fn(L"advapi32.dll", "GetTokenInformation");
    HANDLE t;
    u32 up = 1, n;
    if (!open || !info || !open(CURRENT_PROCESS, 8, &t)) return 1;
    if (!info(t, 20, &up, 4, &n)) up = 1;                  /* TokenElevation */
    CloseHandle(t);
    return up != 0;
}
/* 像 Windows 对普通程序那样，由系统弹出用户账户控制窗口问用户；用户不同意就不运行 */
int run_as_admin(const wchar *path, const wchar *params, const wchar *dir, u32 show, HANDLE *process) {
    struct { u32 cb, mask; HANDLE hwnd; const wchar *verb, *file, *params, *dir; u32 show; HANDLE inst; void *idl; const wchar *cls; HANDLE key; u32 hot; HANDLE mon, process; } s;
    BOOL (*exec)(void *) = sys_fn(L"shell32.dll", "ShellExecuteExW");
    wchar self[520];
    u32 n = wlen(path) + (params ? wlen(params) : 0) + 8;
    wchar *cmd = alloc(n * 2);
    wcpy(self, g_self, 510);
    wcpy(self + (base_name(self) - self), L"x86runw.exe", 16);
    wcpy(cmd, L"\"", n); wcat(cmd, path, n); wcat(cmd, L"\"", n);
    if (params && *params) { wcat(cmd, L" ", n); wcat(cmd, params, n); }
    memset(&s, 0, sizeof s);
    s.cb = sizeof s; s.mask = 0x40; s.verb = L"runas"; s.file = self; s.params = cmd; s.dir = dir; s.show = show;
    BOOL ok = exec && exec(&s);
    u32 err = GetLastError();
    release(cmd);
    if (ok) { if (process) *process = s.process; else if (s.process) CloseHandle(s.process); }
    SetLastError(err);
    return ok;
}

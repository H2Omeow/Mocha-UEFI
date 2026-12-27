/* 像资源管理器那样执行一个文件的右键菜单项：verb.exe 动词 完整路径。verb.exe close 窗口标题：关掉一个窗口 */
#include "../../src/win/win.h"
void mainCRTStartup(void) {
    struct { u32 cb, mask; HANDLE hwnd; const wchar *verb, *file, *params, *dir; u32 show; HANDLE inst; void *idl; const wchar *cls; HANDLE key; u32 hot; HANDLE mon, process; } s = { 0 };
    BOOL (*go)(void *) = (void *)GetProcAddress(LoadLibraryExW(L"shell32.dll", 0, 0), "ShellExecuteExW");
    wchar *p = GetCommandLineW(), *verb;
    while (*p && *p != ' ') p++;
    while (*p == ' ') p++;
    verb = p;
    while (*p && *p != ' ') p++;
    if (*p) *p++ = 0;
    if (verb[0] == 'c' && verb[1] == 'l') {
        HANDLE u = LoadLibraryExW(L"user32.dll", 0, 0), (*find)(const wchar *, const wchar *) = (void *)GetProcAddress(u, "FindWindowW");
        BOOL (*post)(HANDLE, u32, u32, u32) = (void *)GetProcAddress(u, "PostMessageW");
        HANDLE w = find(0, p);
        ExitProcess(w && post(w, 16, 0, 0) ? 0 : 1);
    }
    if (verb[0] == 'p' && verb[1] == 'i') {                /* pick 十六进制标志：直接试系统的打开文件窗口 */
        struct { u32 size; HANDLE owner, inst; const wchar *filter; wchar *custom; u32 ncustom, index; wchar *file; u32 nfile; wchar *title; u32 ntitle; const wchar *dir, *caption; u32 flags; u16 off, ext; const wchar *def; void *data, *hook; const wchar *tmpl; void *r1; u32 r2, ex; } o;
        static wchar name[300];
        HANDLE d = LoadLibraryExW(L"comdlg32.dll", 0, 0);
        BOOL (*open)(void *) = (void *)GetProcAddress(d, "GetOpenFileNameW");
        u32 flags = 0;
        for (; *p; p++) flags = flags << 4 | (*p <= '9' ? *p - '0' : (*p | 32) - 'a' + 10);
        for (u32 k = 0; k < sizeof o; k++) ((volatile u8 *)&o)[k] = 0;
        o.size = sizeof o; o.filter = L"exe\0*.exe\0"; o.file = name; o.nfile = 300; o.flags = flags;
        ExitProcess(open(&o) ? 0 : 1);
    }
    s.cb = sizeof s; s.mask = 0x500; s.verb = verb; s.file = p; s.show = 1;      /* 等启动完再返回，不弹错误窗口 */
    ExitProcess(go(&s) ? 0 : GetLastError());
}

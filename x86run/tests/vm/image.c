/* 系统内核肯不肯把 x86 的 DLL 当“映像”映射（用到哪页读哪页、进程间共用），会不会替我们改地址：image.exe 文件… */
#include "../../src/win/win.h"
static HANDLE out;
static char line[600];
static u32 n;
static void str(const char *s) { while (*s && n < 590) line[n++] = *s++; }
static void hex(u32 v) { for (int i = 28; i >= 0; i -= 4) line[n++] = "0123456789abcdef"[v >> i & 15]; line[n++] = ' '; }
static void flush(void) { u32 w; str("\r\n"); WriteFile(out, line, n, &w, 0); n = 0; }
static const wchar *base_name_(const wchar *p) { const wchar *b = p; for (; *p; p++) if (*p == 92) b = p + 1; return b; }
static u32 rd(u32 a) { return *(volatile u32 *)a; }
static void look(u8 *b, u32 want) {
    u32 e = (u32)b + rd((u32)b + 60), base = rd(e + 52), size = rd(e + 80), rel = rd(e + 0xa0), sec = e + 24 + (rd(e + 20) & 0xffff), old;
    str("  base "); hex((u32)b); str("header says "); hex(base); str("wanted "); hex(want);
    if (rel) { u32 at = (u32)b + rel, p = rd(at) + (rd(at + 8) & 0xfff), v = rd((u32)b + p); str("reloc'd value "); hex(v); str(v - (u32)b < size ? "fits map " : v - base < size ? "fits header " : "fits neither "); }
    flush();
    struct memory_info mi;
    for (u32 k = 0; k < 3; k++) {
        u32 a = (u32)b + rd(sec + 40 * k + 12);
        VirtualQuery((void *)a, &mi, sizeof mi);
        str("  section flags "); hex(rd(sec + 40 * k + 36)); str("prot "); hex(mi.protect); str("size "); hex(mi.size); str("type "); hex(mi.type);
        str("-> readonly "); hex((u32)VirtualProtect((void *)a, 4096, PAGE_READONLY, &old)); hex(old); str("-> writecopy "); hex((u32)VirtualProtect((void *)a, 4096, PAGE_WRITECOPY, &old)); hex(old); flush();
    }
}
void mainCRTStartup(void) {
    wchar *p = GetCommandLineW(), name[300];
    int full = 0;
    out = GetStdHandle((u32)-11);
    while (*p && *p != ' ') p++;
    while (*p) {
        while (*p == ' ') p++;
        u32 k = 0;
        while (*p && *p != ' ') name[k++] = *p++;
        name[k] = 0;
        if (name[0] == '+') { full = 1; continue; }        /* 后面的文件用普通映像方式 */
        if (!k) break;
        HANDLE f = CreateFileW(name, 0x80000000, 5, 0, 3, 0, 0);
        u32 t = GetTickCount();
        HANDLE s = CreateFileMappingW(f, 0, PAGE_READONLY | (full ? 0x1000000 : 0x11000000), 0, 0, 0);      /* SEC_IMAGE / SEC_IMAGE_NO_EXECUTE */
        str("section "); hex((u32)s); hex(s ? 0 : GetLastError()); str("ms "); hex(GetTickCount() - t); for (const wchar *q = base_name_(name); *q; q++) line[n++] = (char)*q; flush();
        if (!s) continue;
        for (u32 way = 0; way < 6; way++) {
            static const char *const w[] = { "copy anywhere", "copy at 25000000", "read anywhere", "copy at 33000000 (second)", "read at 400000", "read at 400000 after reserve" };
            u32 want = way == 1 ? 0x25000000 : way == 3 ? 0x33000000 : way > 3 ? 0x400000 : 0;
            if (way == 5) { void *r = VirtualAlloc((void *)want, 0x60b000, MEM_RESERVE, PAGE_READWRITE); str("reserve "); hex((u32)r); hex(r ? 0 : GetLastError()); str("free "); hex((u32)VirtualFree(r, 0, MEM_RELEASE)); flush(); }
            t = GetTickCount();
            u8 *b = MapViewOfFileEx(s, way == 2 || way > 3 ? 4 : 1, 0, 0, 0, (void *)want);
            u32 e = b ? 0 : GetLastError();
            str(w[way]); str(": "); hex((u32)b); hex(e); str("ms "); hex(GetTickCount() - t); flush();
            if (!b) continue;
            look(b, want);
            if (way == 0) {                                /* 摸遍每一页要多久；执行会不会出错 */
                u32 size = rd((u32)b + rd((u32)b + 60) + 80), x = 0;
                t = GetTickCount();
                for (u32 at = 0; at < size; at += 4096) x += rd((u32)b + at);
                str("  touch all ms "); hex(GetTickCount() - t); hex(x); flush();
            }
            if (way != 1) UnmapViewOfFile(b);
        }
    }
    ExitProcess(0);
}

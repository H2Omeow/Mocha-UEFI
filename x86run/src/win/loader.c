/* x86 PE 载入器：映射、重定位、导入、TLS、DllMain，以及模块查找规则。 */
#include "x86run.h"

struct module *g_modules, *g_exe, *g_rt;                   /* g_modules 按载入顺序，最新的在前 */
wchar g_x86dir[520];
static struct critsec ldr_lock;
static u32 ntls;
static const u8 rt_image[] = {
#include "x86rt.inc"
};

struct source { HANDLE file; const u8 *mem; u32 size; };
static int src_read(struct source *s, u32 off, void *to, u32 n) {
    if (!n) return 1;
    if (s->mem) { if (off > s->size || n > s->size - off) return 0; memcpy(to, s->mem + off, n); return 1; }
    u32 got;
    return SetFilePointer(s->file, (s32)off, 0, 0) == off && ReadFile(s->file, to, n, &got, 0) && got == n;
}
static struct nt_headers *nt_of(const u8 *base) { return (struct nt_headers *)(base + ((const struct dos_header *)base)->lfanew); }
static struct section *sections_of(struct nt_headers *h) { return (struct section *)((u8 *)h + 24 + h->opt_size); }

u32 pe_machine(const wchar *path, u32 *subsystem, u32 *is_net) {
    u8 buf[1024];
    struct source s = { CreateFileW(path, 0x80000000, 5, 0, 3, 0, 0), 0, 0 };
    if (s.file == INVALID_HANDLE) return 0;
    u32 got = 0, r = 0;
    ReadFile(s.file, buf, sizeof buf, &got, 0);
    const struct dos_header *d = (const struct dos_header *)buf;
    if (got >= 64 && d->magic == 0x5a4d) {
        struct nt_headers h;
        memset(&h, 0, sizeof h);
        if (d->lfanew < 0x10000000 && src_read(&s, d->lfanew, &h, sizeof h) && h.sig == 0x4550) {
            r = h.machine;
            if (subsystem) *subsystem = h.subsystem;
            if (is_net) *is_net = h.magic == 0x10b && h.ndirs > DIR_COM && h.dir[DIR_COM].rva != 0;
        }
    }
    CloseHandle(s.file);
    return r;
}

struct module *module_at(u32 a) {
    for (struct module *m = g_modules; m; m = m->next) if (a - (u32)m->base < m->size) return m;
    return NULL;
}
struct module *module_named(const wchar *name) {
    const wchar *b = base_name(name);
    int full = b != name;
    wchar tmp[280];
    wcpy(tmp, b, 270);
    u32 n = wlen(tmp);
    int dot = 0;
    for (u32 k = 0; k < n; k++) if (tmp[k] == '.') dot = 1;
    if (!dot) wcat(tmp, L".dll", 280); else if (n && tmp[n - 1] == '.') tmp[n - 1] = 0;
    for (struct module *m = g_modules; m; m = m->next) if (!m->is_rt && !wicmp(m->name, tmp)) {
        if (full) { wchar f[520]; if (GetFullPathNameW(name, 520, f, 0) && wicmp(f, m->path)) { u32 fl = wlen(f); wcat(f, dot ? L"" : L".dll", 520); (void)fl; if (wicmp(f, m->path)) continue; } }
        return m;
    }
    return NULL;
}

/* ---------------------------------------------------------------- 映射 */
/* 把文件内容写到 b，地址按将来放在 base 处改好 */
static int fill_image(struct source *s, const struct nt_headers *h, u8 *b, u32 base, u32 size) {
    u32 fs = s->mem ? ~0u : GetFileSize(s->file, 0), hs = h->headers_size < size ? h->headers_size : size;
    if (!src_read(s, 0, b, hs < fs ? hs : fs)) return 0;
    struct section *sec = sections_of(nt_of(b));
    for (u32 k = 0; k < h->sections; k++) {
        u32 n = sec[k].raw_size, room = sec[k].rva < size ? size - sec[k].rva : 0, vs = (sec[k].vsize + 4095) & ~4095u, raw = sec[k].raw & ~511u;
        if (sec[k].vsize && n > vs) n = vs;
        if (n > room) n = room;
        if (raw >= fs) n = 0; else if (n > fs - raw) n = fs - raw;
        if (n && !src_read(s, raw, b + sec[k].rva, n)) return 0;
    }
    u32 delta = base - h->image_base;
    if (delta) {
        u32 at = h->dir[DIR_RELOC].rva, end = at + h->dir[DIR_RELOC].size;
        while (at + 8 <= end && at + 8 <= size) {
            u32 page = *(u32 *)(b + at), n = *(u32 *)(b + at + 4);
            if (n < 8) break;
            for (u32 k = 8; k + 2 <= n && at + k + 2 <= size; k += 2) {
                u32 e = *(u16 *)(b + at + k), p = page + (e & 0xfff);
                if (e >> 12 == 3 && p + 4 <= size) st32((u32)b + p, ld32((u32)b + p) + delta);
                else if (e >> 12 == 1 && p + 2 <= size) st16((u32)b + p, ld16((u32)b + p) + (delta >> 16));
                else if (e >> 12 == 2 && p + 2 <= size) st16((u32)b + p, ld16((u32)b + p) + delta);
            }
            at += n;
        }
        nt_of(b)->image_base = base;
    }
    return 1;
}
/* 能不能换地址。没有重定位表、但带“可随机地址”标记的库，里面没有绝对地址，可以直接搬 */
static int is_fixed(const struct nt_headers *h) { return h->flags & 1 || (!h->dir[DIR_RELOC].rva && !(h->dll_flags & 0x40)); }
/* 大的库（例如一百多 MB 的 libcef.dll）由第一个进程装好，放进有名字的共享内存；同一程序的其他进程用写时复制映射到同一地址，
   不用再读一遍，也不用再占一份内存。任何一步不成就返回 0，照常各装各的 */
enum { SHARE_MIN = 4 << 20 };
struct shared { u32 ready, base; };
static u8 *map_shared(struct source *s, const wchar *path, const struct nt_headers *h, u32 size) {
    u32 time[2], id[2] = { 0x811c9dc5, size };
    wchar name[40] = L"Local\\x86run-m-";
    if (s->mem || size < SHARE_MIN || !GetFileTime(s->file, 0, 0, time)) return NULL;
    for (const wchar *p = path; *p; p++) { id[0] = (id[0] ^ lower(*p)) * 0x01000193; id[1] = (id[1] ^ id[0] >> 7) * 0x01000193; }
    id[0] = (id[0] ^ time[0]) * 0x01000193; id[1] = (id[1] ^ time[1] ^ GetFileSize(s->file, 0)) * 0x01000193;
    u32 n = wlen(name), kind = n - 2;
    for (u32 k = 0; k < 16; k++) name[n++] = (wchar)"0123456789abcdef"[id[k >> 3] >> (28 - 4 * (k & 7)) & 15];
    name[n] = 0;
    HANDLE mx = CreateMutexW(0, 0, name), hs = 0;
    name[kind] = 'i';
    HANDLE hi = CreateFileMappingW(INVALID_HANDLE, 0, PAGE_READWRITE, 0, 4096, name);
    struct shared *v = hi ? MapViewOfFileEx(hi, 2, 0, 0, 0, 0) : 0;
    u8 *b = NULL;
    u32 w = mx && v ? WaitForSingleObject(mx, 180000) : ~0u;
    if (w == 0 || w == 0x80) {
        name[kind] = 's';
        hs = CreateFileMappingW(INVALID_HANDLE, 0, PAGE_READWRITE, 0, size, name);
        if (hs && !v->ready) {
            int fixed = is_fixed(h);
            u8 *at = VirtualAlloc((void *)h->image_base, size, MEM_RESERVE, PAGE_READWRITE);
            /* 系统自己挑的低地址在别的进程里常常已经有堆或线程栈，所以从平时没人用的地方找 */
            for (u32 p = 0x20000000 + (id[0] & 0xff) * 0x100000; !at && !fixed && p < 0x58000000; p += 0x1000000) at = VirtualAlloc((void *)p, size, MEM_RESERVE, PAGE_READWRITE);
            if (!at && !fixed) at = VirtualAlloc(0, size, MEM_RESERVE, PAGE_READWRITE);
            u8 *t = at ? MapViewOfFileEx(hs, 2, 0, 0, 0, 0) : 0;       /* 先占着 at 再映射，免得正好落在那里 */
            if (at) VirtualFree(at, 0, MEM_RELEASE);
            if (t) {
                if (fill_image(s, h, t, (u32)at, size)) { v->base = (u32)at; __sync_synchronize(); v->ready = 1; }
                UnmapViewOfFile(t);
            }
        }
        if (hs && v->ready) {
            b = MapViewOfFileEx(hs, 1, 0, 0, 0, (void *)v->base);
            LOG("%S 用共享的一份，地址 %08x：%s", base_name(path), v->base, b ? "成功" : "地址被占，改为单独装入");
        }
        ReleaseMutex(mx);
    }
    if (v) UnmapViewOfFile(v);
    if (mx) CloseHandle(mx);
    if (!b) { if (hs) CloseHandle(hs); if (hi) CloseHandle(hi); }      /* 成功时两个句柄一直留着，后来的进程才找得到 */
    return b;
}
/* 按需读一次只读 32 KB 左右，从慢的盘（TF 卡、U 盘）冷启动时次数太多。不太大的库映射后让系统大块地提前读进来；
   已经在内存里的页系统会自己跳过。资源段多半用不全，不提前读；很大的库（浏览器内核上百 MB）也不 */
enum { PREFETCH_MAX = 32 << 20 };
static void prefetch(u8 *b) {
    static BOOL (*go)(HANDLE, u32, void *, u32);
    static u32 asked;
    struct { void *at; u32 bytes; } r[16];
    struct nt_headers *h = nt_of(b);
    const struct section *sh = sections_of(h);
    u32 n = 0, sum = 0;
    if (!asked) { go = (void *)GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "PrefetchVirtualMemory"); asked = 1; }
    for (u32 k = 0; k < h->sections && n < sizeof r / sizeof *r; k++) {
        u32 bytes = sh[k].vsize < sh[k].raw_size ? sh[k].vsize : sh[k].raw_size;
        if (!bytes || sh[k].rva == h->dir[DIR_RESOURCE].rva || sh[k].flags & 0x02000000) continue;
        r[n].at = b + sh[k].rva; r[n++].bytes = bytes; sum += bytes;
    }
    if (go && n && sum <= PREFETCH_MAX) go(CURRENT_PROCESS, n, r, 0);
}
/* 最省的办法：让系统内核按“不会执行的映像”映射（SEC_IMAGE_NO_EXECUTE，x86 的文件它也肯）。用到哪页才读哪页，各进程自动共用，
   可随机地址的库由内核统一挑一个地址并在读入时改好重定位。写时复制的页要自己放开。地址被占等任何一步不成就返回 0，照旧读文件 */
static u8 *map_by_kernel(struct source *s, const wchar *path, const struct nt_headers *h, u32 size, u32 reserved) {
    /* 不能搬动的 EXE（不是 DLL）系统一概不肯映射，错误 623 */
    if (s->mem || h->sect_align < 4096 || h->file_align < 512 || (h->flags & 0x2001) == 1) return NULL;
    HANDLE hs = CreateFileMappingW(s->file, 0, PAGE_READONLY | 0x11000000, 0, 0, 0);
    if (!hs) return NULL;
    u32 base = h->image_base;
    if (h->dll_flags & 0x40) {                             /* 内核挑的地址写在映射出来的文件头里 */
        const u8 *t = MapViewOfFileEx(hs, 4, 0, 0, 4096, 0);
        if (t) { base = nt_of(t)->image_base; UnmapViewOfFile(t); }
    }
    if (reserved && base == reserved) VirtualFree((void *)reserved, 0, MEM_RELEASE);
    u8 *b = MapViewOfFileEx(hs, 4, 0, 0, 0, (void *)base);
    CloseHandle(hs);
    if (b && nt_of(b)->image_base != (u32)b) { UnmapViewOfFile(b); b = NULL; }
    if (!b) {
        LOG("%S 不能映射到 %08x（%u），改为读入", base_name(path), base, GetLastError());
        if (reserved && base == reserved) VirtualAlloc((void *)reserved, size, MEM_RESERVE, PAGE_READWRITE);
    } else {
        if (reserved && base != reserved) VirtualFree((void *)reserved, 0, MEM_RELEASE);
        prefetch(b);
    }
    return b;
}
static u8 *map_image(struct source *s, const wchar *path, struct nt_headers *hdr, int *by_kernel) {
    struct dos_header d;
    struct nt_headers h;
    if (!src_read(s, 0, &d, sizeof d) || d.magic != 0x5a4d || !src_read(s, d.lfanew, &h, sizeof h) || h.sig != 0x4550 || h.machine != 0x14c || h.magic != 0x10b) { SetLastError(ERROR_BAD_EXE_FORMAT); return NULL; }
    u32 size = (h.image_size + 4095) & ~4095u;
    int first = !s->mem && h.image_base == g_launch.base && !g_exe;    /* 主程序的地址由启动器在子进程里预先占好 */
    u8 *b = map_by_kernel(s, path, &h, size, first ? g_launch.base : 0);
    *by_kernel = b != NULL;
    if (!b && !first) b = map_shared(s, path, &h, size);
    if (!b) {
        b = VirtualAlloc((void *)h.image_base, size, first ? MEM_COMMIT : MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
        if (!b) {
            if (is_fixed(&h)) {
                struct memory_info mi;
                VirtualQuery((void *)h.image_base, &mi, sizeof mi);
                LOG("%S 只能放在 %08x，已被占用（%08x 起 %x）", base_name(path), h.image_base, (u32)mi.alloc_base, mi.size);
                if (g_exe) { SetLastError(487); return NULL; }         /* 运行中载入的库：当作载入失败，由程序自己处理 */
                die(ERROR_BAD_EXE_FORMAT, "%S 只能放在地址 %08x，但那里已被占用（%08x 起 %x）。", base_name(path), h.image_base, (u32)mi.alloc_base, mi.size);
            }
            b = VirtualAlloc(0, size, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
            if (!b) return NULL;
        }
        if (!fill_image(s, &h, b, (u32)b, size)) { VirtualFree(b, 0, MEM_RELEASE); SetLastError(ERROR_BAD_EXE_FORMAT); return NULL; }
    }
    *hdr = *nt_of(b);
    return b;
}
/* 临时放开一段再写：内核映射的映像里，导入表常在只读的段里 */
static void make_writable(u32 at, u32 n, int on) {
    u32 old;
    if (n) VirtualProtect((void *)at, n, on ? PAGE_WRITECOPY : PAGE_READONLY, &old);
}
static void protect_image(struct module *m, int by_kernel) {
    struct nt_headers *h = nt_of(m->base);
    struct section *s = sections_of(h);
    u32 n = h->sections, old;
    code_hold(1); code_drop((u32)m->base, m->size, 1); code_hold(0);      /* 这段地址以前要是放过别的代码 */
    for (u32 p = (u32)m->base >> 12, k = 0; k < m->size >> 12; k++) g_page[p + k] = PG_GUEST;
    if (h->sect_align < 4096) { for (u32 p = (u32)m->base >> 12, k = 0; k < m->size >> 12; k++) g_page[p + k] |= PG_X; return; }
    for (u32 k = 0; k < n; k++) {
        u32 vs = s[k].vsize ? s[k].vsize : s[k].raw_size, fl = s[k].flags;
        if (!vs || s[k].rva >= m->size) continue;
        vs = (vs + 4095) & ~4095u;
        if (vs > m->size - s[k].rva) vs = m->size - s[k].rva;
        if (fl & 0x20000000 || fl & 0x20) for (u32 j = 0; j < vs >> 12; j++) g_page[(((u32)m->base + s[k].rva) >> 12) + j] |= PG_X;
        if (by_kernel && fl & 0x80000000) VirtualProtect(m->base + s[k].rva, vs, PAGE_WRITECOPY, &old);
        else if (!(fl & 0x80000000) && VirtualProtect(m->base + s[k].rva, vs, PAGE_READONLY, &old)) for (u32 j = 0; j < vs >> 12; j++) g_page[(((u32)m->base + s[k].rva) >> 12) + j] |= PG_RO;
    }
    if (!by_kernel) VirtualProtect(m->base, 4096, PAGE_READONLY, &old);
}

/* ---------------------------------------------------------------- 系统模块 */
struct sysmod { struct sysmod *next; HANDLE h; char name[64]; };
static struct sysmod *sysmods;
static const char *sys_name(HANDLE h) {
    for (struct sysmod *s = sysmods; s; s = s->next) if (s->h == h) return s->name;
    struct sysmod *s = alloc(sizeof *s);
    wchar w[520];
    s->h = h;
    if (GetModuleFileNameW(h, w, 520)) { const wchar *b = base_name(w); u32 k; for (k = 0; b[k] && k < 63; k++) s->name[k] = (char)lower(b[k]); }
    s->next = sysmods;
    sysmods = s;
    return s->name;
}
static u32 number(char *d, u32 v) { u32 n = 0; d[n++] = '#'; for (u32 p = 10000; p; p /= 10) if (v >= p || p == 1) d[n++] = (char)('0' + v / p % 10); d[n] = 0; return n; }

/* 系统模块里的函数：给出客户可以调用的桩地址 */
enum { NCACHE = 8192 };
static struct { HANDLE h; u32 hash, addr; } *cache;
static u32 name_hash(u32 h, const char *s) { h ^= 0x811c9dc5; while (*s) h = (h ^ (u8)*s++) * 0x01000193; return h; }
static const char *export_name(const u8 *b, u32 ord) {     /* 序号对应的名字 */
    const struct nt_headers *h = nt_of(b);
    const struct export_dir *e = (const struct export_dir *)(b + h->dir[DIR_EXPORT].rva);
    if (!h->dir[DIR_EXPORT].rva || ord < e->base || ord - e->base >= e->nfuncs) return NULL;
    const u16 *o = (const u16 *)(b + e->ords);
    for (u32 k = 0; k < e->nnames; k++) if (o[k] == ord - e->base) return (const char *)b + ((const u32 *)(b + e->names))[k];
    return NULL;
}
/* 地址在不在系统库的代码段里。认识的代码段记下来，不用每个函数都问一次内核 */
static int in_sys_code(u32 f) {
    static struct { u32 lo, hi; } known[64];
    static u32 n;
    struct memory_info mi;
    for (u32 k = 0; k < 64 && known[k].hi; k++) if (f >= known[k].lo && f < known[k].hi) return 1;
    if (!VirtualQuery((void *)f, &mi, sizeof mi)) return 1;
    if (!(mi.protect & 0xf0)) return 0;
    if (mi.type == MEM_IMAGE) {
        const u8 *b = mi.alloc_base;
        struct section *s = sections_of(nt_of(b));
        for (u32 k = 0; k < nt_of(b)->sections; k++) if (s[k].flags & 0x20000000 && !(s[k].flags & 0x80000000) && f - (u32)b - s[k].rva < s[k].vsize) {
            known[n & 63].hi = 0; known[n & 63].lo = (u32)b + s[k].rva; known[n++ & 63].hi = (u32)b + s[k].rva + s[k].vsize;
            break;
        }
    }
    return 1;
}
static u32 sys_proc(HANDLE h, const char *name) {
    char num[12];
    const char *dll = sys_name(h), *key = name;
    if ((u32)name < 65536) {
        const char *nm = ((u32)h & 3) ? NULL : export_name(h, (u32)name);
        number(num, (u32)name);
        key = nm ? nm : num;
    }
    u32 hash = name_hash((u32)h, key), k = hash & (NCACHE - 1);
    if (!cache) cache = alloc(NCACHE * sizeof *cache);
    if (cache[k].h == h && cache[k].hash == hash) return cache[k].addr;
    u32 r = key[0] != '#' ? rt_proc(key) : 0;              /* x86 一侧自己实现的 */
    if (!r) {
        const struct over *v = key[0] != '#' ? over_find(key) : NULL;
        void *f = GetProcAddress(h, name);
        if (v) r = native_new((void *)v->fn, v->sig, dll, key, 1)->stub;
        else if (f) {
            const char *sig = sig_find(dll, key);
            /* 导出的是数据，不是函数：不在可执行的页里；或者在代码段里但最低位是 0（函数都是 Thumb，最低位是 1），例如 IID_ITextServices */
            if ((!sig && !((u32)f & 1)) || !in_sys_code((u32)f)) r = (u32)f;
            else r = native_new(f, sig, dll, key, 0)->stub;
        } else return 0;
    }
    cache[k].h = h; cache[k].hash = hash; cache[k].addr = r;
    return r;
}

/* ---------------------------------------------------------------- 导出 */
static void add_dep(struct module *m, u32 base) {
    struct module *d = base ? module_at(base) : 0;
    if (!d || d == m || !m) return;
    for (u32 k = 0; k < m->ndep; k++) if (m->dep[k] == d) return;
    if (!(m->ndep & 15)) {
        struct module **v = alloc((m->ndep + 16) * sizeof *v);
        if (m->ndep) { memcpy(v, m->dep, m->ndep * sizeof *v); release(m->dep); }
        m->dep = v;
    }
    m->dep[m->ndep++] = d;
}
static u32 forward(struct module *m, const char *s) {
    char dll[128], fn[256];
    u32 n = 0, dot = 0;
    for (u32 k = 0; s[k]; k++) if (s[k] == '.') dot = k;
    for (; n < dot && n < 120; n++) dll[n] = s[n];
    dll[n] = 0;
    for (n = 0; s[dot + 1 + n] && n < 255; n++) fn[n] = s[dot + 1 + n];
    fn[n] = 0;
    wchar w[140];
    widen(w, dll, 130);
    u32 h = load_dll(w, m, 0);
    add_dep(m, h);
    if (!h) return 0;
    if (fn[0] == '#') { u32 v = 0; for (u32 k = 1; fn[k]; k++) v = v * 10 + (u32)(fn[k] - '0'); return get_proc(h, (const char *)v); }
    return get_proc(h, fn);
}
static u32 guest_proc(struct module *m, const char *name) {
    const u8 *b = m->base;
    const struct nt_headers *h = nt_of(b);
    if (h->ndirs <= DIR_EXPORT || !h->dir[DIR_EXPORT].rva) return 0;
    const struct export_dir *e = (const struct export_dir *)(b + h->dir[DIR_EXPORT].rva);
    const u32 *f = (const u32 *)(b + e->funcs), *nm = (const u32 *)(b + e->names);
    const u16 *o = (const u16 *)(b + e->ords);
    u32 idx = ~0u;
    if ((u32)name < 65536) idx = (u32)name - e->base;
    else {
        u32 lo = 0, hi = e->nnames;
        while (lo < hi) { u32 k = (lo + hi) >> 1; int c = scmp((const char *)b + nm[k], name); if (!c) { idx = o[k]; break; } if (c < 0) lo = k + 1; else hi = k; }
        if (idx == ~0u) for (u32 k = 0; k < e->nnames; k++) if (!scmp((const char *)b + nm[k], name)) { idx = o[k]; break; }
    }
    if (idx >= e->nfuncs || !f[idx]) return 0;
    if (f[idx] >= h->dir[DIR_EXPORT].rva && f[idx] < h->dir[DIR_EXPORT].rva + h->dir[DIR_EXPORT].size) return forward(m, (const char *)b + f[idx]);
    return (u32)b + f[idx];
}
u32 get_proc(u32 mod, const char *name) {
    struct module *m = module_at(mod);
    u32 r;
    EnterCriticalSection(&ldr_lock);
    r = m ? guest_proc(m, name) : sys_proc((HANDLE)mod, name);
    LeaveCriticalSection(&ldr_lock);
    if (!r) SetLastError(ERROR_PROC_NOT_FOUND);
    return r;
}
u32 rt_proc(const char *name) { return g_rt ? guest_proc(g_rt, name) : 0; }

/* ---------------------------------------------------------------- 导入 */
static u32 missing_stub(const char *dll, const char *name) {
    struct native *n = native_new(0, "S", dll, name, 0);
    n->missing = 1;
    return n->stub;
}
static int exe_running;                                    /* 程序依赖的库都初始化完了 */
static int exe_ready;                                      /* 程序本身已经装好，之后缺库只是那次 LoadLibrary 失败 */
/* 纯 .NET 托管代码的库：系统不解析它的导入，也不调用入口 */
static int managed_only(struct nt_headers *h, u8 *b) { return h->magic == 0x10b && h->ndirs > DIR_COM && h->dir[DIR_COM].rva && ld32((u32)b + h->dir[DIR_COM].rva + 16) & 5; }
static int bind_imports(struct module *m) {
    struct nt_headers *h = nt_of(m->base);
    if (h->ndirs <= DIR_IMPORT || !h->dir[DIR_IMPORT].rva) return 1;
    for (struct import_desc *d = (struct import_desc *)(m->base + h->dir[DIR_IMPORT].rva); d->name && d->iat; d++) {
        u32 at = (u32)m->base + d->iat, n = 0;
        int ro = m->by_kernel && g_page[at >> 12] & PG_RO;
        if (ro) { while (ld32(at + n)) n += 4; make_writable(at, n, 1); }
        const char *dll = (const char *)m->base + d->name;
        wchar w[260];
        widen(w, dll, 260);
        u32 mod = load_dll(w, m, 0);
        add_dep(m, mod);
        if (!mod) {
            u32 e = GetLastError();
            LOG("%S 需要的 %s 载入失败，错误 %u", m->name, dll, e);
            if (exe_ready) { SetLastError(e == ERROR_FILE_NOT_FOUND ? ERROR_MOD_NOT_FOUND : e); return 0; }
            die(e, "%S 需要 %s，但是找不到能用的版本（错误 %u）。\n如果是运行库，请把 x86 版放到程序目录或 x86run 的 x86 目录。", m->name, dll, e);
        }
        u32 *iat = (u32 *)(m->base + d->iat), *th = d->thunks ? (u32 *)(m->base + d->thunks) : iat;
        for (; *th; th++, iat++) {
            u32 v = *th;
            const char *name = v >> 31 ? (const char *)(v & 0xffff) : (const char *)m->base + v + 2;
            u32 a = get_proc(mod, name);
            if (!a) {
                char num[12];
                if (v >> 31) { number(num, v & 0xffff); name = num; }
                LOG("%S 导入的 %s!%s 不存在", m->name, dll, name);
                a = missing_stub(dll, name);
            }
            *iat = a;
        }
        if (ro) make_writable(at, n, 0);
    }
    return 1;
}

/* ---------------------------------------------------------------- TLS */
static void tls_one(struct thread *t, struct module *m) {
    if (!m->tls_index) return;
    if (!t->tls) { t->tls = alloc(256 * sizeof(void *)); ((struct teb *)t->teb)->tls = t->tls; }
    u32 k = m->tls_index - 1;
    if (t->tls[k]) return;
    u8 *p = alloc(m->tls_size + m->tls_zero + 16);
    memcpy(p, (void *)m->tls_data, m->tls_size);
    t->tls[k] = p;
}
void tls_setup(struct thread *t) { for (struct module *m = g_modules; m; m = m->next) tls_one(t, m); }
static void read_tls(struct module *m) {
    struct nt_headers *h = nt_of(m->base);
    if (h->ndirs <= DIR_TLS || !h->dir[DIR_TLS].rva) return;
    struct tls_dir *d = (struct tls_dir *)(m->base + h->dir[DIR_TLS].rva);
    if (ntls >= 255) die(1, "TLS 模块太多");
    m->tls_index = ++ntls;
    m->tls_data = d->start; m->tls_size = d->end - d->start; m->tls_zero = d->zero; m->tls_cb = d->callbacks;
    if (d->index) { int ro = m->by_kernel && g_page[d->index >> 12] & PG_RO; if (ro) make_writable(d->index, 4, 1); st32(d->index, m->tls_index - 1); if (ro) make_writable(d->index, 4, 0); }
    for (struct thread *t = g_threads; t; t = t->next) tls_one(t, m);
}
static void tls_callbacks(struct thread *t, struct module *m, u32 reason) {
    if (!m->tls_cb) return;
    for (u32 p = m->tls_cb, f; (f = ld32(p)); p += 4) { u32 a[3] = { (u32)m->base, reason, 0 }; guest_call(t, f, a, 3); }
}

/* ---------------------------------------------------------------- 载入 */
static struct module *add_module(u8 *b, const wchar *path, struct nt_headers *h) {
    struct module *m = alloc(sizeof *m);
    m->base = b; m->size = (h->image_size + 4095) & ~4095u;
    m->entry = h->entry ? (u32)b + h->entry : 0;
    m->refs = 1;
    wcpy(m->path, path, 520);
    m->name = base_name(m->path);
    m->next = g_modules;
    g_modules = m;
    LOG("载入 x86 %S 到 %08x-%08x 入口 %08x", path, (u32)b, (u32)b + m->size, m->entry);
    return m;
}
static void unmap_module(struct module *m);
static struct module *load_file(const wchar *path, int exe) {
    struct source s = { CreateFileW(path, 0x80000000, 5, 0, 3, 0x08000000, 0), 0, 0 };
    struct nt_headers h;
    if (s.file == INVALID_HANDLE) return NULL;
    int by_kernel;
    u8 *b = map_image(&s, path, &h, &by_kernel);
    CloseHandle(s.file);
    if (!b) return NULL;
    struct module *m = add_module(b, path, &h);
    m->by_kernel = (u8)by_kernel;
    if (by_kernel) protect_image(m, 1);                    /* 映像本来就只读，先把可写的段放开 */
    if (exe) { m->is_exe = 1; m->refs = -1; g_exe = m; prepare_exe(m); }
    if (!exe && managed_only(&h, b)) m->entry = 0;
    else if (!bind_imports(m)) { u32 e = GetLastError(); unmap_module(m); SetLastError(e); return NULL; }
    read_tls(m);
    if (!by_kernel) protect_image(m, 0);
    return m;
}
struct module *load_exe(const wchar *path) { return load_file(path, 1); }

/* 先初始化依赖的库，再初始化它自己。DllMain 里可以再载入别的库：只会动到那个库和它依赖的，不碰还在排队的 */
static u32 norder;
static u32 init_tree(struct thread *t, struct module *m) {
    u32 ok = 1;
    if (m->inited || m->is_exe || m->is_rt) return 1;
    m->inited = 1;
    for (u32 k = 0; k < m->ndep; k++) ok &= init_tree(t, m->dep[k]);
    m->order = ++norder;
    tls_callbacks(t, m, DLL_PROCESS_ATTACH);
    u32 a[3] = { (u32)m->base, DLL_PROCESS_ATTACH, !exe_running };
    if (m->entry && !(u8)guest_call(t, m->entry, a, 3)) { LOG("%S 的 DllMain 返回失败", m->name); ok = 0; }
    return ok;
}
u32 run_dll_inits(struct thread *t, u32 base) {
    u32 ok = 1;
    EnterCriticalSection(&ldr_lock);
    struct module *m = base ? module_at(base) : g_exe;
    exe_ready = 1;
    if (base) { if (m) ok = init_tree(t, m); }
    else {
        for (u32 k = 0; k < m->ndep; k++) ok &= init_tree(t, m->dep[k]);
        exe_running = 1;
    }
    LeaveCriticalSection(&ldr_lock);
    return ok;
}
/* 初始化过的模块，按初始化的先后排好；程序本身排在最后 */
static u32 in_order(struct module **v, u32 max) {
    u32 n = 0, k;
    for (struct module *m = g_modules; m; m = m->next) {
        if (m->is_rt || (!m->order && !m->is_exe) || n == max) continue;
        for (k = n++; k && !m->is_exe && (v[k - 1]->is_exe || v[k - 1]->order > m->order); k--) v[k] = v[k - 1];
        v[k] = m;
    }
    return n;
}
void modules_thread(struct thread *t, u32 reason) {
    struct module *v[256];
    EnterCriticalSection(&ldr_lock);
    u32 n = in_order(v, 256);
    for (u32 j = 0; j < n; j++) {
        struct module *m = v[reason == DLL_THREAD_ATTACH ? j : n - 1 - j];
        tls_callbacks(t, m, reason);
        if (m->is_exe || m->quiet || !m->entry) continue;
        u32 a[3] = { (u32)m->base, reason, 0 };
        guest_call(t, m->entry, a, 3);
    }
    LeaveCriticalSection(&ldr_lock);
}
void modules_detach(struct thread *t) {                    /* 后初始化的先清理：依赖别人的总在被依赖的前面 */
    struct module *v[256];
    for (u32 n = in_order(v, 256); n--; ) {
        struct module *m = v[n];
        m->order = 0;
        tls_callbacks(t, m, DLL_PROCESS_DETACH);
        u32 a[3] = { (u32)m->base, DLL_PROCESS_DETACH, 1 };
        if (!m->is_exe && m->entry) guest_call(t, m->entry, a, 3);
    }
}
static void unmap_module(struct module *m) {
    for (struct module **p = &g_modules; *p; p = &(*p)->next) if (*p == m) { *p = m->next; break; }
    code_invalidate((u32)m->base, m->size);
    for (u32 p = (u32)m->base >> 12, k = 0; k < m->size >> 12; k++) g_page[p + k] = 0;
    if (!VirtualFree(m->base, 0, MEM_RELEASE)) UnmapViewOfFile(m->base);
    if (m->dep) release(m->dep);
    release(m);
}
void module_release(struct module *m) {
    EnterCriticalSection(&ldr_lock);
    if (m->refs > 0 && !--m->refs) {
        struct thread *t = cur_thread();
        LOG("卸载 %S", m->name);
        if (m->order) {
            m->order = 0;
            u32 a[3] = { (u32)m->base, DLL_PROCESS_DETACH, 0 };
            if (m->entry) guest_call(t, m->entry, a, 3);
            tls_callbacks(t, m, DLL_PROCESS_DETACH);
        }
        unmap_module(m);
    }
    LeaveCriticalSection(&ldr_lock);
}

/* ---------------------------------------------------------------- 找 DLL */
static int prefix(const wchar *s, const wchar *p) { for (; *p; s++, p++) if (lower(*s) != *p) return 0; return 1; }
/* 运行库：系统的 ARM 版和 x86 版的数据、可变参数、异常机制都不同，一定要 x86 的 */
static int is_runtime(const wchar *b) {
    static const wchar *const v[] = { L"msvcr", L"msvcp", L"ucrtbase", L"vcruntime", L"mfc", L"atl7", L"atl8", L"atl9", L"atl1", L"crtdll", L"concrt", L"vcomp", L"vccorlib", L"api-ms-win-crt-" };
    for (u32 k = 0; k < ARRAY_SIZE(v); k++) if (prefix(b, v[k])) return 1;
    return 0;
}
/* 系统规定只从系统目录取的库 */
static int is_known(const wchar *b) {
    static const wchar *const v[] = { L"kernel32.dll", L"kernelbase.dll", L"ntdll.dll", L"user32.dll", L"gdi32.dll", L"gdi32full.dll", L"win32u.dll", L"advapi32.dll", L"shell32.dll", L"ole32.dll", L"oleaut32.dll",
        L"comdlg32.dll", L"ws2_32.dll", L"shlwapi.dll", L"rpcrt4.dll", L"sechost.dll", L"setupapi.dll", L"imm32.dll", L"msctf.dll", L"psapi.dll", L"normaliz.dll", L"nsi.dll", L"combase.dll", L"clbcatq.dll" };
    for (u32 k = 0; k < ARRAY_SIZE(v); k++) if (!wicmp(b, v[k])) return 1;
    return prefix(b, L"api-ms-win-") || prefix(b, L"ext-ms-");
}
static int try_dir(wchar *out, const wchar *dir, const wchar *name) {
    if (!dir[0]) return 0;
    wcpy(out, dir, 520);
    u32 n = wlen(out);
    if (n && out[n - 1] != '\\') wcat(out, L"\\", 520);
    wcat(out, name, 520);
    return GetFileAttributesW(out) != ~0u && pe_machine(out, 0, 0) == 0x14c;
}
static void dir_of(wchar *d, const wchar *path) { wcpy(d, path, 520); d[base_name(d) - d] = 0; }

u32 load_dll(const wchar *name, const struct module *from, u32 flags) {
    wchar b[280], path[520], dir[520];
    const wchar *bn = base_name(name);
    u32 r = 0, n, dot = 0;
    wcpy(b, bn, 270);
    n = wlen(b);
    for (u32 k = 0; k < n; k++) if (b[k] == '.') dot = 1;
    if (!dot) wcat(b, L".dll", 280); else if (n && b[n - 1] == '.') b[n - 1] = 0;
    if (prefix(b, L"api-ms-win-crt-")) wcpy(b, L"ucrtbase.dll", 280);
    int crt = is_runtime(b);
    EnterCriticalSection(&ldr_lock);
    struct module *m = module_named(bn == name ? b : name);
    if (m) { if (m->refs > 0) m->refs++;                   /* 被别的库依赖也算一次，免得提前卸掉 */
        r = (u32)m->base; goto out; }
    path[0] = 0;
    if (bn != name) {                                      /* 带路径 */
        wcpy(path, name, 520);
        if (!dot) wcat(path, L".dll", 520);
        GetFullPathNameW(path, 520, dir, 0);
        wcpy(path, dir, 520);
        u32 mc = pe_machine(path, 0, 0);
        if (mc != 0x14c) {
            path[0] = 0;
            wchar sys[300];
            GetSystemDirectoryW(sys, 300);
            dir_of(dir, name);
            if (crt || mc == 0) goto search;               /* 例如 C:\Windows\System32\msvcrt.dll */
            r = (u32)LoadLibraryExW(name, 0, flags);
            goto out;
        }
    } else {
search:
        if (!is_known(b) || crt) {
            int ok = 0;
            if (from) { dir_of(dir, from->path); ok = try_dir(path, dir, b); }
            if (!ok && g_exe) { dir_of(dir, g_exe->path); ok = try_dir(path, dir, b); }
            if (!ok && crt) ok = try_dir(path, g_x86dir, b);
            if (!ok && !crt) { GetCurrentDirectoryW(520, dir); ok = try_dir(path, dir, b); }
            if (!ok) path[0] = 0;
        }
        if (!path[0] && !crt) {
            HANDLE h = LoadLibraryExW(b, 0, flags & ~8u);
            if (h) { LOG("系统库 %S 在 %08x", b, (u32)h); r = (u32)h; goto out; }
            if (!try_dir(path, g_x86dir, b) && (!SearchPathW(0, b, 0, 520, path, 0) || pe_machine(path, 0, 0) != 0x14c)) { SetLastError(ERROR_MOD_NOT_FOUND); goto out; }
        }
        if (!path[0]) { SetLastError(ERROR_MOD_NOT_FOUND); goto out; }
    }
    m = load_file(path, 0);
    r = m ? (u32)m->base : 0;
out:
    LeaveCriticalSection(&ldr_lock);
    return r;
}

void loader_init(void) {
    struct source s = { 0, rt_image, sizeof rt_image };
    struct nt_headers h;
    InitializeCriticalSection(&ldr_lock);
    int by_kernel;
    u8 *b = map_image(&s, L"x86rt.dll", &h, &by_kernel);
    if (!b) die(1, "内部的 x86 辅助库装不上");
    struct module *m = add_module(b, L"x86rt.dll", &h);
    m->refs = -1; m->is_rt = 1;
    g_rt = m;
    protect_image(m, 0);
    static const char *const slow[] = { "EnterCriticalSection", "LeaveCriticalSection", "AcquireSRWLockExclusive", "ReleaseSRWLockExclusive" };
    u32 *to = (u32 *)rt_proc("SlowPaths");
    for (u32 k = 0; k < ARRAY_SIZE(slow); k++) to[k] = native_new(GetProcAddress(GetModuleHandleW(L"kernel32.dll"), slow[k]), sig_find("kernel32.dll", slow[k]), "kernel32.dll", slow[k], 0)->stub;
}
void lock_loader(int on) { if (on) EnterCriticalSection(&ldr_lock); else LeaveCriticalSection(&ldr_lock); }

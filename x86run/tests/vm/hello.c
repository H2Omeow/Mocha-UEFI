#include "../../src/win/win.h"
static void put(const char *s) { u32 n = 0, k; while (s[n]) n++; WriteFile(GetStdHandle((u32)-11), s, n, &k, 0); }
static void hex(u32 v) { char b[12]; for (int i = 0; i < 8; i++) b[i] = "0123456789abcdef"[v >> (28 - 4 * i) & 15]; b[8] = ' '; b[9] = 0; put(b); }
static volatile u32 hit;
static s32 veh(struct exception_pointers *e) {
    if (e->rec->code == STATUS_ACCESS_VIOLATION && e->rec->params[0] == 8) {
        put("\r\nexec fault: addr "); hex(e->rec->params[1]); put("pc "); hex(e->ctx->pc); put("lr "); hex(e->ctx->lr); put("cpsr "); hex(e->ctx->cpsr); put("np "); hex(e->rec->nparams);
        hit++;
        e->ctx->pc = e->ctx->lr | 1; e->ctx->r[0] = 0x1234; e->ctx->cpsr |= 0x20;
        return -1;
    }
    put("other exception "); hex(e->rec->code); hex((u32)(uptr)e->rec->addr); put("\r\n");
    return 0;
}
void mainCRTStartup(void) {
    struct teb *t = cur_teb();
    put("hello from arm32\r\nimage base "); hex((u32)(uptr)t->peb->image_base); put("teb "); hex((u32)(uptr)t); put("stack "); hex((u32)(uptr)t->stack_base); hex((u32)(uptr)t->stack_limit); put("\r\n");
    struct ldr_entry *e = (struct ldr_entry *)t->peb->ldr->load.next;
    for (; (void *)e != (void *)&t->peb->ldr->load; e = (struct ldr_entry *)e->load.next) { hex((u32)(uptr)e->base); hex(e->size); hex(e->flags); u32 k; char b[64]; for (k = 0; k < e->name.len / 2 && k < 60; k++) b[k] = (char)e->name.s[k]; b[k] = 0; put(b); put("\r\n"); }
    AddVectoredExceptionHandler(1, veh);
    u8 *p = VirtualAlloc((void *)0x00400000, 0x100000, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    put("alloc 400000: "); hex((u32)(uptr)p); hex(GetLastError());
    if (!p) p = VirtualAlloc(0, 0x10000, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    for (int k = 0; k < 4; k++) { u32 (*f)(u32) = (u32 (*)(u32))(uptr)(p + 0x100 + k); put("call "); hex((u32)(uptr)f); u32 r = f(7); put(" ret "); hex(r); }
    u64 a, b, fr; QueryPerformanceFrequency(&fr); QueryPerformanceCounter(&a);
    put("\r\n"); QueryPerformanceCounter(&b); hex((u32)fr); hex((u32)(b - a));
    put("\r\nmemory map\r\n");
    struct memory_info mi; u32 ad = 0, last = 0;
    while (VirtualQuery((void *)(uptr)ad, &mi, sizeof mi)) { if (mi.state != MEM_FREE && (u32)(uptr)mi.alloc_base != last && ad < 0x2000000) { hex((u32)(uptr)mi.alloc_base); hex(mi.size); hex(mi.type); hex(mi.protect); put("\r\n"); last = (u32)(uptr)mi.alloc_base; } ad = (u32)(uptr)mi.base + mi.size; if (!ad) break; }
    ExitProcess(hit == 4 ? 0 : 1);
}

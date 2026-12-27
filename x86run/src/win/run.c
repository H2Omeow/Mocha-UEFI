/* 执行 x86 代码：代码块缓存、自改代码、异常接管、系统回调的入口。
 *
 * 客户内存从来不给“可执行”权限，所以系统代码把 x86 函数地址当函数指针调用时一定产生执行故障，
 * 在向量化异常处理里认出来，转到 cb_entry 去解释执行。这样不需要翻译任何函数指针。
 */
#include "x86run.h"
#include "hostfp.h"
#include "jit.h"

u32 g_tls;
struct thread *g_threads;
u8 g_page[1 << 20];
u8 g_page_hits[1 << 20];

enum { HOT = 6, JIT_ROOM = 64 << 20, JIT_BLOCKS = 1 << 19 };
enum { NHASH = 1 << 18, NPAGES = 1 << 15, MAXINSN = 48, BF_VERIFY = 1, BF_DEAD = 2, BF_PEND = 4 };
#define HASH(pc) (((pc) ^ (pc) >> 14) & (NHASH - 1))
#define PHASH(p) ((p) & (NPAGES - 1))
static struct block *tab[NHASH];
static struct block *ptab[NPAGES];
static void *code_lock, *thread_lock;                      /* 先 code_lock 后 thread_lock */
INLINE u32 thumb_addr(const void *f) { return (u32)(uptr)f | 1; }
#define JC_NONE(k) ((k) ? 0u : 1u)                         /* 第 k 项不可能对应的地址，表示空 */
static u8 *arena;
static u32 arena_left;

/* ---------------------------------------------------------------- 翻译成 ARM 代码的块 */
struct jblock { struct block *b; const u16 *map; u32 lo; };
u32 g_jit = 1;
static u8 *jit_base, *jit_end;                             /* 已经用掉的范围 */
static u32 jit_have;                                       /* 已经提交的字节数 */
static struct jblock *jblocks;                             /* 按代码地址从小到大 */
static u32 njblocks, jb_have;

static void *arena_get(u32 size) {                         /* 持有 code_lock */
    size = (size + 7) & ~7u;
    if (arena_left < size) {
        arena = VirtualAlloc(0, 1 << 20, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
        if (!arena) die(ERROR_NOT_ENOUGH_MEMORY, "代码缓存申请不到内存");
        arena_left = 1 << 20;
    }
    void *p = arena;
    arena += size; arena_left -= size;
    return p;
}
/* 刚取的一块（取完时 arena 是 top）只用到 end，后面的还回去 */
static void arena_back(u8 *top, void *end) {
    u32 n = (u32)top - (((u32)end + 7) & ~7u);
    if (arena == top) { arena -= n; arena_left += n; }
}
/* 预看只决定要不要保存标志。别的页改了不会让这一块作废，所以能写的页只看正在翻译的这一块自己所在的那页 */
static u32 peek_page;                                      /* 持有 code_lock */
int jit_may_peek(u32 pc) {
    u32 p = pc >> 12, q = (pc + 15) >> 12;
    return (p == peek_page || g_page[p] & PG_RO) && (q == p || q == peek_page || g_page[q] & PG_RO);
}
int jit_peek(u32 pc, u8 buf[16]) {
    if (!(g_page[pc >> 12] & (PG_X | PG_CODE)) || !jit_may_peek(pc)) return 0;
    for (u32 k = 0; k < 4; k++) if (!safe_read(pc + 4 * k, (u32 *)(buf + 4 * k))) return 0;
    return 1;
}
/* 刷新指令缓存要进内核，所以攒一批翻译好的块一起刷、一起启用 */
enum { NPEND = 24, PEND_AGE = 96 };
static struct { struct block *b; u32 code; } pend[NPEND];
static u32 npend, pend_age;
static u8 *pend_from;
static void jit_commit(void) {                             /* 持有 code_lock */
    if (!npend) return;
    FlushInstructionCache(CURRENT_PROCESS, pend_from, (u32)(jit_end - pend_from));
    for (u32 k = 0; k < npend; k++) { struct block *b = pend[k].b; b->flags &= ~BF_PEND; if (!b->flags) b->code = pend[k].code; }
    npend = pend_age = 0;
}
static void jit_make(struct block *b) {
    struct jcode o;
    AcquireSRWLockExclusive(&code_lock);
    b->hits = 0;
    if (b->code || b->flags) goto out;
    if (!jit_base) {
        jit_base = jit_end = VirtualAlloc(0, JIT_ROOM, MEM_RESERVE, PAGE_EXECUTE_READWRITE);
        jblocks = VirtualAlloc(0, JIT_BLOCKS * sizeof *jblocks, MEM_RESERVE, PAGE_READWRITE);
        if (!jit_base || !jblocks) { LOG("申请不到翻译区，改用解释执行"); g_jit = 0; goto out; }
        extern u8 __ImageBase[];
        LOG("翻译区 %08x 自身 %08x", (u32)jit_base, (u32)__ImageBase);
    }
    u32 used = (u32)(jit_end - jit_base);
    if (jit_have - used < 0x8000) {
        if (jit_have + 0x40000 > JIT_ROOM || !VirtualAlloc(jit_base + jit_have, 0x40000, MEM_COMMIT, PAGE_EXECUTE_READWRITE)) { LOG("翻译区用完了，新的代码解释执行"); g_jit = 0; goto out; }
        jit_have += 0x40000;
    }
    if (njblocks * sizeof *jblocks >= jb_have) {
        if (njblocks >= JIT_BLOCKS - 8 || !VirtualAlloc((u8 *)jblocks + jb_have, 0x10000, MEM_COMMIT, PAGE_READWRITE)) { g_jit = 0; goto out; }
        jb_have += 0x10000 / sizeof *jblocks * sizeof *jblocks;
    }
    u16 *map = arena_get((b->n + 1u) * 4);
    peek_page = b->pc >> 12;
    u32 size = jit_compile(b->i, b->n, b->pc + b->bytes, jit_end, jit_have - used, map, &o);
    if (!size) goto out;
    if (!npend) pend_from = jit_end;
    jblocks[njblocks++] = (struct jblock){ b, map, (u32)jit_end };
    jit_end += size;
    b->flags |= BF_PEND;
    pend[npend].b = b; pend[npend++].code = o.entry;
    if (npend == NPEND) jit_commit();
out:
    ReleaseSRWLockExclusive(&code_lock);
}
/* 块失效：别处不能再直接跳进来。持有 code_lock */
static void jit_unlink(struct block *b) {
    if (!b->code) return;
    for (struct jslot *s = b->in, *n; s; s = n) { n = s->next; s->host = s->stub; s->next = 0; }
    b->in = 0;
    AcquireSRWLockExclusive(&thread_lock);
    for (struct thread *t = g_threads; t; t = t->next) { struct jcache *e = t->jc ? &t->jc[JHASH(b->pc)] : 0; if (e && e->pc == b->pc) e->pc = JC_NONE(JHASH(b->pc)); }
    ReleaseSRWLockExclusive(&thread_lock);
    b->code = 0;
}
/* 第一次有线程打开 SIMD 浮点异常：之前的翻译不检查异常，全部作废重来 */
static void jit_fpexc_on(void) {
    AcquireSRWLockExclusive(&code_lock);
    if (!g_jit_fpexc) {
        LOG("程序打开了 SIMD 浮点异常，浮点指令改为解释执行");
        g_jit_fpexc = 1;
        for (u32 k = 0; k < npend; k++) pend[k].b->flags &= ~BF_PEND;
        npend = pend_age = 0;
        for (u32 k = 0; k < njblocks; k++) jit_unlink(jblocks[k].b);
    }
    ReleaseSRWLockExclusive(&code_lock);
}
/* 从 C 进入块 b 之前：把来的那个跳转槽接上，或者填查找表 */
static void jit_link(struct thread *t, struct block *b) {
    struct jslot *s = (struct jslot *)t->c.link;
    struct jcache *e = &t->jc[JHASH(b->pc)];
    if (s ? s->host != s->stub || s->guest != b->pc : e->pc == b->pc) return;
    AcquireSRWLockExclusive(&code_lock);
    if (b->code && !(b->flags & BF_DEAD)) {
        if (!s) { e->pc = JC_NONE(JHASH(b->pc)); barrier(); e->host = b->code; barrier(); e->pc = b->pc; }
        else if (s->host == s->stub) { s->next = b->in; b->in = s; __sync_synchronize(); s->host = b->code; }
    }
    ReleaseSRWLockExclusive(&code_lock);
}
/* 在翻译代码里出错：取回寄存器和出错的那条指令 */
static int jit_fault(struct thread *t, const struct arm_context *x) {
    u32 pc = x->pc & ~1u, lo = 0, hi = njblocks, k = 0;
    if (pc < (u32)jit_base || pc >= (u32)jit_end) return 0;
    while (hi - lo > 1) { u32 m = (lo + hi) >> 1; if (jblocks[m].lo <= pc) lo = m; else hi = m; }
    const struct jblock *j = &jblocks[lo];
    pc -= j->lo;
    while (k + 1 < j->b->n && pc >= j->map[k + 1]) k++;
    memcpy(t->c.r, &x->r[4], 32);
    for (u32 n = 0, d = j->map[j->b->n + 1 + k]; n < 8; n++) if (d >> n & 1) memcpy(&t->c.xmm[n], &x->d[2 * n], 16);
    jit_flags_back(&t->c, j->b->i, j->b->n, k, x->cpsr);
    t->c.eip = j->b->i[k].eip;
    return 1;
}

/* ---------------------------------------------------------------- 页的保护 */
u32 page_is_native(u32 addr) {
    u32 p = addr >> 12;
    if (g_page[p] & (PG_X | PG_CODE | PG_GUEST)) return 0;
    if (g_page[p] & PG_NATIVE) return 1;
    struct memory_info mi;
    if (!VirtualQuery((void *)addr, &mi, sizeof mi) || mi.state != MEM_COMMIT || !(mi.protect & 0xf0)) return 0;
    g_page[p] |= PG_NATIVE;
    return 1;
}
static void page_restore(u32 p) {                          /* 持有 code_lock */
    if (!(g_page[p] & PG_WP)) return;
    u32 old;
    VirtualProtect((void *)(p << 12), 4096, g_page[p] & PG_WC ? PAGE_WRITECOPY : PAGE_READWRITE, &old);
    g_page[p] &= (u8)~(PG_WP | PG_WC);
}
/* 块 b 在 p 所在的链表里用哪个指针。相隔 NPAGES 页的页共用一条链表，所以只能比哈希，不能看 b 是不是 p 这一页的。
   以前在这里弄错过：链表里碰到别的页的块就断了，后面的旧翻译没有作废，脚本引擎因此随机崩溃 */
INLINE u32 plink(const struct block *b, u32 p) { return PHASH(b->pc >> 12) == PHASH(p) ? 0 : 1; }
static void drop_page(u32 p) {                             /* 去掉这一页的所有块 */
    if (!(g_page[p] & PG_CODE)) return;
    jit_forget();
    struct block **q = &ptab[PHASH(p)], *b;
    while ((b = *q)) {
        u32 p0 = b->pc >> 12, p1 = (b->pc + b->bytes - 1) >> 12, k = plink(b, p);
        if (p0 == p || p1 == p) {
            *q = b->pnext[k];
            if (!(b->flags & BF_DEAD)) {
                struct block **h = &tab[HASH(b->pc)];
                while (*h && *h != b) h = &(*h)->next;
                if (*h) *h = b->next;                      /* b->next 不动：别的线程可能正沿着链走 */
                b->flags |= BF_DEAD;
                jit_unlink(b);
            }
        } else q = &b->pnext[k];
    }
    g_page[p] &= (u8)~PG_CODE;
}
/* 要改一段内存的属性时，从作废翻译到登记新属性都不能放开这把锁：中途别的线程来翻译，
   会给页加上写保护并记下来，接着又被我们改掉，以后程序改代码就发现不了 */
void code_hold(int on) { if (on) AcquireSRWLockExclusive(&code_lock); else ReleaseSRWLockExclusive(&code_lock); }
void code_drop(u32 addr, u32 size, u32 fresh) {            /* 持有 code_lock。fresh：刚分配的内存，保护已经是新的，不用恢复 */
    if (!size) return;
    for (u32 p = addr >> 12, e = (addr + size - 1) >> 12; p <= e; p++) { if (fresh) g_page[p] &= (u8)~(PG_WP | PG_WC); else page_restore(p); drop_page(p); }
}
void code_invalidate(u32 addr, u32 size) { code_hold(1); code_drop(addr, size, 0); code_hold(0); }
/* 写了被我们改成只读的页：恢复。返回 1 表示重试那次写即可 */
static int smc_fault(u32 addr) {
    u32 p = addr >> 12;
    if (!(g_page[p] & (PG_CODE | PG_GUEST | PG_X))) return 0;
    int r = 0;
    AcquireSRWLockExclusive(&code_lock);
    if (g_page[p] & PG_WP) {
        page_restore(p); drop_page(p);
        if (++g_page_hits[p] >= 24) { g_page_hits[p] = 0; g_page[p] |= PG_VERIFY; }
        r = 1;
    } else {                                               /* 别的线程刚恢复过 */
        struct memory_info mi;
        if (VirtualQuery((void *)addr, &mi, sizeof mi) && mi.state == MEM_COMMIT && mi.protect & (PAGE_READWRITE | PAGE_WRITECOPY)) r = 1;
    }
    ReleaseSRWLockExclusive(&code_lock);
    return r;
}
/* 准备从这一页翻译代码。返回 1：要在每次执行前核对字节 */
static u32 page_claim(u32 p) {
    if (g_page[p] & PG_VERIFY) { g_page[p] |= PG_CODE; return 1; }
    if (g_page[p] & PG_CODE) return 0;
    /* 这里不能用 VirtualQuery：内核会把后面整段连续的页都扫一遍，对一百多 MB 的库每次要十几毫秒 */
    if (!(g_page[p] & PG_RO)) {
        u32 old;
        /* 堆、栈里的小段代码：不能改保护，内核往同一页写数据会失败 */
        if (!(g_page[p] & PG_X) || !VirtualProtect((void *)(p << 12), 4096, PAGE_READONLY, &old)) { g_page[p] |= PG_VERIFY | PG_CODE; return 1; }
        if (old & (PAGE_READWRITE | PAGE_WRITECOPY)) g_page[p] |= PG_WP | (old & PAGE_WRITECOPY ? PG_WC : 0);
    }
    g_page[p] |= PG_CODE;
    return 0;
}

/* ---------------------------------------------------------------- 解码成块 */
static int may_store(const struct insn *i) {
    if (!i->mem) return i->op == OP_STOS || i->op == OP_MOVS;
    if (i->op == OP_CMP || i->op == OP_TEST || i->op == OP_LEA) return 0;
    if (i->op == OP_MOV && i->form == F_R_RM) return 0;
    return i->op != OP_MOVZX && i->op != OP_MOVSX;
}
static struct block *translate(struct thread *t, u32 pc) {
    struct insn *buf;
    struct block *b;
    u32 p0 = pc >> 12, a = pc, n = 0, verify, end = 0;
    if (page_is_native(pc)) return NULL;
    t->decoding = 1;
    (void)ld8(pc);                                         /* 不能读就在这里出错，还没拿锁 */
    t->decoding = 0;
    AcquireSRWLockExclusive(&code_lock);
    for (b = tab[HASH(pc)]; b; b = b->next) if (b->pc == pc) { ReleaseSRWLockExclusive(&code_lock); return b; }
    verify = page_claim(p0);
    b = arena_get(sizeof *b + MAXINSN * (sizeof(struct insn) + 1) + 16);       /* 按最大的占，用不完的后面还回去 */
    buf = b->i;
    u8 *top = arena;
    while (n < MAXINSN) {
        u32 room = ((p0 + 1) << 12) - a, next = 0;
        if (a >> 12 != p0) break;                          /* 块从一页开始，最后一条可以跨到下一页 */
        if (room < 16 && !end) {
            struct memory_info mi;
            u32 q = (p0 + 1) << 12;
            if (g_page[p0 + 1] & PG_X && g_page[p0 + 1] & (PG_RO | PG_CODE)) next = 1;      /* 能执行的只读页，不用问 */
            else if (VirtualQuery((void *)q, &mi, sizeof mi) && mi.state == MEM_COMMIT && !(mi.protect & (PAGE_NOACCESS | PAGE_GUARD))) next = 1;
        }
        int len = x86_decode(&buf[n], (const u8 *)a, a, next ? room + 4096 : room);
        if (!len) {
            if (n) break;
            arena_back(top, b);
            ReleaseSRWLockExclusive(&code_lock);
            t->decoding = 1; (void)ld8((p0 + 1) << 12); t->decoding = 0;
            return translate(t, pc);
        }
        if ((u32)len > room) {
            if (n) break;                                  /* 跨页的指令单独成块 */
            verify |= page_claim(p0 + 1);
            x86_decode(&buf[n], (const u8 *)a, a, room + 4096);
            end = 1;
        }
#ifdef STATS
        buf[n].viajit = 0;
#endif
        a += (u32)len;
        int stop = buf[n].end || (verify && may_store(&buf[n]));
        n++;
        if (stop || end) break;
    }
    u32 bytes = a - pc;
    if (verify) memcpy(&b->i[n], (const void *)pc, bytes);
    arena_back(top, (u8 *)&b->i[n] + (verify ? bytes : 0));
    b->pc = pc; b->n = (u16)n; b->bytes = (u16)bytes; b->flags = verify ? BF_VERIFY : 0; b->hits = 0; b->code = 0; b->in = 0;
    u32 p1 = (a - 1) >> 12;
    b->pnext[0] = ptab[PHASH(p0)]; b->pnext[1] = 0; ptab[PHASH(p0)] = b;
    if (p1 != p0) { b->pnext[1] = ptab[PHASH(p1)]; ptab[PHASH(p1)] = b; }
    b->next = tab[HASH(pc)];
    __sync_synchronize();
    tab[HASH(pc)] = b;
    ReleaseSRWLockExclusive(&code_lock);
    return b;
}
const struct block *call_block(u32 ret) {
    const struct block *best = 0;
    AcquireSRWLockExclusive(&code_lock);
    for (struct block *b = ptab[PHASH((ret - 1) >> 12)], *n; b; b = n) {
        n = b->pnext[plink(b, (ret - 1) >> 12)];
        if (b->pc + b->bytes == ret && !(b->flags & BF_DEAD) && (!best || b->n > best->n)) best = b;
    }
    ReleaseSRWLockExclusive(&code_lock);
    return best;
}
/* 崩溃记录用：pc 所在的块和现在内存里的代码还一样吗。0 = 没有这样的块，1 = 一样，2 = 翻译过期了 */
u32 code_check(u32 pc) {
    u32 r = 0;
    AcquireSRWLockExclusive(&code_lock);
    for (struct block *b = ptab[PHASH(pc >> 12)], *n; b; b = n) {
        n = b->pnext[plink(b, pc >> 12)];
        if (b->flags & BF_DEAD || pc < b->pc || pc >= b->pc + b->bytes) continue;
        if (!r) r = 1;
        for (u32 k = 0, a = b->pc; k < b->n; k++) {
            struct insn x;
            u8 raw[16];
            for (u32 j = 0; j < 4; j++) if (!safe_read(a + 4 * j, (u32 *)(raw + 4 * j))) memset(raw + 4 * j, 0, 4);      /* 页尾：后面读不到的按 0 */
            const struct insn *o = &b->i[k];
            if (!x86_decode(&x, raw, a, 15) || x.len != o->len || x.op != o->op || x.opc != o->opc || x.modrm != o->modrm || x.imm != o->imm || x.disp != o->disp) { r = 2; break; }
            a += x.len;
        }
    }
    ReleaseSRWLockExclusive(&code_lock);
    return r;
}
static void drop_block(struct block *b) {
    AcquireSRWLockExclusive(&code_lock);
    if (!(b->flags & BF_DEAD)) {
        struct block **h = &tab[HASH(b->pc)];
        while (*h && *h != b) h = &(*h)->next;
        if (*h) *h = b->next;
        b->flags |= BF_DEAD;
        jit_unlink(b);
    }
    ReleaseSRWLockExclusive(&code_lock);
}

#ifdef STATS
extern u32 g_stat_op[OP_COUNT], g_stat_sse[4][3][256], g_stat_total, g_stat_host;
static u32 st_prot, st_query, st_cold, st_enter;                              /* 冷代码解释执行的指令数；进出翻译代码的次数 */
void stat_dump(void) {
    static u32 t0;
    u32 now = GetTickCount();
    LOG("统计 %u 毫秒：解释共 %u 条，其中冷代码 %u；进翻译代码 %u 次；系统调用 %u；已翻译 %u 块 %u KB", now - t0, g_stat_total, st_cold, st_enter, g_stat_host, njblocks, (u32)(jit_end - jit_base) >> 10);
    t0 = now;
    extern u32 st_veh[4];
    LOG("  内核异常 %u：系统调 x86 %u，写代码页 %u，读 %u；保护切换 %u，查询 %u", st_veh[0], st_veh[1], st_veh[2], st_veh[3], st_prot, st_query);
    memset(st_veh, 0, sizeof st_veh); st_prot = st_query = 0;
    for (u32 n = 0; n < 14; n++) { u32 b = 0; for (u32 k = 0; k < OP_COUNT; k++) if (g_stat_op[k] > g_stat_op[b]) b = k; if (g_stat_op[b]) LOG("  op %u: %u", b, g_stat_op[b]); g_stat_op[b] = 0; }
    for (u32 n = 0; n < 24; n++) {
        u32 *p = &g_stat_sse[0][0][0], b = 0;
        for (u32 k = 0; k < 4 * 3 * 256; k++) if (p[k] > p[b]) b = k;
        if (!p[b]) break;
        LOG("  sse 前缀%u 表%u %x: %u", b / 768, b / 256 % 3 + 1, b & 255, p[b]);
        p[b] = 0;
    }
    extern struct vj { u32 key, eip, n; } g_vj[1024];
    for (u32 n = 0; n < 24; n++) {
        u32 b = 0;
        for (u32 k = 0; k < 1024; k++) if (g_vj[k].n > g_vj[b].n) b = k;
        if (g_vj[b].n < 500) break;
        LOG("  交解释 op%u 码%x 形式%u 宽%u 内存%u 段%u 锁%u rep%u 66:%u: %u 次 例 %08x", g_vj[b].key & 255, g_vj[b].key >> 24, g_vj[b].key >> 8 & 15, g_vj[b].key >> 12 & 7, g_vj[b].key >> 15 & 1, g_vj[b].key >> 16 & 1, g_vj[b].key >> 17 & 1, g_vj[b].key >> 18 & 1, g_vj[b].key >> 19 & 1, g_vj[b].n, g_vj[b].eip);
        g_vj[b].n = 0;
    }
    memset(g_vj, 0, sizeof g_vj);
    memset(g_stat_op, 0, sizeof g_stat_op); memset(g_stat_sse, 0, sizeof g_stat_sse); st_cold = st_enter = g_stat_host = 0;
}
#define STAT(x) (x)
/* 翻译代码地址和 x86 地址的对照，写到 日志名.进程号.jb，给 tools/gprof.py 用 */
void jit_dump(void) {
    wchar n[560];
    u32 k, w, pid = GetCurrentProcessId(), h[4] = { 0x424a, (u32)jit_base, 0, 0 };
    for (k = 0; g_launch.log[k] && k < 500; k++) n[k] = g_launch.log[k];
    n[k++] = '.';
    for (int q = 12; q >= 0; q -= 4) n[k++] = (wchar)L"0123456789abcdef"[pid >> q & 15];
    n[k++] = '.'; n[k++] = 'j'; n[k++] = 'b'; n[k] = 0;
    HANDLE f = CreateFileW(n, 0x40000000, 1, 0, 2, 0x80, 0);
    if (f == INVALID_HANDLE) return;
    u32 *b = VirtualAlloc(0, (JIT_BLOCKS + 4096) * 8, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE), m = 4;
    if (!b) return;
    AcquireSRWLockExclusive(&code_lock);
    h[2] = njblocks;
    for (k = 0; k < njblocks; k++) { b[m++] = jblocks[k].lo; b[m++] = jblocks[k].b->pc; }
    ReleaseSRWLockExclusive(&code_lock);
    AcquireSRWLockExclusive(&thread_lock);
    for (struct thread *t = g_threads; t; t = t->next) { b[m++] = (u32)t; h[3]++; }
    ReleaseSRWLockExclusive(&thread_lock);
    memcpy(b, h, sizeof h);
    WriteFile(f, b, m * 4, &w, 0);
    for (struct module *d = g_modules; d; d = d->next) {
        u32 e[2] = { (u32)d->base, d->size }; char name[64]; u32 q = 0;
        for (; d->name && d->name[q] && q < 63; q++) name[q] = (char)d->name[q];
        while (q < 64) name[q++] = 0;
        WriteFile(f, e, 8, &w, 0); WriteFile(f, name, 64, &w, 0);
    }
    CloseHandle(f);
    VirtualFree(b, 0, MEM_RELEASE);
}
#else
#define STAT(x) ((void)0)
#endif

/* ---------------------------------------------------------------- 解释循环 */
static u32 interp(struct thread *t) {
    struct cpu *c = &t->c;
    u32 ev;
    host_set_fpmode(c->mxcsr);
    t->in_guest = 1;
    if (UNLIKELY(t->one)) {
        t->one = 0;
        t->decoding = 1;
        u32 room = 4096 - (c->eip & 4095);
        int len = x86_decode(&t->tmp, (const u8 *)c->eip, c->eip, room);
        if (!len) x86_decode(&t->tmp, (const u8 *)c->eip, c->eip, room + 4096);
        t->decoding = 0;
        ev = x86_exec(c, &t->tmp);
        if (ev) goto out;
    }
    for (;;) {
        u32 pc = c->eip;
        if (UNLIKELY((c->mxcsr & 0x1f80) != 0x1f80) && !g_jit_fpexc) jit_fpexc_on();
        struct jcache *q = &t->jc[JHASH(pc)];              /* 先查自己的小表：大表和块都不在处理器缓存里 */
        if (LIKELY(q->pc == pc) && !c->link && LIKELY(!(c->eflags & FL_TF))) { STAT(st_enter++); ev = jit_enter(c, q->host); if (ev) goto out; continue; }
        struct block *b = tab[HASH(pc)];
        while (b && b->pc != pc) b = b->next;
        if (UNLIKELY(!b)) { b = translate(t, pc); if (!b) { ev = EV_EXIT; break; } }
        if (LIKELY(b->code) && LIKELY(!(c->eflags & FL_TF))) {
            jit_link(t, b);
            c->link = 0;
            u32 code = b->code;
            if (LIKELY(code)) { STAT(st_enter++); ev = jit_enter(c, code); if (ev) goto out; continue; }
        }
        c->link = 0;
        if (UNLIKELY(npend) && ++pend_age > PEND_AGE) { AcquireSRWLockExclusive(&code_lock); jit_commit(); ReleaseSRWLockExclusive(&code_lock); if (b->code) continue; }
        if (UNLIKELY(b->flags)) { if (b->flags & BF_VERIFY && memcmp(&b->i[b->n], (const void *)pc, b->bytes)) { drop_block(b); continue; } }
        else if (g_jit && ++b->hits >= HOT) { jit_make(b); if (b->code) continue; }
        const struct insn *i = b->i, *e = i + b->n;
        STAT(st_cold += b->n);
        if (UNLIKELY(c->eflags & FL_TF)) { ev = x86_exec(c, i); if (!ev) ev = EV_STEP; break; }
        do { ev = x86_exec(c, i); if (UNLIKELY(ev)) goto out; } while (++i < e);
    }
out:
    t->in_guest = 0;
    c->mxcsr |= host_get_fpflags();
    host_default_fpmode();
    return ev;
}

/* 从 a（不一定是最里层）那一层的 ret 出来了 */
static u32 finish(struct thread *t) {
    u32 esp = t->c.r[ESP];
    struct activation *a = t->act;
    while (a && !(esp > a->lo && esp <= a->hi)) a = a->up;
    if (!a) { LOG("回调返回时栈对不上：esp=%08x，应在 %08x-%08x", esp, t->act->lo, t->act->hi); return R_DONE; }
    if (a == t->act) return R_DONE;
    t->act = a;                                            /* 里层被 longjmp 之类跳过了 */
    guard_jump(a->guard_sp, R_DONE);
}

static void raise_simple(struct thread *t, u32 code, u32 addr, u32 np, u32 p0, u32 p1) {
    struct exception_record r = { code, 0, 0, (void *)addr, np, { p0, p1 } };
    raise_guest(t, &r);
}
static void raise_event(struct thread *t, u32 ev) {
    struct cpu *c = &t->c;
    u32 pc = c->eip;
    switch (ev) {
    case EV_UD: raise_simple(t, STATUS_ILLEGAL_INSTRUCTION, pc, 0, 0, 0); break;
    case EV_PRIV: raise_simple(t, STATUS_PRIVILEGED, pc, 0, 0, 0); break;
    case EV_INT3: c->eip = pc - 1; raise_simple(t, STATUS_BREAKPOINT, pc - 1, 1, 0, 0); break;
    case EV_STEP: c->eflags &= ~(u32)FL_TF; raise_simple(t, STATUS_SINGLE_STEP, pc, 0, 0, 0); break;
    case EV_DIV0: raise_simple(t, 0xc0000094, pc, 0, 0, 0); break;
    case EV_DIVOVF: case EV_INTO: raise_simple(t, 0xc0000095, pc, 0, 0, 0); break;
    case EV_BOUND: raise_simple(t, 0xc000008c, pc, 0, 0, 0); break;
    case EV_FPU: {
        u32 x = c->fsw & ~c->fcw & 0x3f, code = 0xc0000090;
        if (x & 1) code = c->fsw & 0x40 ? 0xc0000092 : 0xc0000090;
        else if (x & 4) code = 0xc000008e; else if (x & 2) code = 0xc000008d; else if (x & 8) code = 0xc0000091;
        else if (x & 16) code = 0xc0000093; else if (x & 32) code = 0xc000008f;
        raise_simple(t, code, c->fip, 1, 0, 0); break;
    }
    case EV_SIMD: raise_simple(t, c->mxcsr & ~(c->mxcsr >> 7) & 7 ? 0xc00002b4 : 0xc00002b5, pc, 1, 0, 0); break;
    case EV_INTN:
        if (c->evarg == 0x29) { LOG("程序主动快速失败，代码 %u，地址 %08x", c->r[ECX], pc); TerminateProcess(CURRENT_PROCESS, 0xc0000409); }
        if (c->evarg == 3) { raise_simple(t, STATUS_BREAKPOINT, pc, 1, 0, 0); break; }
        if (c->evarg == 0x2d) { c->eip = pc + 2; raise_simple(t, STATUS_BREAKPOINT, pc + 2, 1, 0, 0); break; }
        LOG("不支持的中断 %x，地址 %08x", c->evarg, pc);
        /* fallthrough */
    default: raise_simple(t, STATUS_ACCESS_VIOLATION, pc, 2, 0, 0xffffffff); break;
    }
}

static u32 body(void *arg) {
    struct thread *t = arg;
    for (;;) {
        u32 ev = interp(t);
        if (LIKELY(ev == EV_HOSTCALL)) {
            if (t->c.evarg == HC_RETURN) return finish(t);
            host_call(t, t->c.evarg);
        } else if (ev == EV_EXIT) direct_call(t);
        else raise_event(t, ev);
    }
}
static void run(struct thread *t) {
    struct activation *a = t->act;
    for (;;) {
        u32 r = run_guarded(t, body, &a->guard_sp);
        if (r == R_DONE) return;
        if (r != R_FAULT) continue;                        /* R_RUN：里层被丢弃，从当前寄存器接着跑 */
        t->c.mxcsr |= host_get_fpflags();
        host_default_fpmode();
        if (t->smc) { t->smc = 0; t->one = 1; continue; }
        if (t->decoding) {
            t->decoding = 0;
            if (t->fault.code == STATUS_ACCESS_VIOLATION) t->fault.params[0] = 8;
        }
        t->fault.addr = (void *)t->c.eip;
        raise_guest(t, &t->fault);
    }
}

u64 guest_call(struct thread *t, u32 target, const u32 *args, u32 n) {
    if (UNLIKELY(g_exiting)) exit_park();
    struct cpu *c = &t->c;
    u32 sp = c->r[ESP], s[7] = { c->r[EBX], sp, c->r[EBP], c->r[ESI], c->r[EDI], c->eip, t->one };
    struct activation a = { 0, t->act, 0, sp };
    sp -= 4 * n;
    for (u32 k = 0; k < n; k++) st32(sp + 4 * k, args[k]);
    sp -= 4;
    st32(sp, g_return_stub);
    a.lo = sp;
    c->r[ESP] = sp; c->eip = target; t->one = 0;
    t->act = &a;
    run(t);
    t->act = a.up;
    u64 r = c->r[EAX] | (u64)c->r[EDX] << 32;
    c->r[EBX] = s[0]; c->r[ESP] = s[1]; c->r[EBP] = s[2]; c->r[ESI] = s[3]; c->r[EDI] = s[4]; c->eip = s[5]; t->one = s[6];
    return r;
}

/* ---------------------------------------------------------------- x86 上下文 */
enum { CTX86_CONTROL = 0x10001, CTX86_INTEGER = 0x10002, CTX86_SEGMENTS = 0x10004, CTX86_FLOAT = 0x10008, CTX86_DEBUG = 0x10010, CTX86_EXT = 0x10020 };
void save_context(struct cpu *c, struct x86_context *x) {
    memset(x, 0, sizeof *x);
    x->flags = CTX86_CONTROL | CTX86_INTEGER | CTX86_SEGMENTS | CTX86_FLOAT | CTX86_EXT;
    x->cs = c->seg[SEG_CS]; x->ds = c->seg[SEG_DS]; x->es = c->seg[SEG_ES]; x->fs = c->seg[SEG_FS]; x->gs = c->seg[SEG_GS]; x->ss = c->seg[SEG_SS];
    x->eax = c->r[EAX]; x->ecx = c->r[ECX]; x->edx = c->r[EDX]; x->ebx = c->r[EBX]; x->esp = c->r[ESP]; x->ebp = c->r[EBP]; x->esi = c->r[ESI]; x->edi = c->r[EDI];
    x->eip = c->eip; x->eflags = x86_get_flags(c);
    struct cpu tmp = *c;
    fpu_fsave(&tmp, (u8 *)&x->fcw, 1, 0);
    fpu_fxsave(c, x->ext);
}
void load_context(struct cpu *c, const struct x86_context *x) {
    if (x->flags & 2) { c->r[EAX] = x->eax; c->r[ECX] = x->ecx; c->r[EDX] = x->edx; c->r[EBX] = x->ebx; c->r[ESI] = x->esi; c->r[EDI] = x->edi; }
    if (x->flags & 1) { c->r[ESP] = x->esp; c->r[EBP] = x->ebp; c->eip = x->eip; x86_set_flags(c, x->eflags); }
    if ((x->flags & CTX86_EXT) == CTX86_EXT) fpu_fxrstor(c, x->ext);
    else if ((x->flags & CTX86_FLOAT) == CTX86_FLOAT) fpu_frstor(c, (const u8 *)&x->fcw, 1, 0);
}

/* 在客户栈上摆好异常记录和上下文，转到 x86 一侧的分发函数 */
void raise_guest(struct thread *t, const struct exception_record *r0) {
    struct cpu *c = &t->c;
    struct exception_record r = *r0;
    static u32 entry;
    if (!entry) entry = rt_proc("KiUserExceptionDispatcher");
    LOG("异常 %08x 地址 %08x 参数 %08x %08x  eax=%08x ecx=%08x edx=%08x ebx=%08x esp=%08x ebp=%08x esi=%08x edi=%08x", r.code, (u32)r.addr,
        r.nparams > 0 ? r.params[0] : 0, r.nparams > 1 ? r.params[1] : 0, c->r[EAX], c->r[ECX], c->r[EDX], c->r[EBX], c->r[ESP], c->r[EBP], c->r[ESI], c->r[EDI]);
    if (g_log && r.code == STATUS_ACCESS_VIOLATION && r.nparams > 1) {
        struct memory_info mi;
        struct module *m = module_at(r.params[1]);
        memset(&mi, 0, sizeof mi);
        VirtualQuery((void *)r.params[1], &mi, sizeof mi);
        LOG("  该地址：状态 %x 保护 %x 分配 %08x 段 %08x+%x 页标志 %x %S", mi.state, mi.protect, (u32)mi.alloc_base, (u32)mi.base, mi.size, g_page[r.params[1] >> 12], m ? m->name : L"");
        for (u32 k = 0, v, n = 0; k < 256 && n < 14; k++) {    /* 栈上像返回地址的值 */
            if (!safe_read(c->r[ESP] + 4 * k, &v)) break;
            if ((m = module_at(v)) && g_page[v >> 12] & PG_X) { LOG("  栈 +%x %08x %S+%x", 4 * k, v, m->name, v - (u32)m->base); n++; }
        }
    }
    u32 sp = c->r[ESP];
    if (r.code == STATUS_ACCESS_VIOLATION && r.nparams > 1 && r.params[1] >= t->stack_guard && r.params[1] < t->stack_lo) {
        /* 栈用完：放开一段备用区给异常处理用 */
        u32 lo = t->stack_lo - 0xc000;
        if (VirtualAlloc((void *)lo, t->stack_lo - lo, MEM_COMMIT, PAGE_READWRITE)) { t->stack_lo = lo; ((struct teb *)t->teb)->stack_limit = (void *)lo; r.code = STATUS_STACK_OVERFLOW; r.nparams = 0; }
    }
    if (sp < t->stack_lo + 0x800 || sp > t->stack_hi) {
        u32 probe;
        if (!safe_read(sp - 4, &probe) || !safe_read(sp - 0x500, &probe)) die(r.code, "程序出错 %08x，地址 %08x，栈指针 %08x 已经不能用", r.code, (u32)r.addr, sp);
    }
    sp = (sp - (u32)sizeof(struct x86_context)) & ~15u;
    struct x86_context *x = (struct x86_context *)sp;
    save_context(c, x);
    sp -= (sizeof r + 15) & ~15u;
    memcpy((void *)sp, &r, sizeof r);
    u32 rec = sp;
    sp -= 8;
    st32(sp, rec); st32(sp + 4, (u32)x);
    c->r[ESP] = sp; c->eip = entry;
    c->eflags &= ~(u32)(FL_TF | FL_DF);
}

/* ---------------------------------------------------------------- 向量化异常处理 */
static void set_pc(struct arm_context *x, const void *f) {
    x->pc = thumb_addr(f);                                 /* 内核按 PC 的最低位决定指令集 */
    x->cpsr = (x->cpsr & ~0x0600fc00u) | 0x20;
}
/* 系统代码要调用的 x86 地址。x86 函数可以在任何地址上：
 * 最低位是 1 时处理器按 Thumb 取指，PC 准确；以 0 结尾按 ARM 取指，也准确；
 * 以 2 结尾也按 ARM 取指，但这不合规定，有的处理器会把 PC 抹成 4 的倍数。
 * 所以 PC 正好是 4 的倍数时要确认：看调用处的指令，从它用的寄存器或内存里取原值。 */
static u32 exact_target(const struct arm_context *x) {
    u32 pc = x->pc, v, k, at = (x->lr & ~1u) - 2;          /* 调用指令的位置 */
    u16 h[10];
    if (x->cpsr & 0x20 || pc & 3) return pc;
#define SAME(v) ((((v) ^ pc) & ~3u) == 0)
    if (x->lr & 1 && at > 0x10000) {
        for (k = 0; k < 10; k++) { if (!safe_read((at - 2 * k) & ~3u, &v)) break; h[k] = (u16)(v >> ((at - 2 * k) & 2) * 8); }
        if (k == 10 && (h[0] & 0xff87) == 0x4780) {        /* blx rN */
            u32 rm = h[0] >> 3 & 15;
            if (rm < 13 && SAME(x->r[rm])) return x->r[rm];
            /* blx lr：原值已被返回地址盖掉，往前找是从哪里装进 lr 的 */
            if (rm == 14) for (k = 1; k < 9; k++) {
                u32 n = h[k + 1] & 15;
                if ((h[k] & 0xff87) == 0x4686) { n = h[k] >> 3 & 15; v = n < 13 ? x->r[n] : 0; if (SAME(v)) return v; }     /* mov lr, rN */
                if ((h[k + 1] & 0xfff0) == 0xf8d0 && h[k] >> 12 == 14 && n != 15 && n != 14 && safe_read((n == 13 ? x->sp : x->r[n]) + (h[k] & 0xfff), &v) && SAME(v)) return v;     /* ldr.w lr, [rN, #x] */
            }
        }
    }
    /* 别的调用方式：寄存器或栈上有以 2 结尾的同一个地址，就是它 */
    for (k = 0; k < 13; k++) if (x->r[k] == (pc | 2)) return pc | 2;
    for (k = 0; k < 64 && safe_read(x->sp + 4 * k, &v); k++) if (v == (pc | 2)) return pc | 2;
#undef SAME
    return pc;
}
#ifdef STATS
u32 st_veh[4];                                             /* 总数、回调、改代码页、其他 */
#endif
static s32 veh(struct exception_pointers *e) {
    struct exception_record *r = e->rec;
    struct arm_context *x = e->ctx;
    struct thread *t = cur_thread();
#ifdef STATS
    st_veh[0]++;
    if (!(x->cpsr & 0x20) && x->pc >= 0x10000 && !page_is_native(x->pc)) { x->pc &= ~3u; if (r->nparams >= 2 && r->params[0] == 8) r->params[1] &= ~3u; }      /* 带统计的版本顺便模拟会抹掉低位的处理器 */
    if (r->code == STATUS_ACCESS_VIOLATION) st_veh[r->params[0] == 8 ? 1 : r->params[0] == 1 ? 2 : 3]++;
#endif
    if (r->code == STATUS_ACCESS_VIOLATION && r->nparams >= 2) {
        u32 addr = r->params[1], kind = r->params[0];
        if (((x->pc ^ thumb_addr(safe_load)) & ~1u) == 0) { set_pc(x, safe_fail); return -1; }
        if (kind == 8 || ((x->pc ^ addr) & ~3u) == 0) {
            if (addr >= 0x10000 && !page_is_native(addr)) { x->r[12] = exact_target(x); set_pc(x, cb_entry); return -1; }
        } else if (kind == 1 && smc_fault(addr)) {
            if (!t || !t->in_guest) return -1;
            t->smc = 1;
            goto guest;
        }
    } else if ((r->code == STATUS_MISALIGNED || r->code == STATUS_ILLEGAL_INSTRUCTION) && !(x->cpsr & 0x20)) {
        /* 以 2 结尾、按 ARM 取指：有的处理器报对齐错误 */
        if (x->pc >= 0x10000 && !(t && t->in_guest) && !page_is_native(x->pc)) { x->r[12] = exact_target(x); set_pc(x, cb_entry); return -1; }
    }
    if (!t || !t->in_guest) {
        extern u8 __ImageBase[];
        u32 off = x->pc - (u32)__ImageBase;
        if (off < 0x100000 && (r->code == STATUS_ACCESS_VIOLATION || r->code == STATUS_ILLEGAL_INSTRUCTION || r->code == STATUS_MISALIGNED))
            die(r->code, "x86run 内部错误 %08x，位置 %x（来自 %x），数据地址 %08x，x86 地址 %08x", r->code, off, x->lr - (u32)__ImageBase, r->params[1], t ? t->c.eip : 0);
        if (g_trace) LOG("系统内部异常 %08x pc=%08x lr=%08x 参数 %08x %08x", r->code, x->pc, x->lr, r->params[0], r->params[1]);
        return 0;
    }
    if (r->code == 0x40010006 || r->code == 0x4001000a || r->code == 0x406d1388) return 0;
    t->fault = *r;
    t->fault.next = 0;
    if (r->code == STATUS_MISALIGNED) LOG("解释器里出现对齐错误，pc=%08x", x->pc);
guest:
    jit_fault(t, x);
    t->in_guest = 0;
    x->sp = (u32)t->act->guard_sp;
    x->r[0] = R_FAULT;
    set_pc(x, guard_out);
    return -1;
}

/* ---------------------------------------------------------------- 线程 */
static void thread_reap(void);
struct thread *thread_new(u32 size) {
    thread_reap();
    pin_thread();
    if (!size) size = g_exe ? ((struct nt_headers *)(g_exe->base + ((struct dos_header *)g_exe->base)->lfanew))->stack_reserve : 0;
    size = (size + 0xffff) & ~0xffffu;
    if (size < 0x40000) size = 0x40000;
    if (size > 0x4000000) size = 0x4000000;
    /* [0x10000 警戒区][栈]，整块一次提交，物理内存用到才占 */
    u8 *s = VirtualAlloc(0, size + 0x10000, MEM_RESERVE, PAGE_READWRITE);
    if (!s || !VirtualAlloc(s + 0x10000, size, MEM_COMMIT, PAGE_READWRITE)) die(ERROR_NOT_ENOUGH_MEMORY, "线程栈申请不到 %u KB", size >> 10);
    u8 *m = VirtualAlloc(0, 0x4000 + ((sizeof(struct thread) + 4095) & ~4095u), MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    if (!m) die(ERROR_NOT_ENOUGH_MEMORY, "线程环境申请不到内存");
    struct thread *t = (struct thread *)(m + 0x4000);
    t->stack_guard = (u32)s; t->stack_lo = (u32)s + 0x10000; t->stack_hi = t->stack_lo + size;
    t->teb = m;
    struct teb *nt = cur_teb();
    memcpy(m, nt, 0x1000);
    struct teb *g = (struct teb *)m;
    g->self = g; g->seh = (void *)-1; g->stack_base = (void *)t->stack_hi; g->stack_limit = (void *)t->stack_lo; g->tls = 0; g->arb = 0;
    *(u32 *)(m + TEB_DEALLOC_STACK) = t->stack_guard;
    t->jc = VirtualAlloc(0, NJCACHE * sizeof *t->jc, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    if (!t->jc) die(ERROR_NOT_ENOUGH_MEMORY, "线程环境申请不到内存");
    for (u32 k = 0; k < NJCACHE; k++) { t->jc[k].pc = JC_NONE(k); t->jc[k].host = thumb_addr(jit_miss); }
    x86_reset(&t->c);
    t->c.jcache = (u32)t->jc;
    t->c.fsbase = (u32)m;
    t->c.r[ESP] = t->stack_hi - 0x80;
    t->tid = GetCurrentThreadId();
    TlsSetValue(g_tls, t);
    AcquireSRWLockExclusive(&thread_lock);
    t->next = g_threads; g_threads = t;
    ReleaseSRWLockExclusive(&thread_lock);
    return t;
}
void each_thread(void (*f)(struct thread *)) {
    AcquireSRWLockExclusive(&thread_lock);
    for (struct thread *t = g_threads; t; t = t->next) f(t);
    ReleaseSRWLockExclusive(&thread_lock);
}
static struct { struct thread *t; HANDLE h; } dead[64];
void thread_retire(struct thread *t) {
    HANDLE h = OpenThread(0x100000, 0, t->tid);
    AcquireSRWLockExclusive(&thread_lock);
    for (u32 k = 0; k < ARRAY_SIZE(dead); k++) if (!dead[k].t) { dead[k].t = t; dead[k].h = h; break; }
    ReleaseSRWLockExclusive(&thread_lock);
}
static void thread_reap(void) {
    for (u32 k = 0; k < ARRAY_SIZE(dead); k++) {
        AcquireSRWLockExclusive(&thread_lock);
        struct thread *t = dead[k].t;
        HANDLE h = dead[k].h;
        if (t && !WaitForSingleObject(h, 0)) dead[k].t = 0; else t = 0;
        ReleaseSRWLockExclusive(&thread_lock);
        if (t) { CloseHandle(h); thread_free(t); }
    }
}
void thread_free(struct thread *t) {
    AcquireSRWLockExclusive(&thread_lock);
    for (struct thread **p = &g_threads; *p; p = &(*p)->next) if (*p == t) { *p = t->next; break; }
    ReleaseSRWLockExclusive(&thread_lock);
    code_invalidate(t->stack_guard, t->stack_hi - t->stack_guard);
    VirtualFree((void *)t->stack_guard, 0, MEM_RELEASE);
    VirtualFree(t->jc, 0, MEM_RELEASE);
    VirtualFree(t->teb, 0, MEM_RELEASE);
}

void tls_clear(u32 k) {
    AcquireSRWLockExclusive(&thread_lock);
    for (struct thread *t = g_threads; t; t = t->next) ((u32 *)(t->teb + TEB_TLS_SLOTS))[k] = 0;
    ReleaseSRWLockExclusive(&thread_lock);
}
/* 翻译代码里直接调系统函数：不退出翻译代码，做完接着从返回地址跑。返回那里的翻译代码；0 = 还没有，回到 interp 去找。
   由 jit_host 调用，它的展开信息和 jit_enter 的栈一致，系统的异常处理可以照常穿过去 */
u32 jit_hostcall(struct thread *t, u32 id) {
    struct cpu *c = &t->c;
    struct native *n = native_at(id);
    u32 after = n->stub + 12;                              /* 桩里 0F 3F 后面的那条 ret */
    t->in_guest = 0;
    c->mxcsr |= host_get_fpflags();
    host_default_fpmode();
    c->eip = after;
    host_call(t, id);
    if (LIKELY(c->eip == after)) { u32 sp = c->r[ESP]; c->eip = ld32(sp); c->r[ESP] = sp + 4 + n->pop; }
    host_set_fpmode(c->mxcsr);
    t->in_guest = 1;
    c->link = 0;
    struct jcache *q = &t->jc[JHASH(c->eip)];
    return q->pc == c->eip && !(c->eflags & FL_TF) ? q->host : 0;
}

u64 x86_rdtsc(void) { u64 v; QueryPerformanceCounter(&v); return v * 128; }

void run_init(void) {
    extern u32 g_hwdiv;
    g_jit_host = thumb_addr(jit_host);
    g_jit_div = g_hwdiv = IsProcessorFeaturePresent(24);               /* 用户态硬件除法 */
    g_tls = TlsAlloc();
    if (g_tls >= 64) die(1, "线程槽不够");
    AddVectoredExceptionHandler(1, veh);
}
void lock_code(int on) { if (on) { AcquireSRWLockExclusive(&code_lock); AcquireSRWLockExclusive(&thread_lock); } else { ReleaseSRWLockExclusive(&thread_lock); ReleaseSRWLockExclusive(&code_lock); } }

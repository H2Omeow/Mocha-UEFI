/* 签名表的查找，以及运行中认出 COM 对象的接口类型。
 *
 * x86 的被调方要清理参数、64 位和浮点参数在 ARM 上又要另外对齐，所以调用一个接口方法前必须知道它的签名。
 * 做法：系统函数带回接口指针时（例如 QueryInterface 的 REFIID + void**），记下“虚表地址 -> 接口”。
 */
#include "x86run.h"
#include "sigs.inc"

static u32 fnv(u32 h, const char *s) { while (*s) h = (h ^ (u8)*s++) * 0x01000193; return h; }
static const char *find(u32 h) {
    u32 lo = 0, hi = SIG_FUNCS;
    while (lo < hi) { u32 m = (lo + hi) >> 1; if (fn_hash[m] < h) lo = m + 1; else hi = m; }
    return lo < SIG_FUNCS && fn_hash[lo] == h ? (const char *)sig_text + sig_off[fn_sig[lo]] : NULL;
}
const char *sig_find(const char *dll, const char *name) {
    const char *s = find(fnv(fnv(fnv(0x811c9dc5, dll), "!"), name));
    return s || name[0] == '#' ? s : find(fnv(0x811c9dc5, name));
}

u32 iface_by_iid(u32 p) {
    u32 k[4];
    for (u32 j = 0; j < 4; j++) if (!safe_read(p + 4 * j, &k[j])) return 0;
    u32 lo = 0, hi = SIG_IFACES_IID;
    while (lo < hi) { u32 m = (lo + hi) >> 1; if (memcmp(&iface_iid[4 * m], k, 16) < 0) lo = m + 1; else hi = m; }
    return lo < SIG_IFACES_IID && !memcmp(&iface_iid[4 * lo], k, 16) ? lo + 1 : 0;
}
u32 iface_count_of(u32 f) { return iface_count[f - 1]; }
const char *iface_method(u32 f, u32 slot) { return slot < iface_count[f - 1] ? (const char *)sig_text + sig_off[iface_method_tab[iface_first[f - 1] + slot]] : NULL; }
const char *iface_name(u32 f) { return f ? (const char *)iface_names + iface_name_off[f - 1] : "?"; }

/* 无窗口富文本的几个接口是 C++ 写法，没按 COM 惯例：IUnknown 之外的方法 this 在 ecx 里，不在栈上 */
u32 iface_this_in_ecx(u32 f) {
    static const char *const names[4] = { "ITextHost", "ITextHost2", "ITextServices", "ITextServices2" };
    static u32 ids[4], ready;
    if (!f) return 0;
    if (!ready) {
        for (u32 k = 1; k <= ARRAY_SIZE(iface_name_off); k++) for (u32 j = 0; j < 4; j++) if (!scmp(iface_name(k), names[j])) ids[j] = k;
        __sync_synchronize(); ready = 1;
    }
    return f == ids[0] || f == ids[1] || f == ids[2] || f == ids[3];
}

enum { NVT = 1 << 14 };
static struct { u32 vt, iface; } vts[NVT];
static u32 nvts;
static void *vt_lock;
#define VTH(v) (((v) >> 2 ^ (v) >> 13) & (NVT - 1))
u32 iface_of_vtable(u32 vt) {
    for (u32 h = VTH(vt), n = 0; n < NVT; h = (h + 1) & (NVT - 1), n++) {
        u32 v = vts[h].vt;
        if (!v) return 0;
        if (v == vt) return vts[h].iface;
    }
    return 0;
}
/* x86 程序交给系统的 ITextHost。只认虚表不够：析构时对象先换成基类的虚表，再去停用富文本控件，
   系统这时还会回头问它几个属性。所以把对象的地址也记下来 */
enum { NHOST = 128 };
static struct { u32 obj, iface; } hosts[NHOST];
static u32 nhosts;
static void host_note(u32 obj, u32 iface) {
    for (u32 k = 0; k < NHOST; k++) if (hosts[k].obj == obj) { if (iface_count_of(iface) > iface_count_of(hosts[k].iface)) hosts[k].iface = iface; return; }
    AcquireSRWLockExclusive(&vt_lock);
    u32 k = nhosts++ % NHOST;
    hosts[k].obj = 0; __sync_synchronize(); hosts[k].iface = iface; __sync_synchronize(); hosts[k].obj = obj;
    ReleaseSRWLockExclusive(&vt_lock);
}
/* 系统在调用一个虚表不认识的对象的方法：是记过的宿主对象，而且 target 确实在它现在的虚表里，就把这张虚表也认下来 */
int iface_host_again(u32 obj, u32 target) {
    u32 vt, v;
    for (u32 k = 0; k < NHOST; k++) if (hosts[k].obj == obj && obj) {
        u32 f = hosts[k].iface;
        if (!safe_read(obj, &vt) || iface_of_vtable(vt)) return 0;
        for (u32 j = 0; j < iface_count_of(f); j++) if (safe_read(vt + 4 * j, &v) && ((v ^ target) & ~1u) == 0) { iface_learn(obj, f); return 1; }
        return 0;
    }
    return 0;
}
void iface_learn(u32 obj, u32 iface) {
    u32 vt, m0;
    if (!iface || !obj || obj & 3 || !safe_read(obj, &vt) || !vt || vt & 3 || !safe_read(vt, &m0)) return;
    if (iface_this_in_ecx(iface) && !page_is_native(m0)) host_note(obj, iface);
    u32 old = iface_of_vtable(vt);
    if (old == iface || (old && iface_count_of(old) >= iface_count_of(iface))) return;
    AcquireSRWLockExclusive(&vt_lock);
    for (u32 h = VTH(vt); ; h = (h + 1) & (NVT - 1)) {
        if (vts[h].vt == vt) { vts[h].iface = iface; break; }
        if (!vts[h].vt) {
            if (nvts > NVT * 3 / 4) break;
            nvts++;
            vts[h].iface = iface; __sync_synchronize(); vts[h].vt = vt;
            break;
        }
    }
    ReleaseSRWLockExclusive(&vt_lock);
    if (g_trace) LOG("虚表 %08x 是 %s（对象 %08x）", vt, iface_name(iface), obj);
}
void lock_com(int on) { if (on) AcquireSRWLockExclusive(&vt_lock); else ReleaseSRWLockExclusive(&vt_lock); }

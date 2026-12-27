/* 无窗口富文本：ITextHost / ITextServices 的方法用 ecx 传 this，双向都要对 */
#include "g.h"
int _fltused;
#define THIS __attribute__((thiscall))
IMP void *STD GetDC(void *); IMP s32 STD ReleaseDC(void *, void *); IMP u32 STD GetSysColor(s32); IMP s32 STD CoInitialize(void *);
typedef struct host { const void **vt; u32 magic, bad, bits, calls; } H;
static H host;
static void *dc;
#define CK do { h->calls++; if (h != &host || h->magic != 0x1234) host.bad++; } while (0)
static s32 STD qi(H *h, const u32 *iid, void **out) { *out = 0; return (s32)0x80004002; }
static u32 STD ref(H *h) { return 2; }
static void *THIS getdc(H *h) { CK; return dc; }
static s32 THIS r0_1(H *h, u32 a) { CK; return 0; }
static s32 THIS r0_2(H *h, u32 a, u32 b) { CK; return 0; }
static s32 THIS r0_3(H *h, u32 a, u32 b, u32 c) { CK; return 0; }
static s32 THIS r0_4(H *h, u32 a, u32 b, u32 c, u32 d) { CK; return 0; }
static s32 THIS r0_8(H *h, u32 a, u32 b, u32 c, u32 d, u32 e, u32 f, u32 g, u32 i) { CK; return 0; }
static s32 THIS r0_0(H *h) { CK; return 0; }
static u32 THIS color(H *h, s32 i) { CK; return GetSysColor(i); }
static s32 THIS rect(H *h, s32 *r) { CK; r[0] = r[1] = 0; r[2] = 300; r[3] = 200; return 0; }
static s32 THIS zero16(H *h, s32 *r) { CK; r[0] = r[1] = r[2] = r[3] = 0; return 0; }
static s32 THIS zero4(H *h, s32 *r) { CK; *r = 0; return 0; }
static s32 THIS big(H *h, u32 *r) { CK; *r = 0x7fffffff; return 0; }
static s32 THIS nopass(H *h, u16 *r) { CK; return 1; }
static s32 THIS accel(H *h, s32 *r) { CK; *r = -1; return 0; }
static s32 THIS extent(H *h, s32 *r) { CK; r[0] = 7900; r[1] = 5300; return 0; }
static u8 cf[116], pf[188];
static s32 THIS getcf(H *h, void **r) { CK; *r = cf; return 0; }
static s32 THIS getpf(H *h, void **r) { CK; *r = pf; return 0; }
static s32 THIS bits(H *h, u32 mask, u32 *r) { CK; h->bits++; *r = 0x23 & mask; return 0; }      /* 多行、富文本、自动换行一类 */
static const void *vtbl[60] = { qi, ref, ref, getdc, r0_1, r0_2, r0_2, r0_4, r0_3, r0_2, r0_1, r0_3, r0_1, r0_2, r0_2, r0_1, r0_8, r0_1, r0_0, r0_2, r0_1, r0_1, r0_1, r0_1,
    rect, zero16, getcf, getpf, color, zero4, big, zero4, nopass, accel, extent, r0_1, r0_1, bits, r0_2, r0_0, r0_1, zero4 };
static u32 esp(void) { u32 v; __asm__ volatile("movl %%esp, %0" : "=r"(v)); return v; }
void start(void) {
    CoInitialize(0);
    HANDLE m = LoadLibraryA("msftedit.dll");
    check("msftedit.dll", m != 0);
    s32 STD (*create)(void *, void *, void **) = m ? GetProcAddress(m, "CreateTextServices") : 0;
    const u32 *iid = m ? GetProcAddress(m, "IID_ITextServices") : 0;
    static const u8 own[16] = { 0x40, 0xf7, 0x33, 0x8d, 0x58, 0xcf, 0xce, 0x11, 0xa8, 0x9d, 0, 0xaa, 0, 0x6c, 0xad, 0xc5 };
    if (!iid) iid = (const u32 *)own;
    check("CreateTextServices", create != 0);
    if (!create) ExitProcess(1);
    dc = GetDC(0);
    *(u32 *)cf = 116; *(u32 *)pf = 188;
    *(u32 *)(cf + 4) = 0xf8000000; *(u32 *)(cf + 12) = 200; cf[25] = 0; ((wchar *)(cf + 26))[0] = 'A'; ((wchar *)(cf + 26))[1] = 'r'; ((wchar *)(cf + 26))[2] = 'i'; ((wchar *)(cf + 26))[3] = 'a'; ((wchar *)(cf + 26))[4] = 'l';
    host.vt = vtbl; host.magic = 0x1234;
    void *unk = 0; const void ***ts = 0;
    s32 r = create(0, &host, &unk);
    check("create returned S_OK", r == 0 && unk); hex(r); dec(host.calls); dec(host.bits); put("\r\n");
    check("host methods got this in ecx", host.calls > 3 && !host.bad && host.bits > 0);
    if (r || !unk) ExitProcess(1);
    r = (*(s32 STD (***)(void *, const void *, void **))unk)[0](unk, iid, (void **)&ts);
    check("QueryInterface(ITextServices)", r == 0 && ts);
    if (r || !ts) ExitProcess(1);
    static const wchar text[] = { 'h', 'e', 'l', 'l', 'o', ' ', 'x', '8', '6', 0 };
    u32 a = esp();
    s32 THIS (*settext)(void *, const wchar *) = (void *)(*ts)[14];
    s32 THIS (*gettext)(void *, wchar **) = (void *)(*ts)[13];
    s32 THIS (*send)(void *, u32, u32, u32, s32 *) = (void *)(*ts)[3];
    check("TxSetText", settext(ts, text) == 0);
    wchar *out = 0; r = gettext(ts, &out);
    int same = r == 0 && out; for (u32 k = 0; same && k < 10; k++) if (out[k] != text[k]) { if (k == 9 && out[k] == '\r') break; same = 0; }
    check("TxGetText gives the text back", same);
    s32 len = -1; r = send(ts, 0x000e, 0, 0, &len);        /* WM_GETTEXTLENGTH */
    check("TxSendMessage(WM_GETTEXTLENGTH) = 9", len == 9);
    check("stack balanced", esp() == a);
    check("host methods still fine", !host.bad); dec(host.calls); dec(host.bad); put("\r\n");
    put(nbad ? "FAILED\r\n" : "ALL OK\r\n");
    ExitProcess(nbad);
}

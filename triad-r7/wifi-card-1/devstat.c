/* devstat ID...: how Windows left each device node: problem, its NTSTATUS, service, INF. QEMU test guest only. */
typedef unsigned short W; typedef unsigned U;
typedef struct { U a; W b, c; unsigned char d[8]; U pid; } KEY;
__declspec(dllimport) U CM_Locate_DevNodeW(U *, const W *, U); __declspec(dllimport) U CM_Get_DevNode_Status(U *, U *, U, U);
__declspec(dllimport) U CM_Get_DevNode_PropertyW(U, const KEY *, U *, void *, U *, U);
__declspec(dllimport) W *GetCommandLineW(void); __declspec(dllimport) void *GetStdHandle(U);
__declspec(dllimport) int WriteFile(void *, const void *, U, U *, void *); __declspec(dllimport) void ExitProcess(U);
static const KEY status_key = {0x4340a6c5, 0x93fa, 0x4706, {0x97, 0x2c, 0x7b, 0x64, 0x80, 0x08, 0xa5, 0xa7}, 12};
static const KEY service_key = {0xa45c254e, 0xdf1c, 0x4efd, {0x80, 0x20, 0x67, 0xd1, 0x46, 0xa8, 0x50, 0xe0}, 6};
static const KEY inf_key = {0xa8b865dd, 0x2e3d, 0x4094, {0xad, 0x97, 0xe5, 0x93, 0xa7, 0x0c, 0x75, 0xd6}, 5};
static W id[260], text[130]; static char out[900]; static U n;
static void say(const char *s) { while (*s) out[n++] = *s++; }
static void wide(const W *s) { while (*s && n < 800) out[n++] = (char)*s++; }
static void hex(U v) { U k; say("0x"); for (k = 0; k < 8; ++k) out[n++] = "0123456789abcdef"[v >> (28 - 4 * k) & 15]; }
static void string(U node, const char *name, const KEY *key) {
    U type = 0, size = sizeof(text) - 2; say(name);
    if (CM_Get_DevNode_PropertyW(node, key, &type, text, &size, 0)) say("-"); else { text[size / 2] = 0; wide(text); }
}
void start(void) {
    W *c = GetCommandLineW(); void *h = GetStdHandle((U)-11); U wr;
    while (*c && *c != ' ') ++c;
    for (;;) {
        U k = 0, node = 0, r, status = 0, problem = 0, type = 0, code = 0, size = sizeof(code);
        while (*c == ' ') ++c;
        if (!*c) break;
        while (*c && *c != ' ' && k < 259) id[k++] = *c++;
        id[k] = 0; n = 0; say("DEV "); wide(id); r = CM_Locate_DevNodeW(&node, id, 0); say(" found="); say(r ? "no" : "yes");
        if (!r) {
            CM_Get_DevNode_Status(&status, &problem, node, 0); say(" status="); hex(status); say(" problem="); hex(problem);
            say(" code="); if (CM_Get_DevNode_PropertyW(node, &status_key, &type, &code, &size, 0)) say("-"); else hex(code);
            string(node, " service=", &service_key); string(node, " inf=", &inf_key);
        }
        say("\r\n"); WriteFile(h, out, n, &wr, 0);
    }
    ExitProcess(0);
}

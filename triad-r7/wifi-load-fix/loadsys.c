/* loadsys NAME...: ask the kernel to load each service's driver, print the raw NTSTATUS. QEMU test guest only. */
typedef unsigned short W; typedef unsigned U; typedef struct { W n, m; W *p; } US;
__declspec(dllimport) long NtLoadDriver(US *); __declspec(dllimport) long RtlAdjustPrivilege(U, unsigned char, unsigned char, unsigned char *);
__declspec(dllimport) W *__stdcall GetCommandLineW(void); __declspec(dllimport) void *__stdcall GetStdHandle(U);
__declspec(dllimport) int __stdcall WriteFile(void *, const void *, U, U *, void *); __declspec(dllimport) void __stdcall ExitProcess(U);
static W path[300]; static char out[400];
void start(void) {
    static const char pre[] = "\\Registry\\Machine\\System\\CurrentControlSet\\Services\\";
    W *c = GetCommandLineW(); unsigned char old; void *h = GetStdHandle((U)-11); U wr;
    long pr = RtlAdjustPrivilege(10, 1, 0, &old);
    while (*c && *c != ' ') ++c;
    for (;;) {
        U i, k, n; long s; US u;
        while (*c == ' ') ++c;
        if (!*c) break;
        for (i = 0; pre[i]; ++i) path[i] = pre[i];
        for (k = n = 0; *c && *c != ' '; ++c) { path[i++] = *c; out[n++] = (char)*c; }
        path[i] = 0; u.n = (W)(i * 2); u.m = (W)(i * 2 + 2); u.p = path;
        s = NtLoadDriver(&u);
        out[n++] = ' '; out[n++] = '0'; out[n++] = 'x';
        for (k = 0; k < 8; ++k) out[n++] = "0123456789abcdef"[(U)s >> (28 - 4 * k) & 15];
        out[n++] = ' '; out[n++] = pr ? 'P' : 'p'; out[n++] = '\r'; out[n++] = '\n'; WriteFile(h, out, n, &wr, 0);
    }
    ExitProcess(0);
}

/* sdstat: ../wifi-card-1/devstat.c for the SD host and every child of the SD bus, without naming them. QEMU guest only.
   sdstat again: switch function 1 off, take away the note of its first start, switch it on. */
#define start devstat
#define GetCommandLineW list
#include "../wifi-card-1/devstat.c"
#undef GetCommandLineW
#undef start
__declspec(dllimport) W *GetCommandLineW(void); __declspec(dllimport) U CM_Get_Device_ID_ListW(const W *, W *, U, U);
__declspec(dllimport) U CM_Disable_DevNode(U, U); __declspec(dllimport) U CM_Enable_DevNode(U, U);
__declspec(dllimport) U CM_Open_DevNode_Key(U, U, U, U, void **, U); __declspec(dllimport) U RegDeleteValueW(void *, const W *);
static W names[2048], words[2200];
static U sd(void) { static const W bus[] = {'S', 'D', 0}; return CM_Get_Device_ID_ListW(bus, names, 2048, 1); }   /* by enumerator; the list ends with an empty name */
W *list(void)       /* "x ID ID ...", in place of the command line */
{
    static const char host[] = "x ACPI\\MOCH0001\\1 "; U i, n = 0;
    for (i = 0; host[i]; ++i) words[n++] = (W)host[i];
    if (!sd()) for (i = 0; names[i] || names[i + 1]; ++i) words[n++] = names[i] ? names[i] : ' ';
    words[n] = 0; return words;
}
static int has(const W *s, const char *part)
{
    U i;
    for (; *s; ++s) { for (i = 0; part[i] && s[i] == (W)part[i]; ++i) { } if (!part[i]) return 1; }
    return 0;
}
static void again(void)
{
    static const W note[] = L"MochaStartStep"; W *s = names; U node = 0, wr; void *key = 0;
    if (sd()) names[0] = 0;
    while (*s && !has(s, "&FN_1")) { while (*s) ++s; ++s; }
    n = 0; say("AGAIN found="); hex(*s ? CM_Locate_DevNodeW(&node, s, 0) : ~0u);
    say(" off="); hex(CM_Disable_DevNode(node, 0));
    say(" note="); hex(CM_Open_DevNode_Key(node, 2, 0, 1, &key, 0) ? ~0u : RegDeleteValueW(key, note));   /* KEY_SET_VALUE, existing, hardware key */
    say(" on="); hex(CM_Enable_DevNode(node, 0));
    say("\r\n"); WriteFile(GetStdHandle((U)-11), out, n, &wr, 0); ExitProcess(0);
}
void start(void) { if (has(GetCommandLineW(), " again")) again(); devstat(); }

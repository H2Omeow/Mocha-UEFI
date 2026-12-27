/* Read documented SystemCodeIntegrityInformation flags. The printed NTSTATUS
 * distinguishes unavailable data from a clear CodeIntegrityOptions bit. */
typedef unsigned long DWORD;
typedef long NTSTATUS;
typedef void *HANDLE;
__declspec(dllimport) NTSTATUS __stdcall NtQuerySystemInformation(DWORD, void *, DWORD, DWORD *);
__declspec(dllimport) HANDLE __stdcall GetStdHandle(DWORD);
__declspec(dllimport) int __stdcall WriteFile(HANDLE, const void *, DWORD, DWORD *, void *);
__declspec(dllimport) void __stdcall ExitProcess(DWORD);

static void output(char *text, DWORD value)
{
    static const char hex[] = "0123456789abcdef";
    DWORD length = 0, written, index;
    while (text[length] != '=')
        ++length;
    ++length;
    for (index = 0; index < 8; ++index)
        text[length++] = hex[(value >> (28 - index * 4)) & 15];
    text[length++] = '\r';
    text[length++] = '\n';
    WriteFile(GetStdHandle((DWORD)-11), text, length, &written, 0);
}

void __cdecl mainCRTStartup(void)
{
    struct { DWORD length, options; } information = {sizeof(information), 0};
    DWORD returned = 0;
    NTSTATUS status = NtQuerySystemInformation(103, &information, sizeof(information), &returned);
    char result[] = "NtQuerySystemInformation=00000000\r\n";
    char flags[] = "CodeIntegrityOptions=00000000\r\n";
    output(result, (DWORD)status);
    if (status >= 0 && returned == sizeof(information))
        output(flags, information.options);
    ExitProcess((status < 0 || returned != sizeof(information)) ? 1 : 0);
}

/* 把一个字体文件装进当前会话（重启就没了）：addfont.exe 完整路径。只用于没有中文字体的测试虚拟机 */
#include "g.h"
IMP s32 STD AddFontResourceA(const char *);
void start(void) {
    char *p = GetCommandLineA(), end = *p == '"' ? '"' : ' ';
    for (p++; *p && *p != end; p++) {}
    for (; *p == '"' || *p == ' '; p++) {}
    s32 n = AddFontResourceA(p);
    dec(n); put(p); put("\r\n");
    ExitProcess(!n);
}

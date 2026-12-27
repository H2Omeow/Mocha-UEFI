/* 系统没有 OpenGL 时的占位库：能载入、参数弹栈正确、如实报告没有。顺便验证超长命令行启动子进程 */
#include "g.h"
int _fltused;
typedef struct { u32 cb, r[8], x[9]; } SI; typedef struct { HANDLE p, t; u32 pid, tid; } PI;
IMP s32 STD CreateProcessA(const char *, char *, void *, void *, s32, u32, void *, const char *, SI *, PI *); IMP s32 STD GetExitCodeProcess(HANDLE, u32 *);
static u32 esp(void) { u32 v; __asm__ volatile("movl %%esp, %0" : "=r"(v)); return v; }
void start(void) {
    char *cl = GetCommandLineA();
    if (slen(cl) > 3000) ExitProcess(cl[slen(cl) - 1] == 'x' ? 42 : 43);          /* 子进程 */
    HANDLE m = LoadLibraryA("opengl32.dll"), g = LoadLibraryA("glu32.dll");
    check("LoadLibrary opengl32", m != 0); check("LoadLibrary glu32", g != 0);
    if (m) {
        void *STD (*create)(HANDLE) = GetProcAddress(m, "wglCreateContext"); s32 STD (*cur)(HANDLE, HANDLE) = GetProcAddress(m, "wglMakeCurrent");
        const char *STD (*str)(u32) = GetProcAddress(m, "glGetString"); void *STD (*gp)(const char *) = GetProcAddress(m, "wglGetProcAddress");
        void STD (*frustum)(double, double, double, double, double, double) = GetProcAddress(m, "glFrustum"); u32 STD (*err)(void) = GetProcAddress(m, "glGetError");
        SetLastError(0);
        u32 a = esp();
        void *c = create(0);
        check("wglCreateContext = 0, error 2000", !c && GetLastError() == 2000);
        check("wglGetProcAddress = 0, error 127", !gp("glGenBuffers") && GetLastError() == 127);
        check("wglMakeCurrent(0,0) = 1", cur(0, 0) == 1); check("wglMakeCurrent(1,1) = 0", cur((HANDLE)1, (HANDLE)1) == 0);
        check("glGetString = 0", !str(0x1f00)); check("glGetError = 0", !err());
        frustum(1, 2, 3, 4, 5, 6);
        check("stack balanced", esp() == a);
    }
    static char big[4000];
    u32 n = GetModuleFileNameA(0, big, 300);
    big[n++] = ' ';
    while (n < 3600) big[n++] = 'x';
    SI si; PI pi; u32 code = 0; memset(&si, 0, sizeof si); si.cb = 68;
    check("CreateProcess, 3600 chars", CreateProcessA(0, big, 0, 0, 0, 0, 0, 0, &si, &pi));
    check("child finished", !WaitForSingleObject(pi.p, 20000) && GetExitCodeProcess(pi.p, &code) && code == 42);
    put(nbad ? "FAILED\r\n" : "ALL OK\r\n");
    ExitProcess(nbad);
}

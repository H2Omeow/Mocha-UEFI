/* x86 版 opengl32.dll / glu32.dll 占位库。15035 的 ARM32 系统里没有这两个库，而不少现代程序只是挂名依赖，
 * 少了就整个启动不了。这里如实报告“没有可用的 OpenGL”，和没装显卡驱动时一样，由程序自己退回别的画法。
 * 不画任何东西。系统里有这两个库时，用的是系统的，不会用到这里。
 * 导出名和各自的参数字节数在 opengl32.def、glu32.def 里（由 tools/gen_gl.py 生成）。 */
#define F(name, body) __attribute__((naked, used)) void name(void) { __asm__(body); }
#define ERR(code) "movl $" #code ", %fs:0x34\n"            /* TEB 里的 LastErrorValue */
#define ZERO(n) F(zero##n, "xorl %eax, %eax\n ret $" #n)
F(zero0, "xorl %eax, %eax\n ret")                          /* glGetError 也返回 0：有的程序会一直循环到它返回 0 */
ZERO(4) ZERO(8) ZERO(12) ZERO(16) ZERO(20) ZERO(24) ZERO(28) ZERO(32) ZERO(36) ZERO(40) ZERO(44) ZERO(48) ZERO(52) ZERO(56) ZERO(60) ZERO(64) ZERO(68) ZERO(72)
F(noctx4, ERR(2000) "xorl %eax, %eax\n ret $4")            /* ERROR_INVALID_PIXEL_FORMAT */
F(noctx8, ERR(2000) "xorl %eax, %eax\n ret $8")
F(noproc4, ERR(127) "xorl %eax, %eax\n ret $4")            /* ERROR_PROC_NOT_FOUND */
F(current8, "xorl %eax, %eax\n cmpl $0, 8(%esp)\n jne 1f\n incl %eax\n ret $8\n1: movl $6, %fs:0x34\n ret $8")   /* 取消当前环境算成功 */

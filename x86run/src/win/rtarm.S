/* 编译器在 ARM Windows 上要用的除法辅助。约定：r0 除数，r1 被除数；返回 r0 商，r1 余数。
 * 有硬件除法就用（Cortex-A15 有，A9 没有）。不能用浮点做，会改动客户程序的浮点异常标志。 */
    .syntax unified
    .thumb
    .text
    .macro FN name
    .globl \name
    .def \name
    .scl 2
    .type 32
    .endef
    .p2align 2
    .thumb_func
\name:
    .endm

    FN __rt_udiv
    movw r2, :lower16:g_hwdiv
    movt r2, :upper16:g_hwdiv
    ldr r2, [r2]
    cbz r2, 1f
    .inst.w 0xfbb1f2f0              /* udiv r2, r1, r0 */
    mls r1, r2, r0, r1
    mov r0, r2
    bx lr
1:  movs r2, #0                     /* 商 */
    cmp r1, r0
    blo 3f
    clz r3, r0
    clz r12, r1
    sub r3, r3, r12                 /* 要左移的位数 */
    lsl r0, r0, r3
2:  cmp r1, r0
    ite hs
    subhs r1, r1, r0
    movlo r12, #0
    it hs
    movhs r12, #1
    orr r2, r12, r2, lsl #1
    lsrs r0, r0, #1
    subs r3, #1
    bpl 2b
3:  mov r0, r2
    bx lr

    FN __rt_sdiv
    push {r4, r5, r6, lr}
    asrs r4, r1, #31                /* 余数的符号 */
    eor r5, r4, r0, asr #31         /* 商的符号 */
    cmp r0, #0
    it lt
    rsblt r0, r0, #0
    cmp r1, #0
    it lt
    rsblt r1, r1, #0
    bl __rt_udiv
    eors r0, r5
    subs r0, r0, r5
    eors r1, r4
    subs r1, r1, r4
    pop {r4, r5, r6, pc}

/* 大栈帧要逐页碰一下，系统靠最下面的保护页给栈增加内存。r4 = 大小（字），返回字节数；只许改 r4、r12 */
    FN __chkstk
    lsls r4, r4, #2
    push {r5, r6}
    sub.w r12, sp, r4
    mov r5, sp
1:  sub.w r5, r5, #4096
    cmp r5, r12
    blo 2f
    ldr r6, [r5]
    b 1b
2:  ldr.w r6, [r12]
    pop {r5, r6}
    bx lr

/* 64 位：除数 r0:r1，被除数 r2:r3；商 r0:r1，余数 r2:r3 */
    .macro DIV64 name, impl
    FN \name
    push {r4, lr}
    sub sp, #16
    add r4, sp, #8
    str r4, [sp]
    mov r4, r0
    mov r0, r2
    mov r2, r4
    mov r4, r1
    mov r1, r3
    mov r3, r4
    bl \impl
    ldrd r2, r3, [sp, #8]
    add sp, #16
    pop {r4, pc}
    .endm
    DIV64 __rt_udiv64, rt_udivmod64
    DIV64 __rt_sdiv64, rt_sdivmod64
    .bss
    .p2align 2
    .globl g_hwdiv
g_hwdiv:
    .space 4

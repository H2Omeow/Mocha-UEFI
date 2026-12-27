/* 进出翻译代码。偏移：r[0..7] 在 0，eip 32，link 120；struct insn.eip 32；struct jslot.guest 8 */
    .syntax unified
    .thumb
    .text
    .macro FN name
    .globl \name
#ifdef X86RUN_WIN
    .def \name
    .scl 2
    .type 32
    .endef
#else
    .type \name, %function
#endif
    .p2align 2
    .thumb_func
\name:
    .endm

    FN jit_enter
    push.w {r4-r11, lr}
    vpush {d8-d15}                   /* 翻译代码用 q0-q7 放 XMM0-7 */
    sub sp, #28
    mov r12, r0
    str.w r12, [sp]
    movw r2, :lower16:jit_exit_link
    movt r2, :upper16:jit_exit_link
    movw r3, :lower16:jit_exit_ev
    movt r3, :upper16:jit_exit_ev
    strd r2, r3, [sp, #4]
    movw r2, :lower16:jit_call_exec
    movt r2, :upper16:jit_call_exec
    str r2, [sp, #12]
    ldmia.w r12, {r4-r11}
    bx r1

    FN jit_miss                      /* 查找表里的空项：r0 = x86 地址 */
    str.w r0, [r12, #32]
    movs r0, #0
    b jit_exit_ev

    FN jit_exit_link                 /* r1 = 跳转槽 */
    ldr r0, [r1, #8]
    str.w r0, [r12, #32]
    str.w r1, [r12, #120]
    movs r0, #0
    FN jit_exit_ev                   /* r0 = 事件 */
    stmia.w r12, {r4-r11}
    add sp, #28
    vpop {d8-d15}
    pop.w {r4-r11, pc}

    FN jit_call_exec                 /* r1 = 指令 */
    stmia.w r12, {r4-r11}
    ldr r2, [r1, #32]
    str.w r2, [r12, #32]
    mov r4, lr
    mov r0, r12
    bl x86_exec
    ldr.w r12, [sp]
    cbnz r0, 1f
    mov lr, r4
    ldmia.w r12, {r4-r11}
    bx lr
1:  add sp, #28
    vpop {d8-d15}
    pop.w {r4-r11, pc}

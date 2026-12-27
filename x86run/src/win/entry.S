/* 三个必须用汇编写的入口。都带完整的展开信息，系统的异常处理可以穿过它们。
 *
 * struct activation 的第一个成员是 guard_sp。
 */
    .syntax unified
    .thumb
    .text

    .macro FUNC name
    .globl \name
    .def \name
    .scl 2
    .type 32
    .endef
    .p2align 2
    .thumb_func
    .seh_proc \name
\name:
    .endm

/* u32 run_guarded(void *arg, u32 (*fn)(void *), void **guard_sp)
 * 调用 fn(arg)。之后随时可以用 guard_jump(*guard_sp, 码) 从更深处直接回到这里，返回那个码。 */
    FUNC run_guarded
    push.w {r4-r11, lr}
    .seh_save_regs_w {r4-r11, lr}
    sub sp, #4
    .seh_stackalloc 4
    vpush {d8-d15}
    .seh_save_fregs {d8-d15}
    .seh_endprologue
    mov r3, sp
    str r3, [r2]
    blx r1
    .globl guard_out
    .thumb_func
guard_out:
    .seh_startepilogue
    vpop {d8-d15}
    .seh_save_fregs {d8-d15}
    add sp, #4
    .seh_stackalloc 4
    pop.w {r4-r11, pc}
    .seh_save_regs_w {r4-r11, lr}
    .seh_endepilogue
    .seh_endproc

/* void guard_jump(void *guard_sp, u32 code) */
    FUNC guard_jump
    .seh_endprologue
    mov sp, r0
    mov r0, r1
    b.w guard_out
    .seh_endproc

/* u64 call_native(void *fn, const u32 core[4], const u32 *stack, u32 stack_bytes, double *vfp)
 * 按 ARM 的约定调用系统函数。vfp 非零时先装 d0-d7，返回后把 d0 存回 vfp[0]。
 * 系统函数里没人处理的异常会走到 native_seh，由它交给 x86 程序的异常处理。 */
    FUNC call_native
    push.w {r4-r7, r11, lr}
    .seh_save_regs_w {r4-r7, r11, lr}
    add.w r11, sp, #16
    .seh_nop_w
    mov r7, sp
    .seh_save_sp r7
    .seh_endprologue
    ldr r5, [r7, #24]                /* vfp */
    mov r4, r0
    mov r6, r1
    subs r0, r3, #0
    beq 2f
    sub.w sp, sp, r0
1:  subs r0, #4
    ldr r1, [r2, r0]
    str.w r1, [sp, r0]
    bne 1b
2:  cbz r5, 3f
    vldmia r5, {d0-d7}
3:  mov r12, r4
    ldm.w r6, {r0-r3}
    blx r12
    cbz r5, 4f
    vstr d0, [r5]
4:  mov sp, r7
    .seh_startepilogue
    mov sp, r7
    .seh_save_sp r7
    pop.w {r4-r7, r11, pc}
    .seh_save_regs_w {r4-r7, r11, lr}
    .seh_endepilogue
    .seh_handler native_seh, %except
    .seh_handlerdata
    .long 0
    .text
    .seh_endproc

/* 翻译代码跳到这里调系统函数：r0 = 服务号，r4-r11 是 x86 寄存器，[sp] 是 struct thread。
 * 栈还是 jit_enter 压好的那一帧，所以展开信息写的是 jit_enter 的开头几条；展开信息要求开头的指令长度一致（10 字节），这里正好放三条别的。
 * jit_hostcall 返回接着跑的翻译代码地址；0 = 回到 C */
    FUNC jit_host
    stmia.w r12, {r4-r11}
    .seh_save_regs_w {r4-r11, lr}
    mov.w r1, r0
    .seh_save_fregs {d8-d15}
    mov r0, r12
    .seh_stackalloc 28
    .seh_endprologue
    nop
    bl jit_hostcall
    ldr.w r12, [sp]
    cbz r0, 1f
    ldmia.w r12, {r4-r11}
    bx r0
1:  .seh_startepilogue
    add sp, #28
    .seh_stackalloc 28
    vpop {d8-d15}
    .seh_save_fregs {d8-d15}
    pop.w {r4-r11, pc}
    .seh_save_regs_w {r4-r11, lr}
    .seh_endepilogue
    .seh_endproc

/* 系统代码“调用”了一个 x86 地址：异常处理把 pc 改到这里，r12 是那个 x86 地址，其余寄存器原样。
 * 栈上摆成 struct cbframe：d0-d7、r4、r5、r11、lr、r0-r3，后面紧跟调用方压的参数。 */
    FUNC cb_entry
    push {r0-r3}
    .seh_stackalloc 16
    push.w {r4, r5, r11, lr}
    .seh_save_regs_w {r4, r5, r11, lr}
    vpush {d0-d7}
    .seh_save_fregs {d0-d7}
    .seh_endprologue
    mov r0, r12
    mov r1, sp
    bl guest_callback
    .seh_startepilogue
    vpop {d0-d7}
    .seh_save_fregs {d0-d7}
    pop.w {r4, r5, r11, lr}
    .seh_save_regs_w {r4, r5, r11, lr}
    add sp, #16
    .seh_stackalloc 16
    bx lr
    .seh_nop
    .seh_endepilogue
    .seh_endproc

/* u32 safe_read(u32 addr, u32 *out)：读不到时异常处理把 pc 改到 safe_fail */
    .globl safe_read
    .def safe_read
    .scl 2
    .type 32
    .endef
    .p2align 2
    .thumb_func
safe_read:
    .globl safe_load
    .thumb_func
safe_load:
    ldr r2, [r0]
    str r2, [r1]
    movs r0, #1
    bx lr
    .globl safe_fail
    .thumb_func
safe_fail:
    movs r0, #0
    bx lr

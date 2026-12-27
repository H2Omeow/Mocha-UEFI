/* Helpers that a compiler for ARM Windows calls. The tablet's Cortex-A15 divides in hardware.
 * __rt_udiv / __rt_sdiv: r0 divisor, r1 dividend; back: r0 quotient, r1 remainder. */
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
    udiv r2, r1, r0
    mls r1, r2, r0, r1
    mov r0, r2
    bx lr

    FN __rt_sdiv
    sdiv r2, r1, r0
    mls r1, r2, r0, r1
    mov r0, r2
    bx lr

/* Large stack frames: touch every page on the way down. r4 = size in words, back in bytes; only r4 and r12 may change. */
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

/* 64 bits: divisor r0:r1, dividend r2:r3; back: quotient r0:r1, remainder r2:r3. The work is done in arm.c. */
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

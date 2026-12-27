/* SPDX-License-Identifier: GPL-2.0-or-later
 * QEMU virt only. This program is linked only for the virt RAM map and HVC
 * conduit. Only the frozen rejection guards, not hardware initialization or
 * Windows park/wake service, run in the optional page fixture.
 */
.syntax unified
.cpu cortex-a15
.arch_extension virt
.arm
.section .boot,"ax",%progbits
.global _start, secondary_startup, __die, cortex_a9, lab_hold, lp1_target, lp2_target, raw_target
.equ shared, 0x41000000
.equ psci_version, 0x84000000
.equ psci_cpu_on, 0x84000003
.equ psci_affinity_info, 0x84000004

_start:
    mrc p15, 0, r0, c0, c0, 5
    tst r0, #3
    bne unexpected_start
    ldr r5, =shared
    ldr r0, =psci_version
    hvc #0
    str r0, [r5]
    ldr r6, =__tegra_cpu_reset_handler_data
    ldr r7, =data_inputs
    mov r8, #6
1:  ldr r0, [r7], #4
    str r0, [r6], #4
    subs r8, r8, #1
    bne 1b
    dsb sy
    mov r4, #1
.Lnext:
    add r6, r5, r4, lsl #6
    ldr r0, =psci_affinity_info
    mov r1, r4
    mov r2, #0
    mov r3, #0
    hvc #0
    str r0, [r6]
    ldr r0, =psci_cpu_on
    mov r1, r4
    ldr r2, =__tegra_cpu_reset_handler
    ldr r3, =0x1234a000
    add r3, r3, r4
    hvc #0
    str r0, [r6, #4]
    cmp r0, #0
    bne unexpected_start
2:  ldr r0, [r6, #12]
    cmp r0, #0
    beq 2b
    dmb sy
    ldr r0, =psci_affinity_info
    mov r1, r4
    mov r2, #0
    mov r3, #0
    hvc #0
    str r0, [r6, #8]
    add r4, r4, #1
    cmp r4, #4
    bne .Lnext
    mov r0, #1
    dmb sy
    str r0, [r5, #4]
    b lab_hold
unexpected_start:
    ldr r5, =shared
    mvn r0, #0
    str r0, [r5, #4]
    b lab_hold

/* Named endpoints stand in for subsequent Linux code or the platform error
 * action. The original dispatcher and the A15 normal instructions run before
 * these observers. No error-path PMC/CAR writes are assembled or executed. */
secondary_startup:
    mov r5, #1
    b observe
__die:
    mov r5, #2
    b observe
lp2_target:
    mov r5, #3
    b observe
lp1_target:
    mov r5, #4
    b observe
raw_target:
    mov r5, #5
    b observe
cortex_a9:
    mov r5, #6
observe:
    mrc p15, 0, r4, c0, c0, 5
    and r6, r4, #3
    ldr r1, =shared
    add r6, r1, r6, lsl #6
    str r0, [r6, #16]
    mrc p15, 0, r1, c1, c0, 0
    str r1, [r6, #20]
    mrc p15, 0, r1, c1, c0, 1
    str r1, [r6, #24]
    str r4, [r6, #28]
    mrs r1, cpsr
    str r1, [r6, #32]
    add r1, r6, #36
    stmia r1, {r7-r12,lr}
    dmb sy
    str r5, [r6, #12]
#if GUARD
    /* Low bits locate a fixture record; the complete MPIDR must agree.
     * Check the table's page against its separate, closed assignment before
     * using the pointer. No record is evidence of physical ownership. */
    and r6, r4, #3
    cmp r6, #1
    blo id_reject
    sub r6, r6, #1
    adr r1, claims
    add r1, r1, r6, lsl #3
    ldm r1, {r2,r3}
    cmp r2, r4
    bne id_reject
    ldr r1, =guard_pages
    add r1, r1, r6, lsl #12
    cmp r3, r1
    bne page_reject
    add r3, r1, #0xb00
#if GUARD == 2 || GUARD == 4
    mov r0, r1
#elif GUARD == 3
    cmp r6, #2
    addne r0, r1, #0x1000
    subeq r0, r1, #0x2000
#endif
    bx r3
id_reject:
    dsb sy
    wfi
    b id_reject
page_reject:
    dsb sy
    wfi
    b page_reject
claims:
    .word 0x80000001, guard_pages
#if GUARD == 4
    .word 0x80000102, guard_pages+4096
    .word 0x80000003, guard_pages+4096
#else
    .word 0x80000002, guard_pages+4096
    .word 0x80000003, guard_pages+8192
#endif
#endif
lab_hold:
    dsb sy
    wfi
    b lab_hold
.ltorg
.balign 4
data_inputs:
    .word PRESENT, LP1, LP2, SECONDARY, lp2_target, lp1_target
/* Independent fixture pages. The complete frozen linked code is embedded
 * byte-for-byte; no descriptors or permissions are fabricated. */
.section .lab_guards,"ax",%progbits
.global guard_pages
guard_pages:
.rept 3
90: .word 0xffffffff
    .space 0x7fc
    .incbin "resident.bin"
    .space 4096-(.-90b)
.endr
.section .note.GNU-stack,"",%progbits

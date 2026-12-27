/* Diskless QEMU virt only. No peripheral accesses or semihosting. */
.syntax unified
.arm
.section .boot,"ax",%progbits
.balign 4
.global _start,fixture_done
_start:
    ldr sp, =0x40f00000
    ldr ip, =RUN
    blx ip
fixture_done:
    b fixture_done
.ltorg
.section .image,"aw",%progbits
.incbin "fixture.bin"

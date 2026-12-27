/* Copies rows of 32-bit words out of the source picture. The source may be memory of a program that has gone away in the
 * meantime; a read that fails ends in the except part below and not in a blue screen. The compiler that builds this driver has
 * no __try for 32-bit ARM, so the scope table is written by hand; __C_specific_handler of the kernel reads it.
 *
 * ULONG MdmCopyRows(PVOID to, LONG toPitch, const VOID *from, LONG fromPitch, ULONG bytes, ULONG rows)
 * bytes is a multiple of 4. Whole registers only, eight at a time: the frame buffer is write-combined, and a burst of 32
 * aligned bytes leaves the processor in one piece. */
	.syntax unified
	.thumb
	.text
	.globl	MdmCopyRows
	.def	MdmCopyRows
	.scl	2
	.type	32
	.endef
	.p2align 2
	.thumb_func
	.seh_proc MdmCopyRows
MdmCopyRows:
	push.w	{r4-r11, lr}
	.seh_save_regs_w {r4-r11, lr}
	sub	sp, #4
	.seh_stackalloc 4
	.seh_endprologue
	.seh_handler __C_specific_handler, %except
.Lbegin:
	ldr.w	lr, [sp, #44]			@ rows
	ldr.w	r12, [sp, #40]			@ bytes
	cmp.w	r12, #0
	it	ne
	cmpne.w	lr, #0
	beq	.Lend
	sub.w	r1, r1, r12
	sub.w	r3, r3, r12
.Lrow:
	tst.w	r0, #31
	beq	.Laligned
	ldr	r4, [r2], #4
	str	r4, [r0], #4
	subs.w	r12, r12, #4
	bne	.Lrow
	b	.Lnext
.Laligned:
	subs.w	r12, r12, #32
	blo	.Ltail
.Lburst:
	pld	[r2, #192]
	ldmia.w	r2!, {r4-r11}
	stmia.w	r0!, {r4-r11}
	subs.w	r12, r12, #32
	bhs	.Lburst
.Ltail:
	adds.w	r12, r12, #32
	beq	.Lnext
.Lword:
	ldr	r4, [r2], #4
	str	r4, [r0], #4
	subs.w	r12, r12, #4
	bne	.Lword
.Lnext:
	add	r0, r1
	add	r2, r3
	ldr.w	r12, [sp, #40]
	subs.w	lr, lr, #1
	bne	.Lrow
.Lend:
	movs	r0, #0
	b	.Lout
.Lexcept:
	movs	r0, #1
.Lout:
	.seh_startepilogue
	add	sp, #4
	.seh_stackalloc 4
	pop.w	{r4-r11, pc}
	.seh_save_regs_w {r4-r11, pc}
	.seh_endepilogue
	.seh_handlerdata
	.long	1
	.rva	.Lbegin
	.rva	.Lend
	.long	1				@ EXCEPTION_EXECUTE_HANDLER, whatever it was
	.rva	.Lexcept
	.text
	.seh_endproc

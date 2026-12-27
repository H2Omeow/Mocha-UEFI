@ Assembled twice by build.py: once as A32 (-DA32) and once as Thumb-2. Every piece starts at a multiple of 64 bytes.
@ r0 = address of the data (or the count), r1 = seed. Only r0-r3 and floating point registers are changed.
	.syntax	unified
	.arch	armv7-a
	.fpu	neon-vfpv4
#ifdef A32
	.arm
#else
	.thumb
#endif
	.text
.macro	piece
	.balign	64
.endm
	piece				@ 0 VFP, unconditional
	vmov.f64 d0, #1.0
	vadd.f64 d0, d0, d0
	vcvt.s32.f64 s0, d0
	vmov	r0, s0
	bx	lr
	piece				@ 1 VFP load
	vldr	d0, [r0]
	vadd.f64 d0, d0, d0
	vcvt.s32.f64 s0, d0
	vmov	r0, s0
	bx	lr
	piece				@ 2 VFP with a condition that is true
	cmp	r0, r0
	it	eq
	vmoveq.f64 d0, #1.0
	vadd.f64 d0, d0, d0
	vcvt.s32.f64 s0, d0
	vmov	r0, s0
	bx	lr
	piece				@ 3 NEON load
	vld1.32	{d0}, [r0]
	vadd.f64 d0, d0, d0
	vcvt.s32.f64 s0, d0
	vmov	r0, s0
	bx	lr
	piece				@ 4 NEON arithmetic
	vmov.i32 d0, #2
	vmov	r0, s0
	bx	lr
	piece				@ 5 unaligned ldr
	ldr	r2, [r0]
	ldr	r3, [r0, #4]
	eor	r0, r2, r3
	bx	lr
	piece				@ 6 unaligned vldr
	vldr	d0, [r0]
	vmov	r2, r3, d0
	eor	r0, r2, r3
	bx	lr
	piece				@ 7 unaligned ldrd
	ldrd	r2, r3, [r0]
	eor	r0, r2, r3
	bx	lr
	piece				@ 8 unaligned ldm
	ldm	r0, {r2, r3}
	eor	r0, r2, r3
	bx	lr
	piece				@ 9 the long calculation: doubles, and the upper NEON registers
	vmov	s4, r1
	vcvt.f64.s32 d0, s4
	vmov.f64 d1, #1.0
	vmov.f64 d3, #0.5
	vdup.32	q8, r1
	vmov.i32 q9, #3
1:	vdiv.f64 d2, d1, d0
	vadd.f64 d0, d0, d2
	vmla.f64 d0, d3, d2
	vadd.i32 q8, q8, q9
	vshr.u32 q10, q8, #7
	veor	q8, q8, q10
	subs	r0, r0, #1
	bne	1b
	vmov	r0, r1, d0
	eor	r0, r0, r1
	vmov	r2, r3, d16
	eor	r0, r0, r2
	vmov	r2, r3, d17
	eor	r0, r0, r3, ror #11
	bx	lr
	.balign	64

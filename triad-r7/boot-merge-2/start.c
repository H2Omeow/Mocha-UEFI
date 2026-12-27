// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha: the first decision after the boot loader: start Android at once, or go on to the menu. From
 * ../boot-merge/start.c, with the two notes that ResetSystem (reset.c) leaves for a shutdown and a restart of Windows.
 *
 * The boot image holds this firmware, its device tree and, on the next page, Android's own kernel
 * (../boot-merge/layout.py).
 * Android's RAM disk and device tree are the image's RAM disk and device tree sections. So the boot loader puts
 * them where it always puts them and fills in the tree as for any start of Android, and starting Android is one
 * jump to its kernel with the registers the boot loader gave: nothing has been set up yet, nothing is undone.
 *
 * save_boot_params (arch/arm/mach-tegra/board.c) branches back to start.S through save_boot_params_ret. The
 * wrapper of that branch asks mocha_start_decide(). The MMU and the caches are off and .bss does not exist yet,
 * so every access is aligned, and the state and the stack are in .data. Android is started if its kernel is
 * complete behind this firmware and
 *   1. the note is there that the menu leaves before its reset (merge.h);
 *   2. or volume up is held: the way to Android whatever another note says;
 *   3. or there is no note from Windows and the command line says androidboot.mode=charger: a charger has switched
 *      the tablet on, and Android then only shows the battery.
 * A note is cleared when it is read. Every note but the one for Android is passed on to the menu.
 * Device registers written: the two words of the note, and the GPIO mode of the volume-up pin, which is put back.
 *
 * The firmware is linked to run at one address. If the boot loader has put it elsewhere, it first copies itself
 * there. That has never been seen on this tablet; it costs one comparison.
 */
#include <config.h>
#include <asm/io.h>
#include <asm/sections.h>
#include <linux/kernel.h>
#include <linux/libfdt.h>
#include <linux/string.h>
#include "merge.h"

#define RAM_LO		0x80000000U
#define RAM_HI		0xfd300000U	/* as in ../handoff-probe */
#define TREE_MAX	0x200000U
#define OWN_TREE_MAX	0x40000U

#define CAR		0x60006000U
#define GPIO_BIT	BIT(8)		/* the GPIO block in the L clock and reset words */
#define GPIO_Q		0x6000d400U	/* bank 4, port 0 */
#define VOLUME_UP	BIT(6)		/* active low, pull-up and input already on when the boot loader is done */

#define ZIMAGE_MAGIC	0x016f2818U
#define CHARGER		"androidboot.mode=charger"

enum { BY_NOTE = 1, BY_KEY, BY_CHARGER };

/* r1, r2, cpsr, sp, lr as the boot loader left them. In .data: written before .bss exists, copied on relocation. */
u32 mocha_start_regs[5] = { 0x5a5a5a5a, 0x5a5a5a5a, 0x5a5a5a5a, 0x5a5a5a5a, 0x5a5a5a5a };
u32 mocha_start_android = 0x5a5a5a5a;
u32 mocha_start_note = 0x5a5a5a5a;
u32 mocha_start_why = 0x5a5a5a5a;	/* BY_*, 0 none: the menu */

__asm__(".pushsection .data.mocha_start_stack, \"aw\", %progbits\n"
	".balign 8\n"
	".globl mocha_start_stack\n"
	"mocha_start_stack:\n"
	"	.space	2048\n"
	"mocha_start_stack_top:\n"
	".popsection\n"
	".pushsection .text.mocha_start_entry, \"ax\"\n"
	".arm\n"
	".globl __wrap_save_boot_params_ret\n"
	".type __wrap_save_boot_params_ret, %function\n"
	"__wrap_save_boot_params_ret:\n"
	"	adr	r3, __wrap_save_boot_params_ret\n"
	"	ldr	r12, 4f\n"
	"	cmp	r3, r12\n"
	"	bne	2f\n"
	"	ldr	r12, 5f\n"
	"	str	r1, [r12]\n"
	"	str	r2, [r12, #4]\n"
	"	mrs	r3, cpsr\n"
	"	str	r3, [r12, #8]\n"
	"	str	sp, [r12, #12]\n"
	"	str	lr, [r12, #16]\n"
	"	ldr	sp, 6f\n"
	"	mov	r0, r2\n"
	"	bl	mocha_start_decide\n"
	"	ldr	r12, 5f\n"
	"	ldr	r1, [r12]\n"
	"	ldr	r2, [r12, #4]\n"
	"	ldr	sp, [r12, #12]\n"
	"	ldr	lr, [r12, #16]\n"
	"	movs	r3, r0\n"
	"	beq	__real_save_boot_params_ret\n"
	"	mov	r0, #0\n"
	"	bx	r3\n"
	/* not where it is linked to run: copy 8 MiB there and start over. r0 only has to differ from U-Boot's marker. */
	"2:	ldr	r4, 7f\n"
	"	sub	r5, r3, r12\n"
	"	add	r5, r5, r4\n"
	"	add	r6, r4, #0x800000\n"
	"3:	ldmia	r5!, {r0, r3, r7-r12}\n"
	"	stmia	r4!, {r0, r3, r7-r12}\n"
	"	cmp	r4, r6\n"
	"	blo	3b\n"
	"	dsb	sy\n"
	"	isb	sy\n"
	"	mov	r0, #1\n"
	"	ldr	pc, 8f\n"
	"4:	.word	__wrap_save_boot_params_ret\n"
	"5:	.word	mocha_start_regs\n"
	"6:	.word	mocha_start_stack_top\n"
	"7:	.word	_start\n"
	"8:	.word	save_boot_params\n"
	".size __wrap_save_boot_params_ret, . - __wrap_save_boot_params_ret\n"
	".popsection\n");

static int ms_in_ram(u32 at, u32 len)
{
	return !(at & 3) && at >= RAM_LO && at < RAM_HI && len <= RAM_HI - at;
}

/* Android's zImage behind this firmware's device tree, 0 if it is not there or not complete */
static u32 ms_android(void)
{
	const void *own = _end;
	const struct mocha_android *a;
	const u32 *z;
	u32 page;

	if (fdt_magic(own) != FDT_MAGIC || fdt_totalsize(own) > OWN_TREE_MAX)
		return 0;
	page = ALIGN((u32)own + fdt_totalsize(own), ANDROID_ALIGN);
	a = (const struct mocha_android *)page;
	if (memcmp(a->mark, ANDROID_MARK, sizeof(a->mark)) || a->check != ~(a->kernel_at + a->kernel_size + a->end_at) ||
	    (a->kernel_at & 3) || a->kernel_at < sizeof(*a) || a->end_at > ANDROID_MAX || a->kernel_size > a->end_at ||
	    a->kernel_at > a->end_at - a->kernel_size)
		return 0;
	z = (const u32 *)(page + a->kernel_at);
	if (z[9] != ZIMAGE_MAGIC || z[10] || z[11] != a->kernel_size ||	/* start 0: it runs wherever it is */
	    memcmp((const void *)(page + a->end_at), ANDROID_END, sizeof(ANDROID_END)))
		return 0;
	return (u32)z;
}

static u32 ms_take_note(void)
{
	u32 note = readl((void *)PMC_NOTE), kind = note & NOTE_KIND;

	if (readl((void *)PMC_NOTE_NOT) != ~note)
		return 0;
	if (note != NOTE_ANDROID && note != NOTE_OFF && kind != NOTE_FAILED && kind != NOTE_WINDOWS)
		return 0;
	writel(0, (void *)PMC_NOTE);
	writel(0, (void *)PMC_NOTE_NOT);
	readl((void *)PMC_NOTE_NOT);	/* the writes have arrived before anything else is started */
	return note;
}

static int ms_volume_up(void)
{
	u32 mode, i, up = 0;

	if (!(readl((void *)(CAR + 0x010)) & GPIO_BIT) || (readl((void *)(CAR + 0x004)) & GPIO_BIT) ||
	    (readl((void *)(GPIO_Q + 0x10)) & VOLUME_UP))	/* off, in reset, or driven: leave it alone */
		return 0;
	mode = readl((void *)GPIO_Q) & VOLUME_UP;
	writel(VOLUME_UP << 8 | VOLUME_UP, (void *)(GPIO_Q + 0x80));	/* only this pin, to GPIO */
	for (i = 0; i < 128; i++)	/* some tens of microseconds; the last 32 count */
		if ((readl((void *)(GPIO_Q + 0x30)) & VOLUME_UP) && i >= 96)
			up++;
	writel(VOLUME_UP << 8 | mode, (void *)(GPIO_Q + 0x80));
	return !up;
}

/* the word, not just the letters, in the command line the boot loader has put into the tree at r2 */
static int ms_charger(u32 r2)
{
	const void *fdt = (const void *)r2;
	const char *args;
	int node, len, i, n = sizeof(CHARGER) - 1;

	if (!ms_in_ram(r2, sizeof(struct fdt_header)) || fdt_magic(fdt) != FDT_MAGIC || fdt_totalsize(fdt) > TREE_MAX ||
	    !ms_in_ram(r2, fdt_totalsize(fdt)) || fdt_check_header(fdt))
		return 0;
	node = fdt_path_offset(fdt, "/chosen");
	if (node < 0)
		return 0;
	args = fdt_getprop(fdt, node, "bootargs", &len);
	if (!args)
		return 0;
	for (i = 0; i + n <= len; i++)
		if ((!i || args[i - 1] == ' ') && !memcmp(args + i, CHARGER, n) &&
		    (i + n == len || args[i + n] == ' ' || !args[i + n]))
			return 1;
	return 0;
}

/* Android's kernel to jump to, or 0 to go on to the menu */
noinline u32 mocha_start_decide(u32 r2)
{
	u32 kernel = ms_android(), note = ms_take_note(), why = 0;

	if (note == NOTE_ANDROID)
		why = BY_NOTE;
	else if (ms_volume_up())
		why = BY_KEY;
	else if (note != NOTE_OFF && (note & NOTE_KIND) != NOTE_WINDOWS && ms_charger(r2))
		why = BY_CHARGER;
	mocha_start_android = kernel;
	mocha_start_note = note == NOTE_ANDROID ? 0 : note;
	mocha_start_why = why;
	return why ? kernel : 0;
}

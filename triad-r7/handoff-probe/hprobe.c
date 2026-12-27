// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha: show what the tablet's boot loader hands to this firmware. Read only.
 *
 * 1. save_boot_params (arch/arm/mach-tegra/board.c) branches back to start.S through save_boot_params_ret.
 *    The wrapper of that branch stores r0-r2, the CPSR, sp and lr. save_boot_params is five instructions and
 *    has replaced r0 (now 1 if it was not U-Boot's own marker, else 0), r3 and the condition flags by then;
 *    r1, r2, sp, lr and the rest of the CPSR are still the boot loader's. save_boot_params itself cannot be
 *    wrapped: start.S holds a weak definition of it in the object that calls it.
 * 2. Before board_early_init_f, the first function that touches clocks, pins or a UART, a few registers are
 *    sampled and what r2 points to is looked at: a flattened device tree or an ATAG list. From it come the
 *    initrd range, the length of the command line and the value of androidboot.mode. The initrd is compared
 *    with the pattern build.py generates, word by word, so a copy that is moved, cut or overwritten shows.
 *    Only if the tree or the pattern is not found, RAM is searched for both at 2 KiB steps.
 *    Nothing is dereferenced outside RAM_LO..RAM_HI. The MMU is off here, so every access is aligned.
 * 3. Before Windows is started everything is printed in lines starting "MHP". Each line of numbers ends in a
 *    check word, so that a line typed from a photo can be verified (build.py --decode). The lines stay
 *    HOLD_SECONDS, then start-up goes on as in the baseline image.
 *
 * The command line is not printed, only its length and the value of androidboot.mode.
 * Nothing is written to any device.
 */
#include <config.h>
#include <efi_loader.h>
#include <stdio.h>
#include <video.h>
#include <asm/io.h>
#include <linux/delay.h>
#include <linux/libfdt.h>
#include <linux/string.h>

#define RAM_LO		0x80000000U
#define RAM_HI		0xfd300000U	/* end of "System RAM" under Android on this tablet; ../mem-top-2 uses it too */
#define TREE_MAX	0x200000U
#define RD_MAX		0x2000000U
#define SCAN_STEP	0x800U		/* boot image page size */
#define HOLD_SECONDS	40
#define KEY2_SECONDS	10

#define CAR		0x60006000U
#define GPIO_Q		0x6000d400U	/* bank 4, port 0: bit 0 power, 6 volume up, 7 volume down, all active low */
#define PINMUX		0x70003000U
#define PMC		0x7000e400U
#define GPIO_BIT	BIT(8)		/* GPIO in the L clock and reset words */

#define ATAG_CORE	0x54410001U
#define ATAG_INITRD2	0x54420005U
#define ATAG_CMDLINE	0x54410009U
#define MAX_TAGS	12
#define MAX_FOUND	7

#define RD_MARK		"MOCHA-HANDOFF-RD"
#define RD_MARK_WORD	0x48434f4dU	/* "MOCH" */
#define TREE_MARK	"MOCHA-HANDOFF-DT"
#define RD_HEAD		8U		/* words: marker, size, ~size, two zeros */
#define RD_STEP		0x9e3779b1U
#define RD_XOR		0xa5c3f017U

enum { KIND, SIZE, MARK, ARGS, RD0, RD1, NTREE };		/* KIND: 0 nothing usable, 1 device tree, 2 ATAGs */
enum { R_MARK, R_BYTES, R_BAD, R_FIRST, R_LAST, R_RAW, NRD = R_RAW + 4 };
enum { CLK_L, RST_L, PIN_Q0, PIN_Q6, PIN_Q7, Q_CNF, Q_OE, Q_IN, NKEY };

int __real_board_early_init_f(void);
efi_status_t __real_efi_smbios_register(void);

extern u32 mocha_ap_early[3];	/* ../cpu-ap-board/ap-early.c: SCTLR, ACTLR, NSACR in mach_cpu_init */

/* All of this is in .data: written before relocation, when .bss does not exist yet, and copied with the image. */
u32 mocha_handoff_regs[6] = { 0x5a5a5a5a, 0x5a5a5a5a, 0x5a5a5a5a, 0x5a5a5a5a, 0x5a5a5a5a, 0x5a5a5a5a };
u32 mocha_handoff_tree[NTREE] = { 0xffffffff };
u32 mocha_handoff_head[8] = { 1 };
u32 mocha_handoff_rd[NRD] = { 1 };
u32 mocha_handoff_tags[MAX_TAGS][2] = { { 1 } };
u32 mocha_handoff_ntags = 1;
u32 mocha_handoff_found[1 + MAX_FOUND] = { 1 };	/* number of hits, then addresses; bit 0: a tree, not the pattern */
u32 mocha_handoff_scanned = 1;
u32 mocha_handoff_key[NKEY] = { 1 };
u32 mocha_handoff_pmc[4] = { 1 };
u32 mocha_handoff_scr[14] = { 1 };
char mocha_handoff_mode[24] = "?";
u32 mocha_hprobe_ran = 0x5a5a5a5a;

/* CNTRL, SCRATCH0, SENSOR_CTRL, RST_STATUS */
static const u16 mh_pmc_at[4] = { 0x000, 0x050, 0x1b0, 0x1b4 };
/*
 * Scratch words that neither coreboot's tegra124/sdram_lp0.c nor the tablet's Android kernel uses:
 * 34 43 49 52 53 118 119, then 109-115.
 */
static const u16 mh_scr_at[14] = {
	0x124, 0x22c, 0x244, 0x250, 0x254, 0x6f8, 0x6fc,
	0x6d4, 0x6d8, 0x6dc, 0x6e0, 0x6e4, 0x6e8, 0x6ec,
};

__asm__(".pushsection .text.mocha_handoff_entry, \"ax\"\n"
	".arm\n"
	".globl __wrap_save_boot_params_ret\n"
	".type __wrap_save_boot_params_ret, %function\n"
	"__wrap_save_boot_params_ret:\n"
	"	ldr	r12, 1f\n"
	"	str	r0, [r12]\n"
	"	str	r1, [r12, #4]\n"
	"	str	r2, [r12, #8]\n"
	"	mrs	r3, cpsr\n"
	"	str	r3, [r12, #12]\n"
	"	str	sp, [r12, #16]\n"
	"	str	lr, [r12, #20]\n"
	"	b	__real_save_boot_params_ret\n"
	"1:	.word	mocha_handoff_regs\n"
	".size __wrap_save_boot_params_ret, . - __wrap_save_boot_params_ret\n"
	".popsection\n");

static int mh_in_ram(u32 addr, u32 len)
{
	return !(addr & 3) && addr >= RAM_LO && addr < RAM_HI && len <= RAM_HI - addr;
}

static void mh_mode_from(const char *args, u32 len)
{
	static const char mh_key[] = "androidboot.mode=";
	u32 i, k, n = sizeof(mh_key) - 1;

	for (i = 0; i + n <= len; i++) {
		if (memcmp(args + i, mh_key, n))
			continue;
		args += i + n;
		len -= i + n;
		for (k = 0; k < sizeof(mocha_handoff_mode) - 1 && k < len && args[k] > ' ' && args[k] < 0x7f; k++)
			mocha_handoff_mode[k] = args[k];
		if (k)
			mocha_handoff_mode[k] = 0;	/* an empty value stays "-" */
		return;
	}
}

static u32 mh_last_cell(const void *prop, int len)
{
	return prop && len >= 4 && !(len & 3) ? fdt32_to_cpu(((const fdt32_t *)prop)[len / 4 - 1]) : 0;
}

static void mh_look_at_ramdisk(u32 at)
{
	const u32 *p = (const u32 *)at;
	u32 *r = mocha_handoff_rd;
	u32 i, n, want;

	if (!mh_in_ram(at, RD_HEAD * 4))
		return;
	for (i = 0; i < 4; i++)
		r[R_RAW + i] = p[i];
	if (memcmp(p, RD_MARK, 16))
		return;
	n = p[4];
	r[R_MARK] = 2;			/* the marker is there, but its size is not usable */
	r[R_BYTES] = n;
	if (p[5] != ~n || (n & 3) || n < RD_HEAD * 4 || n > RD_MAX || !mh_in_ram(at, n))
		return;
	r[R_MARK] = 1;
	n /= 4;
	for (i = RD_HEAD, want = RD_HEAD * RD_STEP; i < n; i++, want += RD_STEP) {
		if (p[i] == (want ^ RD_XOR))
			continue;
		if (!r[R_BAD]++)
			r[R_FIRST] = i * 4;
		r[R_LAST] = i * 4;
	}
}

static void mh_look_at_tree(const void *fdt)
{
	u32 *t = mocha_handoff_tree;
	u32 size = fdt_totalsize(fdt);
	const void *prop;
	int node, len;

	if (size < sizeof(struct fdt_header) || size > TREE_MAX || !mh_in_ram((u32)fdt, size) || fdt_check_header(fdt))
		return;
	t[KIND] = 1;
	t[SIZE] = size;
	prop = fdt_getprop(fdt, 0, "nvidia,dtsfilename", &len);
	if (prop)			/* 1: the tree of our own boot image, 2: another one */
		t[MARK] = len >= 16 && !memcmp(prop, TREE_MARK, 16) ? 1 : 2;
	node = fdt_path_offset(fdt, "/chosen");
	if (node < 0)
		return;
	prop = fdt_getprop(fdt, node, "bootargs", &len);
	if (prop && len > 0) {
		t[ARGS] = len;
		mh_mode_from(prop, len);
	}
	prop = fdt_getprop(fdt, node, "linux,initrd-start", &len);
	t[RD0] = mh_last_cell(prop, len);
	prop = fdt_getprop(fdt, node, "linux,initrd-end", &len);
	t[RD1] = mh_last_cell(prop, len);
}

static void mh_look_at_tags(const u32 *p)
{
	u32 *t = mocha_handoff_tree;
	u32 n, words, tag;

	t[KIND] = 2;
	for (n = 0; n < MAX_TAGS; n++, p += words) {
		if (!mh_in_ram((u32)p, 8))
			break;
		words = p[0];
		tag = p[1];
		if (!tag || words < 2 || words > 0x1000 || !mh_in_ram((u32)p, words * 4))
			break;
		mocha_handoff_tags[n][0] = tag;
		mocha_handoff_tags[n][1] = words;
		if (tag == ATAG_INITRD2 && words >= 4) {
			t[RD0] = p[2];
			t[RD1] = p[2] + p[3];
		} else if (tag == ATAG_CMDLINE) {
			t[ARGS] = strnlen((const char *)(p + 2), (words - 2) * 4);
			mh_mode_from((const char *)(p + 2), t[ARGS]);
		}
	}
	t[SIZE] = n;
	mocha_handoff_ntags = n;
}

static void mh_search_ram(void)
{
	u32 *f = mocha_handoff_found;
	u32 at, w, tree;

	mocha_handoff_scanned = 1;
	for (at = RAM_LO; at < RAM_HI; at += SCAN_STEP) {
		w = *(const u32 *)at;
		tree = w == cpu_to_fdt32(FDT_MAGIC);
		if (!tree && (w != RD_MARK_WORD || memcmp((void *)at, RD_MARK, 16)))
			continue;
		if (f[0] < MAX_FOUND)
			f[1 + f[0]] = at | tree;
		f[0]++;
	}
}

noinline void mocha_handoff_look(void)
{
	u32 r2 = mocha_handoff_regs[2];
	const u32 *p = (const u32 *)r2;
	u32 *k = mocha_handoff_key;
	u32 i;

	memset(mocha_handoff_tree, 0, sizeof(mocha_handoff_tree));
	memset(mocha_handoff_head, 0, sizeof(mocha_handoff_head));
	memset(mocha_handoff_rd, 0, sizeof(mocha_handoff_rd));
	memset(mocha_handoff_tags, 0, sizeof(mocha_handoff_tags));
	memset(mocha_handoff_found, 0, sizeof(mocha_handoff_found));
	memset(mocha_handoff_key, 0, sizeof(mocha_handoff_key));
	mocha_handoff_ntags = 0;
	mocha_handoff_scanned = 0;
	mocha_handoff_mode[0] = '-';
	mocha_handoff_mode[1] = 0;

	k[CLK_L] = readl((void *)(CAR + 0x010));
	k[RST_L] = readl((void *)(CAR + 0x004));
	k[PIN_Q0] = readl((void *)(PINMUX + 0x2fc));
	k[PIN_Q6] = readl((void *)(PINMUX + 0x314));
	k[PIN_Q7] = readl((void *)(PINMUX + 0x318));
	if ((k[CLK_L] & GPIO_BIT) && !(k[RST_L] & GPIO_BIT)) {
		k[Q_CNF] = readl((void *)(GPIO_Q + 0x00));
		k[Q_OE] = readl((void *)(GPIO_Q + 0x10));
		k[Q_IN] = readl((void *)(GPIO_Q + 0x30));
	}
	for (i = 0; i < ARRAY_SIZE(mh_pmc_at); i++)
		mocha_handoff_pmc[i] = readl((void *)(PMC + mh_pmc_at[i]));
	for (i = 0; i < ARRAY_SIZE(mh_scr_at); i++)
		mocha_handoff_scr[i] = readl((void *)(PMC + mh_scr_at[i]));

	if (mh_in_ram(r2, sizeof(mocha_handoff_head))) {
		for (i = 0; i < ARRAY_SIZE(mocha_handoff_head); i++)
			mocha_handoff_head[i] = p[i];
		if (fdt_magic(p) == FDT_MAGIC)
			mh_look_at_tree(p);
		else if (p[1] == ATAG_CORE)
			mh_look_at_tags(p);
	}
	mh_look_at_ramdisk(mocha_handoff_tree[RD0]);
	if (!mocha_handoff_tree[KIND] || mocha_handoff_rd[R_MARK] != 1)
		mh_search_ram();
}

int __wrap_board_early_init_f(void)
{
	mocha_handoff_look();
	return __real_board_early_init_f();
}

static void mh_line(const char *tag, const u32 *v, u32 n)
{
	char buf[128];
	u32 i, sum = 0x4d4850;
	int at = snprintf(buf, sizeof(buf), "MHP %s", tag);

	for (i = 0; i < n; i++) {
		at += snprintf(buf + at, sizeof(buf) - at, " %08x", v[i]);
		sum = ((sum << 5) | (sum >> 27)) + v[i];
	}
	snprintf(buf + at, sizeof(buf) - at, " /%04x\n", (sum ^ (sum >> 16)) & 0xffff);
	puts(buf);
}

noinline void mocha_hprobe(void)
{
	u32 i, in;

	mh_line("REG", mocha_handoff_regs, 6);
	mh_line("CPU", mocha_ap_early, 3);
	mh_line("TREE", mocha_handoff_tree, NTREE);
	mh_line("HEAD", mocha_handoff_head, 8);
	puts("MHP MODE ");
	puts(mocha_handoff_mode);
	puts("\n");
	mh_line("RD", mocha_handoff_rd, R_RAW);
	if (mocha_handoff_rd[R_MARK] != 1)
		mh_line("RAW", mocha_handoff_rd + R_RAW, 4);
	for (i = 0; i < mocha_handoff_ntags; i += 4)
		mh_line("TAGS", mocha_handoff_tags[i], 2 * min(4U, mocha_handoff_ntags - i));
	if (mocha_handoff_scanned)
		mh_line("FIND", mocha_handoff_found, 1 + min((u32)MAX_FOUND, mocha_handoff_found[0]));
	mh_line("KEY", mocha_handoff_key, NKEY);
	mh_line("PMC", mocha_handoff_pmc, 4);
	mh_line("SCRA", mocha_handoff_scr, 7);
	mh_line("SCRB", mocha_handoff_scr + 7, 7);
	video_sync_all();
	for (i = 0; i < HOLD_SECONDS; i++) {
		if (i == KEY2_SECONDS) {	/* the same pins again, after this firmware has set them up */
			in = readl((void *)(GPIO_Q + 0x30));
			mh_line("KEY2", &in, 1);
			puts("MHP DONE\n");
			video_sync_all();
		}
		udelay(1000000);
	}
	mocha_hprobe_ran = 1;
}

efi_status_t __wrap_efi_smbios_register(void)
{
	efi_status_t ret = __real_efi_smbios_register();

	if (mocha_hprobe_ran != 1)
		mocha_hprobe();
	return ret;
}

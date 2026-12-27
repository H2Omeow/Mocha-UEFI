/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef MOCHA_GPU_BOOT0_OBSERVE_H
#define MOCHA_GPU_BOOT0_OBSERVE_H

#include <i2c.h>
#include <linux/delay.h>
#include <stdio.h>
#include <video.h>

#define MOCHA_GPU_MMIO		6
#define MOCHA_GPU_PMIC		6
#define MOCHA_GPU_VALUES	(MOCHA_GPU_MMIO + 1 + MOCHA_GPU_PMIC)
#define MOCHA_GPU_NOT_READ	0x80000000u

/* ../gpu-board-facts/gpu-facts.c, unchanged: the snapshot's six register loads. */
extern void mocha_gpu_facts(u32 out[MOCHA_GPU_MMIO]);
/* gate.c: 0 only when every precondition row holds; reads f[] only. */
extern u32 mocha_gpu_gate(const u32 f[MOCHA_GPU_VALUES]);
/* boot0-read.c: one load at 0x57000000. */
extern u32 mocha_gpu_boot0(void);

/*
 * Called on the BSP right before do_bootefi_exec, where ../gpu-board-facts
 * calls its observer. The first part is that observer's: six always-on
 * registers, then the TPS65913 SMPS45 bytes, read the same way. Then the
 * gate decides from the printed values alone. Only when it is 0 is the
 * "reading GK20A" line printed and flushed, and BOOT_0 loaded once; a load
 * that stops the CPU leaves that line last on the screen. Otherwise BOOT_0
 * prints as 80000000 and the end line says "skipped". "sum" covers the 13
 * values, the gate and BOOT_0. No register or PMIC write.
 */
static noinline void mocha_show_gpu_boot0(void)
{
	static const u8 regs[MOCHA_GPU_PMIC] = { 0x44, 0x28, 0x2b, 0x2b, 0x28, 0x44 };
	u32 f[MOCHA_GPU_VALUES], gate, boot0 = MOCHA_GPU_NOT_READ, sum = 0;
	struct udevice *pmic = NULL;
	int i, v;

	puts("\nMocha R7 | GK20A BOOT_0 before Windows (read only)\n");
	puts("reading 6 registers\n");
	video_sync_all();
	mocha_gpu_facts(f);
	puts("begin schema=gpu-boot0/1\n");
	printf("pmc gpu_rg=%08x\n", f[0]);
	printf("car enb_x=%08x rst_x=%08x pllp_outc=%08x\n", f[1], f[2], f[3]);
	printf("mc hotrst_ctrl1=%08x hotrst_stat1=%08x\n", f[4], f[5]);
	puts("reading PMIC 0x58 on I2C bus 0\n");
	video_sync_all();
	for (i = 0; i < MOCHA_GPU_PMIC; ++i)
		f[MOCHA_GPU_MMIO + 1 + i] = MOCHA_GPU_NOT_READ;
	f[MOCHA_GPU_MMIO] = i2c_get_chip_for_busnum(0, 0x58, 1, &pmic);
	for (i = 0; !f[MOCHA_GPU_MMIO] && i < MOCHA_GPU_PMIC; ++i) {
		v = dm_i2c_reg_read(pmic, regs[i]);
		f[MOCHA_GPU_MMIO + 1 + i] = v;
		if (v < 0)
			break;
	}
	printf("pmic chip=%08x\n", f[6]);
	printf("pmic r44=%08x r28=%08x r2b=%08x\n", f[7], f[8], f[9]);
	printf("pmic r2b=%08x r28=%08x r44=%08x\n", f[10], f[11], f[12]);
	gate = mocha_gpu_gate(f);
	printf("gate=%08x\n", gate);
	if (!gate) {
		puts("reading GK20A BOOT_0 at 57000000\n");
		video_sync_all();
		boot0 = mocha_gpu_boot0();
	}
	printf("gk20a boot0=%08x\n", boot0);
	for (i = 0; i < MOCHA_GPU_VALUES; ++i)
		sum = (sum << 1 | sum >> 31) ^ f[i];
	sum = (sum << 1 | sum >> 31) ^ gate;
	sum = (sum << 1 | sum >> 31) ^ boot0;
	if (gate)
		printf("end result=skipped sum=%08x\n", sum);
	else
		printf("end result=read sum=%08x\n", sum);
	puts("Mocha R7 | read only | Windows continues in 30 seconds\n");
	video_sync_all();
	mdelay(30000);
}

#endif

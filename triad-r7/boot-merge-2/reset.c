// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha: the ResetSystem run-time service of the firmware that shares the boot partition with Android.
 *
 * ../shutdown-reset/reset.c resets the board for every reset type and leaves nothing behind, so a shutdown and a
 * restart of Windows look the same to the next start. This one leaves a note (merge.h) before the same reset.
 *
 * Windows asks for EfiResetShutdown when it is shut down, and for EfiResetWarm, then EfiResetCold, when it is
 * restarted and after a stop screen (HalReturnToFirmware in hal.dll, README.md). The chip that can switch the
 * tablet off is behind an I2C controller; driving that from here, inside a running system, is not worth the risk.
 * The firmware does it a few seconds later, when it finds the note.
 *
 * If Windows ran for less than QUICK_SECONDS, the note counts it; menu.c stops after QUICK_LIMIT in a row.
 *
 * The registers are one page, registered with the touch code's scoped run-time MMIO list (mocha_touch_map.c),
 * because the board's SetVirtualAddressMap refuses U-Boot's own efi_add_runtime_mmio() list. If that list is not
 * rebased, the slot is NULL and this function returns, as the placeholder did.
 */
#include <efi_loader.h>
#include <asm/io.h>
#include "merge.h"

#define AT(page, reg)	((page) + ((reg) - MOCHA_RTC_PMC))
#define CLOCKS_L	0x60006010UL	/* CLK_OUT_ENB_L */
#define RTC_CLOCK	0x10U	/* "rtc-tegra" in Android's kernel; U-Boot's table does not name it */

efi_status_t mocha_touch_add_mmio(void **slot, u32 len);

/* The page comes first: the checks of ../mem-top-2 look for the registered slot under this name. */
static struct {
	void *page;
	u32 started;	/* RTC seconds shortly before the Boot Manager was started */
	u32 quick;	/* as mocha_menu_quick */
} mocha_reset_pmc __efi_runtime_data = { (void *)MOCHA_RTC_PMC, 0, 0 };

efi_status_t efi_reset_system_init(void)
{
	int i;

	/* Reading a block whose clock is off hangs the chip. The boot loader leaves this one on (README.md). Should it
	 * ever be off, switch it on, for this read and for the one in the running system. */
	if (!(readl((void *)CLOCKS_L) & RTC_CLOCK)) {
		writel(readl((void *)CLOCKS_L) | RTC_CLOCK, (void *)CLOCKS_L);
		for (i = 0; i < 64; i++)	/* some microseconds */
			readl((void *)CLOCKS_L);
	}
	mocha_reset_pmc.started = readl((void *)RTC_SECONDS);
	mocha_reset_pmc.quick = mocha_menu_quick;
	/* A refusal leaves the firmware as it was: the slot stays physical until the map is committed,
	 * and a slot that is not in the list is never rebased, so drop it. */
	if (mocha_touch_add_mmio(&mocha_reset_pmc.page, MOCHA_RTC_PMC_USED) != EFI_SUCCESS)
		mocha_reset_pmc.page = NULL;
	return EFI_SUCCESS;
}

void __efi_runtime EFIAPI efi_reset_system(enum efi_reset_type reset_type, efi_status_t reset_status,
					   unsigned long data_size, void *reset_data)
{
	u8 *page = mocha_reset_pmc.page;
	u32 note = NOTE_OFF;

	if (!page)
		return;
	if (reset_type != EFI_RESET_SHUTDOWN) {
		note = NOTE_WINDOWS;
		if (readl(AT(page, RTC_SECONDS)) - mocha_reset_pmc.started < QUICK_SECONDS)
			note |= (mocha_reset_pmc.quick + 1) & NOTE_NUMBER;
	}
	writel(note, AT(page, PMC_NOTE));
	writel(~note, AT(page, PMC_NOTE_NOT));
	writel(readl(AT(page, PMC_SCRATCH0)) & ~BOOT_MODES, AT(page, PMC_SCRATCH0));
	writel(readl(AT(page, PMC_CNTRL)) | MAIN_RST, AT(page, PMC_CNTRL));
	for (;;)
		;
}

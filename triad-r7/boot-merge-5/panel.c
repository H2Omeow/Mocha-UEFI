// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha: where the panel is taken down (panel_off.h says how and why).
 *
 *   mocha_menu_panel_sleep()  at the start, when the boot loader's picture is still on (../boot-merge-4/display.patch then
 *                             switches the panel off and on again)
 *   mocha_menu_panel_off()    in the menu, before a reset and before the tablet is switched off
 *   mocha_panel_reset_system() as Windows' ResetSystem, in front of the one in ../boot-merge-3/reset.c, which does the rest
 *
 * The last one runs under Windows. Its registers are pages in the same list as those of the touch code and of reset.c
 * (mocha_touch_map.c, with more places); the clock and GPIO pages are the touch code's own. If one of them is missing, the
 * panel is left as it is and the tablet is reset or switched off all the same. The pages are registered together with the
 * picture that Windows gets (ld --wrap=efi_gop_register); the service is put in its place when boot services end
 * (ld --wrap=efi_runtime_detach).
 */
#include <efi_loader.h>
#include <linux/delay.h>
#include <asm/arch-tegra/pmc.h>
#include <asm/arch/powergate.h>
#include "../../touch-efi/overlay/mocha_touch.h"
#include "../../touch-platform/mocha_touch_hw.h"
#include "mocha_panel.h"
#include "panel_off.h"

#define CLOCKS		0x60006000UL
#define PMC		0x7000e400UL
#define TIMER		0x60005010UL	/* microseconds, runs all the time */
#define CAR_AND_GPIO	3U		/* window_bit() of the two in mocha_touch_map.c */
#define READS_A_MS	20000U		/* a wait also ends after so many reads, in case the timer stands still */

efi_status_t __real_efi_gop_register(void);
efi_status_t __wrap_efi_gop_register(void);
void __real_efi_runtime_detach(void);
void __wrap_efi_runtime_detach(void);

static __always_inline void wait_boot(void *timer, u32 ms)
{
	mdelay(ms);
}

static __always_inline void wait_timer(void *timer, u32 ms)
{
	u32 from = readl(timer), n;

	for (n = 0; n < ms * READS_A_MS && readl(timer) - from < ms * 1000; n++)
		;
}

static __always_inline struct panel_at at_boot(void)
{
	return (struct panel_at){
		.clocks = (void *)CLOCKS, .gpio = (void *)PANEL_GPIO, .dc_out = (void *)PANEL_DC_OUT,
		.dc = readl(&((struct pmc_ctlr *)PMC)->pmc_pwrgate_status) & BIT(TEGRA_POWERGATE_DIS) ? (void *)PANEL_DC : NULL,
		.dsi = { (void *)PANEL_DSI_A, (void *)PANEL_DSI_B }, .wait = wait_boot,
	};
}

noinline void mocha_menu_panel_sleep(void)
{
	const struct panel_at at = at_boot();

	panel_sleep(&at);
}

noinline void mocha_menu_panel_off(void)
{
	const struct panel_at at = at_boot();

	panel_sleep(&at);
	panel_supplies_off(&at);
}

static struct {
	void *timer, *dc, *dc_out, *dsi_a, *dsi_b;
} mocha_panel_pages __efi_runtime_data;

noinline efi_status_t __wrap_efi_gop_register(void)
{
	static const struct { ulong at; u32 used; } mocha_panel_page[] = {
		{ TIMER, 4 },
		{ PANEL_DC, offsetof(struct dc_ctlr, cmd.disp_win_header) + 4 },
		{ PANEL_DC_OUT, offsetof(struct dc_ctlr, win.win_opt) + 4 - (PANEL_DC_OUT - PANEL_DC) },
		{ PANEL_DSI_A, offsetof(struct dsi_ctlr, misc.dsi_status) + 4 },
		{ PANEL_DSI_B, offsetof(struct dsi_ctlr, misc.dsi_status) + 4 },
	};
	void **slot = &mocha_panel_pages.timer;
	int i;

	/* A slot that is not in the list is never given its new address, so drop it. */
	for (i = 0; i < ARRAY_SIZE(mocha_panel_page); i++) {
		slot[i] = (void *)mocha_panel_page[i].at;
		if (mocha_touch_add_mmio(&slot[i], mocha_panel_page[i].used) != EFI_SUCCESS)
			slot[i] = NULL;
	}
	return __real_efi_gop_register();
}

static noinline void __efi_runtime EFIAPI mocha_panel_reset_system(enum efi_reset_type reset_type, efi_status_t reset_status,
								  unsigned long data_size, void *reset_data)
{
	const struct panel_at at = {
		.clocks = mocha_touch_hw.car - (MT_CAR_PHYS - CLOCKS), .gpio = mocha_touch_hw.gpio - (MT_GPIO_PHYS - PANEL_GPIO),
		.dc = mocha_panel_pages.dc, .dc_out = mocha_panel_pages.dc_out,
		.dsi = { mocha_panel_pages.dsi_a, mocha_panel_pages.dsi_b },
		.timer = mocha_panel_pages.timer, .wait = wait_timer,
	};
	u8 there = mocha_touch_mapping.committed ? mocha_touch_mapping.verified : mocha_touch_mapping.registered;

	if ((there & CAR_AND_GPIO) == CAR_AND_GPIO && at.timer && at.dc && at.dc_out && at.dsi[0] && at.dsi[1]) {
		panel_sleep(&at);
		panel_supplies_off(&at);
	}
	efi_reset_system(reset_type, reset_status, data_size, reset_data);
}

noinline void __wrap_efi_runtime_detach(void)
{
	__real_efi_runtime_detach();
	efi_runtime_services.reset_system = mocha_panel_reset_system;
	efi_update_table_header_crc32(&efi_runtime_services.hdr);
}

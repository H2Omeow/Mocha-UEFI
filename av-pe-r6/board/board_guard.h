/* SPDX-License-Identifier: GPL-2.0+ */
/* Only the Mocha R6 board profile has granted this pre-OS owner SDMMC1. */
#include <asm/arch-tegra/ap.h>
#include <asm/arch-tegra/gp_padctrl.h>
#include "mocha_touch_hw.h"
#include "mocha_touch_platform.h"

static bool mocha_av_board_matches(ofnode root)
{
	ofnode wireless = ofnode_path("/sdhci@700b0000");
	ofnode car = ofnode_path("/clock@60006000");
	ofnode slot = ofnode_path("/sdhci@700b0400");
	ofnode emmc = ofnode_path("/sdhci@700b0600");
	const char *model = ofnode_read_string(root, "model");
	const char *status;
	fdt_size_t len;
	u32 irq[3], clk[2], rst[2];

	if (!model || strcmp(model, "Xiaomi Mi Pad A0101") ||
	    !ofnode_device_is_compatible(root, "xiaomi,mocha") ||
	    !ofnode_device_is_compatible(root, "nvidia,tegra124") ||
	    !ofnode_valid(slot) || !ofnode_is_enabled(slot) ||
	    !ofnode_device_is_compatible(slot, "nvidia,tegra124-sdhci") ||
	    ofnode_get_addr(slot) != 0x700b0400 ||
	    !ofnode_valid(emmc) || ofnode_is_enabled(emmc) ||
	    !ofnode_valid(wireless) || !ofnode_valid(car))
		return false;
	/* R6 leaves the SDIO instance disabled in U-Boot: no second owner. */
	status = ofnode_read_string(wireless, "status");
	if (!status || strcmp(status, "disabled") ||
	    !ofnode_device_is_compatible(wireless, "nvidia,tegra124-sdhci") ||
	    ofnode_get_addr_size_index(wireless, 0, &len) != 0x700b0000 || len != 0x200 ||
	    ofnode_read_u32_array(wireless, "interrupts", irq, 3) ||
	    irq[0] != 0 || irq[1] != 14 || irq[2] != 4 ||
	    ofnode_get_addr(car) != 0x60006000 ||
	    !ofnode_equal(ofnode_parse_phandle(wireless, "clocks", 0), car) ||
	    !ofnode_equal(ofnode_parse_phandle(wireless, "resets", 0), car) ||
	    ofnode_read_u32_array(wireless, "clocks", clk, 2) || clk[1] != 14 ||
	    ofnode_read_u32_array(wireless, "resets", rst, 2) || rst[1] != 14)
		return false;
	/* Physical HIDREV, distinct from the compiled-in board description.
	 * Neither value authenticates a tablet; the transport must select Mocha. */
	return tegra_get_chip() == CHIPID_TEGRA124 &&
	       mocha_touch_platform_stage() == MT_BOOT_SEALED && !mocha_touch_hw.offline &&
	       (mocha_touch_hw.sealed_addr == MT_ADDR_RMI || mocha_touch_hw.sealed_addr == MT_ADDR_MXT);
}

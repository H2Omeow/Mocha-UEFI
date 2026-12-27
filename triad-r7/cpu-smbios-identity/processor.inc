/* SPDX-License-Identifier: GPL-2.0+ */
/* Included at file scope by the passive board's scratch lib/smbios.c. */
#include <asm/arch-tegra/ap.h>
#include <asm/arch-tegra/gp_padctrl.h>
#include <asm/armv7.h>
#include <linux/libfdt.h>

static void mocha_processor_identity(struct smbios_type4 *t,
				     struct smbios_ctx *ctx)
{
	const void *fdt = gd->fdt_blob;
	u32 midr;

	/* Reject malformed lists as well as missing or prefix-only matches. */
	if (!fdt || fdt_check_header(fdt) ||
	    fdt_stringlist_count(fdt, 0, "compatible") < 2 ||
	    fdt_stringlist_search(fdt, 0, "compatible", "xiaomi,mocha") < 0 ||
	    fdt_stringlist_search(fdt, 0, "compatible", "nvidia,tegra124") < 0)
		return;
	if (tegra_get_chip() != CHIPID_TEGRA124)
		return;

	/* MIDR of this core only; ignore variant and revision for matching. */
	asm volatile("mrc p15, 0, %0, c0, c0, 0" : "=r" (midr));
	if ((midr & MIDR_PRIMARY_PART_MASK) != MIDR_CORTEX_A15_R0P0)
		return;

	t->processor_type = SMBIOS_PROCESSOR_TYPE_CENTRAL;
	t->processor_family = SMBIOS_PROCESSOR_FAMILY_EXT;
	t->processor_family2 = SMBIOS_PROCESSOR_FAMILY_ARMV7;
	t->processor_id[0] = midr;
	t->processor_id[1] = 0;
	t->processor_manufacturer = smbios_add_string(ctx, "NVIDIA");
	t->processor_version = smbios_add_string(ctx, "NVIDIA Tegra K1 (ARM Cortex-A15)");
	t->status = BIT(6) | SMBIOS_PROCESSOR_STATUS_ENABLED; /* populated */
}

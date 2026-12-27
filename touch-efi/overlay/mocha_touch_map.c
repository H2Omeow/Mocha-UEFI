// SPDX-License-Identifier: GPL-2.0+
/* Scoped alternative to efi_add_runtime_mmio(): no boot-heap list at SVAM. */
#include <asm/sections.h>
#include "mocha_touch.h"
#ifndef CONFIG_MOCHA_TOUCH_QEMU
#include "mocha_touch_hw.h"
#endif

#define MAX_WINDOWS 4
#define ADDRESS_LIMIT (1ULL << 32)

struct window {
	void **slot; /* PHYSICAL slot address, used only up to SVAM commit */
	u32 base;
	u32 len;
	u8 bit; /* Diagnostic identity, independent of registration order. */
};
static struct window __efi_runtime_data windows[MAX_WINDOWS];
static unsigned int __efi_runtime_data nwin;

static u8 window_bit(u32 base)
{
#ifdef CONFIG_MOCHA_TOUCH_QEMU
	return base == 0x09010fe0 ? 8 : 0; /* PL031 PID0 of the alias fixture */
#else
	if (base == MT_CAR_PHYS)
		return 1;
	if (base == MT_GPIO_PHYS)
		return 2;
	if (base == MT_I2C_PHYS)
		return 4;
	return 0;
#endif
}

/* Only trusted firmware calls this. EFI_MEMORY_RUNTIME is set by EFI_MMAP_IO. */
efi_status_t mocha_touch_add_mmio(void **slot, u32 len)
{
	uintptr_t ptr = (uintptr_t)slot;
	u64 base;
	efi_status_t rc;
	unsigned int i;

	if (!slot || !len || len > EFI_PAGE_SIZE || !IS_ALIGNED(ptr, sizeof(*slot)) ||
	    ptr < (uintptr_t)__efi_runtime_start ||
	    ptr > (uintptr_t)__efi_runtime_stop - sizeof(*slot))
		return EFI_INVALID_PARAMETER;
	base = (uintptr_t)*slot;
	if (!base || base + len > ADDRESS_LIMIT ||
	    (base & EFI_PAGE_MASK) + len > EFI_PAGE_SIZE)
		return EFI_INVALID_PARAMETER;
	for (i = 0; i < nwin; i++) {
		if (windows[i].slot == slot ||
		    (base & ~((u64)EFI_PAGE_MASK)) == (windows[i].base & ~EFI_PAGE_MASK))
			return EFI_INVALID_PARAMETER;
	}
	if (nwin == MAX_WINDOWS)
		return EFI_OUT_OF_RESOURCES;
	rc = efi_add_memory_map(base, len, EFI_MMAP_IO);
	if (rc != EFI_SUCCESS)
		return rc;
	windows[nwin].slot = slot;
	windows[nwin].base = base;
	windows[nwin].len = len;
	windows[nwin].bit = window_bit(base);
	mocha_touch_mapping.registered |= windows[nwin].bit;
	nwin++;
	return EFI_SUCCESS;
}

static bool __efi_runtime overlap(u64 a, u64 bytes, u64 b, u64 span)
{
	return a < b + span && b < a + bytes;
}

/* winprobe_set_virtual_address_map validated all EFI_MEMORY_RUNTIME ranges
 * (nonempty aligned pages, 32-bit extents). Require unique PA and VA coverage
 * for the WHOLE span, not just the first address or an inclusive end.
 */
static bool __efi_runtime map_window(const struct window *w,
		const struct efi_mem_desc *map, efi_uintn_t count, efi_uintn_t stride,
		uintptr_t *newaddr)
{
	const u8 *entry = (const void *)map;
	const struct efi_mem_desc *match = NULL;
	u64 va, bytes;
	efi_uintn_t i;

	for (i = 0; i < count; i++, entry += stride) {
		const struct efi_mem_desc *d = (const void *)entry;

		if (!(d->attribute & EFI_MEMORY_RUNTIME))
			continue;
		bytes = d->num_pages << EFI_PAGE_SHIFT;
		if (!overlap(w->base, w->len, d->physical_start, bytes))
			continue;
		if (match || d->type != EFI_MMAP_IO || w->base < d->physical_start ||
		    (u64)w->base + w->len > d->physical_start + bytes)
			return false;
		match = d;
	}
	/* ARM32 Windows reserves the null page. A missing virtual page base
	 * must not turn an in-page register offset into a live pointer. */
	if (!match || !match->virtual_start)
		return false;
	va = match->virtual_start + (w->base - match->physical_start);
	if (va + w->len > ADDRESS_LIMIT)
		return false;
	entry = (const void *)map;
	for (i = 0; i < count; i++, entry += stride) {
		const struct efi_mem_desc *d = (const void *)entry;

		if (d != match && (d->attribute & EFI_MEMORY_RUNTIME) &&
		    overlap(va, w->len, d->virtual_start, d->num_pages << EFI_PAGE_SHIFT))
			return false;
	}
	*newaddr = (uintptr_t)va;
	return true;
}

void __efi_runtime mocha_touch_virtual_map(const struct efi_mem_desc *map,
					  efi_uintn_t count, efi_uintn_t stride)
{
	uintptr_t value[MAX_WINDOWS];
	u8 verified = 0;
	bool ok = true;
	unsigned int i;

	/* Validate first, then rebase all or invalidate all. This is called at
	 * the commit point, never on a retryable failure of the system SVAM. */
	for (i = 0; i < nwin; i++) {
		if ((uintptr_t)*windows[i].slot == windows[i].base &&
		    map_window(&windows[i], map, count, stride, &value[i]))
			verified |= windows[i].bit;
		else
			ok = false;
	}
	mocha_touch_mapping.verified = verified;
	mocha_touch_mapping.committed = true;
	if (!ok)
		mocha_touch_disable();
	for (i = 0; i < nwin; i++) {
		*windows[i].slot = ok ? (void *)value[i] : NULL;
		windows[i].slot = NULL;
	}
	nwin = 0;
}

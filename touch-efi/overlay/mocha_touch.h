/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef __MOCHA_TOUCH_H
#define __MOCHA_TOUCH_H

#include <efi_loader.h>

#define MOCHA_TOUCH_GUID EFI_GUID(0x885735a1, 0xb302, 0x48d0, \
				  0x89, 0x20, 0x4d, 0x4f, 0x43, 0x48, 0x54, 0x50)
#define MOCHA_TOUCH_WIRE_SIZE 24U
#define MOCHA_TOUCH_DIAG_SIZE 16U
#define MOCHA_TOUCH_SNAPSHOT_SIZE 64U
#define MOCHA_TOUCH_I2C_BOOT_SIZE 56U

/* Boot-only decoder evidence. A result is 0 until tested, 1 for a strict
 * match, or a negative value for an excluded or failed candidate. */
struct mocha_touch_probe {
	u32 rmi_evidence, mxt_evidence;
	int rmi_result, mxt_result;
	u8 mode; /* 0 unknown, 1 F11, 2 F12, 3 native mXT, 4 HID mXT */
};
void mocha_touch_decoder_evidence(struct mocha_touch_probe *out);

enum mocha_touch_variable {
	MOCHA_TOUCH_NONE,
	MOCHA_TOUCH_STATE,
	MOCHA_TOUCH_DIAG,
	MOCHA_TOUCH_SNAPSHOT,
	MOCHA_TOUCH_I2C_BOOT,
};

/* Firmware-private callback result, NOT the wire layout. */
struct mocha_touch_sample {
	u8 source;
	u8 down;
	u16 x;
	u16 y;
	u16 max_x;
	u16 max_y;
};

/* Boot only: 0 = success. The platform leaves the OS bootable on failure. */
int mocha_touch_platform_init(void);
unsigned int mocha_touch_platform_stage(void);
int mocha_touch_platform_fault(void);
void mocha_touch_platform_abort(void);
int mocha_touch_decoder_init(void);
efi_status_t mocha_touch_add_mmio(void **slot, u32 len);
void mocha_touch_init(void);
#ifdef CONFIG_MOCHA_TOUCH_ACPI_SOURCE
bool mocha_touch_boot_ready(void);
#endif

/* Direct linkage. No saved code pointers, DM objects, or OS-supplied offsets. */
int __efi_runtime mocha_touch_poll(struct mocha_touch_sample *out);
enum mocha_touch_variable __efi_runtime mocha_touch_lookup(const u16 *name,
							   const efi_guid_t *guid);
efi_status_t __efi_runtime mocha_touch_get(enum mocha_touch_variable var,
					    u32 *attributes, efi_uintn_t *size, void *data);
void __efi_runtime mocha_touch_virtual_map(const struct efi_mem_desc *map,
					  efi_uintn_t count, efi_uintn_t stride);
void mocha_touch_exit_boot_services(void);
struct mocha_touch_map_status {
	u8 registered, verified;
	bool committed;
};
extern struct mocha_touch_map_status mocha_touch_mapping;
void __efi_runtime mocha_touch_disable(void);

#endif

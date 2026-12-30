/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef MOCHA_BOOT_LOGO_H
#define MOCHA_BOOT_LOGO_H

#include <linux/types.h>

struct acpi_rsdp;
struct efi_object;

struct mocha_boot_logo {
	struct acpi_rsdp *previous;
	u64 tables;
	void *bitmap;
	char *routes[2];
	bool published;
};

/* Call immediately before starting the loaded image, after the last LCD message. Only Windows gets the logo. */
void mocha_boot_logo_begin(struct mocha_boot_logo *logo, struct efi_object *handle);
/* Call if the loader returns, before reporting its result on the LCD. */
void mocha_boot_logo_end(struct mocha_boot_logo *logo);

#endif

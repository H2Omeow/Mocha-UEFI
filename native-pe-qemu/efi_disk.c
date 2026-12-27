// SPDX-License-Identifier: GPL-2.0+
/* Boot a private, read-only QEMU virtio ESP through the firmware's EFI API. */
#include <command.h>
#include <efi_device_path.h>
#include <efi_loader.h>
#include <linux/delay.h>
#include <stdio.h>
#include "mocha_winacpi.h"

static int boot_pe(struct cmd_tbl *cmdtp, int flag, int argc, char *const argv[])
{
    struct winprobe_acpi acpi = {};
    struct efi_device_path *device = NULL, *file = NULL;
    efi_handle_t image = NULL;
    efi_status_t status;

    if (run_command("virtio scan", 0))
        return CMD_RET_FAILURE;
    status = efi_init_obj_list();
    if (status == EFI_SUCCESS)
        status = efi_install_fdt(EFI_FDT_USE_INTERNAL);
    if (status == EFI_SUCCESS)
        status = winprobe_install_acpi(&acpi, NULL);
    if (status == EFI_SUCCESS) {
        /* The host publishes the EHCI ACPI node before the EFI boot manager starts. */
        mdelay(1800);
        status = efi_dp_from_name("virtio", "0:1", "/EFI/BOOT/BOOTARM.EFI", &device, &file);
    }
    if (status == EFI_SUCCESS)
        status = EFI_CALL(efi_load_image(false, efi_root, file, NULL, 0, &image));
    printf("QEMU PE EFI LoadImage = 0x%llx\n", (unsigned long long)status);
    if (file)
        efi_free_pool(file);
    if (device)
        efi_free_pool(device);
    if (status == EFI_SUCCESS)
        status = do_bootefi_exec(image, NULL);
    printf("QEMU PE EFI application returned 0x%llx\n", (unsigned long long)status);
    return status == EFI_SUCCESS ? CMD_RET_SUCCESS : CMD_RET_FAILURE;
}

U_BOOT_CMD(winprobe, 2, 0, boot_pe, "boot the QEMU ARM32 PE removable EFI application", "acpi");

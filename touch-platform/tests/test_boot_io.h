/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef MOCHA_TOUCH_TEST_BOOT_IO_H
#define MOCHA_TOUCH_TEST_BOOT_IO_H
/* Boot-service/MMIO substitutions for test_boot.c, never compiled into firmware. */
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <errno.h>

typedef uint32_t u32, fdt_size_t;
typedef uintptr_t efi_status_t;
typedef int ofnode;
struct ofnode_phandle_args { ofnode node; unsigned args_count, args[2]; };
struct udevice { ofnode node; };
struct clk { unsigned id; };
struct reset_ctl { unsigned id; };
struct gpio_desc { unsigned gpio, flags; };
#define BIT(n) (1U << (n))
#define DIV_ROUND_UP(n, d) (((n) + (d) - 1) / (d))
#define UCLASS_PMIC 1
#define CLOCK_ID_PERIPH 1
#define GPIOD_IS_IN BIT(0)
#define GPIOD_IS_OUT BIT(1)
#define GPIOD_ACTIVE_LOW BIT(2)
#define GPIOD_IS_OUT_ACTIVE BIT(3)
#define NV_PA_APB_MISC_BASE 0x70000000UL
#define NV_PA_GPIO_BASE 0x6000d000UL
#define PMUX_PINGRP_DDC_SCL_PV4 (0x114 / 4)
#define PMUX_PINGRP_DDC_SDA_PV5 (0x118 / 4)
#define PMUX_PINGRP_PK4 (0x1e0 / 4)
#define PMUX_PINGRP_KB_ROW7_PR7 (0x2d8 / 4)
#define EFI_SUCCESS 0
#define EFI_INVALID_PARAMETER 2
#define EFI_OUT_OF_RESOURCES 9
#define SMPS10_CTRL 0x3c /* real ARM build includes U-Boot palmas.h */

ofnode ofnode_path(const char *path);
bool ofnode_is_enabled(ofnode node);
int ofnode_device_is_compatible(ofnode node, const char *compat);
#define ofnode_valid(n) ((n) >= 0)
#define ofnode_equal(a,b) ((a) == (b))
#define of_machine_is_compatible(c) ofnode_device_is_compatible(0,c)
#define device_is_compatible(d,c) ofnode_device_is_compatible((d)->node,c)
unsigned ofnode_get_addr_size_index(ofnode node, int index, fdt_size_t *size);
unsigned ofnode_read_u32_default(ofnode node, const char *prop, unsigned def);
int ofnode_parse_phandle_with_args(ofnode node, const char *prop, const char *cells,
				   int count, int index, struct ofnode_phandle_args *out);
u32 readl(void *addr);
void writel(u32 value, void *addr);
#define clrsetbits_le32(a,c,s) writel((readl(a) & ~(c)) | (s), (a))
#define setbits_le32(a,s) clrsetbits_le32(a, 0U, s)
#define clrbits_le32(a,c) clrsetbits_le32(a, c, 0U)
void mdelay(unsigned ms);
void udelay(unsigned us);
unsigned counter_frequency(void);
int gpio_request_by_name_nodev(ofnode node, const char *prop, int index, struct gpio_desc *d, unsigned flags);
int dm_gpio_set_dir_flags(struct gpio_desc *d, unsigned flags);
int dm_gpio_get_value(struct gpio_desc *d);
int dm_gpio_set_value(struct gpio_desc *d, int value);
void dm_gpio_free(void *unused, struct gpio_desc *d);
int uclass_get_device_by_of_path(int id, const char *path, struct udevice **dev);
int pmic_reg_read(struct udevice *pmic, unsigned reg);
int pmic_reg_write(struct udevice *pmic, unsigned reg, unsigned value);
int clk_get_by_name_nodev(ofnode node, const char *name, struct clk *clk);
int reset_get_by_index_nodev(ofnode node, int index, struct reset_ctl *rst);
unsigned long clock_get_rate(int id);
int reset_assert(struct reset_ctl *rst);
int reset_deassert(struct reset_ctl *rst);
int clk_enable(struct clk *clk);
int clk_disable(struct clk *clk);
void reset_free(struct reset_ctl *rst);
#endif

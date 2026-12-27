// SPDX-License-Identifier: GPL-2.0+
/* Exercise production boot-only helpers. The linker discards unrelated DM calls. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#define MOCHA_TOUCH_BOOT_HOST_TEST
#include "../mocha_touch_platform.c"

static struct udevice pmic = { .node = 1 };
static unsigned char regs[256];
static unsigned elapsed, settle_at, chg_at, upstream_reads, writes, resets;
static int transfer_rc, reset_rc, gpio_rc;
static unsigned usecs, load_us, settle_after_us;
static bool load_seen, stuck_flush, stuck_load;
static efi_status_t map_rc;
enum { ROOT, PMIC, MASTER, OWNER, GPIO, CAR };
static const struct {
	const char *name;
	unsigned gpio, polarity;
} pins[] = {
	{ "scl-gpios", 172, 0 }, { "sda-gpios", 173, 0 },
	{ "reset-gpios", 84, 1 }, { "irq-gpios", 143, 1 },
};
static struct {
	u32 gpio[0x800 / 4], pads[0x400 / 4];
} pin_regs, inherited;
static u32 car[0x70 / 4], i2c[0x90 / 4];
static unsigned char claimed[256], pmic_write_order[24];
static unsigned busy_gpio, direction_error, ignored_pad, fail_pmic_reg, fail_countdown;
static unsigned reset_asserted_at, reset_released_at;

static const unsigned fixture_pad[] = { 0x114, 0x118, 0x1e0, 0x2d8 };

static u32 *register_word(void *addr)
{
	uintptr_t a = (uintptr_t)addr;
	assert(!(a & 3));
	if (a >= 0x6000d000 && a < 0x6000d000 + sizeof(pin_regs.gpio))
		return &pin_regs.gpio[(a - 0x6000d000) / 4];
	if (a >= 0x70003000 && a < 0x70003000 + sizeof(pin_regs.pads))
		return &pin_regs.pads[(a - 0x70003000) / 4];
	if (a >= 0x60006358 && a < 0x60006358 + sizeof(car))
		return &car[(a - 0x60006358) / 4];
	assert(a >= 0x7000c700 && a < 0x7000c700 + sizeof(i2c));
	return &i2c[(a - 0x7000c700) / 4];
}

ofnode ofnode_path(const char *path)
{
	if (!strcmp(path, "/i2c@7000c700")) return MASTER;
	if (!strcmp(path, "/mocha-touch-firmware")) return OWNER;
	if (!strcmp(path, "/gpio@6000d000")) return GPIO;
	if (!strcmp(path, "/clock@60006000")) return CAR;
	return -1;
}

bool ofnode_is_enabled(ofnode node) { return node == OWNER; }

unsigned ofnode_get_addr_size_index(ofnode node, int index, fdt_size_t *size)
{
	assert(node == MASTER && !index);
	*size = 0x100;
	return 0x7000c700;
}

unsigned ofnode_read_u32_default(ofnode node, const char *prop, unsigned def)
{
	assert(node == MASTER && !strcmp(prop, "clock-frequency"));
	(void)def;
	return 400000;
}

int ofnode_parse_phandle_with_args(ofnode node, const char *prop, const char *cells,
				   int count, int index, struct ofnode_phandle_args *out)
{
	unsigned i;
	assert(!count && !index);
	if (node == MASTER && (!strcmp(prop, "clocks") || !strcmp(prop, "resets"))) {
		out->node = CAR; out->args_count = 1; out->args[0] = 103;
		return 0;
	}
	assert(node == OWNER && !strcmp(cells, "#gpio-cells"));
	for (i = 0; i < sizeof(pins) / sizeof(pins[0]); ++i) {
		if (strcmp(pins[i].name, prop)) continue;
		out->node = GPIO; out->args_count = 2;
		out->args[0] = pins[i].gpio; out->args[1] = pins[i].polarity;
		return 0;
	}
	return -ENOENT;
}


static void fixture(void)
{
	memset(&boot, 0, sizeof(boot));
	memset(&mocha_touch_hw, 0, sizeof(mocha_touch_hw));
	memset(regs, 0, sizeof(regs));
	memset(claimed, 0, sizeof(claimed));
	memset(car, 0, sizeof(car));
	memset(i2c, 0, sizeof(i2c));
	i2c[0x60 / 4] = 0x80; /* Eight vacant TX words and no queued RX data. */
	usecs = load_us = settle_after_us = 0;
	load_seen = stuck_flush = stuck_load = false;
	memset(pin_regs.gpio, 0xff, sizeof(pin_regs.gpio));
	memset(pin_regs.pads, 0x53, sizeof(pin_regs.pads));
	/* Mixed bootloader defaults exercise both DDC receiver states. */
	pin_regs.pads[0x114 / 4] &= ~(1U << 9);
	/* Reset and IRQ start in peripheral mode while both DDC lines are GPIOs. */
	pin_regs.gpio[0x208 / 4] &= ~0x10U; /* PK4 */
	pin_regs.gpio[0x404 / 4] &= ~0x80U; /* PR7 */
	inherited = pin_regs;
	busy_gpio = direction_error = 256;
	ignored_pad = 0; fail_pmic_reg = 256; fail_countdown = 0;
	reset_asserted_at = reset_released_at = 0;
	elapsed = upstream_reads = writes = resets = 0;
	settle_at = 120;
	chg_at = 570;
	transfer_rc = reset_rc = gpio_rc = 0;
	map_rc = EFI_SUCCESS;
	regs[0x3c] = 0x0c; /* SMPS10_CTRL: BOOST + 5 V, independent of driver constants */
	regs[0x55] = 0xc9; /* unrelated bits and old voltage selector */
}

int uclass_get_device_by_of_path(int id, const char *path, struct udevice **dev)
{
	assert(id == UCLASS_PMIC && !strcmp(path, "/i2c@7000d000/tps65913@58"));
	*dev = &pmic;
	return 0;
}

int ofnode_device_is_compatible(ofnode node, const char *compat)
{
	return (node == pmic.node && !strcmp(compat, "ti,tps65913")) ||
	       (node == ROOT && !strcmp(compat, "xiaomi,mocha")) ||
	       (node == MASTER && !strcmp(compat, "nvidia,tegra124-i2c")) ||
	       (node == OWNER && !strcmp(compat, "xiaomi,mocha-touch-firmware"));
}

int pmic_reg_read(struct udevice *dev, unsigned reg)
{
	assert(dev == &pmic && (reg == 0x3c || reg == 0x54 || reg == 0x55));
	upstream_reads += reg == 0x3c;
	return regs[reg];
}

int pmic_reg_write(struct udevice *dev, unsigned reg, unsigned value)
{
	assert(dev == &pmic && (reg == 0x3c || reg == 0x54 || reg == 0x55));
	assert(writes < sizeof(pmic_write_order));
	pmic_write_order[writes++] = reg;
	regs[reg] = value;
	/* A target may accept the byte but the transfer still ends with an error. */
	if (reg == fail_pmic_reg && fail_countdown && !--fail_countdown) return -EIO;
	return 0;
}

void mdelay(unsigned ms)
{
	elapsed += ms;
	if (!(regs[0x54] & 1))
		regs[0x54] &= ~0x10;
	else if ((regs[0x3c] & 0x0c) == 0x0c && elapsed >= settle_at)
		regs[0x54] |= 0x10;
}
void udelay(unsigned us) { usecs += us; }
int dm_gpio_get_value(struct gpio_desc *desc)
{
	if (desc == &boot.rst_pin.desc) return !(pin_regs.gpio[0x228 / 4] & 0x10);
	assert(desc == &boot.irq_pin.desc);
	return gpio_rc ? gpio_rc : (elapsed >= chg_at);
}

efi_status_t mocha_touch_add_mmio(void **slot, u32 len)
{
	assert((slot == &mocha_touch_hw.i2c && len == 0x70) ||
	       (slot == &mocha_touch_hw.car && len == 0x70) ||
	       (slot == &mocha_touch_hw.gpio && len == 4));
	return map_rc;
}

u32 readl(void *addr)
{
	if (load_seen && settle_after_us && usecs - load_us >= settle_after_us) {
		i2c[0x58 / 4] &= ~1U;
		i2c[0x60 / 4] = 0x80;
		settle_after_us = 0;
	}
	return *register_word(addr);
}

void writel(u32 value, void *addr)
{
	if ((uintptr_t)addr == ignored_pad) return;
	if ((uintptr_t)addr == 0x7000c75c && !stuck_flush) value &= ~3U;
	if ((uintptr_t)addr == 0x7000c78c && !stuck_load) {
		load_seen = true;
		load_us = usecs;
		value = 0;
	}
	if ((uintptr_t)addr == 0x7000c768) value = *register_word(addr) & ~value;
	*register_word(addr) = value;
}

int clk_get_by_name_nodev(ofnode node, const char *name, struct clk *clk)
{
	assert(node == MASTER && !strcmp(name, "div-clk"));
	clk->id = 103; return 0;
}
int reset_get_by_index_nodev(ofnode node, int index, struct reset_ctl *rst)
{
	assert(node == MASTER && !index); rst->id = 103; return 0;
}
unsigned long clock_get_rate(int id) { assert(id == CLOCK_ID_PERIPH); return 408000000; }
unsigned counter_frequency(void) { return 19200000; }
int reset_assert(struct reset_ctl *rst)
{
	assert(rst == &boot.reset); ++resets; car[0] |= 0x80; return reset_rc;
}
int reset_deassert(struct reset_ctl *rst) { assert(rst == &boot.reset); car[0] &= ~0x80U; return 0; }
int clk_enable(struct clk *clk) { assert(clk == &boot.clk); car[2] |= 0x80; return 0; }
int clk_disable(struct clk *clk) { assert(clk == &boot.clk); car[2] &= ~0x80U; return 0; }
void reset_free(struct reset_ctl *rst) { assert(rst == &boot.reset); }
/* Exercise the actual packet-mode idle reader with these same MMIO registers. */
unsigned mt_read(void *base, unsigned offset) { return readl((void *)((uintptr_t)base + offset)); }
void mt_write(void *base, unsigned offset, unsigned value) { writel(value, (void *)((uintptr_t)base + offset)); }
unsigned mt_ticks(void) { return usecs; }
int __wrap_mt_transfer(unsigned char addr, const unsigned char *w, unsigned nw,
		unsigned char *r, unsigned nr, int discovery)
{
	assert(discovery && r && nr == 1);
	assert((addr == MT_ADDR_MXT && !w && !nw) || (addr == MT_ADDR_RMI && w && nw == 1));
	mocha_touch_hw.wire_queued = 1;
	mocha_touch_hw.wire_irq = transfer_rc == -ENXIO ? 8U : transfer_rc ? 12U : 0xc0U;
	i2c[0x68 / 4] = transfer_rc ? mocha_touch_hw.wire_irq : 0; /* Successful transfer acknowledged. */
	return transfer_rc;
}
int gpio_request_by_name_nodev(ofnode node, const char *prop, int index,
			       struct gpio_desc *desc, unsigned flags)
{
	struct ofnode_phandle_args args;
	assert(!index && !flags);
	assert(!ofnode_parse_phandle_with_args(node, prop, "#gpio-cells", 0, index, &args));
	if (args.args[0] == busy_gpio || claimed[args.args[0]]) return -EBUSY;
	desc->gpio = args.args[0]; desc->flags = args.args[1] ? GPIOD_ACTIVE_LOW : 0;
	claimed[desc->gpio] = 1;
	return 0;
}

int dm_gpio_set_value(struct gpio_desc *desc, int value)
{
	unsigned bit = BIT(desc->gpio & 7);
	assert(claimed[desc->gpio] && desc->gpio == 84 && (desc->flags & GPIOD_ACTIVE_LOW));
	if (value) reset_asserted_at = elapsed;
	else reset_released_at = elapsed;
	clrsetbits_le32(gpio_reg(desc->gpio, 0x20), bit, value ? 0 : bit);
	return 0;
}

int dm_gpio_set_dir_flags(struct gpio_desc *desc, unsigned flags)
{
	unsigned bit = BIT(desc->gpio & 7);
	assert(claimed[desc->gpio] && (desc->flags & GPIOD_ACTIVE_LOW));
	if (direction_error == desc->gpio) return -EIO;
	if (flags & GPIOD_IS_OUT) dm_gpio_set_value(desc, !!(flags & GPIOD_IS_OUT_ACTIVE));
	clrsetbits_le32(gpio_reg(desc->gpio, 0x10), bit, flags & GPIOD_IS_OUT ? bit : 0);
	setbits_le32(gpio_reg(desc->gpio, 0), bit);
	desc->flags |= flags;
	return 0;
}

void dm_gpio_free(void *unused, struct gpio_desc *desc)
{
	assert(!unused && claimed[desc->gpio]);
	clrbits_le32(gpio_reg(desc->gpio, 0), BIT(desc->gpio & 7)); /* Tegra rfree */
	claimed[desc->gpio] = 0;
}

static void test_rails(void)
{
	fixture();
	assert(!prepare_rail());
	assert(upstream_reads == 1 && writes == 2 && elapsed == 160);
	assert(regs[0x55] == 0xf1 && regs[0x54] == 0x11);
	mocha_touch_platform_abort();
	assert(writes == 4 && regs[0x55] == 0xc9 && regs[0x54] == 0);

	fixture();
	regs[0x3c] = 0x41; /* OUT2 and voltage off. OUT1 and sleep bits belong to other consumers. */
	regs[0x3e] = 0x0c;
	assert(!prepare_rail() && writes == 3 && elapsed == 160);
	assert(regs[0x3c] == 0x4d && regs[0x55] == 0xf1 && regs[0x54] == 0x11);
	assert(!memcmp(pmic_write_order, (unsigned char[]){0x3c, 0x55, 0x54}, 3));
	mocha_touch_platform_abort();
	assert(writes == 6 && regs[0x3c] == 0x41 && regs[0x55] == 0xc9 && regs[0x54] == 0);
	assert(!memcmp(pmic_write_order + 3, (unsigned char[]){0x54, 0x55, 0x3c}, 3));

	fixture();
	regs[0x3c] = 0x03; /* externally selected bypass, OUT1 on */
	assert(prepare_rail() == -EBUSY && mocha_touch_platform_stage() == MT_BOOT_UPSTREAM);
	mocha_touch_platform_abort();
	assert(!writes && regs[0x3c] == 3);

	fixture();
	regs[0x55] = 49;
	regs[0x54] = 1;
	assert(!prepare_rail() && elapsed == 160 && !writes && upstream_reads == 1);
	mocha_touch_platform_abort();
	assert(!writes && regs[0x54] == 0x11); /* externally enabled rail stays live */

	fixture();
	regs[0x55] = 49; regs[0x54] = 0x11;
	assert(!prepare_rail() && !elapsed && !writes && !upstream_reads);
	mocha_touch_platform_abort();
	assert(regs[0x54] == 0x11 && !writes);
	fixture();
	regs[0x54] = 1;
	assert(prepare_rail() == -ERANGE && !writes && !elapsed);
	fixture();
	regs[0x55] = 49;
	regs[0x54] = 1;
	settle_at = 1000;
	assert(prepare_rail() == -ETIMEDOUT && mocha_touch_platform_stage() == MT_BOOT_LDO);
	assert(!writes && elapsed == 160);
}

static void test_power_fault_rollback(void)
{
	const unsigned char failing[] = { 0x3c, 0x55, 0x54 };
	unsigned i;

	for (i = 0; i < sizeof(failing); ++i) {
		fixture(); regs[0x3c] = 0x81; fail_pmic_reg = failing[i]; fail_countdown = 1;
		assert(mocha_touch_platform_init() == -EIO);
		assert(mocha_touch_platform_stage() == (i ? MT_BOOT_LDO : MT_BOOT_UPSTREAM));
		assert(regs[0x3c] == 0x81 && regs[0x55] == 0xc9 && !regs[0x54]);
		assert(!memcmp(&pin_regs, &inherited, sizeof(pin_regs)));
	}
}

static void test_pin_handoff(void)
{
	const unsigned pad_config[] = { 0x220, 0x220, 2, 0x29 };
	const unsigned owned_bits[] = { 0x23f, 0x23f, 0x3f, 0x3f };
	unsigned i;

	fixture(); regs[0x3c] = 0x41;
	assert(!mocha_touch_platform_init() && mocha_touch_platform_stage() == MT_BOOT_DISCOVERY);
	for (i = 0; i < sizeof(pins) / sizeof(pins[0]); ++i) {
		unsigned index = fixture_pad[i] / 4;
		assert(claimed[pins[i].gpio]);
		assert(pin_regs.pads[index] == ((inherited.pads[index] & ~owned_bits[i]) | pad_config[i]));
	}
	assert(!(pin_regs.gpio[0x504 / 4] & 0x30) && !(pin_regs.gpio[0x554 / 4] & 0x30));
	assert((pin_regs.gpio[0x404 / 4] & 0x80) && !(pin_regs.gpio[0x414 / 4] & 0x80));
	assert(!(pin_regs.gpio[0x454 / 4] & 0x80) && !(pin_regs.gpio[0x258 / 4] & 0x10));
	assert((pin_regs.gpio[0x208 / 4] & pin_regs.gpio[0x218 / 4] & pin_regs.gpio[0x228 / 4] & 0x10));
	assert(!reset_asserted_at && reset_released_at == 180 && elapsed == 570);
	assert((car[2] & 0x80) && !(car[0] & 0x80) && car[0x6c / 4] == 4);
	/* A neighboring GPIO can change after handoff. Roll back only PV4/PV5. */
	pin_regs.gpio[0x504 / 4] ^= 1; inherited.gpio[0x504 / 4] ^= 1;
	mocha_touch_platform_abort();
	assert(!memcmp(&pin_regs, &inherited, sizeof(pin_regs)));
	for (i = 0; i < sizeof(pins) / sizeof(pins[0]); ++i) assert(!claimed[pins[i].gpio]);
	assert(!car[2] && !car[0] && !car[0x6c / 4] && regs[0x3c] == 0x41);

	fixture(); busy_gpio = 173;
	assert(mocha_touch_platform_init() == -EBUSY && mocha_touch_platform_stage() == MT_BOOT_PIN_OWNER);
	assert(!claimed[172] && !writes && !memcmp(&pin_regs, &inherited, sizeof(pin_regs)));
	fixture();
	pin_regs.pads[0x118 / 4] |= 0x80; inherited = pin_regs;
	assert(mocha_touch_platform_init() == -EBUSY && mocha_touch_platform_stage() == MT_BOOT_PIN_OWNER);
	assert(!claimed[172] && !writes && !memcmp(&pin_regs, &inherited, sizeof(pin_regs)));
	/* A locked DDC pad with only the receiver bit wrong must fail early. */
	fixture();
	pin_regs.pads[0x118 / 4] = 0xa0; inherited = pin_regs;
	assert(mocha_touch_platform_init() == -EBUSY && mocha_touch_platform_stage() == MT_BOOT_PIN_OWNER);
	assert(!writes && !memcmp(&pin_regs, &inherited, sizeof(pin_regs)));
	/* The matching locked pad also leaves unrelated pad fields untouched. */
	fixture();
	pin_regs.pads[0x118 / 4] = 0x2a0; inherited = pin_regs;
	assert(!mocha_touch_platform_init() && pin_regs.pads[0x118 / 4] == 0x2a0);
	mocha_touch_platform_abort();
	assert(!memcmp(&pin_regs, &inherited, sizeof(pin_regs)));
	fixture(); ignored_pad = 0x700032d8;
	assert(mocha_touch_platform_init() == -EIO && mocha_touch_platform_stage() == MT_BOOT_IRQ_PIN);
	assert(!claimed[143] && !writes && !memcmp(&pin_regs, &inherited, sizeof(pin_regs)));
	fixture(); direction_error = 84;
	assert(mocha_touch_platform_init() == -EIO && mocha_touch_platform_stage() == MT_BOOT_RESET_PIN);
	assert(!claimed[84] && !writes && !memcmp(&pin_regs, &inherited, sizeof(pin_regs)));
}

static void test_startup_and_map(void)
{
	fixture();
	assert(!wait_startup() && elapsed == 570);
	elapsed = 0;
	chg_at = 1200;
	assert(!wait_startup() && elapsed == 1000); /* quiet line still permits identification */
	elapsed = 0;
	chg_at = 0;
	assert(!wait_startup() && elapsed == 200);
	elapsed = 0;
	gpio_rc = -EIO;
	assert(wait_startup() == -EIO && elapsed == 200);
	map_rc = EFI_INVALID_PARAMETER;
	assert(register_span(MT_BOOT_MAP_I2C, &mocha_touch_hw.i2c, 0x70) == -EINVAL);
	assert(mocha_touch_platform_stage() == MT_BOOT_MAP_I2C);
	map_rc = EFI_OUT_OF_RESOURCES;
	assert(register_span(MT_BOOT_MAP_I2C, &mocha_touch_hw.i2c, 0x70) == -ENOMEM);
}

static void test_packet_startup(void)
{
	static const struct {
		unsigned packet, fifo;
		enum mt_boot_stage stage;
	} stuck[] = {
		{ 1, 0x70, MT_BOOT_TX_FIFO }, { 1, 0x71, MT_BOOT_BOTH_FIFOS },
		{ 0, 0x70, MT_BOOT_TX_FIFO }, { 0, 0x81, MT_BOOT_RX_FIFO },
		{ 0, 0x71, MT_BOOT_BOTH_FIFOS },
	};
	unsigned i;
	struct mt_i2c_trace trace;

	fixture();
	i2c[0x1c / 4] = 0x100; /* Normal STATUS has no meaning in packet mode. */
	i2c[0x58 / 4] = 0x01030001; /* CONTROLLER_BUSY reset value is X. */
	i2c[0x60 / 4] |= 0x00440000;
	assert(!mocha_touch_platform_init() && boot.stage == MT_BOOT_DISCOVERY);
	assert(load_seen && usecs == load_us && !mt_idle());
	for (i = 0; i < sizeof(stuck) / sizeof(stuck[0]); ++i) {
		fixture();
		i2c[0x58 / 4] = stuck[i].packet;
		i2c[0x60 / 4] = stuck[i].fifo;
		assert(mocha_touch_platform_init() == -EBUSY && boot.stage == stuck[i].stage);
		assert(usecs - load_us == 10000 && mocha_touch_hw.offline && !boot.prepared);
		mocha_touch_platform_i2c_trace(&trace);
		assert(trace.flags == (MT_TRACE_BEFORE | MT_TRACE_HARD_ERROR));
		assert(!trace.address && (int)trace.result == -EBUSY);
		assert(trace.before_packet == stuck[i].packet && trace.before_fifo == stuck[i].fifo);
		assert(trace.before_lines == 0xffffffffU && !trace.after_packet);
		assert(!memcmp(&pin_regs, &inherited, sizeof(pin_regs)) && !car[2]);
	}
	fixture(); i2c[0x58 / 4] = 1; i2c[0x60 / 4] = 0x72; settle_after_us = 10000;
	assert(!mocha_touch_platform_init() && usecs - load_us == 10000);
	fixture(); i2c[0x60 / 4] = 0x70; settle_after_us = 10001;
	assert(mocha_touch_platform_init() == -EBUSY && boot.stage == MT_BOOT_TX_FIFO);
	fixture(); stuck_flush = true;
	assert(mocha_touch_platform_init() == -ETIMEDOUT && boot.stage == MT_BOOT_FIFO_FLUSH);
	fixture(); stuck_load = true;
	assert(mocha_touch_platform_init() == -ETIMEDOUT && boot.stage == MT_BOOT_CONFIG_LOAD);
	fixture(); ignored_pad = 0x7000c700;
	assert(mocha_touch_platform_init() == -EIO && boot.stage == MT_BOOT_PACKET_CONFIG);

	/* A previous owner keeps its clock and registers in its selected mode. */
	fixture(); car[2] = 0x80; i2c[0x1c / 4] = 0x100;
	assert(mocha_touch_platform_init() == -EBUSY && boot.stage == MT_BOOT_CLOCK);
	assert(!resets && car[2] == 0x80);
	fixture(); car[2] = 0x80; i2c[0] = 0x400; i2c[0x58 / 4] = 1;
	assert(mocha_touch_platform_init() == -EBUSY && boot.stage == MT_BOOT_CLOCK);
	assert(!resets && car[2] == 0x80);
	fixture(); car[2] = 0x80; i2c[0] = 0x400; i2c[0x1c / 4] = 0x100;
	assert(!mocha_touch_platform_init() && boot.stage == MT_BOOT_DISCOVERY);
	fixture(); car[2] = 0x80; i2c[0x64 / 4] = 8;
	assert(mocha_touch_platform_init() == -EBUSY && !resets && i2c[0x64 / 4] == 8);
}

static void test_discovery(void)
{
	unsigned char value;
	fixture();
	assert(!mocha_touch_platform_init());
	resets = 0;
	transfer_rc = -ENXIO;
	assert(mocha_touch_boot_xfer(NULL, MT_ADDR_MXT, NULL, 0, &value, 1) == -ENXIO);
	assert(resets == 1 && mocha_touch_platform_stage() == MT_BOOT_DISCOVERY);
	assert(!mocha_touch_platform_fault() && !mocha_touch_hw.offline);
	reset_rc = -ETIMEDOUT;
	assert(mocha_touch_boot_xfer(NULL, MT_ADDR_MXT, NULL, 0, &value, 1) == -ETIMEDOUT);
	assert(mocha_touch_platform_seal(MT_ADDR_MXT) == -EINVAL);
	mocha_touch_platform_abort();
	assert(mocha_touch_platform_stage() == MT_BOOT_XFER_FAULT);
	assert(mocha_touch_platform_fault() == -ETIMEDOUT && mocha_touch_hw.offline);
	fixture();
	assert(!mocha_touch_platform_init());
	transfer_rc = -ENXIO;
	i2c[0x60 / 4] = 0x81;
	assert(mocha_touch_boot_xfer(NULL, MT_ADDR_MXT, NULL, 0, &value, 1) == -EBUSY);
	assert(mocha_touch_platform_stage() == MT_BOOT_RX_FIFO && mocha_touch_platform_fault() == -EBUSY);
	fixture();
	assert(!mocha_touch_platform_init());
	i2c[0x60 / 4] = 0x81;
	assert(mocha_touch_platform_seal(MT_ADDR_MXT) == -EBUSY);
	assert(mocha_touch_platform_stage() == MT_BOOT_SEAL && mocha_touch_platform_fault() == -EBUSY);
	assert(mocha_touch_platform_seal(MT_ADDR_MXT) == -EINVAL && !mocha_touch_hw.sealed_addr);
	fixture();
	assert(!mocha_touch_platform_init());
	i2c[0x58 / 4] = 1; /* Our completed requests and idle FIFO permit sealing. */
	assert(!mocha_touch_platform_seal(MT_ADDR_MXT));
	assert(mocha_touch_platform_stage() == MT_BOOT_SEALED && mocha_touch_hw.sealed_addr == MT_ADDR_MXT);
}

static void test_trace_selection(void)
{
	struct mt_i2c_trace trace;
	unsigned char reg = 0, value = 0;
	const unsigned paired = MT_TRACE_BEFORE | MT_TRACE_AFTER | MT_TRACE_QUEUED;

	fixture();
	assert(!mocha_touch_platform_init());
	i2c[0x58 / 4] = 0x12340001;
	pin_regs.gpio[0x534 / 4] = 0x10; /* independent raw PV4/PV5 word */
	transfer_rc = -ENXIO;
	assert(mocha_touch_boot_xfer(NULL, MT_ADDR_RMI, &reg, 1, &value, 1) == -ENXIO);
	mocha_touch_platform_i2c_trace(&trace);
	assert(trace.flags == (paired | MT_TRACE_SAW_NAK) && trace.address == 0x20);
	assert((int)trace.result == -ENXIO && trace.after_irq == 8 && !trace.before_irq);
	assert(trace.before_packet == 0x12340001 && trace.after_lines == 0x10);
	assert(usecs >= 10 && !(i2c[0x68 / 4] & 0xfc)); /* NAK clear after saved witness. */

	transfer_rc = 0;
	i2c[0x58 / 4] = 0x56780001;
	pin_regs.gpio[0x534 / 4] = 0x30;
	assert(!mocha_touch_boot_xfer(NULL, MT_ADDR_MXT, NULL, 0, &value, 1));
	mocha_touch_platform_i2c_trace(&trace);
	assert(trace.flags == (paired | MT_TRACE_SAW_NAK | MT_TRACE_SAW_SUCCESS));
	assert(trace.address == 0x4a && !trace.result && trace.after_irq == 0xc0);
	assert(trace.before_packet == 0x56780001 && trace.before_lines == 0x30);
	assert(!i2c[0x68 / 4] && trace.after_fifo == 0x80);

	transfer_rc = -ENXIO;
	assert(mocha_touch_boot_xfer(NULL, MT_ADDR_RMI, &reg, 1, &value, 1) == -ENXIO);
	mocha_touch_platform_i2c_trace(&trace);
	assert(trace.address == 0x4a && !trace.result && trace.after_irq == 0xc0);
	transfer_rc = -EIO;
	assert(mocha_touch_boot_xfer(NULL, MT_ADDR_RMI, &reg, 1, &value, 1) == -EIO);
	mocha_touch_platform_abort();
	mocha_touch_platform_i2c_trace(&trace);
	assert(trace.flags == (paired | MT_TRACE_HARD_ERROR | MT_TRACE_SAW_NAK | MT_TRACE_SAW_SUCCESS));
	assert(trace.address == 0x20 && (int)trace.result == -EIO && trace.after_irq == 12);
}

int main(void)
{
	test_trace_selection();
	test_pin_handoff();
	test_rails();
	test_power_fault_rollback();
	test_startup_and_map();
	test_packet_startup();
	test_discovery();
	puts("PASS board boot, four-pin ownership and rollback, TPS65913 parent/child supplies, active-low reset/CHG, NAK recovery, sealed endpoint");
	return 0;
}

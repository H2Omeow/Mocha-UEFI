// SPDX-License-Identifier: GPL-2.0+
/* QEMU virt ARM32 EFI GetVariable / permission and MMIO-VA smoke. */
#include <efi_api.h>
#define UART_DR (*(volatile u32 *)0x09000000)
#define UART_FR (*(volatile u32 *)0x09000018)
#define UART_TXFF (1U << 5)
#define TTBR_MASK 0xffffc000U
#define SECTION_MASK 0xfff00000U
#define SECTION_SIZE 0x00100000U
#define SECTION_ENTRIES 4096U
static struct efi_mem_desc memory_map[256];
static u32 *test_table;
static void uart_char(char c)
{
	while (UART_FR & UART_TXFF)
		;
	UART_DR = c;
}

static void uart_text(const char *text)
{
	while (*text) {
		if (*text == '\n')
			uart_char('\r');
		uart_char(*text++);
	}
}

static void uart_hex(u32 value)
{
	for (int shift = 28; shift >= 0; shift -= 4)
		uart_char("0123456789abcdef"[(value >> shift) & 15]);
}

static void field(const char *label, u32 value)
{
	uart_text(label);
	uart_hex(value);
}

static void stop(void)
{
	for (;;)
		asm volatile("wfi");
}

static void check(bool condition, const char *operation, u32 actual)
{
	if (condition)
		return;
	uart_text("RT-APP FAIL ");
	uart_text(operation);
	field(" actual=", actual);
	uart_text("\n");
	stop();
}

/* Seed every callee-saved register and read them directly at the EFI return. */
extern efi_status_t probe_call(void *fn, u32 *saved, u32 a0, u32 a1,
			       u32 a2, void *a3);
asm(".pushsection .text.probe_call,\"ax\",%progbits\n"
    ".global probe_call\n"
    ".type probe_call,%function\n"
    "probe_call:\n"
    "push {r1,r4-r11,lr}\n"
    "mov ip,r0\n"
    "mov r0,r2\n"
    "mov r1,r3\n"
    "ldr r2,[sp,#40]\n"
    "ldr r3,[sp,#44]\n"
    "mov r4,#0x44\n"
    "mov r5,#0x55\n"
    "mov r6,#0x66\n"
    "mov r7,#0x77\n"
    "mov r8,#0x88\n"
    "mov r9,#0x99\n"
    "mov r10,#0xaa\n"
    "mov r11,#0xbb\n"
    "blx ip\n"
    "ldr ip,[sp]\n"
    "stmia ip,{r4-r11}\n"
    "pop {r1,r4-r11,pc}\n"
    ".size probe_call,.-probe_call\n"
    ".popsection\n");

struct arm_state {
	u32 cpsr, sctlr, ttbr0, ttbr1, ttbcr, dacr, par;
};

static struct arm_state arm_state(void)
{
	struct arm_state state;

	asm volatile("mrs %0, cpsr" : "=r" (state.cpsr));
	state.cpsr &= 0x010003ffU;
	asm volatile("mrc p15,0,%0,c1,c0,0" : "=r" (state.sctlr));
	asm volatile("mrc p15,0,%0,c2,c0,0" : "=r" (state.ttbr0));
	asm volatile("mrc p15,0,%0,c2,c0,1" : "=r" (state.ttbr1));
	asm volatile("mrc p15,0,%0,c2,c0,2" : "=r" (state.ttbcr));
	asm volatile("mrc p15,0,%0,c3,c0,0" : "=r" (state.dacr));
	asm volatile("mrc p15,0,%0,c7,c4,0" : "=r" (state.par));
	return state;
}

static u32 translate_write(uintptr_t address)
{
	u32 par;

	asm volatile("mcr p15,0,%1,c7,c8,1\n\tisb\n\tmrc p15,0,%0,c7,c4,0"
		     : "=r" (par) : "r" (address) : "memory");
	return par;
}

static void switch_table(u32 ttbr0)
{
	u32 zero = 0;

	asm volatile("dsb sy\n\tmcr p15,0,%0,c2,c0,0\n\tisb\n\t"
		     "mcr p15,0,%1,c8,c7,0\n\tdsb sy\n\tisb"
		     : : "r" (ttbr0), "r" (zero) : "memory");
}

static void clean(uintptr_t start, uintptr_t end)
{
	for (; start < end; start += 32)
		asm volatile("mcr p15,0,%0,c7,c10,1" : : "r" (start) : "memory");
	asm volatile("dsb sy" : : : "memory");
}

static efi_status_t checked_call(const char *name, void *function,
				 u32 a0, u32 a1, u32 a2, void *a3)
{
	struct arm_state before, after;
	u32 saved[8];
	efi_status_t status;

	translate_write(0x09000000U);
	before = arm_state();
	status = probe_call(function, saved, a0, a1, a2, a3);
	after = arm_state();
	uart_text("RT-APP call ");
	uart_text(name);
	field(" status=", status);
	field(" CPSR=", after.cpsr);
	field(" SCTLR=", after.sctlr);
	field(" TTBR0=", after.ttbr0);
	field(" TTBR1=", after.ttbr1);
	field(" TTBCR=", after.ttbcr);
	field(" DACR=", after.dacr);
	field(" PAR=", after.par);
	field(" r9=", saved[5]);
	uart_text("\n");
	for (u32 i = 0; i < 8; ++i)
		check(saved[i] == 0x44U + i * 0x11U, "callee-saved GPR", i + 4);
	check(after.cpsr == before.cpsr, "CPSR control", before.cpsr);
	check(after.sctlr == before.sctlr, "SCTLR", before.sctlr);
	check(after.ttbr0 == before.ttbr0, "TTBR0", before.ttbr0);
	check(after.ttbr1 == before.ttbr1, "TTBR1", before.ttbr1);
	check(after.ttbcr == before.ttbcr, "TTBCR", before.ttbcr);
	check(after.dacr == before.dacr, "DACR", before.dacr);
	check(after.par == before.par, "PAR", before.par);
	return status;
}

#define ALIAS_OFFSET 0x20000000U
#define PAGE_MASK 0xfffff000U
#define L2_MASK 0xfffffc00U
#define L2_ENTRIES 256U
#define L2_TABLES 32U
#define L1_PAGES (SECTION_ENTRIES * sizeof(u32) / EFI_PAGE_SIZE)
#define TABLE_PAGES (2 * L1_PAGES - 1 + L2_TABLES * L2_ENTRIES * sizeof(u32) / EFI_PAGE_SIZE)
#define STACK_PAGES 4U
#define WORK_PAGES (TABLE_PAGES + STACK_PAGES)
#define UART_PAGE 0x09000000U
#define RUNTIME_SLOT_COUNT 14U

static struct efi_mem_desc virtual_map[256];
static efi_uintn_t map_size, map_stride, virtual_size;
static u32 map_version, original_ttbr, alias_ttbr;
static const u32 *original_l1;
static u32 *next_l2, *end_l2;
static uintptr_t old_stack, boot_table, boot_exit;
static const efi_guid_t image_guid = EFI_LOADED_IMAGE_PROTOCOL_GUID;
static const efi_guid_t variable_guid =
	EFI_GUID(0x16cc7141, 0xed28, 0x4b80, 0xb3, 0x4c, 0x07, 0x72, 0xc8, 0x54, 0x4a, 0x90);
static u16 variable_name[] = u"WinprobeRuntimeAlias";
static const u32 variable_value = 0x56414c49U;
static const u32 variable_attrs = EFI_VARIABLE_BOOTSERVICE_ACCESS | EFI_VARIABLE_RUNTIME_ACCESS;

static const efi_guid_t touch_guid = EFI_GUID(0x885735a1, 0xb302, 0x48d0,
			0x89, 0x20, 0x4d, 0x4f, 0x43, 0x48, 0x54, 0x50);
static u16 touch_name[] = u"MochaTouchState";
static u16 diag_name[] = u"MochaTouchDiag";
static u16 snapshot_name[] = u"MochaTouchSnapshot";
static u16 i2c_name[] = u"MochaTouchI2cBoot";
static unsigned int reads;
static u32 sequence;
static bool down;

static u32 get32(const u8 *p)
{
	return p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) | ((u32)p[3] << 24);
}

static void check_diag(struct efi_runtime_services *rt, u8 expected_status)
{
	u8 guard[18];
	u8 *p = guard + 1;
	efi_uintn_t size = 0;
	u32 attrs = 0;
	efi_status_t rc;

	for (unsigned int i = 0; i < sizeof(guard); i++) guard[i] = 0xa5;
	rc = rt->get_variable(diag_name, &touch_guid, NULL, NULL, p);
	check(rc == EFI_INVALID_PARAMETER, "diag missing size", rc);
	rc = rt->get_variable(diag_name, &touch_guid, &attrs, &size, NULL);
	check(rc == EFI_BUFFER_TOO_SMALL && size == 16 && attrs == variable_attrs,
	      "diag size query", rc);
	size = 15;
	rc = rt->get_variable(diag_name, &touch_guid, NULL, &size, p);
	check(rc == EFI_BUFFER_TOO_SMALL && size == 16, "diag short buffer", rc);
	for (unsigned int i = 0; i < sizeof(guard); i++)
		check(guard[i] == 0xa5, "diag short buffer guard", i);
	rc = rt->get_variable(diag_name, &touch_guid, NULL, &size, NULL);
	check(rc == EFI_INVALID_PARAMETER, "diag null full buffer", rc);
	rc = rt->set_variable(diag_name, &touch_guid, 0, 0, NULL);
	check(rc == EFI_WRITE_PROTECTED, "diag delete denied", rc);
	rc = rt->set_variable(diag_name, &touch_guid, variable_attrs, 1, p);
	check(rc == EFI_WRITE_PROTECTED, "diag write denied", rc);
	size = 17;
	attrs = 0;
	rc = rt->get_variable(diag_name, &touch_guid, &attrs, &size, p);
	check(rc == EFI_SUCCESS && size == 16 && attrs == variable_attrs,
	      "diag record size/attributes", rc);
	check(get32(p) == 0x4744544d && p[4] == 1 && p[5] == 16, "MTDG/v1/16", get32(p));
	check(p[6] == expected_status && p[7] == 0 && !get32(p + 8) && !get32(p + 12),
	      "diag fixture status/stage/errno/reserved", get32(p + 4));
	check(guard[0] == 0xa5 && guard[17] == 0xa5, "diag full buffer guards", guard[17]);
}

static void check_i2c_boot(struct efi_runtime_services *rt)
{
	u8 guard[58], *p = guard + 1;
	efi_uintn_t size = 0;
	u32 attrs = 0;
	efi_status_t rc;

	for (unsigned int i = 0; i < sizeof(guard); ++i) guard[i] = 0xa5;
	rc = rt->get_variable(i2c_name, &touch_guid, &attrs, &size, NULL);
	check(rc == EFI_BUFFER_TOO_SMALL && size == 56 && attrs == variable_attrs, "MTIB size query", rc);
	rc = rt->set_variable(i2c_name, &touch_guid, variable_attrs, 1, p);
	check(rc == EFI_WRITE_PROTECTED, "MTIB write denied", rc);
	rc = rt->set_variable(i2c_name, &touch_guid, 0, 0, NULL);
	check(rc == EFI_WRITE_PROTECTED, "MTIB delete denied", rc);
	size = 57;
	attrs = 0;
	rc = rt->get_variable(i2c_name, &touch_guid, &attrs, &size, p);
	check(rc == EFI_SUCCESS && size == 56 && attrs == variable_attrs, "MTIB read", rc);
	check(get32(p) == 0x4249544d && p[4] == 1 && p[5] == 56 && p[6] == 3 && !p[7],
	      "MTIB frozen boot result", get32(p + 4));
	for (unsigned i = 8; i < size; ++i) check(!p[i], "MTIB fixture has no Tegra samples", i);
	check(guard[0] == 0xa5 && guard[57] == 0xa5, "MTIB guards", guard[57]);
}

static void check_snapshot(struct efi_runtime_services *rt, u8 status, u8 handoff)
{
	u8 guard[66], *p = guard + 1;
	efi_uintn_t size = 0;
	u32 attrs = 0;
	u8 phase = (reads - 1) & 31;
	u8 flags = handoff | ((reads && status == 3) ? 4 : 0);
	efi_status_t rc;

	for (unsigned int i = 0; i < sizeof(guard); i++) guard[i] = 0xa5;
	rc = rt->get_variable(snapshot_name, &touch_guid, &attrs, &size, NULL);
	check(rc == EFI_BUFFER_TOO_SMALL && size == 64 && attrs == variable_attrs,
	      "snapshot size query", rc);
	rc = rt->set_variable(snapshot_name, &touch_guid, variable_attrs, 1, p);
	check(rc == EFI_WRITE_PROTECTED, "snapshot write denied", rc);
	rc = rt->set_variable(snapshot_name, &touch_guid, 0, 0, NULL);
	check(rc == EFI_WRITE_PROTECTED, "snapshot delete denied", rc);
	size = 65;
	attrs = 0;
	rc = rt->get_variable(snapshot_name, &touch_guid, &attrs, &size, p);
	check(rc == EFI_SUCCESS && size == 64 && attrs == variable_attrs, "snapshot read", rc);
	check(get32(p) == 0x4e53544d && p[4] == 1 && p[5] == 64 && p[6] == status &&
	      !p[7] && !get32(p + 8), "MTSN/v1/64 status/boot", get32(p + 4));
	check(p[12] == flags && p[13] == 8 && p[14] == ((handoff == 3 && status == 3) ? 8 : 0),
	      "snapshot EBS/SVAM/trust/window masks", get32(p + 12));
	check(p[15] == 127 && !get32(p + 16), "snapshot sealed fixture", p[15]);
	check(get32(p + 20) == reads && get32(p + 24) == sequence && !get32(p + 28),
	      "snapshot poll counters", get32(p + 20));
	check(get32(p + 32) == (reads && (phase == 0 || phase == 8 || phase == 12)),
	      "snapshot last raw poll", get32(p + 32));
	for (u32 off = 36; off < 64; off += 4) check(!get32(p + off), "snapshot fixture evidence", off);
	check(guard[0] == 0xa5 && guard[65] == 0xa5, "snapshot full buffer guards", guard[65]);
	check_i2c_boot(rt);
}

static void check_touch(struct efi_runtime_services *rt, unsigned int n)
{
	u8 guard[27];
	u8 *p = guard + 1; /* exercise unaligned wire output */
	u32 attrs = 0;
	efi_uintn_t size = 23;
	efi_status_t rc;

	for (unsigned int i = 0; i < sizeof(guard); i++) guard[i] = 0xa5;
	rc = rt->get_variable(touch_name, &touch_guid, &attrs, &size, p);
	check(rc == EFI_BUFFER_TOO_SMALL && size == 24 && attrs == variable_attrs,
	      "short GetVariable", rc);
	for (unsigned int i = 0; i < sizeof(guard); i++)
		check(guard[i] == 0xa5, "short write guard", i);
	rc = rt->get_variable(touch_name, &touch_guid, NULL, &size, NULL);
	check(rc == EFI_INVALID_PARAMETER, "null full buffer", rc);
	rc = rt->set_variable(touch_name, &touch_guid, 0, 0, NULL);
	check(rc == EFI_WRITE_PROTECTED, "delete denied", rc);
	rc = rt->set_variable(touch_name, &touch_guid, variable_attrs, 1, p);
	check(rc == EFI_WRITE_PROTECTED, "write denied", rc);
	for (unsigned int i = 0; i < n; ++i) {
		u8 phase = reads++ & 31;

		check_diag(rt, 3); /* Full diagnostic reads must leave the contact cycle stationary. */
		if (phase == 0 || phase == 8 || phase == 12) {
			sequence++;
			down = phase == 8;
		}
		size = 25;
		rc = rt->get_variable(touch_name, &touch_guid, &attrs, &size, p);
		check(rc == EFI_SUCCESS, "full GetVariable", rc);
		check(size == 24 && attrs == variable_attrs, "record size/attributes", size);
		check(get32(p) == 0x4843544d && p[4] == 1 && p[5] == 24 && p[6] == 127,
		      "MTCH/v1/24/QEMU", get32(p));
		check(p[7] == (down ? 3 : 1) && get32(p + 8) == sequence,
		      "ready/tip/fresh sequence", get32(p + 8));
		check(get32(p + 12) == (288U << 16 | 416) &&
		      get32(p + 16) == (2047U << 16 | 1535) && !get32(p + 20),
		      "coordinates and reserved", get32(p + 12));
		check(guard[0] == 0xa5 && guard[25] == 0xa5 && guard[26] == 0xa5,
		      "full buffer guards", guard[25]);
	}
}

static void check_properties(const struct efi_system_table *system)
{
	const efi_guid_t id = EFI_RT_PROPERTIES_TABLE_GUID;
	for (efi_uintn_t i = 0; i < system->nr_tables; i++) {
		const u8 *a = (const void *)&system->tables[i].guid;
		const u8 *b = (const void *)&id;
		unsigned int j;
		for (j = 0; j < sizeof(id) && a[j] == b[j]; ++j) { }
		if (j == sizeof(id)) {
			const struct efi_rt_properties_table *p = system->tables[i].table;
			check(p && p->version == EFI_RT_PROPERTIES_TABLE_VERSION &&
			      p->length == sizeof(*p) && (p->runtime_services_supported &
			      EFI_RT_SUPPORTED_GET_VARIABLE), "GetVariable advertised", i);
			return;
		}
	}
	check(false, "missing EFI runtime properties", 0);
}

static struct efi_mem_desc *descriptor(struct efi_mem_desc *map, u32 offset)
{
	return (void *)((u8 *)map + offset);
}

static u32 *second_level(uintptr_t va)
{
	return (u32 *)(test_table[va >> 20] & L2_MASK);
}

static void map_page(uintptr_t va, uintptr_t pa)
{
	u32 source = original_l1[pa >> 20];
	u32 *l1_entry = &test_table[va >> 20];
	u32 coarse_flags = (source & 0x1e0U) | ((source >> 16) & 8U) | 1U;
	/* Move AP, TEX, APX, S and nG and preserve the section's B, C and XN. */
	u32 small_flags = ((source & 0x3fc00U) >> 6) | (source & 0xcU) |
			  ((source >> 4) & 1U) | 2U;
	u32 *entry;

	check((source & 0xfff40003U) == ((pa & SECTION_MASK) | 2U),
	      "source identity section", source);
	if (!*l1_entry) {
		check(next_l2 < end_l2, "coarse table capacity", va);
		*l1_entry = (uintptr_t)next_l2 | coarse_flags;
		for (u32 i = 0; i < L2_ENTRIES; ++i)
			next_l2[i] = 0;
		next_l2 += L2_ENTRIES;
	}
	check((*l1_entry & ~L2_MASK) == coarse_flags, "coarse table attributes", va);
	entry = &second_level(va)[(va >> EFI_PAGE_SHIFT) & (L2_ENTRIES - 1)];
	check(!*entry, "page overlap", va);
	*entry = pa | small_flags;
}

static void map_range(uintptr_t va, uintptr_t pa, u32 bytes)
{
	for (u32 off = 0; off < bytes; off += EFI_PAGE_SIZE)
		map_page(va + off, pa + off);
}

static void prepare_tables(uintptr_t image, u32 image_bytes, uintptr_t work)
{
	u32 code = 0, data = 0, mmio = 0;

	test_table = (u32 *)((work + ~TTBR_MASK) & TTBR_MASK);
	next_l2 = test_table + SECTION_ENTRIES;
	end_l2 = next_l2 + L2_TABLES * L2_ENTRIES;
	alias_ttbr = (uintptr_t)test_table | (original_ttbr & ~TTBR_MASK);
	check((uintptr_t)end_l2 <= work + TABLE_PAGES * EFI_PAGE_SIZE,
	      "table storage", (uintptr_t)end_l2);
	for (u32 i = 0; i < SECTION_ENTRIES; ++i)
		test_table[i] = 0;

	map_range(image, image, image_bytes);
	map_range(work, work, WORK_PAGES * EFI_PAGE_SIZE);
	map_page(UART_PAGE, UART_PAGE);
	for (u32 off = 0; off < map_size; off += map_stride) {
		const struct efi_mem_desc *desc = descriptor(memory_map, off);
		struct efi_mem_desc *alias = descriptor(virtual_map, virtual_size);
		uintptr_t pa;
		u32 bytes;

		if (!(desc->attribute & EFI_MEMORY_RUNTIME))
			continue;
		check(desc->type == EFI_RUNTIME_SERVICES_CODE ||
		      desc->type == EFI_RUNTIME_SERVICES_DATA || desc->type == EFI_MMAP_IO,
		      "runtime descriptor type", desc->type);
		check(!(desc->physical_start & (EFI_PAGE_SIZE - 1)) && desc->num_pages &&
		      desc->physical_start < 0x100000000ULL - ALIAS_OFFSET &&
		      desc->num_pages <= (0x100000000ULL - ALIAS_OFFSET - desc->physical_start) >> EFI_PAGE_SHIFT,
		      "runtime descriptor range", desc->physical_start);
		pa = desc->physical_start;
		bytes = desc->num_pages << EFI_PAGE_SHIFT;
		for (u32 i = 0; i < map_stride; ++i)
			((u8 *)alias)[i] = ((const u8 *)desc)[i];
		alias->virtual_start = pa + ALIAS_OFFSET;
		virtual_size += map_stride;
		map_range(pa, pa, bytes);
		map_range(alias->virtual_start, pa, bytes);
		if (desc->type == EFI_MMAP_IO) {
			check(pa == 0x09010000 && bytes == EFI_PAGE_SIZE,
			      "PL031 single MMIO page", pa);
			mmio++;
		}
		code += desc->type == EFI_RUNTIME_SERVICES_CODE;
		data += desc->type == EFI_RUNTIME_SERVICES_DATA;
		field("RT-APP descriptor type=", desc->type);
		field(" phys=", pa);
		field(" virt=", alias->virtual_start);
		field(" pages=", desc->num_pages);
		uart_text("\n");
	}
	check(mmio == 1, "PL031 MMIO advertised", mmio);
	check(code == 1 && data, "runtime code and data descriptors", (code << 16) | data);
	clean((uintptr_t)test_table, (uintptr_t)next_l2);
}

static void expect_translation(uintptr_t va, uintptr_t pa, bool mapped)
{
	u32 par = translate_write(va);

	if (mapped ? ((par & 1U) || (par & PAGE_MASK) != pa) : !(par & 1U)) {
		field("RT-APP translation va=", va);
		field(" pa=", pa);
		uart_text("\n");
		check(false, mapped ? "expected page translation" : "expected translation fault", par);
	}
}

static void verify_boot_unmapped(void)
{
	u32 code_pages = 0, data_pages = 0;

	for (u32 off = 0; off < map_size; off += map_stride) {
		const struct efi_mem_desc *desc = descriptor(memory_map, off);

		if (desc->type != EFI_BOOT_SERVICES_CODE && desc->type != EFI_BOOT_SERVICES_DATA)
			continue;
		for (u32 page = 0; page < desc->num_pages; ++page)
			expect_translation(desc->physical_start + (page << EFI_PAGE_SHIFT), 0, false);
		if (desc->type == EFI_BOOT_SERVICES_CODE)
			code_pages += desc->num_pages;
		else
			data_pages += desc->num_pages;
	}
	expect_translation(boot_exit, 0, false);
	expect_translation(boot_table, 0, false);
	expect_translation(old_stack, 0, false);
	expect_translation(original_ttbr & TTBR_MASK, 0, false);
	field("RT-APP boot paging unmapped code-pages=", code_pages);
	field(" data-pages=", data_pages);
	uart_text(" boot entry/table, old stack/TTBR fault\n");
}

static void verify_runtime_mapping(bool identity)
{
	u32 pages = 0;

	for (u32 off = 0; off < virtual_size; off += map_stride) {
		const struct efi_mem_desc *desc = descriptor(virtual_map, off);

		for (u32 page = 0; page < desc->num_pages; ++page) {
			uintptr_t pa = desc->physical_start + (page << EFI_PAGE_SHIFT);
			uintptr_t va = desc->virtual_start + (page << EFI_PAGE_SHIFT);

			expect_translation(pa, pa, identity);
			expect_translation(va, pa, desc->virtual_start != 0);
		}
		pages += desc->num_pages;
	}
	uart_text(identity ? "RT-APP runtime physical+alias pages=" :
			     "RT-APP runtime alias-only pages=");
	uart_hex(pages);
	uart_text("\n");
}

static void drop_runtime_identity(void)
{
	for (u32 off = 0; off < virtual_size; off += map_stride) {
		const struct efi_mem_desc *desc = descriptor(virtual_map, off);

		for (u32 page = 0; page < desc->num_pages; ++page) {
			uintptr_t pa = desc->physical_start + (page << EFI_PAGE_SHIFT);

			second_level(pa)[(pa >> EFI_PAGE_SHIFT) & (L2_ENTRIES - 1)] = 0;
		}
	}
	clean((uintptr_t)test_table, (uintptr_t)next_l2);
	switch_table(alias_ttbr);
}

static uintptr_t runtime_alias(uintptr_t pa, u32 type, u32 bytes)
{
	for (u32 off = 0; off < virtual_size; off += map_stride) {
		const struct efi_mem_desc *desc = descriptor(virtual_map, off);
		u64 end = desc->physical_start + (desc->num_pages << EFI_PAGE_SHIFT);

		if ((!type || type == desc->type) && pa >= desc->physical_start &&
		    (u64)pa + bytes <= end)
			return desc->virtual_start + (pa - desc->physical_start);
	}
	check(false, "pointer outside its runtime descriptor", pa);
	return 0;
}

static void verify_crc(const struct efi_table_hdr *hdr, u64 signature, u32 size,
		       const char *label)
{
	const u32 crc_offset = offsetof(struct efi_table_hdr, crc32);
	const u8 *bytes = (const void *)hdr;
	u32 crc = ~0U;

	check(hdr->signature == signature, "EFI table signature", hdr->signature);
	check(hdr->headersize == size, "EFI table header size", hdr->headersize);
	for (u32 i = 0; i < size; ++i) {
		if (i < crc_offset || i >= crc_offset + sizeof(hdr->crc32))
			crc ^= bytes[i];
		for (u32 bit = 0; bit < 8; ++bit)
			crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320U : 0);
	}
	crc = ~crc;
	check(crc == hdr->crc32, label, hdr->crc32);
	field(label, crc);
	uart_text("\n");
}

static void boot_fields_cleared(const struct efi_system_table *table)
{
	check(!table->boottime && !table->con_in_handle && !table->con_in &&
	      !table->con_out_handle && !table->con_out && !table->stderr_handle &&
	      !table->std_err, "boot and console pointers cleared", (uintptr_t)table->boottime);
}

/* EBS still runs on firmware's stack. Everything after it uses our loader stack. */
extern void enter_alias_phase(uintptr_t sp, struct efi_system_table *systab)
	__attribute__((noreturn));
asm(".pushsection .text.enter_alias_phase,\"ax\",%progbits\n"
    ".global enter_alias_phase\n"
    ".type enter_alias_phase,%function\n"
    "enter_alias_phase:\n"
    "mov sp,r0\n"
    "mov r0,r1\n"
    "b alias_phase\n"
    ".size enter_alias_phase,.-enter_alias_phase\n"
    ".popsection\n");

static void __attribute__((used, noreturn)) alias_phase(struct efi_system_table *system)
{
	struct efi_runtime_services *runtime = system->runtime;
	struct efi_system_table *virtual_system;
	struct efi_runtime_services *virtual_runtime;
	uintptr_t vendor, config;
	efi_uintn_t table_count = system->nr_tables;
	uintptr_t physical_slots[RUNTIME_SLOT_COUNT];
	const uintptr_t *slots = (const void *)&runtime->get_time;
	efi_status_t status;
	u32 attrs = 0, value = 0;
	efi_uintn_t length = sizeof(value);

	virtual_system = (void *)runtime_alias((uintptr_t)system, 0, sizeof(*system));
	virtual_runtime = (void *)runtime_alias((uintptr_t)runtime, 0, sizeof(*runtime));
	vendor = runtime_alias((uintptr_t)system->fw_vendor, 0, sizeof(u16));
	check(table_count && table_count <= 256, "configuration table count", table_count);
	config = runtime_alias((uintptr_t)system->tables, EFI_RUNTIME_SERVICES_DATA,
			       table_count * sizeof(*system->tables));
	for (u32 i = 0; i < RUNTIME_SLOT_COUNT; ++i)
		physical_slots[i] = slots[i];
	boot_fields_cleared(system);
	verify_crc(&system->hdr, EFI_SYSTEM_TABLE_SIGNATURE, sizeof(*system), "RT-APP EBS System CRC=");
	verify_crc(&runtime->hdr, EFI_RUNTIME_SERVICES_SIGNATURE, sizeof(*runtime), "RT-APP EBS Runtime CRC=");

	switch_table(alias_ttbr);
	verify_boot_unmapped();
	verify_runtime_mapping(true);
	check_snapshot(runtime, 3, 1);
	check_touch(runtime, 1);
	status = checked_call("SVAM bad stride", runtime->set_virtual_address_map,
			      virtual_size, 0, map_version, virtual_map);
	check(status == EFI_INVALID_PARAMETER, "bad map retryable", status);
	check_diag(runtime, 3);
	check_snapshot(runtime, 3, 1);
#if defined(OMIT_TOUCH_MMIO) || defined(ZERO_TOUCH_VA)
	for (u32 off = 0; off < virtual_size; off += map_stride) {
		struct efi_mem_desc *d = descriptor(virtual_map, off);
		if (d->type != EFI_MMAP_IO)
			continue;
#ifdef ZERO_TOUCH_VA
		d->virtual_start = 0;
#else
		d->attribute &= ~EFI_MEMORY_RUNTIME;
#endif
	}
#endif
	status = checked_call("SVAM-alias", runtime->set_virtual_address_map,
			      virtual_size, map_stride, map_version, virtual_map);
	check(status == EFI_SUCCESS, "nonidentity SVAM", status);
	drop_runtime_identity();
	verify_runtime_mapping(false);

	boot_fields_cleared(virtual_system);
	check(virtual_system->runtime == virtual_runtime,
	      "SystemTable.RuntimeServices alias", (uintptr_t)virtual_system->runtime);
	check((uintptr_t)virtual_system->fw_vendor == vendor,
	      "SystemTable.FirmwareVendor alias", (uintptr_t)virtual_system->fw_vendor);
	check((uintptr_t)virtual_system->tables == config && virtual_system->nr_tables == table_count,
	      "SystemTable.ConfigurationTable alias", (uintptr_t)virtual_system->tables);
	verify_crc(&virtual_system->hdr, EFI_SYSTEM_TABLE_SIGNATURE, sizeof(*virtual_system),
		   "RT-APP SVAM System CRC=");
	verify_crc(&virtual_runtime->hdr, EFI_RUNTIME_SERVICES_SIGNATURE, sizeof(*virtual_runtime),
		   "RT-APP SVAM Runtime CRC=");
	slots = (const void *)&virtual_runtime->get_time;
	for (u32 i = 0; i < RUNTIME_SLOT_COUNT; ++i) {
		uintptr_t expected = physical_slots[i];

		/* UEFI keeps these two entries as physical-address stubs. */
		if (&slots[i] == (const void *)&virtual_runtime->set_virtual_address_map ||
		    &slots[i] == (const void *)&virtual_runtime->convert_pointer) {
			runtime_alias(slots[i], EFI_RUNTIME_SERVICES_CODE, 1);
			check(slots[i] != expected, "runtime physical entry replaced", i);
			continue;
		}
		if (expected)
			expected = runtime_alias(expected, EFI_RUNTIME_SERVICES_CODE, 1);
		check(slots[i] == expected, "RuntimeServices function pointer alias", i);
	}
	field("RT-APP aliased table System=", (uintptr_t)virtual_system);
	field(" Runtime=", (uintptr_t)virtual_runtime);
	field(" Vendor=", vendor);
	field(" Config=", config);
	field(" GetVariable=", (uintptr_t)virtual_system->runtime->get_variable);
	uart_text("\n");

	status = virtual_system->runtime->get_variable(diag_name, &variable_guid, &attrs,
						       &length, &value);
	field("RT-APP alias GetVariable status=", status);
	field(" attrs=", attrs);
	field(" size=", length);
	field(" value=", value);
	uart_text("\n");
	check(status == EFI_SUCCESS, "ordinary diag name under another GUID", status);
	check(attrs == variable_attrs && length == sizeof(value) && value == variable_value,
	      "aliased GetVariable result", value);
	value = 0;
	status = virtual_runtime->get_variable(variable_name, &touch_guid, &attrs, &length, &value);
	check(status == EFI_SUCCESS && value == variable_value && length == sizeof(value) &&
	      attrs == variable_attrs, "ordinary name under touch GUID", status);
#if defined(OMIT_TOUCH_MMIO) || defined(ZERO_TOUCH_VA)
	check_diag(virtual_runtime, 4);
	check_snapshot(virtual_runtime, 4, 3);
	status = virtual_runtime->get_variable(touch_name, &touch_guid, NULL, &length, NULL);
	check(status == EFI_NOT_FOUND, "unmapped MMIO disables only touch", status);
#ifdef ZERO_TOUCH_VA
	uart_text("RT-APP PASS null PL031 VA MTSN reg=8 verified=0, ordinary variables intact\n");
#else
	uart_text("RT-APP PASS omitted PL031 MTDG=4, state unavailable, ordinary variables intact\n");
#endif
#else
	check_snapshot(virtual_runtime, 3, 3);
	check_touch(virtual_runtime, 40);
	check_snapshot(virtual_runtime, 3, 3);
	uart_text("RT-APP PASS aliased PL031 MTDG=3 and 40 MTCH reads with press/release\n");
#endif
	stop();
	__builtin_unreachable();
}

efi_status_t EFIAPI efi_main(efi_handle_t image, struct efi_system_table *system)
{
	struct efi_boot_services *boot = system->boottime;
	struct efi_loaded_image *loaded = NULL;
	struct arm_state original = arm_state();
	efi_physical_addr_t work;
	efi_uintn_t key;
	efi_status_t status;
	uintptr_t image_start;
	u32 image_bytes;

	uart_text("RT-APP ARM32 QEMU touch\n");
	check_properties(system);
	check_snapshot(system->runtime, 3, 0);
	check_touch(system->runtime, 1);
	check((original.sctlr & 1) && original.ttbcr == 0 &&
	      (original.cpsr & 0x1f) == 0x13, "short-descriptor SVC MMU", original.sctlr);
	original_ttbr = original.ttbr0;
	original_l1 = (const u32 *)(original_ttbr & TTBR_MASK);
	boot_table = (uintptr_t)boot;
	boot_exit = (uintptr_t)boot->exit_boot_services;
	asm volatile("mov %0,sp" : "=r" (old_stack));
	status = boot->handle_protocol(image, &image_guid, (void **)&loaded);
	check(status == EFI_SUCCESS && loaded, "HandleProtocol(LoadedImage)", status);
	check(loaded->image_size && loaded->image_size < SECTION_SIZE, "scratch image size", loaded->image_size);
	image_start = (uintptr_t)loaded->image_base & PAGE_MASK;
	image_bytes = ((uintptr_t)loaded->image_base - image_start) + loaded->image_size;
	status = boot->allocate_pages(EFI_ALLOCATE_ANY_PAGES, EFI_LOADER_DATA, WORK_PAGES, &work);
	check(status == EFI_SUCCESS, "allocate loader stack and page tables", status);
	status = system->runtime->set_variable(diag_name, &variable_guid, variable_attrs,
					       sizeof(variable_value), &variable_value);
	check(status == EFI_SUCCESS, "ordinary SetVariable with diag name", status);
	status = system->runtime->set_variable(variable_name, &touch_guid, variable_attrs,
					       sizeof(variable_value), &variable_value);
	check(status == EFI_SUCCESS, "ordinary SetVariable under touch GUID", status);

	map_size = sizeof(memory_map);
	status = boot->get_memory_map(&map_size, memory_map, &key, &map_stride, &map_version);
	check(status == EFI_SUCCESS, "GetMemoryMap", status);
	check(map_size && map_size <= sizeof(memory_map) && map_stride >= sizeof(struct efi_mem_desc) &&
	      !(map_stride & (__alignof__(struct efi_mem_desc) - 1)), "memory map shape", map_stride);
	for (u32 remaining = map_size; remaining; remaining -= map_stride)
		check(remaining >= map_stride, "descriptor size alignment", remaining);
	prepare_tables(image_start, image_bytes, work);
	status = checked_call("EBS bad key", boot->exit_boot_services, (uintptr_t)image, key ^ 1U, 0, NULL);
	check(status == EFI_INVALID_PARAMETER, "bad EBS key retryable", status);
	check_snapshot(system->runtime, 3, 0);
	status = checked_call("EBS", boot->exit_boot_services, (uintptr_t)image, key, 0, NULL);
	check(status == EFI_SUCCESS && !system->boottime, "valid EBS", status);
	enter_alias_phase((uintptr_t)work + WORK_PAGES * EFI_PAGE_SIZE, system);
}

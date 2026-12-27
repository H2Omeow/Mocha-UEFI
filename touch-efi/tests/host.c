// SPDX-License-Identifier: GPL-2.0+
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include "mocha_touch.h"
#include "mocha_touch_hw.h"
#include "mocha_touch_platform.h"

static int platform_rc, decoder_rc, aborts, polls, poll_rc, nested, map_rc, mapped;
static unsigned int stage, platform_stage = 13, decoder_stage = 17;
static int platform_fault, fault_queries;
static struct mocha_touch_sample sample = { 1, 0, 100, 200, 1535, 2047 };
static void *__efi_runtime_data slots[5];
static const efi_guid_t id = MOCHA_TOUCH_GUID;
struct mt_runtime mocha_touch_hw;
static unsigned trace_gets;
static struct mt_i2c_trace trace;
void mocha_touch_platform_i2c_trace(struct mt_i2c_trace *out) { trace_gets++; *out = trace; }
static u8 probe_addr = MT_ADDR_RMI;
static struct mocha_touch_probe report = {
	.rmi_evidence = 0x1d, .mxt_evidence = 3, .rmi_result = 1, .mxt_result = -ENODEV, .mode = 2,
};

int mocha_touch_platform_init(void) { stage = platform_stage; return platform_rc; }
int mocha_touch_decoder_init(void)
{
	stage = decoder_stage;
	mocha_touch_hw.sealed_addr = decoder_rc ? 0 : probe_addr;
	return decoder_rc;
}
void mocha_touch_decoder_evidence(struct mocha_touch_probe *out) { *out = report; }
unsigned int mocha_touch_platform_stage(void) { return stage; }
int mocha_touch_platform_fault(void) { fault_queries++; return platform_fault; }
void mocha_touch_platform_abort(void)
{
	stage = 0;
	platform_fault = 0;
	memset(&trace, 0xcc, sizeof(trace)); /* rollback makes MMIO evidence unavailable */
	aborts++;
}

static u32 le32(const u8 *p)
{
	return (u32)p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) | ((u32)p[3] << 24);
}

static void check_i2c(u8 status, u8 stage, int rc, const struct mt_i2c_trace *expected)
{
	u8 guard[58], *p = guard + 1;
	efi_uintn_t size;
	u32 attrs = 0;
	unsigned before = trace_gets;
	int prior_polls = polls;
	const u32 values[] = {expected->flags, expected->address, expected->result,
		expected->before_packet, expected->before_fifo, expected->before_lines, expected->before_irq,
		expected->after_packet, expected->after_fifo, expected->after_lines, expected->after_irq};

	memset(guard, 0xb5, sizeof(guard));
	assert(mocha_touch_get(MOCHA_TOUCH_I2C_BOOT, NULL, NULL, p) == EFI_INVALID_PARAMETER);
	for (unsigned i = 0; i < 56; ++i) {
		size = i;
		assert(mocha_touch_get(MOCHA_TOUCH_I2C_BOOT, &attrs, &size, i ? p : NULL) == EFI_BUFFER_TOO_SMALL);
		assert(size == 56 && attrs == 6);
	}
	for (unsigned i = 0; i < sizeof(guard); ++i) assert(guard[i] == 0xb5);
	assert(mocha_touch_get(MOCHA_TOUCH_I2C_BOOT, NULL, &size, NULL) == EFI_INVALID_PARAMETER);
	size = 57;
	attrs = 0;
	assert(mocha_touch_get(MOCHA_TOUCH_I2C_BOOT, &attrs, &size, p) == EFI_SUCCESS);
	assert(size == 56 && attrs == 6 && !memcmp(p, "MTIB", 4) && p[4] == 1 && p[5] == 56);
	assert(p[6] == status && p[7] == stage && le32(p + 8) == (u32)rc);
	for (unsigned i = 0; i < ARRAY_SIZE(values); ++i) assert(le32(p + 12 + 4 * i) == values[i]);
	assert(guard[0] == 0xb5 && guard[57] == 0xb5 && trace_gets == before && prior_polls == polls);
}

static void snapshot(u8 *p)
{
	u8 guard[66];
	efi_uintn_t size = 65;
	u32 attrs = 0xbeef;
	int before = polls;

	memset(guard, 0xb5, sizeof(guard));
	assert(mocha_touch_get(MOCHA_TOUCH_SNAPSHOT, &attrs, &size, guard + 1) == EFI_SUCCESS);
	assert(size == 64 && attrs == 6 && polls == before);
	assert(guard[0] == 0xb5 && guard[65] == 0xb5);
	memcpy(p, guard + 1, 64);
	assert(!memcmp(p, "MTSN", 4) && p[4] == 1 && p[5] == 64);
	assert(!(p[12] & ~7U) && !p[19] && !le32(p + 56) && !le32(p + 60));
}

static void check_counts(u32 total, u32 fresh, u32 errors, int raw, int error, bool trusted)
{
	u8 p[64];

	snapshot(p);
	assert(le32(p + 20) == total && le32(p + 24) == fresh && le32(p + 28) == errors);
	assert(le32(p + 32) == (u32)raw && le32(p + 36) == (u32)error);
	assert(((p[12] & 4) != 0) == trusted);
}

static void check_identity(u8 source, u8 address, u8 matches, bool attempted)
{
	u8 p[64];

	snapshot(p);
	assert(p[15] == source && p[16] == address && p[17] == matches);
	assert(p[18] == (attempted ? report.mode : 0));
	assert(le32(p + 40) == (attempted ? (u32)report.rmi_result : 0));
	assert(le32(p + 44) == (attempted ? (u32)report.mxt_result : 0));
	assert(le32(p + 48) == (attempted ? report.rmi_evidence : 0));
	assert(le32(p + 52) == (attempted ? report.mxt_evidence : 0));
}

static void check_map(u8 flags, u8 registered, u8 verified)
{
	u8 p[64];

	snapshot(p);
	assert((p[12] & 3) == flags && p[13] == registered && p[14] == verified);
}

static void check_diag(u8 status, u8 boot_stage, int rc)
{
	const u32 raw = (u32)rc;
	const u8 expected[] = {'M', 'T', 'D', 'G', 1, 16, status, boot_stage,
			       raw, raw >> 8, raw >> 16, raw >> 24, 0, 0, 0, 0};
	u8 guard[18], snap[64];
	efi_uintn_t size;
	u32 attrs = 0xbeef;
	int before = polls;

	memset(guard, 0xb5, sizeof(guard));
	assert(mocha_touch_get(MOCHA_TOUCH_DIAG, &attrs, NULL, guard + 1) == EFI_INVALID_PARAMETER);
	assert(attrs == 0xbeef);
	for (unsigned int i = 0; i < sizeof(expected); i++) {
		size = i;
		attrs = 0;
		assert(mocha_touch_get(MOCHA_TOUCH_DIAG, &attrs, &size, i ? guard + 1 : NULL) == EFI_BUFFER_TOO_SMALL);
		assert(size == sizeof(expected) && attrs == 6);
	}
	for (size_t i = 0; i < sizeof(guard); i++) assert(guard[i] == 0xb5);
	size = sizeof(expected);
	assert(mocha_touch_get(MOCHA_TOUCH_DIAG, NULL, &size, NULL) == EFI_INVALID_PARAMETER);
	size++;
	attrs = 0;
	assert(mocha_touch_get(MOCHA_TOUCH_DIAG, &attrs, &size, guard + 1) == EFI_SUCCESS);
	assert(attrs == 6 && size == sizeof(expected) && !memcmp(guard + 1, expected, size));
	assert(guard[0] == 0xb5 && guard[17] == 0xb5 && polls == before);
	snapshot(snap);
	assert(snap[6] == status && snap[7] == boot_stage && le32(snap + 8) == raw);
}

int mocha_touch_poll(struct mocha_touch_sample *out)
{
	u8 data[24];
	efi_uintn_t bytes = sizeof(data);

	polls++;
	if (nested) {
		nested = 0;
		check_counts(1, 0, 0, 0, 0, false); /* The current poll is still in progress. */
		check_diag(3, 17, 0); /* Even while the state poll lock is held. */
		memset(data, 0xb5, bytes);
		assert(mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &bytes, data) == EFI_NOT_READY);
		for (size_t i = 0; i < bytes; ++i) assert(data[i] == 0xb5);
	}
	*out = sample;
	return poll_rc;
}

efi_status_t efi_add_memory_map(u64 start, u64 size, int type)
{
	assert(start && size && size <= 4096 && type == EFI_MMAP_IO);
	mapped++;
	return map_rc;
}

static void match(void)
{
	efi_guid_t other = id;
	other.d[7] ^= 1;
	assert(mocha_touch_lookup(u"MochaTouchState", &id) == MOCHA_TOUCH_STATE);
	assert(mocha_touch_lookup(u"MochaTouchDiag", &id) == MOCHA_TOUCH_DIAG);
	assert(mocha_touch_lookup(u"MochaTouchSnapshot", &id) == MOCHA_TOUCH_SNAPSHOT);
	assert(mocha_touch_lookup(u"MochaTouchI2cBoot", &id) == MOCHA_TOUCH_I2C_BOOT);
	assert(!mocha_touch_lookup(u"MochaTouchI2cBoot", &other));
	assert(!mocha_touch_lookup(u"MochaTouchI2cBoot!", &id));
	assert(!mocha_touch_lookup(u"MochaTouchI2CBoot", &id));
	assert(!mocha_touch_lookup(u"MochaTouchSnapshot", &other));
	assert(!mocha_touch_lookup(u"MochaTouchSnapshot!", &id));
	assert(!mocha_touch_lookup(u"MochaTouchsnapshot", &id));
	assert(mocha_touch_lookup(u"MochaTouchDiag", &other) == MOCHA_TOUCH_NONE);
	assert(mocha_touch_lookup(u"MochaTouchDiag!", &id) == MOCHA_TOUCH_NONE);
	assert(mocha_touch_lookup(u"MochaTouchDia", &id) == MOCHA_TOUCH_NONE);
	assert(mocha_touch_lookup(u"MochaTouchdiag", &id) == MOCHA_TOUCH_NONE);
	assert(!mocha_touch_lookup(u"MochaTouchState", &other));
	assert(!mocha_touch_lookup(u"MochaTouchState!", &id));
	assert(!mocha_touch_lookup(u"MochaTouchStat", &id));
	assert(!mocha_touch_lookup(u"", &id));
	assert(!mocha_touch_lookup(NULL, &id));
	assert(!mocha_touch_lookup(u"MochaTouchState", NULL));
}

static void state(void)
{
	static const u8 expected[24] = {
		'M','T','C','H', 1,24,1,1, 1,0,0,0, 100,0,200,0, 0xff,5,0xff,7, 0,0,0,0
	};
	u8 guard[26];
	u8 *p = guard + 1;
	efi_uintn_t bytes = 0;
	u32 attr = 0xbeef;

	memset(guard, 0xb5, sizeof(guard));
	assert(mocha_touch_get(MOCHA_TOUCH_STATE, NULL, NULL, p) == EFI_INVALID_PARAMETER);
	assert(mocha_touch_get(MOCHA_TOUCH_STATE, &attr, &bytes, p) == EFI_NOT_FOUND);
	assert(attr == 0xbeef && bytes == 0 && !polls);
	assert(!mocha_touch_boot_ready());
	check_diag(0, 0, 0);
	check_identity(0, 0, 0, false);
	check_map(0, 0, 0);
	for (u32 i = 0; i < 64; i++) {
		efi_uintn_t short_size = i;
		assert(mocha_touch_get(MOCHA_TOUCH_SNAPSHOT, &attr, &short_size, i ? p : NULL) == EFI_BUFFER_TOO_SMALL);
		assert(short_size == 64 && attr == 6);
	}
	efi_uintn_t snapshot_size = 64;
	assert(mocha_touch_get(MOCHA_TOUCH_SNAPSHOT, &attr, NULL, p) == EFI_INVALID_PARAMETER);
	assert(mocha_touch_get(MOCHA_TOUCH_SNAPSHOT, NULL, &snapshot_size, NULL) == EFI_INVALID_PARAMETER);
	const struct mt_i2c_trace early = {1, 0, -EBUSY, 0x81230101, 0xf080, 0xc0de0030, 0x23, 0, 0, 0, 0};
	check_i2c(0, 0, 0, &trace);
	trace = early;
	platform_stage = 20;
	platform_rc = -EBUSY;
	mocha_touch_init();
	assert(!mocha_touch_boot_ready());
	assert(aborts == 1 && mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &bytes, NULL) == EFI_NOT_FOUND);
	check_diag(1, 20, -EBUSY);
	check_i2c(1, 20, -EBUSY, &early);
	check_identity(0, 0, 0, false);
	assert(!fault_queries);
	platform_rc = 0;
	decoder_stage = 14;
	decoder_rc = -ENODEV;
	const struct mt_i2c_trace terminal = {15, 0x20, -EIO, 1, 0x80, 0xa0000030, 2,
		0x01234567, 0x98760031, 0xfeed0010, 0x88};
	trace = terminal;
	report.rmi_result = -EPROTO;
	report.mode = 0;
	mocha_touch_init();
	assert(!mocha_touch_boot_ready());
	assert(aborts == 2 && mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &bytes, NULL) == EFI_NOT_FOUND);
	check_diag(2, 14, -ENODEV);
	check_i2c(2, 14, -ENODEV, &terminal);
	check_identity(0, 0, 0, true);
	assert(fault_queries == 1);
	decoder_stage = 15;
	platform_fault = -ENXIO;
	report.rmi_result = report.mxt_result = 1;
	mocha_touch_init();
	check_diag(2, 15, -ENXIO);
	check_identity(0, 0, 3, true);
	assert(aborts == 3 && fault_queries == 2);
	decoder_rc = 0;
	platform_fault = -EIO;
	decoder_stage = 17;
	report.mxt_result = -ENODEV;
	report.mode = 2;
	mocha_touch_init();
	assert(mocha_touch_boot_ready() && fault_queries == 2);
	check_identity(1, MT_ADDR_RMI, 1, true);
	check_counts(0, 0, 0, 0, 0, false);
	check_diag(3, 17, 0);
	const struct mt_i2c_trace ready = trace;
	for (bytes = 0; bytes < 24; ) {
		efi_uintn_t n = bytes++;
		assert(mocha_touch_get(MOCHA_TOUCH_STATE, &attr, &n, p) == EFI_BUFFER_TOO_SMALL);
		assert(n == 24 && attr == 6 && !polls);
	}
	for (size_t i = 0; i < sizeof(guard); ++i) assert(guard[i] == 0xb5);
	assert(mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &bytes, NULL) == EFI_INVALID_PARAMETER);
	assert(!polls && mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &bytes, p) == EFI_NOT_READY);
	poll_rc = 1;
	nested = 1;
	bytes = 25;
	assert(mocha_touch_get(MOCHA_TOUCH_STATE, &attr, &bytes, p) == EFI_SUCCESS);
	assert(polls == 2 && bytes == 24 && attr == 6 && !memcmp(p, expected, 24));
	check_counts(2, 1, 0, 1, 0, true);
	assert(guard[0] == 0xb5 && guard[25] == 0xb5);
	poll_rc = 0;
	sample.down = 1;
	assert(mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &bytes, p) == EFI_SUCCESS && !memcmp(p, expected, 24));
	poll_rc = 1;
	assert(mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &bytes, p) == EFI_SUCCESS && p[7] == 3 && p[8] == 2);
	sample.down = 0;
	sample.source = 2;
	assert(mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &bytes, p) == EFI_SUCCESS && p[6] == 2 && p[7] == 1 && p[8] == 3);
	poll_rc = -ENXIO;
	memset(p, 0xba, 24);
	assert(mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &bytes, p) == EFI_DEVICE_ERROR);
	check_diag(3, 17, 0); /* Sampling failed after successful boot discovery. */
	check_counts(6, 3, 1, -ENXIO, -ENXIO, false);
	poll_rc = 0;
	assert(mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &bytes, p) == EFI_NOT_READY);
	check_counts(7, 3, 1, 0, -ENXIO, false);
	for (size_t i = 0; i < 24; i++) assert(p[i] == 0xba);
	poll_rc = 1;
	sample.source = 127;
	assert(mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &bytes, p) == EFI_DEVICE_ERROR);
	sample.source = 1;
	sample.x = 1536;
	assert(mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &bytes, p) == EFI_DEVICE_ERROR);
	sample.x = 1535;
	sample.y = 2047;
	assert(mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &bytes, p) == EFI_SUCCESS && p[8] == 4);
	check_counts(10, 4, 3, 1, -EINVAL, true);
	mocha_touch_disable();
	check_counts(10, 4, 3, 1, -EINVAL, false);
	check_diag(4, 17, 0);
	check_i2c(3, 17, 0, &ready); /* frozen boot evidence even after runtime disable */
}

static struct efi_mem_desc descriptor(u32 physical, u32 virt, u32 type)
{
	return (struct efi_mem_desc){ .type = type, .physical_start = physical, .virtual_start = virt,
		.num_pages = 1, .attribute = EFI_MEMORY_RUNTIME };
}

static void mapper(const char *mode)
{
	struct padded { struct efi_mem_desc desc; u64 future[2]; } map[4];
	const u32 a = MT_CAR_PHYS, b = MT_I2C_PHYS, gpio = MT_GPIO_PHYS;
	void *local = (void *)(uintptr_t)a;
	efi_uintn_t n = 0;
	unsigned int count = 3;
	u8 verified = 3;
	bool boot_failure = !strcmp(mode, "bootfail");

	if (boot_failure) {
		platform_stage = 12;
		platform_rc = -ENOMEM;
	}
	mocha_touch_init();
	slots[0] = local;
	slots[1] = (void *)(uintptr_t)b;
	map_rc = EFI_OUT_OF_RESOURCES;
	assert(mocha_touch_add_mmio(&slots[0], 112) == EFI_OUT_OF_RESOURCES);
	check_map(0, 0, 0);
	map_rc = 0;
	assert(mocha_touch_add_mmio(&slots[0], 112) == EFI_SUCCESS);
	assert(mocha_touch_add_mmio(&slots[0], 4) == EFI_INVALID_PARAMETER);
	assert(mocha_touch_add_mmio(&local, 4) == EFI_INVALID_PARAMETER);
	slots[2] = local;
	assert(mocha_touch_add_mmio(&slots[2], 4) == EFI_INVALID_PARAMETER);
	slots[2] = (void *)(uintptr_t)0x50000fff;
	assert(mocha_touch_add_mmio(&slots[2], 2) == EFI_INVALID_PARAMETER);
	slots[2] = (void *)(uintptr_t)0xfffffffe;
	assert(mocha_touch_add_mmio(&slots[2], 4) == EFI_INVALID_PARAMETER);
	assert(mocha_touch_add_mmio(&slots[1], 112) == EFI_SUCCESS && mapped == 3);
	check_map(0, 5, 0);
	slots[2] = (void *)(uintptr_t)gpio;
	assert(mocha_touch_add_mmio(&slots[2], 4) == EFI_SUCCESS && mapped == 4);
	check_map(0, 7, 0);
	if (!strcmp(mode, "count")) {
		for (unsigned int i = 3; i <= 4; i++) {
			slots[i] = (void *)(uintptr_t)(0x50000000 + 4096 * i);
			assert(mocha_touch_add_mmio(&slots[i], 4) == (i == 4 ? EFI_OUT_OF_RESOURCES : EFI_SUCCESS));
		}
		return;
	}
	map[0].desc = descriptor(a & ~4095, 0x80006000, EFI_MMAP_IO);
	map[1].desc = descriptor(b & ~4095, 0x9000c000, EFI_MMAP_IO);
	map[2].desc = descriptor(gpio & ~4095, 0x8100d000, EFI_MMAP_IO);
	map[3].desc = descriptor(0x40001000, 0xa0001000, EFI_RUNTIME_SERVICES_DATA);
	mocha_touch_exit_boot_services();
	check_map(1, 7, 0);
	if (!strcmp(mode, "missing") || boot_failure) { map[1] = map[2]; count = 2; }
	if (!strcmp(mode, "first")) { map[0].desc.attribute = 0; verified = 6; }
	if (!strcmp(mode, "zero_va")) map[1].desc.virtual_start = 0;
	if (!strcmp(mode, "type")) map[1].desc.type = EFI_RUNTIME_SERVICES_DATA;
	if (!strcmp(mode, "attr")) map[1].desc.attribute = 0;
	if (!strcmp(mode, "ambiguous")) { map[3].desc.physical_start = map[1].desc.physical_start; count = 4; }
	if (!strcmp(mode, "collision")) { map[3].desc.virtual_start = map[1].desc.virtual_start; count = 4; }
	if (!strcmp(mode, "mutated")) slots[1] = (void *)(uintptr_t)(b + 4);
	mocha_touch_virtual_map(&map[0].desc, count, sizeof(map[0]));
	if (!strcmp(mode, "good")) {
		assert((uintptr_t)slots[0] == 0x80006358 && (uintptr_t)slots[1] == 0x9000c700);
		assert((uintptr_t)slots[2] == 0x8100d434);
		check_map(3, 7, 7);
		check_identity(1, MT_ADDR_RMI, 1, true);
		check_diag(3, 17, 0);
		assert(mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &n, NULL) == EFI_BUFFER_TOO_SMALL);
	} else {
		assert(slots[0] == NULL && slots[1] == NULL && slots[2] == NULL);
		check_map(3, 7, verified);
		check_identity(boot_failure ? 0 : 1, boot_failure ? 0 : MT_ADDR_RMI,
			       boot_failure ? 0 : 1, !boot_failure);
		if (boot_failure)
			check_diag(1, 12, -ENOMEM);
		else
			check_diag(4, 17, 0);
		assert(mocha_touch_get(MOCHA_TOUCH_STATE, NULL, &n, NULL) == EFI_NOT_FOUND);
	}
}

int main(int argc, char **argv)
{
	assert(argc == 2);
	if (!strcmp(argv[1], "state")) { match(); state(); }
	else if (!strcmp(argv[1], "mxt")) {
		probe_addr = MT_ADDR_MXT;
		report = (struct mocha_touch_probe){ 3, 0x3df, -EPROTO, 1, 4 };
		mocha_touch_init();
		check_identity(2, MT_ADDR_MXT, 2, true);
		check_counts(0, 0, 0, 0, 0, false);
	} else mapper(argv[1]);
	printf("PASS %s\n", argv[1]);
	return 0;
}


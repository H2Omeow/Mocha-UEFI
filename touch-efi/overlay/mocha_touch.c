// SPDX-License-Identifier: GPL-2.0+
/* Named, read-only EFI touch state and boot diagnostics. */
#include <stdio.h>
#include <linux/errno.h>
#include "mocha_touch.h"
#ifndef CONFIG_MOCHA_TOUCH_QEMU
#include "mocha_touch_hw.h"
#include "mocha_touch_platform.h"
#endif

enum diag_status {
	INIT_NOT_RUN = 0,
	PLATFORM_FAILED = 1,
	DECODER_FAILED = 2,
	PROBE_SUCCEEDED = 3,
	SVAM_NO_MMIO = 4,
};

static const efi_guid_t __efi_runtime_rodata touch_guid = MOCHA_TOUCH_GUID;
static const u16 __efi_runtime_rodata state_name[] = u"MochaTouchState";
static const u16 __efi_runtime_rodata diag_name[] = u"MochaTouchDiag";
static const u16 __efi_runtime_rodata snapshot_name[] = u"MochaTouchSnapshot";
static const u16 __efi_runtime_rodata i2c_boot_name[] = u"MochaTouchI2cBoot";
/* Frozen before rollback. GetVariable only copies resident bytes after EBS. */
static u8 __efi_runtime_data i2c_boot[MOCHA_TOUCH_I2C_BOOT_SIZE] = {
	'M', 'T', 'I', 'B', 1, MOCHA_TOUCH_I2C_BOOT_SIZE,
};
static u8 __efi_runtime_data status = INIT_NOT_RUN;
static u8 __efi_runtime_data boot_stage;
static int __efi_runtime_data boot_rc;
static bool __efi_runtime_data boot_exited;
static struct mocha_touch_probe __efi_runtime_data probe;
static u8 __efi_runtime_data sealed_source, sealed_addr;
struct mocha_touch_map_status __efi_runtime_data mocha_touch_mapping;

/* Single writer under poll_lock. A reader can copy the last completed poll
 * even if the writer is preempted mid-transaction. */
struct poll_stats {
	u32 sequence, errors;
	int result, last_error;
	u32 trusted;
};
static struct poll_stats __efi_runtime_data history[2];
static u32 __efi_runtime_data poll_count;
static u32 __efi_runtime_data poll_lock;
static struct mocha_touch_sample __efi_runtime_data last;

static void __efi_runtime put32(u8 *p, u32 x);

static void freeze_i2c_boot(void)
{
#ifndef CONFIG_MOCHA_TOUCH_QEMU
	struct mt_i2c_trace t;
#endif

	i2c_boot[6] = status;
	i2c_boot[7] = boot_stage;
	put32(i2c_boot + 8, boot_rc);
#ifndef CONFIG_MOCHA_TOUCH_QEMU
	mocha_touch_platform_i2c_trace(&t);
	put32(i2c_boot + 12, t.flags);
	put32(i2c_boot + 16, t.address);
	put32(i2c_boot + 20, t.result);
	put32(i2c_boot + 24, t.before_packet);
	put32(i2c_boot + 28, t.before_fifo);
	put32(i2c_boot + 32, t.before_lines);
	put32(i2c_boot + 36, t.before_irq);
	put32(i2c_boot + 40, t.after_packet);
	put32(i2c_boot + 44, t.after_fifo);
	put32(i2c_boot + 48, t.after_lines);
	put32(i2c_boot + 52, t.after_irq);
#endif
}

/* efi_init_obj_list() is called before the loader obtains its final map. */
void mocha_touch_init(void)
{
	boot_rc = mocha_touch_platform_init();
	if (boot_rc) {
		boot_stage = mocha_touch_platform_stage();
		status = PLATFORM_FAILED;
		freeze_i2c_boot();
		printf("MTCH platform unavailable (stage=%u errno=%d)\n", boot_stage, boot_rc);
		mocha_touch_platform_abort();
		return;
	}
	boot_rc = mocha_touch_decoder_init();
	mocha_touch_decoder_evidence(&probe);
	boot_stage = mocha_touch_platform_stage();
	if (boot_rc) {
		int fault = mocha_touch_platform_fault();

		if (fault)
			boot_rc = fault;
		status = DECODER_FAILED;
		freeze_i2c_boot();
		printf("MTCH decoder unavailable (stage=%u errno=%d)\n", boot_stage, boot_rc);
		mocha_touch_platform_abort();
		return;
	}
#ifdef CONFIG_MOCHA_TOUCH_QEMU
	sealed_source = 127;
#else
	sealed_addr = mocha_touch_hw.sealed_addr;
	if (sealed_addr == MT_ADDR_RMI)
		sealed_source = 1;
	else if (sealed_addr == MT_ADDR_MXT)
		sealed_source = 2;
#endif
	status = PROBE_SUCCEEDED;
	freeze_i2c_boot();
	puts("MTCH reader ready\n");
}

#ifdef CONFIG_MOCHA_TOUCH_ACPI_SOURCE
/* ACPI tables are published after the endpoint probe and before ExitBootServices. */
bool mocha_touch_boot_ready(void)
{
	return status == PROBE_SUCCEEDED;
}
#endif

void mocha_touch_exit_boot_services(void)
{
	boot_exited = true;
}

void __efi_runtime mocha_touch_disable(void)
{
	/* A partial platform init can leave registered MMIO windows behind. */
	if (status == PROBE_SUCCEEDED)
		status = SVAM_NO_MMIO;
}

static bool __efi_runtime name_matches(const u16 *name, const u16 *expected)
{
	while (*name == *expected) {
		if (!*expected)
			return true;
		name++;
		expected++;
	}
	return false;
}

enum mocha_touch_variable __efi_runtime mocha_touch_lookup(const u16 *name,
							   const efi_guid_t *guid)
{
	const u8 *a = (const void *)guid;
	const u8 *b = (const void *)&touch_guid;
	unsigned int i;

	if (!name || !guid)
		return MOCHA_TOUCH_NONE;
	for (i = 0; i < sizeof(touch_guid); ++i) {
		if (a[i] != b[i])
			return MOCHA_TOUCH_NONE;
	}
	if (name_matches(name, state_name))
		return MOCHA_TOUCH_STATE;
	if (name_matches(name, diag_name))
		return MOCHA_TOUCH_DIAG;
	if (name_matches(name, snapshot_name))
		return MOCHA_TOUCH_SNAPSHOT;
	if (name_matches(name, i2c_boot_name))
		return MOCHA_TOUCH_I2C_BOOT;
	return MOCHA_TOUCH_NONE;
}

/* Byte writes support unaligned user buffers and fix every wire offset. */
static void __efi_runtime put16(u8 *p, u16 x)
{
	p[0] = x;
	p[1] = x >> 8;
}

static void __efi_runtime put32(u8 *p, u32 x)
{
	put16(p, x);
	put16(p + 2, x >> 16);
}

static bool __efi_runtime valid(const struct mocha_touch_sample *s)
{
#ifdef CONFIG_MOCHA_TOUCH_QEMU
	if (s->source != 127)
		return false;
#else
	if (s->source != 1 && s->source != 2)
		return false;
#endif
	return s->down <= 1 && s->max_x && s->max_y && s->max_x <= s->max_y &&
	       s->x <= s->max_x && s->y <= s->max_y;
}

static void __efi_runtime write_diag(u8 *p)
{
	p[0] = 'M'; p[1] = 'T'; p[2] = 'D'; p[3] = 'G';
	p[4] = 1;
	p[5] = MOCHA_TOUCH_DIAG_SIZE;
	p[6] = status;
	p[7] = boot_stage;
	put16(p + 8, (u32)boot_rc);
	put16(p + 10, (u32)boot_rc >> 16);
	put16(p + 12, 0);
	put16(p + 14, 0);
}

static void __efi_runtime write_snapshot(u8 *p)
{
	const struct poll_stats *s;
	u32 count, trusted;

	p[0] = 'M'; p[1] = 'T'; p[2] = 'S'; p[3] = 'N';
	p[4] = 1;
	p[5] = MOCHA_TOUCH_SNAPSHOT_SIZE;
	p[6] = status;
	p[7] = boot_stage;
	put32(p + 8, boot_rc);
	p[13] = mocha_touch_mapping.registered;
	p[14] = mocha_touch_mapping.verified;
	p[15] = sealed_source;
	p[16] = sealed_addr;
	p[17] = (probe.rmi_result == 1) | ((probe.mxt_result == 1) << 1);
	p[18] = probe.mode;
	p[19] = 0;
	/* A change in count means another complete poll was published. A
	 * paused writer always leaves one immutable, immediately readable bank. */
	do {
		count = __atomic_load_n(&poll_count, __ATOMIC_ACQUIRE);
		s = &history[count & 1];
		trusted = __atomic_load_n(&s->trusted, __ATOMIC_RELAXED);
		put32(p + 24, __atomic_load_n(&s->sequence, __ATOMIC_RELAXED));
		put32(p + 28, __atomic_load_n(&s->errors, __ATOMIC_RELAXED));
		put32(p + 32, __atomic_load_n(&s->result, __ATOMIC_RELAXED));
		put32(p + 36, __atomic_load_n(&s->last_error, __ATOMIC_RELAXED));
		__atomic_thread_fence(__ATOMIC_ACQUIRE);
	} while (count != __atomic_load_n(&poll_count, __ATOMIC_RELAXED));
	p[12] = boot_exited | (mocha_touch_mapping.committed << 1) |
		((status == PROBE_SUCCEEDED && trusted) << 2);
	put32(p + 20, count);
	put32(p + 40, probe.rmi_result);
	put32(p + 44, probe.mxt_result);
	put32(p + 48, probe.rmi_evidence);
	put32(p + 52, probe.mxt_evidence);
	put32(p + 56, 0);
	put32(p + 60, 0);
}

static efi_status_t __efi_runtime read_state(u8 *p)
{
	struct mocha_touch_sample sample;
	struct poll_stats *previous, *next;
	u32 unlocked = 0, count, sequence, errors;
	bool trusted;
	efi_status_t ret;
	int last_error, r;

	/* Never wait for a preempted poller. Serialize page selection,
	 * sampling, cache update and serialization as one transaction. */
	if (!__atomic_compare_exchange_n(&poll_lock, &unlocked, 1, true,
					 __ATOMIC_ACQUIRE, __ATOMIC_RELAXED))
		return EFI_NOT_READY;
	count = __atomic_load_n(&poll_count, __ATOMIC_RELAXED);
	previous = &history[count & 1];
	sequence = previous->sequence;
	errors = previous->errors;
	last_error = previous->last_error;
	trusted = previous->trusted;
	r = mocha_touch_poll(&sample);
	if (r == 1 && valid(&sample)) {
		/* Runtime code must not generate an out-of-image memcpy. */
		efi_memcpy_runtime(&last, &sample, sizeof(last));
		sequence++; /* little-endian u32, modulo 2^32 */
		trusted = true;
	} else if (r != 0) {
		errors++;
		last_error = r < 0 ? r : -EINVAL;
		trusted = false; /* NACK/invalid report is NOT a pen-up event. */
		ret = EFI_DEVICE_ERROR;
		goto out;
	}
	if (!trusted) {
		ret = EFI_NOT_READY;
		goto out;
	}

	p[0] = 'M'; p[1] = 'T'; p[2] = 'C'; p[3] = 'H';
	p[4] = 1;
	p[5] = MOCHA_TOUCH_WIRE_SIZE;
	p[6] = last.source;
	p[7] = 1 | (last.down << 1);
	put16(p + 8, sequence);
	put16(p + 10, sequence >> 16);
	put16(p + 12, last.x);
	put16(p + 14, last.y);
	put16(p + 16, last.max_x);
	put16(p + 18, last.max_y);
	put16(p + 20, 0);
	put16(p + 22, 0);
	ret = EFI_SUCCESS;
out:
	next = &history[(count + 1) & 1];
	__atomic_store_n(&next->sequence, sequence, __ATOMIC_RELAXED);
	__atomic_store_n(&next->errors, errors, __ATOMIC_RELAXED);
	__atomic_store_n(&next->result, r, __ATOMIC_RELAXED);
	__atomic_store_n(&next->last_error, last_error, __ATOMIC_RELAXED);
	__atomic_store_n(&next->trusted, trusted, __ATOMIC_RELAXED);
	__atomic_store_n(&poll_count, count + 1, __ATOMIC_RELEASE);
	__atomic_store_n(&poll_lock, 0, __ATOMIC_RELEASE);
	return ret;
}

efi_status_t __efi_runtime mocha_touch_get(enum mocha_touch_variable var,
					   u32 *attributes, efi_uintn_t *size, void *data)
{
	const u32 attrs = EFI_VARIABLE_BOOTSERVICE_ACCESS | EFI_VARIABLE_RUNTIME_ACCESS;
	efi_uintn_t len;
	efi_status_t ret;

	if (!size)
		return EFI_INVALID_PARAMETER;
	if (var == MOCHA_TOUCH_DIAG)
		len = MOCHA_TOUCH_DIAG_SIZE;
	else if (var == MOCHA_TOUCH_SNAPSHOT)
		len = MOCHA_TOUCH_SNAPSHOT_SIZE;
	else if (var == MOCHA_TOUCH_I2C_BOOT)
		len = MOCHA_TOUCH_I2C_BOOT_SIZE;
	else if (var == MOCHA_TOUCH_STATE && status == PROBE_SUCCEEDED)
		len = MOCHA_TOUCH_WIRE_SIZE;
	else
		return EFI_NOT_FOUND;

	if (*size < len) {
		*size = len;
		if (attributes)
			*attributes = attrs;
		return EFI_BUFFER_TOO_SMALL;
	}
	if (!data)
		return EFI_INVALID_PARAMETER;
	if (var == MOCHA_TOUCH_DIAG) {
		write_diag(data);
	} else if (var == MOCHA_TOUCH_SNAPSHOT) {
		write_snapshot(data);
	} else if (var == MOCHA_TOUCH_I2C_BOOT) {
		efi_memcpy_runtime(data, i2c_boot, MOCHA_TOUCH_I2C_BOOT_SIZE);
	} else {
		ret = read_state(data);
		if (ret != EFI_SUCCESS)
			return ret;
	}
	*size = len;
	if (attributes)
		*attributes = attrs;
	return EFI_SUCCESS;
}

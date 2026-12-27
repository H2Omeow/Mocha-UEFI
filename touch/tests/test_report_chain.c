/* SPDX-License-Identifier: GPL-2.0+ */
/* Host-only register model -> Tegra packets -> EFI variable -> VHF report. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "mocha_touch.h"
#include "mocha_touch_hw.h"
#include "mocha_touch_platform.h"
#include "report.h"

void fixture_prepare_gesture(int s7040, int hid);
void fixture_gesture_edge(unsigned int edge);

/* Simulated power/clock setup. The fixture has installed the MMIO devices.
 * The real decoder probes and seals the controller through mt_transfer(). */
int mocha_touch_platform_init(void) { return 0; }
unsigned int mocha_touch_platform_stage(void)
{
	return mocha_touch_hw.sealed_addr ? MT_BOOT_SEALED : MT_BOOT_DISCOVERY;
}
int mocha_touch_platform_fault(void) { return 0; }
void mocha_touch_platform_i2c_trace(struct mt_i2c_trace *out) { *out = (struct mt_i2c_trace){0}; }
void mocha_touch_platform_abort(void) { assert(0 && "unexpected probe failure"); }

struct submission {
	unsigned int count;
	MtAction action;
	uint16_t scan_time;
	uint8_t bytes[MOCHA_INPUT_REPORT_SIZE];
};

static int capture_report(void *context, MtAction action, MtPoint point, MtScreen screen)
{
	struct submission *out = context;

	assert(screen.width == 32767 && screen.height == 32767);
	mocha_make_report(out->bytes, action, point, out->scan_time);
	out->action = action;
	out->count++;
	return MT_EMIT_DELIVERED;
}

/* The two raw formats describe the same asymmetric path on a 1536x2048
 * panel. The VHF descriptor uses a 0..32766 logical range on each axis. */
static const struct {
	const char *name;
	MtAction action;
	unsigned int x, y;
	uint8_t report[10];
} expected[] = {
	{"DOWN", MT_DOWN, 384, 2047, {1, 1, 0, 0x05, 0x20, 0xfe, 0x7f, 0xc8, 0x00, 1}},
	{"MOVE", MT_UPDATE, 1535, 512, {1, 1, 0, 0xfe, 0x7f, 0x04, 0x20, 0x90, 0x01, 1}},
	{"UP",   MT_UP, 1535, 512, {1, 0, 0, 0xfe, 0x7f, 0x04, 0x20, 0x58, 0x02, 1}},
};

int main(int argc, char **argv)
{
	const efi_guid_t guid = MOCHA_TOUCH_GUID;
	const MtScreen hid_screen = {0, 0, 32767, 32767}; /* Same as VHF MochaTimer. */
	MtContact contact = {0};
	struct submission out = {0};
	u8 wire[MT_SIZE];
	efi_uintn_t size = sizeof(wire);
	enum mocha_touch_variable variable;

	_Static_assert(MOCHA_TOUCH_WIRE_SIZE == 24 && MT_SIZE == 24, "MTCH ABI");
	_Static_assert(MOCHA_INPUT_REPORT_SIZE == sizeof(expected[0].report), "HID ABI");
	if (argc != 2 || (strcmp(argv[1], "s7040-f12") && strcmp(argv[1], "mxt1664t-native") &&
			  strcmp(argv[1], "mxt1066t-hid"))) return 2;
	int s7040 = !strcmp(argv[1], "s7040-f12");
	int hid = !strcmp(argv[1], "mxt1066t-hid");
	fixture_prepare_gesture(s7040, hid);
	mocha_touch_init();
	assert(mocha_touch_hw.sealed_addr == (s7040 ? 0x20 : 0x4a));
	variable = mocha_touch_lookup(u"MochaTouchState", &guid);
	assert(variable == MOCHA_TOUCH_STATE);
	assert(mocha_touch_get(variable, NULL, &size, wire) == EFI_NOT_READY);

	for (unsigned int i = 0; i < ARRAY_SIZE(expected); ++i) {
		unsigned int now_ms = (i + 1) * 20;
		u32 attrs = 0;
		MtSample sample;

		fixture_gesture_edge(i);
		size = sizeof(wire);
		assert(mocha_touch_get(variable, &attrs, &size, wire) == EFI_SUCCESS);
		assert(size == 24 && attrs == (EFI_VARIABLE_BOOTSERVICE_ACCESS | EFI_VARIABLE_RUNTIME_ACCESS));
		assert(mt_decode(wire, size, 0, &sample) == MT_VALID);
		assert(sample.source == (s7040 ? MT_RMI4 : MT_MAXTOUCH));
		assert(sample.sequence == i + 1 && sample.down == (expected[i].action != MT_UP));
		assert(sample.max_x == 1535 && sample.max_y == 2047);
		assert(sample.x == expected[i].x && sample.y == expected[i].y);
		out.scan_time = now_ms * 10; /* The report encodes 100-us units. */
		assert(mt_observe(&contact, &sample, hid_screen, now_ms, 1, capture_report, &out) == MT_OK);
		assert(out.count == i + 1 && out.action == expected[i].action);
		assert(!memcmp(out.bytes, expected[i].report, sizeof(out.bytes)));
		printf("host-sim %s %s: MTCH[%zu] src=%u seq=%u down=%u xy=(%u,%u) max=(%u,%u) HID[%zu]=",
		       argv[1], expected[i].name, size, sample.source, sample.sequence, sample.down,
		       sample.x, sample.y, sample.max_x, sample.max_y, sizeof(out.bytes));
		for (size_t j = 0; j < sizeof(out.bytes); ++j) printf("%02x", out.bytes[j]);
		putchar('\n');
	}
	assert(out.count == 3 && contact.have_sample && !contact.active);
	return 0;
}

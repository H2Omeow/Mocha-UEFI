/* Simulated register transactions based on the OEM controller formats. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "mocha_touch.h"
#include "mocha_touch_platform.h"
#ifdef MOCHA_TOUCH_INTEGRATION
#include "mocha_touch_hw.h"
void fixture_packet_reset(void);
#endif

static unsigned char syn[2560], mxt[1024], page, sealed, irq;
static int have_syn, have_mxt, hid_mode, syn_f12, configuration_writes;
static unsigned char messages[8][8];
static unsigned int queued, consumed, pending_command, pending_reg, pending_len;
static unsigned int hid_reply_limit, t44_reads, t5_reads;
static int hid_reply_overrun;
static unsigned int crc_busy_ms, boot_delay_ms, pdt_scans, touch_reads, last_touch_bytes;
static unsigned int ignored_control, query8_size, syn_fingers;
static unsigned char data15[2];
static unsigned reset_writes, reset_log[16], test_f01_ctrl, test_f12_ctrl28;
static int stuck_reset;
#ifndef MOCHA_TOUCH_INTEGRATION
static unsigned stub_budget, stub_bytes;
static unsigned short stub_f01, stub_f12;
static unsigned char stub_mask[8];
#endif

void mocha_touch_boot_delay_ms(unsigned int ms)
{
	boot_delay_ms += ms;
}
#define POWER_REG 0x180
static unsigned int power_writes, power_offset[3];
static int has_t7, ignore_power_write, bad_write_ack;
#define T100_REG 0x200
static unsigned int t100_writes;
static int ignore_t100_write;

static void reset_fixture(void)
{
	memset(syn, 0, sizeof(syn)); memset(mxt, 0, sizeof(mxt));
	memset(messages, 0, sizeof(messages));
	page = sealed = irq = 0;
	crc_busy_ms = boot_delay_ms = pdt_scans = touch_reads = last_touch_bytes = 0;
	ignored_control = 0xffff;
	reset_writes = stuck_reset = 0;
	test_f01_ctrl = 0x20;
	test_f12_ctrl28 = 0x53;
#ifndef MOCHA_TOUCH_INTEGRATION
	stub_budget = stub_bytes = 0;
#endif
	query8_size = syn_fingers = 2;
	memset(data15, 0, sizeof(data15));
	have_syn = have_mxt = hid_mode = syn_f12 = configuration_writes = 0;
	queued = consumed = pending_command = pending_reg = pending_len = 0;
	hid_reply_limit = 59;
	has_t7 = ignore_power_write = bad_write_ack = power_writes = 0;
	t100_writes = ignore_t100_write = 0;
	hid_reply_overrun = t44_reads = t5_reads = 0;
#ifdef MOCHA_TOUCH_INTEGRATION
	fixture_packet_reset();
#endif
}

static void setup_syn(int f12)
{
	const unsigned char f01[] = { 0x10, 0x18, 0x20, 0x30, 1, 1 };
	const unsigned char touch[] = { 0x40, 0x48, 0x50, 0x60, 1, f12 ? 0x12 : 0x11 };
	have_syn = 1; syn_f12 = f12;
	memcpy(syn + 0xe9, f01, 6); memcpy(syn + 0xe3, touch, 6);
	syn[0x10] = 1;
	syn[0x20] = 0x25; /* asleep, with unrelated F01 control bits set */
	syn[0x21] = 0x40;
	syn[0x30] = 0x80; /* unconfigured after hardware reset */
	if (!f12) {
		syn[0x41] = 1;
		syn[0x56] = 0xff; syn[0x57] = 5;
		syn[0x58] = 0xff; syn[0x59] = 7;
	}
}

static unsigned int crc24(const unsigned char *p, unsigned int len)
{
	unsigned int crc = 0, i;
	for (i = 0; i < len; i += 2) {
		unsigned int word = p[i];
		if (i + 1 < len) word |= (unsigned int)p[i + 1] << 8;
		crc = (crc << 1) ^ word;
		if (crc & 0x1000000) crc ^= 0x80001b;
	}
	return crc & 0xffffff;
}

static void update_mxt_crc(void)
{
	unsigned int end = 7U + 6U * mxt[6];
	unsigned int crc = crc24(mxt, end);
	mxt[end] = crc; mxt[end + 1] = crc >> 8; mxt[end + 2] = crc >> 16;
}

static void setup_mxt(int t9, int hid)
{
	const unsigned char header[] = { 0xa4, 0x04, 0x10, 0xaa, 24, 32, 3 };
	const unsigned char t44[] = { 44, 0xff, 0, 0, 0, 0 };
	const unsigned char t5[] = { 5, 0, 1, 8, 0, 0 };
	unsigned char touch[] = { t9 ? 9 : 100, 0, 2, t9 ? 21 : 25, 0, t9 ? 2 : 4 };
	have_mxt = 1; hid_mode = hid;
	memcpy(mxt, header, 7); memcpy(mxt + 7, t44, 6);
	memcpy(mxt + 13, t5, 6); memcpy(mxt + 19, touch, 6);
	update_mxt_crc();
	if (t9) {
		mxt[0x212] = 0xff; mxt[0x213] = 5;
		mxt[0x214] = 0xff; mxt[0x215] = 7;
	} else {
		mxt[0x20d] = 0xff; mxt[0x20e] = 5;
		mxt[0x218] = 0xff; mxt[0x219] = 7;
	}
}

static void add_mxt_power(void)
{
	const unsigned char t7[] = { 7, POWER_REG & 0xff, POWER_REG >> 8, 4, 0, 0 };
	memcpy(mxt + 7 + 6 * mxt[6]++, t7, sizeof(t7));
	update_mxt_crc();
	has_t7 = 1;
}

static void fixture_mxt_write(unsigned int reg, unsigned char value)
{
	if (reg == T100_REG) {
		assert(mxt[reg] == 0x8d && value == 0x8f && !t100_writes && !power_writes);
		++t100_writes;
		if (!ignore_t100_write) mxt[reg] = value;
		return;
	}
	assert(has_t7 && reg >= POWER_REG && reg < POWER_REG + 3 && power_writes < 3);
	power_offset[power_writes++] = reg - POWER_REG;
	if (!ignore_power_write) mxt[reg] = value;
}

int fixture_transfer(unsigned char address, const unsigned char *w, unsigned nw,
		     unsigned char *r, unsigned nr, int runtime)
{
	unsigned int reg;
	if (runtime && address != sealed) return -1;
	if (address == 0x20) {
		if (!have_syn) return -1;
		if (nw == 2 && !nr && w[0] == 0xff) { page = w[1]; return 0; }
		if (nw == 2 && !nr) {
			reg = page * 256U + w[0];
			if (runtime) {
				assert(reg == test_f01_ctrl || reg == test_f01_ctrl + 1 ||
				       reg == test_f01_ctrl + 2 || (syn_f12 && reg == test_f12_ctrl28));
				assert(reset_writes < sizeof(reset_log) / sizeof(reset_log[0]));
				reset_log[reset_writes++] = reg;
			}
			++configuration_writes;
			if (reg == ignored_control) return 0;
			syn[reg] = w[1];
			if (!stuck_reset && reg == test_f01_ctrl && (w[1] & 0x83) == 0x80) syn[0x30] &= ~0x80;
			return 0;
		}
		if (nw != 1 || !nr || page * 256U + w[0] + nr > sizeof(syn)) return -1;
		reg = page * 256U + w[0];
		if (reg == 0xe9 && nr == 6) ++pdt_scans;
		if (boot_delay_ms < crc_busy_ms) {
			if (reg == 0xe3 && nr == 6) { memset(r, 0, nr); return 0; }
			if (reg == 0x30 && nr == 1) { *r = 0x86; return 0; }
		}
		if (reg == 0x30) {
			memcpy(r, syn + reg, nr);
			if (nr > 1) memset(syn + reg + 1, 0, nr - 1); /* read-to-clear */
			return 0;
		}
		/* RMI function registers have structured query/control subregisters. */
		if (syn_f12 && reg == 0x45 && nr == 5) {
			const unsigned char q[] = { 0, 1, 1, 0x80, 0x10 };
			memcpy(r, q, 5); return 0;
		}
		if (syn_f12 && reg == 0x47 && nr == 1) { *r = query8_size; return 0; }
		if (syn_f12 && reg == 0x48 && nr <= query8_size && nr <= 3) {
			const unsigned char q[] = { 0, 2, 0x80 };
			memcpy(r, q, nr); return 0;
		}
		if (syn_f12 && reg == 0x52 && nr == 2) { r[0] = 1; r[1] = syn_fingers; return 0; }
		if (syn_f12 && reg == 0x51 && nr == 4) {
			const unsigned char max[] = { 0xff, 5, 0xff, 7 };
			memcpy(r, max, 4); return 0;
		}
		if (runtime && syn_f12 && query8_size >= 3 && reg == 0x61) {
			assert(nr == (syn_fingers + 7) / 8U);
			memcpy(r, data15, nr); return 0;
		}
		if (runtime && reg == 0x60) { ++touch_reads; last_touch_bytes = nr; }
		memcpy(r, syn + reg, nr); return 0;
	}
	if (address != 0x4a || !have_mxt) return -1;
	if (hid_mode && nw == 2 && nr == 30 && !w[0] && !w[1]) {
		memset(r, 0, nr); r[10] = 64; r[12] = 0x22;
		r[20] = 0xeb; r[21] = 3; r[22] = 0x4f; r[23] = 0x21;
		return 0;
	}
	if (hid_mode && nw == 11 && !nr) {
		assert(!runtime && w[0] == 0x22 && !w[1] && w[2] == 9 && !w[3]);
		assert(w[4] == 6 && w[5] == 0x51 && w[6] == 3 && !w[7]);
		fixture_mxt_write(w[8] | (w[9] << 8), w[10]);
		pending_command = 4;
		return 0;
	}
	if (hid_mode && nw == 10 && !nr) {
		assert(w[0] == 0x22 && w[4] == 6);
		pending_command = w[5]; pending_len = w[7]; pending_reg = w[8] | (w[9] << 8);
		return 0;
	}
	if (hid_mode && !nw && nr == 64) {
		memset(r, 0, nr);
		if (!runtime && pending_command == 0x51) {
			unsigned int count = pending_len < hid_reply_limit ? pending_len : hid_reply_limit;
			r[2] = 6; r[4] = hid_reply_overrun ? pending_len + 1 : count;
			memcpy(r + 5, mxt + pending_reg, count);
			pending_command = 0; return 0;
		}
		if (!runtime && pending_command == 4) {
			r[2] = 6; r[3] = bad_write_ack ? 0x41 : 4;
			pending_command = 0;
			return 0;
		}
		if (!runtime && pending_command == 0x88) {
			r[2] = 6; r[3] = 0x88; pending_command = 0; return 0;
		}
		if (runtime && consumed < queued) {
			r[3] = 0xfa; memcpy(r + 5, messages[consumed++], 8); return 0;
		}
		return -1;
	}
	if (!hid_mode && nw == 3 && !nr && !runtime) {
		fixture_mxt_write(w[0] | (w[1] << 8), w[2]);
		return 0;
	}
	if (nw != 2 || !nr) return -1;
	reg = w[0] | (w[1] << 8);
	if (runtime && reg == 0xff && nr == 9) {
		++t44_reads;
		memset(r, 0, nr); r[0] = queued - consumed;
		if (consumed < queued) memcpy(r + 1, messages[consumed++], 8);
		return 0;
	}
	if (runtime && reg == 0x100 && nr == 8) {
		++t5_reads;
		memset(r, 0, nr);
		if (consumed < queued) memcpy(r, messages[consumed++], 8);
		else r[0] = 0xff;
		return 0;
	}
	if (reg + nr > sizeof(mxt)) return -1;
	memcpy(r, mxt + reg, nr); return 0;
}

int mocha_touch_boot_xfer(void *ctx, unsigned char a, const unsigned char *w,
			  unsigned nw, unsigned char *r, unsigned nr)
{
	assert(!ctx && !sealed);
#ifdef MOCHA_TOUCH_INTEGRATION
	return mt_transfer(a, w, nw, r, nr, 1);
#else
	return fixture_transfer(a, w, nw, r, nr, 0);
#endif
}
int fixture_irq(void)
{
	return has_t7 && (!mxt[POWER_REG] || !mxt[POWER_REG + 1]) ? 0 : irq;
}
#ifndef MOCHA_TOUCH_INTEGRATION
int mocha_touch_xfer(void *ctx, unsigned char a, const unsigned char *w,
		     unsigned nw, unsigned char *r, unsigned nr)
{
	assert(!ctx);
	return fixture_transfer(a, w, nw, r, nr, 1);
}
int mocha_touch_irq(void) { return fixture_irq(); }

/* Decoder-only build. The integration build tests the actual packet policy. */
int mocha_touch_boot_rmi_controls(unsigned short f01, unsigned short f12,
				 const unsigned char *mask, unsigned int bytes)
{
	assert(!sealed && !stub_bytes && bytes && bytes <= sizeof(stub_mask));
	stub_f01 = f01; stub_f12 = f12; stub_bytes = bytes; stub_budget = 2;
	memcpy(stub_mask, mask, bytes);
	return 0;
}
static int stub_restore(unsigned short reg, unsigned char mask, unsigned char bits, int force)
{
	unsigned char command[] = { reg, 0 }, value;
	page = reg >> 8;
	if (fixture_transfer(0x20, command, 1, &value, 1, 1)) return -1;
	if (!force && (value & mask) == bits) return 0;
	command[1] = (value & ~mask) | bits;
	return fixture_transfer(0x20, command, 2, NULL, 0, 1) ||
	       fixture_transfer(0x20, command, 1, &value, 1, 1) || (value & mask) != bits;
}
int mocha_touch_rmi_recover(void)
{
	unsigned int i;
	if (sealed != 0x20 || !stub_budget) return -1;
	--stub_budget;
	if (stub_f12 && stub_restore(stub_f12, 0xff, 0xff, 0)) return -1;
	for (i = 0; i < stub_bytes; ++i)
		if (stub_mask[i] && stub_restore(stub_f01 + 1 + i, stub_mask[i], stub_mask[i], 0)) return -1;
	return stub_restore(stub_f01, 0x83, 0x80, 1);
}
#endif
int mocha_touch_platform_seal(unsigned char a)
{
#ifdef MOCHA_TOUCH_INTEGRATION
	assert(mt_idle() == 0);
	mocha_touch_hw.sealed_addr = a;
#endif
	sealed = a;
	return 0;
}

#ifdef MOCHA_TOUCH_REPORT_CHAIN
/* For the host report-chain test, fill only the raw device registers/FIFO. */
void fixture_prepare_gesture(int s7040, int hid)
{
	reset_fixture();
	if (s7040) {
		setup_syn(1);
		return;
	}
	setup_mxt(0, hid);
	add_mxt_power(); /* The board starts with T7 in deep sleep. */
	if (hid) {
		/* LENS 1066T: SWITCHXY swaps XRANGE=1535 and YRANGE=2047. */
		mxt[1] = 0x0b; mxt[0x201] = 0x20;
		update_mxt_crc();
		hid_reply_limit = 3;
	} else {
		/* LENS 1664T: XRANGE=2047, YRANGE=1535, no SWITCHXY. */
		mxt[0x20e] = 7; mxt[0x219] = 5;
	}
}

void fixture_gesture_edge(unsigned int edge)
{
	/* F12 object type, little-endian x/y, pressure and widths. */
	static const unsigned char f12[][8] = {
		{1, 0x80, 0x01, 0xff, 0x07, 32, 5, 4},
		{1, 0xff, 0x05, 0x00, 0x02, 40, 6, 5},
		{0},
	};
	/* T100 report ID, finger status/event, little-endian x/y. */
	static const unsigned char t100[][8] = {
		{3, 0x94, 0x01, 0x02, 0xff, 0x05},
		{3, 0x91, 0xff, 0x07, 0x80, 0x01},
		{3, 0x15},
	};

	assert(edge < 3);
	if (have_syn) {
		syn[0x31] = 2; /* F01 interrupt status marks the F12 function. */
		memcpy(syn + 0x60, f12[edge], sizeof(f12[edge]));
		irq = 1;
	} else {
		if (edge == 0) {
			memcpy(messages, t100, sizeof(t100));
			queued = 3;
		}
		/* Native T44 announced all three; subsequent T5 reads see CHG high. */
		irq = hid_mode || edge == 0;
	}
}
#else
static void test_syn(int f12)
{
	struct mocha_touch_sample s;
	reset_fixture(); setup_syn(f12);
	assert(mocha_touch_decoder_init() == 0 && sealed == 0x20);
	assert(syn[0x20] == 0xa4 && syn[0x21] == 0x42);
	if (f12) assert(syn[0x53] == 0xff);
	irq = 1;
	if (f12) {
		syn[0x60] = 1; syn[0x61] = 0x26; syn[0x62] = 1;
		syn[0x63] = 0x45; syn[0x64] = 3;
	} else {
		syn[0x60] = 1; syn[0x61] = 0x12; syn[0x62] = 0x34; syn[0x63] = 0x56;
	}
	syn[0x31] = 1; /* F01-only attention, with stale 2-D data in the chip. */
	assert(mocha_touch_poll(&s) == 0 && !touch_reads);
	syn[0x31] = 2;
	assert(mocha_touch_poll(&s) == 1 && s.source == 1 && s.down);
	assert(s.x == 0x126 && s.y == 0x345 && s.max_x == 1535 && s.max_y == 2047);
	assert(mocha_touch_poll(&s) == 0);
	if (f12) {
		syn[0x68] = 1; syn[0x69] = 0x27; syn[0x6a] = 1;
		syn[0x6b] = 0x46; syn[0x6c] = 3;
	} else {
		syn[0x60] = 5; syn[0x66] = 0x12; syn[0x67] = 0x34; syn[0x68] = 0x67;
	}
	syn[0x31] = 2;
	assert(mocha_touch_poll(&s) == 0);
	syn[0x60] = f12 ? 0 : 4;
	syn[0x31] = 2;
	assert(mocha_touch_poll(&s) == 1 && !s.down);
	irq = 0;
	assert(mocha_touch_poll(&s) == 1 && s.down && s.x == 0x127 && s.y == 0x346);
	assert(mocha_touch_poll(&s) == 0);
	irq = 1;
	syn[0x31] = 2;
	if (f12) syn[0x68] = 0;
	else syn[0x60] = 0;
	assert(mocha_touch_poll(&s) == 1 && !s.down);
}

static void reset_syn_controls(unsigned status)
{
	syn[0x20] = 0x39; syn[0x21] = 0x40; syn[0x53] = 0;
	syn[0x30] = status; syn[0x31] = 1; irq = 1;
}

static void test_syn_reset(void)
{
	const unsigned char bad[] = {0x02, 0x40, 0x82, 0x86, 0x90, 0xc0, 0xc1};
	struct mocha_touch_sample sample;
	int f12, down;
	unsigned i;
	for (f12 = 0; f12 <= 1; ++f12) for (down = 0; down <= 1; ++down) {
		reset_fixture(); setup_syn(f12);
		assert(!mocha_touch_decoder_init() && sealed == 0x20);
		for (i = 0; i < sizeof(bad); ++i) {
			syn[0x30] = bad[i]; syn[0x31] = 2; irq = 1;
			assert(mocha_touch_poll(&sample) < 0 && !touch_reads && !reset_writes);
		}
		syn[0x30] = 0; syn[0x60] = 1; syn[0x61] = 32;
		if (down) {
			syn[0x31] = 2;
			assert(mocha_touch_poll(&sample) == 1 && sample.down);
		}
		reset_syn_controls(0x80 + down);
		assert(mocha_touch_poll(&sample) == down);
		if (down) assert(!sample.down);
		assert(syn[0x20] == 0xb8 && syn[0x21] == 0x42 && syn[0x30] == down);
		assert(!f12 || syn[0x53] == 0xff);
		assert(reset_writes == (unsigned)(2 + f12) && reset_log[reset_writes - 1] == 0x20);
		assert(!mocha_touch_poll(&sample));
		syn[0x31] = 2; assert(mocha_touch_poll(&sample) == 1 && sample.down);
		syn[0x31] = 2; ++syn[0x61]; assert(mocha_touch_poll(&sample) == 1 && sample.down);
		syn[0x31] = 2; syn[0x60] = 0; assert(mocha_touch_poll(&sample) == 1 && !sample.down);
		assert(!mocha_touch_poll(&sample));
		reset_syn_controls(0x81); assert(!mocha_touch_poll(&sample));
		reset_syn_controls(0x81); assert(mocha_touch_poll(&sample) < 0);
		for (i = 0; i < 5; ++i) assert(mocha_touch_poll(&sample) < 0);
		assert(reset_writes == 2U * (2 + f12));
	}
	for (i = 0; i < 2; ++i) {
		reset_fixture(); setup_syn(1); assert(!mocha_touch_decoder_init());
		irq = 1; syn[0x31] = 2; syn[0x60] = 1;
		assert(mocha_touch_poll(&sample) == 1 && sample.down);
		reset_syn_controls(0x81);
		if (i) stuck_reset = 1; else ignored_control = 0x53;
		assert(mocha_touch_poll(&sample) == 1 && !sample.down);
		assert(mocha_touch_poll(&sample) < 0 && reset_writes == (i ? 3 : 1));
	}
}

#ifdef MOCHA_TOUCH_INTEGRATION
static void test_rmi_transport_plan(void)
{
	const unsigned char masks[] = {0, 0x80};
	const unsigned char command[] = {0x20, 0xff};
	reset_fixture(); setup_syn(1);
	test_f01_ctrl = 0x120; test_f12_ctrl28 = 0x253;
	assert(mocha_touch_rmi_recover() < 0);
	assert(mocha_touch_boot_rmi_controls(0x1fd, 0, masks, 2) < 0);
	assert(mocha_touch_boot_rmi_controls(0x120, 0x121, masks, 2) < 0);
	assert(mocha_touch_boot_rmi_controls(0x120, 0x2ff, masks, 2) < 0);
	assert(!mocha_touch_boot_rmi_controls(0x120, 0x253, masks, 2));
	assert(!mocha_touch_platform_seal(0x20));
	assert(mocha_touch_boot_rmi_controls(0x220, 0, masks, 2) < 0);
	syn[0x120] = 0x39; syn[0x122] = 0x40; page = 9;
	assert(!mocha_touch_rmi_recover());
	assert(reset_writes == 3 && reset_log[0] == 0x253 && reset_log[1] == 0x122 && reset_log[2] == 0x120);
	assert(syn[0x253] == 0xff && syn[0x122] == 0xc0 && syn[0x120] == 0xb8);
	assert(syn[0x20] == 0x25 && syn[0x53] == 0 && syn[0x121] == 0);
	assert(mocha_touch_xfer(0, 0x20, command, 2, 0, 0) < 0 && reset_writes == 3);
	reset_fixture(); setup_mxt(0, 0); assert(!mocha_touch_decoder_init());
	assert(mocha_touch_rmi_recover() < 0 && !reset_writes);
}
#endif

static void test_syn_cold_probe(void)
{
	static const unsigned char controls[] = { 0x20, 0x21, 0x53 };
	struct mocha_touch_probe probe;
	unsigned i;

	reset_fixture(); setup_syn(1); crc_busy_ms = 60;
	assert(!mocha_touch_decoder_init() && boot_delay_ms == 60 && pdt_scans == 2);
	mocha_touch_decoder_evidence(&probe);
	assert(probe.rmi_result == 1 && probe.mxt_result < 0 && probe.mode == 2);
	assert(probe.rmi_evidence == 0x1d && !probe.mxt_evidence);

	reset_fixture(); setup_syn(1); crc_busy_ms = 120;
	assert(mocha_touch_decoder_init() < 0 && boot_delay_ms == 100 && pdt_scans == 1);
	mocha_touch_decoder_evidence(&probe);
	assert(probe.rmi_result < 0 && probe.rmi_evidence == 9 && !probe.mode);
	assert(!sealed && !configuration_writes);

	reset_fixture(); setup_syn(0); syn[0x30] = 0x40;
	assert(mocha_touch_decoder_init() < 0 && !sealed && !configuration_writes);
	mocha_touch_decoder_evidence(&probe);
	assert(probe.rmi_evidence == 0x0b && probe.rmi_result < 0);

	for (i = 0; i < sizeof(controls); ++i) {
		reset_fixture(); setup_syn(1); ignored_control = controls[i];
		assert(mocha_touch_decoder_init() < 0 && !sealed);
		mocha_touch_decoder_evidence(&probe);
		/* Identity survives a later failure while enabling the matched source. */
		assert(probe.rmi_result == 1 && probe.mode == 2 && probe.rmi_evidence == 0x1d);
	}
	reset_fixture(); setup_syn(0); setup_mxt(0, 0);
	assert(mocha_touch_decoder_init() < 0 && !sealed && !configuration_writes);
	mocha_touch_decoder_evidence(&probe);
	assert(probe.rmi_result == 1 && probe.mxt_result == 1 && !probe.mode);
}

static void test_syn_data15(void)
{
	const unsigned char f34[] = { 0x90, 0x94, 0x98, 0x9c, 6, 0x34 };
	struct mocha_touch_sample sample;
	unsigned char *last;

	reset_fixture(); setup_syn(1);
	query8_size = 7; syn_fingers = 10;
	/* F01 claims bit 0, F34 bits 1..6, then F12 straddles two bytes. */
	memcpy(syn + 0xdd, syn + 0xe3, 6);
	syn[0xdd + 4] = 2;
	memcpy(syn + 0xe3, f34, 6);
	assert(!mocha_touch_decoder_init() && sealed == 0x20);
	assert(syn[0x21] == 0xc0 && syn[0x22] == 1);
	last = syn + 0x60 + 9 * 8;
	last[0] = 1; last[1] = 32; last[3] = 64;
	irq = 1; syn[0x32] = 1;
	assert(!mocha_touch_poll(&sample) && !touch_reads);
	data15[1] = 2; syn[0x32] = 1;
	assert(mocha_touch_poll(&sample) == 1 && sample.down && sample.x == 32 && sample.y == 64);
	assert(last_touch_bytes == 80 && touch_reads == 1);
	data15[1] = 0; last[1] = 48; syn[0x31] = 0x80;
	assert(mocha_touch_poll(&sample) == 1 && sample.down && sample.x == 48);
	last[0] = 0; syn[0x32] = 1;
	assert(mocha_touch_poll(&sample) == 1 && !sample.down && sample.x == 48);
	data15[0] = 1; syn[0x60] = 1; syn[0x31] = 0x80;
	assert(mocha_touch_poll(&sample) == 1 && sample.down && last_touch_bytes == 8);
	/* Reset invalidates all fingers, including any saved Data15 high slots. */
	syn[0x20] = 0x31; syn[0x21] = 0x20; syn[0x22] = 0x40; syn[0x53] = 0;
	syn[0x30] = 0x80; syn[0x32] = 1;
	assert(mocha_touch_poll(&sample) == 1 && !sample.down);
	assert(syn[0x20] == 0xb0 && syn[0x21] == 0xa0 && syn[0x22] == 0x41);
	assert(reset_writes == 4 && reset_log[0] == 0x53 && reset_log[1] == 0x21 &&
	       reset_log[2] == 0x22 && reset_log[3] == 0x20);
	assert(!mocha_touch_poll(&sample));
}

static void test_mxt(int t9, int hid)
{
	struct mocha_touch_sample s;
	unsigned char id = t9 ? 1 : 3;
	reset_fixture(); setup_mxt(t9, hid);
	assert(mocha_touch_decoder_init() == 0 && sealed == 0x4a);
	messages[0][0] = id; messages[0][1] = 0x80;
	if (t9) {
		messages[0][2] = 0x12; messages[0][3] = 0x34; messages[0][4] = 0x65;
	} else {
		messages[0][2] = 0x26; messages[0][3] = 1;
		messages[0][4] = 0x45; messages[0][5] = 3;
	}
	messages[1][0] = id; messages[1][1] = 0;
	queued = 2; irq = 1;
	assert(mocha_touch_poll(&s) == 1 && s.source == 2 && s.down);
	assert(s.x == 0x126 && s.y == 0x345 && s.max_x == 1535 && s.max_y == 2047);
	assert(mocha_touch_poll(&s) == 1 && s.source == 2 && !s.down);
	assert(s.x == 0x126 && s.y == 0x345 && s.max_x == 1535 && s.max_y == 2047);
}

static void test_mxt_edges(int t9, int hid, int without_t44)
{
	struct mocha_touch_sample sample;
	unsigned char first_id = t9 ? 1 : 3;

	reset_fixture();
	setup_mxt(t9, hid);
	if (without_t44) {
		mxt[7] = 6;
		update_mxt_crc();
	}
	assert(mocha_touch_decoder_init() == 0 && sealed == 0x4a);
	memset(messages, 0, sizeof(messages));
	messages[0][0] = first_id; messages[0][1] = 0x80;
	messages[1][0] = first_id + 1; messages[1][1] = 0x80;
	if (t9) {
		messages[0][2] = messages[1][2] = 0x12;
		messages[0][3] = messages[1][3] = 0x34;
		messages[0][4] = 0x65; messages[1][4] = 0x76;
	} else {
		messages[0][2] = 0x26; messages[1][2] = 0x27;
		messages[0][3] = messages[1][3] = 1;
		messages[0][4] = 0x45; messages[1][4] = 0x46;
		messages[0][5] = messages[1][5] = 3;
	}
	messages[2][0] = first_id;
	if (t9) {
		memcpy(messages[3], messages[1], sizeof(messages[3]));
		messages[3][1] = 0xa0;
		messages[4][0] = first_id + 1;
		queued = 5;
	} else {
		messages[3][0] = 1;
		messages[3][1] = 0x40;
		queued = 4;
	}
	irq = 1;
	assert(mocha_touch_poll(&sample) == 1 && sample.down && sample.x == 0x126);
	assert(mocha_touch_poll(&sample) == 0);
	assert(mocha_touch_poll(&sample) == 1 && !sample.down);
	irq = 0;
	assert(mocha_touch_poll(&sample) == 1 && sample.down &&
	       sample.x == 0x127 && sample.y == 0x346);
	irq = 1;
	assert(mocha_touch_poll(&sample) == 1 && !sample.down);
	if (t9) {
		irq = 0;
		assert(mocha_touch_poll(&sample) == 1 && sample.down);
		irq = 1;
		assert(mocha_touch_poll(&sample) == 1 && !sample.down);
	}
	irq = 0;
	assert(mocha_touch_poll(&sample) == 0);
}

/* Mocha LENS 1664T T100 config has XRANGE=2047, YRANGE=1535, CFG1=0.
 * A T100 status message can precede both edges in one T44 count. */
static void test_mxt_t44_batch(void)
{
	struct mocha_touch_sample s;

	reset_fixture(); setup_mxt(0, 0);
	mxt[0x20e] = 7; mxt[0x219] = 5;
	assert(mocha_touch_decoder_init() == 0 && sealed == 0x4a);
	messages[0][0] = 1;
	messages[1][0] = 3; messages[1][1] = 0x80;
	messages[1][2] = 0xff; messages[1][3] = 7;
	messages[1][4] = 0xff; messages[1][5] = 5;
	messages[2][0] = 3;
	queued = 3; irq = 1;
	assert(mocha_touch_poll(&s) == 0 && t44_reads == 1 && !t5_reads);
	irq = 0;
	assert(mocha_touch_poll(&s) == 1 && s.source == 2 && s.down);
	assert(s.x == 1535 && s.y == 2047 && s.max_x == 1535 && s.max_y == 2047);
	assert(mocha_touch_poll(&s) == 1 && !s.down && s.x == 1535 && s.y == 2047);
	assert(mocha_touch_poll(&s) == 0 && t44_reads == 1 && t5_reads == 2);

	/* An invalid end marker clears the count, even if T44 advertised more. */
	messages[3][0] = 0xff;
	memcpy(messages[4], messages[1], sizeof(messages[4]));
	queued = 5; irq = 1;
	assert(mocha_touch_poll(&s) == 0 && t44_reads == 2);
	irq = 0;
	assert(mocha_touch_poll(&s) == 0 && t5_reads == 2);
	irq = 1;
	assert(mocha_touch_poll(&s) == 1 && s.down && t44_reads == 3);
}

/* Mocha LENS 1066T T100 config has XRANGE=1535, YRANGE=2047, SWITCHXY=1. */
static void test_mxt_hid_short_reads(void)
{
	struct mocha_touch_sample s;

	reset_fixture(); setup_mxt(0, 1);
	mxt[1] = 0x0b; mxt[0x201] = 0x20;
	update_mxt_crc();
	hid_reply_limit = 3;
	assert(mocha_touch_decoder_init() == 0 && sealed == 0x4a);
	messages[0][0] = 3; messages[0][1] = 0x80;
	messages[0][2] = 0xff; messages[0][3] = 7;
	messages[0][4] = 0xff; messages[0][5] = 5;
	queued = 1; irq = 1;
	assert(mocha_touch_poll(&s) == 1 && s.source == 2 && s.down);
	assert(s.x == 1535 && s.y == 2047 && s.max_x == 1535 && s.max_y == 2047);

	reset_fixture(); setup_mxt(0, 1); hid_reply_limit = 0;
	assert(mocha_touch_decoder_init() < 0 && !sealed);
	reset_fixture(); setup_mxt(0, 1); hid_reply_overrun = 1;
	assert(mocha_touch_decoder_init() < 0 && !sealed);
}

/* A scanning T7 does not itself enable contact messages. Both OEM drivers
 * use this exact T100.CTRL/T7 pair for gesture suspend. Model RPTEN at
 * the controller: only enabled reports reach the production FIFO reader. */
static void setup_mxt_gesture(int hid)
{
	reset_fixture(); setup_mxt(0, hid); add_mxt_power();
	mxt[19 + 3] = 0x36 - 1; /* Both shipped T100 profiles contain 54 bytes. */
	mxt[T100_REG + 3] = 6; mxt[T100_REG + 6] = 10;
	if (hid) {
		mxt[1] = 0x0b; mxt[2] = 0x12; mxt[T100_REG + 1] = 0x20;
	} else {
		mxt[T100_REG + 14] = 7; mxt[T100_REG + 25] = 5;
	}
	update_mxt_crc();
	mxt[T100_REG] = 0x8d;
	mxt[POWER_REG] = 120; mxt[POWER_REG + 1] = 30; mxt[POWER_REG + 2] = 10;
	mxt[POWER_REG + 3] = hid ? 0xc3 : 0x43;
}

static void model_t100_tap(void)
{
	if (!(mxt[T100_REG] & 2) || !mxt[POWER_REG] || !mxt[POWER_REG + 1]) return;
	messages[0][0] = messages[1][0] = 3;
	messages[0][1] = 0x94; messages[0][2] = 100; messages[0][4] = 200;
	messages[1][1] = 0x15; queued = 2; irq = 1;
}

static void test_mxt_gesture(int hid)
{
	struct mocha_touch_sample s;
	static const unsigned char resumed[] = {32, 255, 25};
	unsigned char overlap[] = {15, T100_REG & 0xff, T100_REG >> 8, 7, 0, 0};
	unsigned int i;
	setup_mxt_gesture(hid);
	assert(mocha_touch_decoder_init() == 0 && sealed == 0x4a);
	model_t100_tap();
	assert(mocha_touch_poll(&s) == 1 && s.down && s.source == 2);
	assert(mocha_touch_poll(&s) == 1 && !s.down);
	assert(mxt[T100_REG] == 0x8f && t100_writes == 1 && power_writes == 3);
	assert(!memcmp(mxt + POWER_REG, resumed, sizeof(resumed)));
	assert(mxt[POWER_REG + 3] == (hid ? 0xc3 : 0x43));
	for (i = 0; i < 3; ++i) assert(power_offset[i] == i);

	setup_mxt_gesture(hid); mxt[T100_REG] = 0x8f;
	assert(!mocha_touch_decoder_init() && !t100_writes && !power_writes);
	setup_mxt_gesture(hid); mxt[POWER_REG + 1] = 31;
	assert(!mocha_touch_decoder_init() && !t100_writes && !power_writes);
	setup_mxt_gesture(hid); mxt[T100_REG] = 0x0d;
	assert(!mocha_touch_decoder_init() && !t100_writes && !power_writes);
	setup_mxt_gesture(hid); mxt[31] ^= 1;
	assert(mocha_touch_decoder_init() < 0 && !sealed && !t100_writes && !power_writes);
	setup_mxt_gesture(hid); setup_syn(0);
	assert(mocha_touch_decoder_init() < 0 && !sealed && !t100_writes && !power_writes);
	setup_mxt_gesture(hid);
	memcpy(mxt + 7 + 6 * mxt[6]++, overlap, sizeof(overlap)); update_mxt_crc();
	assert(mocha_touch_decoder_init() < 0 && !sealed && !t100_writes && !power_writes);
	setup_mxt_gesture(hid);
	overlap[1] = (POWER_REG + 2) & 0xff; overlap[2] = (POWER_REG + 2) >> 8;
	memcpy(mxt + 7 + 6 * mxt[6]++, overlap, sizeof(overlap)); update_mxt_crc();
	assert(mocha_touch_decoder_init() < 0 && !sealed && !t100_writes && !power_writes);
	setup_mxt_gesture(hid); mxt[19 + 4] = 1; update_mxt_crc();
	assert(!mocha_touch_decoder_init() && !t100_writes && !power_writes);
	setup_mxt_gesture(hid); ignore_t100_write = 1;
	assert(mocha_touch_decoder_init() < 0 && !sealed && t100_writes == 1 && !power_writes);
	setup_mxt_gesture(hid); ignore_power_write = 1;
	assert(mocha_touch_decoder_init() < 0 && !sealed && t100_writes == 1);
	if (hid) {
		setup_mxt_gesture(hid); bad_write_ack = 1;
		assert(mocha_touch_decoder_init() < 0 && !sealed && t100_writes == 1 && !power_writes);
	}
}

static void test_mxt_power(int hid)
{
	struct mocha_touch_probe probe;
	struct mocha_touch_sample s;

	reset_fixture(); setup_mxt(0, hid); add_mxt_power();
	irq = 1;
	assert(!fixture_irq());
	assert(mocha_touch_decoder_init() == 0 && sealed == 0x4a && fixture_irq());
	assert(power_writes == 3 && power_offset[0] == 2 && power_offset[1] == 1 && power_offset[2] == 0);
	assert(mxt[POWER_REG] == 0x20 && mxt[POWER_REG + 1] == 9 && mxt[POWER_REG + 2] == 0x19);
	mocha_touch_decoder_evidence(&probe);
	assert((probe.mxt_evidence & 0x388) == 0x388);
	messages[0][0] = 3; messages[0][1] = 0x94; messages[1][0] = 3; messages[1][1] = 0x15;
	queued = 2;
	assert(mocha_touch_poll(&s) == 1 && s.down);
	assert(mocha_touch_poll(&s) == 1 && !s.down);

	reset_fixture(); setup_mxt(0, hid); add_mxt_power();
	mxt[POWER_REG] = 41; mxt[POWER_REG + 1] = 12; /* A zero timeout is valid while scanning. */
	assert(mocha_touch_decoder_init() == 0 && !power_writes && !mxt[POWER_REG + 2]);
	mocha_touch_decoder_evidence(&probe);
	assert((probe.mxt_evidence & 0x380) == 0x280);
	reset_fixture(); setup_mxt(0, hid); add_mxt_power();
	mxt[POWER_REG + 1] = 11; mxt[POWER_REG + 2] = 35;
	assert(mocha_touch_decoder_init() == 0 && power_writes == 1 && power_offset[0] == 0);
	assert(mxt[POWER_REG + 1] == 11 && mxt[POWER_REG + 2] == 35);

	reset_fixture(); setup_mxt(0, hid); add_mxt_power(); ignore_power_write = 1;
	assert(mocha_touch_decoder_init() < 0 && !sealed);
	mocha_touch_decoder_evidence(&probe);
	assert((probe.mxt_evidence & 0x380) == 0x180);
	reset_fixture(); setup_mxt(0, hid); add_mxt_power(); mxt[31] ^= 1;
	assert(mocha_touch_decoder_init() < 0 && !power_writes && !sealed);
	reset_fixture(); setup_mxt(0, hid); add_mxt_power(); setup_syn(0);
	assert(mocha_touch_decoder_init() < 0 && !power_writes && !sealed);
	if (hid) {
		reset_fixture(); setup_mxt(0, hid); add_mxt_power(); bad_write_ack = 1;
		assert(mocha_touch_decoder_init() < 0 && !sealed && power_writes == 1);
	}
}

static void test_rejections(void)
{
	reset_fixture(); setup_mxt(0, 0); mxt[25] ^= 1;
	assert(mocha_touch_decoder_init() < 0 && !sealed && !configuration_writes);
	reset_fixture(); setup_syn(0); setup_mxt(0, 0);
	assert(mocha_touch_decoder_init() < 0 && !sealed && !configuration_writes);
	reset_fixture(); setup_syn(0); syn[0x10] = 2;
	assert(mocha_touch_decoder_init() < 0 && !sealed && !configuration_writes);
}

int main(void)
{
	test_syn(0); test_syn(1);
	test_syn_cold_probe(); test_syn_data15(); test_syn_reset();
#ifdef MOCHA_TOUCH_INTEGRATION
	test_rmi_transport_plan();
#endif
	test_mxt(0, 0); test_mxt(1, 0); test_mxt(0, 1); test_mxt(1, 1);
	test_mxt_edges(0, 0, 0); test_mxt_edges(1, 0, 0);
	test_mxt_edges(0, 1, 0); test_mxt_edges(1, 1, 0);
	test_mxt_edges(0, 0, 1); test_mxt_edges(1, 0, 1);
	test_mxt_t44_batch(); test_mxt_hid_short_reads();
	test_mxt_power(0); test_mxt_power(1);
	test_mxt_gesture(0); test_mxt_gesture(1);
	test_rejections();
	puts("touch decoder tests passed");
	return 0;
}
#endif /* MOCHA_TOUCH_REPORT_CHAIN */

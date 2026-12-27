// SPDX-License-Identifier: GPL-2.0+
/* Host model of the NS Tegra packet FIFOs. Production packet/validation code
 * is linked unchanged, replacing only register I/O and the counter. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "mocha_touch_hw.h"
#include "mocha_touch_platform.h"
#include "test_io.h"

/* K1 TRM 33.5.23/.25: raw status is separate from masked status. Keep the
 * fixture's register and bit assignments independent of the packet driver. */
enum { RAW_IRQ = 0x68, MASKED_IRQ = 0x70, ALL_DONE = 1U << 6,
       PACKET_DONE = 1U << 7, ARB_LOST = 1U << 2, W1C = 0xfcU,
       COMPLETE = 1U << 24, FIRST_ID = 1U << 16, FINAL_ID = 2U << 16 };
static unsigned car[0x70 / 4], i2c[0x74 / 4], gpio;
static struct {
	unsigned time, tx[8], count, expected, read_length, read_pos;
	unsigned accesses, clears, prequeue_reads, polls, irq_delay;
	unsigned fresh_irq, stuck_irq, acknowledged_irq, packet_status, tx_slots, extra_rx;
} bus;

static void prepare(unsigned char addr, unsigned tx_words, unsigned read_length)
{
	memset(i2c, 0, sizeof(i2c));
	memset(car, 0, sizeof(car));
	memset(&bus, 0, sizeof(bus));
	memset(&mocha_touch_hw, 0, sizeof(mocha_touch_hw));
	mocha_touch_hw.i2c = i2c;
	mocha_touch_hw.car = car;
	mocha_touch_hw.gpio = &gpio;
	mocha_touch_hw.source = 4;
	mocha_touch_hw.timeout_ticks = 60;
	mocha_touch_hw.sealed_addr = addr;
	car[MT_CAR_SOURCE / 4] = mocha_touch_hw.source;
	car[MT_CAR_ENABLE / 4] = MT_CAR_BIT;
	i2c[MT_CONFIG / 4] = MT_PACKET_CONFIG;
	i2c[MT_STATUS / 4] = MT_BUS_BUSY; /* Unrelated normal-mode status may stay set. */
	i2c[MT_CLK_DIV / 4] = MT_FAST_DIV;
	i2c[MT_PACKET_STATUS / 4] = MT_PACKET_BUSY; /* Reset-X, including after completion. */
	i2c[MT_FIFO_STATUS / 4] = MT_FIFO_EMPTY;
	i2c[RAW_IRQ / 4] = ALL_DONE | PACKET_DONE | ARB_LOST; /* Previous transaction. */
	bus.expected = tx_words;
	bus.read_length = read_length;
	bus.tx_slots = 8;
	bus.fresh_irq = ALL_DONE;
	bus.packet_status = MT_PACKET_BUSY;
	/* Expose old diagnostic state if a pre-queue failure does not reset it. */
	mocha_touch_hw.wire_queued = 1;
	mocha_touch_hw.wire_irq = 0xdeadbeefU;
}

unsigned mt_ticks(void)
{
	return bus.time++;
}

unsigned mt_read(void *base, unsigned offset)
{
	unsigned words, data = 0;

	assert(!(offset & 3U));
	if (base == car) {
		assert(offset < sizeof(car));
		return car[offset / 4];
	}
	if (base == &gpio) {
		assert(offset == 0);
		return gpio;
	}
	assert(base == i2c && offset < sizeof(i2c));
	bus.accesses++;
	if (offset == MASKED_IRQ)
		return i2c[RAW_IRQ / 4] & i2c[MT_INT_MASK / 4];
	if (!bus.count) {
		if (offset == RAW_IRQ && bus.clears)
			bus.prequeue_reads++;
		return i2c[offset / 4];
	}
	/* Both headers must precede any data/IRQ poll. Up to three RX words
	 * arrive per poll; the terminal IRQ is independent of RX availability. */
	assert(bus.count == bus.expected);
	switch (offset) {
	case MT_FIFO_STATUS:
		words = (bus.read_length - bus.read_pos + 3) / 4;
		if (!words)
			words = bus.extra_rx;
		else if (words > 3)
			words = 3;
		return (bus.tx_slots << 4) | words;
	case RAW_IRQ:
		if (bus.clears == 1 && ++bus.polls > bus.irq_delay)
			i2c[RAW_IRQ / 4] |= bus.fresh_irq;
		return i2c[RAW_IRQ / 4];
	case MT_RX_FIFO:
		assert(bus.read_pos < bus.read_length);
		for (unsigned i = 0; i < 4 && bus.read_pos < bus.read_length; i++)
			data |= (0x80U + bus.read_pos++) << (8 * i);
		return data;
	case MT_PACKET_STATUS:
		return bus.packet_status;
	case MT_STATUS:
		return i2c[MT_STATUS / 4];
	default:
		assert(!"unexpected register read during transfer");
		return 0;
	}
}

void mt_write(void *base, unsigned offset, unsigned value)
{
	assert(base == i2c);
	bus.accesses++;
	switch (offset) {
	case MT_TX_FIFO:
		/* The W1C readback must precede the first header. */
		assert(bus.clears == 1 && bus.prequeue_reads && !(i2c[RAW_IRQ / 4] & W1C));
		assert(bus.count < bus.expected && bus.count < sizeof(bus.tx) / sizeof(bus.tx[0]));
		bus.tx[bus.count++] = value;
		break;
	case RAW_IRQ:
		assert(value == W1C);
		if (bus.count) {
			assert(bus.count == bus.expected && bus.clears == 1);
			bus.acknowledged_irq = i2c[RAW_IRQ / 4];
		}
		i2c[RAW_IRQ / 4] &= ~(value & ~bus.stuck_irq);
		bus.clears++;
		break;
	default:
		assert(!"packet engine wrote a controller configuration register");
	}
}

static void check_success(void)
{
	assert(bus.count == bus.expected && bus.clears == 2 && bus.prequeue_reads);
	assert(bus.read_pos == bus.read_length && !mocha_touch_hw.offline);
	assert(mocha_touch_hw.wire_queued == 1 && mocha_touch_hw.wire_irq == bus.fresh_irq);
	assert(bus.acknowledged_irq == bus.fresh_irq && !(i2c[RAW_IRQ / 4] & W1C));
}

static void check_words(const unsigned *expected, unsigned n)
{
	check_success();
	assert(bus.count == n && !memcmp(bus.tx, expected, n * sizeof(*expected)));
}

static void check_data(const unsigned char *bytes, unsigned n)
{
	for (unsigned i = 0; i < n; i++)
		assert(bytes[i] == 0x80U + i);
}

static void test_reads(void)
{
	const unsigned char reg[] = { 0x34, 0x12 };
	const unsigned char page[] = { 0xff, 0x02 };
	unsigned char buf[MT_MAX_READ];
	/* Hard-coded words cover packet IDs, Linux controller ID 3, wire 7-bit
	 * addresses, repeated START, no premature packet IE, and LE packing. */
	const unsigned rmi[] = { 0x13010, 0, 0x10040, 0x34, 0x23010, 79, 0xa0040 };
	const unsigned mxt[] = { 0x13010, 1, 0x10094, 0x1234, 0x23010, 6, 0xa0094 };
	const unsigned raw[] = { 0x13010, 3, 0xa0094 };
	const unsigned set_page[] = { 0x13010, 1, 0x20040, 0x02ff };

	prepare(MT_ADDR_RMI, 7, sizeof(buf));
	assert(!mocha_touch_xfer(NULL, MT_ADDR_RMI, reg, 1, buf, sizeof(buf)));
	check_words(rmi, 7);
	check_data(buf, sizeof(buf));
	prepare(MT_ADDR_MXT, 7, 7);
	assert(!mocha_touch_xfer(NULL, MT_ADDR_MXT, reg, 2, buf, 7));
	check_words(mxt, 7);
	check_data(buf, 7);
	prepare(MT_ADDR_MXT, 3, 4);
	assert(!mocha_touch_xfer(NULL, MT_ADDR_MXT, NULL, 0, buf, 4));
	check_words(raw, 3);
	check_data(buf, 4);
	prepare(MT_ADDR_RMI, 4, 0);
	assert(!mocha_touch_xfer(NULL, MT_ADDR_RMI, page, 2, NULL, 0));
	check_words(set_page, 4);
}

static void test_boot_setup(void)
{
	const unsigned char rmi_control[] = { 0x28, 0xff };
	const unsigned char hid_read[] = { 0x20, 0x03, 8, 0, 6, 0x51, 2, 15, 0x34, 0x12 };
	const unsigned char hid_enable[] = { 0x20, 0x03, 4, 0, 6, 0x88, 0, 0, 0, 0 };
	const unsigned char t7_write[] = { 0x82, 0x01, 0x19 };
	const unsigned char hid_write[] = { 0x20, 0x03, 9, 0, 6, 0x51, 3, 0, 0x82, 0x01, 0x19 };
	unsigned char malformed[sizeof(hid_read)];
	const unsigned rmi[] = { 0x13010, 1, 0x20040, 0xff28 };
	const unsigned rd[] = { 0x13010, 9, 0x20094, 0x080320, 0x0f025106, 0x1234 };
	const unsigned en[] = { 0x13010, 9, 0x20094, 0x040320, 0x8806, 0 };
	const unsigned t7[] = { 0x13010, 2, 0x20094, 0x190182 };
	const unsigned wr[] = { 0x13010, 10, 0x20094, 0x090320, 0x00035106, 0x190182 };

	prepare(0, 4, 0);
	assert(!mt_transfer(MT_ADDR_RMI, rmi_control, 2, NULL, 0, 1));
	check_words(rmi, 4);
	prepare(0, 6, 0);
	assert(!mt_transfer(MT_ADDR_MXT, hid_read, 10, NULL, 0, 1));
	check_words(rd, 6);
	prepare(0, 6, 0);
	assert(!mt_transfer(MT_ADDR_MXT, hid_enable, 10, NULL, 0, 1));
	check_words(en, 6);
	prepare(0, 4, 0);
	assert(!mt_transfer(MT_ADDR_MXT, t7_write, sizeof(t7_write), NULL, 0, 1));
	check_words(t7, 4);
	prepare(0, 6, 0);
	assert(!mt_transfer(MT_ADDR_MXT, hid_write, sizeof(hid_write), NULL, 0, 1));
	check_words(wr, 6);
	prepare(MT_ADDR_RMI, 4, 0);
	assert(mocha_touch_xfer(NULL, MT_ADDR_RMI, rmi_control, 2, NULL, 0) == -EINVAL);
	prepare(MT_ADDR_MXT, 6, 0);
	assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, hid_enable, 10, NULL, 0) == -EINVAL);
	assert(!bus.accesses);
	prepare(MT_ADDR_MXT, 4, 0);
	assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, t7_write, sizeof(t7_write), NULL, 0) == -EINVAL);
	assert(!bus.accesses);
	prepare(MT_ADDR_MXT, 6, 0);
	assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, hid_write, sizeof(hid_write), NULL, 0) == -EINVAL);
	memcpy(malformed, hid_read, sizeof(hid_read));
	malformed[5] = 0x99;
	assert(mt_transfer(MT_ADDR_MXT, malformed, 10, NULL, 0, 1) == -EINVAL);
	assert(!bus.accesses);
}

static void check_failed_queue(void)
{
	assert(bus.count == bus.expected && bus.prequeue_reads && bus.clears == 1);
	assert(mocha_touch_hw.offline && mocha_touch_hw.wire_queued == 1);
	assert(mocha_touch_hw.wire_irq == bus.fresh_irq);
}

static void test_terminal_irqs(void)
{
	const unsigned char reg[] = { 1, 0 }, page[] = { 0xff, 2 };
	unsigned char buf[4];
	/* bit 7 alone must identify the completed second packet of a combined
	 * transfer. bit 6 establishes completion independently of packet status. */
	const struct { unsigned irq, packet; int rc; } combined[] = {
		{ ALL_DONE, 0, 0 },
		{ ALL_DONE | PACKET_DONE, COMPLETE | FIRST_ID, 0 },
		{ PACKET_DONE, COMPLETE | FINAL_ID, 0 },
		{ PACKET_DONE, COMPLETE | FIRST_ID, -ETIMEDOUT },
		{ PACKET_DONE, FINAL_ID, -ETIMEDOUT },
		{ PACKET_DONE, COMPLETE | (0x82U << 16), -ETIMEDOUT },
		{ 0, COMPLETE | FINAL_ID, -ETIMEDOUT },
	};
	const unsigned single[] = { ALL_DONE, PACKET_DONE, 0 };

	for (unsigned i = 0; i < sizeof(combined) / sizeof(combined[0]); i++) {
		prepare(MT_ADDR_MXT, 7, sizeof(buf));
		bus.fresh_irq = combined[i].irq;
		bus.packet_status = MT_PACKET_BUSY | combined[i].packet;
		assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, reg, 2, buf, sizeof(buf)) == combined[i].rc);
		assert(bus.read_pos == sizeof(buf));
		if (combined[i].rc)
			check_failed_queue();
		else
			check_success();
	}
	for (unsigned i = 0; i < sizeof(single) / sizeof(single[0]); i++) {
		int rc = single[i] ? 0 : -ETIMEDOUT;

		prepare(MT_ADDR_MXT, 3, sizeof(buf));
		bus.fresh_irq = single[i];
		assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, NULL, 0, buf, sizeof(buf)) == rc);
		if (rc) check_failed_queue(); else check_success();
		prepare(MT_ADDR_RMI, 4, 0);
		bus.fresh_irq = single[i];
		assert(mocha_touch_xfer(NULL, MT_ADDR_RMI, page, 2, NULL, 0) == rc);
		if (rc) check_failed_queue(); else check_success();
	}
}

static void test_irq_freshness(void)
{
	const unsigned char reg[] = { 1, 0 };
	const unsigned stale[] = { ALL_DONE, PACKET_DONE, MT_INT_NAK, ARB_LOST };
	unsigned char buf[4];

	/* A terminal/error bit surviving the pre-queue W1C belongs to the old
	 * transaction: retain that word for diagnostics without sending a header. */
	for (unsigned i = 0; i < sizeof(stale) / sizeof(stale[0]); i++) {
		prepare(MT_ADDR_MXT, 7, sizeof(buf));
		i2c[RAW_IRQ / 4] = W1C;
		bus.stuck_irq = stale[i];
		assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, reg, 2, buf, sizeof(buf)) == -EIO);
		assert(bus.clears == 1 && bus.prequeue_reads && !bus.count && !bus.polls);
		assert(!mocha_touch_hw.wire_queued && mocha_touch_hw.wire_irq == stale[i]);
	}
	/* Data-request bit 1 survives both W1Cs. Only the delayed fresh bit 6
	 * completes the transfer. The saved word must precede the second W1C. */
	prepare(MT_ADDR_MXT, 7, sizeof(buf));
	i2c[RAW_IRQ / 4] |= 2;
	bus.fresh_irq = ALL_DONE | 2;
	bus.irq_delay = 3;
	assert(!mocha_touch_xfer(NULL, MT_ADDR_MXT, reg, 2, buf, sizeof(buf)));
	check_success();
	assert(bus.polls > bus.irq_delay && i2c[RAW_IRQ / 4] == 2);
}

static void test_incomplete_fifo(void)
{
	const unsigned char reg[] = { 1, 0 };
	const unsigned terminal[] = { ALL_DONE, PACKET_DONE };
	unsigned char buf[8];

	for (unsigned i = 0; i < sizeof(terminal) / sizeof(terminal[0]); i++) {
		/* One RX word delivered from an eight-byte request, with a valid
		 * terminal IRQ already latched and a final ID/COMPLETE indication. */
		prepare(MT_ADDR_MXT, 7, 4);
		memset(buf, 0x55, sizeof(buf));
		bus.fresh_irq = terminal[i];
		bus.packet_status |= COMPLETE | FINAL_ID;
		bus.time = 0xfffffff0U;
		assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, reg, 2, buf, sizeof(buf)) == -ETIMEDOUT);
		check_failed_queue();
		check_data(buf, 4);
		for (unsigned j = 4; j < sizeof(buf); j++) assert(buf[j] == 0x55);
		assert(bus.time < 0xfffffff0U);

		/* All requested RX bytes arrived; one undrained TX slot still
		 * prevents completion. CONTROLLER_BUSY is irrelevant in both cases. */
		prepare(MT_ADDR_MXT, 7, sizeof(buf));
		bus.fresh_irq = terminal[i];
		bus.packet_status |= COMPLETE | FINAL_ID;
		bus.tx_slots = 7;
		assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, reg, 2, buf, sizeof(buf)) == -ETIMEDOUT);
		check_failed_queue();
		assert(bus.read_pos == sizeof(buf));
	}
	/* An extra word first appears after the last expected word was popped. */
	prepare(MT_ADDR_MXT, 7, sizeof(buf));
	bus.extra_rx = 1;
	assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, reg, 2, buf, sizeof(buf)) == -EIO);
	check_failed_queue();
	assert(bus.read_pos == sizeof(buf));
	prepare(MT_ADDR_MXT, 7, 0);
	bus.extra_rx = 9; /* More occupied words than physically fit. */
	assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, reg, 2, buf, 1) == -EIO);
	check_failed_queue();
}

static void test_irq_errors(void)
{
	const unsigned char reg[] = { 1, 0 };
	const struct { unsigned error; int rc; } faults[] = {
		{ MT_INT_NAK, -ENXIO }, { ARB_LOST, -EIO }, { MT_INT_NAK | ARB_LOST, -EIO },
		{ 1U << 4, -EIO }, { 1U << 5, -EIO },
	};
	unsigned char buf[4];

	for (unsigned i = 0; i < sizeof(faults) / sizeof(faults[0]); i++) {
		unsigned touched;
		prepare(MT_ADDR_MXT, 7, sizeof(buf));
		bus.fresh_irq = ALL_DONE | PACKET_DONE | faults[i].error;
		bus.packet_status |= COMPLETE | FINAL_ID;
		assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, reg, 2, buf, sizeof(buf)) == faults[i].rc);
		check_failed_queue();
		assert(!bus.read_pos); /* Check errors before consuming data. */
		touched = bus.accesses;
		assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, reg, 2, buf, sizeof(buf)) == -ENODEV);
		assert(bus.accesses == touched);
	}
}

static void test_stop_conditions(void)
{
	const unsigned char reg[] = { 1, 0 };
	unsigned char buf[MT_MAX_READ];

	prepare(MT_ADDR_MXT, 7, 80);
	assert(mocha_touch_xfer(NULL, MT_ADDR_RMI, reg, 1, buf, 1) == -ENODEV);
	assert(mocha_touch_xfer(buf, MT_ADDR_MXT, reg, 2, buf, 1) == -ENODEV);
	assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, reg, 2, buf, MT_MAX_READ + 1) == -EINVAL);
	assert(!bus.accesses);
	prepare(MT_ADDR_RMI, 7, 1);
	gpio = 0;
	assert(mocha_touch_irq() == 1);
	gpio = 1U << 7;
	assert(mocha_touch_irq() == 0);
	car[MT_CAR_ENABLE / 4] = 0;
	assert(mocha_touch_irq() == -ENODEV && !bus.accesses && mocha_touch_hw.offline);
	prepare(MT_ADDR_RMI, 7, 1);
	car[MT_CAR_SOURCE / 4] |= 1U << 29; /* not the full T124 PLLP mux */
	assert(mocha_touch_irq() == -ENODEV && !bus.accesses && mocha_touch_hw.offline);
	prepare(MT_ADDR_RMI, 7, 1);
	car[MT_CAR_SOURCE / 4]++;
	assert(mocha_touch_xfer(NULL, MT_ADDR_RMI, reg, 1, buf, 1) == -ENODEV && !bus.accesses);
	prepare(MT_ADDR_MXT, 7, 1);
	i2c[MT_FIFO_STATUS / 4] = 0x81; /* RX residue before any header was queued. */
	assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, reg, 2, buf, 1) == -EBUSY);
	assert(!bus.count && !bus.clears && mocha_touch_hw.offline);
	assert(!mocha_touch_hw.wire_queued && !mocha_touch_hw.wire_irq);
	prepare(MT_ADDR_MXT, 7, 1);
	i2c[MT_INT_MASK / 4] = PACKET_DONE;
	assert(mocha_touch_xfer(NULL, MT_ADDR_MXT, reg, 2, buf, 1) == -EIO && !bus.count);
	assert(!mocha_touch_hw.wire_queued && !mocha_touch_hw.wire_irq);
}

int main(void)
{
	test_reads();
	test_boot_setup();
	test_stop_conditions();
	test_terminal_irqs();
	test_irq_freshness();
	test_incomplete_fifo();
	test_irq_errors();
	puts("PASS packet model: single and combined headers, reset-X busy, fresh raw IRQ, final ID, byte count, FIFO and failure diagnostics");
	return 0;
}

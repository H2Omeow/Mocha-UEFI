/* Simulated Tegra MMIO for the actual platform packet engine. */
#include <assert.h>
#include <string.h>
#include "mocha_touch_hw.h"
#include "test_io.h"

int fixture_transfer(unsigned char address, const unsigned char *write_data,
                     unsigned write_size, unsigned char *read_data,
                     unsigned read_size, int runtime);
int fixture_irq(void);

static unsigned i2c_device, car_device, gpio_device;
static struct {
    unsigned tx[8], tx_count, ticks;
    unsigned char reply[MT_MAX_READ];
    unsigned reply_size, reply_offset, raw_irq;
    int processed, failed, prequeue_checked;
} packet;

void fixture_packet_reset(void)
{
    memset(&packet, 0, sizeof(packet));
    memset(&mocha_touch_hw, 0, sizeof(mocha_touch_hw));
    mocha_touch_hw.i2c = &i2c_device;
    mocha_touch_hw.car = &car_device;
    mocha_touch_hw.gpio = &gpio_device;
    mocha_touch_hw.timeout_ticks = 1000;
}

static void process_packet(void)
{
    unsigned header, index = 0, write_size = 0, read_size = 0;
    unsigned char address, write_data[12];
    unsigned i;

    assert(packet.tx_count >= 3);
    assert(packet.tx[index++] == 0x13010U);
    header = packet.tx[index++] + 1;
    address = (packet.tx[index] & 0xfeU) >> 1;
    if (packet.tx[index] & MT_READ) {
        assert(packet.tx[index++] == ((unsigned)address << 1 | MT_READ | MT_PACKET_IE));
        read_size = header;
    } else {
        unsigned flags = packet.tx[index++] & (MT_REPEAT_START | MT_PACKET_IE);
        write_size = header;
        assert(write_size <= sizeof(write_data));
        for (i = 0; i < write_size; ++i)
            write_data[i] = packet.tx[index + i / 4] >> (8 * (i % 4));
        index += (write_size + 3) / 4;
        if (flags == MT_REPEAT_START) {
            assert(packet.tx_count >= index + 3);
            assert(packet.tx[index++] == 0x23010U);
            read_size = packet.tx[index++] + 1;
            assert(packet.tx[index++] == ((unsigned)address << 1 | MT_READ | MT_PACKET_IE));
        } else {
            assert(flags == MT_PACKET_IE);
        }
    }
    assert(index == packet.tx_count && read_size <= sizeof(packet.reply));
    packet.reply_size = read_size;
    packet.failed = fixture_transfer(address, write_data, write_size,
                                     packet.reply, read_size,
                                     mocha_touch_hw.sealed_addr != 0) != 0;
    packet.raw_irq |= packet.failed ? MT_INT_NAK : MT_INT_ALL_DONE;
    packet.processed = 1;
}

unsigned mt_ticks(void)
{
    return packet.ticks++;
}

unsigned mt_read(void *base, unsigned offset)
{
    if (base == &car_device) {
        if (offset == MT_CAR_ENABLE)
            return MT_CAR_BIT;
        return 0;
    }
    if (base == &gpio_device) {
        assert(offset == 0);
        return fixture_irq() ? 0 : (1U << 7);
    }
    assert(base == &i2c_device);
    if (offset == MT_CONFIG)
        return MT_PACKET_CONFIG;
    if (offset == MT_CLK_DIV)
        return MT_FAST_DIV;
    if (offset == MT_INT_STATUS) {
        if (!packet.processed && packet.tx_count)
            process_packet();
        if (!packet.tx_count) packet.prequeue_checked = 1;
        return packet.raw_irq; /* W1C clears terminal bits before the next header. */
    }
    if (offset == MT_FIFO_STATUS) {
        unsigned words = packet.failed ? 0 :
            (packet.reply_size - packet.reply_offset + 3) / 4;
        if (words > 8)
            words = 8;
        return MT_FIFO_EMPTY | words;
    }
    if (offset == MT_RX_FIFO) {
        unsigned word = 0, i;
        for (i = 0; i < 4 && packet.reply_offset < packet.reply_size; ++i)
            word |= (unsigned)packet.reply[packet.reply_offset++] << (8 * i);
        return word;
    }
    if (offset == MT_STATUS)
        return MT_BUS_BUSY; /* Inactive normal-mode register on the packet interface. */
    if (offset == MT_PACKET_STATUS) return MT_PACKET_BUSY; /* Reset-X may stay high. */
    assert(offset == MT_INT_MASK || offset == 0x70); /* MASKED_IRQ is zero with no enables. */
    return 0;
}

void mt_write(void *base, unsigned offset, unsigned value)
{
    assert(base == &i2c_device);
    if (offset == MT_INT_STATUS) {
        assert(value == MT_INT_CLEAR);
        if (packet.processed && !packet.failed) {
            assert(mocha_touch_hw.wire_queued && mocha_touch_hw.wire_irq == packet.raw_irq);
            assert(packet.reply_offset == packet.reply_size);
        }
        packet.raw_irq &= ~value;
        packet.tx_count = packet.reply_size = packet.reply_offset = 0;
        packet.processed = packet.failed = packet.prequeue_checked = 0;
        return;
    }
    assert(offset == MT_TX_FIFO && packet.tx_count < 8);
    assert(packet.prequeue_checked && !(packet.raw_irq & MT_INT_CLEAR));
    packet.tx[packet.tx_count++] = value;
}

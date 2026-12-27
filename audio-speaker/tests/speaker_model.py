"""Digital peripherals for the Mocha ARM replay. See REPLAY.md for the BSP sources."""
from collections import Counter, defaultdict, deque
import struct

CAR, PMC, DAP, PINS, GPIO_N, GPIO_W, GPIO_C, BUS, GLOBAL, CHANNEL, APB, ROUTE, I2S = range(13)
REGIONS = ((0x60006000, 0x500), (0x7000e5a8, 4), (0x70003338, 0x18),
           (0x700031a0, 8), (0x6000d384, 4), (0x6000d588, 4), (0x6000d088, 4),
           (0x7000c000, 0x90), (0x60020000, 0x30), (0x60021000, 0x28),
           (0x70300000, 0x20), (0x70300810, 4), (0x70301000, 0x68))
ENABLE, EOC = 1 << 31, 1 << 30
LEFT, RIGHT, RT = 0x34, 0x37, 0x1c
DMA_BUS = 0xb1000000
MMIO_TRANSLATION = 0x08000000


class Amplifier:
    """TFA9890 wire registers and a per-device CoolFlux parameter mailbox."""
    def __init__(self, revision):
        self.revision = revision
        self.writes, self.uploads, self.power = [], [], []
        self.reset()

    def reset(self):
        self.reg = defaultdict(int, {3: self.revision, 9: 1, 0x80: 3})
        self.params, self.key, self.pending = {}, None, None
        self.ack = self.result = 0

    @property
    def output(self):
        return (self.reg[9] & 0x19) == 0x18 and not (self.reg[6] & 0x20)

    def write(self, reg, data):
        self.writes.append(bytes([reg]) + data)
        if reg == 9 and data == b'\x00\x02':
            self.reset()
            return
        if reg in (0x70, 0x71, 0x72):
            if reg == 0x70:
                self.reg[reg] = int.from_bytes(data[:2], 'big')
                if self.reg[reg] == 0x0112:
                    assert self.key, 'DSP request without module/parameter header'
                    if self.pending is not None:
                        self.params[self.key] = self.pending
                    self.result = int(self.key not in self.params)
                    self.ack = 0x100
                else:
                    self.ack = 0
                data, reg = data[2:], 0x71
            if reg == 0x71 and data:
                self.reg[reg] = int.from_bytes(data[:2], 'big')
                data = data[2:]
            # Program/IO patch payloads are observed as opaque bus bytes. Only XMEM RPC is executed.
            if data and self.reg[0x70] == 2:
                if self.reg[0x71] == 1:
                    assert len(data) == 3 and data[0] == 0
                    self.key, self.pending = tuple(data[1:]), None
                    self.reg[0x71] = 2
                elif self.reg[0x71] == 2:
                    self.pending = data
            return
        assert len(data) == 2 and reg not in (0, 3, 0x80), ('amp write', reg, data)
        self.reg[reg] = int.from_bytes(data, 'big')
        if reg in (9, 6):
            self.power.append((self.reg[9], self.reg[6]))

    def read(self, reg, length, serial_clock):
        if reg == 0x72:
            assert self.reg[0x70] == 2, 'DSP XMEM window not selected'
            address = self.reg[0x71]
            if address == 0x20c6:
                return b'\x00\x00\x31'  # ROM fixture chosen for OEM rev 0x80
            if address == 0:
                return self.result.to_bytes(3, 'big')
            assert address == 2 and self.key in self.params
            self.uploads.append(self.key)
            return self.params[self.key]
        assert length == 2
        if reg == 0:
            value = 0x1c  # supply/temperature/undervoltage OK
            if not self.reg[9] & 1 and serial_clock:
                value |= 0x8042  # reference, PLL, clocks
            if self.output:
                value |= 0x5000  # AMPS, switching
        elif reg == 0x73:
            value = self.ack
        else:
            value = self.reg[reg]
        return value.to_bytes(2, 'big')


class PacketBus:
    """Tegra packet FIFO. Reads consume the previous selector on the same address."""
    def __init__(self, scenario):
        self.scenario = scenario
        self.amps = {LEFT: Amplifier(0x0180), RIGHT: Amplifier(0x0281 if scenario == 'wrong_revision' else 0x0280)}
        # Touched nonzero defaults from the Xiaomi rt5671_reg table (I2S starts slave).
        self.rt_default = {0x1a: 0xafaf, 0x1b: 0x11, 0x1d: 0x2f2f, 0x28: 0x7871,
                           0x2b: 0x5454, 0x2f: 0x1002, 0x62: 1, 0x63: 0xc3,
                           0x70: 0x8000, 0x71: 0x8000, 0x73: 0x7770, 0xfe: 0x10ec, 0xff: 0x5671}
        self.rt = defaultdict(int, self.rt_default)
        self.transfers = Counter()
        self.identities, self.nacks, self.power_events = [], [], []
        self.headers = 0
        self.reset()

    def reset(self):
        self.header, self.payload, self.rx = [], bytearray(), deque()
        self.selector, self.irq = None, 0

    def serial_clock(self):
        return (self.rt[0x61] & 0xc000 == 0xc000 and self.rt[0x64] & 0x200 and
                self.rt[0x80] & 0xf800 == 0x4000 and not (self.rt[0x70] | self.rt[0x71]) & 0x808f)

    def speaker_slots(self, frame):
        # Digital connectivity from Xiaomi's RT5671 DAPM muxes, after I2S deserialization.
        # Unknown/mixed/muted routes yield no single bit-exact source slot in this model.
        r = self.rt
        if (r[0x1b] & 0x77 or r[0x28] & 0x7070 != 0x2020 or r[0x2f] & 0x7300 != 0x1000 or
            r[0x1d] & 0x8080 or r[0x61] & 0xc0c0 != 0xc0c0 or r[0x62] & 0x6600 != 0x6600):
            return None, None
        mix = r[0x2b]  # mute DAC1 in both mixers, select exactly one DAC2 source per side
        if mix & 0x4040 != 0x4040:
            return None, None
        left = {0x0400: frame[0], 0x1000: frame[1]}.get(mix & 0x1400)
        right = {0x0004: frame[1], 0x0010: frame[0]}.get(mix & 0x0014)
        return left, right

    def rate(self, mclk):
        n_k, m = self.rt[0x81], self.rt[0x82]
        pll = mclk * ((n_k >> 7) + 2) / ((n_k & 31) + 2)
        if not m & 0x800:
            pll /= (m >> 12) + 2
        divisors = (1, 2, 3, 4, 6, 8, 12, 16)
        return [pll / 256 / divisors[(self.rt[0x73] >> s) & 7] for s in (12, 8)]

    def tx(self, word):
        if len(self.header) < 3:
            self.header.append(word)
            if len(self.header) < 3:
                return
            first, encoded, flags = self.header
            assert first & 0xff00ffff == 0x10 and encoded < 4096, ('packet header', self.header)
            self.headers += 1
            self.address, self.length = (flags & 0x3ff) >> 1, encoded + 1
            self.restart = bool(flags & (1 << 16))
            assert flags & ~0xb03fe == 0
            if flags & (1 << 19):
                assert flags & (1 << 17) and self.selector and self.selector[0] == self.address
                self.read_device(self.selector[1]); self.selector = None
                self.header = []
            return
        self.payload.extend(word.to_bytes(4, 'little'))
        if len(self.payload) < self.length:
            return
        message = bytes(self.payload[:self.length]); addr, reg = self.address, message[0]
        if self.restart:
            assert len(message) == 1 and self.selector is None
            self.selector = addr, reg
        else:
            assert self.header[2] & (1 << 17) and len(message) > 1
            self.transfers[addr, 'write'] += 1
            if addr == RT:
                clock_was_on = bool(self.serial_clock())
                assert len(message) == 3
                if reg == 0:
                    self.rt = defaultdict(int, self.rt_default)
                else:
                    self.rt[reg] = int.from_bytes(message[1:], 'big')
                if clock_was_on and not self.serial_clock():
                    self.power_events.append((self.headers, addr, 'serial_clock_off'))
            else:
                amp = self.amps[addr]
                was_on = amp.output
                was_down = bool(amp.reg[9] & 1)
                amp.write(reg, message[1:])
                if amp.output != was_on:
                    self.power_events.append((self.headers, addr, 'output_on' if amp.output else 'output_off'))
                if amp.reg[9] & 1 and not was_down:
                    self.power_events.append((self.headers, addr, 'power_down_write'))
            self.irq |= 0x80
        self.header, self.payload = [], bytearray()

    def read_device(self, reg):
        addr, length = self.address, self.length
        self.transfers[addr, 'read'] += 1
        if self.scenario == 'right_nack' and addr == RIGHT and reg == 3:
            self.nacks.append((addr, reg)); self.irq |= 8
            return
        data = (self.rt[reg].to_bytes(2, 'big') if addr == RT else
                self.amps[addr].read(reg, length, self.serial_clock()))
        if reg in (0xfe, 0xff) or (addr != RT and reg == 3):
            self.identities.append((addr, reg, data.hex()))
        if addr in self.amps and reg == 9 and int.from_bytes(data, 'big') & 0x19 == 1:
            self.power_events.append((self.headers, addr, 'power_down_read'))
        assert len(data) == length, ('I2C read size', addr, reg, length, len(data))
        self.rx.extend(int.from_bytes(data[i:i+4], 'little') for i in range(0, length, 4))

    def read(self, off):
        if off == 0x54:
            return self.rx.popleft()
        if off == 0x60:
            return 0x80 | min(8, len(self.rx))
        if off == 0x68:
            if 0 < len(self.rx) <= 8:
                self.irq |= 0x80
            return self.irq
        return None


class Tegra:
    def __init__(self, scenario, memory_read):
        self.scenario, self.memory_read = scenario, memory_read
        self.r = [defaultdict(int) for _ in REGIONS]
        self.bus = PacketBus(scenario)
        self.active = self.next_bank = None
        self.used = self.eoc = 0
        self.bank_starts, self.finished, self.serial, self.apb_bytes = [], [], [], bytearray()
        self.amp_samples = {LEFT: [], RIGHT: []}
        self.capacity, self.fifo = 16, deque()
        self.writes = Counter()
        self.bus_owned = False
        # Preserve unrelated owner bits, and nondefault but idle routing over RUN/STOP.
        self.r[GLOBAL][0x1c] = 0x80
        self.r[ROUTE][0] = 2
        self.r[I2S][8] = 0x20002
        self.r[CAR][4] = EOC
        self.r[CAR][0x358] = (1 << 10) | (1 << 11) | (1 << 24)
        if scenario == 'apbif_owned':
            self.r[CAR][0x360] |= 1 << 11
            self.r[CAR][0x358] &= ~(1 << 11)
            self.r[APB][0] = ENABLE
        if scenario == 'i2s_owned':
            self.r[CAR][0x10] |= EOC
            self.r[CAR][4] &= ~EOC
            self.r[I2S][0] = ENABLE
        if scenario == 'dma_owned':
            self.r[CAR][0x14] = 4
            self.r[CHANNEL][0] = ENABLE

    def read(self, region, off):
        if region == BUS:
            assert self.bus_owned, 'I2C access without named event'
            data = self.bus.read(off)
            if data is not None:
                return data
        if region == CHANNEL and off == 4:
            return self.eoc | (ENABLE if self.active else 0)
        if region == CHANNEL and off == 0x24:
            return self.active[2] - self.used - 4 if self.active else 0
        if region == APB and off == 8:
            return (self.capacity - len(self.fifo)) << 24
        return self.r[region][off]

    def write(self, region, off, value):
        regs = self.r[region]
        self.writes[region] += 1
        if region in (BUS, PINS, GPIO_C):
            assert self.bus_owned, 'bus controller/pads written without named event'
        if region == BUS:
            if off == 0x50:
                assert regs[0] & (1 << 10), 'I2C packet mode disabled'
                assert self.r[CAR][0x10] & (1 << 12) and not self.r[CAR][4] & (1 << 12)
                self.bus.tx(value); return
            if off == 0x68:
                self.bus.irq &= ~value; return
            if off in (0x8c, 0x5c):
                value = 0  # config-load and FIFO flush complete
        if region == CAR:
            # Write-one SET/CLR clock/reset aliases have shared readable backing words.
            aliases = {0x300:(4,1), 0x304:(4,0), 0x30c:(8,0), 0x320:(0x10,1),
                       0x324:(0x10,0), 0x328:(0x14,1), 0x430:(0x358,1),
                       0x434:(0x358,0), 0x440:(0x360,1), 0x444:(0x360,0)}
            if off in aliases:
                target, setting = aliases[off]
                regs[target] = regs[target] | value if setting else regs[target] & ~value
                if off == 0x300 and value & (1 << 12):
                    self.bus.reset()
        if region == GLOBAL and off in (0x20, 0x24):
            regs[0x1c] = regs[0x1c] | value if off == 0x20 else regs[0x1c] & ~value
        if region == APB and off == 4 and value & ENABLE:
            self.fifo.clear(); value &= ~ENABLE
        if region == CHANNEL:
            if off == 4:
                self.eoc &= ~value; return
            if off == 0:
                if value & ENABLE and value & EOC:
                    bank = (regs[0x10], regs[0x18], (regs[0x20] & 0xfffc) + 4)
                    if self.active is None:
                        self.active, self.used = bank, 0
                        self.bank_starts.append(bank[0])
                    else:
                        assert regs[0xc] & ENABLE, 'next descriptor latched without channel pause'
                        self.next_bank = bank
                elif not value & ENABLE:
                    self.active = self.next_bank = None
        regs[off] = value

    def burst(self):
        regs = self.r[CHANNEL]
        src, dst, size = self.active
        assert dst == 0x7030000c, 'DMA destination is not APBIF0 TXFIFO bus address'
        assert (regs[0] & 0x7fff0000) == (EOC | 1 << 28 | 1 << 21 | 1 << 16)
        assert regs[0x14] == 0xa5000000 and regs[0x1c] == 0x20010000, 'AHB/APB sequence'
        assert self.used + 16 <= size and not (src + self.used) & 15
        data = self.memory_read(src + self.used, 16)
        self.apb_bytes.extend(data)
        self.fifo.extend(struct.iter_unpack('<hh', data))
        self.used += 16
        if self.used == size:
            assert not self.eoc and self.next_bank, 'missed EOC or missing next bank'
            self.finished.append(src)
            self.active, self.next_bank, self.used = self.next_bank, None, 0
            self.bank_starts.append(self.active[0]); self.eoc = EOC

    def clock(self, frames):
        """Externally supplied LRCLK edges. DMA advances only on a peripheral request."""
        chan, apb, i2s = self.r[CHANNEL], self.r[APB], self.r[I2S]
        if not (i2s[0] & ENABLE and self.bus.serial_clock() and self.r[ROUTE][0] == 1):
            return
        assert self.r[CAR][0x10] & EOC and not self.r[CAR][4] & EOC
        car = self.r[CAR]
        audio_gates = (1 << 10) | (1 << 11) | (1 << 17) | (1 << 24)
        assert car[0x360] & audio_gates == audio_gates and not car[0x358] & (audio_gates & ~(1 << 17))
        assert car[0x4a0] & 0x1f == 1 and car[0x49c] & (1 << 24), 'I2S0 sync at 1x'
        assert car[0x1d8] & 0xe00000ff == 2 << 29, 'I2S0 clock source or divisor'
        assert [self.r[DAP][offset] & 0x3f for offset in (0, 4, 8, 12, 0x14)] == [0x20, 0x20, 0, 0x20, 0]
        assert self.r[CAR][0x14] & 4 and not self.r[CAR][8] & 4
        assert apb[0] & 0x70 == 0x70 and apb[0x14] == 0x00113300, 'APBIF stereo S16 packing'
        assert i2s[0] & 0x77ff == 3 and i2s[8] == 0x10001 and i2s[0x14] == 0x00113304, 'serial format'
        for _ in range(frames):
            if (self.active and not chan[0xc] & ENABLE and apb[0] & ENABLE and
                self.r[GLOBAL][0] & ENABLE and self.scenario != 'stalled' and
                len(self.fifo) <= (apb[0] >> 16 & 255) and self.capacity - len(self.fifo) >= 4):
                self.burst()
            if not self.fifo:
                continue
            frame = self.fifo.popleft()
            self.serial.append(frame)
            slots = self.bus.speaker_slots(frame)
            for addr, amp in self.bus.amps.items():
                if amp.output:
                    select = (amp.reg[4] >> 3) & 3
                    assert select in (1, 2) and amp.reg[4] >> 12 == 8 and (amp.reg[4] >> 6) & 3 == 2
                    assert amp.reg[4] & 7 == 3 and not amp.reg[9] & (1 << 13), 'standard I2S on DATAI1'
                    sample = slots[select - 1]
                    if sample is not None:
                        self.amp_samples[addr].append((len(self.serial) - 1, sample))

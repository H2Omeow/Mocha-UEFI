"""The parts of the Tegra K1 that mochacpu.sys touches, as the firmware leaves them, and the few functions of Windows that the driver
needs on top of the small Windows of ../../display-modes-1/test/world.py. The driver is the finished ARM file.

The sensors are oscillators: here a real temperature gives a count, by the numbers of the factory, and the block turns the count into
a temperature with whatever slope and offset the driver wrote. A mistake in the driver's arithmetic shows as a wrong temperature.

The processors run as fast as the clock registers and PLLX make them, and PLLX needs its time to lock. The switch-off at 97 degrees
is read back out of the registers in the way the chip would carry it out.

What would hang or harm the tablet stops the test: a register of a part without clock, a store to any clock register that this
driver has no business with, PLLX changed while the processors run on it, a speed that needs more voltage, a word on the shared bus
without the lock, a store to the power chip, a limit that switches the tablet off at once."""
from pathlib import Path
import random
import re
import struct
import sys

sys.dont_write_bytecode = True
sys.path.append(str(Path(__file__).resolve().parents[2] / 'display-modes-1/test'))     # behind: it has a scenes.py too
import unicorn as uc                                            # noqa: E402
from world import IMAGE, NOT_FOUND, PAGE, PC, R, SECOND, STUBS, TIMEOUT, Card, Machine, Wrong, moved      # noqa: E402,F401

CAR, FUSE, THERMAL, BUS, PMC = 0x60006000, 0x7000f000, 0x700e2000, 0x7000d000, 0x7000e000
LOCK = '\\basenamedobjects\\mochai2c5busv1'
U, V, H_FUSE, H_BUS = 1 << 14, 1 << 4, 1 << 7, 1 << 15
# set and clear registers: (which register, does it set)
BITS = {0x310: (0x00c, 1), 0x314: (0x00c, 0), 0x328: (0x014, 1), 0x32c: (0x014, 0), 0x330: (0x018, 1), 0x334: (0x018, 0),
        0x430: (0x358, 1), 0x434: (0x358, 0), 0x440: (0x360, 1), 0x444: (0x360, 0)}
MAY = {0x00c: U, 0x014: H_FUSE, 0x018: U, 0x358: V, 0x360: V}
SENSORS = 'cpu0 cpu1 cpu2 cpu3 mem0 mem1 gpu pllx'.split()
# fuse, alpha, beta: Linux, drivers/thermal/tegra/tegra124-soctherm.c. The fuse registers of Linux begin at 0x7000f900.
FACTORY = [(0x098, 1135400, -6266900), (0x084, 1122220, -5700700), (0x088, 1127000, -6768200), (0x12c, 1110900, -6232000),
           (0x158, 1122300, -5936400), (0x15c, 1145700, -7124600), (0x154, 1120100, -6000500), (0x160, 1106500, -6729300)]
COMMON, REALIGN = 0x180, 0x1fc
OTHERS = [0x010, 0x014, 0x02c, 0x030, 0x018, 0x028]             # sku, three speeds, leakage, revision
ROUND = SECOND * 41 // 1000                                     # one round of the sensors


def signed(v, bits):
    v &= (1 << bits) - 1
    return v - (1 << bits) if v >> bits - 1 else v


class Chip:
    """What the factory burnt into one chip."""

    def __init__(self, seed=1):
        r = random.Random(seed)
        self.cold, self.hot = 50 + r.randint(-6, 6), 210 + r.randint(-6, 6)          # half degrees
        cp = r.randint(280, 420)
        ft = (cp * 64 + r.randint(1500, 2500)) // 32
        self.common = cp | ft << 10 | (self.hot - 210 & 31) << 21
        self.realign = r.getrandbits(26) << 6 | (self.cold - 50 & 63)
        self.own, self.counts = [], []
        for _ in FACTORY:
            a, b = r.randint(-250, 250), r.randint(-250, 250)
            self.own.append((a & 0x1fff) | (b & 0x1fff) << 13 | r.getrandbits(6) << 26)
            self.counts.append((cp * 64 + a, ft * 32 + b))
        self.fuses = {COMMON: self.common, REALIGN: self.realign, **{f[0]: v for f, v in zip(FACTORY, self.own)},
                      **{o: r.getrandbits(12) for o in OTHERS}, 0x010: 0x27}

    def count(self, i, celsius):
        """What sensor i counts in 120 cycles at this temperature; the factory counted for 480."""
        _, alpha, beta = FACTORY[i]
        plain = (2 * celsius - beta / 1e6) / (alpha / 1e6)
        cold, hot = self.counts[i]
        return round((cold + (plain - self.cold) * (hot - cold) / (self.hot - self.cold)) / 4)

    def linux(self, i):
        """Slope and offset by the arithmetic of Linux' soctherm-fuse.c, with C's division."""
        def precise(a, b):
            n, d = (a << 16) * 2 + 1, 2 * b
            q = abs(n) // abs(d)
            return (q if (n < 0) == (d < 0) else -q) >> 16
        _, alpha, beta = FACTORY[i]
        cp, ft = self.common & 0x3ff, self.common >> 10 & 0x7ff
        hot, cold = 2 * 105 + signed(self.common >> 21, 5), 2 * 25 + signed(self.realign, 6)
        at_cold, at_hot = cp * 64 + signed(self.own[i], 13), ft * 32 + signed(self.own[i] >> 13, 13)
        a = precise((hot - cold) * (1 << 13) * 8 * 480, (at_hot - at_cold) * 120 * 8)
        b = precise(at_hot * cold - at_cold * hot, at_hot - at_cold)
        return (precise(a * alpha, 1000000) & 0xffff) << 16 | precise(b * alpha + beta, 1000000) & 0xffff


class Tablet:
    def __init__(self, seed=1, **knobs):
        self.machine, self.mapped, self.next, self.chip = None, {}, 0xd0000000, Chip(seed)
        self.car = {0x008: 0, 0x00c: 0, 0x014: 0x80 | H_BUS, 0x018: 0x01f42a22, 0x048: 1 << 28, 0x050: 0x80000011, 0x0a0: 0x5801980c,
                    0x0e0: 0x4810aa01, 0x0e4: 0x00040000, 0x358: 0, 0x360: 0x00008002, 0x368: 0x20008888, 0x36c: 0x80000000,
                    0x3b8: 0xc0000000, 0x514: 0x0000000c, 0x518: 0, 0x644: 0x40000006}
        self.block, self.since = {}, None                       # registers of the temperature block, and since when it measures
        self.celsius = [40.0] * 8
        self.stuck_enable = self.dead_sensors = self.deaf_block = False
        self.khz, self.setting, self.offset = 1020000, 1 | 1 << 31, [7_000_000, 4_294_000_000, 90_000, 1_234_567]
        self.power = {0x20: 0x11, 0x21: 0x00, 0x22: 0xc2, 0x23: 0x38}
        self.bus, self.packet, self.answer, self.pointer = {0x00: 0x2c00, 0x5c: 0, 0x68: 0}, [], [], None
        self.chip_absent = self.bus_silent = self.foreign_words = False
        self.pmc, self.pmc_deaf = {0x5b0: 0, 0x658: 0x11223344, 0x65c: 0x55667788}, False
        self.l2, self.lock_us, self.locks_at, self.no_lock = 0x01000002, 25, None, ()
        self.off_since = self.burst_stuck = self.short_waits = False
        self.real = {}                                          # what PLLX really gives, where it is not what the registers say
        self.stores, self.transfers, self.speeds = [], 0, []
        for k, v in knobs.items():
            if k[0] == 'r' and k[1:].isalnum() and k[1].isdigit():
                self.car[int(k[1:], 16)] = v
            else:
                setattr(self, k, v)

    def map(self, pa, size, protect):
        unit = {CAR: (self.car_read, self.car_write), FUSE: (self.fuse_read, self.fuse_write),
                THERMAL: (self.block_read, self.block_write), BUS: (self.bus_read, self.bus_write),
                PMC: (self.pmc_read, self.pmc_write)}.get(pa)
        if not unit or size != PAGE or protect != 0x204:
            self.machine.wrong(f'mapping of {pa:#x}, {size} bytes, {protect:#x}')
        at = self.next
        self.next += 16 * PAGE
        self.machine.u.mmio_map(at, size, unit[0], None, unit[1], None)
        self.mapped[at] = (pa, size)
        return at

    def unmap(self, at, size):
        if self.mapped.pop(at, (0, 0))[1] != size:
            self.machine.wrong(f'unmapping of {at:#x}, {size} bytes')
        self.machine.u.mem_unmap(at, size)

    def problem(self, what):
        """An exception does not get out of a callback of the emulator; it is raised again behind it."""
        self.machine.trouble = self.machine.trouble or what
        self.machine.u.emu_stop()

    def now(self):
        return self.machine.now

    # clocks and resets

    def car_read(self, u, offset, size, _):
        if offset not in self.car:
            self.problem(f'a load of clock register {offset:#x}')
        if offset == 0x0e0 and self.locks_at is not None and self.now() >= self.locks_at:
            self.car[offset] |= 1 << 27
        return self.car.get(offset, 0)

    def pll_write(self, value):
        """The rules of PLLX. Its lock bit cannot be written."""
        old, value = self.car[0x0e0], value & ~(1 << 27)
        if self.car[0x368] >> 4 & 15 != 4:
            self.problem('PLLX is changed while the processors run on it: the tablet hangs here')
        if old >> 30 & 1:
            if value != old & ~(1 << 30 | 1 << 27):
                self.problem('the numbers of PLLX are changed while it runs')
            self.off_since = self.now()
        elif value >> 30 & 1:
            if value & ~(1 << 30) != old:
                self.problem('PLLX gets its numbers and starts in the same moment')
            if self.now() - self.off_since < 10:
                self.problem('PLLX was off for less than a microsecond')
            n, p = value >> 8 & 0xff, value >> 20 & 15
            if not 1200 <= 12 * n <= 3000 or value & 0xff != 1 or p > 1 or value >> 31:
                self.problem(f'PLLX cannot run with {value:#x}')
            if 12000 * n // (p + 1) > 1428000:
                self.problem('that speed needs more voltage')
        self.locks_at = self.now() + 10 * self.lock_us if value >> 30 & 1 and (value >> 8 & 0xff) not in self.no_lock else None
        self.car[0x0e0] = value

    def source_write(self, value):
        if self.burst_stuck:
            return
        if value == 0x20008848:
            if self.car[0x0a0] & 0xc8000000 != 0x48000000:
                self.problem('the processors go to a PLL that does not run')
            self.khz = 408000
        elif value == 0x20008888:
            if not self.car[0x0e0] >> 30 & 1 or self.locks_at is not None and self.now() < self.locks_at + 100 or (
                    self.locks_at is None and not self.car[0x0e0] >> 27 & 1):
                self.problem('the processors go to PLLX before it is steady')
            n, p = self.car[0x0e0] >> 8 & 0xff, self.car[0x0e0] >> 20 & 15
            khz = 12000 * n // (p + 1)
            self.khz = self.real.get(khz, khz)
            self.speeds.append(khz)
        else:
            self.problem(f'the source of the processors becomes {value:#x}')
        self.car[0x368] = value

    def car_write(self, u, offset, size, value, _):
        self.stores.append((offset, value))
        if offset in BITS:
            register, on = BITS[offset]
            if value & ~MAY[register] or not value:
                self.problem(f'a store of {value:#x} to clock register {offset:#x}')
            if self.stuck_enable and offset == 0x330:
                return
            self.car[register] = self.car[register] | value if on else self.car[register] & ~value
            if offset == 0x310:
                self.block, self.since = {}, None               # the reset forgets everything
        elif offset == 0x048 and (value ^ self.car[offset]) in (0, 1 << 28):
            self.car[offset] = value
        elif offset in (0x3b8, 0x644):
            self.car[offset] = value
        elif offset == 0x0e0:
            self.pll_write(value)
        elif offset == 0x368:
            self.source_write(value)
        else:
            self.problem(f'a store of {value:#x} to clock register {offset:#x}')

    # fuses

    def fuse_read(self, u, offset, size, _):
        if not self.car[0x014] & H_FUSE or not self.car[0x048] >> 28 & 1:
            self.problem('the fuses have no clock or are hidden: the tablet hangs here')
        if offset - 0x900 not in self.chip.fuses:
            self.problem(f'a load of fuse register {offset:#x}')
        return self.chip.fuses.get(offset - 0x900, 0)

    def fuse_write(self, u, offset, size, value, _):
        self.problem(f'a store to fuse register {offset:#x}')

    # the power management unit, and what it does when a limit is reached

    def pmc_read(self, u, offset, size, _):
        if offset not in self.pmc:
            self.problem(f'a load of power management register {offset:#x}')
        return self.pmc.get(offset, 0)

    def pmc_write(self, u, offset, size, value, _):
        if offset not in self.pmc:
            self.problem(f'a store of {value:#x} to power management register {offset:#x}')
        elif not self.pmc_deaf and (offset == 0x5b0 or not self.pmc[0x5b0] >> 2 & 1):
            self.pmc[offset] = value

    def switched_off(self):
        """None: no limit is reached. Otherwise whether the tablet is really off then."""
        limits = self.block.get(0x80, 0)
        if not self.car[0x018] & U:
            return None
        for bit, at, group in ((25, 8, (0, 1, 2, 3)), (26, 16, (6,)), (27, 16, (4, 5)), (24, 0, (7,))):
            if limits >> bit & 1 and any(self.ready(i) and self.half_degrees(i) >> 8 >= limits >> at & 0xff for i in group):
                break
        else:
            return None
        first, second = self.pmc[0x658], self.pmc[0x65c]
        sum_ = sum(v >> s & 0xff for v in (first, second) for s in (0, 8, 16, 24)) & 0xff
        return self.pmc[0x5b0] >> 1 & 1 == 1 and (first, sum_) == (0x000000a0, 0) and second & 0xff00ffff == 0xa0000058

    # the temperature block

    def alive(self):
        if not self.car[0x018] & U or self.car[0x00c] & U or not self.car[0x360] & V or self.car[0x358] & V:
            self.problem('the temperature block has no clock or is in reset: the tablet hangs here')
        elif self.car[0x644] != 0x4000000e or self.car[0x3b8] != 0x8000003a:
            self.problem('the temperature block runs at another speed than under Linux')

    def half_degrees(self, i):
        """What the block makes of the count, in its own format."""
        config = self.block.get(0xc8 + 0x20 * i, 0)
        slope, offset = signed(config >> 16, 16), signed(config, 16)
        value = (self.chip.count(i, self.celsius[i]) * slope >> 13) + offset
        return (abs(value) >> 1) << 8 | (abs(value) & 1) << 7 | (value < 0)

    def ready(self, i):
        on = self.block.get(0xc4 + 0x20 * i) == 0x81008077 and self.block.get(0xc0 + 0x20 * i) == 16300 << 8
        return on and self.block.get(0x1c0) == 0x8888 and not self.dead_sensors and self.now() - self.since >= ROUND

    def block_read(self, u, offset, size, _):
        self.alive()
        if 0xc0 <= offset < 0x1c0:
            i, r = (offset - 0xc0) // 0x20, offset & 0x1f
            if r == 0x0c:
                return 1 << 31 | self.chip.count(i, self.celsius[i]) if self.ready(i) else 0
            if r == 0x10:
                return 1 << 31 | self.half_degrees(i) if self.ready(i) else 0
        if offset in (0x1c8, 0x1cc):
            groups = ((0, 1, 2, 3), (6,)) if offset == 0x1c8 else ((4, 5), (7,))
            upper, lower = (max((self.half_degrees(i) for i in g if self.ready(i)), default=0) for g in groups)
            return upper << 16 | lower
        if offset not in self.block and not (0xc0 <= offset < 0x1c0 or offset in (0x80, 0x1c0)):
            self.problem(f'a load of temperature register {offset:#x}')
        return self.block.get(offset, 0)

    def block_write(self, u, offset, size, value, _):
        self.alive()
        if offset == 0x80:
            if value not in (0, 0x0f616161):
                self.problem(f'limits {value:#x}')
            if not getattr(self, 'deaf_limits', False):
                self.block[offset] = value
                if self.switched_off() is not None:
                    self.problem('the tablet switches itself off at once')
            return
        if not (0xc0 <= offset < 0x1c0 and offset & 0x1f in (0, 4, 8)) and offset != 0x1c0:
            self.problem(f'a store of {value:#x} to temperature register {offset:#x}')
        if not self.deaf_block:
            self.block[offset] = value
        self.since = self.now()

    # I2C5 and the power chip

    def bus_read(self, u, offset, size, _):
        if not self.car[0x014] & H_BUS or self.car[0x008] & H_BUS:
            self.problem('the bus has no clock: the tablet hangs here')
        if offset == 0x60:
            return 0x80 | min(len(self.answer), 15) - (0x10 if self.foreign_words else 0)
        if offset == 0x54:
            return self.answer.pop(0) if self.answer else self.problem('nothing to fetch from the bus') or 0
        if offset not in self.bus:
            self.problem(f'a load of bus register {offset:#x}')
        return self.bus.get(offset, 0)

    def bus_write(self, u, offset, size, value, _):
        if not self.machine.lock_held():
            self.problem('a word on the shared bus without the lock')
        if offset == 0x68:
            self.bus[offset] &= ~value
        elif offset == 0x5c:
            self.answer, self.packet, self.bus[0x5c] = [], [], 0
        elif offset == 0x50:
            self.packet.append(value)
            self.send()
        else:
            self.problem(f'a store to bus register {offset:#x}')

    def send(self):
        p = self.packet
        reading = len(p) == 3 and p[2] >> 19 & 1
        if len(p) < 3 or len(p) == 3 and not reading:
            return
        self.packet = []
        self.transfers += 1
        if p[0] != 0x10010 or p[1] != 0:
            self.problem(f'packet {p[0]:#x}, {p[1] + 1} bytes')
        if self.bus_silent:
            return
        if self.chip_absent or p[2] >> 1 & 0x7f != 0x58:
            self.bus[0x68] |= 1 << 3
            return
        if reading:
            self.answer.append(self.power.get(self.pointer, 0xee))
        elif p[2] != 0x100b0:
            self.problem('a store to the power chip')
        else:
            self.pointer = p[3] & 0xff
            if self.pointer not in self.power:
                self.problem(f'register {self.pointer:#x} of the power chip')
        self.bus[0x68] |= 1 << 7


class Windows(Machine):
    """What this driver calls and world.py does not know yet."""

    def __init__(self, path, tablet, seed=1, lock=True, **knobs):
        self.devices, self.links, self.finished, self.on, self.lock, self.asked = {}, {}, {}, None, None, 0
        self.processors, self.jitter, self.watching, self.no_threads = 4, 0, set(), False
        super().__init__(path, Card(), tablet, seed=seed)
        self.path_, self.entry = path, IMAGE + self.pe.OPTIONAL_HEADER.AddressOfEntryPoint
        if lock:
            self.make_lock()
        for k, v in knobs.items():
            setattr(self, k, v)
        symbols = Path(path).with_suffix('.map').read_text()
        for name, answer in (('cycles', self.count), ('counter_setting', lambda: self.hardware.setting),
                             ('l2_setting', self.stubs_l2)):
            at = int(re.search(rf'^\s\S+\s+{name}\s+([0-9a-f]+)', symbols, re.M)[1], 16) + IMAGE - self.pe.OPTIONAL_HEADER.ImageBase & ~1
            self.u.hook_add(uc.UC_HOOK_CODE, self.instead, answer, begin=at, end=at)

    def instead(self, u, at, size, answer):
        """Unicorn has no cycle counter that could be compared with anything."""
        if self.irql != 2 and answer != self.stubs_l2:
            self.trouble = 'counting while other threads can come between'
        u.reg_write(R[0], answer() & 0xffffffff)
        u.reg_write(R[PC], u.reg_read(R[14]) | 1)

    def stubs_l2(self):
        return self.hardware.l2

    def count(self):
        if self.on is None:
            self.trouble = 'counting on no particular processor'
        n = self.now * self.hardware.khz // 10000
        return self.hardware.offset[self.on or 0] + (n >> 6 if self.hardware.setting & 8 else n)

    def call(self, name, address, *args):
        """No call may take more than a minute."""
        end = self.now + 60 * SECOND
        t = self.thread(name, address, args)
        self.run(lambda: t.ended or self.now > end)
        self.current = None
        if not t.ended:
            raise Wrong(f'{name} does not come back')
        return t.regs[0]

    # the lock of the graphics driver

    def make_lock(self):
        at = self.block(b'\0' * 16)
        self.object(at, 16, kind='event', auto=True, set=True, refs=0)
        self.lock = at

    def lock_held(self):
        return self.lock is not None and not self.objects[self.lock]['set']

    def ZwOpenEvent(self, t):
        to, access, oa = self.args(t, 3)
        self.quiet(t, 'opening an event')
        self.asked += 1
        if self.path(oa) != LOCK:
            self.wrong('another event')
        if self.lock is None:
            return NOT_FOUND
        self.write(to, struct.pack('<I', self.handle(('event', self.lock))))
        return 0

    def ObReferenceObjectByHandle(self, t):
        h, _, kind, mode, to = self.args(t, 5)
        what = self.handles.get(h)
        if what and what[0] == 'thread' and kind == 0x0b7ec704 and not mode:
            return super().ObReferenceObjectByHandle(t)
        if not what or what[0] != 'event' or kind != 0x0b7ec700 or mode:
            self.wrong('no such handle')
        self.objects[what[1]]['refs'] += 1
        self.write(to, struct.pack('<I', what[1]))
        return 0

    def ObfDereferenceObject(self, t):
        o = self.objects.get(t.regs[0], {})
        if o.get('kind') == 'thread' and not o['thread'].ended:
            self.wrong('the thread may still run when the driver is gone')
        super().ObfDereferenceObject(t)

    def import_(self, name):
        if name == 'ExEventObjectType':
            return self.block(struct.pack('<I', 0x0b7ec700))
        if name == 'PsThreadType':
            return self.block(struct.pack('<I', 0x0b7ec704))
        return super().import_(name)

    # device, link, request

    def IoCreateDevice(self, t):
        driver, extension, name, kind, flags, exclusive, to = self.args(t, 7)
        if getattr(self, 'no_device', False):
            return 0xc0000035
        if extension or kind != 0x22 or flags != 0x100 or exclusive & 0xff:
            self.wrong('another device than expected')
        at = self.block(b'\0' * 0xb8)
        self.devices[at] = self.text(name)
        self.write(to, struct.pack('<I', at))
        self.poke(driver + 4, at)
        return 0

    def IoDeleteDevice(self, t):
        if self.devices.pop(t.regs[0], None) is None:
            self.wrong('no such device')
        self.unblock(t.regs[0])

    def IoCreateSymbolicLink(self, t):
        if getattr(self, 'no_link', False):
            return 0xc0000035
        self.links[self.text(t.regs[0])] = self.text(t.regs[1])
        return 0

    def IoDeleteSymbolicLink(self, t):
        if self.links.pop(self.text(t.regs[0]), None) is None:
            self.wrong('no such link')
        return 0

    def IofCompleteRequest(self, t):
        irp = t.regs[0]
        if irp in self.finished:
            self.wrong('a request is finished twice')
        self.finished[irp] = struct.unpack('<II', self.read(irp + 0x18, 8))

    def IoRegisterShutdownNotification(self, t):
        if t.regs[0] not in self.devices or t.regs[0] in self.watching:
            self.wrong('no such device, or twice')
        self.watching.add(t.regs[0])
        return 0

    def IoUnregisterShutdownNotification(self, t):
        if t.regs[0] not in self.watching:
            self.wrong('it was not registered')
        self.watching.discard(t.regs[0])

    # threads and processors

    def KeGetCurrentThread(self, t):
        return t.object or self.wrong('a thread of somebody else')

    def KeSetPriorityThread(self, t):
        if t.regs[0] != t.object or not 16 <= t.regs[1] < 32:
            self.wrong(f'priority {t.regs[1]}')
        t.high = True
        return 8

    def KeStallExecutionProcessor(self, t):
        us = t.regs[0]
        if self.irql and self.now - self.raised > SECOND // 50:
            self.wrong('no other thread has had this processor for 20 ms')
        if us > 1000:
            self.wrong(f'it stands still for {us} us')
        self.now += 10 * us * 1020000 // self.hardware.khz if self.hardware.short_waits else 10 * us

    def KfRaiseIrql(self, t):
        before, new = self.irql, t.regs[0] & 0xff
        if new < before:
            self.wrong('raising to a lower level')
        self.irql, self.raised = new, self.now
        self.current_level = t
        return before

    def KfLowerIrql(self, t):
        if t.regs[0] & 0xff > self.irql:
            self.wrong('lowering to a higher level')
        self.irql = t.regs[0] & 0xff

    def run(self, until, limit=None):
        """At a raised level the thread that raised it goes on alone."""
        if self.irql and self.threads and self.threads[-1] is not self.current_level:
            self.threads.remove(self.current_level)
            self.threads.append(self.current_level)
        return super().run(until, limit)

    def step(self, t):
        super().step(t)
        if self.irql and self.current_level in self.threads and self.threads[-1] is not self.current_level:
            self.threads.remove(self.current_level)
            self.threads.append(self.current_level)

    def KeQueryPerformanceCounter(self, t):
        if self.jitter and self.rng.random() < self.jitter:     # an interrupt comes between
            self.now += self.rng.randint(30, 300)
        return super().KeQueryPerformanceCounter(t)

    def KeQueryActiveProcessorCount(self, t):
        return self.processors

    def KeSetSystemGroupAffinityThread(self, t):
        self.quiet(t, 'changing the processor')
        mask, group = struct.unpack('<IH', self.read(t.regs[0], 6))
        if group or bin(mask).count('1') != 1 or mask >= 1 << self.processors or self.on is not None:
            self.wrong(f'processors {mask:#x}')
        self.write(t.regs[1], struct.pack('<IHHHH', 0, 0, 0, 0, 0))
        self.on = mask.bit_length() - 1

    def KeRevertToUserGroupAffinityThread(self, t):
        self.quiet(t, 'changing the processor')
        if self.on is None:
            self.wrong('there is nothing to go back to')
        self.on = None

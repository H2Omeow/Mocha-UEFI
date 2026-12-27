#!/usr/bin/python3 -B
"""What Windows and programs may do with mochacpu.sys, scene by scene, on the model of the tablet in tablet.py.

scenes.py DRIVER [SCENE...]     without scenes: all of them"""
import json
from pathlib import Path
import random
import struct
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tablet import NOT_FOUND, SECOND, SENSORS, Tablet, Windows, Wrong     # noqa: E402

READ, SET, FIELDS = 0x226000, 0x22a004, [('version', 1), ('bytes', 1), ('age_ms', 1), ('thermal', 1), ('thermal_at', 1), ('valid', 1), ('sensor', 8),
                          ('zone', 4), ('clocks', 1), ('khz', 1), ('counted', 1), ('processors', 1), ('counted_khz', 4), ('rail', 1),
                          ('rail_mv', 2), ('rail_register', 4), ('clock', 8), ('fuse', 16), ('calibration', 8), ('raw', 8),
                               ('level', 1), ('level_at', 1), ('level_khz', 1), ('back', 1), ('changes', 1), ('limit', 1), ('hottest', 1),
                               ('trip', 1), ('l2', 1), ('stall_us', 1)]
SIZE = 4 * sum(n for _, n in FIELDS)
SIGNED = {'sensor', 'zone'}
HOT, NO_TEMPERATURE, CLOSED, NO_LOCK, NOT_THAT_SPEED, SHUTDOWN = range(1, 7)
BUSY, CONFIG, DATA, IO, LATE, NOT_READY, NO_DEVICE, NOT_SUPPORTED, NO_MEMORY, INVALID = (
    0x80000011, 0xc0000182, 0xc000009c, 0xc0000185, 0xc00000b5, 0xc00000a3, 0xc000000e, 0xc00000bb, 0xc000009a, 0xc000000d)
DRIVER = None


def need(ok, what):
    if not ok:
        raise Wrong(what)


class Reading:
    def __init__(self, data):
        at = 0
        for name, n in FIELDS:
            v = struct.unpack_from(f'<{n}{"i" if name in SIGNED else "I"}', data, at)
            setattr(self, name, v if n > 1 else v[0])
            at += 4 * n


class Session:
    """The driver is loaded, used and taken out again; then the tablet has to be as it was."""

    def __init__(self, seed=1, tablet=None, lock=True, **knobs):
        self.t = tablet or Tablet(seed)
        self.before, self.pmc = dict(self.t.car), dict(self.t.pmc)
        self.w = Windows(DRIVER, self.t, seed=seed, lock=lock, **knobs)
        self.driver = self.w.block(b'\0' * 0xa8)
        self.path = self.w.block(b'\0' * 8)

    def load(self, status=0):
        got = self.w.call('DriverEntry', self.w.entry, self.driver, self.path)
        need(got == status, f'DriverEntry: {got:#x}')
        if got:
            self.clean()
        else:
            need(self.w.links == {'\\DosDevices\\MochaCpu': '\\Device\\MochaCpu'}, f'links {self.w.links}')
        return self

    def irp(self, major, code=0, room=0, data=b'', file=0xf11e0):
        w = self.w
        stack = bytearray(0x28)
        stack[0] = major
        struct.pack_into('<III', stack, 8, room, len(data), code)
        struct.pack_into('<I', stack, 0x1c, file)
        irp, at, buffer = w.block(b'\0' * 0x70), w.block(stack), w.block(data.ljust(max(room, 1), b'\xee'))
        w.poke(irp + 0x0c, buffer)
        w.poke(irp + 0x60, at)
        return irp, buffer, w.peek(self.driver + 0x38 + 4 * major)

    def send(self, major, code=0, room=0, data=b'', file=0xf11e0):
        irp, buffer, handler = self.irp(major, code, room, data, file)
        status = self.w.call(f'major {major}', handler, w_device(self.w), irp)
        need(irp in self.w.finished and self.w.finished[irp][0] == status, 'the request is not finished, or with another status')
        return status, self.w.read(buffer, max(room, 1)), self.w.finished[irp][1]

    def read(self):
        status, data, n = self.send(14, READ, SIZE)
        need(status == 0 and n == SIZE, f'reading: {status:#x}, {n} bytes')
        r = Reading(data)
        need(r.version == 2 and r.bytes == SIZE, 'version or size')
        return r

    def set(self, mhz, limit=0, status=0, file=0xf11e0, version=2):
        got, _, n = self.send(14, SET, 0, struct.pack('<IIi', version, mhz * 1000, limit), file)
        need((got, n) == (status, 0), f'{mhz} MHz: {got:#x}')
        return self

    def at(self, mhz, back=0, real=None):
        """The tablet runs at this speed, and the driver says so."""
        r = self.read()
        need(self.t.khz == (real or mhz) * 1000 == r.khz and r.level_khz == mhz * 1000, f'{self.t.khz} kHz, not {mhz} MHz')
        need(all(abs(k - r.khz) < r.khz / 100 for k in r.counted_khz), f'counted {r.counted_khz}')
        need(r.back == back, f'back: {r.back}, not {back}')
        return r

    def fresh(self):
        self.w.sleep(0.3)
        return self.read()

    def unload(self):
        self.w.call('Unload', self.w.peek(self.driver + 0x34), self.driver)
        self.clean()

    def clean(self):
        w = self.w
        need(not w.devices and not w.links and not self.t.mapped and not w.pool, 'device, link, mapping or memory left behind')
        need(not any(w.handles.values()) and not w.threads and not w.watching, 'a handle, a thread or a registration left behind')
        need(not any(o.get('refs') for o in w.objects.values()), 'a reference left behind')
        need(w.lock is None or w.objects[w.lock]['set'] and not w.objects[w.lock]['refs'], 'the lock is taken or referenced for ever')
        need(self.t.car == self.before, f'clock registers changed: { {hex(k): hex(v) for k, v in self.t.car.items() if v != self.before[k]} }')
        need(self.t.pmc == self.pmc, 'the power management unit is not as it was')
        need(not self.t.block and w.irql == 0, 'settings left in the block')


def w_device(w):
    return next(iter(w.devices))


def close(r, t):
    """The arithmetic of Linux never rounds up: up to 2 degrees too low (a little more below zero) is right, more than half a degree too high is not."""
    need(r.thermal == 0 and r.valid == 0xff, f'temperatures: {r.thermal:#x} at {r.thermal_at}, {r.valid:#x}')
    for i, name in enumerate(SENSORS):
        need(-2.5 <= r.sensor[i] / 1000 - t.celsius[i] <= 0.6, f'{name}: {r.sensor[i] / 1000} instead of {t.celsius[i]:.1f} degrees')


# ---------------------------------------------------------------------- scenes

def normal():
    s = Session().load()
    s.t.celsius = [41, 42.5, 43, 44, 39, 38, 40, 45]
    for major in (0, 2):
        need(s.send(major)[0] == 0, 'opening or closing')
    r = s.fresh()
    close(r, s.t)
    need(r.thermal_at == 7, f'step {r.thermal_at}')
    need(r.zone == (max(r.sensor[:4]), r.sensor[6], max(r.sensor[4:6]), r.sensor[7]), f'zones {r.zone}')
    need(r.clocks == 0 and r.khz == 1020000, f'clock registers: {r.khz} kHz')
    need(r.counted == 0 and r.processors == 4 and all(abs(k - 1020000) < 5100 for k in r.counted_khz), f'counted {r.counted_khz}')
    need(r.rail == 0 and r.rail_mv == (1100, 1000) and r.rail_register == (0x11, 0, 0xc2, 0x38), f'supply {r.rail_mv}')
    need(r.fuse[0] == 0x27 and list(r.fuse[8:]) == s.t.chip.own, 'the fuses')
    need(r.clock[1] == 0x4810aa01 and r.clock[5] == 0x20008888, 'the clock registers')
    s.unload()
    return dict(sensors=r.sensor, counted=r.counted_khz, stack=s.w.deepest)


def chips(first=1):
    """Many chips, each from below zero to beyond the boiling point of water."""
    low = high = 0
    for seed in range(first, first + 60):
        s = Session(seed).load()
        r = s.read()
        need(list(r.calibration) == [s.t.chip.linux(i) for i in range(8)], f'chip {seed}: not the slope and offset of Linux')
        for base in (-20, 0, 27.3, 63.8, 104):
            s.t.celsius = [base + 0.7 * i for i in range(8)]
            r = s.fresh()
            close(r, s.t)
            off = [r.sensor[i] / 1000 - s.t.celsius[i] for i in range(8)]
            low, high = min(low, *off), max(high, *off)
        s.unload()
    return dict(chips=60, degrees_off=[round(low, 2), round(high, 2)])


def fuses_off():
    """The firmware may have left the fuses without clock, or hidden."""
    for car in ({'r014': 0x8000}, {'r048': 0}, {'r014': 0x8000, 'r048': 0x55}):
        s = Session(tablet=Tablet(**car)).load()
        close(s.fresh(), s.t)
        need(s.t.car[0x014] == s.before[0x014] and s.t.car[0x048] == s.before[0x048], 'fuse clock or hiding bit not put back')
        s.unload()


def refusals():
    """Where something is not as it should be, nothing is switched on at all."""
    for car, status, step in (({'r018': 0x01f46a22}, BUSY, 2), ({'r0a0': 0x40002201}, CONFIG, 1), ({'r0a0': 0xc8002201}, CONFIG, 1),
                              ({'r0a0': 0x08002201}, CONFIG, 1), ({'r050': 0xc0000011}, CONFIG, 1)):
        s = Session(tablet=Tablet(**car)).load()
        r = s.fresh()
        need((r.thermal, r.thermal_at) == (status, step), f'{car}: {r.thermal:#x} at {r.thermal_at}')
        need(not r.valid and not s.t.stores, f'{car}: it stored something')
        s.unload()
        need(not s.t.stores, f'{car}: it stored something at the end')
    for what in ('blank', 'cold', 'hot', 'backwards', 'steep', 'equal'):
        t = Tablet()
        c = t.chip.common
        t.chip.fuses[0x180] = {'blank': 0, 'cold': c & ~0x3ff, 'hot': c & ~(0x7ff << 10), 'backwards': c & ~(0x7ff << 10) | 1 << 10,
                               'steep': c, 'equal': c}[what]
        if what in ('steep', 'equal'):                          # two counts that are next to each other, or the same
            t.chip.fuses[0x180] = 32 | 64 << 10
            for f in (0x098, 0x084, 0x088, 0x12c, 0x158, 0x15c, 0x154, 0x160):
                t.chip.fuses[f] = (what == 'steep') << 13
        s = Session(tablet=t).load()
        r = s.fresh()
        need((r.thermal, r.thermal_at) == (DATA, 3) and r.fuse[6] == t.chip.fuses[0x180], f'{what}: {r.thermal:#x} at {r.thermal_at}')
        need(not any(o in (0x310, 0x330, 0x440, 0x644) for o, _ in t.stores), f'{what}: the block was switched on')
        s.unload()


def trouble():
    """The block does not do what it is told: everything goes back, and the driver says where it stopped."""
    for knob, status, step in (('stuck_enable', IO, 4), ('deaf_block', IO, 5), ('dead_sensors', LATE, 6)):
        s = Session(tablet=Tablet(**{knob: True})).load()
        need(s.t.car == s.before and not s.t.block, f'{knob}: not put back at once')
        r = s.fresh()
        need((r.thermal, r.thermal_at) == (status, step) and not r.valid, f'{knob}: {r.thermal:#x} at {r.thermal_at}')
        need(r.clocks == 0 and r.rail == 0, f'{knob}: the rest does not work')
        s.unload()


def taken_away():
    """Somebody switches the block off while the driver uses it. A look at it would stop the tablet."""
    for register, bit, on in ((0x018, 1 << 14, 0), (0x00c, 1 << 14, 1), (0x360, 1 << 4, 0), (0x358, 1 << 4, 1)):
        s = Session().load()
        close(s.fresh(), s.t)
        old = s.t.car[register]
        s.t.car[register] = old | bit if on else old & ~bit
        r = s.fresh()
        need(r.thermal == NOT_READY and not r.valid, f'{register:#x}: {r.thermal:#x}')
        s.t.car[register] = old
        close(s.fresh(), s.t)
        s.unload()
    s = Session(tablet=Tablet(r360=0x8012)).load()              # the sensors' clock was on before: it stays on
    close(s.fresh(), s.t)
    s.unload()


def supply():
    s = Session(lock=False).load()
    for _ in range(3):
        r = s.fresh()
        need(r.rail == NOT_FOUND and not s.t.transfers and r.rail_mv == (0, 0), f'without the lock: {r.rail:#x}')
        close(r, s.t)
    s.w.make_lock()                                             # the graphics driver starts later
    r = s.fresh()
    need(r.rail == 0 and r.rail_mv == (1100, 1000), f'the lock came later: {r.rail:#x} {r.rail_mv}')
    for _ in range(4):
        s.fresh()
    need(s.w.asked == 4, 'it opens the event again and again')
    s.w.objects[s.w.lock]['set'] = False                        # somebody else has it, and keeps it
    before, transfers = s.w.now, s.t.transfers
    r = s.fresh()
    need(r.rail == 0x80000011 and s.t.transfers == transfers, f'the lock is taken: {r.rail:#x}')
    need(s.w.now - before < SECOND, 'it waits too long for the lock')
    s.w.objects[s.w.lock]['set'] = True
    need(s.fresh().rail == 0, 'afterwards')
    s.unload()
    for value, mv in ((0x00, 0), (0x01, 500), (0x06, 500), (0x07, 510), (0x38, 1000), (0x79, 1650), (0xb8, 2000)):
        t = Tablet()
        t.power[0x23] = value
        s = Session(tablet=t).load()
        need(s.read().rail_mv == (2200 if value & 0x80 else 1100, mv), f'{value:#x} is not {mv} mV')
        s.unload()


def bad_bus():
    for knob, status, tries in (('chip_absent', NO_DEVICE, 1), ('bus_silent', LATE, 1), ('foreign_words', NOT_READY, 0)):
        s = Session(tablet=Tablet(**{knob: True})).load()
        for n in range(14):
            r = s.fresh()
            need(r.rail == (status if n < 10 else IO), f'{knob}: {r.rail:#x} in turn {n}')
            close(r, s.t)
        need(s.t.transfers == 10 * tries, f'{knob}: {s.t.transfers} transfers')
        s.unload()
    for car in ({'r014': 0x80}, {'r008': 0x8000}):              # a bus without clock is not touched
        s = Session(tablet=Tablet(**car)).load()
        need(s.fresh().rail == NOT_READY, 'the bus without clock')
        s.unload()
    s = Session(tablet=Tablet(bus_silent=True)).load()          # nine failures, then it works: counted from the beginning again
    for n in range(24):
        s.t.bus_silent = n % 10 != 9
        need(s.fresh().rail == (LATE if n % 10 != 9 else 0), f'turn {n}')
    s.unload()


def speeds():
    for car, khz in (({'r0e0': 0x48107401}, 696000), ({'r0e0': 0x4810aa01, 'r368': 0x20004444}, 408000), ({'r0e0': 0x4800c901}, 2412000),
                     ({'r0e0': 0x48106601}, 612000), ({'r0e0': 0x48607701}, 178500), ({'r36c': 0x80000001}, 510000),
                     ({'r36c': 0x00000001}, 1020000)):
        s = Session(tablet=Tablet(khz=khz, **car)).load()
        r = s.fresh()
        need(r.clocks == 0 and r.khz == khz, f'{car}: {r.khz}')
        need(r.counted == 0 and all(abs(k - khz) < khz / 100 for k in r.counted_khz), f'{car}: counted {r.counted_khz}')
        s.unload()
    for code, by in enumerate((1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 12, 16, 20, 24, 32)):      # pllxc_p[] of the tablet's own kernel
        s = Session(tablet=Tablet(r0e0=0x4800c801 | code << 20, khz=2400000 // by)).load()
        need(s.fresh().khz == 2400000 // by, f'divider {code}')
        s.unload()
    for car in ({'r0e0': 0x4010aa01}, {'r0e0': 0x0810aa01}, {'r0e0': 0xc810aa01}, {'r0e0': 0x4810aa00}, {'r0e0': 0x48f0aa01},
                {'r368': 0x20000000}, {'r368': 0x10008888}, {'r050': 0xc0000011}):
        s = Session(tablet=Tablet(**car)).load()
        r = s.fresh()
        need(r.clocks == NOT_SUPPORTED and not r.khz and r.counted == 0, f'{car}: {r.khz}')
        s.unload()


def counting():
    s = Session(tablet=Tablet(setting=1 | 1 << 31 | 8)).load()  # every 64th cycle only
    need(all(abs(k - 1020000) < 10200 for k in s.fresh().counted_khz), 'every 64th cycle')
    s.unload()
    for setting in (0, 1, 1 << 31):
        s = Session(tablet=Tablet(setting=setting)).load()
        r = s.fresh()
        need(r.counted == NOT_SUPPORTED and not any(r.counted_khz), f'the counter is off: {r.counted:#x}')
        s.unload()
    for seed in range(1, 25):                                   # interrupts all the time
        s = Session(seed, jitter=0.4).load()
        r = s.fresh()
        need(all(abs(k - 1020000) < 5100 for k in r.counted_khz), f'with interrupts: {r.counted_khz}')
        s.unload()
    s = Session(jitter=1.0).load()
    need(s.fresh().counted == LATE, 'nothing but interrupts')
    s.unload()
    for n in (1, 2, 3, 6):
        s = Session(processors=n).load()
        r = s.fresh()
        need(r.processors == min(n, 4) and sum(k > 0 for k in r.counted_khz) == min(n, 4), f'{n} processors: {r.counted_khz}')
        s.unload()


def callers():
    """Several programs at once, and requests that are wrong."""
    for seed in range(1, 13):
        s = Session(seed).load()
        w = s.w
        requests = [s.irp(14, READ, SIZE) for _ in range(5)]
        threads = [w.thread(f'caller {i}', h, (w_device(w), irp)) for i, (irp, _, h) in enumerate(requests)]
        transfers = s.t.transfers
        w.run(lambda: all(t.ended for t in threads))
        w.current = None
        need(s.t.transfers - transfers == 8, 'each caller made a reading of its own')
        for irp, buffer, _ in requests:
            need(w.finished[irp] == (0, SIZE), 'a caller got nothing')
            close(Reading(w.read(buffer, SIZE)), s.t)
        a = s.fresh()
        w.sleep(0.1)
        b = s.read()
        need(a.age_ms == 0 and 95 <= b.age_ms <= 130 and a.raw == b.raw, f'age {a.age_ms}, {b.age_ms} ms')
        s.t.celsius = [70.0] * 8
        w.sleep(0.2)
        close(s.read(), s.t)
        for code, room, status in ((READ + 4, SIZE, 0xc0000010), (READ, SIZE - 4, 0xc0000023), (READ, 0, 0xc0000023), (0, 0, 0xc0000010)):
            got, data, n = s.send(14, code, room)
            need((got, n) == (status, 0) and set(data) == {0xee}, f'code {code:#x}, {room} bytes: {got:#x}')
        s.unload()


def no_room():
    for n in (1, 2, 3, 4, 5):
        Session(maps_fail=n).load(NO_MEMORY)
    Session(no_device=True).load(0xc0000035)
    Session(no_link=True).load(0xc0000035)


def up_and_down():
    s = Session().load()
    r = s.at(1020)
    need((r.level, r.level_at, r.changes, r.limit, r.trip, r.l2) == (0, 8, 0, 73000, 0, 0x01000002) and not s.t.speeds, 'before the first change')
    for n, mhz in enumerate((1224, 1428, 1224, 1020, 1428, 1020), 1):
        s.set(mhz)
        r = s.at(mhz)
        need(r.changes == n and r.level == 0 and r.level_at == 8, f'change {n}: {r.level:#x} at {r.level_at}')
        need(s.t.car[0x0e0] == {1020: 0x4810aa01, 1224: 0x48006601, 1428: 0x48007701}[mhz], f'PLLX_BASE {s.t.car[0x0e0]:#x}')
        need(990 <= r.stall_us <= 1100 or mhz == 1020, f'1000 us were {r.stall_us}')
        s.set(mhz)                                              # once more changes nothing
        need(s.at(mhz).changes == n, 'the same speed again is a change')
        s.w.sleep(2)
        s.at(mhz)
    s.unload()
    s = Session(tablet=Tablet(lock_us=290)).load().set(1428)    # the longest time that the stock kernel gives it
    s.at(1428)
    s.unload()
    s = Session().load().set(1428)                              # taken out of Windows at the highest speed
    s.unload()
    need(s.t.khz == 1020000, 'left behind too fast')
    s = Session(tablet=Tablet(r0a0=0x48002201)).load().set(1224)    # PLLP with other numbers for the same 408 MHz
    s.at(1224)
    s.unload()
    return dict(speeds=s.t.speeds)


def wrong_requests():
    s = Session().load()
    for mhz in (0, 408, 696, 1122, 1326, 1530, 2014, 2116):
        s.set(mhz, status=INVALID)
    for limit in (-1, 73001, 200000, -2**31):
        s.set(1224, limit, INVALID)
    for version in (0, 1, 3):
        s.set(1224, version=version, status=0xc0000059)
    for n in (0, 4, 11):
        need(s.send(14, SET, 0, b'\2' * n)[0] == 0xc0000023, f'a request of {n} bytes')
    need(not s.t.speeds and s.at(1020).changes == 0, 'a wrong request changed something')
    s.unload()


def gets_hot():
    """Each of the eight sensors, by itself, brings the processors back to 1020 MHz, soon, and for good."""
    slowest = 0
    for i in range(8):
        for mhz, limit, below, above in ((1428, 0, 72.0, 75.5), (1224, 45000, 44.0, 47.5)):
            s = Session(i + 1).load().set(mhz, limit)
            s.t.celsius[i] = below
            s.w.sleep(0.8)
            s.at(mhz)
            s.t.celsius[i] = above
            begin = s.w.now
            s.w.run(lambda: s.t.khz == 1020000 or s.w.now >= begin + SECOND, begin + SECOND)
            need(s.t.khz == 1020000, f'{SENSORS[i]} is too hot, and it goes on')
            slowest = max(slowest, (s.w.now - begin) / SECOND)
            r = s.at(1020, HOT)
            need(r.level == 0 and r.hottest >= (limit or 73000), f'{r.level:#x}, {r.hottest}')
            s.set(mhz, limit, BUSY)
            s.t.celsius[i] = 40.0
            s.w.sleep(0.5)
            s.at(1020, HOT)                                     # it does not go up again by itself
            s.set(mhz, limit).at(mhz)
            s.unload()
    s = Session().load()
    for t in (71.5, 80, 96, 104):                               # too hot already
        s.t.celsius = [t] * 8
        s.w.sleep(0.2)
        s.set(1224, status=BUSY).at(1020)
    s.unload()
    return dict(seconds=round(slowest, 3))


def no_temperature():
    """Without all eight temperatures, or without the switch-off, nothing goes up, and what is up comes down."""
    def gone(t): t.car[0x018] &= ~(1 << 14)
    def silent(t): t.dead_sensors = True
    def no_limit(t): t.block[0x80] = 0
    for how in (gone, silent, no_limit):
        s = Session().load().set(1428)
        car, block = s.t.car[0x018], dict(s.t.block)
        how(s.t)
        s.w.sleep(0.3)
        r = s.at(1020, NO_TEMPERATURE)
        need((r.trip != 0) == (how is not silent), f'{how.__name__}: {r.trip:#x}')
        s.set(1224, status=NOT_READY)
        s.t.car[0x018], s.t.block, s.t.dead_sensors = car, block, False
        s.set(1224).at(1224)
        s.unload()
    for knobs, trip in ((dict(dead_sensors=True), NOT_READY), (dict(stuck_enable=True), NOT_READY), (dict(pmc_deaf=True), IO),
                        (dict(deaf_limits=True), IO), (dict(celsius=[83.5] * 8), BUSY), (dict(celsius=[99.0] * 8), BUSY)):
        s = Session(tablet=Tablet(**knobs)).load()
        need(s.read().trip == trip, f'{knobs}: {s.read().trip:#x}')
        need(s.t.pmc == s.pmc and not s.t.block.get(0x80), f'{knobs}: not put back at once')
        s.t.celsius = [40.0] * 8
        s.w.sleep(0.2)
        s.set(1224, status=NOT_READY).at(1020)
        s.unload()
    s = Session(no_threads=True).load()                         # nobody would watch
    s.set(1224, status=NOT_READY).at(1020)
    s.unload()


def switch_off():
    """The chip itself, without the driver: at 97 degrees in any of its four groups, and not before."""
    for seed in range(1, 6):
        for i in range(8):
            s = Session(seed).load()
            for t in range(40, 96):
                s.t.celsius[i] = t
                need(s.t.switched_off() is None, f'{SENSORS[i]}: off at {t} degrees')
            s.t.celsius[i] = 100.5
            need(s.t.switched_off() is True, f'{SENSORS[i]}: {s.t.switched_off()} at 100 degrees')
            s.t.celsius[i] = 40.0
            s.unload()
            s.t.celsius[i] = 110.0
            need(s.t.switched_off() is None, 'still there without the driver')
    s = Session(tablet=Tablet(pmc={0x5b0: 4, 0x658: 1, 0x65c: 2})).load()   # the two words were closed
    s.t.celsius[0] = 100.5
    need(s.t.switched_off() is True and s.t.pmc[0x5b0] == 2, 'the words stay closed')
    s.t.celsius[0] = 40.0
    s.w.call('Unload', s.w.peek(s.driver + 0x34), s.driver)
    need(s.t.pmc == s.pmc, f'not put back: {s.t.pmc}')


def closing():
    """The speed belongs to the handle that asked for it last."""
    s = Session().load().set(1428, file=0x1000)
    for file in (0x2000, 0x3000):
        need(s.send(18, file=file)[0] == 0 and s.send(2, file=file)[0] == 0, 'closing')
    s.at(1428)
    need(s.send(18, file=0x1000)[0] == 0, 'closing')
    s.at(1020, CLOSED)
    s.set(1224, file=0x1000).set(1428, file=0x2000)
    s.send(18, file=0x1000)
    s.at(1428)
    s.send(18, file=0x2000)
    s.at(1020, CLOSED)
    s.set(1428, file=0x1000).set(1020, file=0x1000)
    s.send(18, file=0x1000)
    s.at(1020)
    s.unload()


def shutdown():
    for mhz in (1020, 1428):
        s = Session().load().set(mhz)
        need(s.send(16)[0] == 0, 'shutting down')
        need(s.t.car[0x0e0] == 0x4810aa01 and s.t.khz == 1020000 and s.t.pmc == s.pmc and not s.t.block[0x80], 'the firmware does not find what it left')
        s.set(1224, status=NOT_READY)                           # nobody goes up again afterwards
        s.at(1020, SHUTDOWN if mhz != 1020 else 0)
        s.unload()


def pll_trouble():
    for bad, mhz, real in (((102,), 1020, None), ((102, 170), 408, 408)):
        s = Session(tablet=Tablet(no_lock=bad)).load().set(1224, status=LATE)
        r = s.at(mhz, NO_LOCK, real)
        need((r.level, r.level_at) == (LATE, 6), f'{r.level:#x} at {r.level_at}')
        s.set(1428, status=NOT_READY)
        s.t.no_lock = ()
        s.w.sleep(1)
        s.set(1224, status=NOT_READY)                           # not even when it would work again
        if mhz == 408:                                          # the processors stay where they are safe
            s.before.update({k: s.t.car[k] for k in (0x0e0, 0x368)})
        s.unload()
    s = Session().load().set(1428)                              # on the way back it does not lock at once
    s.t.no_lock = (170,)
    s.t.celsius[2] = 80
    s.w.sleep(0.3)
    need(s.at(408, HOT, 408).level == LATE, 'on the way back')
    s.before.update({k: s.t.car[k] for k in (0x0e0, 0x368)})
    s.unload()
    s = Session(tablet=Tablet(burst_stuck=True)).load().set(1224, status=IO)
    s.at(1020, NO_LOCK)
    s.set(1428, status=NOT_READY)
    s.unload()
    s = Session(tablet=Tablet(real={1224000: 1190000})).load().set(1224, status=DATA)     # the registers say one thing, the counters another
    need(s.at(1020, NOT_THAT_SPEED).level_at == 7, 'where it stopped')
    s.set(1428, status=NOT_READY)
    s.unload()
    s = Session(tablet=Tablet(short_waits=True)).load().set(1428, status=DATA)            # Windows' waits become shorter
    need(700 < s.at(1020, NOT_THAT_SPEED).stall_us < 740, 'the wait')
    s.unload()


def interrupted():
    """Interrupts while it counts are no reason to give up."""
    for seed in range(1, 41):
        s = Session(seed, jitter=0.72).load()
        for mhz in (1428, 1224, 1020):
            s.set(mhz)
            need(s.t.khz == mhz * 1000, 'the speed')
        s.unload()


def other_tablet():
    """Where the clocks are not as this driver knows them, it changes nothing."""
    for car, step in (({'r0e0': 0x48107401, 'khz': 696000}, 3), ({'r514': 0x1c}, 3), ({'r518': 8}, 3), ({'r368': 0x20004444, 'khz': 408000}, 4),
                      ({'r368': 0x20008848, 'khz': 408000}, 4), ({'r36c': 0x80000001, 'khz': 510000}, 4), ({'r0a0': 0x5801900c}, 2),
                      ({'r0a0': 0x5811980c}, 2), ({'l2': 0x01000001}, 5), ({'l2': 0x01000003}, 5)):
        s = Session(tablet=Tablet(**car)).load()
        r = s.read()
        need((r.level, r.level_at) == (NOT_SUPPORTED, step) and r.trip == 0, f'{car}: {r.level:#x} at {r.level_at}')
        s.set(1224, status=NOT_READY)
        need(not s.t.speeds and s.t.car[0x0e0] == s.before[0x0e0], f'{car}: changed')
        s.unload()
    s = Session().load().set(1428)                              # somebody else works on the clocks: hands off, but the switch-off stays
    s.t.car[0x36c] = 0x80000001
    s.t.celsius[1] = 80
    s.w.sleep(0.5)
    need(s.t.car[0x0e0] == 0x48007701 and s.read().level == NOT_SUPPORTED, 'it changed the clocks of somebody else')
    s.t.car[0x36c] = 0x80000000
    s.w.sleep(0.3)
    s.at(1020, HOT)                                             # as soon as it can
    s.unload()
    s = Session().load().set(1428)
    s.t.car[0x36c] = 0x80000001
    s.w.call('Unload', s.w.peek(s.driver + 0x34), s.driver)
    s.t.celsius[1] = 101
    need(s.t.switched_off() is True and not s.t.mapped and not s.w.threads, 'left too fast and without the switch-off')


def many_at_once():
    """Programs ask for everything at the same time while it gets warm and cool."""
    ups = 0
    for seed in range(1, 25):
        r = random.Random(seed)
        s = Session(seed).load()
        w = s.w
        for _ in range(r.randint(4, 12)):
            s.t.celsius = [min(max(c + r.uniform(-14, 15), 5), 90) for c in s.t.celsius]
            threads = []
            for _ in range(r.randint(1, 5)):
                file = r.choice((0x1000, 0x2000))
                kind = r.choice(('read', 'set', 'set', 'close'))
                irp, _, h = (s.irp(14, READ, SIZE) if kind == 'read' else s.irp(18, file=file) if kind == 'close' else
                             s.irp(14, SET, 0, struct.pack('<IIi', 2, r.choice((1020, 1224, 1428)) * 1000, 0), file))
                threads.append(w.thread(kind, h, (w_device(w), irp)))
            w.run(lambda: all(t.ended for t in threads))
            w.current = None
            w.sleep(0.25)
            ups += s.t.khz > 1020000
            need(max(s.t.celsius) < 73 or s.t.khz <= 1020000 or max(s.read().sensor) < 73000, 'too hot and too fast')
            need(s.t.khz in (1020000, 1224000, 1428000) and s.read().khz == s.t.khz == s.read().level_khz, 'the speed')
        s.unload()
    need(ups > 20, f'only {ups} times fast')
    return dict(fast=ups)


def random_order():
    """Everything in any order for a while, with a tablet that warms up and cools down."""
    readings = 0
    for seed in range(1, 41):
        r = random.Random(seed)
        s = Session(seed, lock=r.random() < 0.7, jitter=r.choice((0, 0.05))).load()
        for _ in range(r.randint(3, 25)):
            s.t.celsius = [min(max(c + r.uniform(-6, 7), -10), 105) for c in s.t.celsius]
            if r.random() < 0.2:
                s.t.car[0x0e0], s.t.khz = r.choice(((0x48107401, 696000), (0x4810aa01, 1020000)))
                s.before[0x0e0] = s.t.car[0x0e0]
            w = s.fresh()
            close(w, s.t)
            need(w.khz == s.t.khz and all(abs(k - w.khz) < w.khz / 100 for k in w.counted_khz), 'the speed')
            readings += 1
        s.unload()
    return dict(readings=readings)


SCENES = dict(normal=normal, chips=chips, more_chips=lambda: chips(61), fuses_off=fuses_off, refusals=refusals, trouble=trouble, taken_away=taken_away, supply=supply,
              bad_bus=bad_bus, speeds=speeds, counting=counting, callers=callers, no_room=no_room, random_order=random_order,
              up_and_down=up_and_down, wrong_requests=wrong_requests, gets_hot=gets_hot, no_temperature=no_temperature, switch_off=switch_off,
              closing=closing, shutdown=shutdown, pll_trouble=pll_trouble, interrupted=interrupted, other_tablet=other_tablet, many_at_once=many_at_once)


def play(name, driver):
    global DRIVER
    DRIVER = Path(driver)
    return SCENES[name]() or {}


def attempt(name, driver):
    try:
        return json.dumps(play(name, driver))
    except Wrong as e:
        return f'WRONG: {e}'


if __name__ == '__main__':
    from concurrent.futures import ProcessPoolExecutor
    wanted = sys.argv[2:] or list(SCENES)
    with ProcessPoolExecutor(5) as pool:
        for scene, result in zip(wanted, pool.map(attempt, wanted, [sys.argv[1]] * len(wanted))):
            print(scene, result, flush=True)

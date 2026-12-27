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

READ, FIELDS = 0x226000, [('version', 1), ('bytes', 1), ('age_ms', 1), ('thermal', 1), ('thermal_at', 1), ('valid', 1), ('sensor', 8),
                          ('zone', 4), ('clocks', 1), ('khz', 1), ('counted', 1), ('processors', 1), ('counted_khz', 4), ('rail', 1),
                          ('rail_mv', 2), ('rail_register', 4), ('clock', 8), ('fuse', 16), ('calibration', 8), ('raw', 8)]
SIZE = 4 * sum(n for _, n in FIELDS)
SIGNED = {'sensor', 'zone'}
BUSY, CONFIG, DATA, IO, LATE, NOT_READY, NO_DEVICE, NOT_SUPPORTED, NO_MEMORY = (
    0x80000011, 0xc0000182, 0xc000009c, 0xc0000185, 0xc00000b5, 0xc00000a3, 0xc000000e, 0xc00000bb, 0xc000009a)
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
        self.before = dict(self.t.car)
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

    def irp(self, major, code=0, room=0):
        w = self.w
        stack = bytearray(0x24)
        stack[0] = major
        struct.pack_into('<III', stack, 8, room, 0, code)
        irp, at, buffer = w.block(b'\0' * 0x70), w.block(stack), w.block(b'\xee' * max(room, 1))
        w.poke(irp + 0x0c, buffer)
        w.poke(irp + 0x60, at)
        return irp, buffer, w.peek(self.driver + 0x38 + 4 * major)

    def send(self, major, code=0, room=0):
        irp, buffer, handler = self.irp(major, code, room)
        status = self.w.call(f'major {major}', handler, w_device(self.w), irp)
        need(irp in self.w.finished and self.w.finished[irp][0] == status, 'the request is not finished, or with another status')
        return status, self.w.read(buffer, max(room, 1)), self.w.finished[irp][1]

    def read(self):
        status, data, n = self.send(14, READ, SIZE)
        need(status == 0 and n == SIZE, f'reading: {status:#x}, {n} bytes')
        r = Reading(data)
        need(r.version == 1 and r.bytes == SIZE, 'version or size')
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
        need(not any(w.handles.values()), 'a handle left behind')
        need(w.lock is None or w.objects[w.lock]['set'] and not w.objects[w.lock]['refs'], 'the lock is taken or referenced for ever')
        need(self.t.car == self.before, f'clock registers changed: { {hex(k): hex(v) for k, v in self.t.car.items() if v != self.before[k]} }')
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
    for n in (1, 2, 3, 4):
        Session(maps_fail=n).load(NO_MEMORY)
    Session(no_device=True).load(0xc0000035)
    Session(no_link=True).load(0xc0000035)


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
              bad_bus=bad_bus, speeds=speeds, counting=counting, callers=callers, no_room=no_room, random_order=random_order)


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

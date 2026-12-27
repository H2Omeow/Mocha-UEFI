"""The display side of the Tegra K1 as the firmware leaves it: clock and power bits, window A of controller A, the frame buffer. The
registers come in two sets, one that is put together and one that is shown; a request takes over the new one at the end of a
frame. shown() answers what the panel shows at a place: position by the step registers, colour by the filter."""
import struct

from world import PAGE, RO, RW, SECOND, Wrong

W, H, PITCH = 1536, 2048, 6144
BYTES = PITCH * H
DC, CAR, PMC_PAGE = 0x54200000, 0x60006000, 0x7000e000   # U-Boot tegra.h, kernel iomap.h
FRAME_TIME = SECOND // 60
FIRST = {0x700: 1 << 30, 0x701: 0, 0x702: 0, 0x703: 12, 0x704: 0, 0x705: H << 16 | W, 0x706: H << 16 | PITCH, 0x707: 0, 0x708: 0,
         0x709: 0x10021002, 0x70a: PITCH, 0x70b: 0, 0x70c: 0}
FILTERS = [0x601 + i for i in range(16)] + [0x619 + i for i in range(16)]
MAY_WRITE = {0x700, 0x706, 0x707, 0x708, 0x709, *FILTERS}


class Hardware:
    def __init__(self, base=0xfb000000, **registers):
        self.base, self.machine, self.mapped, self.next = base, None, {}, 0xd0000000
        self.new = {**FIRST, **{r: 0x5a5a5a for r in FILTERS}, 0x800: base}
        self.new.update({int(k[1:], 16): v for k, v in registers.items() if k[0] == 'r'})
        self.active = dict(self.new)
        self.armed, self.pending = None, None
        self.header, self.access, self.int_status = 0x10, 0, 0
        self.clock, self.reset, self.power = 0x98409131, 0, 0x01fec15f     # as read on the tablet, the last one under Android
        self.boot = (base, W, H, W, 0, 5, 0)
        self.frame = bytes(range(256)) * (BYTES // 256)             # the firmware's picture
        self.stuck = False                                          # a request is never taken over
        self.writes, self.taken, self.switches = [], 0, []

    def boot_picture(self):
        return struct.pack('<Q6I', *self.boot) if self.boot else None

    # ---------------------------------------------------------------- mapping

    def map(self, pa, size, protect):
        u, at = self.machine.u, self.next
        self.next += -(-size // PAGE) * PAGE + 16 * PAGE
        if pa == self.base:
            if protect not in (0x404, 0x204):
                self.machine.wrong(f'the frame buffer with protection {protect:#x}')
            u.mem_map(at, size, RW)
            u.mem_write(at, self.frame[:size])
            if size != BYTES:
                self.machine.wrong(f'{size} bytes of the frame buffer')
        else:
            unit = {DC: (self.dc_read, self.dc_write, 0x3000), CAR: (self.car_read, self.no_write, PAGE),
                    PMC_PAGE: (self.pmc_read, self.no_write, PAGE)}.get(pa)
            if not unit or size != unit[2] or protect != 0x204:
                self.machine.wrong(f'mapping of {pa:#x}, {size} bytes, {protect:#x}')
            u.mmio_map(at, size, unit[0], None, unit[1], None)
        self.mapped[at] = (pa, size)
        return at

    def unmap(self, at, size):
        pa, given = self.mapped.pop(at, (0, 0))
        if not given or given != size:
            self.machine.wrong(f'unmapping of {at:#x}, {size} bytes')
        if pa == self.base:
            self.frame = bytes(self.machine.u.mem_read(at, BYTES))
        self.machine.u.mem_unmap(at, -(-size // PAGE) * PAGE)

    def picture(self):
        for at, (pa, _) in self.mapped.items():
            if pa == self.base:
                return bytes(self.machine.u.mem_read(at, BYTES))
        return self.frame

    # ---------------------------------------------------------------- registers

    def problem(self, what):
        """An exception does not get out of a callback of the emulator; it is raised again behind it."""
        self.machine.trouble = self.machine.trouble or what
        self.machine.u.emu_stop()

    def car_read(self, u, offset, size, _):
        return {0x004: self.reset, 0x010: self.clock}.get(offset, 0xbadca400)

    def pmc_read(self, u, offset, size, _):
        """The first KiB is the real-time clock. Version 1 looked there for the power controller and found 0 on the tablet."""
        return self.power if offset == 0x438 else 0 if offset < 0x400 else 0xbadbc000

    def no_write(self, u, offset, size, value, _):
        self.problem(f'a store to a clock or power register, {offset:#x}')

    def alive(self):
        if self.clock >> 27 & 3 != 3 or self.reset >> 27 & 3 or not self.power >> 18 & 1:
            self.problem('the display controller has no clock or no power: the tablet hangs here')

    def tick(self):
        if self.pending is not None and self.machine.now >= self.pending and not self.stuck:
            self.active = dict(self.armed)
            self.pending = None
            self.taken += 1
            self.switches.append((self.machine.now, dict(self.active)))

    def dc_read(self, u, offset, size, _):
        self.alive()
        self.tick()
        r = offset // 4
        if size != 4 or offset & 3:
            self.problem('a load that is no word')
        if r == 0x037:
            return self.int_status
        if r == 0x040:
            return self.access
        if r == 0x041:
            return 3 if self.pending is not None else 0
        if r == 0x042:
            return self.header
        if r in self.new:
            if self.header != 0x10:
                self.problem('window registers without window A chosen')
            return self.active[r] if self.access & 1 else self.new[r]
        self.problem(f'a load of register {r:#x}')
        return 0

    def dc_write(self, u, offset, size, value, _):
        self.alive()
        self.tick()
        r = offset // 4
        if size != 4 or offset & 3:
            self.problem('a store that is no word')
        self.writes.append((r, value))
        if r == 0x037:
            self.int_status &= ~value
        elif r == 0x040 and not value:
            self.access = 0
        elif r == 0x042 and value == 0x10:
            self.header = value
        elif r == 0x041 and value == 0x300:
            self.armed = dict(self.new)
        elif r == 0x041 and value == 0x003:
            if self.armed is None:
                self.problem('a request without an update')
            now = self.machine.now
            self.pending = now - now % FRAME_TIME + FRAME_TIME
        elif r in MAY_WRITE:
            if self.header != 0x10 or self.access:
                self.problem('a store to window registers without window A chosen')
            self.new[r] = value
        else:
            self.problem(f'a store of {value:#x} to register {r:#x}')

    # ---------------------------------------------------------------- what the eye sees

    def places(self, across):
        """For every column (or line) of the panel: the two columns (lines) of the picture that it is made of, and their weights."""
        a = self.active
        out, count = [], (W if across else H)
        step = a[0x709] & 0xffff if across else a[0x709] >> 16
        size = (a[0x706] & 0xffff) // 4 if across else a[0x706] >> 16
        at = a[0x707] & 0xffff if across else a[0x708] & 0xffff
        smooth = a[0x700] >> (8 if across else 10) & 1
        for _ in range(count):
            n, phase = at >> 12, at >> 8 & 15
            if smooth and across:
                f = a[0x601 + phase]
                first, second = f >> 8 & 0xff, f >> 16 & 0xff
                if f & 0xff0000ff or first + second != 128:
                    raise Wrong(f'filter {phase} is {f:#x}')
            elif smooth:
                first = a[0x619 + phase]
                second = 128 - first
                if not 0 <= first <= 128:
                    raise Wrong(f'filter {phase} is {first:#x}')
            else:
                first, second = 128, 0
            if n >= size or (second and n + 1 >= size):
                raise Wrong(f'the panel shows {"column" if across else "line"} {n} of a picture of {size}')
            out.append((n, first, n + 1 if second else n, second))
            at += step
        return out

    def size(self):
        """Of the picture in the frame buffer, as the controller sees it now."""
        self.tick()
        a = self.active
        if a[0x705] != H << 16 | W or a[0x704] or a[0x703] != 12 or a[0x70a] != PITCH or a[0x800] != self.base or \
           not a[0x700] >> 30 & 1:
            raise Wrong('the window is not on the panel as it was')
        return (a[0x706] & 0xffff) // 4, a[0x706] >> 16

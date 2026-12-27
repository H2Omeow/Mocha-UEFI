"""U-Boot's display start-up as it is in the linked firmware, run on models of the chips it talks to.

The code is the real one: driver model, the board's own tree, clock, reset, GPIO, regulator, display controller, DSI and panel
drivers. Made up here are the registers behind them, the time, and what the boot loader left behind. A block that has no
clock or is held in reset must not be touched; the model stops there, as the chip would.

What the panel gets to see is written down as a list of events (time in microseconds): its reset line, its supplies, the
commands on each of the two links, and when a link starts or stops sending pictures. judge() holds that list against the
rules of the panel. It knows nothing about the source.
"""
import functools, os, struct, tempfile, types
from pathlib import Path

CAR, GPIO, PMC, I2C1, I2C5 = 0x60006000, 0x6000d000, 0x7000e000, 0x7000c000, 0x7000d000
DC, DSI, MIPI = 0x54200000, (0x54300000, 0x54400000), 0x700e3000
PLLD, PLLD2, DSI_LP = 0x0d0, 0x4b8, (0x620, 0x624)
ENABLE, LOCK, OTHER_PLL = 1 << 30, 1 << 27, 1 << 25          # in the base word of a PLL; the last one picks the clock of a DSI block
# reset and clock registers by group of 32 numbers, and the numbers of the blocks (the TRM's, as in U-Boot's tables)
IN_RESET, CLOCK_ON = (0x004, 0x008, 0x00c, 0x358, 0x35c, 0x28c), (0x010, 0x014, 0x018, 0x360, 0x364, 0x280)
DISP1, DSIA, DSIB, MIPI_CAL = 27, 48, 82, 56
DIS_GATE = 18                                                 # power partition of the first display controller
# pins as (mode register, bit): direction is 0x10 behind it, level 0x20. The board's tree names them.
LINE = (GPIO + 0x10c, 1 << 3)                                 # H3, low holds the panel in reset
VSP, VSN, LIGHT = (GPIO + 0x200, 1 << 4), (GPIO + 0x408, 1 << 2), (GPIO + 0x60c, 1 << 4)      # I4, S2, BB4 (backlight chip)
FIRST, SECOND = (I2C5, 0x58), (I2C5, 0x59)                    # the two halves of the power chip
IO_DIR, IO_OUT, IO_CLEAR, IO_SET, IO_BIT = 0x81, 0x82, 0x84, 0x85, 1 << 4                     # its GPIO 4: VDDIO
LDO2, LDO5 = 0x52, 0x58                                       # AVDD; the supply of the DSI blocks. Bit 0 is on
MB = 1 << 20
TREE, HEAP, FB_TOP = 0x21000000, 0x30000000, 0x35000000


@functools.lru_cache(None)
def layout(fw, pfx, uboot):
    """Offsets and numbers of U-Boot's drivers, from the compiler that builds the firmware."""
    dsi = dict(ctrl='misc.dsi_ctrl', pwr='misc.dsi_pwr_ctrl', host='misc.host_dsi_ctrl', trigger='misc.dsi_trigger',
               status='misc.dsi_status', wr='misc.dsi_wr_data')
    names = {**{'gd_' + k: f'offsetof(gd_t, {k})' for k in ('fdt_blob', 'flags', 'bd', 'video_top', 'video_bottom')},
             'flags': 'GD_FLG_RELOC | GD_FLG_FULL_MALLOC_INIT | GD_FLG_DEVINIT', 'UCLASS_VIDEO': 'UCLASS_VIDEO',
             **{'dsi_' + k: f'offsetof(struct dsi_ctlr, {v})' for k, v in dsi.items()},
             'cal_ctrl': 'offsetof(struct mipi_ctlr, mipi_cal_ctrl)', 'cal_status': 'offsetof(struct mipi_ctlr, mipi_cal_status)',
             'cal_start': 'MIPI_CAL_CTRL_START', 'cal_done': 'MIPI_CAL_STATUS_DONE',
             'dev_priv': 'offsetof(struct udevice, priv_)', 'msg_size': 'sizeof(struct i2c_msg)',
             **{'msg_' + k: f'offsetof(struct i2c_msg, {k})' for k in ('addr', 'flags', 'len', 'buf')}, 'I2C_M_RD': 'I2C_M_RD',
             'POWER': 'DSI_POWER_CONTROL_ENABLE', 'VIDEO': 'DSI_CONTROL_VIDEO_ENABLE', 'GO': 'DSI_TRIGGER_HOST', 'FAST': 'DSI_HOST_CONTROL_HS'}
    with tempfile.TemporaryDirectory(prefix='mocha-screen-', dir=os.environ.get('MOCHA_TMP', '/var/tmp')) as tmp:
        src = Path(tmp) / 'screen.c'
        src.write_text('#include <dm.h>\n#include "drivers/video/tegra/dsi.c"\n#include "drivers/video/tegra/mipi.c"\n#include <i2c.h>\n'
                       '#include <video.h>\n#include <asm/global_data.h>\n#include <linux/stddef.h>\n'
                       'const unsigned int mm_offs[] __attribute__((section(".mmoffs"), used)) = {' + ', '.join(names.values()) + '};\n')
        fw.compile_object('drivers/video/tegra/.dsi.o.cmd', src, src.with_suffix('.o'), ('-I' + str(uboot), '-I' + str(uboot / 'drivers/video/tegra')))
        fw.run([pfx + 'objcopy', '-O', 'binary', '-j', '.mmoffs', src.with_suffix('.o'), src.with_suffix('.bin')])
        return types.SimpleNamespace(**dict(zip(names, struct.unpack(f'<{len(names)}I', src.with_suffix('.bin').read_bytes()))))


PLLS = (0x080, 0x090, 0x0a0, 0x0b0, 0x0c0, PLLD, 0x0e0, 0x0e8, PLLD2, 0x4e8, 0x4fc, 0x590, 0x5a4)      # their base words


def boot_loader(lay, other=lambda at: 0, early=False, dsia_from_pll2=False):
    """What a boot loader leaves that has its picture on the panel: a 12 MHz oscillator, running PLLs, the blocks of the display
    clocked, powered and sending, the pins of the panel driven high. other(address) is everything else, of which nothing is known.
    early: U-Boot finds the system clock as it wants it and leaves the clocks alone at first."""
    known = {CAR + 0x050: 8 << 28, PMC + 0x438: 1 << DIS_GATE, (*FIRST, LDO2): 1, (*FIRST, LDO5): 1, (*SECOND, IO_DIR): IO_BIT, (*SECOND, IO_OUT): IO_BIT,
             CAR + 0x028: 0x20002222 if early else 0x20003333}
    known.update({CAR + at: 0xffffffff for at in CLOCK_ON})
    known.update({CAR + at: 0 for at in IN_RESET})
    known.update({CAR + at: ENABLE | 408 << 8 | 12 for at in PLLS})
    known[CAR + PLLD] |= OTHER_PLL if dsia_from_pll2 else 0
    for base in DSI:
        known.update({base + lay.dsi_pwr: lay.POWER, base + lay.dsi_ctrl: lay.VIDEO})
    pins = {}
    for at, bit in (LINE, VSP, VSN, LIGHT):
        for k in (at, at + 0x10, at + 0x20):
            pins[k] = pins.get(k, 0) | bit
    return lambda at: known[at] if at in known else other(at) | pins.get(at, 0)


class Stopped(Exception):
    """The code did something the chips would not have survived."""


class Machine:
    """Registers, time, and what comes out of them at the panel."""
    def __init__(self, lay, left):
        self.lay, self.us, self.log, self.events, self.marks, self.said = lay, 0, [], [], [], ''      # marks: how long the log was at each event
        self.regs, self.left, self.unset = {}, left, {}
        self.fifo, self.chips = {0: [], 1: []}, {}
        self.failed, self.seen = None, {}

    # what a register holds that nobody has written yet: the boot loader's choice
    def value(self, at):
        if at not in self.regs:
            self.regs[at] = self.unset[at] = self.left(at) & 0xffffffff
        return self.regs[at]

    def bit(self, table, number):
        return self.value(CAR + table[number // 32]) >> number % 32 & 1

    def alive(self, number):
        return self.bit(CLOCK_ON, number) and not self.bit(IN_RESET, number)

    def event(self, *what):
        self.events.append([self.us, *what])
        self.marks.append(len(self.log))

    def pin(self, pin, before):
        """Level of a pin; one that is not driven keeps what it had."""
        at, bit = pin
        return int(bool(self.value(at + 0x20) & bit)) if self.value(at) & self.value(at + 0x10) & bit else before

    def look(self):
        """What the panel sees now, noted down where it differs from before. The boot loader's picture is on it at the start."""
        lay, was = self.lay, self.seen
        low, high = (lambda at: self.register(FIRST, at)), (lambda at: self.register(SECOND, at))
        held = high(IO_DIR) & IO_BIT
        now = {'reset line': self.pin(LINE, was.get('reset line', 1)), 'VSN': self.pin(VSN, was.get('VSN', 1)), 'VSP': self.pin(VSP, was.get('VSP', 1)),
               'VDDIO': int(bool(high(IO_OUT) & IO_BIT)) if held else was.get('VDDIO', 1), 'AVDD': low(LDO2) & 1,
               'DSI supply': low(LDO5) & 1, 'backlight supply': self.pin(LIGHT, was.get('backlight supply', 1))}
        for link, base in enumerate(DSI):
            now[f'pictures {link}'] = int(bool(self.alive((DSIA, DSIB)[link]) and self.value(base + lay.dsi_pwr) & lay.POWER and
                                               self.value(base + lay.dsi_ctrl) & lay.VIDEO))
        for what, level in now.items():
            if was.get(what) != level:
                self.event(what, level)
        self.seen = now

    def guard(self, at):
        """The block behind an address has to be able to answer."""
        for base, number, name in ((DC, DISP1, 'display controller'), (DSI[0], DSIA, 'DSI-A'), (DSI[1], DSIB, 'DSI-B'), (MIPI, MIPI_CAL, 'MIPI calibration')):
            if base <= at < base + (0x1000 if base == MIPI else 0x40000):
                if not self.alive(number):
                    raise Stopped(f'{name} touched at {at:#x} without a clock or in reset')
                if base == DC and not self.value(PMC + 0x438) >> DIS_GATE & 1:
                    raise Stopped('display controller touched without power')

    def read(self, at):
        lay = self.lay
        self.guard(at)
        value = self.value(at)
        if at in (CAR + PLLD, CAR + PLLD2, CAR + 0x080, CAR + 0x090, CAR + 0x0a0, CAR + 0x0c0, CAR + 0x0e0):
            value = value & ~LOCK | (LOCK if value & ENABLE else 0)
        for link, base in enumerate(DSI):
            if at == base + lay.dsi_trigger:
                value = 0                                     # sent at once
            if at == base + lay.dsi_status:
                value = 0
        if at == MIPI + lay.cal_status:
            value = lay.cal_done if self.value(MIPI + lay.cal_ctrl) & lay.cal_start else 0
        self.log.append((self.us, 'r', at, value))
        return value

    def write(self, at, value):
        lay = self.lay
        self.guard(at)
        self.log.append((self.us, 'w', at, value))
        if at == PMC + 0x430 and value & 0x100:               # toggle a power partition
            self.regs[PMC + 0x438] = self.value(PMC + 0x438) ^ 1 << (value & 0x1f)
        blocks = ((DSI[0], DSIA, 0x200), (DSI[1], DSIB, 0x200), (DC, DISP1, 0x2000))
        before = [self.bit(IN_RESET, number) for _, number, _ in blocks]
        self.regs[at] = value
        for (base, number, size), was in zip(blocks, before):
            if self.bit(IN_RESET, number) and not was:        # a reset clears the block; what it holds then is taken as 0
                self.regs.update(dict.fromkeys(range(base, base + size, 4), 0))
                if base in DSI:
                    self.fifo[DSI.index(base)] = []
        for link, base in enumerate(DSI):
            if at == base + lay.dsi_wr:
                self.fifo[link].append(value)
            if at == base + lay.dsi_trigger and value & lay.GO:
                self.packet(link, base)
        self.look()

    def packet(self, link, base):
        head, *rest = self.fifo[link]
        self.fifo[link] = []
        kind, a, b = head & 0xff, head >> 8 & 0xff, head >> 16 & 0xff
        if kind in (0x05, 0x15):
            data = [a] if kind == 0x05 else [a, b]
        elif kind == 0x39:
            data = list(b''.join(struct.pack('<I', w) for w in rest)[:a | b << 8])
        else:
            raise Stopped(f'packet of type {kind:#x}')
        speed = 'fast' if self.value(base + self.lay.dsi_host) & self.lay.FAST else 'slow'
        if not self.value(base + self.lay.dsi_pwr) & self.lay.POWER:
            raise Stopped('a command while the link is switched off')
        self.event('command', link, data, speed)

    def register(self, chip, at):
        """A register of a chip on an I2C bus."""
        regs = self.chips.setdefault(chip, {})
        if at not in regs:
            regs[at] = self.unset[(*chip, at)] = self.left((*chip, at)) & 0xff
        return regs[at]

    # one message at a time: 9 bits a byte at 100 kHz
    def message(self, bus, chip, reads, data):
        regs = self.chips.setdefault((bus, chip), {})
        self.us += 90 * (len(data) + 1)
        if reads:
            pointer = regs.get('pointer', 0)
            out = [self.register((bus, chip), pointer + i) for i in range(len(data))]
            self.log.append((self.us, 'ir', (bus, chip, pointer), tuple(out)))
            return bytes(out)
        regs['pointer'] = data[0]
        if len(data) > 1:
            self.log.append((self.us, 'iw', (bus, chip, data[0]), tuple(data[1:])))
            for i, b in enumerate(data[1:]):
                regs[data[0] + i] = b
            if (bus, chip) == SECOND and data[0] in (IO_CLEAR, IO_SET):
                old = self.register(SECOND, IO_OUT)
                regs[IO_OUT] = old | data[1] if data[0] == IO_SET else old & ~data[1]
            if bus == I2C1:
                self.event('backlight chip', data[0], *data[1:])
            self.look()
        return b''


def start(board, image, symbols, tree, lay, left, bus_id):
    """Run U-Boot from its first clock set-up to the first picture. board: the module with Replay; left(address): what the
    boot loader left there; bus_id: where tegra_i2c.c keeps the number of a bus. Returns the machine."""
    from unicorn import UcError
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_LR, UC_ARM_REG_PC
    vm, now = board.Replay(image, symbols), Machine(lay, left)
    uc = vm.uc
    uc.mem_write(vm.s['__bss_start'], bytes(vm.s['__bss_end'] - vm.s['__bss_start']))      # start.S clears it; the tree is appended there
    uc.mem_map(TREE, MB)
    uc.mem_write(TREE, tree)
    uc.mem_map(HEAP, FB_TOP - HEAP)

    def back(r0=0, r1=None):
        uc.reg_write(UC_ARM_REG_R0, r0 & 0xffffffff)
        if r1 is not None:
            uc.reg_write(UC_ARM_REG_R1, r1)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def fails(e):
        now.failed = now.failed or e
        uc.emu_stop()

    def page(base, size):
        def read(_, offset, n, __):
            try:
                if n != 4:
                    raise Stopped(f'{n} bytes read at {base + offset:#x}')
                return now.read(base + offset)
            except Stopped as e:
                fails(e)
                return 0

        def write(_, offset, n, value, __):
            try:
                if n != 4:
                    raise Stopped(f'{n} bytes written at {base + offset:#x}')
                now.write(base + offset, value)
            except Stopped as e:
                fails(e)
        uc.mmio_map(base, size, read, None, write, None)
    for base, size in ((CAR, 0x1000), (GPIO, 0x1000), (PMC, 0x1000), (I2C1, 0x1000), (I2C5, 0x1000), (0x70000000, 0x4000), (DC, 0x40000),
                       (DSI[0], 0x40000), (DSI[1], 0x40000), (MIPI, 0x1000)):
        page(base, size)

    def waits(us, *_):
        now.us += us
        return 0

    def clock(*_):
        now.us += 1
        return now.us

    def ticks(*_):
        now.us += 1
        t = now.us * 12
        uc.reg_write(UC_ARM_REG_R1, t >> 32)
        return t

    def millis(base, *_):
        now.us += 1
        return now.us // 1000 - base

    def text(at, *_):
        now.said += bytes(uc.mem_read(at, 400)).split(b'\0')[0].decode('utf-8', 'replace')
        return 0

    def transfer(bus, msgs, count, _):
        regs = {0: I2C5, 1: I2C1}
        number = vm.get(vm.get(bus + lay.dev_priv) + bus_id)
        try:
            for i in range(count):
                m = msgs + i * lay.msg_size
                chip, flags, n, buf = (vm.get(m + o) for o in (lay.msg_addr, lay.msg_flags, lay.msg_len, lay.msg_buf))
                if flags & lay.I2C_M_RD:
                    uc.mem_write(buf, now.message(regs[number], chip, True, bytes(n)))
                else:
                    now.message(regs[number], chip, False, bytes(uc.mem_read(buf, n)))
        except (Stopped, KeyError) as e:
            fails(e)
        return 0
    for name, how in dict(udelay=waits, __udelay=waits, timer_get_us=clock, get_ticks=ticks, get_timer=millis, puts=text, tegra_i2c_xfer=transfer).items():
        vm.intercept(name, how)
    for name in ('flush_dcache_all', 'flush_dcache_range', 'invalidate_dcache_range', 'mmu_set_region_dcache_behaviour', 'putc', 'schedule'):
        vm.intercept(name, lambda *_: 0)

    vm.intercept('hang', lambda *_: fails(Stopped(f'U-Boot gave up: {now.said[-300:]!r}')) or 0)

    def call(name, *args, count=400_000_000):
        try:
            result = vm.run(vm.s[name], args, count=count)
        except (UcError, ValueError) as e:
            if now.failed:
                raise now.failed from None
            raise Stopped(f'{name}: {e} at pc {uc.reg_read(UC_ARM_REG_PC):#x}, lr {uc.reg_read(UC_ARM_REG_LR):#x}; said {now.said[-300:]!r}') from None
        if now.failed:
            raise now.failed
        return result
    now.vm, now.call = vm, call
    vm.put(board.GD + lay.gd_fdt_blob, TREE)
    vm.put(board.GD + lay.gd_flags, lay.flags)
    vm.put(board.GD + lay.gd_bd, board.SCRATCH + 0x3800)
    vm.put(board.GD + lay.gd_video_top, FB_TOP)
    vm.put(board.GD + lay.gd_video_bottom, FB_TOP - 48 * MB)
    now.look()
    if not call('clock_early_init_done'):
        now.event('step', 'clock_early_init')
        call('clock_early_init')
    call('event_init')
    call('mem_malloc_init', HEAP, 16 * MB)
    got = call('dm_init_and_scan', 0)
    got = got or call('dm_autoprobe')
    if got:
        raise Stopped(f'the driver model did not start: {got:#x}; said {now.said[-300:]!r}')
    call('clock_init')
    call('clock_verify')
    call('stdio_init_tables')
    now.event('step', 'display')
    got = call('uclass_first_device_err', lay.UCLASS_VIDEO, board.SCRATCH + 0x3900)
    if got:
        raise Stopped(f'the display did not start: {got:#x}; said {now.said[-300:]!r}')
    now.event('step', 'done')
    return now


MS = 1000
COMMANDS = [[0x11], [0x51, 0xff], [0x55, 0x01], [0x53, 0x2c], [0x29]]


def judge(events):
    """The rules for this panel that the events break, in words. The order and the times are those of the vendor's own driver
    (arch/arm/mach-tegra/panel-s-wqxga-7-9-x6.c: off is reset, 10 ms, VSN, 10 ms, VSP, 10 ms; on is 12 ms after each supply, then
    the reset line high, low and high again, 1 to 3 ms each, then 32 ms) and of the commands in its tree (120 ms after "exit sleep"). One rule is our own: a supply that went
    off stays off for 100 ms, so that it runs empty. The vendor's driver names no time; there the screen was off in between."""
    bad = []

    def rule(good, text):
        if not good:
            bad.append(text)

    def times(what, level):
        return [e[0] for e in events if e[1] == what and e[2] == level and e[0] > 0]
    pictures = [[times(f'pictures {link}', level) for level in (0, 1)] for link in (0, 1)]
    falls, rises = times('reset line', 0), times('reset line', 1)
    commands = [e for e in events if e[1] == 'command']
    if not (falls and rises and len(falls) == len(rises) and commands and all(off and on for off, on in pictures)):
        return ['the panel is not reset, gets no commands or no pictures']
    down, up, first = falls[0], rises[-1], commands[0][0]
    for link, (off, on) in enumerate(pictures):
        rule(len(off) == len(on) == 1, f'link {link}: pictures stop {len(off)} times and start {len(on)} times')
        rule(off[0] <= down, f'link {link}: pictures while the panel is reset')
        rule(on[-1] >= commands[-1][0], f'link {link}: pictures before the last command')
    rule(pictures[0][1] == pictures[1][1], 'the two links do not start together')
    supplies = {n: (times(n, 0), times(n, 1)) for n in ('VSN', 'VSP', 'VDDIO', 'AVDD')}
    for name, (off, on) in supplies.items():
        rule(len(off) == len(on), f'{name} is not on at the end')
        rule(all(any(f + 9.9 * MS <= t < r for f, r in zip(falls, rises)) for t in off), f'{name} goes off without 10 ms of reset before it')
        rule(all(not any(r < t < first for r in rises) for t in off + on), f'{name} changes after the reset')
        rule(all(b - a >= 100 * MS for a, b in zip(off, on)), f'{name} is off for only ' + ', '.join(f'{(b - a) / MS:.1f} ms' for a, b in zip(off, on)))
    order = [min(supplies[n][0], default=None) for n in ('VSN', 'VSP', 'VDDIO')]
    if None not in order:
        rule(order[0] + 9.9 * MS <= order[1] and order[1] + 9.9 * MS <= order[2], 'not off in the order VSN, VSP, VDDIO, 10 ms apart')
    order = [max(supplies[n][1], default=None) for n in ('VDDIO', 'VSP', 'VSN')]
    if None not in order:
        rule(order[0] + 11.9 * MS <= order[1] and order[1] + 11.9 * MS <= order[2], 'not on in the order VDDIO, VSP, VSN, 12 ms apart')
        rule(rises[0] > order[2], 'out of reset before the last supply is on')
    rule(all(r - f >= MS for f, r in zip(falls, rises)), 'reset held for less than 1 ms: ' + ', '.join(f'{r - f} us' for f, r in zip(falls, rises)))
    rule(all(f - r >= MS for r, f in zip(rises, falls[1:])), 'the reset line is high for less than 1 ms before the last pulse')
    rule(first - up >= 32 * MS, f'first command {first - up} us after the reset')
    for link in (0, 1):
        mine = [e for e in commands if e[2] == link]
        rule([e[3] for e in mine] == COMMANDS and all(e[4] == 'slow' for e in mine), f'link {link}: commands {[e[3] for e in mine]}')
        rule(len(mine) > 1 and mine[1][0] - mine[0][0] >= 120 * MS, f'link {link}: less than 120 ms after "exit sleep"')
    lit = times('backlight supply', 1)
    rule(lit and lit[-1] >= max(on[-1] for _, on in pictures), 'the backlight is on before the pictures')
    dark = times('backlight supply', 0)
    rule(dark and dark[0] <= down, 'the backlight is still on when the panel is reset')
    return bad

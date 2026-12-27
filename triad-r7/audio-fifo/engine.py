#!/usr/bin/python3 -B
"""Which half of the buffer does the 15035 audio engine write after each wake-up?

The two routines of Windows' own AUDIOKSE.dll that decide this run as ARM code (read from install.wim, nothing is
kept): 0xe09c turns the driver's latency answer into an offset, 0xdfa0 picks the half from play position + offset.
Position, latency, interrupt and notification come from the driver's own ARM code; the DMA counter and the TX FIFO
fill level are modelled. Host only."""
import json
import struct
import sys
from hashlib import sha256
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.append(str(ROOT / 'windows-desktop'))
from deploy_media import run as archive_command
import regress

WIM, DLL = ROOT / '.deps/windows-media/15035-arm32/sources/install.wim', 'Windows/System32/AUDIOKSE.dll'
DLL_SHA = '7cf3e8cfa2ae9a1f0699e6573ca09a1b3c67cfe22df2b78a3df1e8d5ddb1057b'
LATENCY, PICK, IOCTL, MEMSET = 0xe09c, 0xdfa0, 0xfda8, 0x14f98
PERIOD, RING, FRAME = 1920, 3840, 4                    # 10 ms halves, stereo 16 bit
FIFO_WORDS, FREE_WHEN_PLAYING = 64, 5                  # 5 free words: field record of the tablet (apbif_08 0x05080000)
WAKES_US = (20, 100, 300, 600, 1000, 1150, 1300, 2000, 5000, 9000)
STACK, OBJ, SLOT, STOP = 0x30000000, 0x31000000, 0x31001000, 0x32000000


def need(ok, message):
    if not ok:
        raise ValueError(message)


class Engine:
    """The two Windows routines around one hand-made endpoint object."""
    def __init__(self, dll, latency):
        import pefile
        from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
        from unicorn.arm_const import UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC
        pe = pefile.PE(data=dll, fast_load=True)
        self.base, image = pe.OPTIONAL_HEADER.ImageBase, pe.get_memory_mapped_image()
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(self.base, (len(image) + 0xffff) & ~0xffff)
        u.mem_write(self.base, bytes(image))
        for address in (STACK, OBJ, STOP):
            u.mem_map(address, 0x10000)
        u.reg_write(UC_ARM_REG_C1_C0_2, u.reg_read(UC_ARM_REG_C1_C0_2) | 0xf << 20)
        u.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        self.latency, self.asked = latency, 0
        u.hook_add(UC_HOOK_CODE, self.ioctl, begin=self.base + IOCTL, end=self.base + IOCTL)
        u.hook_add(UC_HOOK_CODE, self.memset, begin=self.base + MEMSET, end=self.base + MEMSET)     # an import
        for offset, value in {0x18: FRAME, 0x30: PERIOD, 0x34: RING, 0x38: 0, 0x3c: 1, 0x290: SLOT}.items():
            u.mem_write(OBJ + offset, struct.pack('<I', value))     # "pointers" to half 0 and half 1 are just 0 and 1
        u.mem_write(OBJ + 0x1c, struct.pack('<f', 48000.0))
        need(self.call(LATENCY) == 0 and self.asked == 1, 'latency routine failed')
        self.offset = struct.unpack('<I', u.mem_read(OBJ + 0x1c0, 4))[0]

    def memset(self, u, *_):
        from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2
        u.mem_write(u.reg_read(UC_ARM_REG_R0), bytes([u.reg_read(UC_ARM_REG_R1) & 255]) * u.reg_read(UC_ARM_REG_R2))
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def ioctl(self, u, *_):
        from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R2, UC_ARM_REG_SP
        out, size = struct.unpack('<2I', u.mem_read(u.reg_read(UC_ARM_REG_SP), 8))
        prop = bytes(u.mem_read(u.reg_read(UC_ARM_REG_R2), 24))
        need(size == 12 and prop.hex() == '8ca455a8782f29479051196874' + '6b9eef' + '0200000001000000', 'not the HWLATENCY query')
        u.mem_write(out, self.latency)
        self.asked += 1
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def call(self, rva):
        from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP
        self.u.reg_write(UC_ARM_REG_SP, STACK + 0x8000)
        self.u.reg_write(UC_ARM_REG_R0, OBJ)
        self.u.reg_write(UC_ARM_REG_LR, STOP | 1)
        self.u.emu_start(self.base + rva | 1, STOP, count=200000)
        need(self.u.reg_read(UC_ARM_REG_PC) == STOP, 'Windows routine did not return')
        return self.u.reg_read(UC_ARM_REG_R0)

    def pick(self, position):
        self.u.mem_write(SLOT + 0x20, struct.pack('<Q', position))
        half = self.call(PICK)
        need(half in (0, 1), 'no half chosen')
        return half


def driver(d1, boot, name, sys_sha):
    """The linked driver with a 20 ms buffer and two notifications, playing."""
    mod = d1.helper('triad-r7/audio-buffer-latch/lifecycle.py')
    link = boot.load(name, sys_sha)
    symbols = (link['folder'] / 'MochaAud.map').read_text('ascii').replace('\r\n', '\n')
    image = mod.DriverImage(link['blob'])
    quiet = {mod.map_address(symbols, n, image, 'codec.obj'): n for n in ('MochaDiagSnapshot', 'MochaDiagSave')}

    class Playback(mod.Playback):
        def __init__(self, *args):
            super().__init__(*args)
            self.targets.update(quiet)
            self.registers[mod.APBIF, 8] = FIFO_WORDS << 24

        def api(self, name, *args):
            return 0 if name in quiet.values() else super().api(name, *args)

        def on(self, region):
            return bool(self.registers.get((region, 0), 0) & mod.ENABLE)

        def mmwrite(self, cpu, offset, size, value, region):
            if (region, offset) == (mod.CHANNEL, 0) and value & mod.ENABLE and not self.on(region):
                self.transferred = self.part = 0                    # the counter starts with the channel
            super().mmwrite(cpu, offset, size, value, region)

        def advance_time(self, us):
            """192 bytes per ms; the interrupt routine runs at the end of every bank, as on the board."""
            while us > 0:
                playing, step = self.on(mod.I2S) and self.on(mod.CHANNEL), us
                if playing:
                    left = (PERIOD - self.transferred % PERIOD) * 1000 - self.part
                    step = min(us, -(-left // 192))
                    total = step * 192 + self.part
                    before, self.part = self.transferred // PERIOD, total % 1000
                    self.transferred += total // 1000
                self.us += step
                us -= step
                if playing and self.transferred // PERIOD > before:
                    need(mod.IRQ not in self.locks, 'end of a bank while the interrupt is locked out')
                    self.registers[mod.CHANNEL, 4] = mod.EOC
                    need(self.call(self.board['DmaInterrupt'], mod.IRQ, mod.HW) == 1, 'interrupt not claimed')

    h = Playback(image, symbols, json.loads((link['folder'] / 'arm-layout.json').read_text()))
    h.symbols_text = symbols
    h.allocate(RING, 2, RING, 0)
    for state in (mod.ACQUIRE, mod.PAUSE, mod.RUN):
        need(h.state(state) == 0, 'could not start')
    need(h.method(h.stream, 13, mod.EVENT) == 0, 'notification event')
    need(h.field('period', 4) == PERIOD and h.field('bytes', 4) == RING, 'buffer is not two 10 ms halves')
    h.registers[mod.APBIF, 8] = FREE_WHEN_PLAYING << 24
    h.u.mem_write(mod.OUT, b'\xee' * 12)
    h.method(h.stream, 8, mod.OUT)
    return mod, h, bytes(h.u.mem_read(mod.OUT, 12))


def follow(d1, boot, dll, name, sys_sha):
    mod, h, latency = driver(d1, boot, name, sys_sha)
    engine = Engine(dll, latency)
    start_us, rows = h.us, {us: [] for us in WAKES_US}
    need(h.transferred == 0, 'stream does not begin at the start of the buffer')
    for period in range(1, 7):
        told = h.notifications
        need(not h.dpc_queued, 'notification before the end of the bank')
        h.advance_time(start_us + period * 10000 - h.us)
        need(h.transferred == period * PERIOD and h.dpc_queued, 'no interrupt at the end of the bank')
        h.dpc_queued = False
        h.call(h.board['PeriodDpc'], mod.HW + 0x40, mod.HW, 0, 0)
        need(h.notifications == told + 1, 'Windows was not told once')
        came = h.us
        for us in WAKES_US:
            h.advance_time(came + us - h.us)
            need(h.method(h.stream, 5, mod.OUT) == 0, 'position')
            play = struct.unpack('<Q', h.u.mem_read(mod.OUT, 8))[0]
            lap = (h.transferred - 4 * FIFO_WORDS) // RING * RING if h.transferred > 4 * FIFO_WORDS else 0
            position = lap + play + (RING if lap + play + RING <= h.transferred else 0)
            need(0 <= h.transferred - position <= 4 * FIFO_WORDS + 16, 'position model')
            rows[us].append((engine.pick(position), h.transferred // PERIOD % 2))
    return dict(latency_reported=dict(zip(('fifo_bytes', 'chipset_100ns', 'codec_100ns'), struct.unpack('<3I', latency))),
                offset_used_by_windows=engine.offset,
                wake_after_interrupt_us={str(us): 'writes the half being played' if all(a == b for a, b in v) else
                                         'writes the free half' if all(a != b for a, b in v) else 'mixed'
                                         for us, v in rows.items()})


def run():
    mod = regress.load()
    d1 = mod.load_d1()
    boot = d1.helper('triad-r7/audio-boot-start/check.py')
    dll = archive_command('wimlib-imagex', 'extract', str(WIM), 1, DLL, '--to-stdout', '--no-acls').stdout
    need(sha256(dll).hexdigest() == DLL_SHA, 'another AUDIOKSE.dll')
    old, new = follow(d1, boot, dll, *mod.NEW), follow(d1, boot, dll, *regress.NEW)
    bad = [us for us, what in old['wake_after_interrupt_us'].items() if what == 'writes the half being played']
    need(bad == [str(us) for us in WAKES_US if us * 0.192 < (FIFO_WORDS - FREE_WHEN_PLAYING) * 4], 'old driver: %r' % old)
    need(set(new['wake_after_interrupt_us'].values()) == {'writes the free half'}, 'new driver: %r' % new)
    return dict(windows_file=dict(name=DLL, sha256=DLL_SHA), previous_driver=old, this_driver=new)


if __name__ == '__main__':
    print(json.dumps(run(), indent=1))

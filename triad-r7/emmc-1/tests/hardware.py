"""What the driver talks to, for the emulator: the chip, the controller in front of it, and the board as ACPI describes it.
All of it is strict. What the standards do not allow, what the tablet would not survive and what would change the chip ends the test."""
import heapq
import struct
import uuid

from small_windows import INTERNAL, DEVICE_CONTROL, MORE, NOT_FOUND, NOT_SUPPORTED, PENDING, PNP, POWER, SYSTEM_CONTROL, START, QUERY_CAPABILITIES, need

ACPI_BUS = uuid.UUID('d7b46895-001a-4942-891f-a7d46610a843')
STATES = 'idle ready ident stby tran data'.split()
FLAGS = {None: 0x00, 'R1': 0x1a, 'R1b': 0x1b, 'R2': 0x09, 'R3': 0x02}       # of the command register: length of the answer and what to check in it
ANSWERED, DONE, READ_READY, ERROR = 1, 2, 0x20, 0x8000
COMMAND_TIMEOUT, COMMAND_CRC, DATA_TIMEOUT, DATA_CRC, DATA_END = (1 << 16 + n for n in (0, 1, 4, 5, 6))


class Chip:
    """An eMMC by JEDEC JESD84-B51, as far as reading goes. Writing is not there: such a command must never come."""

    def __init__(self, sectors, content, wake=3, boot=32, revision=7, types=0x57):
        """content(n): the 512 bytes of a sector. wake: how often it is asked before it is ready."""
        self.sectors, self.content, self.wake, self.unit = sectors, content, wake, 1 if sectors > 0x400000 else 512          # unit: a small chip counts in bytes
        e = self.fresh = bytearray(512)
        for at, v in {179: 0x48, 192: revision, 194: 2, 196: types, 212: sectors & 255, 213: sectors >> 8 & 255, 214: sectors >> 16 & 255, 215: sectors >> 24, 221: 1, 224: 1, 226: boot, 168: 4, 231: 0x55, 241: 10,
                      248: 25, 252: 1, 249: 0, 250: 1, 217: 0x13, 223: 1, 230: 0, 232: 1, 160: 7, 500: 1, 501: 32, 502: 1, 503: 1, 505: 1, 504: 1, 307: 1, 308: 1}.items(): e[at] = v
        self.cid = bytes.fromhex('5b' '01' '78563412' '08')[::1] + b'EMMC01'[::-1] + bytes((0x00, 0x01, 0x15))      # from bit 8 on: date, serial number, version, name, maker
        csd = (3 << 126 | 4 << 122 | 0x27 << 112 | 1 << 104 | 0x32 << 96 | 0x8f5 << 84 | 9 << 80 | 0xfff << 62 | 7 << 47 | 0x1f << 42 | 0x1f << 37 | 0xf << 32 | 1 << 31 | 2 << 26 | 9 << 22) >> 8
        self.csd = csd.to_bytes(15, 'little')
        self.heard, self.stops_for_nothing, self.reads = [], 0, []
        self.power_on()

    def power_on(self): self.state, self.asked, self.address, self.width, self.fast, self.ext, self.next, self.many = 'idle', 0, 1, 1, False, bytearray(self.fresh), None, False
    def status(self): return STATES.index(self.state) << 9 | (0x100 if self.state in ('stby', 'tran') else 0)

    def hear(self, index, argument, khz):
        """Gives the kind of the answer and the answer. Kind '-' is no answer, although one belongs to the command."""
        self.heard.append((index, argument)); s = self.state
        need(khz <= (400 if s in ('idle', 'ready', 'ident') else 52000 if self.fast else 26000), f'CMD{index} at {khz} kHz in state {s}')
        def when(*states): need(s in states, f'CMD{index} {argument:#x} in state {s}')
        def mine(): need(argument == self.address << 16, f'CMD{index} for {argument:#x}, but the chip is {self.address:#x}')
        if index == 0: need(argument == 0, 'CMD0'); self.power_on(); return None, 0
        if index == 1:
            when('idle'); need(argument >> 30 == 1, 'CMD1 without sectors'); self.asked += 1
            ocr = 0xff8080 | (self.unit == 1) << 30
            if self.asked <= self.wake: return 'R3', ocr
            self.state = 'ready'; return 'R3', ocr | 1 << 31
        if index == 2 and s == 'idle': return '-', 0            # the port goes on although the chip has never been ready
        if index == 2: when('ready'); self.state = 'ident'; return 'R2', self.cid
        if index == 3: when('ident'); need(argument >> 16 and not argument & 0xffff, 'address'); r = self.status(); self.address = argument >> 16; self.state = 'stby'; return 'R1', r
        if index == 7:
            if argument >> 16 == self.address: when('stby'); r = self.status(); self.state = 'tran'; return 'R1', r
            when('tran', 'stby'); self.state = 'stby'; return None, 0
        if index in (9, 10): when('stby'); mine(); return 'R2', self.csd if index == 9 else self.cid
        if index == 13: when('stby', 'tran', 'data'); mine(); return 'R1', self.status()
        if index == 12:
            if s == 'tran': self.stops_for_nothing += 1; return '-', 0         # by the standard it does not answer then
            when('data'); r = self.status(); self.state, self.next = 'tran', None; return 'R1', r
        when('tran'); r = self.status()
        if index == 16: need(argument == 512, 'CMD16'); return 'R1', r
        if index == 6: self.switch(argument); return 'R1b', r
        if index == 8: need(not argument & 0xffff, 'CMD8'); self.state, self.many, self.next = 'data', False, 'ext'; return 'R1', r
        if index in (17, 18):
            at = argument // self.unit; need(argument % self.unit == 0 and at < self.sectors, f'sector {at}'); self.state, self.many, self.next = 'data', index == 18, at; self.reads.append(at); return 'R1', r
        raise AssertionError(f'CMD{index} {argument:#x} reached the chip')

    def switch(self, argument):
        access, at, value = argument >> 24, argument >> 16 & 255, argument >> 8 & 255
        need(access == 3 and at in (175, 183, 185, 187), f'CMD6 {argument:#x} reached the chip')
        if at == 183: need(value <= 2, 'width'); self.width = (1, 4, 8)[value]
        if at == 185: need(value <= 1, 'timing'); self.fast = value == 1
        if at != 183: self.ext[at] = value                                      # the width cannot be read back

    def block(self):
        need(self.state == 'data', 'sends nothing'); n = self.next
        if n == 'ext': data = bytes(self.ext)
        else: need(n < self.sectors, 'reads past the end'); data = self.content(n); self.next = n + 1
        if not self.many: self.state, self.next = 'tran', None
        need(len(data) == 512, 'sector'); return data


class Host:
    """A controller by the SD Host Controller standard, version 3. tegra: with the ways of the Tegra K1."""

    def __init__(self, w, chip, tegra=True, base=0x700b0600, hz=48_000_000, capabilities=0x376cd08c, done='late', version=0x0303):
        """done: whether the end of a transfer is told when the last block has arrived ('early'), some moment after that ('soon'), when it has been read ('late'), or
        now so and now so ('either')."""
        self.w, self.chip, self.tegra, self.base, self.hz, self.capabilities, self.done, self.version = w, chip, tegra, base, hz, capabilities, done, version
        self.clocked, self.heap, self.order, self.faults, self.touched, self.at, self.used, self.missed, self.patience = not tegra, [], 0, [], 0, 0, set(), None, None
        self.reset_all()

    def reset_all(self):
        self.heap, self.heap_ids = [e for e in self.heap if e[2] == 'reset'], None
        self.argument = self.blocks = self.last = self.host = self.power = self.clock = self.timeout = self.events = self.enabled = self.signals = self.vendor = 0
        self.response, self.resetting, self.command_busy, self.lines_busy, self.reading = bytes(16), 0, False, False, None

    # ---- time ----
    def later(self, ns, kind, what): self.order += 1; heapq.heappush(self.heap, (self.at + max(1, int(ns)), self.order, kind, what))
    def forget(self, *kinds): self.heap = [e for e in self.heap if e[2] not in kinds]; heapq.heapify(self.heap)
    def next_due(self): return self.heap[0][0] if self.heap else None
    def advance(self):
        while self.heap and self.heap[0][0] <= self.w.ns: self.at, _, _, what = heapq.heappop(self.heap); what()
        self.at = self.w.ns
    def line(self): self.advance(); return self.clocked and bool(self.events & self.signals & ~ERROR)
    def happens(self, bits): self.events |= bits & self.enabled

    # ---- registers ----
    def alive(self, at): need(self.clocked, f'register {at:#x} without a clock: here the tablet would stop for good'); self.touched += 1; self.advance()

    def read(self, at, n):
        if at == 0x20 and self.reading and self.reading['at']: return self.port()           # in the middle of a block nothing else happens
        self.alive(at); need(at % n == 0, f'{n} bytes at {at:#x}')
        if at == 0x20: need(n == 4, 'data port'); return self.port()
        return self.word(at & ~3) >> 8 * (at & 3) & (1 << 8 * n) - 1

    def word(self, at):
        if 0x10 <= at < 0x20: return struct.unpack_from('<I', self.response, at - 0x10)[0]
        if at == 0x24: r = self.reading; return 0x01ff0000 | self.command_busy | self.lines_busy << 1 | bool(r) << 9 | bool(r and r['here']) << 11
        words = {0x04: self.blocks, 0x08: self.argument, 0x0c: self.last, 0x28: self.host | self.power << 8, 0x2c: self.clock | self.timeout << 16 | self.resetting << 24,
                 0x30: self.events | (ERROR if self.events >> 16 else 0), 0x34: self.enabled, 0x38: self.signals, 0x3c: 0, 0x40: self.capabilities, 0x44: 0x10002f73, 0xfc: self.version << 16}
        if self.tegra: words.update({0x100: self.vendor, 0x120: 0})
        need(at in words, f'reads register {at:#x}'); return words[at]

    def write(self, at, n, v):
        self.alive(at)
        if self.resetting: need(at in (0x34, 0x38, 0x30), f'writes register {at:#x} during a reset')
        what = {(4, 4): 'blocks', (8, 4): 'argument', (0x28, 1): 'host', (0x34, 4): 'enabled', (0x38, 4): 'signals', (0x2e, 1): 'timeout'}.get((at, n))
        if what:
            if what in ('blocks', 'argument'): need(not self.command_busy, f'{what} while a command is on its way')
            if what == 'blocks': need(not self.lines_busy, 'blocks during a transfer')
            if what == 'host': need(not v & 0x18, 'DMA')
            if what == 'enabled': v &= ~ERROR
            setattr(self, what, v)
        elif (at, n) == (0x0c, 4): self.command(v)
        elif (at, n) == (0x29, 1): need(not v or v & 1 and v >> 1 in (7, 6, 5) and self.capabilities >> 24 & (1, 2, 4)[7 - (v >> 1)], f'power {v:#x}'); self.power = v
        elif (at, n) == (0x2c, 2):
            self.forget('clock'); self.clock = v & ~2 & 0xffff; need(not v & 4 or v & 1, 'clock out, but not running')
            if v & 1: need(not v & 4 or self.stable, 'clock out before it is stable'); self.clock |= 2 * self.stable; self.later(30_000, 'clock', self.settle)
            else: self.stable = False
        elif (at, n) == (0x2f, 1): self.reset(v)
        elif (at, n) == (0x30, 4): self.events &= ~v
        elif (at, n) == (0x100, 4) and self.tegra: self.vendor = v
        else: raise AssertionError(f'writes {n} bytes to register {at:#x}')

    stable, sent = False, 0
    def settle(self): self.stable = True; self.clock |= 2

    def reset(self, v):
        need(v in (1, 2, 4, 6), f'reset {v:#x}'); self.used.add(('reset', v))
        if self.missed is not None: self.patience, self.missed = self.at - self.missed, None       # so long somebody waited for an event that did not come
        if v & 1: self.reset_all(); self.stable = False
        if v & 2: self.command_busy = False; self.forget('command'); self.events &= ~ANSWERED
        if v & 4: self.lines_busy, self.reading = False, None; self.forget('lines'); self.events &= ~(DONE | READ_READY)
        self.resetting |= v; self.later(20_000, 'reset', self.reset_over)
    def reset_over(self): self.resetting = 0

    def khz(self):
        need(self.clock & 7 == 7, f'no clock for the chip: {self.clock:#x}'); n = self.clock >> 8
        if self.version & 0xff >= 2: n |= (self.clock >> 6 & 3) << 8
        else: need(not self.clock & 0xc0 and not n & n - 1, f'this controller only halves its clock: {self.clock:#x}')
        return self.hz / (2 * n if n else 1) / 1000

    # ---- commands ----
    def event(self, bit, group, index, what):
        """An event that everybody waits for. Or it is lost, or it comes late."""
        f = self.fault(index, 'lost ' + what, 'late ' + what)
        if not f: self.happens(bit); return
        self.missed = self.at
        if f['kind'][:4] == 'late': self.later(f['delay'], group, lambda: self.happens(bit))

    def fault(self, index, *kinds):
        """The first error in the list that fits happens now. An error: kind, index of the command, after so many that fit, block."""
        for f in self.faults:
            if f['kind'] in kinds and index in f['index']:
                if f.get('after', 0): f['after'] -= 1; return None
                f['times'] = f.get('times', 1) - 1; self.used.add(f['kind'])
                if not f['times']: self.faults.remove(f)
                return f

    def command(self, v):
        mode, c = v & 0xffff, v >> 16; index, data, chip = c >> 8 & 63, bool(c & 0x20), self.chip
        need(self.power & 1, f'CMD{index} without power'); need(not self.command_busy, f'CMD{index} during another command'); khz = self.khz()
        if chip.state == 'data' and not chip.many and not self.reading and self.at - self.sent > 200_000: chip.block()      # one block the chip sends whether somebody listens or not
        if data: self.sent = self.at
        self.last, self.command_busy = v, True
        busy = c & 3 == 3 and index != 12
        if data or busy: need(not self.lines_busy, f'CMD{index} during a transfer'); self.lines_busy = True
        count = 0
        if data:
            many = mode & 0x22; need(many in (0, 0x22) and mode & 0x11 == 0x10 and not mode & ~0x36, f'mode {mode:#x}'); count = self.blocks >> 16 if many else 1
            need(self.blocks & 0xffff == 512 and count and bool(many) == (index == 18), f'CMD{index}: {self.blocks:#x}'); need(self.timeout == 0xe, 'timeout')
            width = 8 if self.host & 0x20 else 4 if self.host & 2 else 1; need(width == chip.width, f'the controller has {width} lines, the chip {chip.width}')
            if self.tegra: need(not self.host & 4 and self.vendor & 0x1fff0000 == 0x04040000, 'the settings of the Tegra')
            else: need(bool(self.host & 4) == chip.fast, 'timing')
        else: need(mode == 0, f'mode {mode:#x} without data')
        f = self.fault(index, 'deaf', 'mute', 'bad answer', 'error bit')
        kind, answer = ('-' if index else None, 0) if f and f['kind'] == 'deaf' else chip.hear(index, self.argument, khz)
        if f and f['kind'] == 'error bit': answer |= 1 << f['bit']; count, chip.state, chip.next = 0, 'tran', None         # it says no and sends nothing, but the controller waits
        if kind != '-':
            need(c & 0x1b == FLAGS[kind] or index in (7, 12) and c & 0x1b in (0x1a, 0x1b), f'CMD{index}: the controller waits for the wrong answer, {c:#x}')
            need((index == 12) == (c & 0xc0 == 0xc0), 'only CMD12 stops')
        if kind is None: self.later(60e6 / khz, 'command', lambda: self.answer(0, busy, 0, 0, khz)); return
        problem = {'mute': COMMAND_TIMEOUT, 'deaf': COMMAND_TIMEOUT, 'bad answer': COMMAND_CRC}.get(f and f['kind'], COMMAND_TIMEOUT if kind == '-' else 0)
        value = bytes(answer) if kind == 'R2' else struct.pack('<I', answer)
        self.later((250 if kind == 'R2' else 112) * 1e6 / khz, 'command', lambda: self.answer(value, busy, count, problem, khz, bool(mode & 4)))

    def answer(self, value, busy, count, problem, khz, stop=False):
        if problem: self.command_busy = problem & COMMAND_TIMEOUT == 0; self.happens(problem); return
        self.command_busy = False
        if value: self.response = value.ljust(16, b'\0') if len(value) > 4 else value + self.response[4:]
        self.event(ANSWERED, 'command', self.last >> 24 & 63, 'answer')
        if busy: self.later(80_000, 'lines', self.over)
        if count: self.reading = dict(come=count, go=count, here=[], at=0, khz=khz, stop=stop, coming=True, told=False, index=self.last >> 24 & 63, n=0); self.later(100_000 + self.block_time(), 'lines', self.arrives)

    def over(self): self.lines_busy = False; self.happens(DONE)
    def block_time(self): return (4096 / self.chip.width + 20) * 1e6 / self.reading['khz']

    def arrives(self):
        r = self.reading; r['coming'] = False
        f = next((f for f in self.faults if f['kind'] in ('data crc', 'data end', 'data timeout', 'silence', 'bad block') and f.get('block', 0) == r['n'] and r['index'] in f['index']), None)
        if f and (f := self.fault(r['index'], f['kind'])):
            if f['kind'] == 'data timeout': self.later(100_000_000, 'lines', lambda: self.happens(DATA_TIMEOUT))
            elif f['kind'] == 'bad block':          # it is there like a good one, the error comes with it or a moment later, and there is no end
                r['told'] = True
                r['here'].append(bytes(b ^ 0xff for b in self.chip.block()))
                if len(r['here']) == 1: self.happens(READ_READY)
                self.later(self.moment(20_000), 'lines', lambda: self.happens(DATA_CRC))
            elif f['kind'] != 'silence': self.chip.block(); self.happens(DATA_CRC if f['kind'] == 'data crc' else DATA_END)
            r['come'] = 0; return
        r['here'].append(self.chip.block()); r['come'] -= 1; r['n'] += 1
        if len(r['here']) == 1: self.event(READ_READY, 'lines', r['index'], 'ready')
        self.go_on(r)
        if not r['come']:
            if r['stop']: need(self.chip.hear(12, 0, r['khz'])[0] == 'R1', 'CMD12 of the controller')
            if self.done == 'early' or self.done == 'either' and self.w.shuffle.random() < .5: self.tell(r)
            if self.done == 'soon': r['told'] = True; self.later(self.moment(40_000), 'lines', lambda: self.tell(r))

    def go_on(self, r):
        if r['come'] and len(r['here']) < 2 and not r['coming']: r['coming'] = True; self.later(self.block_time(), 'lines', self.arrives)
    def moment(self, most): return self.w.shuffle.randrange(most) if self.w.shuffle else most // 2
    def tell(self, r): r['told'] = True; self.event(DONE, 'lines', r['index'], 'end')

    def port(self):
        r = self.reading; need(r and r['here'], 'the data port is empty'); word = struct.unpack_from('<I', r['here'][0], r['at'])[0]; r['at'] += 4
        if r['at'] == 512:
            r['here'].pop(0); r['at'] = 0; r['go'] -= 1
            if r['here']: self.happens(READ_READY)
            self.go_on(r)
            if not r['go']:
                self.reading, self.lines_busy = None, False
                if not r['told']: self.later(2_000, 'lines', lambda: self.tell(r))
        return word


def pack(value):
    """As acpi.sys of 15035 writes one argument: type, length, at least four bytes, the next one right behind it."""
    if isinstance(value, int): kind, data = 0, struct.pack('<I', value & 0xffffffff)
    elif isinstance(value, str): kind, data = 1, value.encode() + b'\0'
    elif isinstance(value, bytes): kind, data = 2, value
    else: kind, data = 3, b''.join(map(pack, value))
    return struct.pack('<HH', kind, len(data)) + data.ljust(4, b'\0')


class Board:
    """The device as acpi.sys shows it, and what the methods in SDC4.asl do."""
    NAME = '\\_SB.SDC4'

    def __init__(self, w, host, methods, slow=False, name=NAME):
        """methods: name → a value, a list of arguments, or a function that gives one. slow: ACPI answers later, from another thread."""
        self.NAME = name
        self.w, self.host, self.methods, self.slow, self.asked, self.power = w, host, methods, slow, [], 1
        self.pdo = w.device(0, 0, 0x32, 'acpi'); w.models[self.pdo] = self.dispatch; w.devices[self.pdo]['pdo'] = True
        w.properties[self.pdo] = {0xc: ACPI_BUS.bytes_le, 0xd: struct.pack('<I', 0), 0xe: struct.pack('<I', 0)}

    def dispatch(self, device, irp, s):
        w = self.w; major, minor = w.get(s, 1), w.get(s + 1, 1); status, information = w.get(irp + 0x18), w.get(irp + 0x1c)
        if major == PNP:
            if minor == QUERY_CAPABILITIES: status = 0; w.write(w.get(s + 8) + 0x10, struct.pack('<7I', 0, 1, 4, 4, 4, 4, 4))        # no power when the computer sleeps
            elif minor <= 6 or minor == 0x17: status = 0
            elif minor == 7 and w.get(s + 8) == 0: status = 0            # acpi.sys looks for its own children and says yes
        elif major == POWER:
            status = 0
            if minor == 2 and w.get(s + 0xc) == 1: self.power = w.get(s + 0x10)
        elif major in (DEVICE_CONTROL, INTERNAL): status, information = self.control(irp, s)
        elif major != SYSTEM_CONTROL: raise AssertionError(f'IRP {major:#x} for ACPI')
        if self.slow and major in (DEVICE_CONTROL, INTERNAL):
            w.put(s + 3, w.get(s + 3, 1) | 1, 1); w.spawn('acpi', w.stub('complete_with'), irp, status, information, irql=2); return PENDING
        w.put(irp + 0x18, status); w.put(irp + 0x1c, information); return w.complete(irp, status)

    def control(self, irp, s):
        w = self.w; size, n, code, buffer = w.get(s + 8), w.get(s + 0xc), w.get(s + 0x10), w.get(irp + 0xc); data = w.read(buffer, n)
        need(w.current.irql == 0, f'ACPI at IRQL {w.current.irql}')
        if code == 0x32c020:
            need(data == struct.pack('<4sIII', b'AeiH', 1, 0, 0), f'question for the children: {data!r}')
            children = [self.NAME] + sorted({name.rpartition('.')[0] for name in self.methods if '.' in name})
            out = struct.pack('<4sI', b'AeiG', len(children)) + b''.join(struct.pack('<II', 1, len(c) + 1) + c.encode() + b'\0' for c in children)
            if size < len(out): w.write(buffer, struct.pack('<4sI', b'AeiG', len(out))); return 0x80000005, 0x14
            w.write(buffer, out); return 0, len(out)
        need(code in (0x32c004, 0x32c018), f'IOCTL {code:#x} for ACPI'); need(data[:4] == (b'AeiB' if code == 0x32c004 else b'AeiA'), 'signature')
        name = data[4:8].decode() if code == 0x32c004 else data[4:].split(b'\0')[0].decode(); self.asked.append(name)
        if name not in self.methods: return NOT_FOUND, 0
        value = self.methods[name]; value = value(self) if callable(value) else value
        if isinstance(value, tuple):                    # status and Information, as they are
            if value == (0, 0): w.write(w.irps[irp]['out'], struct.pack('<4sIIHHI', b'AeoB', 20, 1, 0, 4, 48_000_000))         # nothing comes, and an old answer is still there
            return value
        arguments = value if isinstance(value, list) else [value]; raw = b''.join(a if isinstance(a, bytearray) else pack(a) for a in arguments)
        out = struct.pack('<4sII', b'AeoB', 12 + len(raw), len(arguments)) + raw
        if size < len(out): w.write(buffer, out[:12]); return 0x80000005, 0x14
        w.write(buffer, out); return 0, len(out)

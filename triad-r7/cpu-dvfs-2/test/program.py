"""cputest.exe on the emulated processor: does its window say the right thing? The driver's answers come from here, and so does the
time; the work itself runs for real once and is then only counted."""
from pathlib import Path
import re
import struct
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tablet import IMAGE, PAGE, PC, R, SECOND, STUBS, Card, Machine, Wrong, moved     # noqa: E402
import pefile                                                   # noqa: E402
import unicorn as uc                                            # noqa: E402

GONE = 0xffffffff
WORDS = 'states speed clocks fuses factory made raw zones supply'.split()


class Program(Machine):
    def __init__(self, path, command, tablet, seed=1):
        self.hardware_, self.command, self.tablet = None, command, tablet
        self.text_out, self.file_out, self.code, self.works = b'', b'', None, 0
        super().__init__(path, Card(), tablet, seed=seed)
        self.u.mem_map(0x20000000, PAGE, uc.UC_PROT_READ)
        self.u.mem_write(0x20000000, command.encode('utf-16le') + b'\0\0')
        symbols = Path(path).with_suffix('.map').read_text()
        at = int(re.search(r'^\s\S+\s+work\s+([0-9a-f]+)', symbols, re.M)[1], 16) + IMAGE - self.pe.OPTIONAL_HEADER.ImageBase & ~1
        self.result = None
        self.pause = self.stub('work', self.did_work)
        self.u.hook_add(uc.UC_HOOK_CODE, self.no_work, begin=at, end=at)

    def load(self, path):
        pe = self.pe = pefile.PE(str(path))
        data = bytes(moved(pe, bytearray(pe.get_memory_mapped_image().ljust(pe.OPTIONAL_HEADER.SizeOfImage, b'\0'))))
        self.data, self.functions, self.guarded = data, {}, set()
        self.u.mem_map(IMAGE, -(-len(data) // PAGE) * PAGE, uc.UC_PROT_ALL)
        self.u.mem_map(STUBS, 0x10000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        self.u.mem_write(STUBS, b'\x00\xbf\x00\xbf' * 0x4000)
        self.u.hook_add(uc.UC_HOOK_CODE, lambda u, *_: u.emu_stop(), begin=STUBS, end=STUBS + 0xffff)
        self.u.mem_write(IMAGE, data)
        for d in pe.DIRECTORY_ENTRY_IMPORT:
            for n, i in enumerate(d.imports):
                self.poke(IMAGE + d.struct.FirstThunk + 4 * n, self.import_(i.name.decode()))

    def no_work(self, u, at, size, _):
        """The first time it calculates; afterwards the result is known and only time passes."""
        if self.result is not None:
            u.reg_write(R[PC], self.pause)

    def did_work(self, t):
        self.works += 1
        self.tablet.answer(self.now, False)                     # so that it gets warm
        self.tablet.busy = self.now + 3 * SECOND
        t.works = True
        t.wait = (None, self.now + SECOND * 1020000 // self.tablet.speed(), False)      # the others get their turn
        return 0

    def satisfied(self, t):
        ready = super().satisfied(t)
        if ready and getattr(t, 'works', False):
            t.works = False
            t.regs[0] = self.result ^ (1 if t.name == 'busy' and self.tablet.miscalculates == self.tablet.level and self.works % 50 == 49 else 0)
        return ready

    def GetStdHandle(self, t):
        return 7

    def WriteFile(self, t):
        h, data, n, wrote, _ = self.args(t, 5)
        if h == 7:
            self.text_out += self.read(data, n)
        elif h == 8:
            self.file_out += self.read(data, n)
        else:
            self.wrong(f'writing to {h:#x}')
        self.write(wrote, struct.pack('<I', n))
        return 1

    def CreateFileW(self, t):
        name, access, _, _, how, flags, _ = self.args(t, 7)
        text = b''
        while self.read(name + len(text), 2) != b'\0\0':
            text += self.read(name + len(text), 2)
        text = text.decode('utf-16le')
        if text == 'result.txt' and access == 4 and how == 4:
            return 8
        if text == '\\\\.\\MochaCpu' and access == 0xc0000000 and how == 3:
            return GONE if self.tablet.absent else 9
        self.wrong(f'opening {text}')

    def DeviceIoControl(self, t):
        h, code, given, size, out, room, got, _ = self.args(t, 8)
        if h == 9 and code == 0x22a004 and size == 12:
            return self.tablet.set(self.now, *struct.unpack('<IIi', self.read(given, 12)))
        if h != 9 or code != 0x226000:
            self.wrong('another request')
        data = self.tablet.answer(self.now)
        if data is None:
            return 0
        self.write(out, data[:room])
        self.write(got, struct.pack('<I', len(data)))
        return 1

    def GetLastError(self, t):
        return self.tablet.error

    def ExitProcess(self, t):
        self.code = t.regs[0]
        t.ended = True

    def Sleep(self, t):
        t.wait = (None, self.now + t.regs[0] * SECOND // 1000, False)
        return 0

    def GetTickCount(self, t):
        return self.now // 10000

    def SetThreadExecutionState(self, t):
        return 1

    def GetCommandLineW(self, t):
        return 0x20000000

    def CreateThread(self, t):
        _, _, entry, argument, _, _ = self.args(t, 6)
        if self.result is None:
            self.wrong('threads before the first result')
        if any(x.name == 'busy' and x.argument == argument for x in self.threads):
            self.wrong('two threads in the same memory')
        self.thread('busy', entry, [argument]).argument = argument
        return 11


class Answers:
    """A tablet that gets warm while somebody works, warmer at a higher speed, with a driver that watches it."""
    machine = None

    def __init__(self, **knobs):
        self.absent, self.miscalculates, self.busy, self.error = False, None, 0, 2
        self.start, self.khz, self.slow, self.valid, self.silent_after, self.rail = 38.0, None, 0, 0xff, None, 0
        self.level, self.limit, self.back, self.changes, self.trip, self.clocks, self.blind = 1020, 73.0, 0, 0, 0, 0, False
        self.ends = {1020: 49.0, 1224: 52.0, 1428: 56.0}        # where the temperature goes under load
        self.refuses, self.no_gain, self.stays = None, False, False
        self.last, self.asked = 0, 0
        for k, v in knobs.items():
            setattr(self, k, v)
        self.t = self.start

    def speed(self):
        return 1020000 if self.no_gain else self.level * 1000

    def set(self, now, version, khz, limit):
        self.answer(now, False)
        if version != 2 or khz not in (1020000, 1224000, 1428000):
            raise Wrong(f'request {version} {khz} {limit}')
        limit = limit / 1000 or 73.0
        if self.refuses == khz or khz != 1020000 and self.t + 1.5 > limit - 3:
            self.error = 170
            return 0
        self.level, self.limit, self.back = khz // 1000, limit, 0
        self.changes += 1
        return 1

    def answer(self, now, real=True):
        self.asked += real
        if self.silent_after is not None and self.asked > self.silent_after:
            return None
        seconds, self.last = (now - (self.last or now)) / SECOND, now
        goal = self.ends[self.level] if now < self.busy else self.start
        self.t += (goal - self.t) * min(seconds / 30, 1)
        if self.level > 1020 and self.t + 1.5 >= self.limit and not self.blind:
            self.level, self.back = 1020, 1
            self.changes += 1
        c = [int((self.t + d) * 2) * 500 for d in (0, 1, 0.5, 1.5, -2, -2, -1, 0)]
        khz = self.khz or (1428000 if self.stays and self.level == 1020 and self.changes else self.level * 1000)
        counted = [khz] * 3 + [khz - self.slow]
        return struct.pack('<6I8i4i4I4II2I4I8I16I8I8I10I', 2, 332, 0, 0 if self.valid else 0xc00000b5, 7, self.valid, *c, 0, 0, 0, 0,
                           0, khz, 0, 4, *counted, self.rail, 1100, 1000, 0x11, 0, 0xc2, 0x38, *[0] * 8, *[0] * 16, *[0] * 8, *[0] * 8,
                           self.clocks, 8, self.level * 1000, self.back, self.changes, int(self.limit * 1000), 0, self.trip, 2, 1000)


def play(path, command='cputest.exe test log', **knobs):
    a = Answers(**knobs)
    p = Program(path, command, a)
    begin = p.now
    main = p.thread('main', IMAGE + p.pe.OPTIONAL_HEADER.AddressOfEntryPoint, [])
    # the first calculation is done for real; its result is what the program stores as the right one
    symbols = Path(path).with_suffix('.map').read_text()
    at = int(re.search(r'^\s\S+\s+expected\s+([0-9a-f]+)', symbols, re.M)[1], 16) + IMAGE - p.pe.OPTIONAL_HEADER.ImageBase

    def stored(u, kind, where, size, value, _):
        p.result = value & 0xffffffff
    p.u.hook_add(uc.UC_HOOK_MEM_WRITE, stored, begin=at, end=at + 3)
    p.run(lambda: main.ended)
    return p, p.text_out.decode(), (p.now - begin) / SECOND


def same_result(path):
    """The work gives the same number whatever was in its memory before."""
    p = Program(path, 'x', Answers())
    symbols = Path(path).with_suffix('.map').read_text()
    at = int(re.search(r'^\s\S+\s+work\s+([0-9a-f]+)', symbols, re.M)[1], 16) + IMAGE - p.pe.OPTIONAL_HEADER.ImageBase | 1
    results = {p.call('work', at, p.block(fill * (1 << 20))) for fill in (b'\0', b'\xff', b'\x5a')}
    if len(results) != 1:
        raise Wrong(f'the work gives {results}')


PARTS = 4


def check(path, part=None):
    """part: every fourth case only, so that four processes can share the work."""
    done, turn = {}, iter(range(1000))
    if not part:
        same_result(path)

    def expect(name, code, nots, command='cputest.exe test log', shorter=None, **knobs):
        if part is not None and next(turn) % PARTS != part:
            return None
        p, text, seconds = play(path, command, **knobs)
        lines = [x for x in text.split('\r\n') if x]
        found = sorted(x[5:] for x in lines if x.startswith('NOT  '))
        if p.code != code or len(found) != len(nots) or any(not any(n in f for f in found) for n in nots):
            raise Wrong(f'{name}: exit code {p.code}, failed: {found}\n{text}')
        if 'log' in command:
            file = [x for x in p.file_out.decode().split('\r\n') if x]
            if [x for x in file if x.split(' ')[0] not in WORDS] != lines:
                raise Wrong(f'{name}: the file does not have what the window shows')
            if name == 'good' and sum(x.split(' ')[0] in WORDS for x in file) != 5 * 9:
                raise Wrong(f'{name}: the registers are not in the file')
        if max(map(len, lines)) > 118:
            raise Wrong(f'{name}: a line of {max(map(len, lines))} characters')
        if shorter and seconds > shorter:
            raise Wrong(f'{name}: it went on for {seconds:.0f} s')
        done[name] = dict(seconds=round(seconds), lines=len(lines))
        return text

    first = expect('good', 0, [], shorter=1650)
    if first and ('1224 counted 1224 1224 1224 1224  mV 1000' not in first or '1428 counted 1428 1428' not in first or 'too hot' not in first or
                  'NOT' in first):
        raise Wrong('the good window:\n' + first)
    expect('one answer', 0, [], command='cputest.exe')
    expect('no lock', 0, [], rail=0xc0000034)
    expect('the driver is not there', 1, ['the driver is there'], absent=True)
    expect('no answer', 1, ['the driver answers'], silent_after=0)
    expect('no answer later', 1, ['went on to the end', 'say this speed'], silent_after=300)
    expect('73 degrees at 1428 MHz', 1, ['went on to the end', 'say this speed'], ends={1020: 49.0, 1224: 60.0, 1428: 78.0}, shorter=900)
    expect('the driver does not go back', 1, ['went on to the end'], ends={1020: 49.0, 1224: 60.0, 1428: 95.0}, blind=True, shorter=900)
    expect('it never gets back by itself', 1, ['by itself when it gets too warm', 'afterwards 1020'], blind=True)
    expect('a wrong result at 1428 MHz', 1, ['went on to the end', 'every result was right'], miscalculates=1428, shorter=800)
    expect('a wrong result at 1020 MHz', 1, ['went on to the end', 'every result was right'], miscalculates=1020, shorter=100)
    expect('1224 MHz is refused', 1, ['sets this speed'], refuses=1224000, shorter=100)
    expect('1428 MHz is refused', 1, ['sets this speed'], refuses=1428000, shorter=750)
    expect('no more work at 1224 MHz', 1, ['1224 MHz does more'], no_gain=True)
    expect('it does not become slower again', 1, ['say 1020 MHz', 'afterwards 1020'], stays=True)
    expect('another speed', 1, ['say this speed'], khz=696000)
    expect('one processor is slower', 1, ['say this speed'], slow=60000)
    expect('a sensor is missing', 1, ['all eight sensors'], valid=0xbf)
    expect('no temperatures', 1, ['all eight sensors'], valid=0)
    expect('no switch-off', 1, ['by itself at 97'], trip=0xc0000185)
    expect('other clocks', 1, ['as the driver knows'], clocks=0xc00000bb)
    expect('hot from the beginning', 1, ['between 10 and 60', 'differ by less'], start=85.0)
    return dict(done, **(dict(window=first.split('\r\n')) if first else {}))


if __name__ == '__main__':
    result = check(Path(sys.argv[1]))
    print('\n'.join(result.pop('window')))
    print(result)

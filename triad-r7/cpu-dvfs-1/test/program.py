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
WORDS = 'states clocks fuses factory made raw zones supply'.split()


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
        self.now += SECOND // 50
        self.works += 1
        self.tablet.busy = True
        t.wait = (None, self.now + SECOND // 10, False)         # the others get their turn
        return 0

    def satisfied(self, t):
        ready = super().satisfied(t)
        if ready and t.name == 'busy':
            t.regs[0] = self.result ^ (1 if self.tablet.miscalculates and self.works % 50 == 49 else 0)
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
        if text == '\\\\.\\MochaCpu' and access == 0x80000000 and how == 3:
            return GONE if self.tablet.absent else 9
        self.wrong(f'opening {text}')

    def DeviceIoControl(self, t):
        h, code, _, _, out, room, got, _ = self.args(t, 8)
        if h != 9 or code != 0x226000:
            self.wrong('another request')
        data = self.tablet.answer(self.now)
        if data is None:
            return 0
        self.write(out, data[:room])
        self.write(got, struct.pack('<I', len(data)))
        return 1

    def GetLastError(self, t):
        return 2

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
        self.thread('busy', entry, [argument])
        return 11


class Answers:
    """A tablet that gets warm while somebody works."""
    machine = None

    def __init__(self, **knobs):
        self.absent = self.miscalculates = self.busy = False
        self.rate, self.start, self.khz, self.slow, self.valid, self.silent_after, self.rail = 0.15, 38.0, 1020000, 0, 0xff, None, 0
        self.t, self.last, self.first, self.asked = None, 0, None, 0
        for k, v in knobs.items():
            setattr(self, k, v)
        self.t = self.start

    def answer(self, now):
        self.asked += 1
        if self.silent_after is not None and self.asked > self.silent_after:
            return None
        seconds, self.last = (now - (self.last or now)) / SECOND, now
        self.t += seconds * (self.rate if self.busy else -0.1 if self.t > self.start else 0)
        self.busy = False
        c = [int((self.t + d) * 2) * 500 for d in (0, 1, 0.5, 1.5, -2, -2, -1, 0)]
        counted = [self.khz] * 3 + [self.khz - self.slow]
        return struct.pack('<6I8i4i4I4II2I4I8I16I8I8I', 1, 292, 0, 0 if self.valid else 0xc00000b5, 7, self.valid, *c, 0, 0, 0, 0,
                           0, self.khz, 0, 4, *counted, self.rail, 1100, 1000, 0x11, 0, 0xc2, 0x38, *[0] * 8, *[0] * 16, *[0] * 8, *[0] * 8)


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
    results = {p.call('work', at, p.block(fill * 16384)) for fill in (b'\0', b'\xff', b'\x5a')}
    if len(results) != 1:
        raise Wrong(f'the work gives {results}')


def check(path):
    done = {}
    same_result(path)

    def expect(name, code, nots, command='cputest.exe test log', shorter=None, **knobs):
        p, text, seconds = play(path, command, **knobs)
        lines = [x for x in text.split('\r\n') if x]
        found = sorted(x[5:] for x in lines if x.startswith('NOT  '))
        if p.code != code or len(found) != len(nots) or any(not any(n in f for f in found) for n in nots):
            raise Wrong(f'{name}: exit code {p.code}, failed: {found}\n{text}')
        if 'log' in command:
            file = [x for x in p.file_out.decode().split('\r\n') if x]
            if [x for x in file if x.split(' ')[0] not in WORDS] != lines:
                raise Wrong(f'{name}: the file does not have what the window shows')
            if (code == 0) != (sum(x.split(' ')[0] in WORDS for x in file) == 16) and name in ('good', 'no lock'):
                raise Wrong(f'{name}: the registers are not in the file')
        if max(map(len, lines)) > 118:
            raise Wrong(f'{name}: a line of {max(map(len, lines))} characters')
        if shorter and seconds > shorter:
            raise Wrong(f'{name}: it went on for {seconds:.0f} s')
        done[name] = dict(seconds=round(seconds), lines=len(lines))
        return text

    first = expect('good', 0, [])
    if '1020 counted 1020 1020 1020 1020  mV 1000' not in first or first.count('OK   ') != 10 or 'wrong: 0' not in first:
        raise Wrong('the good window:\n' + first)
    expect('one answer', 0, [], command='cputest.exe')
    expect('no lock', 0, [], rail=0xc0000034)
    expect('the driver is not there', 1, ['the driver is there'], absent=True)
    expect('no answer', 1, ['the driver answers'], silent_after=0)
    expect('too hot', 1, ['without 80 degrees'], rate=0.8, shorter=160)
    expect('a wrong result', 1, ['every result was right'], miscalculates=True)
    expect('it stays cold', 1, ['made it warmer', 'became cooler'], rate=0.0)
    expect('another speed', 1, ['say 1020 MHz'], khz=696000)
    expect('one processor is slower', 1, ['counts the same', 'same speed'], slow=60000)
    expect('a sensor is missing', 1, ['all eight sensors'], valid=0xbf)
    expect('no temperatures', 1, ['all eight sensors'], valid=0)
    expect('hot from the beginning', 1, ['between 10 and 70', 'differ by less'], start=85.0)
    return dict(done, window=first.split('\r\n'))


if __name__ == '__main__':
    result = check(Path(sys.argv[1]))
    print('\n'.join(result.pop('window')))
    print(result)

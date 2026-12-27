"""A very small Windows around a finished ARM driver. The driver's own machine code runs, instruction by instruction, on an emulated
Cortex-A15 inside this process (Unicorn); this is no virtual machine and no Windows. What it calls is answered here, in Python:
memory, threads, waiting, files, the registry and the clock. Everything that the real kernel would punish stops the test:
memory that is not there or was freed, a mutex that is not held, a file touched with a mutex in hand, a stack that grows too far.

The clock is a number: it goes on when everybody waits, so ten minutes take no time."""
from pathlib import Path
import random
import re
import struct

import pefile
import unicorn as uc
from unicorn import arm_const as A

R = [A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2, A.UC_ARM_REG_R3, A.UC_ARM_REG_R4, A.UC_ARM_REG_R5, A.UC_ARM_REG_R6,
     A.UC_ARM_REG_R7, A.UC_ARM_REG_R8, A.UC_ARM_REG_R9, A.UC_ARM_REG_R10, A.UC_ARM_REG_R11, A.UC_ARM_REG_R12, A.UC_ARM_REG_SP,
     A.UC_ARM_REG_LR, A.UC_ARM_REG_PC, A.UC_ARM_REG_CPSR]
SP, LR, PC, CPSR = 13, 14, 15, 16
IMAGE, STUBS, POOL, STACKS, IO, SHARED = 0x9f400000, 0x70000000, 0xa0000000, 0xb0000000, 0xd0000000, 0xffff9000
PICTURES, PICTURE = 0x10000000, 1 << 25         # large blocks have their own places, which are used again and again
STACK = 0x3000                          # a kernel stack of the ARM32 Windows: three pages
PAGE = 0x1000
SECOND = 10_000_000                     # the clock counts 100 ns
RO, RW, RX = uc.UC_PROT_READ, uc.UC_PROT_READ | uc.UC_PROT_WRITE, uc.UC_PROT_READ | uc.UC_PROT_EXEC
TIMEOUT, NOT_FOUND, EOF = 0x102, 0xc0000034, 0xc0000011


class Wrong(Exception):
    """The driver did something that it must not do."""


def moved(pe, image):
    """The image at its new place: what Windows does with the relocations, those of the pairs of movw and movt, too."""
    delta = IMAGE - pe.OPTIONAL_HEADER.ImageBase
    at, end = pe.OPTIONAL_HEADER.DATA_DIRECTORY[5].VirtualAddress, 0
    end = at + pe.OPTIONAL_HEADER.DATA_DIRECTORY[5].Size
    while at < end:
        page, size = struct.unpack_from('<II', image, at)
        for k in range(at + 8, at + size, 2):
            entry, = struct.unpack_from('<H', image, k)
            kind, to = entry >> 12, page + (entry & 0xfff)
            if kind == 3:
                struct.pack_into('<I', image, to, struct.unpack_from('<I', image, to)[0] + delta & 0xffffffff)
            elif kind == 7:
                h = list(struct.unpack_from('<4H', image, to))
                part = [(h[i] & 15) << 12 | (h[i] >> 10 & 1) << 11 | (h[i + 1] >> 12 & 7) << 8 | h[i + 1] & 255 for i in (0, 2)]
                value = (part[0] | part[1] << 16) + delta & 0xffffffff
                for i, v in ((0, value & 0xffff), (2, value >> 16)):
                    h[i] = h[i] & ~0x40f | v >> 12 | (v >> 11 & 1) << 10
                    h[i + 1] = h[i + 1] & ~0x70ff | (v >> 8 & 7) << 12 | v & 255
                struct.pack_into('<4H', image, to, *h)
            elif kind:
                raise SystemExit(f'FAIL: relocation of type {kind}')
        at += size
    return image


class Card:
    """What is still there when the tablet has been off: files and the registry."""

    def __init__(self):
        self.files, self.keys, self.broken, self.writes = {}, {}, 0, 0

    def key(self, path, **values):
        self.keys.setdefault(path.lower(), {}).update(values)
        return self


class Thread:
    def __init__(self, name, regs, stack):
        self.name, self.regs, self.stack = name, regs, stack
        self.wait, self.mutexes, self.ended, self.object = None, [], False, 0


class Machine:
    """One start of Windows: the image is loaded, and nothing has run yet."""

    def __init__(self, path, card, hardware, cpu=uc.arm_const.UC_CPU_ARM_CORTEX_A15, seed=1, now=12 * SECOND):
        self.u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        self.u.ctl_set_cpu_model(cpu)
        self.u.reg_write(A.UC_ARM_REG_C1_C0_2, 0xf << 20)       # the kit's memcpy uses NEON, as in every driver
        self.u.reg_write(A.UC_ARM_REG_FPEXC, 1 << 30)
        self.card, self.hardware, self.now, self.rng = card, hardware, now, random.Random(seed)
        self.threads, self.objects, self.pool, self.maps, self.stubs, self.handles = [], {}, {}, {}, [], {}
        self.places, self.irql, self.log, self.current, self.faults, self.deepest = POOL, 0, [], None, 0, 0
        self.callbacks, self.sleep_blocks, self.calls, self.trouble, self.turn = {}, set(), {}, None, 0
        hardware.machine = self
        self.load(path)
        self.stop_at = self.stub('STOP', None)
        self.u.mem_map(SHARED, PAGE, RO)
        self.u.mem_write(SHARED + 0x320, struct.pack('<III', 123456, 0, 0))

    # ---------------------------------------------------------------- memory

    def load(self, path):
        pe = self.pe = pefile.PE(str(path))
        data = bytes(moved(pe, bytearray(pe.get_memory_mapped_image().ljust(pe.OPTIONAL_HEADER.SizeOfImage, b'\0'))))
        size = -(-len(data) // PAGE) * PAGE
        self.u.mem_map(IMAGE, size, RO)
        self.u.mem_map(STUBS, 0x10000, RX)
        self.u.mem_write(STUBS, b'\x00\xbf\x00\xbf' * 0x4000)
        self.u.hook_add(uc.UC_HOOK_CODE, lambda u, *_: u.emu_stop(), begin=STUBS, end=STUBS + 0xffff)
        self.u.mem_write(IMAGE, data)
        for s in pe.sections:
            bits = s.Characteristics
            self.u.mem_protect(IMAGE + s.VirtualAddress, -(-max(s.Misc_VirtualSize, 1) // PAGE) * PAGE,
                               RX if bits & 0x20000000 else RW if bits & 0x80000000 else RO)
        for d in pe.DIRECTORY_ENTRY_IMPORT:
            for n, i in enumerate(d.imports):
                self.poke(IMAGE + d.struct.FirstThunk + 4 * n, self.import_(i.name.decode()))
        self.functions = {}
        p = pe.OPTIONAL_HEADER.DATA_DIRECTORY[3]
        for at in range(p.VirtualAddress, p.VirtualAddress + p.Size, 8):
            begin, unwind = struct.unpack_from('<II', data, at)
            self.functions[begin & ~1] = unwind
        self.data = data
        symbols = Path(path).with_suffix('.map')
        if symbols.exists():                                    # the kit's memset is known to work, but 12 MB take their time
            entry = int(re.search(r'^\s\S+\s+memset\s+([0-9a-f]+)', symbols.read_text(), re.M)[1], 16)
            entry += IMAGE - pe.OPTIONAL_HEADER.ImageBase & ~1
            self.u.hook_add(uc.UC_HOOK_CODE, self.fill, begin=entry, end=entry)
        config = pe.OPTIONAL_HEADER.DATA_DIRECTORY[10]
        cookie, = struct.unpack_from('<I', data, config.VirtualAddress + 0x3c)
        self.poke(cookie, 0x0000c3a5 ^ self.rng.getrandbits(16) << 8 | 1)       # the loader chooses it anew each time
        if config.Size > 0x4c:                                  # calls through a pointer are checked, as Windows does it
            check, _, table, count, flags = struct.unpack_from('<5I', data, config.VirtualAddress + 0x48)
            step = 4 + (flags >> 28)
            first = table - IMAGE
            self.guarded = {struct.unpack_from('<I', data, first + i * step)[0] & ~1 for i in range(count)} if table else set()
            if check:
                self.poke(check, self.stub('guard', self.guard))

    def fill(self, u, at, size, _):
        to, value, count = u.reg_read_batch(R[:3])
        whole = count & ~0xffff
        if whole:                                               # the driver's own code does the rest of it
            u.mem_write(to + count - whole, bytes([value & 0xff]) * whole)
            u.reg_write(R[2], count - whole)

    def import_(self, name):
        if name == 'HalDispatchTable':
            return self.block(b'\0' * 0x100)
        handler = getattr(self, name, None)
        return self.stub(name, handler or (lambda t: self.wrong(f'{name} has no answer here')))

    def stub(self, name, handler):
        self.stubs.append((name, handler))
        return STUBS + 4 * (len(self.stubs) - 1) | 1

    def poke(self, at, *values):
        self.u.mem_write(at, struct.pack(f'<{len(values)}I', *(v & 0xffffffff for v in values)))

    def peek(self, at):
        return struct.unpack('<I', self.read(at, 4))[0]

    def read(self, at, n):
        try:
            return bytes(self.u.mem_read(at, n))
        except uc.UcError:
            self.wrong(f'{n} bytes at {at:#x} are not there')

    def write(self, at, data):
        """As the kernel writes into the driver's memory: only where the driver itself could."""
        if any(t.stack <= at and at + len(data) <= t.stack + STACK for t in self.threads):
            self.u.mem_write(at, bytes(data))                   # most of the time; the list of all regions is long
            return
        for start, end, rights in self.u.mem_regions():
            if start <= at and at + len(data) <= end + 1 and rights & uc.UC_PROT_WRITE:
                self.u.mem_write(at, bytes(data))
                return
        self.wrong(f'{len(data)} bytes at {at:#x} cannot be written')

    def block(self, data, rights=RW):
        """Memory of its own, up to the end of a page: one byte more is a fault."""
        size = max(len(data), 1)
        pages = -(-size // PAGE) * PAGE
        if pages > 1 << 20:
            used = {a for a, _ in self.maps.values()}
            self.turn = next(t for t in range(self.turn + 1, self.turn + 49) if PICTURES + t % 48 * PICTURE not in used)
            at = PICTURES + self.turn % 48 * PICTURE
        else:
            at = self.places
            self.places += pages + PAGE
        self.u.mem_map(at, pages, RW)
        self.u.mem_write(at, b'\xcd' * pages)
        start = at if size >= PAGE else at + pages - (-(-size // 8) * 8)
        self.u.mem_write(start, bytes(data))
        if rights != RW:
            self.u.mem_protect(at, pages, rights)
        self.maps[start] = (at, pages)
        return start

    def unblock(self, start):
        if start not in self.maps:
            self.wrong(f'{start:#x} was not given out, or is back already')
        at, pages = self.maps.pop(start)
        self.u.mem_unmap(at, pages)

    def text(self, at):
        length, _, buffer = struct.unpack('<HHI', self.read(at, 8))
        return self.read(buffer, length).decode('utf-16le') if length else ''

    def wrong(self, what):
        t = self.current
        where = f' [{t.name} at {t.regs[LR] - IMAGE:#x}]' if t else ''
        raise Wrong(what + where)

    # ---------------------------------------------------------------- threads

    def thread(self, name, entry, args, returns=0):
        taken = {t.stack for t in self.threads}
        base = next(b for b in range(STACKS, IO, 0x10000) if b not in taken)
        self.u.mem_map(base, STACK, RW)
        self.u.mem_write(base, b'\xcd' * STACK)
        regs = [0xdead0000 + i for i in range(13)] + [base + STACK - 0x40, returns or self.stop_at, entry, 0x1f3]
        regs[4:12] = [0x44440000 + i for i in range(8)]
        for i, a in enumerate(args):
            if i < 4:
                regs[i] = a & 0xffffffff
            else:
                self.poke(regs[SP] + 4 * (i - 4), a)
        t = Thread(name, regs, base)
        self.threads.append(t)
        return t

    def step(self, t):
        """Lets one thread run up to its next call into Windows."""
        self.current = t
        self.u.reg_write_batch(list(zip(R, t.regs)))
        try:
            self.u.emu_start(t.regs[PC] | 1, 0)
        except uc.UcError as e:
            t.regs = list(self.u.reg_read_batch(R))
            if self.trouble:
                self.wrong(self.trouble + f', at {t.regs[PC] - IMAGE:#x}')
            self.dispatch(t, e)
            return
        t.regs = list(self.u.reg_read_batch(R))
        if self.trouble:
            self.wrong(self.trouble + f', at {t.regs[PC] - IMAGE:#x}')
        self.deepest = max(self.deepest, t.stack + STACK - t.regs[SP])
        n = (t.regs[PC] - STUBS) // 4
        if not 0 <= n < len(self.stubs):
            self.wrong(f'it runs at {t.regs[PC]:#x}')
        name, handler = self.stubs[n]
        self.now += 10
        if name == 'STOP':
            t.ended = True
            if t.mutexes:
                self.wrong('it returned with a mutex in its hands')
            if t.regs[4:12] != [0x44440000 + i for i in range(8)] or t.regs[SP] != t.stack + STACK - 0x40:
                self.wrong('registers or stack are not as they were before the call')
            self.release(t)
            return
        self.calls[name] = self.calls.get(name, 0) + 1
        result = handler(t)
        if t.ended:
            self.release(t)
            return
        if name == 'guard':
            t.regs[0] = t.regs[12] = 0xbad0bad0
        else:                                                   # what a function may leave behind
            t.regs[1:4] = [0xbad00001, 0xbad00002, 0xbad00003]
            t.regs[12] = 0xbad0000c
            if isinstance(result, tuple):
                t.regs[0], t.regs[1] = result[0] & 0xffffffff, result[1] & 0xffffffff
            else:
                t.regs[0] = (result if result is not None else 0xbad00000) & 0xffffffff
        t.regs[PC] = t.regs[LR]
        t.regs[LR] = 0xbad0000e

    def release(self, t):
        self.threads.remove(t) if t in self.threads else None
        self.u.mem_unmap(t.stack, STACK)
        t.ended = True
        for other in self.threads:
            if other.wait and other.wait[0] == t.object and t.object:
                other.wait = (other.wait[0], other.wait[1], True)

    def satisfied(self, t):
        what, deadline, ready = t.wait
        if ready or what is None and self.now >= deadline:
            t.regs[0] = 0
            return True
        o = self.objects.get(what)
        if o and o['kind'] == 'event' and o['set']:
            if o['auto']:
                o['set'] = False
            t.regs[0] = 0
            return True
        if o and o['kind'] == 'mutex' and not o['owner']:
            o['owner'] = t
            t.mutexes.append(what)
            return True
        if deadline is not None and self.now >= deadline:
            t.regs[0] = TIMEOUT
            return True
        return False

    def run(self, until, limit=None):
        """Lets everybody work until the condition holds; the clock jumps when all of them wait."""
        while not until():
            ready, alive = [], self.threads[-1:] if self.irql else self.threads         # in a crash nobody else runs any more
            for t in alive:
                if t.wait and self.satisfied(t):
                    t.wait = None
                if not t.wait:
                    ready.append(t)
            if ready:
                self.step(self.rng.choice(ready))
                continue
            times = [t.wait[1] for t in alive if t.wait[1] is not None] + ([limit] if limit else [])
            if not times:
                raise Wrong('all of them wait, and nobody will come: ' + ', '.join(t.name for t in self.threads))
            self.now = max(self.now, min(times))

    def call(self, name, address, *args):
        """Windows calls the driver. The other threads of the driver run meanwhile, in an order that the seed decides."""
        if not address:
            raise Wrong(f'there is no {name}')
        t = self.thread(name, address, args)
        self.run(lambda: t.ended)
        self.current = None
        return t.regs[0]

    def sleep(self, seconds):
        end = self.now + int(seconds * SECOND)
        self.run(lambda: self.now >= end, end)

    # ---------------------------------------------------------------- a load or store that fails

    def dispatch(self, t, error):
        """Looks for an except part, as the kernel does it for a bad address in the user half; anywhere else it is a blue screen."""
        pc = t.regs[PC]
        rva = pc - IMAGE
        what = f'{error} at {rva:#x}, r0-r3 ' + ' '.join(f'{v:08x}' for v in t.regs[:4])
        begin = max((f for f in self.functions if f <= rva), default=None)
        if error.errno not in (uc.UC_ERR_READ_UNMAPPED, uc.UC_ERR_READ_PROT) or begin is None or self.irql:
            self.wrong(what)
        frame = self.unwind(begin, t.regs)
        if frame is None:
            self.wrong(what)
        for start, end, kind, target in frame['scopes']:
            if start <= rva < end:
                if kind != 1:
                    self.wrong('the except part asks a filter that is not known here')
                self.faults += 1
                t.regs[1:4] = [0xbad10001, 0xbad10002, 0xbad10003]
                t.regs[12] = t.regs[LR] = 0xbad1000c
                t.regs[0] = 0xc0000005
                t.regs[PC] = IMAGE + target
                return
        self.wrong(what)

    def unwind(self, begin, regs):
        """Reads the unwind record of a function that has an exception handler and carries it out for a place in its body, so
        that a wrong record is found: the address where the caller goes on has to be a place in the driver or the end of the call."""
        at = self.functions[begin]
        if at & 3:
            return None
        head, = struct.unpack_from('<I', self.data, at)
        epilogs, words = head >> 23 & 31, head >> 28
        if not head >> 20 & 1:
            return None
        at += 4
        if not epilogs and not words:
            more, = struct.unpack_from('<I', self.data, at)
            epilogs, words = more & 0xffff, more >> 16 & 0xff
            at += 4
        if not head >> 21 & 1:
            at += 4 * epilogs
        codes, at = self.data[at:at + 4 * words], at + 4 * words
        r, i = list(regs), 0

        def pop(which):
            for n in which:
                r[n] = self.peek(r[SP])
                r[SP] += 4
        while codes[i] < 0xfd:
            c = codes[i]
            if c < 0x80:
                r[SP] += 4 * c
            elif c < 0xc0:
                i += 1
                mask = (c & 0x3f) << 8 | codes[i]
                pop([n for n in range(13) if mask >> n & 1] + ([LR] if mask >> 13 & 1 else []))
            elif c < 0xd0:
                r[SP] = r[c & 15]
            elif c < 0xd8:
                pop([*range(4, 5 + (c & 3)), *([LR] if c & 4 else [])])
            elif c < 0xe0:
                pop([*range(4, 9 + (c & 3)), *([LR] if c & 4 else [])])
            elif 0xe8 <= c < 0xec:
                i += 1
                r[SP] += 4 * ((c & 3) << 8 | codes[i])
            elif c in (0xfb, 0xfc):
                pass
            else:
                self.wrong(f'unwind code {c:#x} is not known here')
            i += 1
        back = r[LR] & ~1
        if not (IMAGE < back < IMAGE + len(self.data) or back == self.stop_at & ~1):
            self.wrong(f'the unwind record leads to {back:#x}')
        handler, count = struct.unpack_from('<II', self.data, at)
        return dict(regs=r, scopes=[struct.unpack_from('<4I', self.data, at + 8 + 16 * k) for k in range(count)])

    def guard(self, t):
        to = t.regs[0] & ~1
        if not t.regs[0] & 1 or not (to - IMAGE in self.guarded or STUBS <= to < STUBS + 4 * len(self.stubs)):
            self.wrong(f'a call through a pointer to {to:#x}')

    # ---------------------------------------------------------------- what drivers call

    def arg(self, t, i):
        return t.regs[i] if i < 4 else self.peek(t.regs[SP] + 4 * (i - 4))

    def args(self, t, n):
        return [self.arg(t, i) for i in range(n)]

    def quiet(self, t, what):
        if self.irql:
            self.wrong(f'{what} after the crash, or with interrupts off')

    def file_work(self, t, what):
        self.quiet(t, what)
        if t.mutexes:
            self.wrong(f'{what} with a mutex in its hands')

    def KeGetCurrentIrql(self, t):
        return self.irql

    def RtlGetVersion(self, t):
        size, = struct.unpack('<I', self.read(t.regs[0], 4))
        if size != 276:
            self.wrong(f'a version of {size} bytes')
        self.write(t.regs[0] + 4, struct.pack('<4I', 10, 0, getattr(self, 'build', 15035), 2))
        return 0

    def RtlInitUnicodeString(self, t):
        to, source = t.regs[0], t.regs[1]
        n = 0
        while source and self.read(source + n, 2) != b'\0\0':
            n += 2
        self.write(to, struct.pack('<HHI', n, n + 2 if source else 0, source))

    def RtlCopyUnicodeString(self, t):
        to, source = t.regs[0], t.regs[1]
        _, room, buffer = struct.unpack('<HHI', self.read(to, 8))
        length, _, data = struct.unpack('<HHI', self.read(source, 8))
        n = min(length, room)
        self.write(buffer, self.read(data, n))
        if n + 2 <= room:
            self.write(buffer + n, b'\0\0')
        self.write(to, struct.pack('<H', n))

    def RtlEqualUnicodeString(self, t):
        a, b = self.text(t.regs[0]), self.text(t.regs[1])
        return int(a.lower() == b.lower() if t.regs[2] & 0xff else a == b)

    def RtlCompareMemory(self, t):
        a, b = self.read(t.regs[0], t.regs[2]), self.read(t.regs[1], t.regs[2])
        return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), t.regs[2])

    def ExAllocatePoolWithTag(self, t):
        kind, size, tag = t.regs[:3]
        if not size or kind not in (0, 1, 0x200):
            self.wrong(f'pool of type {kind:#x}, {size} bytes')
        if getattr(self, 'pool_fails', 0):
            self.pool_fails -= 1
            if not self.pool_fails:
                return 0
        at = self.block(b'\xcd' * size)
        self.pool[at] = (size, tag)
        return at

    def ExFreePoolWithTag(self, t):
        at, tag = t.regs[:2]
        size, given = self.pool.pop(at, (0, 0))
        if not size or tag not in (given, 0):
            self.wrong(f'free of {at:#x} with another tag, or twice')
        self.unblock(at)

    # waiting

    def object(self, at, bytes_, **what):
        self.write(at, struct.pack('<I', 0x4b42_0b1e) + b'\x0b' * (bytes_ - 4))
        self.objects[at] = what

    def look(self, at, kind):
        o = self.objects.get(at)
        if not o or o['kind'] != kind or (o['kind'] != 'thread' and self.peek(at) != 0x4b42_0b1e):
            self.wrong(f'{at:#x} is no {kind}')
        return o

    def KeInitializeEvent(self, t):
        self.object(t.regs[0], 16, kind='event', auto=t.regs[1] == 1, set=bool(t.regs[2] & 0xff))

    def KeSetEvent(self, t):
        o = self.look(t.regs[0], 'event')
        before, o['set'] = o['set'], True
        return int(before)

    def KeClearEvent(self, t):
        self.look(t.regs[0], 'event')['set'] = False

    def KeWaitForSingleObject(self, t):
        what, _, _, alertable, limit = self.args(t, 5)
        self.quiet(t, 'waiting')
        o = self.objects.get(what)
        if not o or o['kind'] not in ('event', 'thread'):
            self.wrong(f'waiting for {what:#x}, which is nothing')
        deadline = None
        if limit:
            v, = struct.unpack('<q', self.read(limit, 8))
            if v > 0:
                self.wrong('a time of day as a limit')
            deadline = self.now - v
        t.wait = (what, deadline, o['kind'] == 'thread' and o['thread'].ended)
        return 0

    def KeDelayExecutionThread(self, t):
        self.quiet(t, 'sleeping')
        v, = struct.unpack('<q', self.read(t.regs[2], 8))
        t.wait = (None, self.now - v, False)
        return 0

    def KeStallExecutionProcessor(self, t):
        self.now += 10 * t.regs[0]

    def KeQueryInterruptTime(self, t):
        return self.now & 0xffffffff, self.now >> 32

    def KeQueryPerformanceCounter(self, t):
        to, frequency = t.regs[:2]
        self.write(to, struct.pack('<q', self.now * 12 // 10))
        if frequency:
            self.write(frequency, struct.pack('<q', 12_000_000))
        return to

    def KeInitializeGuardedMutex(self, t):
        self.object(t.regs[0], 32, kind='mutex', owner=None)

    def KeAcquireGuardedMutex(self, t):
        self.quiet(t, 'a mutex')
        o = self.look(t.regs[0], 'mutex')
        if o['owner'] is t:
            self.wrong('it takes a mutex that it holds already')
        t.wait = (t.regs[0], None, False)

    def KeReleaseGuardedMutex(self, t):
        o = self.look(t.regs[0], 'mutex')
        if o['owner'] is not t:
            self.wrong('it lets go a mutex that it does not hold')
        o['owner'] = None
        t.mutexes.remove(t.regs[0])

    def PsCreateSystemThread(self, t):
        handle, _, oa, process, _, routine, context = self.args(t, 7)
        if getattr(self, 'no_threads', False):
            return 0xc000009a
        new = self.thread('worker', routine, [context])
        new.object = self.block(b'\0' * 64)
        self.objects[new.object] = dict(kind='thread', thread=new)
        self.write(handle, struct.pack('<I', self.handle(('thread', new))))
        return 0

    def PsTerminateSystemThread(self, t):
        if t.mutexes:
            self.wrong('a thread ends with a mutex in its hands')
        t.ended = True

    # objects

    def handle(self, what):
        h = 0x80000000 + 4 * (len(self.handles) + 1)
        self.handles[h] = what
        return h

    def ZwClose(self, t):
        if not self.handles.get(t.regs[0]):
            self.wrong(f'close of {t.regs[0]:#x}')
        self.handles[t.regs[0]] = None
        return 0

    def ObReferenceObjectByHandle(self, t):
        h, _, _, _, to = self.args(t, 5)
        what = self.handles.get(h)
        if not what or what[0] != 'thread':
            self.wrong('no such handle')
        self.objects[what[1].object]['refs'] = 1
        self.write(to, struct.pack('<I', what[1].object))
        return 0

    def ObfDereferenceObject(self, t):
        o = self.objects.get(t.regs[0])
        if not o or not o.get('refs'):
            self.wrong(f'{t.regs[0]:#x} was not referenced')
        o['refs'] -= 1

    def IoGetDeviceObjectPointer(self, t):
        name, _, file, device = self.args(t, 4)
        if self.text(name).lower() != '\\device\\dxgkrnl' or not self.dxgk.loaded:
            return NOT_FOUND
        at = self.block(b'\0' * 64)
        self.objects[at] = dict(kind='file', refs=1)
        self.write(file, struct.pack('<I', at))
        self.write(device, struct.pack('<I', at + 32))
        return 0

    def IoBuildDeviceIoControlRequest(self, t):
        code, device, _, _, out, size, internal, event, iosb = self.args(t, 9)
        self.look(event, 'event')
        irp = self.block(b'\0' * 128)
        self.objects[irp] = dict(kind='irp', code=code, out=out, size=size, internal=internal & 0xff, iosb=iosb, event=event)
        return irp

    def IofCallDriver(self, t):
        o = self.objects.get(t.regs[1])
        if not o or o['kind'] != 'irp' or not o['internal']:
            self.wrong('no such request')
        status = self.dxgk.control(o['code'], o['out'], o['size'])
        self.write(o['iosb'], struct.pack('<II', status, 4))
        if getattr(self, 'slow_dxgkrnl', False):                # it finishes later, and says so
            o_event = self.objects[o['event']]
            o_event['set'] = True
            return 0x103
        return status

    def ZwLoadDriver(self, t):
        self.file_work(t, 'loading a driver')
        name = self.text(t.regs[0]).lower()
        if name != '\\registry\\machine\\system\\currentcontrolset\\services\\dxgkrnl':
            self.wrong(f'it loads {name}')
        if self.dxgk.loaded:
            return 0xc000010e
        self.dxgk.loaded = True
        return 0

    def IoRegisterDriverReinitialization(self, t):
        """Windows remembers the routine, and with it that the driver has to stay for now."""
        driver, routine, context = self.args(t, 3)
        if t.name != 'DriverEntry' or driver != self.dxgk.driver:
            self.wrong('a driver asks for this in DriverEntry, and for itself')
        if not self.dxgk.table:
            self.wrong('it asks to stay, but dxgkrnl does not have it')
        if not getattr(self, 'no_room', False):                 # without memory it does nothing, and says nothing
            self.dxgk.later.append((routine, context))
        return 0

    def ZwUnloadDriver(self, t):
        return 0

    def ExCreateCallback(self, t):
        to, oa, create, many = self.args(t, 4)
        if self.text(self.peek(oa + 8)) != '\\Callback\\PowerState':
            self.wrong('another callback')
        if getattr(self, 'no_callbacks', False):
            return NOT_FOUND
        at = self.block(b'\0' * 16)
        self.objects[at] = dict(kind='callback', refs=1)
        self.write(to, struct.pack('<I', at))
        return 0

    def ExRegisterCallback(self, t):
        self.look_callback(t.regs[0])
        at = self.block(b'\0' * 16)
        self.callbacks[at] = (t.regs[1], t.regs[2])
        return at

    def look_callback(self, at):
        if self.objects.get(at, {}).get('kind') != 'callback':
            self.wrong('no such callback')

    def ExUnregisterCallback(self, t):
        if not self.callbacks.pop(t.regs[0], None):
            self.wrong('a callback that is not registered')

    def power(self, on):
        """The kernel tells that it leaves S0 (0), or that it is back (1)."""
        for routine, context in list(self.callbacks.values()):
            self.call('power callback', routine, context, 3, on)

    def PoDisableSleepStates(self, t):
        if t.regs[0] or t.regs[1] != 7:
            self.wrong('other sleep states')
        self.sleep_blocks.add(0x51ee9)
        self.write(t.regs[2], struct.pack('<I', 0x51ee9))
        return 0

    def PoReenableSleepStates(self, t):
        if t.regs[0] not in self.sleep_blocks:
            self.wrong('sleep states that were not disabled')
        self.sleep_blocks.remove(t.regs[0])

    def ZwPowerInformation(self, t):
        what, _, _, out, size = self.args(t, 5)
        if what != 75 or size != 4:
            self.wrong(f'power information {what}')
        role = getattr(self, 'role', 8)
        if role is None:
            return 0xc00000bb
        self.write(out, struct.pack('<I', role))
        return 0

    def ZwQuerySystemInformation(self, t):
        what, out, size, needed = self.args(t, 4)
        if what != 126 or size != 32:
            self.wrong(f'system information {what}, {size} bytes')
        boot = self.hardware.boot_picture()
        if not boot:
            return 0xc0000001
        self.write(out, boot)
        return 0

    # device memory

    def MmMapIoSpaceEx(self, t):
        low, high, size, protect = self.args(t, 4)
        if high or not size:
            self.wrong(f'mapping of {high:#x}{low:08x}')
        if getattr(self, 'maps_fail', 0):
            self.maps_fail -= 1
            if not self.maps_fail:
                return 0
        return self.hardware.map(low, size, protect)

    def MmUnmapIoSpace(self, t):
        self.hardware.unmap(t.regs[0], t.regs[1])

    # registry

    def path(self, oa):
        length, root, name, attributes = struct.unpack('<4I', self.read(oa, 16))
        if length != 24 or not attributes & 0x200:
            self.wrong('object attributes without OBJ_KERNEL_HANDLE')
        text = self.text(name)
        if root:
            kind, base = self.handles.get(root) or ('', '')
            if kind != 'key':
                self.wrong('a root that is no key')
            text = base + '\\' + text
        return text.lower()

    def ZwOpenKey(self, t):
        to, access, oa = self.args(t, 3)
        self.file_work(t, 'the registry')
        path = self.path(oa)
        if path not in self.card.keys:
            return NOT_FOUND
        self.write(to, struct.pack('<I', self.handle(('key', path))))
        return 0

    def ZwCreateKey(self, t):
        to, access, oa = self.args(t, 3)
        self.file_work(t, 'the registry')
        path = self.path(oa)
        if path.rsplit('\\', 1)[0] not in self.card.keys:
            return NOT_FOUND
        self.card.keys.setdefault(path, {})
        self.write(to, struct.pack('<I', self.handle(('key', path))))
        return 0

    def key_of(self, h):
        kind, path = self.handles.get(h) or ('', '')
        if kind != 'key':
            self.wrong('no key')
        return self.card.keys[path]

    def ZwSetValueKey(self, t):
        h, name, _, kind, data, size = self.args(t, 6)
        self.file_work(t, 'the registry')
        self.key_of(h)[self.text(name)] = (kind, self.read(data, size))
        return 0

    def ZwQueryValueKey(self, t):
        h, name, how, out, size, needed = self.args(t, 6)
        self.file_work(t, 'the registry')
        v = self.key_of(h).get(self.text(name))
        if how != 2 or not v:
            return NOT_FOUND
        answer = struct.pack('<III', 0, v[0], len(v[1])) + v[1]
        self.write(needed, struct.pack('<I', len(answer)))
        self.write(out, answer[:size])
        return 0 if len(answer) <= size else 0x80000005

    # files

    def ZwCreateFile(self, t):
        to, access, oa, iosb, _, _, share, how, options, _, _ = self.args(t, 11)
        self.file_work(t, 'a file')
        path = self.path(oa)
        if options & 0xa != 0xa:
            self.wrong('the file is not written through')
        if self.card.broken:
            return self.card.broken
        if path not in self.card.files and how != 3:
            return NOT_FOUND
        self.card.files.setdefault(path, b'')
        self.write(to, struct.pack('<I', self.handle(('file', path))))
        return 0

    def file_of(self, t, h, buffer, size, at):
        kind, path = self.handles.get(h) or ('', '')
        if kind != 'file' or buffer % 512 or size % 512:
            self.wrong('a transfer without cache that is not aligned')
        return path, struct.unpack('<q', self.read(at, 8))[0]

    def ZwReadFile(self, t):
        h, _, _, _, iosb, buffer, size, at, _ = self.args(t, 9)
        path, at = self.file_of(t, h, buffer, size, at)
        data = self.card.files[path][at:at + size]
        if not data:
            return EOF
        self.write(buffer, data)
        self.write(iosb, struct.pack('<II', 0, len(data)))
        return 0

    def ZwWriteFile(self, t):
        h, _, _, _, iosb, buffer, size, at, _ = self.args(t, 9)
        path, at = self.file_of(t, h, buffer, size, at)
        if getattr(self.card, 'read_only', False):
            return 0xc00000a2
        if getattr(self, 'slow_card', 0):
            t.wait = (None, self.now + int(self.slow_card * SECOND), False)
        self.card.files[path] = self.read(buffer, size)
        self.card.writes += 1
        self.write(iosb, struct.pack('<II', 0, size))
        return 0

    def ZwFlushBuffersFile(self, t):
        return 0

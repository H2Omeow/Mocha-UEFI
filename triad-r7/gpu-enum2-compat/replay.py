"""Execute the selector's linked Thumb instructions. Only the two thunks are mocked."""
from collections import Counter
from itertools import permutations
import struct

import pefile
import unicorn as uc
from unicorn import arm_const as arm

PAGE = 0x1000
STACK, OUT, THUNKS = 0x400000, 0x410000, 0x420000
ENUM, CLOSE, STOP = THUNKS, THUNKS + 4, THUNKS + 8
SP, SLOT = STACK + PAGE - 16, OUT + PAGE - 4
LIMIT = 16
BADPTR = 0xbadf0000  # deliberately unmapped
REGS = [getattr(arm, 'UC_ARM_REG_R' + str(i)) for i in range(13)]
SAVE = tuple(0x10000 + n * 0x100 for n in range(8))
(OK, ARGUMENT, COUNT_FAILED, LIMIT_EXCEEDED, FILL_FAILED, CHANGED, MALFORMED,
 DUPLICATE, NO_MATCH, NO_SOURCE, CLOSE_FAILED) = range(11)
BOARD = (0x12ab34cd, 0xffac1234)
H, F, G = 0x110011, 0x220022, 0x330033


def words(*xs):
    return struct.pack('<' + 'I' * len(xs), *xs)


def row(h, luid=BOARD, sources=1, move=0):
    return (h, *luid, sources, move)


class Machine:
    def __init__(self, image):
        pe = pefile.PE(str(image))
        header = pe.OPTIONAL_HEADER
        base = header.ImageBase
        self.entry = base + pe.DIRECTORY_ENTRY_EXPORT.symbols[0].address
        self.u = u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB | uc.UC_MODE_LITTLE_ENDIAN)
        u.mem_map(base, header.SizeOfImage, uc.UC_PROT_READ)
        u.mem_write(base, pe.get_memory_mapped_image())
        for section in pe.sections:
            if section.Characteristics & 0x20000000:
                size = max(section.Misc_VirtualSize, section.SizeOfRawData)
                u.mem_protect(base + section.VirtualAddress, (size + PAGE - 1) & -PAGE,
                              uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        for addr in (STACK, OUT):
            u.mem_map(addr, PAGE, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        u.mem_write(STACK, b'\xa5' * PAGE)  # retain the same stack across calls
        u.mem_map(THUNKS, PAGE, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        for addr in (ENUM, CLOSE):
            u.mem_write(addr, b'\x70\x47')  # bx lr
            u.hook_add(uc.UC_HOOK_CODE, self.callback, begin=addr, end=addr)
        self.counts = Counter()

    def need(self, ok, why):
        if not ok:
            raise AssertionError(f'{self.name}: {why}')

    def get(self, addr, n):
        return struct.unpack('<' + 'I' * n, self.u.mem_read(addr, 4 * n))

    def callback(self, u, addr, size, unused):
        arg = u.reg_read(REGS[0])
        sp = u.reg_read(arm.UC_ARM_REG_SP)
        packet_size = 8 if addr == ENUM else 4
        self.need(STACK <= sp <= arg <= SP - packet_size and sp % 8 == 0 and arg % 4 == 0,
                  'bad packet pointer or unaligned callback frame')
        self.need(self.get(SLOT, 1)[0] == self.initial, 'transferred handle before cleanup finished')
        if addr == ENUM:
            n, buf = self.get(arg, 2)
            self.enum_calls += 1
            if self.enum_calls == 1:
                self.need((n, buf) == (0, 0), 'expected a fresh count-only query')
                u.mem_write(arg, words(self.count, self.count_ptr))
                status = self.count_status
            else:
                self.need(self.enum_calls == 2 and n == self.count and 0 < n <= LIMIT, 'bad fill count or retry')
                self.need(sp <= buf <= SP - n * 20 and buf % 4 == 0, 'bad fill buffer')
                self.need(bytes(u.mem_read(buf, n * 20)) == bytes(n * 20), 'old rows in fill buffer')
                for i, entry in enumerate(self.entries):
                    self.need(i < n, 'fixture exceeds supplied capacity')
                    if entry is None:
                        continue  # model an unwritten slot
                    u.mem_write(buf + 20 * i, words(*entry))
                    if not self.fill_status and i < self.reported and entry[0]:
                        self.issued.add(entry[0])
                self.live.update(self.issued)
                u.mem_write(arg, words(self.reported, buf if self.fill_ptr is None else self.fill_ptr))
                status = self.fill_status
        else:
            h, = self.get(arg, 1)
            self.need(h in self.live and h not in self.attempted, f'close of unissued, stale or repeated {h:#x}')
            self.attempted.append(h)
            status = self.errors.get(h, 0)
            if not status or self.failure_consumes:
                self.live.remove(h)
        for reg in REGS[1:4] + REGS[12:13]:
            u.reg_write(reg, 0xbad0cafe)
        u.reg_write(REGS[0], status)

    def check(self, name, expected, entries=(), *, board=BOARD, winner=0, count=None, reported=None,
              count_status=0, fill_status=0, count_ptr=0, fill_ptr=None, errors=None, failure_consumes=False,
              initial=0, out=SLOT, enum=ENUM | 1, close=CLOSE | 1, calls=2, close_order=None):
        self.name = name
        self.entries, self.initial = entries, initial
        self.count = len(entries) if count is None else count
        self.reported = self.count if reported is None else reported
        self.count_status, self.fill_status = count_status, fill_status
        self.count_ptr, self.fill_ptr = count_ptr, fill_ptr
        self.errors, self.failure_consumes = errors or {}, failure_consumes
        self.enum_calls, self.issued, self.live, self.attempted = 0, set(), set(), []
        u = self.u
        guard = b'\x5a' * (PAGE - 4)
        u.mem_write(OUT, guard + words(initial))
        for reg, val in zip(REGS[:4], (enum, close, *board)):
            u.reg_write(reg, val)
        for reg, val in zip(REGS[4:12], SAVE):
            u.reg_write(reg, val)
        u.mem_write(SP, words(out))
        u.reg_write(arm.UC_ARM_REG_SP, SP)
        u.reg_write(arm.UC_ARM_REG_LR, STOP | 1)
        u.emu_start(self.entry | 1, STOP, count=100000)
        self.need(u.reg_read(arm.UC_ARM_REG_PC) == STOP and u.reg_read(arm.UC_ARM_REG_SP) == SP and
                  tuple(u.reg_read(r) for r in REGS[4:12]) == SAVE, 'did not return with ARM ABI preserved')
        status = u.reg_read(REGS[0])
        self.need((status, self.enum_calls) == (expected, calls), f'unexpected result/calls {(status, self.enum_calls)}')
        self.need(bytes(u.mem_read(OUT, PAGE)) == guard + words(winner or initial), 'bad ownership result or guard')
        keep = {winner} if winner else set()
        self.need(set(self.attempted) == self.issued - keep, f'wrong cleanup {self.attempted}')
        if close_order is not None:
            self.need(self.attempted == close_order, 'rollback order: ' + repr(self.attempted))
        uncertain = self.issued.intersection(self.errors) if not failure_consumes else set()
        self.need(self.live == keep | uncertain, f'unexpected live tokens: {self.live}')
        if winner:
            self.need(status == OK and winner in self.live, 'returned handle is already closed')
            self.live.remove(winner)  # caller now owns this one close; model explicit release
            self.counts['caller_releases'] += 1
        self.counts['cases'] += 1
        self.counts['refusals'] += int(status != OK)
        self.counts['enum_calls'] += self.enum_calls
        self.counts['helper_close_attempts'] += len(self.attempted)


def run(image):
    m = Machine(image)
    match = row(H)
    low_only = row(F, (BOARD[0], 0))
    high_only = row(G, (0, BOARD[1]))
    for rows in permutations([match, low_only, high_only]):
        m.check('order, both LUID halves', OK, rows, winner=H)
    # All capacities and every target position, including the bound itself.
    for n in range(1, LIMIT + 1):
        for i in range(n):
            items = [row(100 + j, (j + 1, 0)) for j in range(n)]
            items[i] = row(H, move=1)
            m.check(f'capacity {n} slot {i}', OK, items, winner=H)
    for board in [(0, 0x80000000), (0xffffffff, 0), (0xffffffff, 0xffffffff)]:
        m.check('nonzero full LUID', OK, [row(H, board, 2)], board=board, winner=H)
    m.check('not first, move preference irrelevant', OK, [row(F, (9, 9), sources=0, move=1), match], winner=H)
    m.check('no full match', NO_MATCH, [low_only, high_only])
    m.check('matching but zero display sources', NO_SOURCE, [low_only, row(H, sources=0, move=1)])
    m.check('zero handle', MALFORMED, [match, row(0, (2, 3))])
    m.check('zero returned LUID', MALFORMED, [match, row(F, (0, 0))])
    m.check('unwritten slot on previously populated stack', MALFORMED, [None, low_only])
    m.check('same handle, different LUID', DUPLICATE, [match, row(H, (2, 3)), high_only])
    m.check('same handle and LUID', DUPLICATE, [match, match])
    m.check('duplicate match, one source-less', DUPLICATE, [match, row(F, sources=0)])
    m.check('duplicate foreign handle', DUPLICATE, [match, low_only, row(F, (2, 3))])
    m.check('duplicate foreign LUID', DUPLICATE, [match, low_only, row(G, (BOARD[0], 0))])
    m.check('count zero', NO_MATCH, count=0, calls=1)
    for n in (LIMIT + 1, 0x80000000, 0xffffffff):
        m.check('impossible count', LIMIT_EXCEEDED, count=n, calls=1)
    for n in (0, 1, 2, 4, 0xffffffff):
        m.check('shrunk/grown fill, ignore stale tail', CHANGED, [low_only, high_only, match], reported=n)
    m.check('unchanged count but missing final row', MALFORMED, [low_only, high_only], count=3)
    m.check('count pointer clobbered', MALFORMED, [match], count_ptr=BADPTR, calls=1)
    m.check('fill pointer clobbered, never followed', MALFORMED, [low_only, match], fill_ptr=BADPTR)
    m.check('fill pointer nulled', MALFORMED, [match], fill_ptr=0)
    for status in (1, 0x103, 0x80000005, 0xc0000023, 0xc0000001):
        m.check('failed count ignores fake outputs', COUNT_FAILED, count=0xffffffff,
                count_ptr=BADPTR, count_status=status, calls=1)
        m.check('failed fill ignores fake outputs', FILL_FAILED, [match, low_only], fill_status=status,
                reported=0xffffffff, fill_ptr=BADPTR)
        for consumed in (False, True):
            m.check('close failure, withhold and roll back', CLOSE_FAILED, [match, low_only, high_only],
                    errors={F: status}, failure_consumes=consumed, close_order=[F, G, H])
            m.check('rollback also failed', CLOSE_FAILED, [match, low_only], errors={F: status, H: status},
                    failure_consumes=consumed, close_order=[F, H])
    m.check('close failure on no match', CLOSE_FAILED, [low_only, high_only], errors={F: 1})
    for kw in ({'board': (0, 0)}, {'initial': H}, {'out': 0}, {'enum': 0}, {'close': 0}):
        m.check('invalid input or occupied slot', ARGUMENT, [match], calls=0, **kw)
    return dict(m.counts)

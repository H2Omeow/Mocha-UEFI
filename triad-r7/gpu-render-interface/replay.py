"""Replay the linked ARMNT export. Only the synchronous KMT thunks are modeled."""
from collections import Counter
from struct import pack, unpack

import pefile
import unicorn as uc
from unicorn import arm_const as arm

API = b'MochaQueryInterfaceRender'
(OK, ARGUMENT, OPEN_FAILED, BAD_OPEN, LUID_MISMATCH, QUERY_FAILED, BAD_QUERY,
 NOT_HARDWARE_RENDER, CLOSE_FAILED) = range(9)
PAGE = 0x1000
STACK, PATH, OUT, THUNKS = 0x70000000, 0x70010000, 0x70030000, 0x70040000
PATH_END = PATH + 16 * PAGE    # NUL at the very end of readable memory
SP, SLOT = STACK + PAGE - 16, OUT + PAGE - 4
OPEN, QUERY, CLOSE, STOP = (THUNKS + 4 * i for i in range(4))
REGS = [getattr(arm, 'UC_ARM_REG_R' + str(i)) for i in range(13)]
SAVED = tuple(0x12340000 + 0x101 * i for i in range(8))
BOARD = (0x1234abcd, 0xfee17698)
HANDLE, BADPTR, SENTINEL = 0xf010d019, 0xbadf0000, 0x5c5a10af
# Opaque UTF-16 input, not a suggested board identity, name or discovery rule.
NAME = (r'\\?\opaque#private#' + '\u03a9\0').encode('utf-16le')
GUARD = b'\x5a' * (PAGE - 4)


def words(*xs):
    return pack('<' + 'I' * len(xs), *xs)


class Machine:
    def __init__(self, image):
        u = self.u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB | uc.UC_MODE_LITTLE_ENDIAN)
        with pefile.PE(str(image)) as pe:
            h = pe.OPTIONAL_HEADER
            if (pe.FILE_HEADER.Machine, h.Magic) != (0x1c4, 0x10b):
                raise ValueError('expected Windows ARMNT PE32')
            matches = [s for s in pe.DIRECTORY_ENTRY_EXPORT.symbols if s.name == API]
            if len(matches) != 1 or matches[0].forwarder:
                raise ValueError('missing or forwarded client export')
            base = h.ImageBase
            self.entry = base + matches[0].address
            u.mem_map(base, h.SizeOfImage, uc.UC_PROT_READ)
            u.mem_write(base, pe.get_memory_mapped_image())
            for s in pe.sections:
                if s.Characteristics & 0x20000000:
                    n = max(s.Misc_VirtualSize, s.SizeOfRawData)
                    u.mem_protect(base + s.VirtualAddress, (n + PAGE - 1) & -PAGE,
                                  uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        u.mem_map(PATH, PATH_END - PATH, uc.UC_PROT_READ)
        for addr in (STACK, OUT):
            u.mem_map(addr, PAGE, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        u.mem_write(STACK, b'\xa5' * PAGE)  # intentionally reused between cases
        u.mem_map(THUNKS, PAGE, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        for addr in (OPEN, QUERY, CLOSE):
            u.mem_write(addr, b'\x70\x47')  # bx lr
            u.hook_add(uc.UC_HOOK_CODE, self.callback, begin=addr, end=addr)
        u.hook_add(uc.UC_HOOK_MEM_WRITE, self.publish, begin=OUT, end=OUT + PAGE - 1)
        self.stats = Counter()

    def need(self, condition, message):
        if not condition:
            raise AssertionError(f'{self.name}: {message}')

    def read_words(self, addr, n):
        return unpack('<' + 'I' * n, self.u.mem_read(addr, n * 4))

    def publish(self, u, access, addr, size, value, unused):
        self.need(self.want == OK and self.calls == 'OQC' and not self.live,
                  'wrote caller output before a qualifying query and confirmed close')
        self.need(SLOT <= addr and addr + size <= SLOT + 4, 'write outside output word')
        self.stored = True

    def callback(self, u, addr, size, unused):
        event = {OPEN: 'O', QUERY: 'Q', CLOSE: 'C'}[addr]
        self.calls += event
        self.need(self.trace.startswith(self.calls), f'unexpected callback sequence {self.calls}')
        self.need(self.read_words(SLOT, 1) == (self.initial,), 'published during callbacks')
        arg = u.reg_read(REGS[0])
        sp = u.reg_read(arm.UC_ARM_REG_SP)
        nbytes = 4 if event == 'C' else 16
        self.need(STACK <= sp <= arg <= SP - nbytes and sp % 8 == 0 and arg % 4 == 0,
                  'bad packet address or stack alignment')
        if event == 'O':
            self.need(self.read_words(arg, 4) == (self.path, 0, 0, 0), 'bad open input or stale outputs')
            self.need(u.mem_read(self.path, len(self.raw)) == self.raw, 'wrong interface name')
            if self.new_path is not None:
                u.mem_write(arg, words(self.new_path))
            if self.handle is not None:
                u.mem_write(arg + 4, words(self.handle))
            if self.luid is not None:
                u.mem_write(arg + 8, words(*self.luid))
            status = self.open_status
            self.grant = self.live = (self.handle or 0) if status == 0 else 0
        elif event == 'Q':
            h, kind, buf, n = self.read_words(arg, 4)
            self.need(h == self.live != 0 and kind == 15 and n == 4, 'wrong handle, query type or size')
            self.need(sp <= buf <= SP - 4 and buf % 4 == 0 and (buf + 4 <= arg or buf >= arg + 16),
                      'type buffer is not a separate private stack word')
            self.need(self.read_words(buf, 1) == (0,), 'stale adapter type')
            if self.flags is not None:
                u.mem_write(buf, words(self.flags))
            for index, value in self.changes.items():
                u.mem_write(arg + 4 * index, words(value))
            status = self.query_status
        else:
            self.need(self.read_words(arg, 1) == (self.live,) and self.live != 0,
                      'closed an unissued, stale or substituted handle')
            status = self.close_status
            if not status or self.failure_consumes:
                self.live = 0
            if self.close_change is not None:
                u.mem_write(arg, words(self.close_change))
        for r in (*REGS[1:4], REGS[12]):
            u.reg_write(r, 0xbad0cafe)
        u.reg_write(REGS[0], status)

    def check(self, name, want, trace, *, board=BOARD, raw=NAME, path=None, cch=None,
              out=SLOT, initial=SENTINEL, thunks=(OPEN | 1, QUERY | 1, CLOSE | 1),
              handle=HANDLE, luid=BOARD, new_path=None, open_status=0, flags=1,
              changes=None, query_status=0, close_status=0, close_change=None, failure_consumes=False):
        self.name, self.want, self.trace, self.calls = name, want, trace, ''
        self.grant = self.live = 0
        self.stored = False
        self.initial, self.raw = initial, raw
        start = PATH_END - len(raw)
        self.path = start if path is None else path
        self.handle, self.luid, self.new_path, self.open_status = handle, luid, new_path, open_status
        self.flags, self.changes, self.query_status = flags, changes or {}, query_status
        self.close_status, self.close_change, self.failure_consumes = close_status, close_change, failure_consumes
        u = self.u
        u.mem_write(start, raw)
        u.mem_write(OUT, GUARD + words(initial))
        for r, value in zip(REGS[:4], (*thunks, self.path)):
            u.reg_write(r, value)
        for r, value in zip(REGS[4:12], SAVED):
            u.reg_write(r, value)
        u.mem_write(SP, words(len(raw) // 2 if cch is None else cch, *board, out))
        u.reg_write(arm.UC_ARM_REG_SP, SP)
        u.reg_write(arm.UC_ARM_REG_LR, STOP | 1)
        u.emu_start(self.entry | 1, STOP, count=1000000)
        self.need(u.reg_read(arm.UC_ARM_REG_PC) == STOP and u.reg_read(arm.UC_ARM_REG_SP) == SP and
                  tuple(u.reg_read(r) for r in REGS[4:12]) == SAVED, 'did not return with ARM ABI preserved')
        result = u.reg_read(REGS[0])
        self.need((result, self.calls) == (want, trace), f'returned {result} after {self.calls}, want {want}/{trace}')
        self.need(self.calls.count('C') == bool(self.grant), 'not exactly one close attempt per grant')
        self.need(self.live == (self.grant if close_status and not failure_consumes else 0), 'wrong disposition')
        self.need(self.stored == (want == OK), 'unexpected output publication count')
        self.need(u.mem_read(OUT, PAGE) == GUARD + words(flags if want == OK else initial), 'bad output or guard')
        self.stats.update(cases=1, successes=int(want == OK), refusals=int(want != OK),
                          open_calls=trace.count('O'), query_calls=trace.count('Q'), grants=int(bool(self.grant)),
                          close_attempts=trace.count('C'), close_status_failures=int(bool(close_status)),
                          publications=int(self.stored))


def run(path_to_pe):
    """Run synthetic synchronous callback cases, returning counters only on success."""
    m = Machine(path_to_pe)
    check = m.check
    # All four Win8 ADAPTERTYPE bits, including headless, display-only, and software.
    # Other provider bits are reported verbatim but not used as evidence.
    for extra in (0, 0x80004020):
        for bits in range(16):
            want = OK if bits & 1 and not bits & 4 else NOT_HARDWARE_RENDER
            check(f'capability word {extra | bits:#x}', want, 'OQC', flags=extra | bits)
    for board in ((0, 0x80000000), (0xffffffff, 0), (0xffffffff, 0xffffffff)):
        check('edge full-LUID match', OK, 'OQC', board=board, luid=board)
    for i in range(64):
        low, high = BOARD
        other = (low ^ (1 << i), high) if i < 32 else (low, high ^ (1 << (i - 32)))
        check(f'LUID differs in bit {i}', LUID_MISMATCH, 'OC', luid=other)
    for h in (1, 0x80000000, 0xffffffff):
        check('nonzero granted token', OK, 'OQC', handle=h)
    check('opaque one-WCHAR name', OK, 'OQC', raw=b'X\0\0\0', initial=0)
    check('local maximum path extent', OK, 'OQC', raw=b'Y\0' * 32766 + b'\0\0')
    check('unchanged previous success on refusal', NOT_HARDWARE_RENDER, 'OQC', flags=2, initial=1)
    check('success with unwritten type', NOT_HARDWARE_RENDER, 'OQC', flags=None)
    for raw in (b'\0\0', b'P\0Q\0', b'\0\0X\0\0\0', b'Q\0\0\0Z\0\0\0'):
        check('bad final or embedded NUL', ARGUMENT, '', raw=raw)
    for cch in (0, 1, len(NAME) // 2 - 1, len(NAME) // 2 + 1, 32768, 0xffffffff):
        check('wrong exact extent', ARGUMENT, '', cch=cch)
    for kw in ({'board': (0, 0)}, {'path': 0}, {'path': PATH_END - 3},
               {'path': 0xfffffffe, 'cch': 2}, {'out': 0}, {'out': SLOT + 1},
               {'out': PATH_END - 4}):
        check('bad LUID, null pointer, alignment, wrap or overlap', ARGUMENT, '', **kw)
    for i in range(3):
        thunks = [OPEN | 1, QUERY | 1, CLOSE | 1]
        thunks[i] = 0
        check('missing thunk', ARGUMENT, '', thunks=thunks)
    for kw in ({'handle': 0}, {'handle': None, 'luid': None}, {'handle': 0, 'new_path': BADPTR}):
        check('successful open without grant', BAD_OPEN, 'O', **kw)
    for kw in ({'new_path': 0}, {'new_path': BADPTR}, {'luid': None}, {'luid': (0, 0)}):
        check('malformed open with grant', BAD_OPEN, 'OC', **kw)
    for k, values in enumerate(((0, 0x22), (0, 57), (0, BADPTR, SLOT), (0, 3, 8, 0xffffffff))):
        for value in values:
            check(f'clobbered query word {k}', BAD_QUERY, 'OQC', changes={k: value})
    for status in (1, 0x103, 0x40000000, 0x80000005, 0xc0000001):
        check('failed open writes plausible grant', OPEN_FAILED, 'O', open_status=status)
        check('failed open writes junk', OPEN_FAILED, 'O', open_status=status, luid=(0, 0), new_path=BADPTR)
        check('failed query with plausible result', QUERY_FAILED, 'OQC', query_status=status)
        check('failed query also clobbers packet', QUERY_FAILED, 'OQC', query_status=status,
              changes={0: 0x123, 1: 57, 2: BADPTR, 3: 0xffffffff})
        for consumes in (False, True):
            for trace, kw in (('OQC', {}), ('OQC', {'flags': 5}), ('OC', {'luid': (1, 2)}),
                              ('OC', {'new_path': 0}), ('OQC', {'query_status': 1}),
                              ('OQC', {'changes': {0: 0x22}})):
                check('uncertain close: no retry or output', CLOSE_FAILED, trace, close_status=status,
                      failure_consumes=consumes, **kw)
    check('successful close rewrote handle', CLOSE_FAILED, 'OQC', close_change=0)
    return dict(m.stats)

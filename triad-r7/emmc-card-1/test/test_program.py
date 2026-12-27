"""Runs the compiled emmctest.exe in an emulator, on a made-up Windows with a made-up disk."""
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
import hashlib
import re
import struct
import sys

sys.path.append('<home>/.local/lib/python3.12/site-packages')
import pefile
import unicorn
from unicorn.arm_const import UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC, UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP

STUBS, STACK, BUFFER, COMMAND = 0x70000000, 0x60000000, 0x50000000, 0x51000000
SECTORS = 122142720
LINUX = bytes.fromhex('af3dc60f838472478e793d69d8477de4')
READS = {0x7405c: 'length', 0x70024: 'writable', 0x70050: 'layout'}         # nothing else may be asked of the disk


@lru_cache(64)
def block(n): return hashlib.shake_128(struct.pack('<Q', n)).digest(1 << 20)


def data(sector, count):
    out = b''.join(block(n) for n in range(sector >> 11, (sector + count - 1 >> 11) + 1))
    return out[(sector & 2047) * 512:][:count * 512]


class Windows:
    """problem: of the controller, 22 = switched off. after: seconds until the disk is there. spoil(k, sector, data): what the k-th read gives, or an error number."""
    def __init__(self, exe, parts, words='on log', problem=22, status=0, enable=0, later=0, after=3, chip=True, disk=True, there=True, opens=0, writable=False, style=1, first=4096, change=None, spoil=None,
                 last=b'EFI PART', broken=0, frequency=12_000_000):
        self.__dict__.update(locals()); self.now, self.reads, self.screen, self.file, self.code, self.errors, self.asked = 0.0, 0, '', '', None, 0, []
        self.table, at = [], first
        for name, sectors in parts: self.table.append([name, at, sectors]); at += sectors
        if change: self.table = change(self.table)
        u = self.u = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB); u.ctl_set_cpu_model(unicorn.arm_const.UC_CPU_ARM_CORTEX_A15)
        u.reg_write(UC_ARM_REG_C1_C0_2, 0xf << 20); u.reg_write(UC_ARM_REG_FPEXC, 1 << 30)        # with NEON
        pe = pefile.PE(str(exe)); image = pe.get_memory_mapped_image(); base = pe.OPTIONAL_HEADER.ImageBase
        u.mem_map(base, len(image) + 0xfffff & ~0xfffff); u.mem_write(base, bytes(image))
        for place, size in ((STUBS, 0x1000), (STACK, 0x100000), (BUFFER, 1 << 20), (COMMAND, 0x1000)): u.mem_map(place, size)
        self.names = {}
        for dll in pe.DIRECTORY_ENTRY_IMPORT:
            for i in dll.imports:
                a = STUBS + 4 * len(self.names); self.names[a] = i.name.decode(); u.mem_write(a, b'\x70\x47\x00\xbf'); u.mem_write(i.address, struct.pack('<I', a | 1))       # bx lr
        u.mem_write(COMMAND, f'emmctest.exe {words}\0'.encode('utf-16le')); u.hook_add(unicorn.UC_HOOK_CODE, self.call, None, STUBS, STUBS + 0xfff)
        u.reg_write(UC_ARM_REG_SP, STACK + 0xff000); u.reg_write(UC_ARM_REG_LR, STUBS + 0xf01); self.entry = base + pe.OPTIONAL_HEADER.AddressOfEntryPoint | 1

    def run(self):
        self.u.emu_start(self.entry, STUBS + 0xf00)
        assert self.code is not None, 'it did not end by itself'
        return self

    def wide(self, p):
        out = b''
        while (c := bytes(self.u.mem_read(p, 2))) != b'\0\0': out += c; p += 2
        return out.decode('utf-16le')

    def put(self, p, *v): self.u.mem_write(p, struct.pack(f'<{len(v)}I', *v))

    def call(self, u, address, size, user):
        if address not in self.names: return
        sp = u.reg_read(UC_ARM_REG_SP); a = [u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)] + list(struct.unpack('<4I', u.mem_read(sp, 16)))
        r = getattr(self, self.names[address])(*a[:8]); u.reg_write(UC_ARM_REG_R0, (r or 0) & 0xffffffff)

    # kernel32
    def GetStdHandle(self, n, *_): assert n == 0xfffffff5; return 7
    def SetThreadExecutionState(self, *_): return 1
    def GetCommandLineW(self, *_): return COMMAND
    def GetLastError(self, *_): return self.errors
    def Sleep(self, ms, *_): self.now += ms / 1000
    def QueryPerformanceFrequency(self, p, *_): self.put(p, self.frequency, 0); return 1
    def QueryPerformanceCounter(self, p, *_): v = int(self.now * self.frequency) + 0xfff00000; self.put(p, v & 0xffffffff, v >> 32); return 1
    def ExitProcess(self, code, *_): self.code = code; self.u.emu_stop()

    def VirtualAlloc(self, at, size, how, rights, *_): assert (at, size, how, rights) == (0, 1 << 20, 0x3000, 4); return BUFFER

    def WriteFile(self, h, p, n, done, over, *_):
        s = bytes(self.u.mem_read(p, n)).decode('ascii'); assert h in (7, 8) and s.endswith('\r\n') and s.count('\n') == 1 and n < 200, s; self.put(done, n)
        if h == 7: self.screen += s
        else: self.file += s
        return 1

    def CreateFileW(self, name, access, share, security, how, flags, *_):
        name = self.wide(name)
        if name == 'result.txt': assert (access, how) == (4, 4); return 8
        assert name == '\\\\?\\SD#DISK&GENERIC&MMC01&1.2#4&2632A0CE&0&SECRET&0#{53f56307-b6bf-11d0-94f2-00a0c91efb8b}' and (access, share, how) == (0x80000000, 3, 3), name       # for reading only
        self.errors = self.opens; return 0xffffffff if self.opens else 9

    def SetFilePointerEx(self, h, _, low, high, new, how, *__): assert (h, new, how) == (9, 0, 0); self.at = low | high << 32; return 1

    def ReadFile(self, h, p, n, done, over, *_):
        assert h == 9 and p == BUFFER and not n % 512 and not self.at % 512 and n <= 1 << 20 and self.at + n <= self.sectors * 512
        first, k = self.at // 512, self.reads; self.reads += 1; self.now += .0005 + n / 40e6; d = data(first, n // 512)
        if first == self.sectors - 1: d = self.last.ljust(512, b'\0')
        if self.spoil: d = self.spoil(k, first, d)
        if isinstance(d, int): self.errors = d; self.put(done, 0); return 0
        self.u.mem_write(p, d); self.put(done, n); return 1

    def DeviceIoControl(self, h, code, given, given_bytes, answer, room, done, over):
        assert h == 9 and not given and not given_bytes and not over; self.asked.append(READS[code]); d = getattr(self, 'ask_' + READS[code])()
        if isinstance(d, int): self.errors = d; self.put(done, 0); return 0
        assert len(d) <= room; self.u.mem_write(answer, d) if d else None; self.put(done, len(d)); return 1

    sectors = SECTORS
    def ask_length(self): return struct.pack('<Q', self.broken or self.sectors * 512)
    def ask_writable(self): return b'' if self.writable else 19
    def ask_layout(self):
        """DRIVE_LAYOUT_INFORMATION_EX as in ntdddisk.h, with an unused entry as Windows sometimes has one."""
        out = struct.pack('<II16sQQII', self.style, len(self.table) + 1, bytes(range(16)), 34 * 512, (self.sectors - 67) * 512, 128, 0)
        for i, (name, at, sectors) in enumerate(self.table + [['', 0, 0]]): out += struct.pack('<IIQQII16s16sQ72s', 1, 0, at * 512, sectors * 512, i + 1, 0, LINUX, bytes(16), 1, name.encode('utf-16le'))
        assert len(out) == 48 + 144 * (len(self.table) + 1); return out

    # cfgmgr32: 1 the controller, 2 the chip, 3 the disk
    def CM_Locate_DevNodeW(self, p, name, flags, *_): assert self.wide(name) == 'ACPI\\MOCH0004\\4' and not flags; self.put(p, 1); return 0 if self.there else 13
    def CM_Get_DevNode_Status(self, state, problem, node, flags, *_):
        bad = self.problem if node == 1 and (self.problem != 0 or self.now < self.later) else 0; self.put(state, 0x1802400 if bad or node == 1 and self.now < self.later else 0x180200a); self.put(problem, bad); return 0
    def CM_Get_DevNode_PropertyW(self, node, key, kind, p, size, flags, *_): assert bytes(self.u.mem_read(key + 16, 4)) == b'\x0c\0\0\0'; self.put(p, self.status); return 0
    def CM_Enable_DevNode(self, node, flags, *_):
        assert (node, flags, self.problem) == (1, 0, 22)
        if not self.enable: self.problem = self.status and 10; self.later += self.now
        return self.enable
    def CM_Get_Child(self, p, node, flags, *_):
        there = {1: self.chip and self.problem == 0, 2: self.disk and self.now >= self.after}[node]; self.put(p, node + 1); return 0 if there else 13
    def CM_Get_Device_IDW(self, node, p, room, flags, *_):
        assert node == 3; name = 'SD\\DISK&GENERIC&MMC01&1.2\\4&2632A0CE&0&SECRET&0\0'; assert len(name) <= room; self.u.mem_write(p, name.encode('utf-16le')); return 0


def left_out(t): return t[1:-1] + [[t[-1][0], t[-1][1], t[-1][2] - 33]]
def wrong(t): return [[n, a, s + (n in ('APP', 'CAC', 'UDA'))] for n, a, s in t]
def error(at, number): return lambda k, sector, d: number if k == at else d
def change(at): return lambda k, sector, d: d[:-4] + b'\0\1\2\3' if k == at else d


# name: how it differs, whether all is good, words that must be there
LNX = 20                    # the first 20 reads are the boot partition, then 64 + 64 and 500 + 500, then the last sector
CASES = {
    'everything in order': ({}, True, ['it was switched off', 'OK   it works', '122142720 sectors, 59640 MB', '29 partitions, 29 of them', 'SHA-256 @', '128 times 1024 KB', '1000 times 4 KB', ' MB per second', ' ms each', 'FINISHED: 14 tests, 0 failed']),
    'switched on already': (dict(problem=0), True, ['OK   it works', '14 tests, 0 failed']),
    'nobody said that it should be switched on': (dict(words='log'), False, ['NOT  it works', 'code 22', '2 tests, 1 failed']),
    'no result.txt': (dict(words='on'), True, []),
    'no such device': (dict(there=False), False, ['NOT  the controller is there', '1 tests, 1 failed']),
    'cannot be switched on': (dict(enable=51), False, ['NOT  it works', 'does not switch it on: 51']),
    'the driver does not start': (dict(status=0xc0000001), False, ['NOT  it works', 'code 10, c0000001']),
    'the disk comes after 40 s': (dict(after=40), True, ['MMC01&1.2, after 40 seconds']),
    'no chip': (dict(chip=False), False, ['NOT  its disk is there', 'found no chip']),
    'no disk': (dict(disk=False), False, ['NOT  its disk is there', 'found no disk']),
    'the disk cannot be opened': (dict(opens=5), False, ['NOT  its disk is there', 'cannot be opened: 5']),
    'a strange size': (dict(broken=512), False, ['NOT  its size makes sense']),
    'not write-protected': (dict(writable=True), False, ['NOT  Windows takes it for write-protected', ', 1 failed']),
    'one left out, one shorter': (dict(change=left_out), True, ['not as in Android: UDA, 118206431 sectors instead of 118206464', '28 partitions, 27 of them']),
    'three wrong ones': (dict(change=wrong), False, ['NOT  the partitions are', ', 1 failed']),
    'no partition table': (dict(style=2), False, ['NOT  Windows understands', ', 1 failed']),
    'an error in the boot partition': (dict(spoil=error(7, 23)), False, ['NOT  the boot partition', 'error 23 at sector @7', ', 1 failed']),
    'an error in the second round': (dict(spoil=error(LNX + 70, 1117)), False, ['NOT  64 MB in a row', 'error 1117 at sector 61083648', ', 1 failed']),
    'an error in a small piece': (dict(spoil=error(LNX + 128 + 3, 121)), False, ['NOT  500 small', 'error 121', ', 1 failed']),
    'not the same the second time': (dict(spoil=change(LNX + 66)), False, ['OK   64 MB in a row', 'NOT  and both times', ', 1 failed']),
    'a small piece changes': (dict(spoil=change(LNX + 128 + 777)), False, ['OK   500 small', 'NOT  and both times', ', 1 failed']),
    'no second table': (dict(last=b'nothing'), False, ['NOT  the last sector has', ', 1 failed']),
    'the last sector cannot be read': (dict(spoil=error(LNX + 128 + 1000, 1)), False, ['NOT  the last sector can be read', ', 1 failed']),
    'waiting': (dict(words='hold'), True, None),
}


def one(job):
    name, exe, parts = job; how, good, words = CASES[name]; w = Windows(exe, parts, **how)
    try: w.run()
    except unicorn.UcError as e: raise AssertionError(f'{name}: {e}: {w.screen}') from None       # it does not come out of a process
    lines = w.screen.splitlines()
    assert w.code == (not good), f'it says {w.code}: {w.screen}'
    if words is None: assert not lines and w.now == 600; return name, 'pass'
    place = 4096 + sum(s for n, s in parts[:[n for n, _ in parts].index('LNX')]); boot = dict(parts)['LNX']
    for x in words:
        x = x.replace('@7', str(place + 7 * 2048)).replace('@', hashlib.sha256(data(place, boot)).hexdigest() if 'SHA' in x else '@'); assert x in w.screen, f'{x!r} is not in\n{w.screen}'
    assert w.file == (w.screen if 'log' in w.words else '') and 'SECRET' not in w.screen and set(w.asked) <= set(READS.values()), w.screen
    n, bad = map(int, re.search(r'FINISHED: (\d+) tests, (\d+) failed', lines[-1]).groups())
    assert (n, bad) == (sum(l.startswith(('OK   ', 'NOT  ')) for l in lines), sum(l.startswith('NOT  ') for l in lines)) and all(l.startswith(('OK   ', 'NOT  ', '     ', 'EMMCTEST', 'FINISHED')) and len(l) < 110 for l in lines), w.screen
    return name, 'pass'


def run(exe, parts, show=False):
    if show: print(Windows(exe, parts).run().screen); print(Windows(exe, parts, **CASES['one left out, one shorter'][0]).run().screen)
    with ProcessPoolExecutor(6) as pool: return dict(pool.map(one, [(n, str(exe), parts) for n in CASES]))

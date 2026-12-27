#!/usr/bin/python3
"""Replay registered ARMNT lifecycle callbacks on guarded bytes, not a kernel or device."""
import argparse
from collections import Counter
from dataclasses import dataclass, replace
import json
from pathlib import Path
import runpy
import struct


# The allocation replay pins and exposes the same budgeted Thumb caller used by
# the other fixtures. Reuse its descriptor packers, not its PE loader or tests.
allocation = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'gpu-i2c5-allocation/replay.py'))
rt, need, connection = (allocation[k] for k in ('rt', 'need', 'connection'))
PAGE, pack = rt.PAGE, rt.P32
HOST, CHILD = 1, 2
ROLES = {HOST: 'Host', CHILD: 'Child'}
NWORDS = {HOST: 4, CHILD: 3}
CONFIG = {r: 'MochaI2c5Configure' + s for r, s in ROLES.items()}
DESCRIBE = {r: 'MochaI2c5Describe' + s for r, s in ROLES.items()}
INIT, GET = 'MochaI2c5InitRecord', 'MochaI2c5GetCycle'
TABLE, GLOBALS = 'WdfFunctions_01021', 'WdfDriverGlobals'
GLOB = 0x71303000
SLOTS = {'context': 202, 'count': 304, 'descriptor': 305, 'create': 312, 'acquire': 313, 'release': 314}
STUBS = {rt.CB + 4*i: name for i, name in enumerate(SLOTS)}
OFFSETS = {'entry': 4, 'exit': 12, 'prepare': 20, 'release': 24}
PNP_SIZE, ATTR_SIZE = 72, 32
PNP, ATTR = 0x04000000, 0x04002000
TICKET = rt.PROP + PAGE - 16
# All handles are opaque and unmapped. A foreign device is live, but was not
# created with either context type. There is no model of post-delete handles.
A, B, C, D, FOREIGN = (0x71110000 + i*0x10000 for i in range(5))
KIND = {A: HOST, B: HOST, C: CHILD, D: CHILD}
# The lock is the last word of one page; mutable metadata starts the next.
# Actual page permissions test lock coverage without Unicorn data-access hooks.
CONTEXT = {d: 0x03000000 + 4*i*PAGE + PAGE - 4 for i, d in enumerate(KIND)}
LOCK = {d: 0x76110000 + i*0x10000 for i, d in enumerate(KIND)}
DESC_PAGES = allocation['PAGES']
POISON = b'\xa5' * PAGE
ALL = (1 << 64) - 1
INVALID, STATE, BAD, OVERFLOW = rt.INVALID, 0xc0000184, rt.BAD, 0xc0000095
NO_SPACE, COLLISION = 0xc000009a, 0xc0000035


def halves(epoch):
    return epoch & 0xffffffff, epoch >> 32


@dataclass(frozen=True)
class Record:
    lock: int = 0
    phase: int = 0
    epoch: int = 0
    data: tuple = ()

    def packed(self, role):
        return pack(self.lock, self.phase, *halves(self.epoch), *(self.data or (0,)*NWORDS[role]))

    def empty(self):
        return replace(self, phase=0, data=())


def load_image(u, path):
    uc = rt.uc
    with rt.pefile.PE(str(path)) as pe:
        h = pe.OPTIONAL_HEADER
        need((pe.FILE_HEADER.Machine, h.Magic, h.AddressOfEntryPoint) == (0x1c4, 0x10b, 0)
             and not any(h.DATA_DIRECTORY[i].Size for i in (1, 4, 9, 13)), 'unexpected ARMNT image')
        api = {*CONFIG.values(), *DESCRIBE.values(), INIT, GET}
        exports = pe.DIRECTORY_ENTRY_EXPORT.symbols
        need(len(exports) == len(api)+2 and all(s.name and not s.forwarder for s in exports), 'unexpected exports')
        sym = {s.name.decode('ascii'): h.ImageBase + s.address for s in exports}
        need(set(sym) == api | {TABLE, GLOBALS} and len(set(sym.values())) == len(sym), 'wrong exports')
        u.mem_map(h.ImageBase, h.SizeOfImage, uc.UC_PROT_READ)
        u.mem_write(h.ImageBase, pe.get_memory_mapped_image())
        code = []
        for section in pe.sections:
            if section.Characteristics & 0x20000000:
                need(not section.Characteristics & 0x80000000, 'writable executable section')
                lo = h.ImageBase + section.VirtualAddress
                code.append((lo, lo + section.Misc_VirtualSize))
                size = (max(section.SizeOfRawData, section.Misc_VirtualSize) + PAGE - 1) & -PAGE
                u.mem_protect(lo, size, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        def is_code(p):
            return p & 1 and any(lo <= p-1 < hi for lo, hi in code)
        def is_data(p, n):
            return p % 4 == 0 and h.ImageBase <= p <= h.ImageBase+h.SizeOfImage-n and all(
                p+n <= lo or hi <= p for lo, hi in code)
        need(all(is_code(sym[k]) for k in api) and all(is_data(sym[k], 4) for k in (TABLE, GLOBALS)),
             'wrong code/data export type')
        return sym, is_code, is_data


class Machine(rt.Thumb):
    def __init__(self, path):
        uc = rt.uc
        self.u = u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB | uc.UC_MODE_LITTLE_ENDIAN)
        self.sym, self.is_code, self.is_data = load_image(u, path)
        ro, rw, rx = uc.UC_PROT_READ, uc.UC_PROT_READ | uc.UC_PROT_WRITE, uc.UC_PROT_READ | uc.UC_PROT_EXEC
        for page in (rt.IFR, rt.PROP, *DESC_PAGES[0], *DESC_PAGES[1]):
            u.mem_map(page, PAGE, ro)
        for page in (rt.STACK, rt.OUT, PNP, ATTR):
            u.mem_map(page, PAGE, rw)
        for page in (rt.CB, rt.STOP):
            u.mem_map(page, PAGE, rx)
        table = rt.IFR + PAGE - 4*448
        for addr, op in STUBS.items():
            u.mem_write(addr, b'\x70\x47')  # bx lr; all other table entries are null
            u.mem_write(table + 4*SLOTS[op], pack(addr | 1))
        u.mem_write(self.sym[TABLE], pack(table))
        u.mem_write(self.sym[GLOBALS], pack(GLOB))
        u.hook_add(uc.UC_HOOK_CODE, self.dispatch, begin=rt.CB, end=rt.CB+PAGE-1)
        u.hook_add(uc.UC_HOOK_INTR, self.interrupt)
        self.records = {d: Record() for d in KIND}  # independent expected states, never read from guest code
        for d, ptr in CONTEXT.items():
            page = ptr & -PAGE
            initial = self.records[d].packed(KIND[d])
            u.mem_map(page, 2*PAGE, uc.UC_PROT_NONE)
            u.mem_write(page, POISON[:-4] + initial + POISON[len(initial)-4:])
        self.types, self.callbacks, self.created = {}, {}, set()
        self.held = self.fn = None
        self.fw, self.faults, self.cases, self.statuses = Counter(), Counter(), Counter(), Counter()
        self.group = 'registration'
        self.list_id = 0

    @staticmethod
    def interrupt(u, number, data):
        raise AssertionError(f'unexpected emulated CPU exception {number}')

    def word(self, addr):
        return struct.unpack('<I', self.u.mem_read(addr, 4))[0]

    def check_records(self):
        for d, state in self.records.items():
            ptr = CONTEXT[d]; page = ptr & -PAGE
            data = state.packed(KIND[d])
            need(self.u.mem_read(page, 2*PAGE) == POISON[:-4] + data + POISON[len(data)-4:],
                 f'incorrect context or guard for {d:#x}; expected {state}')

    def invoke(self, fn, args, status):
        self.fn = fn
        self.u.mem_write(rt.STACK, b'\x5a'*PAGE)
        try:
            actual = self.call(fn, args)
            need(actual == status, f'NTSTATUS {actual:#010x}, expected {status:#010x}')
            need(self.held is None, 'returned with a lock held')
        except Exception as exc:
            raise AssertionError(f'{self.group}/{fn} {args!r}: {exc}; calls={self.trace}') from exc
        self.cases[self.group] += 1
        self.statuses[f'0x{actual:08x}'] += 1

    def configure(self):
        pnp, attrs = PNP + PAGE - PNP_SIZE, ATTR + PAGE - ATTR_SIZE
        # Unrelated callbacks and attributes are intentionally not defaults.
        p = bytearray(pack(PNP_SIZE, *(0x10101001+4*i for i in range(17))))
        for off in OFFSETS.values(): struct.pack_into('<I', p, off, 0)
        a = pack(ATTR_SIZE, 0x12121001, 0x13131001, 2, 2, 0x71404000, 0, 0)
        self.dev = 0
        for role, fn in CONFIG.items():
            def seed(pbytes, abytes):
                self.u.mem_write(PNP, POISON[:-PNP_SIZE]+pbytes)
                self.u.mem_write(ATTR, POISON[:-ATTR_SIZE]+abytes)
            def unchanged(pbytes, abytes):
                need(not self.trace and self.u.mem_read(PNP, PAGE) == POISON[:-PNP_SIZE]+pbytes and
                     self.u.mem_read(ATTR, PAGE) == POISON[:-ATTR_SIZE]+abytes, 'config altered unrelated fields')
            for argp, arga, pbad, abad in (
                (0, attrs, p, a), (pnp, 0, p, a),
                *((pnp, attrs, rt.mutate(p, off, 'I', 0x21), a) for off in (0, *OFFSETS.values())),
                *((pnp, attrs, p, rt.mutate(a, off, 'I', 0x21)) for off in (0, 24, 28))):
                seed(pbad, abad)
                self.invoke(fn, (argp, arga), INVALID)
                unchanged(pbad, abad)
            seed(p, a)
            self.invoke(fn, (pnp, attrs), 0)
            ti = self.word(attrs+28)
            need(self.is_data(ti, 20) and (self.word(ti), self.word(ti+8), self.word(ti+12)) ==
                 (20, 4*(4+NWORDS[role]), ti) and ti not in self.types.values(), 'wrong role context type')
            self.types[role] = ti
            patched = bytearray(p)
            for op, off in OFFSETS.items():
                addr = self.word(pnp+off)
                need(self.is_code(addr), 'callback is not linked Thumb code')
                name = ROLES[role]+'.'+op
                self.callbacks[role, op] = name
                self.sym[name] = addr  # no callback addresses from static symbols
                struct.pack_into('<I', patched, off, addr)
            expected = rt.mutate(a, 28, 'I', ti)
            unchanged(patched, expected)
            self.invoke(fn, (pnp, attrs), INVALID)
            unchanged(patched, expected)
        for page in (PNP, ATTR): self.u.mem_protect(page, PAGE, rt.uc.UC_PROT_READ)
        self.check_records()

    def dispatch(self, u, addr, size, data):
        need(addr in STUBS and size == 2 and self.fn not in CONFIG.values(), 'unsupported framework call')
        op = STUBS[addr]
        g, obj, arg = (u.reg_read(reg) for reg in rt.ARG[:3])
        sp = u.reg_read(rt.ar.UC_ARM_REG_SP)
        need(g == GLOB and rt.STACK <= sp <= rt.SP and sp % 8 == 0, 'bad framework ABI')
        d = self.dev
        self.trace.append(op)
        self.fw[op] += 1
        if op == 'context':
            need(d and obj == d and d in (*KIND, FOREIGN) and arg == self.types[self.role], 'wrong typed lookup')
            result = CONTEXT[d] if KIND.get(d) == self.role else 0
        elif op == 'create':
            need(self.fn == INIT and d in KIND and KIND[d] == self.role and d not in self.created and
                 rt.STACK <= obj <= rt.SP-32 and (rt.STACK <= arg <= rt.SP-4 or arg == CONTEXT[d]),
                 'invalid or duplicate lock creation')
            need(u.mem_read(obj, 32) == pack(32, 0, 0, 1, 1, d, 0, 0), 'lock not initialized and parented to device')
            result = self.create_error
            if result:
                self.faults['create'] += 1
            else:
                u.mem_write(arg, pack(LOCK[d]))
                self.created.add(d)
        elif op in ('acquire', 'release'):
            need(d in self.created and obj == LOCK[d], 'wrong device lock')
            if op == 'acquire':
                need(self.held is None and arg == 0, 'nested or timed acquire')
                self.acquires += 1
                if self.acquires == self.fail_at:
                    self.faults['acquire'] += 1
                    result = NO_SPACE  # explicit fault injection, not normal KMDF indefinite-wait behavior
                else:
                    self.held = obj
                    u.mem_protect(CONTEXT[d]+4, PAGE, rt.uc.UC_PROT_READ | rt.uc.UC_PROT_WRITE)
                    result = 0
            else:
                need(self.held == obj, 'unowned or failed acquire released')
                u.mem_protect(CONTEXT[d]+4, PAGE, rt.uc.UC_PROT_NONE)
                self.held = None
                result = 0xd15ea5ed  # void
        else:
            need(self.enumerate and self.held is None and obj in self.lists and self.fn == self.callbacks[KIND[d], 'prepare'],
                 'resource walk outside prepare, using a stale list, or with a data lock held')
            expected = self.records[d].empty().packed(KIND[d])
            need(u.mem_read(CONTEXT[d], len(expected)) == expected, 'assignment still visible during enumeration')
            side, ptrs = self.lists[obj]
            if op == 'count':
                result, index = len(ptrs), None
            else:
                need(all(('count', s, None) in self.cm for s in (0, 1)) and arg < len(ptrs), 'bad descriptor index')
                result, index = ptrs[arg], arg
            self.cm.add((op, side, index))
        for reg in (*rt.ARG[1:], rt.ar.UC_ARM_REG_R12): u.reg_write(reg, 0xd15ea5ed)
        u.reg_write(rt.ARG[0], result)

    def case(self, fn, d, role, args, status, *, after=None, output=None, walk=False, full=False,
             fail_at=0, create_error=0):
        self.dev, self.role = d, role
        self.enumerate, self.cm = walk, set()
        self.fail_at, self.acquires, self.create_error = fail_at, 0, create_error
        self.u.mem_write(rt.OUT, POISON)
        self.u.mem_protect(rt.OUT, PAGE, rt.uc.UC_PROT_READ | (rt.uc.UC_PROT_WRITE if output is not None else 0))
        owns = d in KIND and KIND[d] == role
        if owns:
            page = CONTEXT[d] & -PAGE
            rw = rt.uc.UC_PROT_READ | rt.uc.UC_PROT_WRITE
            self.u.mem_protect(page, PAGE, rw if fn == INIT else rt.uc.UC_PROT_READ)
            if fn == INIT: self.u.mem_protect(page+PAGE, PAGE, rw)
        self.invoke(fn, (d, *args), status)
        if owns: self.u.mem_protect(page, 2*PAGE, rt.uc.UC_PROT_NONE)
        if after is not None: self.records[d] = after
        self.check_records()
        need(self.u.mem_read(rt.OUT, PAGE) == (POISON if output is None else POISON[:-len(output)] + output),
             f'{self.group}/{fn}: wrong result, stale output or changed guard')
        need(bool(self.cm) == walk and (not full or all(('descriptor', s, i) in self.cm
             for s in (0, 1) for i in (0, 1))), 'missing expected resource walk')
        need(not fail_at or self.acquires >= fail_at, 'lock fault not reached')
        need(not create_error or 'create' in self.trace, 'create fault not reached')
        self.fn = None  # host may now inspect or seed a quiescent fixture
        if output is not None:
            return struct.unpack('<'+'I'*(len(output)//4), self.u.mem_read(rt.OUT+PAGE-len(output), len(output)))

    def init(self, d, r, error=0):
        rec = self.records.get(d)
        if not d or r not in ROLES: status = INVALID
        elif KIND.get(d) != r or rec.lock: status = STATE
        else: status = error
        self.case(INIT, d, r, (r,), status, after=None if status else replace(rec, lock=LOCK[d]), create_error=error)

    def get(self, d, r, *, out=True, fail=False):
        rec = self.records.get(d)
        if not d or not out or r not in ROLES: status = INVALID
        elif KIND.get(d) != r or not rec.lock: status = STATE
        elif fail: status = NO_SPACE
        else: status = 0 if rec.phase == 2 else STATE
        output = (bytes(16) if status else pack(d, r, *halves(rec.epoch))) if out else None
        return self.case(GET, d, r, (r, rt.OUT+PAGE-16 if out else 0), status, output=output, fail_at=int(fail))

    def describe(self, d, r, ticket, *, out=True, fail=False):
        rec = self.records.get(d)
        if not d or ticket is None or not out: status = INVALID
        elif KIND.get(d) != r or not rec.lock: status = STATE
        elif fail: status = NO_SPACE
        else: status = 0 if rec.phase == 2 and ticket == (d, r, *halves(rec.epoch)) else STATE
        if ticket is not None: self.u.mem_write(TICKET, pack(*ticket))
        n = 4*NWORDS[r]
        output = (bytes(n) if status else pack(*rec.data)) if out else None
        return self.case(DESCRIBE[r], d, r, (TICKET if ticket is not None else 0, rt.OUT+PAGE-n if out else 0),
                         status, output=output, fail_at=int(fail))

    def prepare(self, d, r, value, irq_index, *, defect='', fail_at=0):
        rec = self.records.get(d)
        data = rt.memory(0x7000d000, 0x100) if r == HOST else connection(value)
        tr = rt.memory(value, 0x100 if defect != 'mismatch' else 4) if r == HOST else connection(value ^ (defect == 'mismatch'))
        rows = [[data, rt.irq(85 if r == HOST else 118, 0, 0)], [tr, rt.irq(0x80001234, 7, 0x80000000)]]
        if irq_index == 0: rows = [row[::-1] for row in rows]
        if defect == 'short': rows[0].pop()
        if defect == 'missing': rows[1][1] = None
        self.list_id += 1
        raw = 0x73100000 + self.list_id*32
        handles = [raw, raw+16]
        self.lists = {}
        for side, row in enumerate(rows):
            ptrs = []
            for page, desc in zip(DESC_PAGES[side], row):
                ptr = page+PAGE-16
                if desc is not None: self.u.mem_write(ptr, desc)
                ptrs.append(0 if desc is None else ptr)
            self.lists[handles[side]] = (side, ptrs)
        if defect == 'null_list': handles[1] = 0
        if defect == 'same_list': handles[1] = handles[0]
        walk = False
        after = rec
        if KIND.get(d) != r or not rec.lock: status = STATE
        elif fail_at == 1: status = NO_SPACE
        elif rec.phase != 0:
            status, after = STATE, rec.empty()
        elif defect in ('same_list', 'null_list'): status, after = INVALID, rec.empty()
        else:
            walk = True
            status = BAD if defect else NO_SPACE if fail_at else 0
            words = (*halves(value), 0x100, irq_index) if r == HOST else (*halves(value), irq_index)
            after = rec.empty() if status else replace(rec, phase=1, data=words)
        self.case(self.callbacks[r, 'prepare'], d, r, handles, status, after=after,
                  walk=walk, full=walk and not defect, fail_at=fail_at)

    def power(self, d, r, op, *, fail=False):
        rec = self.records.get(d)
        after = rec
        if KIND.get(d) != r or not rec.lock: status = STATE
        elif fail: status = NO_SPACE
        elif op == 'release': status, after = 0, rec.empty()
        elif op == 'exit': status, after = 0, replace(rec, phase=1) if rec.phase == 2 else rec
        elif rec.phase != 1: status, after = STATE, rec.empty()
        elif rec.epoch == ALL: status, after = OVERFLOW, rec.empty()
        else: status, after = 0, replace(rec, phase=2, epoch=rec.epoch+1)
        # A release list is an opaque borrowed handle; power state 4 is WdfPowerDeviceD3.
        self.case(self.callbacks[r, op], d, r, (0x73f00000 if op == 'release' else 4,), status,
                  after=after, fail_at=int(fail))

    def seed_epoch(self, d, epoch):
        rec = self.records[d]
        need(self.fn is None and self.held is None and rec.lock and rec.phase == 0,
             'boundary seed requires a released quiescent fixture')
        self.u.mem_write(CONTEXT[d]+8, pack(*halves(epoch)))
        self.records[d] = replace(rec, epoch=epoch)
        self.check_records()


VALUES = {A: 0x12801a000, B: 0x2633450c0, C: 0xfedcba9876543210, D: 0xfedcba9812343210}
REBALANCED = {A: 0x71000003ffffff00, C: 0xcdef045600000001}


def exercise(m):
    m.configure()
    main = ((A, HOST), (C, CHILD))
    peers = ((B, HOST), (D, CHILD))
    devices = (*main, *peers)
    m.group = 'uninitialized_or_foreign'
    for d, r in main:
        for target in (d, FOREIGN, 0):
            m.get(target, r)
            m.describe(target, r, (target, r, 1, 0))
            m.prepare(target, r, VALUES[d], 1)
            for op in ('entry', 'exit', 'release'): m.power(target, r, op)
        m.init(0, r); m.init(FOREIGN, r); m.init(d, 3-r)
    m.group = 'serialized_device_add'
    for d, r in devices:
        m.init(d, 0); m.init(d, 0xffffffff)
        m.init(d, r, COLLISION if d in (A, C) else NO_SPACE)
        m.get(d, r)  # failed creation did not publish a lock
        m.init(d, r); m.init(d, r)
        m.power(d, r, 'entry'); m.power(d, r, 'exit'); m.power(d, r, 'release')

    m.group = 'interleaved_starts'
    for d, r in devices:
        m.prepare(d, r, VALUES[d], int(d in (A, D)))
        m.get(d, r); m.describe(d, r, (d, r, 1, 0))
    first = {}
    examples = {}
    for d, r in devices:
        m.power(d, r, 'entry')
        first[d] = m.get(d, r)
        assignment = m.describe(d, r, first[d])
        if d in (A, C): examples[ROLES[r]] = {'first': list(assignment)}
    need(all(t[2:] == (1, 0) for t in first.values()), 'distinct devices must reach the same epoch')

    m.group = 'ticket_and_argument_checks'
    for (d, r), (peer, _) in zip(main, peers):
        t = first[d]
        m.get(d, 3-r); m.get(d, 0); m.get(d, 0xffffffff); m.get(d, r, out=False)
        m.describe(d, r, None); m.describe(d, r, t, out=False)
        m.describe(d, r, first[peer]); m.describe(peer, r, t)  # same type and epoch, different live instance
        m.describe(d, 3-r, t)
        for index, bits in enumerate((1, 3, 1, 0x80000000)):
            changed = list(t); changed[index] ^= bits
            m.describe(d, r, tuple(changed))
        # Wrong-role registered callbacks must not modify this otherwise active device.
        m.prepare(d, 3-r, VALUES[d], 1)
        for op in ('entry', 'exit', 'release'): m.power(d, 3-r, op)
        m.describe(d, r, t)

    m.group = 'exit_reentry_and_release'
    second = {}
    for d, r in main:
        m.power(d, r, 'exit'); m.get(d, r); m.describe(d, r, first[d]); m.power(d, r, 'exit')
    for d, r in main:
        m.power(d, r, 'entry')  # no intervening prepare
        second[d] = m.get(d, r)
        m.describe(d, r, first[d]); m.describe(d, r, second[d])
        m.power(d, r, 'release'); m.get(d, r); m.describe(d, r, second[d])
        m.power(d, r, 'release'); m.power(d, r, 'exit'); m.power(d, r, 'entry')

    m.group = 'rebalance_and_fail_closed'
    for d, r in main:
        v, i = REBALANCED[d], int(d == C)
        for defect in ('null_list', 'same_list', 'short', 'missing', 'mismatch'):
            m.prepare(d, r, v, i, defect=defect)
            m.get(d, r); m.power(d, r, 'entry'); m.describe(d, r, second[d])
        m.prepare(d, r, v, i); m.prepare(d, r, VALUES[d], 1-i)  # duplicate prepared
        m.get(d, r); m.power(d, r, 'entry')
        m.prepare(d, r, v, i); m.power(d, r, 'entry'); t = m.get(d, r)
        m.describe(d, r, second[d]); examples[ROLES[r]]['rebalanced'] = list(m.describe(d, r, t))
        m.prepare(d, r, VALUES[d], 1-i)  # duplicate while in D0
        m.get(d, r); m.describe(d, r, t); m.power(d, r, 'entry')
        m.prepare(d, r, v, i); m.power(d, r, 'entry'); t = m.get(d, r)
        m.power(d, r, 'entry')  # duplicate entry must discard assignment too
        m.get(d, r); m.describe(d, r, t); m.power(d, r, 'release')

    m.group = 'injected_lock_failures'
    for d, r in main:
        for at in (1, 2):  # before selection, and before its commit
            m.prepare(d, r, VALUES[d], 1, fail_at=at); m.get(d, r); m.power(d, r, 'entry')
        m.prepare(d, r, VALUES[d], 1); m.power(d, r, 'entry', fail=True); m.power(d, r, 'entry')
        t = m.get(d, r); m.get(d, r, fail=True); m.describe(d, r, t, fail=True)
        for op in ('exit', 'release'):
            m.power(d, r, op, fail=True); m.describe(d, r, t)
        m.power(d, r, 'release')

    m.group = 'epoch_carry_and_exhaustion'
    boundaries = {}
    for d, r in main:
        m.seed_epoch(d, 0x1ffffffff)
        m.prepare(d, r, VALUES[d], 1); m.power(d, r, 'entry'); carry = m.get(d, r)
        m.describe(d, r, carry); m.power(d, r, 'exit'); m.power(d, r, 'entry'); later = m.get(d, r)
        need(later[2] == first[d][2] and later[3] != first[d][3], 'expected same low word in a later epoch')
        m.describe(d, r, first[d]); m.describe(d, r, later); m.power(d, r, 'release')
        m.seed_epoch(d, ALL-1)
        m.prepare(d, r, VALUES[d], 1); m.power(d, r, 'entry'); last = m.get(d, r)
        m.describe(d, r, last); m.power(d, r, 'exit'); m.power(d, r, 'entry')
        m.get(d, r); m.describe(d, r, last); m.power(d, r, 'release')
        m.prepare(d, r, VALUES[d], 1); m.power(d, r, 'entry'); m.describe(d, r, last); m.get(d, r)
        boundaries[ROLES[r]] = {'carry': list(carry[2:]), 'last': list(last[2:])}
    m.group = 'peers_retained'
    for d, r in peers:
        need(m.get(d, r) == first[d], 'unrelated device lost its ticket')
        m.describe(d, r, first[d]); m.power(d, r, 'release'); m.describe(d, r, first[d])
    need(m.held is None and m.created == set(KIND) and m.fw['acquire'] == m.fw['release'] + m.faults['acquire'],
         'unbalanced or missing wait locks')
    return examples, boundaries


def measure(path: Path) -> dict:
    """Execute a supplied ARMNT image. Results contain no machine-specific paths or clocks."""
    m = Machine(path)
    assignments, boundaries = exercise(m)
    return {'unicorn': rt.uc.__version__, 'thumb_harness_sha256': allocation['THUMB_SHA256'],
            'registered_callbacks': len(m.callbacks), 'guarded_contexts': len(KIND), 'calls': sum(m.cases.values()),
            'by_case': dict(m.cases), 'by_ntstatus': dict(sorted(m.statuses.items())),
            'wdf_slots': SLOTS.copy(), 'wdf_dispatches': dict(m.fw), 'injected_failures': dict(m.faults),
            'assignment_examples': assignments, 'epoch_words_low_high': boundaries,
            'scope': 'Synthetic typed devices, serialized callbacks and no-I/O snapshots only; no OS binding, arbitration, '
                     'scheduling, object lifetime pin, hardware or driver installation.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dll', type=Path)
    print(json.dumps(measure(parser.parse_args().dll), indent=2, sort_keys=True))

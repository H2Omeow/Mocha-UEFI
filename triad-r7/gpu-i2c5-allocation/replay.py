#!/usr/bin/python3
"""Execute two ARMNT allocation collectors against synthetic raw/translated resource lists."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import struct
from types import SimpleNamespace


# Use the existing instruction budget, register sentinels, stack/return checks
# and little-endian packers. Do not instantiate its PE loader or OS model.
HELPER = Path(__file__).resolve().parent.parent / 'gpu-start-resources/replay.py'
THUMB_SHA256 = '27124cd33846f7737aaac397049a6b1f0f1d053678b00e158a3af8bb9a6dfd08'
if sha256(HELPER.read_bytes()).hexdigest() != THUMB_SHA256:
    raise ValueError('changed Thumb calling harness')
rt = SimpleNamespace(**runpy.run_path(str(HELPER)))
need = rt.need
HOST, CHILD = 'MochaI2c5CollectHost', 'MochaI2c5CollectChild'
TABLE, GLOBALS = 'WdfFunctions_01021', 'WdfDriverGlobals'
SLOTS = {'GetCount': 304, 'GetDescriptor': 305}
STUBS = {rt.CB + 4*i: name for i, name in enumerate(SLOTS)}
RAW, TRANSLATED, GLOBAL = 0x71101000, 0x71202000, 0x71303000  # opaque and unmapped
PAGES = ((rt.DATA, rt.DATA + 4*rt.PAGE), (rt.DATA + 12*rt.PAGE, rt.DATA + 8*rt.PAGE))
HOST_BASE, WINDOW = 0x7000d000, 0x100
MOVED, ID = 0x123456789abcdf0, 0xfedcba9876543210
MAX_SIGNED = (1 << 63) - 1


def signed(word):
    return struct.unpack('<i', rt.P32(word))[0]


INVALID, BAD = signed(0xc000000d), signed(0xc0000182)


def halves(value):
    return value & 0xffffffff, value >> 32


def connection(identity, share=0, flags=0):
    return struct.pack('<BBHBBHII', 0x84, share, flags, 2, 1, 0, *halves(identity))


class Machine(rt.Thumb):
    def __init__(self, path):
        uc = rt.uc
        self.u = u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB | uc.UC_MODE_LITTLE_ENDIAN)
        with rt.pefile.PE(str(path)) as pe:
            h = pe.OPTIONAL_HEADER
            need((pe.FILE_HEADER.Machine, h.Magic, h.AddressOfEntryPoint) == (0x1c4, 0x10b, 0)
                 and not any(h.DATA_DIRECTORY[i].Size for i in (1, 4, 9, 13)), 'unexpected ARMNT image')
            exports = pe.DIRECTORY_ENTRY_EXPORT.symbols
            need(len(exports) == 4 and all(s.name and not s.forwarder for s in exports), 'unexpected PE exports')
            self.sym = {s.name.decode('ascii'): h.ImageBase + s.address for s in exports}
            need(set(self.sym) == {HOST, CHILD, TABLE, GLOBALS} and len(set(self.sym.values())) == 4,
                 'wrong allocation exports')
            u.mem_map(h.ImageBase, h.SizeOfImage, uc.UC_PROT_READ)
            u.mem_write(h.ImageBase, pe.get_memory_mapped_image())
            code = []
            for s in pe.sections:
                if s.Characteristics & 0x20000000:
                    need(not s.Characteristics & 0x80000000, 'writable executable section')
                    start = h.ImageBase + s.VirtualAddress
                    code.append((start, start + s.Misc_VirtualSize))
                    n = (max(s.SizeOfRawData, s.Misc_VirtualSize) + rt.PAGE-1) & -rt.PAGE
                    u.mem_protect(start, n, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
            for name in (HOST, CHILD):
                addr = self.sym[name]
                need(addr & 1 and any(lo <= addr-1 < hi for lo, hi in code), name+' not Thumb code')
            for name in (TABLE, GLOBALS):
                addr = self.sym[name]
                need(addr % 4 == 0 and h.ImageBase <= addr <= h.ImageBase+h.SizeOfImage-4
                     and all(addr+4 <= lo or hi <= addr for lo, hi in code), name+' not a data word')
        for pages in PAGES:
            for page in pages:
                u.mem_map(page, rt.PAGE, uc.UC_PROT_READ)
        u.mem_map(rt.IFR, rt.PAGE, uc.UC_PROT_READ)
        for page in (rt.OUT, rt.STACK):
            u.mem_map(page, rt.PAGE, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        for page in (rt.CB, rt.STOP):
            u.mem_map(page, rt.PAGE, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        table = rt.IFR + rt.PAGE - 4*448
        for addr, name in STUBS.items():
            u.mem_write(addr, b'\x70\x47')  # bx lr
            u.mem_write(table + 4*SLOTS[name], rt.P32(addr | 1))
        u.mem_write(self.sym[TABLE], rt.P32(table))
        u.mem_write(self.sym[GLOBALS], rt.P32(GLOBAL))
        u.hook_add(uc.UC_HOOK_CODE, self.dispatch, begin=rt.CB, end=rt.CB+rt.PAGE-1)
        u.hook_add(uc.UC_HOOK_INTR, self.unexpected_interrupt)
        self.calls = Counter()

    @staticmethod
    def unexpected_interrupt(u, number, data):
        raise AssertionError(f'unexpected emulated CPU exception {number}')

    def dispatch(self, u, addr, size, data):
        need(addr in STUBS and size == 2 and self.args_valid, 'unexpected framework call')
        op = STUBS[addr]
        glob, handle, index = (u.reg_read(r) for r in rt.ARG[:3])
        sp = u.reg_read(rt.ar.UC_ARM_REG_SP)
        need(glob == GLOBAL and handle in (RAW, TRANSLATED) and rt.STACK <= sp <= rt.SP and sp % 8 == 0,
             'wrong WDF call ABI')
        need(u.mem_read(self.dest, self.nbytes) == bytes(self.nbytes), 'stale/partial output during enumeration')
        side = (RAW, TRANSLATED).index(handle)
        if op == 'GetCount':
            self.trace.append((op, side, None))
            result = self.counts[side]
        else:
            need(self.counts == (2, 2) and all(('GetCount', s, None) in self.trace for s in (0, 1)),
                 'descriptor lookup before checking both list sizes')
            need(index < 2, 'out-of-list descriptor index')
            self.trace.append((op, side, index))
            result = self.pointers[side][index]
        self.calls[op] += 1
        for reg in (*rt.ARG[1:], rt.ar.UC_ARM_REG_R12):
            u.reg_write(reg, 0xd15ea5ed)
        u.reg_write(rt.ARG[0], result)

    def invoke(self, fn, rows, words, *, counts=None, handles=(RAW, TRANSLATED), out=True, seed='poison'):
        self.counts = tuple(map(len, rows)) if counts is None else counts
        self.pointers = [[], []]
        for side, descs in enumerate(rows):
            # Each descriptor ends at its own unmapped guard. Pointer arithmetic
            # cannot reach the next entry; only the requested WDF index can.
            for index, desc in enumerate(descs[:2]):
                addr = PAGES[side][index] + rt.PAGE - 16
                if desc is not None:
                    need(len(desc) == 16, 'bad synthetic descriptor size')
                    self.u.mem_write(addr, desc)
                self.pointers[side].append(addr if desc is not None else 0)
        self.nbytes = 16 if fn == HOST else 12
        slot = rt.OUT + rt.PAGE - self.nbytes
        self.dest = slot if out else 0
        self.args_valid = out and all(handles) and handles[0] != handles[1]
        want_status = 0 if words is not None else BAD if self.args_valid else INVALID
        u = self.u
        u.mem_protect(rt.OUT, rt.PAGE, rt.uc.UC_PROT_READ | (rt.uc.UC_PROT_WRITE if out else 0))
        if seed == 'stale':
            need(any(u.mem_read(slot, self.nbytes)), 'missing preceding live assignment')
        else:
            u.mem_write(rt.OUT, b'\xa5'*rt.PAGE)
            if seed == 'zero':
                u.mem_write(slot, bytes(self.nbytes))
        u.mem_write(rt.STACK, b'\x5a'*rt.PAGE)
        expected = bytearray(u.mem_read(rt.OUT, rt.PAGE))
        if out:
            expected[-self.nbytes:] = bytes(self.nbytes) if words is None else rt.P32(*words)
        status = signed(self.call(fn, (*handles, self.dest)))
        need(status == want_status, f'signed NTSTATUS {status}, expected {want_status}; calls={self.trace}')
        need(u.mem_read(rt.OUT, rt.PAGE) == expected, 'incorrect result, uncleared output or changed guard')
        if not self.args_valid:
            need(not self.trace, 'called KMDF with invalid arguments')
        elif words is not None:
            need(all(('GetDescriptor', s, i) in self.trace for s in (0, 1) for i in (0, 1)),
                 'accepted without fetching every raw and translated descriptor')
        elif self.counts != (2, 2):
            need(any(c != 2 and ('GetCount', s, None) in self.trace for s, c in enumerate(self.counts)),
                 'rejected without checking a mismatched count')
        actual = struct.unpack('<'+'I'*(self.nbytes//4), u.mem_read(slot, self.nbytes)) if out else None
        return status, actual


def replace_row(rows, side, index, value):
    copy = [list(r) for r in rows]
    copy[side][index] = value
    return copy


class Cases:
    def __init__(self, machine, fn):
        self.machine, self.fn = machine, fn
        self.host = fn == HOST
        self.gsi = 85 if self.host else 118
        raw = rt.memory(HOST_BASE, WINDOW) if self.host else connection(ID)
        translated = rt.memory(MOVED, WINDOW) if self.host else connection(ID)
        self.rows = ((raw, rt.irq(self.gsi, 0, 0)), (translated, rt.irq(0x80001234, 7, 0x80000000)))
        self.groups, self.statuses, self.examples = Counter(), Counter(), {}

    def words(self, index=1, value=None):
        if self.host:
            return (*halves(MOVED if value is None else value), WINDOW, index)
        return (*halves(ID if value is None else value), index)

    def case(self, group, rows, words=None, *, sample=None, **opts):
        self.groups[group] += 1
        try:
            status, actual = self.machine.invoke(self.fn, rows, words, **opts)
        except Exception as exc:
            raise AssertionError(f'{self.fn}: {group} #{self.groups[group]}: {exc}') from exc
        self.statuses[status] += 1
        if sample:
            self.examples[sample] = list(actual)

    def mutate(self, group, side, index, offset, fmt, values):
        for value in values:
            changed = rt.mutate(self.rows[side][index], offset, fmt, value)
            self.case(group, replace_row(self.rows, side, index, changed))

    def common(self):
        rows = self.rows
        for r in (0, 1):
            for t in (0, 1):
                ordered = (rows[0][::-1] if r else rows[0], rows[1][::-1] if t else rows[1])
                self.case('list_order', ordered, self.words(1-r) if r == t else None,
                          sample=('irq_first' if r else 'data_first') if r == t else None, seed='zero')
        self.case('stale_output', rows, self.words())
        self.case('stale_output', replace_row(rows, 1, 1, None), seed='stale')
        for mask in range(1, 8):
            self.case('invalid_arguments', rows, handles=(0 if mask & 1 else RAW, 0 if mask & 2 else TRANSLATED),
                      out=not (mask & 4))
        self.case('invalid_arguments', rows, handles=(RAW, RAW))
        self.case('invalid_arguments', rows, handles=(TRANSLATED, TRANSLATED))
        for side in (0, 1):
            for n in (0, 1, 3, 0x10002, 0xffffffff):
                lists = list(rows)
                # Huge counts need no huge allocation: no index may be fetched.
                lists[side] = (rows[side] + rows[side][:1])[:n]
                counts = [2, 2]; counts[side] = n
                self.case('counts', lists, counts=tuple(counts))
            for i in (0, 1):
                self.case('missing_descriptor', replace_row(rows, side, i, None))
                self.case('duplicate_resource', replace_row(rows, side, i, rows[side][1-i]))
                self.mutate('wrong_resource_type', side, i, 0, 'B',
                            (v for v in (0, 1, 2, 3, 4, 0x81, 0x84, 0xff) if v != rows[side][i][0]))
            self.mutate('line_share', side, 1, 1, 'B', (0, 2, 3, 0xff))
            self.mutate('line_flags', side, 1, 2, 'H', (1 << b for b in range(16)))
        for i in (0, 1):
            self.case('duplicate_resource', tuple((s[i], s[i]) for s in rows))
        self.case('counts', (rows[0][:1], rows[1][:1]))
        self.case('counts', tuple(s+s[:1] for s in rows))
        self.mutate('raw_gsi', 0, 1, 8, 'I', (0, self.gsi-1, 118 if self.host else 85,
                                               self.gsi | 0x10000, self.gsi | 0x80000000))
        for offset in (4, 8, 12):
            self.mutate('translated_irq', 1, 1, offset, 'I', (0,))
        # Neither the raw level/affinity nor equality of vector domains is required.
        rows = replace_row(rows, 0, 1, rt.irq(self.gsi, 13, 0x20))
        for vector in (1, self.gsi, 0xffffffff):
            self.case('translated_irq', replace_row(rows, 1, 1, rt.irq(vector, 3, 4)), self.words())

    def host_cases(self):
        for side in (0, 1):
            self.mutate('memory_share', side, 0, 1, 'B', (0, 2, 3, 0xff))
            self.mutate('memory_flags', side, 0, 2, 'H', (1 << b for b in range(16)))
            self.mutate('window_length', side, 0, 12, 'I', (0, 1, 4, 0xff, 0x101, 0x1000100, 0xffffffff))
        self.mutate('raw_base', 0, 0, 4, 'Q', (0, HOST_BASE+4, HOST_BASE | (1 << 32), MOVED, (1 << 64)-1))
        last = MAX_SIGNED - (WINDOW-1)
        for start in (4, HOST_BASE, 0xffffff00, 0xffffff04, 0x100000000, last-4, last):
            self.case('translated_span', replace_row(self.rows, 1, 0, rt.memory(start, WINDOW)),
                      self.words(value=start))
        self.mutate('translated_span', 1, 0, 4, 'Q', (0, MOVED+1, MOVED+2, MOVED+3, last+4,
                    MAX_SIGNED-3, MAX_SIGNED+1, 0xffffffffffffff00, 0xfffffffffffffffc))

    def child_cases(self):
        for side in (0, 1):
            self.mutate('connection_class', side, 0, 4, 'B', (v for v in range(256) if v != 2))
            self.mutate('connection_type', side, 0, 5, 'B', (v for v in range(256) if v != 1))
            self.case('connection_id', replace_row(self.rows, side, 0, connection(0)))
        self.case('connection_id', ((connection(0), self.rows[0][1]), (connection(0), self.rows[1][1])))
        for bit in range(64):
            self.case('id_mismatch', replace_row(self.rows, 0, 0, connection(ID ^ (1 << bit))))
        # No sign, bit-width, slave-address, or header-equality restriction on the opaque ID.
        for identity in [1 << b for b in range(64)] + [0xffffffff, 0xffffffff00000000, 0xffffffffffffffff]:
            self.case('full_width_id', tuple((connection(identity), s[1]) for s in self.rows),
                      self.words(value=identity))
        self.case('connection_header', ((connection(ID, 1, 0x8000), self.rows[0][1]),
                                        (connection(ID, 3, 1), self.rows[1][1])), self.words())

    def run(self):
        self.common()
        if self.host:
            self.host_cases()
        else:
            self.child_cases()
        return {'calls': sum(self.groups.values()), 'by_group': dict(self.groups),
                'by_signed_ntstatus': {str(s): n for s, n in sorted(self.statuses.items())},
                'accepted_output_examples': self.examples}


def measure(path_to_linked_dll) -> dict:
    """Execute a supplied linked ARM allocation image; do not build, install or load it as a driver."""
    machine = Machine(path_to_linked_dll)
    host, child = (Cases(machine, fn).run() for fn in (HOST, CHILD))
    return {'unicorn': rt.uc.__version__, 'thumb_harness_sha256': THUMB_SHA256,
            'calls': host['calls'] + child['calls'], 'host': host, 'child': child,
            'wdf_slots': SLOTS.copy(), 'wdf_dispatches': dict(machine.calls),
            'scope': 'Synthetic raw/translated lists only; no PnP provenance, real grant, MMIO, port or IRQ I/O.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('linked_dll', type=Path)
    print(json.dumps(measure(parser.parse_args().linked_dll), indent=2, sort_keys=True))

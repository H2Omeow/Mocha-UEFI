#!/usr/bin/env python3
"""Execute only the hash-pinned ARMNT MochaPnP PE. All twelve imports are models."""
import argparse
import hashlib
import json
import struct
import sys
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pefile
import unicorn as uc
from unicorn import arm_const as reg

SHA = '2bb8f82093ffc729204652c2cffd446a7065f2e5e887072e7bbd60402f6734e8'
SIZE = 5632
API = {'cfgmgr32.dll': {'CM_Get_Device_ID_List_SizeW': 3, 'CM_Get_Device_ID_ListW': 4,
       'CM_Locate_DevNodeW': 3, 'CM_Get_First_Log_Conf': 3, 'CM_Get_Next_Res_Des': 5,
       'CM_Get_Res_Des_Data_Size': 3, 'CM_Get_Res_Des_Data': 4,
       'CM_Free_Res_Des_Handle': 1, 'CM_Free_Log_Conf_Handle': 1},
       'kernel32.dll': {'GetStdHandle': 1, 'WriteFile': 5, 'ExitProcess': 1}}
ARITY = {n: k for dll in API.values() for n, k in dll.items()}
R = [reg.UC_ARM_REG_R0, reg.UC_ARM_REG_R1, reg.UC_ARM_REG_R2, reg.UC_ARM_REG_R3]
STACK, STACK_SIZE, STUB, STDOUT = 0x11000000, 0x10000, 0x22000000, 0x71820304
PRESENT, ALLOC, NO_CONF, NO_DES, SMALL, DENIED = 0x100, 2, 14, 15, 26, 51


def check(ok, why):
    if not ok:
        raise ValueError(why)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def read_pe(path, member):
    with path.open('rb') as f:
        if member is None:
            raw = f.read(SIZE + 1)
            source = {'kind': 'raw', 'name': path.name}
        else:
            digest = hashlib.sha256()
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                digest.update(chunk)
            f.seek(0)
            with zipfile.ZipFile(f) as z:
                found = [m for m in z.infolist() if m.filename == member]
                check(len(found) == 1 and found[0].file_size == SIZE and not found[0].is_dir(),
                      'ZIP must contain exactly one member with specified name and frozen size')
                raw = z.read(found[0])  # CRC checked, no extraction to disk
            source = {'kind': 'zip-member', 'archive': path.name,
                      'archive_sha256': digest.hexdigest(), 'member': member}
    check(len(raw) == SIZE and sha(raw) == SHA, 'refusing bytes other than the pinned MochaPnP.exe')
    return raw, source


# SDK pack(1) MEM_DES / MEM_LARGE_DES and IRQ_DES_32. Inclusive ends; IRQD_Affinity is ULONG32.
def mem(base, flags, kind=1):
    return kind, struct.pack('<IIQQII', 0, 36 if kind == 1 else 40,
                             base, base + 0xffffff, flags, 0)


def irq(vector, group=0, flags=0):
    return 4, struct.pack('<IIHHII', 0, 12, flags, group, vector, 1)


GPU = (mem(0x57000000, 0x80), mem(0x58000000, 0x82), irq(43), irq(71))
A, B = r'LAB\ARM32\A', r'LAB\ARM32\B'
ID_CONTROL = 'LAB\\ARM32\\X\r\nRESULT=INJECTED\t\x7f\u0085\u2028\U0001f6a6'


@dataclass(frozen=True)
class Node:
    name: str
    resources: tuple = ()
    log_status: int = 0
    deny_data_at: int = -1


@dataclass(frozen=True)
class Case:
    name: str
    nodes: tuple
    exit: int
    lines: tuple
    races: int = 0
    short: int = 0
    write_fault: str = ''


# Full stdout oracles. Lines here are expectations, never handed to guest code or API mocks.
HEAD = 'MochaPnP ARM32 read-only present/allocated v1'
DA, DB = 'DEV=' + A, 'DEV=' + B
MA = '  MEM inclusive=0x0000000057000000..0x0000000057ffffff flags=0x00000080'
MB = '  MEM inclusive=0x0000000058000000..0x0000000058ffffff flags=0x00000082'
IA = '  IRQ_ALLOC=0x0000002b flags_group_word=0x00000000'
IB = '  IRQ_ALLOC=0x00000047 flags_group_word=0x00000000'
MATCH = '  MATCH=GK20A_RESOURCE_SHAPE_ONLY'
YES = 'RESULT=RESOURCE_SHAPE_ONLY'
NO = 'RESULT=NO_MATCHING_ALLOCATED_SHAPE'
ERR = 'RESULT=INCOMPLETE'


def counts(m, i, exact, overlap):
    return ('  MEM_COUNT=0x%08x IRQ_COUNT=0x%08x EXACT_MASK=0x%08x OVERLAP_MASK=0x%08x'
            % (m, i, exact, overlap))


def totals(n, hits, errs):
    return 'NODES=0x%08x RESOURCE_SHAPE_CANDIDATES=0x%08x ERRORS=0x%08x' % (n, hits, errs)


ONE = (Node(A, GPU),)
POS = (HEAD, DA, MA, MB, IA, IB, counts(2, 2, 3, 3), MATCH, totals(1, 1, 0), YES)
MANY = (Node(A, GPU), Node(B, GPU), Node(r'LAB\ARM32\C', GPU))
MULTI = (HEAD,) + POS[1:-2] + (DB,) + POS[2:-2] + (r'DEV=LAB\ARM32\C',) + POS[2:-2] + (totals(3, 3, 0), YES)
CASES = (
    Case('same_device_shape', ONE, 0, POS),
    Case('cross_device_no_join', (Node(A, (GPU[0], GPU[2])), Node(B, (GPU[1], GPU[3]))), 0,
         (HEAD, DA, MA, IA, counts(1, 1, 1, 1), DB, MB, IB, counts(1, 1, 2, 2), totals(2, 0, 0), NO)),
    Case('denied_alloc_log_conf', (Node(A, log_status=DENIED),), 2,
         (HEAD, DA, '  ERROR=CM_Get_First_Log_Conf value=0x00000033', totals(1, 0, 1), ERR)),
    Case('denied_second_resource', (Node(A, GPU, deny_data_at=1),), 2,
         (HEAD, DA, MA, '  ERROR=CM_Get_Res_Des_Data value=0x00000033', IA, IB,
          counts(1, 2, 1, 1), totals(1, 0, 1), ERR)),
    Case('instance_id_control_utf16', (Node(ID_CONTROL, log_status=NO_CONF),), 0,
         (HEAD, r'DEV=LAB\ARM32\X\u000d\u000aRESULT=INJECTED\u0009\u007f\u0085\u2028\ud83d\udea6',
          '  NO_ALLOC_LOG_CONF', totals(1, 0, 0), NO)),
    Case('short_write_across_flushes', MANY, 0, MULTI, short=13),
    Case('write_fails_after_prefix', ONE, 3, POS, short=13, write_fault='fail_after_first'),
    Case('zero_progress_write', ONE, 3, POS, write_fault='zero'),
    Case('list_grows_then_recovers', ONE, 0, POS, races=1),
    Case('list_grows_all_four_attempts', ONE, 2,
         (HEAD, '  ERROR=list_churn value=0x0000001a', totals(0, 0, 1), ERR), races=4),
    Case('64bit_large_mem_and_irq_word', (Node(A, (mem(0x157000000, 0x80, 7), GPU[1], irq(43, 3, 2), GPU[3])),), 0,
         (HEAD, DA, '  MEM_LARGE inclusive=0x0000000157000000..0x0000000157ffffff flags=0x00000080',
          MB, '  IRQ_ALLOC=0x0000002b flags_group_word=0x00030002', IB, counts(2, 2, 2, 2), totals(1, 0, 0), NO)),
)


def p32(n):
    return struct.pack('<I', n)


def inside(addr, length, lo, hi):
    return length > 0 and lo <= addr and addr + length <= hi


class Replay:
    def __init__(self, raw, pe, case):
        self.case = case
        self.u = u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB | uc.UC_MODE_LITTLE_ENDIAN)
        self.base = base = pe.OPTIONAL_HEADER.ImageBase
        u.mem_map(base, 4096, uc.UC_PROT_READ)
        u.mem_write(base, raw[:pe.OPTIONAL_HEADER.SizeOfHeaders])
        self.stubs, self.iats = {}, {}
        for s in pe.sections:
            name = s.Name.rstrip(b'\0').decode()
            addr, size = base + s.VirtualAddress, s.Misc_VirtualSize
            perms = {'.text': 5, '.rdata': 1, '.data': 3, '.reloc': 1}[name]
            u.mem_map(addr, (size + 4095) & ~4095, perms)
            b = raw[s.PointerToRawData:s.PointerToRawData + min(size, s.SizeOfRawData)]
            if b:
                u.mem_write(addr, b)
            if name == '.text':
                self.text = addr, addr + size
                self.text_hash = sha(b)
            if name == '.data':
                self.data = addr, addr + size
        imported = {d.dll.decode().lower(): {i.name.decode() for i in d.imports} for d in pe.DIRECTORY_ENTRY_IMPORT}
        check(imported == {dll: set(a) for dll, a in API.items()}, 'unexpected import set')
        u.mem_map(STUB, 4096, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        for d in pe.DIRECTORY_ENTRY_IMPORT:
            for i in d.imports:
                n, slot = i.name.decode(), STUB + 4 * len(self.stubs)
                self.stubs[slot] = n
                self.iats[n] = '0x%x' % (i.address - base)
                u.mem_write(i.address, p32(slot | 1))
                u.mem_write(slot, b'\x70\x47')  # BX LR, never counted as candidate instructions
        u.mem_map(STACK, STACK_SIZE, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        u.mem_write(STACK, b'\xa5' * STACK_SIZE)
        u.reg_write(reg.UC_ARM_REG_SP, STACK + STACK_SIZE - 16)
        u.reg_write(reg.UC_ARM_REG_LR, 0xfff00001)  # Entry must terminate via ExitProcess.
        u.reg_write(reg.UC_ARM_REG_C1_C0_2, u.reg_read(reg.UC_ARM_REG_C1_C0_2) | 0xf00000)
        u.reg_write(reg.UC_ARM_REG_FPEXC, 0x40000000)
        self.entry = base + pe.OPTIONAL_HEADER.AddressOfEntryPoint
        self.pc_count, self.pcs = 0, set()
        self.calls, self.abi_hash, self.first_args = Counter(), hashlib.sha256(), {}
        self.log, self.rd, self.cursor, self.sized = {}, {}, {}, set()
        self.closed_log = self.closed_rd = self.opened_log = self.opened_rd = 0
        self.located, self.log_requests = [], []
        self.list_base, self.id_ptrs, self.count = None, {}, 0
        self.attempts, self.sizes = 0, []
        self.utfids = [n.name.encode('utf-16-le') + b'\0\0' for n in case.nodes]
        self.multisz = b''.join(self.utfids) + b'\0\0'
        self.exit, self.out, self.pending, self.writes = None, bytearray(), None, []
        u.hook_add(uc.UC_HOOK_CODE, self.on_code)

    def stack_out(self, addr, val):
        sp = self.u.reg_read(reg.UC_ARM_REG_SP)
        check(addr % 4 == 0 and inside(addr, 4, sp, STACK + STACK_SIZE), 'ULONG output not on aligned live stack')
        self.u.mem_write(addr, p32(val))

    def on_code(self, u, addr, size, _):
        if inside(addr, size, *self.text):
            check(size in (2, 4) and u.reg_read(reg.UC_ARM_REG_CPSR) & 32, 'non-Thumb instruction in frozen .text')
            self.pc_count += 1
            self.pcs.add(addr)
            return
        name = self.stubs.get(addr)
        check(name and size == 2, 'control left frozen .text and allowlisted import stubs')
        sp, lr = u.reg_read(reg.UC_ARM_REG_SP), u.reg_read(reg.UC_ARM_REG_LR)
        check(sp % 8 == 0 and inside(sp, 4, STACK, STACK + STACK_SIZE), 'SP not 8-byte aligned at import')
        check((lr & 1) and inside(lr & ~1, 2, *self.text), 'import LR must return to candidate Thumb code')
        check(u.reg_read(reg.UC_ARM_REG_CPSR) & 32, 'import not in Thumb state')
        args = [u.reg_read(r) for r in R[:ARITY[name]]]
        if ARITY[name] == 5:
            args.append(struct.unpack('<I', u.mem_read(sp, 4))[0])
        self.calls[name] += 1
        self.first_args.setdefault(name, {'r0_onward_then_stack0': ['0x%08x' % v for v in args],
                                         'sp': hex(sp), 'return_thumb_rva': hex(lr - self.base)})
        ret = self.import_call(name, args)
        self.abi_hash.update(name.encode() + b'\0' + b''.join(map(p32, args)) + p32(ret))
        u.reg_write(R[0], ret)
        # Do not accidentally make compiled code depend on the caller-saved registers surviving.
        for j, r in enumerate(R[1:] + [reg.UC_ARM_REG_R12]):
            u.reg_write(r, 0xacce0000 + j + 1)

    def import_call(self, name, a):
        c, u = self.case, self.u
        if name == 'GetStdHandle':
            check(a == [0xfffffff5] and self.calls[name] == 1, 'only STD_OUTPUT_HANDLE allowed')
            return STDOUT
        if name == 'CM_Get_Device_ID_List_SizeW':
            check(a[1:] == [0, PRESENT] and self.calls[name] == self.attempts + 1, 'invalid size query')
            # A stale size followed by CR_BUFFER_SMALL; next query observes growth.
            self.count = len(self.multisz) // 2 - max(c.races - self.attempts, 0)
            self.sizes.append(self.count)
            self.stack_out(a[0], self.count)
            return 0
        if name == 'CM_Get_Device_ID_ListW':
            filt, buf, count, flags = a
            check((filt, count, flags) == (0, self.count, PRESENT) and
                  self.calls['CM_Get_Device_ID_List_SizeW'] == self.attempts + 1, 'invalid list ABI/size')
            check(buf % 2 == 0 and inside(buf, count * 2, *self.data), 'invalid UTF-16 output buffer')
            self.attempts += 1
            if self.attempts <= c.races:
                return SMALL
            check(count * 2 == len(self.multisz), 'unexpected UTF-16 element count')
            u.mem_write(buf, self.multisz)
            self.list_base = buf
            for i, b in enumerate(self.utfids):
                self.id_ptrs[buf] = i
                buf += len(b)
            return 0
        if name == 'CM_Locate_DevNodeW':
            out, ptr, flags = a
            check(flags == 0 and ptr in self.id_ptrs, 'Locate must use an actual listed WCHAR address')
            i = self.id_ptrs[ptr]
            check(u.mem_read(ptr, len(self.utfids[i])) == self.utfids[i] and i == len(self.located), 'wrong instance ID/order')
            self.located.append(i)
            self.stack_out(out, 0x76543210 + 9 * i)
            return 0
        if name == 'CM_Get_First_Log_Conf':
            out, dev, flags = a
            i = len(self.log_requests)
            check(self.located[-1:] == [i] and dev == 0x76543210 + 9 * i and flags == ALLOC, 'wrong devnode or log type')
            self.log_requests.append(i)
            if c.nodes[i].log_status:
                return c.nodes[i].log_status
            h = 0x52403001 + i * 20
            self.log[h], self.cursor[i] = i, 0
            self.opened_log += 1
            self.stack_out(out, h)
            return 0
        if name == 'CM_Get_Next_Res_Des':
            out, prev, kind, out_type, flags = a
            check(kind == 0 and flags == 0 and out != out_type, 'requires ResType_All and fifth arg flags=0')
            if prev in self.log:
                i, j = self.log[prev], 0
            else:
                check(prev in self.rd, 'next uses invalid or freed handle')
                i, last = self.rd[prev]
                j = last + 1
            check(i in self.log.values() and self.cursor[i] == j, 'cross-device/double resource walk')
            self.cursor[i] += 1
            if j == len(c.nodes[i].resources):
                return NO_DES
            h = 0x6380a011 + i * 0x100 + 5 * j
            self.rd[h] = i, j
            self.opened_rd += 1
            self.stack_out(out, h)
            self.stack_out(out_type, c.nodes[i].resources[j][0])
            return 0
        if name == 'CM_Get_Res_Des_Data_Size':
            out, h, flags = a
            check(flags == 0 and h in self.rd and h not in self.sized, 'size requires a live resource')
            i, j = self.rd[h]
            self.sized.add(h)
            self.stack_out(out, len(c.nodes[i].resources[j][1]))
            return 0
        if name == 'CM_Get_Res_Des_Data':
            h, buf, count, flags = a
            check(flags == 0 and h in self.rd and h in self.sized, 'data requires sized live resource')
            i, j = self.rd[h]
            b = c.nodes[i].resources[j][1]
            check(count == len(b) and inside(buf, count, *self.data), 'invalid packed descriptor output range')
            self.sized.remove(h)
            if j == c.nodes[i].deny_data_at:
                return DENIED
            u.mem_write(buf, b)
            return 0
        if name == 'CM_Free_Res_Des_Handle':
            h, = a
            check(h in self.rd and h not in self.sized, 'unowned or unfinished resource free')
            del self.rd[h]
            self.closed_rd += 1
            return 0
        if name == 'CM_Free_Log_Conf_Handle':
            h, = a
            check(h in self.log, 'unexpected log free')
            i = self.log.pop(h)
            check(not any(ix == i for ix, _ in self.rd.values()) and self.cursor[i] == len(c.nodes[i].resources) + 1,
                  'log closed before last descriptor/end')
            self.closed_log += 1
            return 0
        if name == 'WriteFile':
            h, buf, count, out, over = a
            check(h == STDOUT and over == 0 and 0 < count <= 1024 and inside(buf, count, *self.data),
                  'WriteFile handle/buffer/count/overlapped rejected')
            check(self.pending is None or self.pending == (buf, count), 'short write retry pointer/length mismatch')
            fail = c.write_fault == 'fail_after_first' and self.calls[name] == 2
            n = 0 if fail or c.write_fault == 'zero' else min(count, c.short or count)
            self.out.extend(u.mem_read(buf, n) if n else b'')
            self.writes.append([count, n, int(not fail)])
            self.stack_out(out, n)
            self.pending = (buf + n, count - n) if n < count else None
            return int(not fail)
        if name == 'ExitProcess':
            self.exit, = a
            u.emu_stop()
            return 0
        raise ValueError('unmodeled import: ' + name)

    def run(self):
        self.u.emu_start(self.entry, 0, count=1000000)
        c = self.case
        check(self.exit == c.exit and self.calls['ExitProcess'] == 1, 'wrong exit or instruction budget exceeded')
        expected = ('\r\n'.join(c.lines) + '\r\n').encode('ascii')
        if c.write_fault == 'fail_after_first':
            expected = expected[:c.short]
            check(len(self.writes) == 2, 'expected write failure on second call')
        elif c.write_fault == 'zero':
            expected = b''
            check(len(self.writes) == 1, 'zero-progress write must not loop')
        else:
            check(self.pending is None, 'incomplete final write')
        check(bytes(self.out) == expected, 'stdout bytes differ: %r != %r' % (bytes(self.out), expected))
        if c.short and not c.write_fault:
            check(sum(x[0] == 1024 for x in self.writes) > 0 and len(self.out) > 1024, 'multi-flush fixture too small')
        check(self.attempts == min(4, c.races + 1), 'retry limit/count')
        check(self.located == self.log_requests == ([] if c.races == 4 else list(range(len(c.nodes)))), 'wrong enumeration')
        check(not self.rd and not self.log and not self.sized and self.closed_log == self.opened_log and
              self.closed_rd == self.opened_rd, 'leaked or unbalanced handle')
        check(sha(self.u.mem_read(self.text[0], self.text[1] - self.text[0])) == self.text_hash, '.text changed')
        return {'case': c.name, 'exit': self.exit, 'thumb_instructions': self.pc_count,
                'unique_text_instruction_addresses': len(self.pcs), 'calls': dict(sorted(self.calls.items())),
                'abi_trace_sha256': self.abi_hash.hexdigest(), 'list_sizes_in_wchars': self.sizes,
                'handles_opened_and_freed': {'logconf': self.closed_log, 'resdes': self.closed_rd},
                'writes_requested_accepted_success': self.writes, 'stdout_bytes': len(self.out),
                'stdout_sha256': sha(self.out), 'stdout_ascii': self.out.decode('ascii')}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exe', required=True, type=Path, help='exact frozen EXE, or ZIP if --member is given')
    p.add_argument('--member', help='exact, unique, case-sensitive archive member; read in memory')
    p.add_argument('--out', type=Path, help='write a NEW JSON file, never overwrite; default: stdout')
    a = p.parse_args()
    raw, source = read_pe(a.exe, a.member)
    pe = pefile.PE(data=raw)
    h = pe.OPTIONAL_HEADER
    check(pe.FILE_HEADER.Machine == 0x1c4 and h.Magic == 0x10b and h.Subsystem == 3 and
          h.AddressOfEntryPoint & 1 and not h.DATA_DIRECTORY[13].VirtualAddress, 'not the expected ARMNT PE32 executable')
    results = []
    imports = Counter()
    for c in CASES:
        r = Replay(raw, pe, c)
        try:
            results.append(r.run())
        except Exception as exc:
            raise ValueError('%s at PC=0x%x: %s' % (c.name, r.u.reg_read(reg.UC_ARM_REG_PC), exc)) from exc
        if not imports:
            witnesses = r.first_args
        imports.update(r.calls)
    check(set(imports) == set(ARITY), 'not all allowlisted imports exercised')
    report = {'format': 1, 'input': source, 'exe_sha256': SHA, 'exe_bytes': len(raw),
              'pe': {'machine': '0x1c4 ARMNT', 'base': hex(h.ImageBase), 'entry_rva': hex(h.AddressOfEntryPoint),
                     'text_rva': hex(r.text[0] - r.base), 'text_bytes': r.text[1] - r.text[0],
                     'text_sha256': r.text_hash, 'iat_slot_rvas': r.iats},
              'engine': {'unicorn': uc.__version__, 'pefile': pefile.__version__,
                         'scope': 'Actual frozen PE Thumb instructions; mock ConfigMgr, WriteFile, GetStdHandle, ExitProcess. No Windows, HAL, real PnP, board, hardware or D3D.'},
              'abi': {'arguments': '32-bit R0..R3, fifth at [SP], 8-byte aligned public SP; volatile GPRs poisoned on return.',
                      'first_case_first_call_examples': witnesses,
                      'trace_digest': 'Per call: ASCII symbol + NUL + all uint32 args + uint32 mock return, little endian. ExitProcess sentinel return=0.'},
              'coverage': {'passes': len(results), 'imports_exercised': len(imports), 'calls_by_name': dict(sorted(imports.items())),
                           'frozen_text_instructions': sum(t['thumb_instructions'] for t in results)}, 'cases': results}
    text = json.dumps(report, indent=2, ensure_ascii=True) + '\n'
    if a.out:
        with a.out.open('x', encoding='utf-8', newline='\n') as out:
            out.write(text)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()

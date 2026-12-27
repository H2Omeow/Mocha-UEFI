"""Execute the ordinary, pinned ARM32 15035 CPU registry publisher on synthetic RAM.

The loader descriptor, SMBIOS bytes, formatted names and Windows code are inputs.
The only OS services supplied here are pool, lock, memory mapping and registry.
"""
import hashlib
import struct

import pefile
import unicorn as uc
from unicorn import arm_const as ar

NT = '4d543dcdce34d2dbc110e7d9e3c579d19574b2c68bdc75a205df3c9e0f8756d1'
ROOT = r'\Registry\Machine\HARDWARE\DESCRIPTION\System\CentralProcessor'
VENDOR, MODEL = 'VendorIdentifier', 'ProcessorNameString'
RESTRICTIONS = r'\Registry\Machine\SYSTEM\CurrentControlSet\Control\WMI\Restrictions'
NO_MORE, DENIED = 0x8000001a, 0xc0000022
REG_SZ = 1
DATA, STACK, POOL, NLS, VIEW, STOP = (i << 24 for i in range(0x21, 0x27))
SP, PC, LR = ar.UC_ARM_REG_SP, ar.UC_ARM_REG_PC, ar.UC_ARM_REG_LR
R = [getattr(ar, 'UC_ARM_REG_R'+str(i)) for i in range(13)]
RW = uc.UC_PROT_READ | uc.UC_PROT_WRITE
RX = uc.UC_PROT_READ | uc.UC_PROT_EXEC
TOP = STACK + 0xf000


def need(ok, what):
    if not ok:
        raise ValueError(what)


def wide(text):
    return (text + '\0').encode('utf-16le')


class Kernel:
    def __init__(self, raw, nls):
        need(hashlib.sha256(nls).hexdigest() == 'e2634ee32da7977d762d2d45be2053309ee718572a7d8bb0034180dc1b0b6b76',
             'different packed C_1252.NLS')
        hdr, cp, unit = struct.unpack_from('<3H', nls)
        need((cp, unit) == (1252, 1), 'expected single-byte code page')
        self.mb_table = nls[2*(hdr+1):2*(hdr+1)+512]
        need(struct.unpack_from('<128H', self.mb_table) == tuple(range(128)), 'different ASCII mapping')
        need(hashlib.sha256(raw).hexdigest() == NT, 'different field ntoskrnl')
        with pefile.PE(data=raw) as pe:
            self.base, self.size = pe.OPTIONAL_HEADER.ImageBase, pe.OPTIONAL_HEADER.SizeOfImage
            vi = pe.VS_FIXEDFILEINFO[0]
            need((pe.FILE_HEADER.Machine, pe.OPTIONAL_HEADER.Magic, self.base, vi.FileVersionMS, vi.FileVersionLS) ==
                 (0x1c4, 0x10b, 0x400000, 10 << 16, 15035 << 16), 'not the target Windows 15035 ARMNT kernel')
            self.mem = pe.get_memory_mapped_image()
            self.sections = [(s.VirtualAddress, (max(s.SizeOfRawData, s.Misc_VirtualSize) + 4095) & -4096,
                              sum(p for flag, p in ((0x40000000, uc.UC_PROT_READ), (0x80000000, uc.UC_PROT_WRITE),
                                                    (0x20000000, uc.UC_PROT_EXEC)) if flag & s.Characteristics))
                             for s in pe.sections]
            self.exports = {s.name.decode(): s.address & ~1 for s in pe.DIRECTORY_ENTRY_EXPORT.symbols if s.name}

    def machine(self):
        m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        m.ctl_set_cpu_model(ar.UC_CPU_ARM_CORTEX_A15)
        m.mem_map(self.base, self.size, uc.UC_PROT_READ)
        m.mem_write(self.base, self.mem)
        for rva, size, perm in self.sections:
            if size:
                m.mem_protect(self.base + rva, size, perm)
        return m


class Publisher:
    def __init__(self, kernel, page, page_pa, descriptor, *, children=('0',), seed=None,
                 deny_root=False, deny_child=None, deny_set=None, deny_map=False, guard_value=None):
        self.k, self.m = kernel, kernel.machine()
        m, self.base = self.m, kernel.base
        self.children = tuple(children)
        need(len(set(children)) == len(children) and all(i.isdecimal() and len(i) <= 3 for i in children), 'fixture children')
        self.values = {i: {k: bytes(v) for k, v in (seed or {}).items()} for i in children}
        self.deny_root, self.deny_child, self.deny_set = deny_root, deny_child, deny_set
        self.deny_map, self.guard_value = deny_map, guard_value
        self.guard_tag, = struct.unpack_from('<I', kernel.mem, 0x54b8c8)
        self.handles, self.allocs, self.seen, self.events = {}, {}, [], []
        self.locked = self.mapped = False
        self.top_pool = POOL + 0x100
        self.page, self.page_pa, self.descriptor = bytes(page), page_pa, descriptor
        need(len(page) == 4096 and page_pa % 4096 == 0, 'expected one aligned valid firmware page')
        if descriptor is not None:
            need(descriptor == page[:24] and descriptor[:5] == b'_SM3_' and sum(descriptor) % 256 == 0, 'wrong copied header')
        self.length, self.phys = struct.unpack_from('<IQ', page, 12)
        self.offset = self.phys - page_pa
        need(self.offset == 32 and 0 < self.length <= len(page) - self.offset, 'invalid original structures')
        for addr, size, perm in ((DATA, 0x3000, RW), (STACK, 0x10000, RW), (POOL, 0x10000, RW),
                                 (NLS, 4096, uc.UC_PROT_READ), (STOP, 4096, RX)):
            m.mem_map(addr, size, perm)
        self.neutral = bytes([0xa7]) * 8
        # Supply the SBCS table from the same packed WIM (not a live locale claim).
        nls_table = NLS + 4096 - len(kernel.mb_table)
        m.mem_write(nls_table, kernel.mb_table)
        self.put(0x905308, nls_table)
        need(self.read(0x905287, 1) == b'\0', 'expected single-byte code page mode')
        self.put(DATA + 0x84, DATA + 0x1000)
        self.put(DATA + 0x1000, 0xb48)
        if descriptor is not None:
            self.put(DATA + 0x1024, DATA + 0x2000)
            m.mem_write(DATA + 0x2000, bytes(descriptor))
        m.mem_protect(DATA, 0x3000, uc.UC_PROT_READ)
        for name, rva, argc, fn in (
                ('ExInitializeResourceLite', 0x3d880, 1, self.init_lock), ('MmMapIoSpaceEx', 0xa4254, 4, self.map_table),
                ('MmUnmapIoSpace', 0xb1244, 2, self.unmap_table), ('ExAllocatePoolWithTag', 0x1fd000, 3, self.alloc),
                ('ExFreePool', 0x1fe524, 1, self.free), ('ZwOpenKey', 0x23e1c, 3, self.open_key),
                ('ZwEnumerateKey', 0x23f1c, 6, self.enumerate_key), ('ZwSetValueKey', 0x2408c, 6, self.set_value),
                ('ZwClose', 0x23e04, 1, self.close_key), ('ZwQueryValueKey', 0x23e44, 6, self.query_guard),
                ('ExFreePoolWithTag', 0x1fdd20, 2, self.free_guard), (None, 0x3870c4, 0, self.acquire), (None, 0x387038, 0, self.release)):
            need(not name or kernel.exports.get(name) == rva, 'wrong kernel export: ' + str(name))
            self.hook(rva, argc, fn)
        for rva in (0x542f4c, 0x386808, 0x3869c8, 0x386842, 0xe0eb4, 0x96a04, 0x2d4ae4, 0x2d4c00, 0x53f7d0, 0x54d9b4):
            m.hook_add(uc.UC_HOOK_CODE, self.observe, rva, begin=self.base+rva, end=self.base+rva)

    def read(self, ptr, n):
        return bytes(self.m.mem_read(ptr, n))

    def words(self, ptr, n=1):
        return struct.unpack('<' + 'I'*n, self.read(ptr, n*4))

    def put(self, ptr, *words):
        self.m.mem_write(ptr, struct.pack('<' + 'I'*len(words), *words))

    def observe(self, m, pc, size, rva):
        self.seen.append(hex(rva))
        if rva == 0x386842:
            record = m.reg_read(R[4])
            need(self.mapped and VIEW+self.offset <= record < VIEW+self.offset+self.length and self.read(record, 1) == b'\x04',
                 'not a selected Type 4 record in the original mapping')
            raw = self.read(record, 17)
            self.events.append(['Type4', record - VIEW - self.offset, raw[5], raw[7], raw[16]])

    def hook(self, rva, argc, fn):
        def intercept(m, pc, size, _):
            sp = m.reg_read(SP)
            need(sp % 8 == 0, 'misaligned kernel service stack')
            args = [m.reg_read(R[i]) if i < 4 else self.words(sp+(i-4)*4)[0] for i in range(argc)]
            ret = fn(*args)
            if ret is not None:
                m.reg_write(R[0], ret)
            m.reg_write(PC, m.reg_read(LR))
        addr = self.base + rva
        self.m.hook_add(uc.UC_HOOK_CODE, intercept, begin=addr, end=addr)

    def init_lock(self, obj):
        need(obj == 0x607260 and not self.locked, 'unexpected resource initialization')
        return 0

    def acquire(self):
        need(not self.locked and not self.mapped, 'nested table acquisition')
        self.locked = True

    def release(self):
        need(self.locked and not self.mapped, 'table lock not owned or view still mapped')
        self.locked = False

    def map_table(self, lo, hi, size, protect):
        need((lo | hi << 32, size, protect) == (self.phys, self.length, 4) and self.locked and not self.mapped,
             'unexpected map request')
        self.events.append(['map', hex(lo), size, not self.deny_map])
        if self.deny_map:
            return 0
        self.m.mem_map(VIEW, 4096, uc.UC_PROT_READ)
        self.m.mem_write(VIEW, self.page)
        self.mapped = True
        return VIEW + self.offset

    def unmap_table(self, ptr, size):
        need(self.mapped and self.locked and (ptr, size) == (VIEW + self.offset, self.length) and
             self.read(VIEW, 4096) == self.page, 'unmap did not preserve original table')
        self.m.mem_unmap(VIEW, 4096)
        self.mapped = False

    def alloc(self, typ, n, tag):
        string_req = tag == int.from_bytes(b'Strg', 'little') and 2 <= n <= 256 and n % 2 == 0
        guard_req = tag == self.guard_tag and self.guard_value is not None and n == 12 + len(self.guard_value[1])
        need(typ == 1 and (string_req or guard_req), 'unexpected pool request')
        addr = (self.top_pool + 15) & -16
        self.top_pool = addr + n + 32
        need(self.top_pool <= POOL + 0x10000, 'pool fixture exhausted')
        self.m.mem_write(addr - 8, self.neutral + b'\xcc' * n + self.neutral)
        self.allocs[addr] = n
        return addr

    def free(self, addr):
        n = self.allocs.pop(addr)
        need(self.read(addr-8, 8) == self.read(addr+n, 8) == self.neutral, 'changed pool guard')

    def ustr(self, ptr):
        n, cap, buf = struct.unpack('<HHI', self.read(ptr, 8))
        need(0 < n <= 256 and n % 2 == 0 and cap == n + 2 and self.read(buf+n, 2) == b'\0\0', 'bad native UNICODE_STRING')
        return self.read(buf, n).decode('utf-16le')

    def open_key(self, out, access, oa):
        length, parent, name, attrs, sd, qos = self.words(oa, 6)
        need((length, attrs, sd, qos) == (24, 0x240, 0, 0), 'unexpected native object attributes')
        key = self.ustr(name)
        if not parent and key.casefold() == RESTRICTIONS.casefold():
            need(access == 0x20019, 'unexpected guard access')
            status = 0xc0000034 if self.guard_value is None else 0
            self.events.append(['guard_open', hex(status)])
            if not status:
                need(0x54 not in self.handles, 'duplicate restrictions handle')
                self.handles[0x54] = RESTRICTIONS
                self.put(out, 0x54)
            return status
        if not parent:
            need(access == 8 and key.casefold() == ROOT.casefold(), 'unexpected registry root or access')
            denied, h, child = self.deny_root, 0x64, None
        else:
            need(parent == 0x64 and self.handles.get(parent) == ROOT and key in self.children and access == 0xf003f,
                 'unexpected relative child or access')
            denied, h, child = key == self.deny_child, 0x80+self.children.index(key)*4, key
        self.events.append(['open', child, hex(access), hex(DENIED if denied else 0)])
        if denied:
            return DENIED
        need(h not in self.handles, 'duplicate open handle')
        self.handles[h] = ROOT if child is None else child
        self.put(out, h)
        return 0

    def enumerate_key(self, handle, index, cls, dst, cap, result):
        need(self.handles.get(handle) == ROOT and cls == 0 and cap == 0x26 and index <= len(self.children), 'unexpected enumeration')
        if index == len(self.children):
            self.events.append(['enum', index, None])
            return NO_MORE
        key = self.children[index]
        name = key.encode('utf-16le')
        data = struct.pack('<QII', 0, 0, len(name)) + name
        need(len(data)+2 <= cap, 'not a short valid CPU subkey')
        self.m.mem_write(dst, data)
        self.put(result, len(data))
        self.events.append(['enum', index, key])
        return 0

    def set_value(self, handle, namep, title, typ, ptr, size):
        child = self.handles.get(handle)
        name = self.ustr(namep)
        need(child in self.values and (title, typ) == (0, REG_SZ) and name in (VENDOR, MODEL, 'Identifier') and
             2 <= size <= 256 and size % 2 == 0, 'unexpected registry write')
        data = self.read(ptr, size)
        text = data[:-2].decode('utf-16le')
        need(data == wide(text) and '\0' not in text, 'non-terminated or embedded NUL REG_SZ')
        status = DENIED if (child, name) == self.deny_set else 0
        self.events.append(['set', child, name, text, typ, size, hex(status)])
        if not status:
            self.values[child][name] = data
        return status

    def query_guard(self, h, name, cls, dst, cap, result):
        need(self.handles.get(h) == RESTRICTIONS and self.ustr(name) == 'HideMachine' and cls == 2, 'wrong guard query')
        typ, raw = self.guard_value
        data = struct.pack('<III', 0, typ, len(raw)) + raw
        self.put(result, len(data))
        self.events.append(['guard_query', cap, typ, raw.hex()])
        if not cap:
            need(not dst, 'unexpected sizing buffer')
            return 0xc0000023
        need(cap == self.allocs.get(dst) == len(data), 'wrong guard buffer')
        self.m.mem_write(dst, data)
        return 0

    def free_guard(self, ptr, tag):
        need(tag == 0 and self.guard_value is not None, 'unexpected guard pool free')
        self.free(ptr)

    def close_key(self, h):
        need(h in self.handles, 'double close')
        del self.handles[h]
        return 0

    def run(self, *, later=False):
        m = self.m
        m.reg_write(SP, TOP)
        m.reg_write(LR, STOP | 1)
        m.reg_write(R[4], DATA)
        # The normal case runs the actual consecutive calls, including LPB+0x84 -> extension+0x24.
        start, stop = (0x53f532, 0x53f53c) if later else (0x52c5ae, 0x52c5b8)
        stop += self.base
        m.emu_start((self.base+start) | 1, stop, count=250000)
        need(m.reg_read(PC) == stop and m.reg_read(SP) == TOP and not (self.allocs or self.handles or self.locked or self.mapped),
             'kernel did not finish or leaked pool, mapping, lock or handle')
        if not later:
            hdr = self.read(0x90325c, 20)
            need((struct.unpack_from('<I', hdr)[0], struct.unpack_from('<Q', hdr, 12)[0], hdr[5:7]) ==
                 ((self.length, self.phys, self.descriptor[7:9]) if self.descriptor else (0, 0, b'\0\0')),
                 'kernel did not capture loader size, address and version')
            need(self.seen[:3] == ['0x542f4c', '0x386808', '0x3869c8'], 'wrong kernel caller path')
        return self.values

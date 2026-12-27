#!/usr/bin/python3
"""Bounded ARMNT 15035 winload SMBIOS inventory replay. No OS, VM or target boot.

Loader15035(exact_winload_bytes).run(page, registration='smbios3', page_pa=...)
returns (copied_entry_bytes_or_None, trace). The caller owns/authenticates page.
The only external functions modeled are entry mapping, unmapping and allocation.
CLI: loader15035.py WINLOAD FULL_4096_BYTE_SMBIOS3_PAGE [--self-test]
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
from uuid import UUID

import pefile
import unicorn as uc
from unicorn import arm_const as ar


SHA = '0fc4f922df4c3ce979ae371ad12fafd5094b67ff89a6ed1fe5dcb251bc8e82af'
GUID3 = UUID('f2fd1544-9794-4a2c-992e-e5bbcf20e394').bytes_le
GUID2 = UUID('eb9d2d31-2d88-11d3-9a16-0090273fc14d').bytes_le
BASE, PAGE_PA = 0x400000, 0x20006000
EFI, CONF, PAGE_VA = 0x11000000, 0x11001000, 0x12000000
BLOCK, EXT, MEM, STACK = 0x13000000, 0x13001000, 0x14000080, 0x15000000
SIZE = 4096
# Exclusive ends, including only the normal table path and its byte helpers.
CODE = ((0x57de, 0x57ea), (0x39be8, 0x39ca6), (0x4cd0c, 0x4cdf8),
        (0x15ef8, 0x15f66), (0x16168, 0x161d4), (0x27fc, 0x2898),
        (0x10a0, 0x1238), (0x2744, 0x27ae), (0x44cf8, 0x44e12))
MAP, UNMAP, ALLOC = 0x53264, 0x535a8, 0x513c0
RO, RW, RX = uc.UC_PROT_READ, uc.UC_PROT_READ | uc.UC_PROT_WRITE, uc.UC_PROT_READ | uc.UC_PROT_EXEC


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def p32(n):
    return struct.pack('<I', n)


def inspect_page(page, pa):
    """Admit only well-formed contiguous, page-local, ordinary SMBIOS records."""
    need(len(page) == SIZE, 'expected one complete 4096-byte inventory page')
    if page[:5] == b'_SM3_':
        kind, n = 'smbios3', page[6]
        need(n == 24 and page[7] >= 3 and sum(page[:n]) % 256 == 0, 'firmware SMBIOS3 entry')
        length, addr = struct.unpack_from('<IQ', page, 12)
    else:
        kind, n = 'legacy', page[5]
        need(page[:4] == b'_SM_' and n == 31 and page[16:21] == b'_DMI_' and
             sum(page[:n]) % 256 == sum(page[16:n]) % 256 == 0, 'firmware legacy entry')
        length, addr = struct.unpack_from('<HI', page, 22)
    start = addr - pa
    need(n <= start < SIZE and 0 < length <= SIZE-start, 'nonlocal inventory table')
    end, sizes, off = start + length, [], start
    while off < end:
        need(off+4 <= end and 4 <= page[off+1] <= end-off, 'record header')
        stop = page.find(bytes(2), off+page[off+1], end)
        need(stop >= 0, 'record string-set')
        sizes.append(stop+2-off)
        last = page[off] == 127
        off = stop+2
        if last:
            break
    need(sizes and last and off == end, 'expected exact extent through end-of-table')
    return kind, n, length, addr, sizes


def legacy_control(page, page_pa=PAGE_PA):
    """Well-formed 32-bit entry-point control for this same small table (<4 GiB)."""
    kind, _, length, addr, sizes = inspect_page(page, page_pa)
    need(kind == 'smbios3' and addr-page_pa >= 31, 'requires space for a legacy entry')
    h = bytearray(31)
    h[:4], h[5:8], h[16:21] = b'_SM_', bytes((31, page[7], page[8])), b'_DMI_'
    struct.pack_into('<H', h, 8, max(sizes))
    struct.pack_into('<HIH', h, 22, length, addr, len(sizes))
    h[30] = (page[7] << 4 | page[8]) if max(page[7:9]) < 10 else 0
    h[21] = -sum(h[16:]) & 255
    h[4] = -sum(h) & 255
    return bytes(h) + page[len(h):]


class Loader15035:
    def __init__(self, winload_bytes):
        need(sha(winload_bytes) == SHA, 'not the pinned field winload.efi')
        self.pe = pefile.PE(data=winload_bytes, fast_load=True)
        need((self.pe.FILE_HEADER.Machine, self.pe.OPTIONAL_HEADER.Magic,
              self.pe.OPTIONAL_HEADER.ImageBase) == (0x1c4,0x10b,BASE), 'wrong PE type')
        need(self.pe.get_data(0xc2310,16) == GUID3 and self.pe.get_data(0xc2130,16) == GUID2,
             'wrong EFI table selectors')

    def run(self, page, registration='smbios3', page_pa=PAGE_PA):
        need(registration in ('smbios3','legacy','absent'), 'unknown registration')
        need(0 < page_pa <= 0xfffff000 and not page_pa % SIZE, 'ordinary 32-bit page address required')
        kind, head, length, addr, _ = inspect_page(page, page_pa) if page is not None else (None,0,0,0,[])
        need(registration == 'absent' or registration == kind, 'registration disagrees with entry')
        u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        def put(a, n):
            u.mem_write(a, p32(n))
        def get(a):
            return struct.unpack('<I', u.mem_read(a,4))[0]
        def reg(n):
            return u.reg_read(getattr(ar, 'UC_ARM_REG_'+n))
        def setr(n, v):
            u.reg_write(getattr(ar, 'UC_ARM_REG_'+n), v)
        def finish(value=0):
            setr('R0', value); setr('PC', reg('LR'))
        # Map only the PE pages needed by the allowlisted code or its literals.
        rvas = {v & ~4095 for start, end in CODE for v in (start,end-1)}
        rvas |= {x & ~4095 for x in (MAP,UNMAP,ALLOC,0xc2310,0xc2130)}
        for rva in sorted(rvas):
            u.mem_map(BASE+rva,SIZE,RX if rva < 0xbb000 else RO)
            u.mem_write(BASE+rva,self.pe.get_data(rva,SIZE))
        # Hold the general accounting threshold above this short run; never enter its service.
        for a in (0x4f9bb4,0x4d32b4,0x50ac58):
            u.mem_map(a & ~4095,SIZE,RW)
        put(0x4d32b4, 0xffffffff); put(0x50ac58,EFI)
        for a, n in ((EFI,2*SIZE),(BLOCK,2*SIZE),(MEM & ~4095,SIZE),(STACK,2*SIZE)):
            u.mem_map(a,n,RW)
        entries = UUID(int=1).bytes_le + p32(0x21000400)
        if registration != 'absent':
            entries += (GUID3 if registration == 'smbios3' else GUID2) + p32(page_pa)
        put(EFI+0x40,len(entries)//20); put(EFI+0x44,CONF); u.mem_write(CONF,entries)
        u.mem_protect(EFI,2*SIZE,RO)
        if page is not None:
            u.mem_map(PAGE_VA,SIZE,RO); u.mem_write(PAGE_VA,bytes(page))
        put(BLOCK+0x84,EXT); u.mem_protect(BLOCK,SIZE,RO)
        u.mem_write(MEM-16,bytes([0xa5])*64)
        setr('R6',BLOCK); setr('SP',STACK+2*SIZE-0x80)
        selectors, lookups, maps, unmaps, allocs, writes, stages = [], [], [], [], [], [], []
        mapped, alloc, executed, highest = False, 0, 0, 0
        def instruction(_, pc, size, __):
            nonlocal mapped, alloc, executed
            rva = pc-BASE; executed += 1
            need(rva in (MAP,UNMAP,ALLOC) or any(lo <= rva and rva+size <= hi for lo,hi in CODE),
                 f'outside bounded loader inventory path: RVA {rva:#x}')
            if rva in (0x57de,0x39be8,0x4cd0c,0x39c3c,0x39c74,0x39c8a):
                stages.append(hex(rva))
            if rva == 0x39be8:
                need(reg('R0') == EXT+0x24, 'caller did not pass extension +0x24')
            if rva == 0x15ef8:
                selectors.append(reg('R0'))
            if rva == 0x16168:
                guid = bytes(u.mem_read(reg('R0'),16))
                need(guid in (GUID3,GUID2), 'unexpected configuration-table GUID'); lookups.append(str(UUID(bytes_le=guid)))
            if rva == MAP:
                sp = reg('SP'); n = get(sp)
                need(not mapped and page is not None and (reg('R2'),reg('R3')) == (page_pa,0) and
                     n == head and bytes(u.mem_read(sp+4,12)) == bytes(12), 'unexpected mapping request')
                mapped = True; maps.append(n); put(reg('R0'),PAGE_VA); finish()
            elif rva == UNMAP:
                n = reg('R2')
                if registration == 'absent':
                    need(not mapped and not n and reg('R0') == EXT and reg('R3') == 0, 'unexpected absent cleanup')
                else:
                    expected = head if not unmaps else 24
                    need(mapped and (reg('R0'),n,reg('R3')) == (PAGE_VA,expected,0), 'unexpected unmap')
                mapped = False; unmaps.append(n); finish()
            elif rva == ALLOC:
                n = reg('R0'); need(not alloc and n == 24, 'unexpected allocation')
                alloc = n; allocs.append(n); finish(MEM)
        def page_read(_, access, a, n, value, data):
            nonlocal highest
            need(mapped and a+n <= PAGE_VA+head, 'loader read outside mapped entry header')
            highest = max(highest, a+n-PAGE_VA)
        def memory_write(_, access, a, n, value, data):
            if STACK <= a and a+n <= STACK+2*SIZE or a == 0x4f9bb4 and n == 4:
                return
            if alloc and MEM <= a and a+n <= MEM+alloc:
                return
            need((reg('PC')-BASE,a,n,value) == (0x39c8a,EXT+0x24,4,MEM), 'unexpected non-stack write')
            writes.append(hex(reg('PC')-BASE))
        u.hook_add(uc.UC_HOOK_CODE,instruction)
        u.hook_add(uc.UC_HOOK_MEM_READ,page_read,begin=PAGE_VA,end=PAGE_VA+SIZE-1)
        u.hook_add(uc.UC_HOOK_MEM_WRITE,memory_write)
        u.emu_start(BASE+0x57de|1,BASE+0x57ea,count=5000)
        need(reg('PC') == BASE+0x57ea and executed < 5000 and not mapped, 'did not complete bounded call')
        status, out = reg('R0'), get(EXT+0x24)
        found = registration != 'absent'
        wanted = [10] if registration == 'smbios3' else [10,2]
        need(selectors == wanted and lookups == [str(UUID(bytes_le=GUID3 if i==10 else GUID2)) for i in wanted],
             'lookup order or GUID disagreement')
        need((status,out) == ((0,MEM) if found else (0xc0000225,0)) and
             maps == ([head,head] if found else []) and unmaps == ([head,24] if found else [0]) and
             allocs == ([24] if found else []) and
             writes == (['0x39c8a'] if found else []), 'unexpected completion or descriptor publication')
        desc = bytes(u.mem_read(out,alloc)) if out else None
        if desc:
            need(desc[:5] == b'_SM3_' and sum(desc) % 256 == 0 and desc[6] == 24 and
                 struct.unpack_from('<IQ',desc,12) == (length,addr), 'bad normalized descriptor')
            if kind == 'smbios3':
                need(desc == bytes(page[:head]), 'SMBIOS3 descriptor was not copied byte-for-byte')
            else:
                need(desc[7:11] == page[6:8]+bytes((0,1)), 'legacy version did not translate')
        return desc, dict(registration=registration, selectors=selectors, guids=lookups,
                          winload_sha256=SHA, call_rvas=stages, status=hex(status),
                          bounded_thumb_steps=executed, physical_entry=hex(page_pa) if found else None,
                          entry_map_bytes=maps, entry_unmap_bytes=unmaps, allocation_bytes=allocs,
                          highest_entry_byte_exclusive=highest, structure_payload_reads=0,
                          extension_slot='[block+0x84]+0x24', store_rvas=writes,
                          descriptor_hex=desc.hex() if desc else None,
                          table_address=hex(addr) if desc else None, table_extent=length if desc else None)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('winload',type=Path); ap.add_argument('page',type=Path)
    ap.add_argument('--page-pa',type=lambda s:int(s,0),default=PAGE_PA)
    ap.add_argument('--self-test',action='store_true',help='also use the valid legacy and unregistered controls')
    a = ap.parse_args(); loader = Loader15035(a.winload.read_bytes()); page = a.page.read_bytes()
    rows = [loader.run(page,'smbios3',a.page_pa)[1]]
    if a.self_test:
        rows += [loader.run(legacy_control(page,a.page_pa),'legacy',a.page_pa)[1],
                 loader.run(page,'absent',a.page_pa)[1]]
    print(json.dumps(rows,indent=2))


if __name__ == '__main__':
    main()

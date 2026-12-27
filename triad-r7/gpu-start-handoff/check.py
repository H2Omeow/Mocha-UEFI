#!/usr/bin/python3
"""Build both ARMNT links and replay the real callbacks without a Windows guest."""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys
import tempfile

import pefile
import unicorn as uc
from unicorn import arm_const as arm

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
LAB = HERE.parent / 'qemu-gpu-lab'
RESOURCE = HERE.parent / 'gpu-start-resources'
spec = importlib.util.spec_from_file_location('adapter_build', LAB / 'check.py')
q = importlib.util.module_from_spec(spec)
spec.loader.exec_module(q)
u = q.u
need = u.need
API = (*q.API, 'MochaGpuPrepareStart', 'MochaGpuStartDevice')
OBJECTS = ('adapter.obj', 'resources.obj', 'handoff.obj')
PRODUCTS = (*OBJECTS, 'fixture.obj', 'startup.dll', 'fixture.dll')
PAGE = 0x1000
STACK = 0x800000
STACK_BYTES = 0x10000
STOP = 0x900000


def directory_empty(h, indices):
    return all(not h.DATA_DIRECTORY[i].Size for i in indices)


def build(w):
    used = q.build(w)  # existing admitted-PDO objects; patch only in scratch
    common = [HERE / 'start_handoff.h', LAB / 'adapter.h', RESOURCE / 'start_resources.h']
    source, fixture = HERE / 'start_handoff.c', HERE / 'fixture.c'
    used.update(u.compile_unit(w, source, 'handoff.obj', [source, *common]))
    used.update(u.compile_unit(w, fixture, 'fixture.obj', [fixture, LAB / 'fixture.c', *common]))
    need(q.undefined(w / 'handoff.obj') == {'MochaGpuCollectAdapterAssignment'},
         'unexpected dependency in new startup object')
    shared = [u.LD, '/dll', '/noentry', '/machine:arm', '/subsystem:console,10.00',
              '/nodefaultlib', '/nxcompat', '/dynamicbase', '/timestamp:0', *OBJECTS]
    q.execute([*shared, u.LIB, '/out:startup.dll', *('/export:' + n for n in API)], w)
    q.execute([*shared, 'fixture.obj', '/out:fixture.dll', '/base:' + hex(q.BASE), '/export:Run'], w)
    return used


def check_image(pe):
    h = pe.OPTIONAL_HEADER
    need((pe.FILE_HEADER.Machine, h.Magic, h.Subsystem, h.AddressOfEntryPoint) == (0x1c4, 0x10b, 3, 0),
         'not a no-entry ARMNT test image')
    need(directory_empty(h, (4, 9, 13)) and not any(
        s.Characteristics & 0xa0000000 == 0xa0000000 for s in pe.sections), 'unexpected image feature')


def audit(w):
    target = q.audit(w, None)  # also checks upstream object externals and pinned stock kernel exports
    with pefile.PE(str(w / 'startup.dll')) as pe:
        check_image(pe)
        exports = pe.DIRECTORY_ENTRY_EXPORT.symbols
        need({e.name.decode('ascii') for e in exports} == set(API) and all(
            not e.forwarder and e.address & 1 and
            pe.get_section_by_rva(e.address & ~1).Name.rstrip(bytes(1)) == b'PAGE' for e in exports),
            'bad startup exports or code location')
        imports = {i.dll.decode('ascii').lower(): sorted(s.name.decode('ascii') for s in i.imports)
                   for i in pe.DIRECTORY_ENTRY_IMPORT}
        need(imports == {'ntoskrnl.exe': list(q.IMPORTS)}, 'new linked kernel dependency')
    return target


def execute_fixture(w):
    with pefile.PE(str(w / 'fixture.dll')) as pe:
        check_image(pe)
        h = pe.OPTIONAL_HEADER
        base, size = h.ImageBase, h.SizeOfImage
        need(base == q.BASE and 0 < size <= 0x100000 and not size % PAGE and directory_empty(h, (1,)),
             'unexpected fixture image or dependencies')
        es = pe.DIRECTORY_ENTRY_EXPORT.symbols
        need(len(es) == 1 and es[0].name == b'Run' and es[0].address & 1 and not es[0].forwarder and
             pe.get_section_by_rva(es[0].address & ~1).Characteristics & 0x20000000, 'bad fixture entry')
        m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB | uc.UC_MODE_LITTLE_ENDIAN)
        m.mem_map(base, size, uc.UC_PROT_READ)
        image = pe.get_memory_mapped_image(max_virtual_address=0x100000)
        need(len(image) <= size, 'image exceeds allocation')
        m.mem_write(base, image)
        for s in pe.sections:
            n = (max(s.Misc_VirtualSize, s.SizeOfRawData) + PAGE - 1) & -PAGE
            need(n and s.VirtualAddress % PAGE == 0 and s.VirtualAddress + n <= size, 'section extent')
            protection = ((uc.UC_PROT_READ if s.Characteristics & 0x40000000 else 0) |
                          (uc.UC_PROT_WRITE if s.Characteristics & 0x80000000 else 0) |
                          (uc.UC_PROT_EXEC if s.Characteristics & 0x20000000 else 0))
            m.mem_protect(base + s.VirtualAddress, n, protection)
        m.mem_map(STACK, STACK_BYTES, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        m.mem_map(STOP, PAGE, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        sp = STACK + STACK_BYTES - 16
        regs = [getattr(arm, 'UC_ARM_REG_R' + str(n)) for n in range(4, 12)]
        expected = [0x12340000 + i for i in range(len(regs))]
        for reg, value in zip(regs, expected):
            m.reg_write(reg, value)
        m.reg_write(arm.UC_ARM_REG_SP, sp)
        m.reg_write(arm.UC_ARM_REG_LR, STOP | 1)
        m.emu_start(base + es[0].address, STOP, count=2000000)
        need(m.reg_read(arm.UC_ARM_REG_PC) == STOP and m.reg_read(arm.UC_ARM_REG_SP) == sp and
             [m.reg_read(r) for r in regs] == expected, 'Run failed to return with ARM ABI intact')
        address = m.reg_read(arm.UC_ARM_REG_R0)
        need(base <= address < base + size, 'test result outside linked image')
        buf = bytes(m.mem_read(address, min(256, base + size - address)))
        need(0 in buf, 'unterminated result')
        text = buf.split(bytes(1), 1)[0].decode('ascii').rstrip('\r\n')
        need(re.fullmatch(r'PASS [ -~]+', text), 'ARM callback fixture: ' + text)
        return text


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--verify', action='store_true', help='also require equality with the retained receipt')
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-start-handoff-') as temp:
        a, b = Path(temp) / 'a', Path(temp) / 'b'
        a.mkdir(); b.mkdir()
        kit = build(a)
        target = audit(a)
        need(build(b) == kit, 'kit dependencies changed')
        hashes = {}
        for name in PRODUCTS:
            bits = (a / name).read_bytes()
            need(bits == (b / name).read_bytes(), 'outputs differ: ' + name)
            hashes[name] = {'bytes': len(bits), 'sha256': u.sha(bits)}
        result = execute_fixture(a)
        board = u.board(a)
        report = {'wdk': u.VER, 'graphics_header_version': '0x300e', 'verified_kit_inputs': len(kit),
                  'board_ssdt_sha256': board['sha256'], 'stock_kernel': target, 'twice_built': hashes,
                  'fixture_result': result, 'windows_booted': False, 'graphics_stack_registered': False,
                  'hardware_accessed': False, 'source_or_child_count_published_on_success': False}
        if args.verify:
            need(json.loads((HERE / 'receipt.json').read_text()) == report, 'receipt differs: ' + str(report))
        print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()

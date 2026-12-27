#!/usr/bin/python3
"""Run StaReadAddress from the built ARMNT driver with a controlled NDIS registry."""
import argparse
import hashlib
import json
import struct
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

import pefile
from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / 'build/windows-avwifi-15035/wifi-ndis'
FAILURE, ABSENT, NOT_FOUND = 0xc0000001, 0xc0000034, 0xc0000225
INVALID_DATA, ACCESS_DENIED = 0xc0010015, 0xc0000022
FACTORY, INSTANCE = 'MochaFactoryMac', 'NetCfgInstanceId'
GUID = '51a8dd6a-7ae5-4d68-a61e-5667e3819c77'
REGS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
RAM, TRAPS = 0x21000000, 0x24000000
MINIPORT, CONFIG = 0x15984584, 0x19513084
OUTPUT, PARAMETER, TEXT = RAM + 0x1004, RAM + 0x1100, RAM + 0x1200
CANARY = bytes([0xa5]) * 14


def digest(data):
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Value:
    value: str = ''
    status: int = 0
    kind: int = 2  # NdisParameterString
    size: int = None
    maximum: int = None
    null_buffer: bool = False
    null_parameter: bool = False


def execute(image, entry, settings, keys, expected_status, expected_mac, open_status):
    cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    base = image.OPTIONAL_HEADER.ImageBase
    size = (image.OPTIONAL_HEADER.SizeOfImage + 0xfff) & ~0xfff
    cpu.mem_map(base, size)
    cpu.mem_write(base, image.get_memory_mapped_image())
    cpu.mem_map(RAM, 0x10000)
    cpu.mem_map(TRAPS, 0x1000)
    cpu.mem_write(OUTPUT - 4, CANARY)
    imports = {}
    for dll in image.DIRECTORY_ENTRY_IMPORT:
        for symbol in dll.imports:
            address = TRAPS + 8 * (1 + len(imports))
            imports[address] = symbol.name.decode('ascii') if symbol.name else str(symbol.ordinal)
            cpu.mem_write(symbol.address, struct.pack('<I', address | 1))
            cpu.mem_write(address, bytes.fromhex('70 47'))  # bx lr
    sentinel = TRAPS + 0xff0
    cpu.mem_write(sentinel, bytes.fromhex('00 bf'))
    cpu.reg_write(UC_ARM_REG_SP, RAM + 0xf000)
    cpu.reg_write(UC_ARM_REG_LR, sentinel | 1)
    cpu.reg_write(REGS[0], MINIPORT)
    cpu.reg_write(REGS[1], OUTPUT)
    opened, read, closed = [], [], []

    def store(address, value):
        cpu.mem_write(address, struct.pack('<I', value))

    def hook(uc, pc, _size, _data):
        if pc == sentinel:
            uc.emu_stop()
            return
        name = imports[pc]
        a, b, c, d = [uc.reg_read(r) for r in REGS]
        if name == 'NdisOpenConfigurationEx':
            assert bytes(uc.mem_read(a, 12)) == struct.pack('<BBHII', 0xa9, 1, 12, MINIPORT, 0)
            opened.append(True)
            if open_status == 0:
                store(b, CONFIG)
            uc.reg_write(REGS[0], open_status)
        elif name == 'NdisReadConfiguration':
            assert c == CONFIG and struct.unpack('<I', uc.mem_read(uc.reg_read(UC_ARM_REG_SP), 4)) == (2,)
            length, maximum, buf = struct.unpack('<HHI', uc.mem_read(d, 8))
            assert maximum >= length and length % 2 == 0
            key = bytes(uc.mem_read(buf, length)).decode('utf-16le')
            read.append(key)
            v = settings[key]
            store(a, v.status)
            store(b, 0 if v.status or v.null_parameter else PARAMETER)
            if v.status == 0 and not v.null_parameter:
                raw = v.value.encode('utf-16le')
                length = len(raw) if v.size is None else v.size
                maximum = len(raw) if v.maximum is None else v.maximum
                uc.mem_write(TEXT, raw + bytes.fromhex('aa bb'))
                uc.mem_write(PARAMETER, struct.pack('<IHHI', v.kind, length, maximum, 0 if v.null_buffer else TEXT))
        elif name == 'NdisCloseConfiguration':
            assert a == CONFIG
            closed.append(True)
        elif name == 'RtlCompareMemory':
            left, right = uc.mem_read(a, c), uc.mem_read(b, c)
            prefix = next((i for i in range(c) if left[i] != right[i]), c)
            uc.reg_write(REGS[0], prefix)
        else:
            raise ValueError('Unmodeled import in address routine: ' + name)

    cpu.hook_add(UC_HOOK_CODE, hook, begin=TRAPS, end=TRAPS + 0xfff)
    cpu.emu_start(entry | 1, 0, count=100000)
    status = cpu.reg_read(REGS[0])
    actual = bytes(cpu.mem_read(OUTPUT - 4, len(CANARY)))
    expected = bytes.fromhex(expected_mac) if expected_mac else CANARY[4:10]
    assert (cpu.reg_read(UC_ARM_REG_PC), opened, read, closed) == (sentinel, [True], keys, [] if open_status else [True])
    assert (status, actual) == (expected_status, CANARY[:4] + expected + CANARY[-4:]), (hex(status), actual.hex())
    return dict(read=read, close_count=len(closed), status=hex(status), address=expected_mac)


def sections(image):
    return [(s.Name, s.VirtualAddress, s.Misc_VirtualSize, s.get_data()) for s in image.sections]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, help='Execute the signed SYS in this board driver ZIP')
    parser.add_argument('--report', type=Path, default=BUILD/'address-armnt.json')
    args = parser.parse_args()
    unsigned = (BUILD/'MochaWlan.sys').read_bytes()
    meta = json.loads((BUILD/'build.json').read_text())
    assert digest(unsigned) == meta['sha256']
    raw = unsigned
    if args.archive:
        with ZipFile(args.archive) as archive:
            name, = [n for n in archive.namelist() if n.lower().endswith('/mochawlan.sys')]
            raw = archive.read(name)
    pe = pefile.PE(data=raw)
    original = pefile.PE(data=unsigned)
    assert pe.FILE_HEADER.Machine == 0x1c4 and pe.OPTIONAL_HEADER.Magic == 0x10b
    assert pe.OPTIONAL_HEADER.ImageBase == original.OPTIONAL_HEADER.ImageBase
    assert sections(pe) == sections(original)
    if args.archive:
        assert pe.OPTIONAL_HEADER.DATA_DIRECTORY[4].Size > 0
    map_data = (BUILD/'MochaWlan.map').read_bytes()
    rows = [line.split() for line in map_data.splitlines()]
    entry, = [int(row[2], 16) for row in rows if len(row) == 4 and row[1] == b'StaReadAddress' and row[3] == b'address.obj']
    reports = {}

    def check(label, factory, instance, status, mac=None, open_status=0):
        keys = [] if open_status else [FACTORY] if instance is None else [FACTORY, INSTANCE]
        reports[label] = execute(pe, entry, {FACTORY:factory, INSTANCE:instance}, keys, status, mac, open_status)

    for label, value in [('colon','A4:50:46:12:34:56'), ('hyphen','a4-50-46-12-34-56'),
                         ('compact','A45046123456'), ('terminated','A4:50:46:12:34:56'+chr(0))]:
        check('factory_'+label, Value(value), None, 0, 'a45046123456')
    for label, value in [('template','00:90:4c:16:70:01'), ('multicast','01:50:46:12:34:56'),
                         ('zero','000000000000'), ('mixed','a4-50:46-12-34-56'),
                         ('bad_hex','a45046z23456'), ('short','a45046')]:
        check('factory_'+label, Value(value), None, INVALID_DATA)
    check('explicit_access_denied', Value(status=ACCESS_DENIED), None, ACCESS_DENIED)
    check('odd_length', Value('a45046123456', size=23), None, INVALID_DATA)
    check('oversize_length', Value('a45046123456', maximum=4), None, INVALID_DATA)
    check('null_string', Value('a45046123456', null_buffer=True), None, INVALID_DATA)
    check('null_parameter', Value(null_parameter=True), None, INVALID_DATA)
    check('integer_type', Value(kind=0), None, INVALID_DATA)
    for absent, guid in [(ABSENT, GUID), (NOT_FOUND, '{'+GUID.upper()+'}'), (FAILURE, GUID+chr(0))]:
        check('stable_instance_'+hex(absent), Value(status=absent), Value(guid), 0, 'cec50660be35')
    check('different_adapter', Value(status=ABSENT), Value(GUID[:-1]+'6'), 0, 'cec50660bc82')
    check('missing_both', Value(status=ABSENT), Value(status=ABSENT), ABSENT)
    check('malformed_instance', Value(status=ABSENT), Value(GUID.replace('-', 'x')), INVALID_DATA)
    check('nil_instance', Value(status=ABSENT), Value('00000000-0000-0000-0000-000000000000'), INVALID_DATA)
    check('cannot_open', None, None, ACCESS_DENIED, open_status=ACCESS_DENIED)
    result = dict(method='ARMNT Thumb machine code with modeled NDIS configuration imports',
                  unsigned_sha256=digest(unsigned), tested_sys_sha256=digest(raw),
                  map_sha256=digest(map_data), archive=str(args.archive) if args.archive else None,
                  entry_rva=hex(entry-pe.OPTIONAL_HEADER.ImageBase), checks=reports)
    args.report.write_text(json.dumps(result, indent=2) + chr(10))
    print(f'{len(reports)} ARMNT address cases passed for {digest(raw)}')


if __name__ == '__main__':
    main()

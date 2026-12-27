#!/usr/bin/python3 -B
"""Does Windows give a partition a drive letter? Asked of the genuine mountmgr.sys and volmgr.sys of 15035, the parts of them that decide it.

When a volume appears, mountmgr.sys looks whether it wants a letter (0x7120). It says yes, unless the medium cannot be taken out and the volume answers
IOCTL_VOLUME_GET_GPT_ATTRIBUTES with the bit "no letter". That answer comes from volmgr.sys (0xa574), and only for the types basic data and recovery; for
all others it is an error, which counts as yes. So the first version of the driver, with the type of Linux, made Windows give letters to the partitions
of Android and offer to format them (seen on the tablet on 2026-12-27).

Both files come from install.wim of 15035 and lie in build/windows-triad-r7/windows-15035-volumes."""
import hashlib
from pathlib import Path
import struct
import sys

import pefile
from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP

FOLDER = Path(__file__).resolve().parents[3] / 'build/windows-triad-r7/windows-15035-volumes'
FILES = {'mountmgr.sys': '9e2b5f34a28797be79350c229336ba90a629c0b7b7953255c55aec8b774464c6', 'volmgr.sys': 'cf252fd858b21f3bd7d58a78d8f2bfc5bbe073339b8cffd8cc2d50ce54d78abe'}
IMPORTS, STOP, STACK, HEAP = 0x500000, 0x5ff000, 0x700000, 0x800000
ARGUMENTS = UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3
GPT_ATTRIBUTES, PARTITION, DISK_ATTRIBUTES = 0x560038, 0x70048, 0x700e8


class Image:
    """One driver, of which single functions are called. instead: what happens at an import or at an address of the driver."""
    def __init__(self, name, instead):
        data = (FOLDER / name).read_bytes(); assert hashlib.sha256(data).hexdigest() == FILES[name], f'{name} is another one'
        pe = pefile.PE(data=data); self.base = pe.OPTIONAL_HEADER.ImageBase; u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB); self.instead = {}
        u.mem_map(self.base, 0x40000); u.mem_write(self.base, pe.get_memory_mapped_image())
        for at in (IMPORTS, STOP, STACK, HEAP): u.mem_map(at, 0x10000 if at != STOP else 0x1000)
        for i, f in enumerate(f for e in pe.DIRECTORY_ENTRY_IMPORT for f in e.imports):
            u.mem_write(f.address, struct.pack('<I', IMPORTS + 4 * i | 1)); self.instead[IMPORTS + 4 * i] = instead.get((f.name or b'').decode(), lambda *a, n=f.name: sys.exit(f'{name} calls {n}'))
        self.instead.update({self.base + at: f for at, f in instead.items() if isinstance(at, int)}); u.hook_add(UC_HOOK_CODE, self.step); self.error = None

    def step(self, u, at, size, _):
        f = self.instead.get(at)
        if not f: return
        sp = u.reg_read(UC_ARM_REG_SP)
        try: answer = f(*(u.reg_read(r) for r in ARGUMENTS), *struct.unpack('<4I', u.mem_read(sp, 16)))
        except BaseException as e: self.error = e; u.emu_stop(); return
        u.reg_write(UC_ARM_REG_R0, answer or 0); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def call(self, at, *arguments):
        u, sp = self.u, STACK + 0xf000; u.mem_write(sp, struct.pack(f'<{len(arguments[4:])}I', *arguments[4:]))
        for r, v in zip(ARGUMENTS, arguments): u.reg_write(r, v)
        u.reg_write(UC_ARM_REG_SP, sp); u.reg_write(UC_ARM_REG_LR, STOP | 1); u.emu_start(self.base + at | 1, STOP, count=20000)
        if self.error: raise self.error
        assert u.reg_read(UC_ARM_REG_PC) == STOP, 'it does not come back'; return u.reg_read(UC_ARM_REG_R0)

    def put(self, at, data): self.u.mem_write(at, data)
    def get(self, at, n=4): return int.from_bytes(self.u.mem_read(at, n), 'little')


def attributes(kind, flags, ident=bytes(range(16)), mini=0):
    """What volmgr.sys says about a partition: status and flags. mini: a byte of the volume manager that changes the answer for recovery partitions."""
    volume, whole, device, irp, now, out, below = (HEAP + 0x400 * i for i in range(7))
    def ask(_, code, __, ___, answer, room, *____):
        data = {PARTITION: struct.pack('<IIQQII16s16sQ72x', 1, 0, 1 << 20, 1 << 26, 3, 0, kind, ident, flags), DISK_ATTRIBUTES: struct.pack('<QQ', 0x10, flags)}[code]
        assert len(data) == room, f'{code:#x} with {room} bytes'; v.put(answer, data)
    v = Image('volmgr.sys', {0x2008: ask}); v.put(volume, struct.pack('<II', device, whole)); v.put(volume + 0xdc, struct.pack('<I', below)); v.put(whole + 0x98, bytes((mini, 0)))
    v.put(irp + 0xc, struct.pack('<I', out)); v.put(irp + 0x60, struct.pack('<I', now)); v.put(now + 4, struct.pack('<II', 8, 8)); return v.call(0xa574, volume, irp), v.get(out, 8)


def wanted(kind, flags, removable=False, mini=0):
    """Whether mountmgr.sys wants a letter for this partition. kind: its type as in the table; removable: the medium can be taken out."""
    file, device, takes_out, letter = (HEAP + 0x400 * i for i in range(4)); asked = []
    def opened(_, __, file_at, device_at, *___): m.put(file_at, struct.pack('<I', file)); m.put(device_at, struct.pack('<I', device))
    def ask(_, code, __, ___, answer, room, *____):
        assert (code, room) == (GPT_ATTRIBUTES, 8), f'{code:#x}'; asked.append(code); status, value = attributes(kind, flags, mini=mini)
        if not status: m.put(answer, struct.pack('<Q', value))
        return status
    m = Image('mountmgr.sys', {'IoGetDeviceObjectPointer': opened, 'IoGetAttachedDeviceReference': lambda d, *_: d, 'ObfDereferenceObject': lambda *_: 0, 0x81d0: ask})
    m.put(file + 4, struct.pack('<I', device)); m.put(device + 0x20, struct.pack('<I', removable)); m.put(letter, b'\xee'); assert m.call(0x7120, 0, HEAP + 0x2000, 0, 0, takes_out, letter, 0, 0, 0) == 0, 'mountmgr.sys fails'
    assert m.get(takes_out, 1) == removable and bool(asked) != removable; answer = m.get(letter, 1); assert answer in (0, 1); return bool(answer)

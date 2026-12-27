"""Does Windows keep a driver whose own service has no device? Microsoft's kernel of build 15035 answers itself: the part of it that
runs right after a successful DriverEntry (IopLoadDriver, and the exported IoRegisterDriverReinitialization) runs here on a small
driver object. The kernel is taken from the installation image on this computer and only run here; nothing of it is kept.

Version 2 of this driver was registered with dxgkrnl on the tablet and never heard of a device (2026-12-27): this is why.
"""
import hashlib
import struct

import pefile
import unicorn as uc
from unicorn import arm_const as A

KERNEL = '4d543dcdce34d2dbc110e7d9e3c579d19574b2c68bdc75a205df3c9e0f8756d1'       # SHA-256 of ntoskrnl.exe
ENTERED, KEPT, UNLOADED, FAILED = 0x34afc4, 0x34affa, 0x3caeee, 0x34b0d6        # places in IopLoadDriver
LEGACY, DEVICES = 0x389228, 0x345bb8                            # "is it one of the old kind?", "has its service a device?"
REFERENCE, POOL, INSERT = 0x5f8f8, 0x1fd000, 0xe5df4            # what IoRegisterDriverReinitialization calls
DRIVER, EXTENSION, STACK, ROOM, STOP = 0x10000000, 0x10000100, 0x10010000, 0x10004000, 0x10005000
FLAGS = 8                                                       # in the driver object


class Kernel:
    def __init__(self, path):
        data = path.read_bytes()
        self.hash = hashlib.sha256(data).hexdigest()
        pe = pefile.PE(data=data)
        self.base = pe.OPTIONAL_HEADER.ImageBase
        self.exports = {e.name.decode(): e.address & ~1 for e in pe.DIRECTORY_ENTRY_EXPORT.symbols if e.name}
        self.u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        self.u.ctl_set_cpu_model(A.UC_CPU_ARM_CORTEX_A15)
        image = bytes(pe.get_memory_mapped_image())
        self.u.mem_map(self.base, -(-len(image) // 4096) * 4096)
        self.u.mem_write(self.base, image)
        self.u.mem_map(DRIVER, 0x20000)
        self.answers, self.seen, self.end = {}, [], None
        self.u.hook_add(uc.UC_HOOK_CODE, self.at)

    def at(self, u, address, size, _):
        rva = address - self.base
        if rva in (KEPT, UNLOADED, FAILED) or address == STOP:
            self.end = rva
            u.emu_stop()
        elif rva in self.answers:                               # another part of the kernel: only its answer counts here
            self.seen.append(rva)
            u.reg_write(A.UC_ARM_REG_R0, self.answers[rva])
            u.reg_write(A.UC_ARM_REG_PC, u.reg_read(A.UC_ARM_REG_LR))

    def run(self, rva, **registers):
        self.end = None
        self.u.reg_write(A.UC_ARM_REG_SP, STACK)
        self.u.reg_write(A.UC_ARM_REG_LR, STOP | 1)
        for name, value in registers.items():
            self.u.reg_write(getattr(A, 'UC_ARM_REG_' + name.upper()), value)
        self.u.emu_start(self.base + rva | 1, 0, count=2000)
        return self.end

    def flags(self):
        return struct.unpack('<I', self.u.mem_read(DRIVER + FLAGS, 4))[0]

    def kept(self, asks_to_stay, has_device):
        """A driver with AddDevice, as every driver of dxgkrnl's, has said yes in DriverEntry. Does it stay?"""
        self.u.mem_write(DRIVER, b'\0' * 0x200)
        self.u.mem_write(DRIVER, struct.pack('<HH', 4, 0xa8))
        self.u.mem_write(DRIVER + 0x18, struct.pack('<I', EXTENSION))
        self.u.mem_write(DRIVER + 0x34, struct.pack('<I', STOP | 1))            # DriverUnload
        self.u.mem_write(EXTENSION, struct.pack('<II', DRIVER, STOP | 1))       # AddDevice
        self.u.mem_write(STACK, b'\0' * 0x100)
        self.u.mem_write(STACK + 0x2c, struct.pack('<I', ROOM))                 # the name of the service
        self.answers, self.seen = {REFERENCE: 0, POOL: ROOM, INSERT: 0}, []
        if asks_to_stay:
            self.run(self.exports['IoRegisterDriverReinitialization'], r0=DRIVER, r1=STOP | 1, r2=0)
            if self.end != STOP - self.base or self.seen != [REFERENCE, POOL, INSERT]:
                raise SystemExit(f'FAIL: IoRegisterDriverReinitialization: {self.seen}')
        # the names in the way out that do not matter: the log of the loading, and the removal of "Enum" that found nothing
        self.answers = {DEVICES: int(has_device), 0x38b4c4: 0, 0x356c10: 0, 0x3458f0: 0}
        self.seen = []
        end = self.run(ENTERED, r4=0, r5=DRIVER, r7=0, r8=0, r9=0xc000010e, r10=0xc0000365)
        if end not in (KEPT, UNLOADED) or DEVICES not in self.seen:
            raise SystemExit(f'FAIL: the kernel goes another way: {end and hex(end)}, {[hex(x) for x in self.seen]}')
        return end == KEPT


def check(path):
    k = Kernel(path)
    if k.hash != KERNEL:
        raise SystemExit(f'FAIL: another kernel than the one whose places are known here: {k.hash}')
    said = {f'{"asks to stay" if a else "does not ask"}, {"a device" if d else "no device"}': 'stays' if k.kept(a, d) else 'is unloaded'
            for a in (0, 1) for d in (0, 1)}
    wanted = {'does not ask, no device': 'is unloaded', 'does not ask, a device': 'stays', 'asks to stay, no device': 'stays',
              'asks to stay, a device': 'stays'}
    if said != wanted:
        raise SystemExit(f'FAIL: {said}')
    return dict(kernel=k.hash, driver=said)

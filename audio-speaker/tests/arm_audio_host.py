"""Load the delivered PE at its preferred base. Only the Windows/HAL boundary is stubbed."""
from collections import Counter
from hashlib import sha256
import struct

import pefile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE, UC_HOOK_BLOCK
from unicorn.arm_const import (UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC, UC_ARM_REG_LR,
                               UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3)
from speaker_model import Tegra, REGIONS, DMA_BUS, MMIO_TRANSLATION, EOC, GLOBAL, CHANNEL

PE_HASH = 'b501a517850c0210c6cdfb81f52f3c519bbc5fb65d1abd235af940717ce8c253'
MAP_HASH = '6759bec3cf6f4a93ab7ca84c7e1ffb8de6660fd4a2f2743ad129bcd1405adcdb'
STUB, HEAP, STACK, COMMON, WINDOWS_MMIO = 0x01000000, 0x02000000, 0x03000000, 0x04000000, 0x40000000
RETURN = STUB + 0xf00
ARG = [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3]
WATCH = ('GsDriverEntry', '__security_init_cookie', 'DriverEntry', '?AddDevice@@', '?StartDevice@@', 'MochaBoardOpen', 'MapResources',
         '?GetDescription@Wave@@', '?WaveIntersection@@', '?NewStream@Wave@@', '?QueryInterface@Stream@@', '?AllocateBufferWithNotification@Stream@@',
         'MochaBoardAlloc', '?SetState@Stream@@', '?State@Adapter@@', 'MochaBoardState',
         'MochaSocOn', 'MochaCodecOn', 'StartEngine', 'VerifyProgress', 'MochaAmpsMute',
         'DmaInterrupt', 'PeriodDpc', '?PeriodElapsed@Stream@@', '?GetPosition@Stream@@',
         'MochaBoardPosition', 'PauseEngine', 'StopEngine', 'MochaCodecOff', 'MochaBoardClose')


class ArmAudio:
    def __init__(self, image, linkmap, scenario):
        assert sha256(image).hexdigest() == PE_HASH, 'changed PE; select and verify matching binary and map'
        assert sha256(linkmap).hexdigest() == MAP_HASH, 'changed map'
        pe = pefile.PE(data=image)
        assert pe.FILE_HEADER.Machine == 0x1c4
        self.symbols = {}
        for line in linkmap.decode().splitlines():
            cols = line.split()
            if len(cols) >= 3 and cols[0][:5] in ('0001:', '0002:', '0003:', '0005:') and len(cols[2]) == 8 and cols[2].isalnum():
                self.symbols[cols[1]] = int(cols[2], 16)
        self.uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.uc.reg_write(UC_ARM_REG_C1_C0_2, self.uc.reg_read(UC_ARM_REG_C1_C0_2) | 0xf << 20)
        self.uc.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
        base = pe.OPTIONAL_HEADER.ImageBase
        self.uc.mem_map(base, pe.OPTIONAL_HEADER.SizeOfImage)
        self.uc.mem_write(base, pe.get_memory_mapped_image())
        self.entry = base + pe.OPTIONAL_HEADER.AddressOfEntryPoint
        assert self.entry == self.sym('GsDriverEntry') | 1
        # Model the native loader writing a non-default cookie into the PE's load-config data.
        self.put(pe.DIRECTORY_ENTRY_LOAD_CONFIG.struct.SecurityCookie, 0x15035a32)
        for start, length in ((STUB, 0x1000), (HEAP, 0x10000), (STACK, 0x10000), (COMMON, 0x10000)):
            self.uc.mem_map(start, length)
        self.heap = HEAP
        self.stubs, self.pools, self.methods, self.ports = {}, {}, {}, {}
        self.mapped, self.open_mutex, self.locks = set(), set(), []
        self.bus_event, self.irq, self.notification = (self.alloc(32) for _ in range(3))
        self.resource_obj, self.fdo, self.pdo, self.irp = (self.alloc(128) for _ in range(4))
        self.adapter, self.ops, self.extension = self.alloc(16), self.alloc(32), self.alloc(512)
        self.put(self.fdo + 0x28, self.extension)
        self.put(self.adapter + 4, self.ops)
        self.dpc = self.isr = None
        self.queued = self.common = self.mdl = self.signals = self.irql = 0
        self.held_bus = self.bus_releases = self.irq_count = self.dpc_count = 0
        self.delays = []
        self.hits = Counter()
        self.hw = Tegra(scenario, self.dma_read)
        for idx, (_, size) in enumerate(REGIONS):
            address = WINDOWS_MMIO + idx * 0x1000
            self.uc.mmio_map(address, 0x1000, self.mmio_read, (idx, size), self.mmio_write, (idx, size))
        for dll in pe.DIRECTORY_ENTRY_IMPORT:
            for ent in dll.imports:
                self.put(ent.address, self.stub(ent.name.decode()))
        for offset, name in ((4, 'PutDmaAdapter'), (8, 'AllocateCommonBuffer'), (12, 'FreeCommonBuffer')):
            self.put(self.ops + offset, self.stub(name))
        table = self.alloc(64)
        self.put(self.resource_obj, table)
        self.put(table + 0x24, self.stub('TranslatedList'))
        self.put(table + 0x28, self.stub('UntranslatedList'))
        self.port_table = self.alloc(32)
        self.put(self.port_table + 8, self.stub('PortRelease'))
        # PortCls takes a COM reference on Init. Tail of this modeled Windows method
        # calls the guest miniport's actual AddRef vtable slot and returns NTSTATUS 0.
        self.put(self.port_table + 12, self.stub('PortInit', bytes.fromhex('10b5184603685b689847002010bd')))
        self.uc.hook_add(UC_HOOK_CODE, self.external, begin=STUB, end=STUB + 0xeff)
        self.watch = {self.sym(name): name for name in WATCH}
        self.uc.hook_add(UC_HOOK_BLOCK, self.block, begin=base+0x1000, end=base+pe.OPTIONAL_HEADER.SizeOfImage-1)
        self.raw = self.resource_list(False, scenario)
        self.translated = self.resource_list(True, scenario)

    def sym(self, name):
        if name in self.symbols:
            return self.symbols[name]
        found = [v for k, v in self.symbols.items() if k.startswith(name)]
        assert len(found) == 1, ('map symbol', name, found)
        return found[0]

    def block(self, uc, address, size, unused):
        if address in self.watch:
            self.hits[self.watch[address]] += 1

    def mmio_read(self, uc, off, width, slot):
        idx, size = slot
        assert idx in self.mapped and width == 4 and off % 4 == 0 and off < size
        return self.hw.read(idx, off)

    def mmio_write(self, uc, off, width, value, slot):
        idx, size = slot
        assert idx in self.mapped and width == 4 and off % 4 == 0 and off < size
        self.hw.write(idx, off, value)

    def dma_read(self, bus_address, length):
        off = bus_address - DMA_BUS
        assert self.common and 0 <= off <= self.common - length, 'outside HAL common buffer'
        return bytes(self.uc.mem_read(COMMON + off, length))

    def alloc(self, size):
        p = self.heap
        self.heap += (size + 7) & ~7
        assert self.heap <= HEAP + 0x10000
        return p

    def get(self, p, n=4):
        return int.from_bytes(self.uc.mem_read(p, n), 'little')

    def put(self, p, value, n=4):
        self.uc.mem_write(p, value.to_bytes(n, 'little'))

    def wide(self, p):
        n = 0
        while self.get(p + n, 2):
            n += 2
            assert n < 256
        return bytes(self.uc.mem_read(p, n)).decode('utf-16le')

    def stub(self, name, code=b'\x70\x47'):
        p = STUB + 16 * len(self.stubs)
        assert p < RETURN
        self.stubs[p] = name
        self.uc.mem_write(p, code)
        return p | 1

    def resource_list(self, translated, scenario):
        # Two independent Windows CM_RESOURCE_LISTs with shuffled resource ordering.
        irq = 0x51 if translated else (137 if scenario == 'bad_irq' else 136)
        level = 3 if translated else irq
        desc = [struct.pack('<BBHIII', 2, 1, 0, level, irq, 1)]
        for index in (9, 11, 3, 1, 12, 4, 5, 0, 10, 2, 6, 8, 7):
            base, size = REGIONS[index]
            desc.append(struct.pack('<BBHQI', 3, 1, 0, base + (MMIO_TRANSLATION if translated else 0), size))
        data = struct.pack('<IIIHHI', 1, 0, 0, 1, 1, len(desc)) + b''.join(desc)
        p = self.alloc(len(data)); self.uc.mem_write(p, data)
        return p

    def external(self, uc, address, size, unused):
        name = self.stubs.get(address)
        if name is None:  # remaining instructions of PortInit
            return
        a, b, c, d = [uc.reg_read(r) for r in ARG]
        sp = uc.reg_read(UC_ARM_REG_SP)
        result = 0
        if name == 'PcInitializeAdapterDriver':
            self.add_device = c
        elif name == 'PcAddAdapterDevice':
            assert b == self.pdo and d == 2
            self.start_device = c
        elif name in ('TranslatedList', 'UntranslatedList'):
            assert a == self.resource_obj
            result = self.translated if name == 'TranslatedList' else self.raw
        elif name == 'PcNewPort':
            result_obj = self.alloc(16); self.put(result_obj, self.port_table); self.put(a, result_obj)
        elif name == 'PortInit':
            assert b == self.fdo and c == self.irp and self.get(sp+4) == self.resource_obj
            self.methods[a] = d
            return
        elif name == 'PcRegisterSubdevice':
            self.ports[self.wide(b)] = c
        elif name == 'PcRegisterPhysicalConnection':
            assert (a, b, c, d, self.get(sp)) == (self.fdo, self.ports['Wave'], 1, self.ports['Topology'], 0)
        elif name == 'PcRegisterAdapterPowerManagement':
            self.power_adapter = a
        elif name == 'ExAllocatePoolWithTag':
            result = self.alloc(b); self.pools[result] = c
        elif name == 'ExFreePoolWithTag':
            assert self.pools.pop(a) == b
        elif name == 'RtlInitUnicodeString':
            n = len(self.wide(b).encode('utf-16le')); self.uc.mem_write(a, struct.pack('<HHI', n, n+2, b))
        elif name == 'IoCreateSynchronizationEvent':
            assert self.wide(self.get(a+4)) == r'\BaseNamedObjects\MochaI2C1BusV1'
            self.put(b, self.bus_event); result = self.bus_event
        elif name == 'IoGetDeviceAttachmentBaseRef':
            assert a == self.fdo
            result = self.pdo
        elif name == 'IoGetDmaAdapter':
            assert a == self.pdo and self.get(b) == 2 and self.get(b+4, 1) and self.get(b+8, 1)
            assert self.get(b+0x20) == 1024*1024
            result = self.adapter; self.put(c, 1)
        elif name == 'IoConnectInterruptEx':
            assert self.get(a) == 2 and self.get(a+4) == self.pdo
            self.isr = (self.get(a+12), self.get(a+16)); self.put(self.get(a+8), self.irq)
            assert self.isr[0] == self.sym('DmaInterrupt') | 1
        elif name == 'IoDisconnectInterruptEx':
            assert self.get(a+4) == self.irq
            self.isr = None
        elif name == 'MmMapIoSpace':
            idx = REGIONS.index((a - MMIO_TRANSLATION, c)); assert not b and not d and idx not in self.mapped
            self.mapped.add(idx); result = WINDOWS_MMIO + idx * 0x1000
        elif name == 'MmUnmapIoSpace':
            idx = (a - WINDOWS_MMIO) // 0x1000; assert b == REGIONS[idx][1]
            self.mapped.remove(idx)
        elif name == 'AllocateCommonBuffer':
            assert a == self.adapter and not self.common and not d and b <= 0x10000 and b % 4096 == 0
            self.common = b; self.put(c, DMA_BUS, 8); result = COMMON
        elif name == 'FreeCommonBuffer':
            assert (a,b,c,d,self.get(sp),self.get(sp+4)) == (self.adapter,self.common,DMA_BUS,0,COMMON,0)
            self.common = 0
        elif name == 'IoAllocateMdl':
            assert a == COMMON and b <= self.common and not self.mdl
            self.mdl = result = self.alloc(48); self.put(result+16, a); self.put(result+20, b)
        elif name == 'IoFreeMdl':
            assert self.mdl == a
            self.mdl = 0
        elif name == 'KeInitializeDpc':
            self.dpc = a, b, c
            assert b == self.sym('PeriodDpc') | 1
        elif name in ('KeInsertQueueDpc', 'KeRemoveQueueDpc'):
            assert a == self.dpc[0]
            result = (not self.queued) if name == 'KeInsertQueueDpc' else self.queued
            self.queued = name == 'KeInsertQueueDpc'
        elif name == 'KeWaitForSingleObject':
            assert self.irql == 0
            if a == self.bus_event:
                assert not self.hw.bus_owned
                if self.hw.scenario == 'bus_owned':
                    result = 0x102  # STATUS_TIMEOUT on named event
                else:
                    self.hw.bus_owned = True; self.held_bus += 1
            else:
                assert a not in self.open_mutex
                self.open_mutex.add(a)
        elif name == 'KeReleaseMutex':
            self.open_mutex.remove(a)
        elif name == 'KeSetEvent':
            if a == self.bus_event:
                assert self.hw.bus_owned
                self.hw.bus_owned = False; self.bus_releases += 1
            else:
                assert a == self.notification and self.irql == 2
                self.signals += 1
        elif name in ('KeAcquireInterruptSpinLock', 'KeAcquireSpinLockRaiseToDpc'):
            assert a not in [lock for lock, _ in self.locks]
            self.locks.append((a, self.irql)); result = self.irql
            self.irql = 3 if name == 'KeAcquireInterruptSpinLock' else 2
        elif name in ('KeReleaseInterruptSpinLock', 'KeReleaseSpinLock'):
            assert self.locks.pop() == (a, b)
            self.irql = b
        elif name == 'KeDelayExecutionThread':
            assert self.irql == 0
            interval = int.from_bytes(self.uc.mem_read(c,8), 'little', signed=True)
            assert interval < 0 and interval % 10000 == 0
            ms = -interval // 10000
            self.delays.append(ms); self.hw.clock(ms * 48)
        elif name == 'RtlCompareMemory':
            x, y = bytes(uc.mem_read(a,c)), bytes(uc.mem_read(b,c))
            result = next((i for i, (v,w) in enumerate(zip(x,y)) if v != w), c)
        elif name not in ('PortRelease', 'KeInitializeMutex', 'KeInitializeSpinLock', 'KeFlushQueuedDpcs',
                          'KeStallExecutionProcessor', 'MmBuildMdlForNonPagedPool', 'ObfDereferenceObject',
                          'PutDmaAdapter', 'ZwClose'):
            raise AssertionError('unhandled import ' + name)
        uc.reg_write(UC_ARM_REG_R0, int(result))

    def call(self, target, *args):
        address = self.sym(target) if isinstance(target, str) else target
        sp = STACK + 0xf000
        for i, value in enumerate(args):
            if i < 4:
                self.uc.reg_write(ARG[i], value)
            else:
                self.put(sp + 4*(i-4), value)
        self.uc.reg_write(UC_ARM_REG_SP, sp); self.uc.reg_write(UC_ARM_REG_LR, RETURN | 1)
        try:
            self.uc.emu_start(address | 1, RETURN, count=4000000)
            assert self.uc.reg_read(UC_ARM_REG_PC) == RETURN, 'instruction budget exhausted'
        except Exception as error:
            raise RuntimeError(f'calling {target} PC={self.uc.reg_read(UC_ARM_REG_PC):#010x}') from error
        return self.uc.reg_read(UC_ARM_REG_R0)

    def deliver(self):
        if self.hw.eoc and self.hw.r[GLOBAL][0x1c] & 1 and self.hw.r[CHANNEL][0] & EOC:
            assert self.irql == 0 and self.isr
            self.irql = 3
            assert self.call(self.isr[0], self.irq, self.isr[1]) == 1
            assert not self.hw.eoc
            self.irql = 0; self.irq_count += 1
        if self.queued:
            self.queued = False; self.irql = 2
            dpc, func, ctx = self.dpc
            self.call(func, dpc, ctx, 0, 0)
            self.irql = 0; self.dpc_count += 1

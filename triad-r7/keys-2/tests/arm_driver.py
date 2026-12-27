"""Runs the linked ARM driver. Its code is executed as it is; the kernel, the framework and VHF are modelled here, the hardware and the
firmware in model.c and firmware.c. Works with the driver of release 0.2.1.0 too, to compare."""
import ctypes
import glob
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile

if sys.flags.isolated: sys.path += glob.glob('<home>/.local/lib/python3*/site-packages')
import pefile
from unicorn import Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / 'touch-platform'), str(ROOT / 'touch/vhf')]
from stage_kmdf import CACHE, HEADERS

NO_CHIP, S7040, S7040_NO_KEYS, MXT_1664T, MXT_1664T_KEYS_OFF, MXT_1664T_NO_KEYS, MXT_1066T, MXT_1066T_HID = range(8)
NAK, SILENT, DRIVER_ONLY, LOST = 1, 2, 4, 8
POWER, LOUDER, QUIETER = 1, 2, 4                 # model_buttons()
STUB, HEAP, STACK, IO = 0x01000000, 0x02000000, 0x03000000, 0x40000000
RETURN = STUB + 0x1f00
R = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
FIRMWARE_GUID = struct.pack('<IHH8B', 0x885735a1, 0xb302, 0x48d0, 0x89, 0x20, 0x4d, 0x4f, 0x43, 0x48, 0x54, 0x50)
NT_OF_EFI = {0: 0, 2: 0xc000000d, 5: 0xc0000023, 6: 0xc00000a3, 7: 0xc0000185, 14: 0xc0000100}      # the HAL of 15035, see target_15035.py
WDF = {n: int(i) for n, i in re.findall(r'^\s*(Wdf\w+)TableIndex\s*=\s*(\d+)', (CACHE / HEADERS / 'wdffuncenum.h').read_text(errors='replace'), re.M)}


def need(condition, message):
    if not condition: raise AssertionError(message)


def compile_model(folder, extra=()):
    out = Path(folder) / 'model.so'
    subprocess.run(['gcc', '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC', '-DMOCHA_TOUCH_HOST_TEST',
                    *['-I' + str(ROOT / p) for p in ('touch-efi/overlay', 'touch-efi/tests/stubs', 'touch-platform', 'touch/tests/include')], '-I' + str(HERE),
                    HERE / 'model.c', HERE / 'firmware.c', ROOT / 'touch-efi/overlay/mocha_touch.c', ROOT / 'touch/mocha_touch_decoder.c',
                    ROOT / 'touch-platform/mocha_touch_packet.c', *extra, '-o', out], check=True)
    return out


def map_symbols(text):
    return {n: int(a, 16) for n, a in re.findall(r'^ [\da-f]{4}:[\da-f]{8}\s+(\S+)\s+([\da-f]{8})\b', text, re.M | re.I)}


class Driver:
    def __init__(self, image, mapping, model, chip=S7040, firmware=True, refuse=()):
        """refuse: things that Windows does not give: 'keys' (the second HID device), 'display' (word of its display), 'map', 'map lights' (only the registers of the key lights), 'event',
        'registry', 'submit' (from the start)."""
        self.refuse = set(refuse)
        fd, name = tempfile.mkstemp(suffix='.so'); os.close(fd)         # an instance of its own: the firmware keeps state
        shutil.copyfile(model, name)
        self.m = ctypes.CDLL(name); os.unlink(name)
        self.m.model_fault.restype = ctypes.c_char_p; self.m.model_now.restype = ctypes.c_uint64
        self.m.model_start(chip)
        self.firmware = firmware
        if firmware: self.m.mocha_touch_init()
        self.pe = pe = pefile.PE(data=image)
        self.symbols = map_symbols(mapping)
        self.new = 'mocha_keys_step' in self.symbols
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.reg_write(UC_ARM_REG_C1_C0_2, uc.reg_read(UC_ARM_REG_C1_C0_2) | 0xf << 20)
        uc.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
        self.base = pe.OPTIONAL_HEADER.ImageBase
        uc.mem_map(self.base, (pe.OPTIONAL_HEADER.SizeOfImage + 0xfff) & ~0xfff)
        uc.mem_write(self.base, pe.get_memory_mapped_image())
        for start, size in ((STUB, 0x2000), (HEAP, 0x40000), (STACK, 0x4000)): uc.mem_map(start, size)
        self.next, self.stubs, self.stack_low = HEAP, {}, STACK + 0x4000
        self.put(pe.DIRECTORY_ENTRY_LOAD_CONFIG.struct.SecurityCookie, 0x15035a32)
        self.table, self.globals = self.alloc(4 * len(WDF)), self.alloc(64)
        for d in pe.DIRECTORY_ENTRY_IMPORT:
            for i in d.imports: self.put(i.address, self.stub(i.name.decode()))
        for n, i in WDF.items(): self.put(self.table + 4 * i, self.stub(n) if hasattr(self, n) else self.stub('unmodelled:' + n))
        uc.hook_add(UC_HOOK_CODE, self.call_out, begin=STUB, end=STUB + 0x1eff)
        for n in ('VhfCreate', 'VhfStart', 'VhfDelete', 'VhfReadReportSubmit', 'VhfAsyncOperationComplete'):    # statically linked from vhfkm.lib
            if n in self.symbols:
                a = self.symbols[n]
                uc.mem_write(a, b'\x70\x47'); self.stubs[a] = n
                uc.hook_add(UC_HOOK_CODE, self.call_out, begin=a, end=a)
        self.windows, self.mapped, self.handles, self.vhf, self.reports, self.registry, self.registry_writes = {}, {}, {}, [], [], {}, 0
        self.locked = self.spin = 0
        self.event, self.event_free, self.event_handle = None, True, None
        self.callback = None; self.first_display = 1
        self.timer_due = None; self.timer_running = False
        self.context = None
        self.error = None
        self.ticks = self.slow = self.looks = 0
        self.asked = []

    # memory and calls
    def alloc(self, n, data=b''):
        p = self.next; self.next += (max(n, len(data), 1) + 15) & ~15
        need(self.next <= HEAP + 0x40000, 'model heap')
        if data: self.uc.mem_write(p, data)
        return p

    def get(self, p, n=4): return int.from_bytes(self.uc.mem_read(p, n), 'little')
    def put(self, p, v, n=4): self.uc.mem_write(p, (v & (1 << 8 * n) - 1).to_bytes(n, 'little'))
    def text(self, us): return bytes(self.uc.mem_read(self.get(us + 4), self.get(us, 2))).decode('utf-16le')

    def stub(self, name):
        for a, n in self.stubs.items():
            if n == name: return a | 1
        p = STUB + 4 * len(self.stubs); need(p < STUB + 0x1f00, 'too many stubs')
        self.uc.mem_write(p, b'\x70\x47'); self.stubs[p] = name
        return p | 1

    def arg(self, i): return self.uc.reg_read(R[i]) if i < 4 else self.get(self.uc.reg_read(UC_ARM_REG_SP) + 4 * (i - 4))

    def call_out(self, uc, address, size, unused):
        try:
            name = self.stubs[address]
            self.stack_low = min(self.stack_low, uc.reg_read(UC_ARM_REG_SP))
            if name.startswith('Wdf') and not name.startswith('WdfVersion'): need(self.arg(0) == self.globals, name + ': wrong globals')
            method = getattr(self, name, None)
            need(method, 'not modelled: ' + name)
            result = method()
            if result is not None: uc.reg_write(UC_ARM_REG_R0, result & 0xffffffff)
        except Exception as e:
            self.error = self.error or e
            uc.emu_stop()

    def call(self, address, *args):
        uc = self.uc
        sp = STACK + 0x3f00
        for i, a in enumerate(args[:4]): uc.reg_write(R[i], a)
        for i, a in enumerate(args[4:]): self.put(sp + 4 * i, a)
        uc.reg_write(UC_ARM_REG_SP, sp); uc.reg_write(UC_ARM_REG_LR, RETURN | 1)
        self.m.model_driver(1)
        try: uc.emu_start(address | 1, RETURN, count=60_000_000)
        except UcError as e:
            raise self.error or AssertionError(f'{e} at {uc.reg_read(UC_ARM_REG_PC):#x}, from {uc.reg_read(UC_ARM_REG_LR):#x}')
        self.m.model_driver(0)
        if self.error: raise self.error
        need(uc.reg_read(UC_ARM_REG_PC) == RETURN and uc.reg_read(UC_ARM_REG_SP) == sp, f'did not return: {uc.reg_read(UC_ARM_REG_PC):#x}')
        need(not self.locked and not self.spin, 'a lock is still held')
        fault = self.m.model_fault().decode(); need(not fault, fault)
        return uc.reg_read(UC_ARM_REG_R0)

    # kernel
    def ZwClose(self): need(self.arg(0) == self.event_handle, 'wrong handle'); self.event_handle = None; self.event = None; return 0
    def KeDelayExecutionThread(self): self.m.model_advance(-self.signed64(self.get(self.arg(2), 8)) // 10); return 0
    def KeStallExecutionProcessor(self): need(self.arg(0) <= 50, 'long stall'); self.m.model_advance(self.arg(0))
    def KeQueryInterruptTime(self):
        t = self.m.model_now() * 10; self.uc.reg_write(UC_ARM_REG_R1, t >> 32); return t & 0xffffffff

    preempt = None      # (after every so many looks at the clock or at a register, microseconds): another thread runs in between

    def step(self):
        self.looks += 1
        if self.preempt and self.looks % self.preempt[0] == 0: self.m.model_advance(self.preempt[1])

    def KeQueryPerformanceCounter(self):        # returns through a hidden pointer; 12 MHz as on the board
        self.m.model_advance(1)
        self.put(self.arg(0), self.m.model_now() * 12, 8)
        if self.arg(1): self.put(self.arg(1), 12_000_000, 8)
        self.step()

    def RtlCopyUnicodeString(self):
        d, s = self.arg(0), self.arg(1); n = min(self.get(s, 2), self.get(d + 2, 2))
        self.put(d, n, 2); self.uc.mem_write(self.get(d + 4), bytes(self.uc.mem_read(self.get(s + 4), n)))

    def RtlInitUnicodeString(self):
        n = 0
        while self.get(self.arg(1) + n, 2): n += 2
        self.put(self.arg(0), n, 2); self.put(self.arg(0) + 2, n + 2, 2); self.put(self.arg(0) + 4, self.arg(1))

    def IoCreateSynchronizationEvent(self):
        need(self.text(self.arg(0)) == r'\BaseNamedObjects\MochaI2C1BusV1' and not self.event, 'event')
        if 'event' in self.refuse: return 0
        self.event, self.event_handle = self.alloc(16), 0x80000444
        self.put(self.arg(1), self.event_handle); return self.event

    def KeWaitForSingleObject(self):
        need(self.arg(0) == self.event and self.event and not self.arg(2), 'wait'); timeout = self.arg(4); need(timeout, 'waits for ever')
        if self.event_free: self.event_free = False; return 0
        self.m.model_advance(-self.signed64(self.get(timeout, 8)) // 10); return 0x102

    def KeSetEvent(self): need(self.arg(0) == self.event and not self.event_free and not self.busy_elsewhere, 'event is not ours'); self.event_free = True; return 0
    busy_elsewhere = False

    def hold_bus(self, held):
        """Another driver, for example audio, uses I2C1."""
        self.busy_elsewhere, self.event_free = held, not held

    def PoRegisterPowerSettingCallback(self):
        need(self.arg(0) and bytes(self.uc.mem_read(self.arg(1), 16)).hex() == '5695e66f4a70a0478f24c28d936fda47' and not self.callback, 'display callback')
        if 'display' in self.refuse: return 0xc0000001
        self.callback = self.arg(2), self.arg(3); self.put(self.arg(4), 0x7100); return 0

    def PoUnregisterPowerSettingCallback(self): need(self.arg(0) == 0x7100 and self.callback, 'display callback'); self.callback = None; return 0

    def display(self, state, size=4):
        """Windows tells the state of its display: 0 off, 1 on, 2 dimmed."""
        p = self.alloc(24); self.put(p + 17, state, size); need(self.call(self.callback[0], p, p + 17, size, self.callback[1]) == 0, 'display')

    def MmMapIoSpace(self):
        address, size = self.arg(0), self.arg(2); need(not self.arg(1) and self.arg(3) == 0, 'mapping')
        if 'map' in self.refuse or 'map lights' in self.refuse and address == 0x7000a000: return 0
        need(size <= 0x1000 and address & 0xfff == 0, 'mapping')
        if address not in self.windows:
            va = self.windows[address] = IO + 0x1000 * len(self.windows)
            self.uc.mmio_map(va, 0x1000, self.io_read, address, self.io_write, address)
        va = self.windows[address]; need(va not in self.mapped, 'mapped twice'); self.mapped[va] = (address, size)
        return va

    def MmUnmapIoSpace(self): need(self.mapped.pop(self.arg(0))[1] == self.arg(1), 'unmapping')

    def io_read(self, uc, offset, size, address):
        if size != 4 or not any(a == address and offset < n for a, n in self.mapped.values()): self.error = self.error or AssertionError(f'register {address + offset:#x}, {size} bytes')
        value = self.m.model_read(address + offset) & 0xffffffff
        self.step(); return value

    def io_write(self, uc, offset, size, value, address):
        if size != 4 or not any(a == address and offset < n for a, n in self.mapped.values()): self.error = self.error or AssertionError(f'register {address + offset:#x}, {size} bytes')
        self.m.model_write(address + offset, value)
        self.step()

    @staticmethod
    def signed64(v): return v - (1 << 64) if v >> 63 else v

    def ExGetFirmwareEnvironmentVariable(self):
        name, guid, data, length, attributes = (self.arg(i) for i in range(5))
        need(bytes(self.uc.mem_read(guid, 16)) == FIRMWARE_GUID, 'variable GUID')
        name = self.text(name)
        self.asked.append(name)
        if not self.firmware: return 0xc0000100
        size, attr = ctypes.c_uint(self.get(length)), ctypes.c_uint()
        buf = ctypes.create_string_buffer(max(size.value, 1))
        self.m.model_driver(0)
        self.m.firmware_get.restype = ctypes.c_uint
        status = self.m.firmware_get((ctypes.c_uint16 * (len(name) + 1))(*map(ord, name), 0), ctypes.byref(attr), ctypes.byref(size), buf)
        self.m.model_driver(1)
        if not status: self.uc.mem_write(data, buf.raw[:size.value])
        self.put(length, size.value)
        if attributes: self.put(attributes, attr.value)
        return NT_OF_EFI[status]

    # framework
    def WdfVersionBind(self):
        size, _, major, minor, build, count, table, _ = struct.unpack('<8I', self.uc.mem_read(self.arg(2), 32))
        need((size, major, minor, count) == (32, 1, 21, len(WDF)), 'framework version'); self.put(table, self.table); self.put(self.arg(3), self.globals); return 0

    def WdfDriverCreate(self): self.add = self.get(self.arg(4) + 4); return 0
    def WdfDeviceInitSetPnpPowerEventCallbacks(self):
        p = self.arg(2); self.d0_entry, self.d0_exit, self.prepare, self.release = (self.get(p + o) for o in (4, 12, 20, 24))

    def WdfDeviceInitAssignWdmIrpPreprocessCallback(self): self.control = self.arg(2); return 0
    def WdfDeviceCreate(self):
        info = self.get(self.arg(2) + 28); size = self.get(info + 8)
        self.context = self.alloc(size); self.context_size = size; self.device = 0x7001; self.put(self.arg(3), self.device); return 0

    def WdfObjectGetTypedContextWorker(self): need(self.arg(1) == self.device, 'device'); return self.context
    def WdfSpinLockCreate(self): self.put(self.arg(2), 0x7002); return 0
    def WdfWaitLockCreate(self): self.put(self.arg(2), 0x7003); return 0
    def WdfSpinLockAcquire(self): need(self.arg(1) == 0x7002 and not self.spin, 'spin lock'); self.spin = 1
    def WdfSpinLockRelease(self): need(self.arg(1) == 0x7002 and self.spin, 'spin lock'); self.spin = 0
    def WdfWaitLockAcquire(self): need(self.arg(1) == 0x7003 and not self.locked, 'wait lock'); self.locked = 1; return 0
    def WdfWaitLockRelease(self): need(self.arg(1) == 0x7003 and self.locked, 'wait lock'); self.locked = 0
    def WdfDeviceCreateDeviceInterface(self): return 0
    def WdfTimerCreate(self): self.timer = self.get(self.arg(1) + 4); self.put(self.arg(3), 0x7004); return 0
    def WdfTimerGetParentObject(self): return self.device
    def WdfTimerStart(self):
        due = self.signed64(self.arg(2) | self.arg(3) << 32); need(due < 0 and -due <= 500 * 10000, 'timer'); self.timer_due = self.m.model_now() - due // 10; return 0

    def WdfTimerStop(self): self.timer_due = None; return 1
    def WdfDeviceWdmGetDeviceObject(self): return 0x7005

    def WdfDeviceOpenRegistryKey(self):
        need((self.arg(1), self.arg(2)) == (self.device, 1), 'registry key'); self.put(self.arg(5), 0x7006)
        if 'registry' in self.refuse: return 0xc0000034
        need(not self.handles, 'registry key open twice'); self.handles[0x7006] = 1; return 0

    def WdfRegistryAssignValue(self):
        need(self.arg(1) in self.handles and self.arg(3) == 3, 'registry value'); self.registry[self.text(self.arg(2))] = bytes(self.uc.mem_read(self.arg(5), self.arg(4)))
        self.registry_writes += 1; return 0

    def WdfRegistryClose(self): del self.handles[self.arg(1)]

    # HID
    def VhfCreate(self):
        c = self.arg(0); size, context, _, device = struct.unpack('<4I', self.uc.mem_read(c, 16)); need((size, device) == (88, 0x7005), 'VHF configuration')
        descriptor = bytes(self.uc.mem_read(self.get(c + 52), self.get(c + 48, 2)))
        if self.vhf and 'keys' in self.refuse: return 0xc000009a
        need(descriptor not in [v['descriptor'] for v in self.vhf if v['alive']], 'two devices of the same name')
        self.vhf.append(dict(descriptor=descriptor, alive=True, started=False, keys=int(descriptor[0:2] != b'\x05\x0d'))); self.put(self.arg(1), 0x7100 + len(self.vhf)); return 0

    def device_of(self, handle):
        v = self.vhf[handle - 0x7101]; need(v['alive'], 'a deleted HID device is used'); return v

    def VhfStart(self):
        v = self.device_of(self.arg(0))
        if self.vhf.index(v) and 'keys start' in self.refuse: return 0xc0000001
        v['started'] = True; return 0

    def VhfDelete(self): need(self.arg(1), 'does not wait'); self.device_of(self.arg(0))['alive'] = False
    def VhfReadReportSubmit(self):
        v = self.device_of(self.arg(0)); need(v['started'], 'not started')
        if 'submit' in self.refuse: return 0xc00000a3
        buffer, length, ident = self.get(self.arg(1)), self.get(self.arg(1) + 4), self.get(self.arg(1) + 8, 1)
        data = bytes(self.uc.mem_read(buffer, length)); need(data[0] == ident, 'report id')
        self.reports.append((self.m.model_now() // 1000, v['keys'], data)); return 0

    # what a test does
    def start(self):
        name = self.alloc(8 + 64); path = r'\Registry\Machine\x'.encode('utf-16le'); self.uc.mem_write(name, struct.pack('<HHI', len(path), len(path) + 2, name + 8) + path)
        need(self.call(self.pe.OPTIONAL_HEADER.ImageBase + self.pe.OPTIONAL_HEADER.AddressOfEntryPoint, self.alloc(256), name) == 0, 'DriverEntry')
        need(self.call(self.add, 0x7000, 0x7000) == 0, 'DeviceAdd')
        self.power_on()
        return self

    def power_on(self):
        need(self.call(self.prepare, self.device, 0, 0) == 0, 'PrepareHardware')
        if self.callback and self.first_display is not None: self.display(self.first_display)
        need(self.call(self.d0_entry, self.device, 5) == 0, 'D0Entry')

    def power_off(self):
        need(self.call(self.d0_exit, self.device, 4) == 0 and self.timer_due is None, 'D0Exit')
        need(self.call(self.release, self.device, 0) == 0, 'ReleaseHardware')
        need(not self.mapped and not self.event_handle and not self.handles and not self.callback and not any(v['alive'] for v in self.vhf), 'something is left behind')

    def tick(self, n=1):
        for _ in range(n):
            need(self.timer_due is not None, 'the timer does not run')
            now = self.m.model_now()
            if now < self.timer_due: self.m.model_advance(int(self.timer_due - now))
            self.timer_due = None; self.ticks += 1
            begin = self.m.model_now()
            self.call(self.timer, 0x7004)
            self.slow = max(self.slow, self.m.model_now() - begin)

    def wait(self, ms):
        end = self.m.model_now() + 1000 * ms
        while self.m.model_now() < end: self.tick()

    def take(self, device):
        """Reports since the last call, without the time. Device 0 is the touch screen, 1 the keys."""
        found = [d for _, v, d in self.reports if v == device]; self.reports = [r for r in self.reports if r[1] != device]; return found

    @property
    def light(self): return self.m.model_light()
    @property
    def glow(self): return self.m.model_glow()

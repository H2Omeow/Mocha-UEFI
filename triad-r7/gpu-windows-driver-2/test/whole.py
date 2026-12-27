#!/usr/bin/python3 -B
"""Runs the finished mochagpu.sys on this computer, instruction by instruction: from its entry through the start of the GPU, a
program's pictures, an error with a reset, power off and on, to the end. No virtual machine, no part of Windows, no device.

The GPU is the one in software of ../model. The graphics kernel is played by whole.c, the other functions of Windows by this
file, and it is strict: a wait at too high a level, memory that is not given back, the power chip's bus used without its lock,
anything that would be a blue screen ends the run.

  whole.py [FOLDER]     the mochagpu.sys and .map in FOLDER, normally those of build.py --write; a quarter of a minute
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import ctypes
import json
import mmap
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TOP = HERE.parent
sys.path[:0] = [str(TOP), str(HERE), str(TOP.parent / 'gpu-direct3d/test')]
import build                                                    # noqa: E402
import host                                                     # noqa: E402
from arm import Arm, Fault, STACK, STACK_BYTES, TRAP            # noqa: E402
from unicorn import UC_PROT_ALL                                 # noqa: E402
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP    # noqa: E402

RAM, RAM_BYTES = 0x90000000, 96 << 20
WORKER_STACK, WORKER_STACK_BYTES = 0x72000000, 0x3000           # what Windows gives a thread of the kernel
CELLS = 0x73000000                                              # variables of Windows
BLOCKS = {0x57000000: 0, 0x58000000: 1, 0x60006000: 2, 0x7000e000: 3, 0x70019000: 4, 0x7000d000: 5, 0x50041000: 6}
SERVICE = 'mochagpu'
OK, TIMEOUT, NOT_FOUND, END_OF_FILE = 0, 0x102, 0xc0000034, 0xc0000011
PLAYED = ['Let', 'Later', 'Level', 'Dpc', 'Pages', 'Check', 'Ask', 'Set', 'memcpy', 'memset', 'RtlCompareMemory']


def compile_all(work, top=TOP):
    """The played graphics kernel, and the GPU in software as a library."""
    kit = build.overlay(work)
    flags = [f for f in build.FLAGS if f not in ('-Xclang', '-cfguard', '-fstack-protector-strong')]
    build.tool('clang-18', *flags, *build.WARN, '-fno-stack-protector', '-ffreestanding', *('-I' + h for h in build.HEADERS), *kit,
               '-c', 'test/whole.c', '-o', work / 'whole.obj', cwd=top)
    (work / 'played.def').write_text('LIBRARY played.dll\nEXPORTS\n' + ''.join(f' {n}\n' for n in PLAYED))
    build.tool('lld-link-18', '/lib', '/machine:arm', '/def:played.def', '/out:played.lib', cwd=work)
    build.tool('lld-link-18', '/dll', '/noentry', '/machine:arm', '/nodefaultlib', '/base:0x10000000', '/timestamp:0',
               '/export:Test', '/export:Initialize', '/export:Interrupt', '/export:Deferred', '/out:whole.dll', 'whole.obj',
               'played.lib', cwd=work)
    subprocess.run(['cc', '-std=gnu11', '-O2', '-w', '-shared', '-fPIC',
                    *(f'-I{top / h}' for h in host.HEADERS), '-o', work / 'model.so', top / 'test/whole_model.c', top / 'model/model.c'],
                   check=True)


def s64(low, high):
    v = low | high << 32
    return v - (1 << 64) if v >> 63 else v


class Windows(Arm):
    def __init__(self, work, driver, interrupts):
        super().__init__()
        self.ram = mmap.mmap(-1, RAM_BYTES)
        pointer = ctypes.addressof(ctypes.c_char.from_buffer(self.ram))
        self.uc.mem_map_ptr(RAM, RAM_BYTES, UC_PROT_ALL, pointer)
        self.uc.mem_map(WORKER_STACK, WORKER_STACK_BYTES)
        self.uc.mem_map(CELLS, 0x1000)
        self.model = ctypes.CDLL(str(work / 'model.so'))
        self.model.model_new.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64]
        for name in ('model_read', 'model_blits', 'model_on'):
            getattr(self.model, name).restype = ctypes.c_uint32
        self.model.model_write.argtypes = [ctypes.c_uint32] * 3
        self.now_cell = ctypes.c_uint64.in_dll(self.model, 'now')
        if not self.model.model_new(pointer, RAM, RAM_BYTES):
            raise SystemExit('FAIL: no memory for the model')
        self.next_page = RAM + 0x1000
        self.irql, self.now, self.thread = 0, 1000, 'main'
        self.objects = {}                                       # events and mutexes: address: [kind, signaled or owner, count]
        self.spin, self.fast = {}, set()
        self.pool, self.contiguous, self.mapped = {}, {}, {}
        self.worker, self.worker_ended, self.patience = None, False, 0
        self.handles, self.files, self.registry = {}, {r'\SystemRoot\System32\drivers\NETB_img.bin': host.FIRMWARE.read_bytes()}, {}
        self.names, self.names_wanted, self.bus = self.names, False, 0
        self.bus_kept, self.fine, self.finer = False, 0, 0
        self.interrupts, self.in_isr, self.dpc = interrupts, False, False
        self.interrupted, self.checks, self.failed = 0, 0, []
        self.gic_loads = 0
        self.settings = {}
        self.ioctl = 0

    # ------------------------------------------------------------------ rules
    def at_most(self, level, what):
        if self.irql > level:
            raise Fault(f'{what} at level {self.irql}, from {self.where(self.uc.reg_read(UC_ARM_REG_LR))}')

    def go(self, us):
        """Time goes by for the GPU, too; its interrupt comes in between if the test wants interrupts at all."""
        while us > 0:
            step = min(us, 50)
            self.now += step
            self.now_cell.value = self.now
            self.model.model_step()
            us -= step
            if self.interrupts and not self.in_isr and self.irql < 9 and self.model.model_line():
                self.interrupted += 1
                level, self.irql, self.in_isr = self.irql, 9, True
                ours = self.call(self.interrupt_routine)
                self.irql, self.in_isr = level, False
                if not ours & 255 or self.model.model_line():
                    raise Fault('the interrupt is not taken')
                self.deferred()

    def deferred(self):
        while self.dpc and self.irql < 2:
            self.dpc = False
            level, self.irql = self.irql, 2
            self.call(self.deferred_routine)
            self.irql = level

    # ------------------------------------------------------------------ registers
    def map_block(self, pa, count):
        block = BLOCKS[pa]
        va = 0xb0000000 + (block << 24)

        def load(uc, offset, size, _):
            if size != 4 or offset & 3:
                self.error = self.error or f'load of {size} bytes from register block {block}'
                return 0
            if block == 6:
                self.gic_loads += 1
                return 0x20000000 if offset in (0x114, 0x214) else 0
            self.bus_rule(block)
            return self.model.model_read(block, offset)

        def store(uc, offset, size, v, _):
            if size != 4 or offset & 3 or block == 6:
                self.error = self.error or f'store of {size} bytes to register block {block}'
                return
            self.bus_rule(block)
            self.model.model_write(block, offset, v & 0xffffffff)
        self.uc.mmio_map(va, count, load, None, store, None)
        return va

    def bus_rule(self, block):
        if block == 5 and self.bus and (self.objects[self.bus][1] or self.bus_kept):
            self.error = self.error or 'the power chip is spoken to without the lock'

    # ------------------------------------------------------------------ threads: the test's own, and the driver's
    def run_worker(self):
        if self.thread != 'main' or not self.worker or self.worker_ended:
            return
        self.at_most(0, 'another thread')
        uc, saved = self.uc, self.uc.context_save()
        if isinstance(self.worker, tuple):
            start, context = self.worker
            self.uc.reg_write(UC_ARM_REG_R0, context)
            self.uc.reg_write(UC_ARM_REG_SP, WORKER_STACK + WORKER_STACK_BYTES - 16)
            self.uc.reg_write(UC_ARM_REG_LR, TRAP | 1)
        else:
            uc.context_restore(self.worker)
            start = uc.reg_read(UC_ARM_REG_PC) | 1
        self.thread, self.depth = 'worker', self.depth + 1
        try:
            uc.emu_start(start, TRAP)
        except Exception as e:
            self.error = self.error or f'{e} at {self.where(uc.reg_read(UC_ARM_REG_PC))}'
        self.thread, self.depth = 'main', self.depth - 1
        uc.context_restore(saved)
        if self.error:
            raise self.error if isinstance(self.error, Exception) else Fault(self.error)

    def park(self):
        self.worker = self.uc.context_save()
        self.uc.emu_stop()

    def signaled(self, a):
        kind, state, _ = self.objects[a]
        if kind == 'mutex':
            return state in (None, self.thread)
        return state

    def take(self, a):
        o = self.objects[a]
        if o[0] == 'mutex':
            o[1], o[2] = self.thread, o[2] + 1
        elif o[0] == 'synchronization':
            o[1] = False

    def w_KeWaitForSingleObject(self):
        a, _, _, _, limit = self.args(5)
        us = -s64(*struct.unpack('<2I', self.read(limit, 8))) // 10 if limit else None
        self.at_most(2 if us == 0 else 0, 'a wait')
        if a not in self.objects:
            raise Fault(f'a wait for something that is no object, from {self.where(self.uc.reg_read(UC_ARM_REG_LR))}')
        if a == self.bus and self.bus_kept:
            if us is None:
                raise Fault('a wait without an end for a lock of others')
            self.go(us)
            return TIMEOUT
        if self.thread == 'worker' and (us is None or us >= 1000000) and not self.signaled(a) and self.patience < (us or 1 << 60):
            return self.park()                                  # it sleeps; the same call is made again when it goes on
        while not self.signaled(a):
            if us is None:
                if self.thread == 'worker':
                    return self.park()
                before = self.now
                self.run_worker()
                if not self.signaled(a) and before == self.now:
                    raise Fault(f'a wait that never ends, from {self.where(self.uc.reg_read(UC_ARM_REG_LR))}')
            elif us <= 0:
                return TIMEOUT
            else:
                step = min(us, 50)
                self.go(step)
                us -= step
                if self.thread == 'worker':
                    self.patience = max(self.patience - step, 0)
        self.take(a)
        return OK

    def w_KeDelayExecutionThread(self):
        self.at_most(0, 'a sleep')
        self.go(-s64(*struct.unpack('<2I', self.read(self.arg(2), 8))) // 10)

    def w_KeStallExecutionProcessor(self): self.go(self.arg(0))
    def w_KeGetCurrentThread(self): return 0x7777
    def w_KeSetPriorityThread(self): return 8
    def w_KeGetCurrentIrql(self): return self.irql

    def w_PsCreateSystemThread(self):
        self.at_most(0, 'a new thread')
        self.put32(self.arg(0), self.handle(['thread']))
        self.worker = (self.arg(5), self.arg(6))
        self.objects[0x8888] = ['notification', False, 0]

    def w_PsTerminateSystemThread(self):
        self.worker_ended = True
        self.objects[0x8888][1] = True
        self.uc.emu_stop()

    def w_ObReferenceObjectByHandle(self):
        self.put32(self.arg(4), 0x8888)

    def w_ObfDereferenceObject(self): pass

    # ------------------------------------------------------------------ events, locks
    def w_KeInitializeEvent(self):
        a, kind, state = self.args(3)
        self.objects[a] = ['synchronization' if kind == 1 else 'notification', bool(state & 255), 0]

    def w_KeSetEvent(self):
        self.at_most(2, 'KeSetEvent')
        self.objects[self.arg(0)][1] = True

    def w_KeClearEvent(self): self.objects[self.arg(0)][1] = False
    def w_KeInitializeMutex(self): self.objects[self.arg(0)] = ['mutex', None, 0]

    def w_KeReleaseMutex(self):
        o = self.objects[self.arg(0)]
        if o[1] != self.thread:
            raise Fault('a mutex is given back by somebody who does not have it')
        o[2] -= 1
        if not o[2]:
            o[1] = None

    def w_KeInitializeSpinLock(self): self.spin[self.arg(0)] = False

    def w_KeAcquireSpinLockRaiseToDpc(self):
        self.at_most(2, 'a spin lock')
        if self.spin[self.arg(0)]:
            raise Fault('a spin lock that is taken already')
        self.spin[self.arg(0)], old, self.irql = True, self.irql, 2
        return old

    def w_KeReleaseSpinLock(self):
        if not self.spin[self.arg(0)]:
            raise Fault('a spin lock that nobody has')
        self.spin[self.arg(0)], self.irql = False, self.arg(1) & 255
        self.deferred()

    def w_ExAcquireFastMutex(self):
        self.at_most(1, 'a fast mutex')
        if self.arg(0) in self.fast:
            raise Fault('a fast mutex that is taken already')
        self.fast.add(self.arg(0))
        self.irql = 1

    def w_ExReleaseFastMutex(self):
        self.fast.remove(self.arg(0))
        self.irql = 0

    def w_IoCreateSynchronizationEvent(self):
        self.at_most(0, 'IoCreateSynchronizationEvent')
        name = self.unicode(self.arg(0))
        if name != r'\BaseNamedObjects\MochaI2C5BusV1':
            raise Fault('another name for the lock: ' + name)
        if not self.names_wanted:
            return 0
        self.bus = self.bus or self.malloc(16)
        self.objects.setdefault(self.bus, ['synchronization', True, 0])
        self.put32(self.arg(1), self.handle(['event']))
        return self.bus

    def large(self, v):
        """A LARGE_INTEGER as a result: it goes where the caller has said."""
        self.write(self.arg(0), struct.pack('<Q', v))
        return self.arg(0)

    # ------------------------------------------------------------------ time
    def w_ExSetTimerResolution(self):
        self.at_most(1, 'ExSetTimerResolution')
        if self.arg(1) & 255:
            if self.arg(0) != 10000:
                raise Fault('another clock')
            self.fine += 1
            self.finer += 1
        else:
            if not self.fine:
                raise Fault('the clock was not made finer')
            self.fine -= 1

    def w_KeQueryInterruptTime(self): return self.now * 10,

    def w_KeQueryPerformanceCounter(self):
        self.now += 1                                           # nobody is infinitely fast
        if self.arg(1):
            self.write(self.arg(1), struct.pack('<Q', 12000000))
        return self.large(self.now * 12)

    # ------------------------------------------------------------------ memory
    def w_ExAllocatePoolWithTag(self):
        self.at_most(2, 'pool')
        kind, count = self.args(2)
        if kind != 512 or not count:
            raise Fault(f'pool of kind {kind}, {count} bytes')
        a = self.malloc(count, 4096 if count >= 4096 else 16)
        self.pool[a] = count
        return a

    def w_ExFreePoolWithTag(self):
        self.at_most(2, 'pool')
        if self.arg(0) not in self.pool:
            raise Fault(f'{self.arg(0):#x} is not pool memory')
        del self.pool[self.arg(0)]
        for o in [o for o in self.objects if self.arg(0) <= o < self.arg(0) + self.sizes[self.arg(0)]]:
            del self.objects[o]
        self.free(self.arg(0))

    def pages(self, count):
        a = self.next_page
        self.next_page += count << 12
        if self.next_page > RAM + RAM_BYTES:
            raise Fault('the memory is too small for this test')
        return a

    def w_MmAllocateContiguousMemorySpecifyCache(self):
        self.at_most(0, 'contiguous memory')
        count = self.arg(0)
        if count > 8 << 20:                                     # Windows has been running for a while
            return 0
        a = self.pages((count + 4095) >> 12)
        self.contiguous[a] = count
        return a

    def w_MmFreeContiguousMemorySpecifyCache(self): del self.contiguous[self.arg(0)]
    def w_MmGetPhysicalAddress(self): return self.large(self.arg(1))

    def w_MmMapIoSpace(self):
        self.at_most(2, 'MmMapIoSpace')
        pa, high, count, cache = self.args(4)
        if pa in BLOCKS:
            if high or cache or pa in self.mapped:
                raise Fault(f'registers at {pa:#x} mapped in a wrong way or twice')
            self.mapped[pa] = va = self.map_block(pa, (count + 4095) & ~4095)
            return va
        if RAM <= pa < RAM + RAM_BYTES:
            return pa
        raise Fault(f'nothing is at {pa:#x}')

    def w_MmUnmapIoSpace(self):
        va, count = self.args(2)
        for pa, at in list(self.mapped.items()):
            if at == va:
                self.uc.mem_unmap(va, (count + 4095) & ~4095)
                del self.mapped[pa]
                return
        if not RAM <= va < RAM + RAM_BYTES:
            raise Fault('unmapped twice')

    # ------------------------------------------------------------------ small things
    def unicode(self, a):
        n, _, buffer = struct.unpack('<HHI', self.read(a, 8))
        return self.read(buffer, n).decode('utf-16le')

    def w_RtlInitUnicodeString(self):
        a, text = self.args(2)
        n = 2 * len(self.wide(text))
        self.write(a, struct.pack('<HHI', n, n + 2, text))

    def w_RtlInitializeBitMap(self): self.put32(self.arg(0), self.arg(2), self.arg(1))

    def bits(self, a):
        size, buffer = struct.unpack('<2I', self.read(a, 8))
        return size, buffer, int.from_bytes(self.read(buffer, size // 8), 'little')

    def w_RtlClearAllBits(self):
        size, buffer, _ = self.bits(self.arg(0))
        self.write(buffer, bytes(size // 8))

    def w_RtlSetBit(self):
        size, buffer, v = self.bits(self.arg(0))
        self.write(buffer, (v | 1 << self.arg(1)).to_bytes(size // 8, 'little'))

    def w_RtlFindClearBitsAndSet(self):
        size, buffer, v = self.bits(self.arg(0))
        n = self.arg(1)
        for at in range(size - n + 1):
            if not v >> at & ((1 << n) - 1):
                self.write(buffer, (v | ((1 << n) - 1) << at).to_bytes(size // 8, 'little'))
                return at
        return 0xffffffff

    def w_RtlCompareMemory(self):
        a, b, n = self.args(3)
        return next((i for i, (x, y) in enumerate(zip(self.read(a, n), self.read(b, n))) if x != y), n)

    # ------------------------------------------------------------------ files and the registry
    def handle(self, what):
        h = 0x100 + 4 * len(self.handles)
        self.handles[h] = what
        return h

    def named(self, oa):
        _, root, name = struct.unpack('<3I', self.read(oa, 12))
        return (self.handles[root][1] + '\\' if root else '') + self.unicode(name)

    def w_ZwClose(self):
        self.at_most(0, 'ZwClose')
        if not self.handles[self.arg(0)]:
            raise Fault('closed twice')
        self.handles[self.arg(0)] = None

    def w_ZwOpenKey(self):
        self.at_most(0, 'the registry')
        name = self.named(self.arg(2))
        if not name.endswith(SERVICE):
            return NOT_FOUND
        self.put32(self.arg(0), self.handle(['key', name]))

    def w_ZwCreateKey(self):
        self.at_most(0, 'the registry')
        self.put32(self.arg(0), self.handle(['key', self.named(self.arg(2))]))

    def w_ZwSetValueKey(self):
        self.at_most(0, 'the registry')
        h, name, _, kind, data, count = self.args(6)
        self.registry[self.handles[h][1].rsplit('\\', 1)[1], self.unicode(name)] = kind, self.read(data, count)

    def w_ZwQueryValueKey(self):
        self.at_most(0, 'the registry')
        h, name, kind, data, count, result = self.args(6)
        name = self.unicode(name)
        if name not in self.settings:
            return NOT_FOUND
        if kind != 2 or count < 16:
            raise Fault('a value read in another way')
        self.put32(data, 0, 4, 4, self.settings[name])
        self.put32(result, 16)

    def w_ZwCreateFile(self):
        self.at_most(0, 'a file')
        name, how = self.named(self.arg(2)), self.arg(7)
        if name not in self.files:
            if how == 1:
                return NOT_FOUND
            self.files[name] = b''
        self.put32(self.arg(0), self.handle(['file', name]))

    def w_ZwQueryInformationFile(self):
        self.write(self.arg(2), struct.pack('<QQIBBH', 0, len(self.files[self.handles[self.arg(0)][1]]), 1, 0, 0, 0))

    def w_ZwReadFile(self):
        self.at_most(0, 'a file')
        data = self.files[self.handles[self.arg(0)][1]][:self.arg(6)]
        if not data:
            return END_OF_FILE
        self.write(self.arg(5), data)
        self.put32(self.arg(4), 0, len(data))

    def w_ZwWriteFile(self):
        self.at_most(0, 'a file')
        self.files[self.handles[self.arg(0)][1]] = self.read(self.arg(5), self.arg(6))
        self.put32(self.arg(4), 0, self.arg(6))

    def w_ZwFlushBuffersFile(self): pass
    def w_ZwLoadDriver(self): return 0xc000010e

    # ------------------------------------------------------------------ the way to dxgkrnl
    def w_IoGetDeviceObjectPointer(self):
        self.put32(self.arg(2), 0x9990)
        self.put32(self.arg(3), 0x9994)

    def w_IoBuildDeviceIoControlRequest(self):
        self.ioctl = self.arg(4)
        return 0x9998

    def w_IofCallDriver(self):
        self.put32(self.ioctl, self.exports['Initialize'] | 1)

    # ------------------------------------------------------------------ what whole.c asks for
    def w_Let(self): self.run_worker()

    def w_Later(self):
        self.patience = self.arg(0) * 1000
        while self.patience > 0 and not self.worker_ended:
            before = self.patience
            self.run_worker()
            if self.patience == before:
                break
        self.patience = 0
        if self.thread == 'main':
            self.go(1000)

    def w_Level(self):
        self.irql = self.arg(0)
        self.deferred()

    def w_Dpc(self):
        self.dpc = True
        self.deferred()
        return 1

    def w_Pages(self): return self.pages(self.arg(0))

    def w_Check(self):
        self.checks += 1
        if not self.arg(1) & 255:
            self.failed.append(f'whole.c:{self.arg(0)}: {self.text(self.arg(2))}')

    def w_Ask(self):
        bus = self.bus and (1 if self.objects[self.bus][1] else 2)
        return [self.model.model_blits(), not self.model.model_off(), self.model.model_on(), self.fine, bus][self.arg(0)]

    def w_Set(self):
        what, v = self.args(2)
        if what == 1:
            self.names_wanted = bool(v)
        elif what == 2:
            self.settings = {} if v == 2 else {'HybridDiscrete': v}
        elif what == 3:
            self.bus_kept = not v


def run(work, driver, interrupts):
    w = Windows(work, driver, interrupts)
    w.uc.mem_map(0x400000 - 0x1000, 0x1000)                     # so that the first image does not follow on nothing
    entry, _ = w.load(driver)
    w.read_map(driver.name.lower(), driver.with_suffix('.map'))
    name = driver.name.lower()
    w.symbols[name] = [(a + 0x10000000 - w.images[name][0], n) for a, n in w.symbols[name]]
    w.put32(w.images[name][2].DIRECTORY_ENTRY_LOAD_CONFIG.struct.SecurityCookie, 0x5eed1234)    # the loader does that
    _, _, pe, _ = w.images[driver.name.lower()]
    cells = {'MmSystemRangeStart': 0x10000000, 'PsThreadType': CELLS + 0x80}
    for d in pe.DIRECTORY_ENTRY_IMPORT:                         # two of them are variables, not functions
        for i in d.imports:
            if i.name.decode() in cells:
                at = CELLS + 16 * list(cells).index(i.name.decode())
                w.put32(at, cells[i.name.decode()])
                w.put32(i.address, at)
    _, w.exports = w.load(work / 'whole.dll')
    w.interrupt_routine, w.deferred_routine = w.exports['Interrupt'], w.exports['Deferred']
    problem = None
    try:
        w.call(w.exports['Test'], entry | 1, int(interrupts))
    except Exception as e:                                      # noqa: BLE001
        problem = f'{type(e).__name__}: {e}; {w.way(6)}'
    left = {k: n for k, n in w.pool.items()}
    if not problem:
        for wrong, what in ((left, 'pool memory is left'), (w.contiguous, 'contiguous memory is left'), (w.mapped, 'registers are left mapped'),
                            (w.irql, 'the level is not 0'), (w.fine, 'the clock is left fine'), (any(w.spin.values()), 'a spin lock is left'),
                            ([h for h in w.handles.values() if h and h[0] == 'file'], 'a file is left open'),
                            ([h for h in w.handles.values() if h and h[0] == 'key'], 'a key is left open'),
                            (not w.worker_ended, 'the thread is still there'), (not w.model.model_off(), 'the GPU is not off')):
            if wrong:
                w.failed.append(f'{what}: {wrong}')
    trouble = (ctypes.c_char * 200).in_dll(w.model, 'trouble')
    record = {n: (v[1] if len(v[1]) != 4 else int.from_bytes(v[1], 'little')) for (k, n), v in w.registry.items() if k == 'Record'}
    return dict(interrupts=interrupts, checks=w.checks, failed=w.failed, problem=problem, came=w.interrupted,
                trouble=trouble.value.decode(), troubles=ctypes.c_uint32.in_dll(w.model, 'troubles').value,
                pictures=w.model.model_blits(), seconds_of_the_tablet=round(w.now / 1e6, 1), made_fine=w.finer,
                record={n: v.hex() if isinstance(v, bytes) else v for n, v in record.items()})


def good(r):
    return not r['failed'] and not r['problem'] and not r['troubles'] and r['checks'] > 200


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('folder', nargs='?', type=Path, default=build.OUT)
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-whole-') as tmp:
        work = Path(tmp)
        compile_all(work)
        with ProcessPoolExecutor(2) as pool:
            results = [f.result() for f in [pool.submit(run, work, args.folder / 'mochagpu.sys', i) for i in (False, True)]]
    if args.json:
        print(json.dumps(results, indent=1))
    else:
        for r in results:
            print(f'interrupts {"come" if r["interrupts"] else "never come"}: {r["checks"]} checks, {len(r["failed"])} not true, '
                  f'{r["came"]} interrupts, {r["pictures"]} rectangles drawn, {r["seconds_of_the_tablet"]} s of virtual time')
            for line in [*r['failed'][:12], *([r['problem']] if r['problem'] else []), *([r['trouble']] if r['troubles'] else [])]:
                print('  ', line)
    if not all(map(good, results)):
        raise SystemExit('FAIL')
    print('OK')


if __name__ == '__main__':
    main()

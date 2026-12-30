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
import record                                                   # noqa: E402
import screen                                                   # noqa: E402
from arm import Arm, Fault, STACK, STACK_BYTES, TRAP            # noqa: E402
from unicorn import UC_PROT_ALL                                 # noqa: E402
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP    # noqa: E402

RAM, RAM_BYTES = 0x90000000, 176 << 20
THREAD_STACKS, THREAD_STACK_BYTES = 0x72000000, 0x3000          # what Windows gives a thread of the kernel
CELLS = 0x73000000                                              # variables of Windows
BLOCKS = {0x57000000: 0, 0x58000000: 1, 0x60006000: 2, 0x7000e000: 3, 0x70019000: 4, 0x7000d000: 5, 0x7000f000: 6, 0x700e2000: 7, 0x50041000: 8, 0x60004000: 9}
SERVICE = 'mochagpu'
CONTROL = r'\Registry\Machine\System\CurrentControlSet\Control'
VIDEO = CONTROL + r'\Video'
# where Windows keeps how the desktop lay: names and numbers as on the card (the long numbers are others)
MONITOR = CONTROL + r'\GraphicsDrivers\Configuration\MOC79010_00_07DE_7B^00112233445566778899AABBCCDDEEFF'
OLD_MONITOR = CONTROL + r'\GraphicsDrivers\Configuration\MSBDD_NOEDID_10DE_0A70_00000001_00000000_0^FFEEDDCCBBAA99887766554433221100'
UNITED = r'\Registry\Machine\System\CurrentControlSet\Hardware Profiles\UnitedVideo'
PROGRAMS = UNITED + r'\CONTROL\VIDEO\{62C96E59-00E2-11F2-8F36-91876C1F66BD}\0000'
OLD_PROGRAMS = UNITED + r'\SERVICES\MOCHADISP'
OK, TIMEOUT, NOT_FOUND, END_OF_FILE, NO_MORE, REFUSED = 0, 0x102, 0xc0000034, 0xc0000011, 0x8000001a, 0xc0000022
IMPATIENT = False                                               # for a driver with a defect: the first thing that is not true is enough
PLAYED = ['Let', 'Later', 'Level', 'Dpc', 'Pages', 'Check', 'Ask', 'Set', 'Screen', 'memcpy', 'memset', 'RtlCompareMemory']


def compile_all(work, top=TOP):
    """The played graphics kernel, and the GPU in software as a library."""
    kit = build.overlay(work)
    flags = [f for f in build.FLAGS if f not in ('-Xclang', '-cfguard', '-fstack-protector-strong')]
    build.tool('clang-18', *flags, *build.WARN, '-fno-stack-protector', '-ffreestanding', *('-I' + h for h in build.HEADERS), *kit,
               '-c', 'test/desktop.c', '-o', work / 'whole.obj', cwd=top)
    (work / 'played.def').write_text('LIBRARY played.dll\nEXPORTS\n' + ''.join(f' {n}\n' for n in PLAYED))
    build.tool('lld-link-18', '/lib', '/machine:arm', '/def:played.def', '/out:played.lib', cwd=work)
    build.tool('lld-link-18', '/dll', '/noentry', '/machine:arm', '/nodefaultlib', '/base:0x10000000', '/timestamp:0',
               '/export:Test', '/export:Desktop', '/export:Begin', '/export:Missing', '/export:Dropped', '/export:Fast', '/export:View,DATA', '/export:Places,DATA', '/export:Entries,DATA',
               '/export:Initialize', '/export:Interrupt', '/export:Deferred', '/out:whole.dll', 'whole.obj',
               'played.lib', cwd=work)
    subprocess.run(['cc', '-std=gnu11', '-O2', '-w', '-shared', '-fPIC',
                    *(f'-I{top / h}' for h in host.HEADERS), '-o', work / 'model.so', top / 'test/whole_model.c', top / 'model/model.c'],
                   check=True)


class Thread:
    def __init__(self, start, context, stack, thing):
        self.at, self.context, self.stack, self.thing = start, context, stack, thing
        self.waits, self.until, self.forever, self.ended = None, None, False, False


def s64(low, high):
    v = low | high << 32
    return v - (1 << 64) if v >> 63 else v


class Windows(Arm):
    def __init__(self, work, driver, interrupts):
        super().__init__()
        self.ram = mmap.mmap(-1, RAM_BYTES)
        pointer = ctypes.addressof(ctypes.c_char.from_buffer(self.ram))
        self.uc.mem_map_ptr(RAM, RAM_BYTES, UC_PROT_ALL, pointer)
        self.uc.mem_map(CELLS, 0x1000)
        self.model = ctypes.CDLL(str(work / 'model.so'))
        self.model.model_new.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64]
        for name in ('model_read', 'model_blits', 'model_on', 'model_wrong', 'model_turned', 'model_wrong_turned', 'model_mhz', 'model_fastest'):
            getattr(self.model, name).restype = ctypes.c_uint32
        self.model.model_blit_to.restype = ctypes.c_uint64
        self.model.model_paint.argtypes = [ctypes.c_void_p] + [ctypes.c_uint32] * 5
        self.model.model_wrong.argtypes = [ctypes.c_uint64, ctypes.c_void_p] + [ctypes.c_uint32] * 4
        self.model.model_wrong_turned.argtypes = [ctypes.c_uint64, ctypes.c_void_p] + [ctypes.c_uint32] * 4
        self.model.model_wipe.argtypes = [ctypes.c_void_p] + [ctypes.c_uint32] * 4
        self.model.model_turned.argtypes = [ctypes.c_void_p, *[ctypes.c_uint32] * 3, ctypes.c_uint64, *[ctypes.c_uint32] * 4,
                                            *[ctypes.c_int] * 2, ctypes.c_void_p, ctypes.c_uint32]
        self.model.model_write.argtypes = [ctypes.c_uint32] * 3
        self.now_cell = ctypes.c_uint64.in_dll(self.model, 'now')
        if not self.model.model_new(pointer, RAM, RAM_BYTES):
            raise SystemExit('FAIL: no memory for the model')
        self.next_page = RAM + 0x1000
        self.irql, self.now = 0, 1000
        self.objects = {}                                       # events and mutexes: address: [kind, signaled or owner, count]
        self.spin, self.fast = {}, set()
        self.pool, self.contiguous, self.mapped = {}, {}, {}
        self.threads, self.main = [], Thread(0, 0, 0, 0)
        self.thread, self.spinning, self.dpcs, self.awake = self.main, 0, [], 0
        self.screen, self.frames, self.last_run = None, set(), None
        self.handles, self.files, self.registry = {}, {r'\SystemRoot\System32\drivers\NETB_img.bin': host.FIRMWARE.read_bytes()}, {}
        self.names, self.names_wanted, self.bus = self.names, False, 0
        self.bus_kept, self.fine, self.finer = False, 0, 0
        self.interrupts, self.in_isr, self.dpc = interrupts, False, False
        self.interrupted, self.checks, self.failed = 0, 0, []
        self.over = False                                       # Windows has shut its file systems down
        self.gic_loads = 0
        self.settings = {'Desktop': 1}
        # as on the card: Windows' installer has never put a graphics card into this Windows, so there is no key "Video"
        self.keys = {k.upper() for k in (CONTROL, CONTROL + r'\GraphicsDrivers', '\\' + SERVICE)}
        self.ioctl, self.forbidden, self.refused_file, self.program = 0, None, None, 'System'
        self.stores = 0
        self.heat = self.armed = 0
        self.tree, self.written, self.refuse_values = {}, 0, False          # what is written down about the desktop: key: name: number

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
            if self.screen:
                self.screen.watch()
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
        while self.dpcs and self.irql < 2:
            _, routine, context = self.dpcs.pop(0)
            level, self.irql = self.irql, 2
            self.call(routine, 0, context, 0, 0)
            self.irql = level

    # ------------------------------------------------------------------ registers
    def map_block(self, pa, count):
        block = BLOCKS[pa]
        va = 0xb0000000 + (block << 24)

        def load(uc, offset, size, _):
            if size != 4 or offset & 3:
                self.error = self.error or f'load of {size} bytes from register block {block}'
                return 0
            if block in (6, 7) and self.irql != 15:             # a look at the clock, and then the load: nobody may come in between
                self.error = self.error or f'register block {block} is read at level {self.irql}'
            if block == 8:
                self.gic_loads += 1
                return 0x20000000 if offset in (0x114, 0x214) else 0
            if block == 9:                                      # the fifth part of the older one
                if offset not in (0x400, 0x414, 0x420, 0x42c):
                    self.error = self.error or f'load from the older interrupt controller at {offset:#x}'
                return 0x20000000 if offset == 0x400 else 0
            self.bus_rule(block)
            return self.model.model_read(block, offset)

        def store(uc, offset, size, v, _):
            if size != 4 or offset & 3 or block >= 6:                 # 6, 7: they are only read
                self.error = self.error or f'store of {size} bytes to register block {block}'
                return
            self.bus_rule(block)
            self.model.model_write(block, offset, v & 0xffffffff)
            if self.screen:
                self.screen.watch()
        self.uc.mmio_map(va, count, load, None, store, None)
        return va

    def bus_rule(self, block):
        if block == 5 and self.bus and (self.objects[self.bus][1] or self.bus_kept):
            self.error = self.error or 'the power chip is spoken to without the lock'

    # ------------------------------------------------------------------ threads: the test's own, and the driver's
    def go_on(self, t):
        """Thread t runs until it has to wait. Only the test's own thread hands the processor over."""
        uc, saved = self.uc, self.uc.context_save()
        if isinstance(t.at, int):
            start = t.at
            uc.reg_write(UC_ARM_REG_R0, t.context)
            uc.reg_write(UC_ARM_REG_SP, t.stack + THREAD_STACK_BYTES - 16)
            uc.reg_write(UC_ARM_REG_LR, TRAP | 1)
        else:
            uc.context_restore(t.at)
            start = uc.reg_read(UC_ARM_REG_PC) | 1
        level, self.irql = self.irql, 0
        self.thread, self.depth = t, self.depth + 1
        try:
            uc.emu_start(start, TRAP)
        except Exception as e:                                  # noqa: BLE001
            self.error = self.error or f'{e} at {self.where(uc.reg_read(UC_ARM_REG_PC))}'
        self.thread, self.depth, self.irql = self.main, self.depth - 1, level
        uc.context_restore(saved)
        if self.error:
            raise self.error if isinstance(self.error, Exception) else Fault(self.error)

    def step(self, until):
        """One thread goes on, or some time goes by. False: nothing will ever happen."""
        self.at_most(0, 'another thread')
        for t in sorted(self.threads, key=lambda t: t is self.last_run):
            if not t.ended and (t.waits is None or self.signaled(t.waits, t) or t.until is not None and t.until <= self.now):
                self.last_run = t
                self.go_on(t)
                return True
        ends = [t.until for t in self.threads if not t.ended and t.until is not None] + ([until] if until is not None else [])
        if not ends:
            return False
        self.go(max(min(50, min(ends) - self.now), 1))
        return True

    def asleep(self):
        """The worker, which is the first thread, waits for something that will not come by itself."""
        return not self.threads or (t := self.threads[0]).ended or \
            t.waits is not None and t.forever and not self.signaled(t.waits, t)

    def signaled(self, a, t):
        if a == 'time':
            return False
        kind, state, _ = self.objects[a]
        if a == self.bus and self.bus_kept:
            return False
        return state in (None, t) if kind == 'mutex' else state

    def take(self, a):
        o = self.objects[a]
        if o[0] == 'mutex':
            o[1], o[2] = self.thread, o[2] + 1
        elif o[0] == 'synchronization':
            o[1] = False

    def wait(self, a, us):
        t = self.thread
        if self.signaled(a, t):
            t.waits = t.until = None
            self.take(a)
            return OK
        if us == 0:
            return TIMEOUT
        if us is None and a == self.bus and self.bus_kept:
            raise Fault('a wait without an end for a lock of others')
        if t is self.main:
            until = None if us is None else self.now + us
            most = self.now + 20000000
            while not self.signaled(a, t):
                if until is not None and self.now >= until:
                    return TIMEOUT
                if not self.step(until) or us is None and self.now > most:
                    raise Fault(f'a wait that never ends, from {self.where(self.uc.reg_read(UC_ARM_REG_LR))}')
            self.take(a)
            return OK
        if t.waits is None:                                     # the same call is made again when it goes on
            t.waits, t.until, t.forever = a, None if us is None else self.now + us, us is None or us >= 1000000
        elif t.until is not None and self.now >= t.until:
            t.waits = t.until = None
            return TIMEOUT
        t.at = self.uc.context_save()
        self.uc.emu_stop()

    def w_KeWaitForSingleObject(self):
        a, _, _, _, limit = self.args(5)
        us = max(-s64(*struct.unpack('<2I', self.read(limit, 8))) // 10, 0) if limit else None
        self.at_most(2 if us == 0 else 0, 'a wait')
        if a not in self.objects:
            raise Fault(f'a wait for something that is no object, from {self.where(self.uc.reg_read(UC_ARM_REG_LR))}')
        return self.wait(a, us)

    def w_KeDelayExecutionThread(self):
        self.at_most(0, 'a sleep')
        self.wait('time', max(-s64(*struct.unpack('<2I', self.read(self.arg(2), 8))) // 10, 1))

    def w_KeStallExecutionProcessor(self): self.go(self.arg(0))
    def w_KeGetCurrentThread(self): return 0x7777
    def w_KeSetPriorityThread(self): return 8
    def w_KeGetCurrentIrql(self): return self.irql

    def w_PsCreateSystemThread(self):
        self.at_most(0, 'a new thread')
        n = len(self.threads)
        t = Thread(self.arg(5), self.arg(6), THREAD_STACKS + n * 0x10000, 0x8888 + 16 * n)
        self.uc.mem_map(t.stack, THREAD_STACK_BYTES)
        self.threads.append(t)
        self.put32(self.arg(0), self.handle(['thread', t.thing]))
        self.objects[t.thing] = ['notification', False, 0]

    def w_PsTerminateSystemThread(self):
        if any(o[0] == 'mutex' and o[1] is self.thread for o in self.objects.values()):
            raise Fault('a thread ends with a mutex')
        self.thread.ended = True
        self.objects[self.thread.thing][1] = True
        self.uc.emu_stop()

    def w_ObReferenceObjectByHandle(self):
        self.put32(self.arg(4), self.handles[self.arg(0)][1])

    def w_ObfDereferenceObject(self): pass

    # ------------------------------------------------------------------ events, locks
    def w_KeInitializeEvent(self):
        a, kind, state = self.args(3)
        self.objects[a] = ['synchronization' if kind == 1 else 'notification', bool(state & 255), 0]

    def w_KeSetEvent(self):
        self.at_most(2, 'KeSetEvent')
        self.objects[self.arg(0)][1] = True

    # calls that Windows makes later, at level 2
    def w_KeInitializeDpc(self): self.put32(self.arg(0), 0x13, self.arg(1), self.arg(2))

    def w_KeInsertQueueDpc(self):
        a = self.arg(0)
        if any(d[0] == a for d in self.dpcs):
            return 0
        self.dpcs.append((a, self.u32(a + 4), self.u32(a + 8)))
        self.deferred()
        return 1

    def w_KeRemoveQueueDpc(self):
        before = len(self.dpcs)
        self.dpcs = [d for d in self.dpcs if d[0] != self.arg(0)]
        return before != len(self.dpcs)

    def w_KeFlushQueuedDpcs(self):
        self.at_most(0, 'KeFlushQueuedDpcs')
        self.deferred()

    def w_KfRaiseIrql(self):
        old, self.irql = self.irql, self.arg(0)
        if self.irql < old:
            raise Fault('raised to a lower level')
        return old

    def w_KfLowerIrql(self):
        if self.irql < self.arg(0):
            raise Fault('lowered to a higher level')
        self.irql = self.arg(0)
        self.deferred()

    def w_KeAcquireSpinLockAtDpcLevel(self):
        if self.irql < 2 or self.spin[self.arg(0)]:
            raise Fault('a spin lock at a low level, or taken already')
        self.spin[self.arg(0)] = True

    def w_KeReleaseSpinLockFromDpcLevel(self):
        if self.irql < 2 or not self.spin[self.arg(0)]:
            raise Fault('a spin lock that nobody has')
        self.spin[self.arg(0)] = False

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

    def w_KeQuerySystemTimePrecise(self): self.write(self.arg(0), struct.pack('<Q', 134113536000000000 + self.now * 10))

    # ------------------------------------------------------------------ who is calling
    def w_IoGetCurrentProcess(self): return 0x5a00
    def w_PsGetCurrentProcessId(self): return 4 * len(self.program)

    def w_PsGetProcessImageFileName(self):
        if self.arg(0) != 0x5a00:
            raise Fault('another process')
        self.write(CELLS + 0xc0, self.program.encode()[:15] + b'\0')
        return CELLS + 0xc0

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
        if count > 8 << 20 and not (count == 12 << 20 and self.screen and self.screen.second):  # Windows has been running for a while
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

    def w_MmMapIoSpaceEx(self):
        self.at_most(2, 'MmMapIoSpaceEx')
        pa, high, count, how = self.args(4)
        if not self.screen or high:
            raise Fault(f'nothing is at {high:x}{pa:08x}')
        if RAM <= pa < RAM + RAM_BYTES:
            if pa != self.screen.base or count != 12 << 20 or how != 0x404 or pa in self.frames:
                raise Fault('the first picture mapped in a wrong way')
            self.frames.add(pa)
            return pa
        return self.screen.hw.map(pa, count, how)

    def w_MmUnmapIoSpace(self):
        va, count = self.args(2)
        if va in self.frames:
            if count != 12 << 20:
                raise Fault('another size')
            return self.frames.remove(va)
        if self.screen and va in self.screen.hw.mapped:
            return self.screen.hw.unmap(va, count)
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
        if self.key_name(name) not in self.keys:
            return NOT_FOUND
        self.put32(self.arg(0), self.handle(['key', name, self.arg(1)]))

    def keys_closed(self):
        left = [h[1] for h in self.handles.values() if h and h[0] == 'key']
        if left:
            self.failed.append(f'a key is left open: {left}')

    def lies(self, rotation, quarters):
        """Windows writes down how the desktop lies, for our panel and long ago for the other driver's."""
        size = (2048, 1536) if quarters & 1 else (1536, 2048)
        old = dict(zip(('DefaultSettings.XResolution', 'DefaultSettings.YResolution', 'DefaultSettings.Orientation'), (1440, 1080, 3)))
        for key, values in ((OLD_MONITOR + r'\00', {'PrimSurfSize.cx': 1440}), (OLD_MONITOR + r'\00\00', {'Rotation': 4, 'Scaling': 3}), (OLD_PROGRAMS, old),
                            (MONITOR + r'\00', {'PrimSurfSize.cx': 1536, 'PrimSurfSize.cy': 2048}), (MONITOR + r'\00\00', {'Rotation': rotation, 'Scaling': 3}),
                            (PROGRAMS, {'DefaultSettings.BitsPerPel': 32, 'DefaultSettings.XResolution': size[0], 'DefaultSettings.YResolution': size[1],
                                        'DefaultSettings.Orientation': quarters})):
            self.tree[key] = dict(values)
            parts = key.upper().split('\\')
            self.keys |= {'\\'.join(parts[:n]) for n in range(5, len(parts) + 1)}

    def sideways(self):
        """How many of the two places say that the desktop on our panel is not upright."""
        return (self.tree[MONITOR + r'\00\00']['Rotation'] != 1) + (self.tree[PROGRAMS]['DefaultSettings.Orientation'] != 0)

    def values(self, handle, right):
        """The values of a key of the tree, if it is one, and opened for this."""
        _, name, access = self.handles[handle]
        found = [k for k in self.tree if k.upper() == name.upper()]
        if found and not access & right:
            raise Fault(f'{name} is not open for this: {access:#x}')
        return self.tree[found[0]] if found else None

    def w_ZwEnumerateKey(self):
        self.at_most(0, 'the registry')
        h, index, kind, data, count, result = self.args(6)
        _, name, access = self.handles[h]
        if kind or count < 24 or not access & 8:
            raise Fault(f'keys listed in another way: {kind}, {count}, {access:#x}')
        above = name.upper() + '\\'
        there = sorted({k[len(above):].split('\\')[0] for k in self.tree if k.upper().startswith(above)})
        if index >= len(there):
            return NO_MORE
        text = there[index].encode('utf-16le')
        self.put32(result, 16 + len(text))
        self.write(data, (struct.pack('<QII', 0, 0, len(text)) + text)[:count])
        return OK if 16 + len(text) <= count else 0x80000005

    def w_RtlPrefixUnicodeString(self):
        a, b, any_case = self.args(3)
        a, b = self.unicode(a), self.unicode(b)
        return int(b.upper().startswith(a.upper()) if any_case else b.startswith(a))

    def key_name(self, name):
        """Capitals or not is one name. Where the service is written down does not matter here."""
        name = name.upper()
        at = name.find('\\' + SERVICE.upper())
        return name[at:] if at >= 0 else name

    def make_key(self, name):
        """Only the last part of a name is made; what is above it has to be there."""
        name = self.key_name(name)
        if name not in self.keys and (name.rsplit('\\', 1)[0] not in self.keys or name == self.forbidden):
            return NOT_FOUND
        self.keys.add(name)
        return OK

    def w_ZwCreateKey(self):
        self.at_most(0, 'the registry')
        name = self.named(self.arg(2))
        if self.make_key(name):
            return NOT_FOUND
        self.put32(self.arg(0), self.handle(['key', name, self.arg(1)]))

    def graphics_kernel_enters(self, screen):
        """What dxgkrnl does after StartDevice for every adapter with a screen, and what stopped version 4 on the tablet."""
        if not screen:
            if VIDEO.upper() in self.keys:
                raise Fault('a key for the screen that nobody wants')
        elif self.make_key(VIDEO + r'\{62C96E59-00E2-11F2-8F36-91876C1F66BD}'):
            raise Fault('Windows stops the device: c0000034, there is no key Control\\Video')

    def w_ZwSetValueKey(self):
        self.at_most(0, 'the registry')
        h, name, _, kind, data, count = self.args(6)
        values = self.values(h, 2)
        if values is not None:
            name = self.unicode(name)
            if self.refuse_values:
                return REFUSED
            if kind != 4 or count != 4 or name not in values or values[name] == self.u32(data):
                raise Fault(f'{name} is written in another way, or for nothing')
            values[name] = self.u32(data)
            self.written += 1
            return OK
        place = self.handles[h][1].rsplit('\\', 1)[1], self.unicode(name)
        if any(k != place and [x.upper() for x in k] == [x.upper() for x in place] for k in self.registry):
            raise Fault(f'two things are written down under one name: {place}')
        self.registry[place] = kind, self.read(data, count)

    def w_ZwQueryValueKey(self):
        self.at_most(0, 'the registry')
        h, name, kind, data, count, result = self.args(6)
        name, values = self.unicode(name), self.values(h, 1)
        if values is None:
            values = self.settings
        if name not in values:
            return NOT_FOUND
        if kind != 2 or count < 16:
            raise Fault('a value read in another way')
        self.put32(data, 0, 4, 4, values[name])
        self.put32(result, 16)

    def w_ZwCreateFile(self):
        self.at_most(0, 'a file')
        name, how = self.named(self.arg(2)), self.arg(7)
        if self.refused_file and self.refused_file in name:
            return 0xc0000022
        if name not in self.files:
            if how == 1:
                return NOT_FOUND
            self.files[name] = b''
        self.put32(self.arg(0), self.handle(['file', name]))

    def w_ZwQueryInformationFile(self):
        self.write(self.arg(2), struct.pack('<QQIBBH', 0, len(self.files[self.handles[self.arg(0)][1]]), 1, 0, 0, 0))

    def file_place(self):
        """Where in the file. Without the cache of Windows only whole blocks from whole pages can go to a card."""
        at = self.arg(7)
        if not at:
            return 0
        low, high = struct.unpack('<2I', self.read(at, 8))
        if high or low % 4096 or self.arg(6) % 4096 or self.arg(5) % 4096:
            raise Fault('a file is not used in whole blocks')
        return low

    def w_ZwReadFile(self):
        self.at_most(0, 'a file')
        at = self.file_place()
        data = self.files[self.handles[self.arg(0)][1]][at:at + self.arg(6)]
        if not data:
            return END_OF_FILE
        self.write(self.arg(5), data)
        self.put32(self.arg(4), 0, len(data))

    def w_ZwWriteFile(self):
        self.at_most(0, 'a file')
        name, at = self.handles[self.arg(0)][1], self.file_place()
        if self.over:
            self.failed.append(f'{name.split(chr(92))[-1]} is written after Windows has ended the file systems')
        old, new = self.files[name], self.read(self.arg(5), self.arg(6))
        self.files[name] = old[:at].ljust(at, b'\0') + new + old[at + len(new):]
        self.stores += 1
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

    # ------------------------------------------------------------------ the rest of what a driver with a screen wants
    def w_ZwQuerySystemInformation(self):
        kind, data, count = self.args(3)
        self.write(data, self.screen.hw.boot_picture()[:count])

    def w_ExCreateCallback(self):
        name = self.unicode(self.u32(self.arg(1) + 8))
        if name != r'\Callback\PowerState':
            raise Fault('another callback: ' + name)
        self.put32(self.arg(0), 0x9a9a)

    def w_ExRegisterCallback(self):
        if self.arg(0) != 0x9a9a or self.screen.callback:
            raise Fault('registered in a wrong way')
        self.screen.callback = self.arg(1), self.arg(2)
        return 0x9b9b

    def w_ExUnregisterCallback(self):
        if self.arg(0) != 0x9b9b or not self.screen.callback:
            raise Fault('nothing was registered')
        self.screen.callback = None

    def w_PoDisableSleepStates(self):
        self.awake += 1
        self.put32(self.arg(2), 0x9c9c)

    def w_PoReenableSleepStates(self):
        if self.arg(0) != 0x9c9c:
            raise Fault('another handle')
        self.awake -= 1

    # ------------------------------------------------------------------ what whole.c and desktop.c ask for
    def w_Let(self):
        while not self.asleep():
            self.step(None)

    def w_Later(self):
        until = self.now + self.arg(0) * 1000
        while self.now < until:
            self.step(until)
        self.w_Let()

    def w_Screen(self): return self.screen.ask(self.arg(0), self.arg(1))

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
            if IMPATIENT:
                raise Fault('that is enough')

    def w_Ask(self):
        bus = self.bus and (1 if self.objects[self.bus][1] else 2)
        return [self.model.model_blits(), not self.model.model_off(), self.model.model_on(), self.fine, bus, self.model.model_mhz(),
                self.model.model_fastest(), self.heat][self.arg(0)]

    def w_Set(self):
        what, v = self.args(2)
        if what == 1:
            self.names_wanted = bool(v)
        elif what == 2:
            self.settings.pop('HybridDiscrete', None)
            if v != 2:
                self.settings['HybridDiscrete'] = v
        elif what == 3:
            self.bus_kept = not v
        elif what in (4, 5):
            self.heat, self.armed = (v, self.armed) if what == 4 else (self.heat, v)
            self.model.model_heat(int(self.heat != 0), self.armed, self.heat)
        elif what == 6:
            self.model.model_complain()


def run(work, driver, what, files=None, change=None):
    """what: False, True: without the screen, and the interrupts of the GPU come or not. 'desktop', 'one picture': a session with the
    screen, with and without memory for a second picture. 'start', 'end': one start of Windows, and the tablet is switched off by
    force, or shut down; files: those of the last one."""
    w = Windows(work, driver, what is True)
    if files:
        w.files.update(files)
    w.screen = screen.Screen(w, w.pages(12 << 8))
    if what in (False, True):
        del w.settings['Desktop']                               # the setting is not there: without the screen
    if change:
        change(w)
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
        if what in (False, True):
            w.call(w.exports['Test'], entry | 1, int(what))
        elif what in ('desktop', 'one picture'):
            w.call(w.exports['Desktop'], entry | 1, int(what == 'desktop'))
        elif what in MISSING:
            if what == 'never':
                w.settings['Replug'] = 0
            w.call(w.exports['Missing'], entry | 1, MISSING.index(what))
            return dict(what=what, checks=w.checks, failed=w.failed, history=w.files[HISTORY].rstrip(b'\0').hex(), looks=w.screen.looks,
                        frames=w.screen.hw.taken, seconds_of_the_tablet=round(w.now / 1e6, 1), stores=w.stores,
                        screen=w.registry['Record', 'Screen'][1].hex())
        elif what in DROPS:
            w.lies(4, 3)
            w.settings.update({'the plug stays in': {'Replug': 0}, 'the setting "as it was"': {'Upright': 0}}.get(what, {}))
            w.call(w.exports['Dropped'], entry | 1, DROPS.index(what))
            w.keys_closed()
            return dict(what=what, checks=w.checks, failed=w.failed, history=w.files[HISTORY].rstrip(b'\0').hex(), looks=w.screen.looks,
                        frames=w.screen.hw.taken, seconds_of_the_tablet=round(w.now / 1e6, 1), stores=w.stores,
                        screen=w.registry['Record', 'Screen'][1].hex())
        elif what in SPEEDS:
            if what == 'slow and fast':
                w.settings.update(ClockMax=700, ClockMin=400)
            w.call(w.exports['Fast'], entry | 1, SPEEDS.index(what))
        else:
            w.call(w.exports['Begin'], entry | 1, 2 if what == 'end' else 1)
            w.keys_closed()
            return dict(fastest=w.model.model_fastest(), tree=w.tree, written=w.written, result=w.screen.result, files={k: v for k, v in w.files.items() if k.endswith('.dat')}, failed=w.failed,
                        checks=w.checks, registry=w.registry)
    except Exception as e:                                      # noqa: BLE001
        problem = f'{type(e).__name__}: {e}; {w.way(6)}'
        if what in ('start', 'end'):
            return dict(result=None, failed=[problem], checks=0, files={})
        if what in (*MISSING, *DROPS):
            return dict(what=what, checks=w.checks, failed=[*w.failed, problem])
    left = {k: n for k, n in w.pool.items()}
    if not problem:
        for wrong, thing in ((left, 'pool memory is left'), (w.contiguous, 'contiguous memory is left'), (w.mapped, 'registers are left mapped'),
                            (w.irql, 'the level is not 0'), (w.fine, 'the clock is left fine'), (any(w.spin.values()), 'a spin lock is left'),
                            ([h for h in w.handles.values() if h and h[0] == 'file'], 'a file is left open'),
                            ([h for h in w.handles.values() if h and h[0] == 'key'], 'a key is left open'),
                            (not all(t.ended for t in w.threads), 'a thread is still there'), (w.awake, 'sleep is still forbidden'),
                            (w.frames or w.screen.hw.mapped, 'the screen is left mapped'), (w.screen.callback, 'the notice of the shutdown is left'), (not w.model.model_off(), 'the GPU is not off')):
            if wrong:
                w.failed.append(f'{thing}: {wrong}')
    if what in ('desktop', 'one picture'):
        w.failed += long_history(w.files.get(HISTORY, b''))
    trouble = (ctypes.c_char * 200).in_dll(w.model, 'trouble')
    record = {n: (v[1] if len(v[1]) != 4 else int.from_bytes(v[1], 'little')) for (k, n), v in w.registry.items() if k == 'Record'}
    return dict(what=what, interrupts=what is True, looks=w.screen.looks, frames=w.screen.hw.taken, checks=w.checks, failed=w.failed, problem=problem, came=w.interrupted,
                trouble=trouble.value.decode(), troubles=ctypes.c_uint32.in_dll(w.model, 'troubles').value,
                pictures=w.model.model_blits(), history=w.files.get(HISTORY, b'').rstrip(b'\0').hex(), seconds_of_the_tablet=round(w.now / 1e6, 1), made_fine=w.finer,
                record={n: v.hex() if isinstance(v, bytes) else v for n, v in record.items()})


def long_history(data):
    """More than one page of lines: all of them can be found, and no kind takes the place of the others."""
    there = sum(data[at + 4:at + 6] != b'\0\0' for at in range(32, len(data), 32))
    parts = record.history(data)
    lines = parts[0]['lines'] if parts else []
    most = max([[l['kind'] for l in lines].count(k) for k in ('ENUM', 'SUPPORTED', 'WISH', 'FLIP')], default=0)
    shown = {l['b'] for l in lines if l['kind'] == 'FLIP' and l['b']} <= {l['b'] & ~3 for l in lines if l['kind'] == 'PICTURE'}
    return [] if len(lines) == there > 150 and most == 40 and shown else [f'history: {len(lines)} lines of {there}, up to {most} of a kind, {shown}']


MISSING = ['helps', 'does not help', 'black to the end', 'never', 'no desktop program']       # as desktop.c counts them
DROPS = ['signed out while sideways', 'sideways again and again', 'dropped while upright', 'the plug stays in', 'the setting "as it was"', 'another size while sideways']
SPEEDS = ['fast', 'slow and fast']                             # as desktop.c counts them
HISTORY = r'\SystemRoot\System32\drivers\mochagpu-history.dat'
LATCH = r'\SystemRoot\System32\drivers\mochagpu.dat'
SCREEN, ALONE, NOTHING = 1, 0, 2


def starts(work, driver, which='starts'):
    """One start of Windows after the other, and what the file on the card makes of them: with the screen, without it, or not at all."""
    checks, wrong, files = 0, [], {}

    def start(expected, what, how='start', change=None):
        nonlocal checks, files
        if IMPATIENT and wrong:
            raise Ended
        r = run(work, driver, how, files, change)
        checks += 1 + r['checks']
        wrong.extend(f'{what}: {x}' for x in r['failed'])
        if r['result'] != expected:
            wrong.append(f'{what}: {r["result"]} instead of {expected}')
        if r['result'] is None:
            raise Ended
        files = r['files']
        return r

    def words(): return list(struct.unpack_from('<12I', files[LATCH]))
    def put(**v):
        now = words()
        for k, x in v.items():
            now[dict(unfinished=2, proven=4, open=6, shown=7, fast=9, swift=10)[k]] = x
        files[LATCH] = struct.pack('<12I', *now) + files[LATCH][48:]

    try:
        STORIES[which](start, put, words, wrong, lambda: files.clear(), lambda: files)
    except Ended:
        pass
    return dict(what=which, checks=checks, failed=wrong)


class Ended(Exception):
    pass


def story_latch(start, put, words, wrong, new, files_of):
    # a build that nobody has seen: the user switches the tablet off by force
    start(SCREEN, 'the first start')
    put(unfinished=0)                                           # it ran for longer than half a minute
    start(ALONE, 'after a first one that ended badly')
    put(unfinished=0)
    start(ALONE, 'and it stays so', 'end')
    put(unfinished=0)
    start(SCREEN, 'the setting "always"', change=lambda w: w.settings.update(Desktop=2))
    put(unfinished=0)
    new()
    start(SCREEN, 'the file is deleted', 'end')
    if words()[6:8] != [0, 1]:
        wrong.append(f'after the shutdown: {words()}')
    # a build that has shown the desktop: one bad end does not count, two in a row do, and then it tries again
    put(unfinished=0)
    start(SCREEN, 'after a good end')
    put(unfinished=0)
    start(SCREEN, 'after one bad end')
    put(unfinished=0)
    start(ALONE, 'after two')
    put(unfinished=0)
    start(SCREEN, 'and again')
    put(unfinished=0)
    start(ALONE, 'which has only one try')
    put(unfinished=0)
    start(ALONE, 'the setting "never"', change=lambda w: w.settings.update(Desktop=0))
    new()
    start(ALONE, 'no such setting', change=lambda w: w.settings.pop('Desktop'))
    new()


def story_wrong(start, put, words, wrong, new, files_of):
    # what is wrong before the screen is taken: the start fails, so the other driver has the screen, and the next one is without
    def no_firmware(w): del w.files[r'\SystemRoot\System32\drivers\NETB_img.bin']
    def other_panel(w): w.screen.hw.new[0x705] = w.screen.hw.active[0x705] = 1080 << 16 | 1920
    def no_clock(w): w.screen.hw.clock = 0
    def refused(w): w.screen.refused = 0xc00000bb
    def no_key(w): w.forbidden = VIDEO.upper()
    new()
    start(ALONE, 'Windows refuses the key for the screen', change=no_key)
    for change in (no_firmware, other_panel, no_clock, refused):
        new()
        start(NOTHING, change.__name__, change=change)
        start(ALONE, 'after ' + change.__name__, change=change)
    # the GPU itself is not trusted: then neither is the screen
    new()
    start(SCREEN, 'new')
    put(unfinished=1, open=0)
    start(NOTHING, 'after a start that did not come to its end')


def story_history(start, put, words, wrong, new, files_of):
    # nothing depends on the file with the history
    def no_history(w): w.refused_file = 'mochagpu-history'
    new()
    start(SCREEN, 'no file for the history', change=no_history)
    # the last eight starts are in it
    new()
    for n in range(1, 11):
        start(SCREEN, f'start {n} of a row', 'end' if n % 3 else 'start')
        put(unfinished=0)
        parts = record.history(files_of().get(HISTORY, b''))
        if [p['start'] for p in parts] != list(range(max(1, n - 7), n + 1)):
            wrong.append(f'history: {[p["start"] for p in parts]} at start {n}')
        last = {l['kind'] for l in parts[-1]['lines']} if parts else set()
        if not {'BEGIN', 'PROCESS', 'DEVICE', 'PICTURE', 'COMMIT', 'VISIBLE', 'FLIP', 'WISH'} <= last:
            wrong.append(f'history: only {sorted(last)}')


def story_clock(start, put, words, wrong, new, files_of):
    # a tablet that stands still because of the clock is switched off by force: the next time it is slow
    def warm(w):
        w.heat, w.armed = 40000, 1
        w.model.model_heat(1, 1, w.heat)

    def expect(what, mhz, fast, swift, slowed, how='start'):
        r = start(SCREEN, what, how, change=warm)
        put(unfinished=0, open=0, shown=1)                      # the desktop is another story
        if r['fastest'] != mhz or words()[9:12] != [fast, swift, slowed]:
            wrong.append(f'{what}: {r["fastest"]} MHz, {words()[9:12]}')
    expect('the first start', 852, 1, 0, 0)
    expect('after a first one that ended badly', 252, 1, 0, 1)
    expect('and it stays so', 252, 0, 0, 2, 'end')
    expect('until one has ended well', 852, 0, 1, 2, 'end')
    expect('after a good end', 852, 1, 1, 2)
    expect('after one bad end', 852, 2, 1, 2)
    expect('after two', 252, 2, 1, 3)
    expect('and it ends well', 252, 0, 1, 4, 'end')
    expect('and again', 852, 0, 1, 4, 'end')
    # as cold as it is, nobody measures it: then it is no try that has gone well
    new()
    start(SCREEN, 'nobody measures', 'end')
    if words()[9:12] != [0, 0, 0]:
        wrong.append(f'nobody measures: {words()}')
    put(unfinished=0)
    start(ALONE, 'without the screen', change=lambda w: (warm(w), w.settings.update(Desktop=0)))
    if words()[9:12] != [0, 0, 0]:
        wrong.append(f'without the screen: {words()}')


def story_sideways(start, put, words, wrong, new, files_of):
    # how Windows wrote the desktop down when it ended last, and what it finds when it begins
    def noted():
        lines = [l for l in record.history(files_of()[HISTORY])[-1]['lines'] if l['kind'] == 'UPRIGHT']
        return [(l['a'], l['b']) for l in lines]

    def expect(what, change, turn, quarters, size, writes, note, result=SCREEN):
        new()
        r = start(result, what, change=change)
        put(unfinished=0)
        tree = r['tree']
        found = [tree[MONITOR + r'\00\00']['Rotation'], *(tree[PROGRAMS]['DefaultSettings.' + n] for n in ('Orientation', 'XResolution', 'YResolution'))]
        old = [tree[OLD_MONITOR + r'\00\00']['Rotation'], *(tree[OLD_PROGRAMS]['DefaultSettings.' + n] for n in ('Orientation', 'XResolution', 'YResolution'))]
        if found != [turn, quarters, *size] or old != [4, 3, 1440, 1080] or r['written'] != writes or (result == SCREEN and noted() != [note]):
            wrong.append(f'{what}: {found}, {old}, {r["written"]} written, {noted() if result == SCREEN else None}')

    def lies(*how, **more):
        def change(w):
            w.lies(*how)
            w.settings.update(more.get('settings', {}))
            w.refuse_values = more.get('refuse', False)
        return change
    upright, across = (1536, 2048), (2048, 1536)
    expect('a quarter to the left', lies(2, 1), 1, 0, upright, 4, (2, 0))
    expect('a quarter to the right', lies(4, 3), 1, 0, upright, 4, (2, 0))
    expect('upside down', lies(3, 2), 1, 0, upright, 2, (2, 0))
    expect('upright', lies(1, 0), 1, 0, upright, 0, (0, 0))
    expect('only the programs\' place', lies(1, 3), 1, 0, upright, 3, (1, 0))
    expect('only the kernel\'s place', lies(4, 0), 1, 0, upright, 1, (1, 0))
    expect('Windows wants to keep it', lies(4, 3, refuse=True), 4, 3, across, 0, (0, REFUSED))
    expect('the setting "as it was"', lies(4, 3, settings={'Upright': 0}), 4, 3, across, 0, (0, 0))
    expect('the other driver has the screen', lies(4, 3, settings={'Desktop': 0}), 4, 3, across, 0, None, ALONE)
    new()
    start(SCREEN, 'nothing is written down yet')
    if noted() != [(0, 0)]:
        wrong.append(f'nothing is written down yet: {noted()}')


STORIES = {'starts with a fast clock': story_clock, 'starts sideways': story_sideways, 'starts': story_latch, 'starts that fail': story_wrong, 'history of starts': story_history}


def good(r):
    if r['what'] in STORIES:
        return not r['failed'] and r['checks'] > 100
    if r['what'] in (*MISSING, *DROPS):
        return not r['failed'] and r['checks'] > 20
    return not r['failed'] and not r['problem'] and not r['troubles'] and r['checks'] > 200 and (r['what'] in (False, True, *SPEEDS) or r['looks'] > 30)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('folder', nargs='?', type=Path, default=build.OUT)
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--only', help='False, True, desktop, "one picture", starts ...')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-whole-') as tmp:
        work = Path(tmp)
        compile_all(work)
        with ProcessPoolExecutor(6) as pool:
            jobs = [pool.submit(run, work, args.folder / 'mochagpu.sys', i) for i in ('desktop', 'one picture', False, True, *SPEEDS, *MISSING, *DROPS)
                    if not args.only or args.only == str(i)]
            jobs += [pool.submit(starts, work, args.folder / 'mochagpu.sys', i) for i in STORIES if args.only in (None, i)]
            results = [f.result() for f in jobs]
    if args.json:
        print(json.dumps(results, indent=1))
    else:
        for r in results:
            if r['what'] in MISSING:
                print(f'the desktop does not come, {r["what"]}: {r["checks"]} checks, {len(r["failed"])} not true')
            elif r['what'] in DROPS:
                print(f'the desktop program drops its picture, {r["what"]}: {r["checks"]} checks, {len(r["failed"])} not true')
            elif r['what'] in STORIES:
                print(f'{r["what"]}: {r["checks"]} checks, {len(r["failed"])} not true')
            else:
                name = r['what'] if isinstance(r['what'], str) else 'interrupts come' if r['what'] else 'interrupts never come'
                print(f'{name}: {r["checks"]} checks, {len(r["failed"])} not true, {r["came"]} interrupts, {r["pictures"]} rectangles '
                      f'drawn, {r["frames"]} frames, {r["looks"]} looks at the panel, {r["seconds_of_the_tablet"]} s of virtual time')
            for line in [*r['failed'][:12], *filter(None, [r.get('problem'), r.get('trouble')])]:
                print('  ', line)
    if not all(map(good, results)):
        raise SystemExit('FAIL')
    print('OK')


if __name__ == '__main__':
    main()

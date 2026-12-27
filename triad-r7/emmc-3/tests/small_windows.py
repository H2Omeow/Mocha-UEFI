"""A small Windows in an ARM emulator, enough to run drivers of 15035 as they are: threads, locks, timers, interrupts, IRPs, plug and play, the registry.

ntoskrnl.exe of 15035 is in memory too. What only works on memory runs from it; what needs a processor of its own or the hardware is modelled here, at the
address of the real function, so calls from inside ntoskrnl.exe come here as well. A function that is neither ends the test with its name.

Every thread has a processor of its own, and so have the interrupts of devices and the clock. A DPC runs on the processor where it was queued: one after the
other, and before anything else there. They change at calls into the kernel and at registers: with a seed at random, otherwise an interrupt or a DPC goes first.
The clock only moves when somebody uses time."""
import collections
import glob
import random
import re
import struct
import sys

if sys.flags.isolated: sys.path += glob.glob('<home>/.local/lib/python3*/site-packages')
import pefile
from unicorn import Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3)

R = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
STUB, POOL, STACKS, IO, SHARED = 0x01800000, 0x02000000, 0x06000000, 0x40000000, 0xffff9000
POOL_SIZE, STACK_SIZE, STACK_COUNT = 0x3000000, 0x3000, 200         # 12 KB, as a kernel thread has
RETURN, BACK = STUB + 0xff00, STUB + 0xff40
OK, PENDING, MORE, NO_MEMORY, NOT_FOUND, NOT_SUPPORTED, TIMEOUT, ALERTED = 0, 0x103, 0xc0000016, 0xc000009a, 0xc0000034, 0xc00000bb, 0x102, 0x101
CREATE, CLOSE, DEVICE_CONTROL, INTERNAL, SHUTDOWN, POWER, SYSTEM_CONTROL, PNP = 0, 2, 0xe, 0xf, 0x10, 0x16, 0x17, 0x1b
START, QUERY_REMOVE, REMOVE, CANCEL_REMOVE, STOP, QUERY_STOP, CANCEL_STOP, QUERY_RELATIONS, QUERY_INTERFACE, QUERY_CAPABILITIES = range(10)
QUERY_ID, SURPRISE = 0x13, 0x17
IRP_SIZE, LOCATION = 0x70, 0x28
PASSIVE = {'IoOpenDeviceRegistryKey', 'ZwOpenKey', 'ZwQueryValueKey', 'ZwSetValueKey', 'ZwFlushKey', 'ZwClose', 'PsCreateSystemThread', 'ZwWaitForSingleObject', 'IoConnectInterruptEx',
           'IoCreateDevice', 'IoRegisterDeviceInterface', 'IoSetDeviceInterfaceState', 'MmMapIoSpaceEx', 'IoGetDeviceProperty', 'KeFlushQueuedDpcs', 'IoDisconnectInterrupt', 'RtlQueryRegistryValuesEx'}
BELOW_DISPATCH = {'ExAcquireFastMutex', 'ExReleaseFastMutex', 'KeDelayExecutionThread', 'IoBuildDeviceIoControlRequest', 'IoBuildSynchronousFsdRequest'}
NATIVE = {'IoAcquireRemoveLockEx', 'IoInitializeRemoveLockEx', 'IoReleaseRemoveLockEx', 'KeInitializeDpc', 'KeInitializeEvent', 'KeInitializeSpinLock', 'RtlCompareMemory', 'RtlCopyUnicodeString',
          'RtlInitAnsiString', 'RtlInitUnicodeString', 'strlen', 'IoReuseIrp', 'IoReleaseRemoveLockAndWaitEx', '__C_specific_handler'}


def need(condition, message='wrong'):
    if not condition: raise AssertionError(message)


def signed(v, bits=64): return v - (1 << bits) if v >> bits - 1 else v


class Suspend(Exception):
    """The running thread has to wait until ready(). Then take() gives the result of the call. due: when the clock alone will make it ready."""
    def __init__(self, what, ready, take=None, due=None): self.what, self.ready, self.take, self.due = what, ready, take, due


class Elsewhere(Exception):
    """The registers are set up for another function already."""


class Thread:
    def __init__(self, name, address, args, irql, stack, cpu):
        self.name, self.address, self.args, self.irql, self.stack, self.cpu = name, address & ~1, args, irql, stack, cpu or self
        self.context = self.wait = self.result = self.at_end = self.object = None
        self.resume, self.done, self.locks, self.frames, self.deepest, self.release, self.context_at, self.alerted, self.late = 0, False, [], [], 0, None, None, False, None


class Image:
    """A PE file at the address where it is wanted."""
    def __init__(self, name, data, base=None):
        self.name, self.pe = name, pefile.PE(data=data)
        self.base = base or self.pe.OPTIONAL_HEADER.ImageBase
        self.memory = bytearray(self.pe.get_memory_mapped_image())
        delta = self.base - self.pe.OPTIONAL_HEADER.ImageBase
        if delta: self.move(delta)
        self.entry = self.base + self.pe.OPTIONAL_HEADER.AddressOfEntryPoint
        self.exports = {e.name.decode(): self.base + e.address for e in getattr(self.pe, 'DIRECTORY_ENTRY_EXPORT', None).symbols if e.name} if hasattr(self.pe, 'DIRECTORY_ENTRY_EXPORT') else {}
        self.size = (len(self.memory) + 0xfff) & ~0xfff
        config = getattr(self.pe, 'DIRECTORY_ENTRY_LOAD_CONFIG', None)
        self.cookie = config.struct.SecurityCookie - self.pe.OPTIONAL_HEADER.ImageBase if config else None

    def __contains__(self, address): return self.base <= address < self.base + self.size

    def move(self, delta):
        for block in self.pe.DIRECTORY_ENTRY_BASERELOC:
            for r in block.entries:
                if r.type == 3: struct.pack_into('<I', self.memory, r.rva, (struct.unpack_from('<I', self.memory, r.rva)[0] + delta) & 0xffffffff)
                elif r.type == 7:           # movw and movt
                    h = list(struct.unpack_from('<4H', self.memory, r.rva))
                    halves = [(a & 15) << 12 | (a >> 10 & 1) << 11 | (b >> 12 & 7) << 8 | b & 255 for a, b in (h[:2], h[2:])]
                    v = (halves[0] | halves[1] << 16) + delta & 0xffffffff
                    for i, n in enumerate((v & 0xffff, v >> 16)):
                        h[2 * i] = h[2 * i] & ~0x40f | n >> 12 | (n >> 11 & 1) << 10
                        h[2 * i + 1] = h[2 * i + 1] & ~0x70ff | (n >> 8 & 7) << 12 | n & 255
                    struct.pack_into('<4H', self.memory, r.rva, *h)
                else: need(r.type == 0, f'relocation {r.type}')


class Windows:
    def __init__(self, kernel, seed=None):
        """kernel: ntoskrnl.exe of 15035."""
        self.random(seed)
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.reg_write(UC_ARM_REG_C1_C0_2, uc.reg_read(UC_ARM_REG_C1_C0_2) | 0xf << 20); uc.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
        for start, size in ((STUB, 0x10000), (POOL, POOL_SIZE), (STACKS, STACK_SIZE * STACK_COUNT), (SHARED, 0x1000)): uc.mem_map(start, size)
        self.ns, self.pool_next, self.pool, self.freed = 1_000_000_000, POOL, {}, {}
        self.threads, self.current, self.suspend, self.error, self.back = [], None, None, None, 0
        self.stacks = [STACKS + STACK_SIZE * n for n in range(STACK_COUNT)]
        self.images, self.hooks, self.stubs = {}, {}, {}
        self.locks, self.handles, self.queues, self.timers, self.dpcs, self.running_dpcs = {}, {}, {}, {}, {}, collections.Counter()
        self.registry, self.registry_writes, self.flushes = {}, 0, 0
        self.drivers, self.devices, self.below, self.irps, self.extensions = {}, {}, {}, {}, {}
        self.models, self.interrupts, self.windows, self.mapped, self.invalidated, self.interfaces = {}, [], [], {}, [], []
        self.framework, self.unclaimed, self.log = {}, 0, []
        self.jobs, self.lines, self.powers, self.spare, self.rests, self.properties = [], {}, [], [], 0, {}
        self.crowded, self.strange = 0, False         # so many ms a work item waits for its thread; the timers look different from those of 15035
        self.held, self.later, self.used_up = collections.Counter(), [], set()         # used_up: tags for which there is no memory
        self.next_handle, self.above, self.power_queues, self.broken = 0x80000100, {}, collections.defaultdict(collections.deque), {}        # broken: what fails, and how
        self.kernel = self.load('ntoskrnl.exe', kernel)
        uc.hook_add(UC_HOOK_CODE, self.call_out, begin=STUB, end=STUB + 0xffff)
        self.uc.mem_write(BACK, b'\x70\x47'); self.hooks[BACK] = 'back'
        for name in dir(self):          # the models take the place of the real functions
            if name in self.kernel.exports: self.take_over(self.kernel.exports[name], name)
        self.tick_shared()

    wander = False          # the interrupts come on two processors in turn, not always on the same one
    def random(self, seed): self.shuffle = random.Random(seed) if seed is not None else None

    # ---- memory ----
    def get(self, p, n=4): return int.from_bytes(self.uc.mem_read(p, n), 'little')
    def put(self, p, v, n=4): self.uc.mem_write(p, (v & (1 << 8 * n) - 1).to_bytes(n, 'little'))
    def read(self, p, n): return bytes(self.uc.mem_read(p, n))
    def write(self, p, data): self.uc.mem_write(p, bytes(data))
    def text(self, us): return self.read(self.get(us + 4), self.get(us, 2)).decode('utf-16le')
    def wide(self, p):
        n = 0
        while self.get(p + n, 2): n += 2
        return self.read(p, n).decode('utf-16le')

    def alloc(self, n, data=b'', fill=0, tag=0):
        n = max(n, len(data), 1)
        p = self.pool_next + 16; self.pool_next = (p + n + 16 + 15) & ~15
        need(self.pool_next < POOL + POOL_SIZE, 'the pool is used up')
        self.write(p, bytes([fill]) * n)
        self.write(p - 16, b'\xfd' * 16); self.write(p + n, b'\xfd' * 16)
        if data: self.write(p, data)
        self.pool[p] = n, tag
        return p

    def check(self, p):
        n = self.pool[p][0]
        need(self.read(p - 16, 16) == b'\xfd' * 16 and self.read(p + n, 16) == b'\xfd' * 16, f'written past the memory at {p:#x}, {n} bytes')

    def free(self, p):
        need(p in self.pool, f'freed, but not allocated: {p:#x}' + (' (twice)' if p in self.freed else ''))
        self.check(p); n, _ = self.pool.pop(p); self.freed[p] = n
        self.write(p, b'\xdd' * n)

    def unicode(self, text):
        raw = text.encode('utf-16le')
        p = self.alloc(8 + len(raw) + 2); self.write(p, struct.pack('<HHI', len(raw), len(raw) + 2, p + 8) + raw); return p

    # ---- images and calls into the kernel ----
    def load(self, name, data, base=None):
        image = Image(name, data, base)
        self.uc.mem_map(image.base & ~0xfff, image.size); self.write(image.base, image.memory)
        if image.cookie is not None: self.put(image.base + image.cookie, 0x15035a32)
        self.images[name.lower()] = image
        return image

    def link(self, image):
        """Connects the imports. Those of the kernel must be modelled or known to be harmless."""
        for d in image.pe.DIRECTORY_ENTRY_IMPORT:
            dll = d.dll.decode().lower()
            for i in d.imports:
                name, slot = i.name.decode(), i.address - image.pe.OPTIONAL_HEADER.ImageBase + image.base
                if dll == 'hal.dll': self.put(slot, self.stub(name)); continue
                need(dll in self.images and name in self.images[dll].exports, f'{image.name} wants {name} of {dll}')
                at = self.images[dll].exports[name]
                if dll == 'ntoskrnl.exe' and not hasattr(self, name):
                    code = any(s.VirtualAddress <= at - self.kernel.base < s.VirtualAddress + s.Misc_VirtualSize and s.Characteristics & 0x20 for s in self.kernel.pe.sections)
                    if code and name not in NATIVE: at = self.stub(name) & ~1
                self.put(slot, at | (1 if at & ~1 in self.hooks or self.executable(dll, at) else 0))

    def executable(self, dll, at):
        image = self.images[dll]
        return any(s.VirtualAddress <= at - image.base < s.VirtualAddress + s.Misc_VirtualSize and s.Characteristics & 0x20 for s in image.pe.sections)

    def take_over(self, address, name):
        address &= ~1
        if address in self.hooks: return            # two names for one function
        self.write(address, b'\x70\x47'); self.hooks[address] = name
        self.uc.hook_add(UC_HOOK_CODE, self.call_out, begin=address, end=address)

    def watch(self, address, name):
        """The function stays as it is; it is only a place where another thread may go on."""
        self.uc.hook_add(UC_HOOK_CODE, self.passing, name, begin=address & ~1, end=address & ~1)

    def stub(self, name):
        if name not in self.stubs:
            p = STUB + 4 * len(self.stubs); need(p < STUB + 0xff00, 'too many stubs')
            self.write(p, b'\x70\x47'); self.hooks[p] = name; self.stubs[name] = p | 1
        return self.stubs[name]

    def arg(self, i): return self.uc.reg_read(R[i]) if i < 4 else self.get(self.uc.reg_read(UC_ARM_REG_SP) + 4 * (i - 4))
    def arg64(self, i): return self.arg(i) | self.arg(i + 1) << 32

    def give(self, value):
        if value is not None: self.uc.reg_write(UC_ARM_REG_R0, value & 0xffffffff)

    def call_out(self, uc, address, size, unused):
        if address not in self.hooks: return
        try:
            name, t = self.hooks[address], self.current
            t.deepest = max(t.deepest, t.stack + STACK_SIZE - uc.reg_read(UC_ARM_REG_SP))
            self.back = uc.reg_read(UC_ARM_REG_LR)
            if name == 'back':
                lr, then, name = t.frames.pop()
                self.back = lr; uc.reg_write(UC_ARM_REG_LR, lr); method = lambda: then(uc.reg_read(UC_ARM_REG_R0))
            else:
                method = (lambda: self.broken[name]) if name in self.broken else getattr(self, name, None); need(method, 'not modelled: ' + name)
                need(t.irql <= (0 if name in PASSIVE else 1 if name in BELOW_DISPATCH else 15), f'{name} at IRQL {t.irql} in {t.name}')
            self.ns += 100
            try: self.give(method()); uc.reg_write(UC_ARM_REG_PC, self.back | 1)
            except Elsewhere: pass
            except Suspend as s: self.suspend = s; uc.emu_stop(); return
            if self.suspend is None and self.polite(): value = uc.reg_read(UC_ARM_REG_R0); self.suspend = Suspend('its turn', lambda: True, lambda: value); self.back = uc.reg_read(UC_ARM_REG_PC); uc.emu_stop()
        except Exception as e:
            self.error = self.error or e; uc.emu_stop()

    def passing(self, uc, address, size, name):
        self.ns += 100
        if self.shuffle is None or self.current.context_at == address: self.current.context_at = None; return
        if self.polite(): self.current.context_at = address; self.suspend = Suspend('its turn', lambda: True); self.back = address; uc.emu_stop()

    def polite(self):
        """Lets somebody else go on in between."""
        if self.shuffle: return self.shuffle.random() < .12
        return self.current.irql < 2 and any(t is not self.current and t.irql >= 2 and self.can(t) for t in self.threads)

    def invoke(self, routine, args, then, name=''):
        """The caller gets the result of then(result of routine)."""
        t = self.current
        t.frames.append((self.back, then, name))
        for r, a in zip(R, args): self.uc.reg_write(r, a & 0xffffffff)
        self.uc.reg_write(UC_ARM_REG_LR, BACK | 1); self.uc.reg_write(UC_ARM_REG_PC, routine | 1)
        raise Elsewhere

    # ---- threads ----
    def spawn(self, name, address, *args, irql=0, cpu=None):
        need(self.stacks, 'too many threads')
        t = Thread(name, address, args, irql, self.stacks.pop(0), cpu); self.threads.append(t); return t

    def can(self, t):
        if t.wait is not None and not t.wait.ready(): return False
        if self.shuffle and t.irql < 2:             # others need the processors too, so a thread sometimes has to wait for its turn
            if t.late is None: t.late = self.ns + self.shuffle.choice((0, 0, 0, 0, 15_000, 60_000))
            if self.ns < t.late: return False
        if t.name == 'interrupt': return True
        others = [x for x in self.threads if x.cpu is t.cpu and x is not t]
        if any(x.name == 'interrupt' and (x.context is not None or not x.wait or x.wait.ready()) for x in others): return False       # one that still waits for its lock has not come yet: perhaps t has it
        if t.name != 'dpc': return t.irql >= 2 or not any(x.name == 'dpc' for x in others)
        if t.context is not None: return True
        before = self.threads.index(t); return not any(x.context is not None or self.threads.index(x) < before if x.name == 'dpc' else x.irql >= 2 for x in others)

    def slice(self, t):
        uc, self.current, self.suspend, t.late = self.uc, t, None, None
        top = t.stack + STACK_SIZE - 0x40
        wait, t.wait = t.wait, None
        if t.context is None:
            if wait and wait.take: wait.take()
            for r, a in zip(R, t.args): uc.reg_write(r, a & 0xffffffff)
            for i, a in enumerate(t.args[4:]): self.put(top + 4 * i, a)
            uc.reg_write(UC_ARM_REG_SP, top); uc.reg_write(UC_ARM_REG_LR, RETURN | 1); at = t.address
            self.write(t.stack, bytes(64))
        else:
            uc.context_restore(t.context); at = t.resume
            try:
                if wait.take: self.give(wait.take())
            except Elsewhere: at = uc.reg_read(UC_ARM_REG_PC)
        self.tick_shared()
        try: uc.emu_start(at | 1, RETURN)
        except UcError as e: raise self.error or AssertionError(f'{t.name}: {e} at {self.place(uc.reg_read(UC_ARM_REG_PC))}, from {self.place(uc.reg_read(UC_ARM_REG_LR))}')
        if self.error: raise AssertionError(f'{type(self.error).__name__ if not isinstance(self.error, AssertionError) else ""} {self.error}   [{t.name}, from {self.place(self.back)}]'.strip()) from self.error
        if self.suspend: t.context, t.resume, t.wait = uc.context_save(), self.back & ~1, self.suspend; return
        need(uc.reg_read(UC_ARM_REG_PC) == RETURN and uc.reg_read(UC_ARM_REG_SP) == top, f'{t.name} did not return: {self.place(uc.reg_read(UC_ARM_REG_PC))}')
        self.finish(t, uc.reg_read(UC_ARM_REG_R0))

    def finish(self, t, result):
        if t.release: self.drop(t.release, t)
        need(not t.locks, f'{t.name} still holds {t.locks}'); need(self.read(t.stack, 64) == bytes(64), f'{t.name}: the stack is too small')
        t.done, t.result = True, result; self.threads.remove(t); self.stacks.append(t.stack)
        if t.object: self.put(t.object + 4, 1)
        if t.at_end: t.at_end(t.result)

    def place(self, address):
        for image in self.images.values():
            if address in image:
                near = max(((a, n) for n, a in image.exports.items() if a <= address), default=(0, ''))[1]
                return f'{image.name}+{address - image.base & ~1:#x}' + (f' (after {near})' if near else '')
        return f'{address:#x}'

    def tick_shared(self):
        """KUSER_SHARED_DATA: the clocks that a driver reads without a call."""
        t = self.ns // 100
        for at, v in ((8, t), (0x14, t + 0x1dc000000000000)): self.write(SHARED + at, struct.pack('<III', v & 0xffffffff, v >> 32, v >> 32))
        ticks = t // 156250
        self.write(SHARED + 0x320, struct.pack('<III', ticks & 0xffffffff, ticks >> 32, ticks >> 32))
        self.put(self.kernel.exports['KeTickCount'], ticks)

    # ---- the clock and what it starts ----
    def next_due(self):
        late = [t for t in self.threads if t.late is not None and t.late > self.ns]
        due = [t.wait.due for t in self.threads if t.wait and t.wait.due is not None and t not in late] + [t.late for t in late] + [d for d, _, _ in self.timers.values()]
        due += [d for d in (m.next_due() for m, _ in self.windows if hasattr(m, 'next_due')) if d is not None]
        due += [f['calm'] + f['timeout'] for f in self.framework.values() if f['calm'] is not None and f['timeout'] is not None and f['power']]
        due += [d for d, _ in self.later]
        return min(due, default=None)

    def fire(self):
        for timer, (due, dpc, period) in list(self.timers.items()):
            if self.ns >= due:
                if period: self.timers[timer] = due + period, dpc, period
                else: del self.timers[timer]
                self.put(timer + 4, 1)
                if dpc: self.queue_dpc(dpc, 0, 0, 'of the clock')
        for entry in list(self.later):
            if self.ns >= entry[0]: self.later.remove(entry); entry[1]()
        for i in self.interrupts:
            if i['active'] and not i['running'] and i['line']():
                need(i['irql'], 'not modelled: an interrupt at PASSIVE_LEVEL'); i['running'] = True
                t = self.spawn('interrupt', i['routine'], i['object'], i['context'], irql=i['irql'], cpu='of the interrupts' + (' ' + str(self.shuffle.randrange(2)) if self.wander else '')); t.release = i['lock']
                t.wait = Suspend('the lock of the interrupt', lambda i=i: i['lock'] not in self.locks, lambda i=i, t=t: self.hold(i['lock'], t))
                def end(claimed, i=i):
                    i['running'] = False; self.unclaimed = 0 if claimed & 0xff else self.unclaimed + 1
                    need(self.unclaimed < 50, 'nobody wants the interrupt, and it does not go away')
                t.at_end = end
        for job in list(self.jobs):
            while job[1] is None or job[1]():
                try: job[1] = next(job[0])
                except StopIteration: self.jobs.remove(job); break

    def turn(self, end=None):
        """One step. False: nobody has anything to do before end."""
        self.fire()
        ready = [t for t in self.threads if self.can(t)]
        if ready:
            self.slice(self.shuffle.choice(ready) if self.shuffle else max(ready, key=lambda t: t.irql)); return True
        due = self.next_due()
        if due is None or end is not None and due > end: return False
        self.ns = max(self.ns, due); return True

    def run(self, ms, until=lambda: False):
        """The time passes. Gives whether until() came true."""
        end = self.ns + int(1e6 * ms)
        while not until():
            if self.ns > end: return False
            if not self.turn(end): self.ns = end + 1
        return True

    def call(self, address, *args, ms=60000):
        t = self.spawn('call', address, *args)
        need(self.run(ms, lambda: t.done), 'does not come back: ' + self.who())
        return t.result

    def who(self): return ', '.join(f'{t.name} for {t.wait.what if t.wait else "nothing"} at {self.place(t.resume)}' for t in self.threads)

    # ---- locks and IRQL ----
    def lock(self, address, t, irql, then=None):
        """irql: what the thread has while it holds the lock."""
        def take():
            self.hold(address, t); t.irql = max(t.irql, irql)
            return then() if then else 0
        need(self.locks.get(address) is not t, f'takes a lock twice: {address:#x}')
        if address in self.locks: raise Suspend(f'lock {address:#x} of {self.locks[address].name}', lambda: address not in self.locks, take)
        return take()

    def hold(self, address, t): need(address not in self.locks, 'lock'); self.locks[address] = t; t.locks.append(address)
    def drop(self, address, t):
        need(self.locks.get(address) is t, f'gives back a lock that it does not hold: {address:#x}')
        del self.locks[address]; t.locks.remove(address)

    def unlock(self, address, irql=None):
        t = self.current; self.drop(address, t)
        if irql is not None: need(irql <= t.irql, 'raises the IRQL when it gives back a lock'); t.irql = irql

    def KeAcquireSpinLockRaiseToDpc(self): old = self.current.irql; return self.lock(self.arg(0), self.current, 2, lambda: old)
    def KeReleaseSpinLock(self): self.unlock(self.arg(0), self.arg(1) & 0xff)
    def KeAcquireSpinLockAtDpcLevel(self): need(self.current.irql >= 2, 'not at DISPATCH_LEVEL'); return self.lock(self.arg(0), self.current, 2)
    def KeReleaseSpinLockFromDpcLevel(self): self.unlock(self.arg(0))

    def KeAcquireInStackQueuedSpinLock(self):
        lock, handle, old = self.arg(0), self.arg(1), self.current.irql
        self.put(handle + 4, lock); self.put(handle + 8, old, 1); return self.lock(lock, self.current, 2)

    def KeReleaseInStackQueuedSpinLock(self): self.unlock(self.get(self.arg(0) + 4), self.get(self.arg(0) + 8, 1))
    def KeAcquireInStackQueuedSpinLockAtDpcLevel(self): need(self.current.irql >= 2, 'not at DISPATCH_LEVEL'); self.put(self.arg(1) + 4, self.arg(0)); return self.lock(self.arg(0), self.current, 2)
    def KeReleaseInStackQueuedSpinLockFromDpcLevel(self): self.unlock(self.get(self.arg(0) + 4))
    def ExAcquireFastMutex(self): return self.lock(self.arg(0), self.current, 1)
    def ExReleaseFastMutex(self): self.unlock(self.arg(0), 0)
    def KeGetCurrentIrql(self): return self.current.irql
    def KfRaiseIrql(self): old = self.current.irql; need(self.arg(0) & 255 >= old, 'KfRaiseIrql lowers'); self.current.irql = self.arg(0) & 255; return old
    def KfLowerIrql(self): need(self.arg(0) & 255 <= self.current.irql, 'KfLowerIrql raises'); self.current.irql = self.arg(0) & 255
    def IoAcquireCancelSpinLock(self): old, p = self.current.irql, self.arg(0); return self.lock(1, self.current, 2, lambda: self.put(p, old, 1))
    def IoReleaseCancelSpinLock(self): self.unlock(1, self.arg(0) & 255)
    def KeEnterGuardedRegion(self): return
    def KeLeaveGuardedRegion(self): return

    # ---- waiting ----
    def signalled(self, o): return self.get(o + 4) != 0

    def took(self, o):
        if self.get(o, 1) & 0x7f in (1, 9): self.put(o + 4, 0)

    def limit(self, p):
        """When a wait ends, from a pointer to a timeout."""
        if not p: return None
        v = signed(self.get(p, 8)); return self.ns + (-v * 100 if v <= 0 else max(0, v - (self.ns // 100 + 0x1dc000000000000)) * 100)

    def wait_for(self, objects, everything, timeout, what):
        need(self.current.irql < 2 or timeout == self.ns, f'waits at IRQL {self.current.irql}')
        def ready(): n = [self.signalled(o) for o in objects]; return all(n) if everything else any(n)
        def take():
            if ready():
                if everything:
                    for o in objects: self.took(o)
                    return 0
                i = next(i for i, o in enumerate(objects) if self.signalled(o)); self.took(objects[i]); return i
            return TIMEOUT
        if ready() or timeout == self.ns: return take()
        raise Suspend(what, lambda: ready() or timeout is not None and self.ns >= timeout, take, timeout)

    def KeWaitForSingleObject(self): return self.wait_for([self.arg(0)], True, self.limit(self.arg(4)), f'object {self.arg(0):#x}')
    def KeWaitForMultipleObjects(self): n = self.arg(0); return self.wait_for([self.get(self.arg(1) + 4 * i) for i in range(n)], self.arg(2) == 0, self.limit(self.arg(6)), f'{n} objects')
    def KeSetEvent(self): p = self.arg(0); need(self.get(p, 1) & 0x7f in (0, 1), 'not an event'); old = self.get(p + 4); self.put(p + 4, 1); return old
    def KeClearEvent(self): self.put(self.arg(0) + 4, 0)
    def KeResetEvent(self): p = self.arg(0); old = self.get(p + 4); self.put(p + 4, 0); return old
    def KeDelayExecutionThread(self): due = self.limit(self.arg(2)); raise Suspend('sleep', lambda: self.ns >= due, lambda: 0, due)
    def KeStallExecutionProcessor(self): need(self.arg(0) <= 1000, f'keeps the processor for {self.arg(0)} us'); self.ns += 1000 * self.arg(0)

    # ---- time ----
    def KeQueryInterruptTime(self): t = self.ns // 100; self.uc.reg_write(UC_ARM_REG_R1, t >> 32); return t
    def KeQueryInterruptTimePrecise(self):
        t = self.ns // 100
        if self.arg(0): self.put(self.arg(0), self.ns // 83, 8)
        self.uc.reg_write(UC_ARM_REG_R1, t >> 32); return t

    def KeQueryPerformanceCounter(self):        # returns through a hidden pointer; 12 MHz as on the board
        out = self.arg(0); self.put(out, self.ns * 12 // 1000, 8)
        if self.arg(1): self.put(self.arg(1), 12_000_000, 8)
        return out

    def KeQueryTimeIncrement(self): return 156250
    def KeInitializeTimer(self): self.write(self.arg(0), struct.pack('<IIII', 0x48 if self.strange else 8, 0, 0, 0) + bytes(0x18))
    def set_timer(self, timer, due, dpc, period=0):
        due = signed(due); old = timer in self.timers; self.put(timer + 4, 0)
        self.timers[timer] = self.ns + (-due * 100 if due < 0 else 0), dpc, period * 1_000_000; return int(old)
    def KeSetTimer(self): return self.set_timer(self.arg(0), self.arg64(2), self.arg(4))
    def KeSetCoalescableTimer(self): return self.set_timer(self.arg(0), self.arg64(2), self.arg(6), self.arg(4))
    def KeCancelTimer(self):
        need(self.get(self.arg(0), 1) == 8 or 'SdhciEmmc' not in self.place(self.back), 'stops something that it does not know'); return int(self.timers.pop(self.arg(0), None) is not None)

    # ---- DPCs, queues, threads, work items ----
    def queue_dpc(self, dpc, a, b, cpu):
        if dpc in self.dpcs: return 0
        routine, context = self.get(dpc + 0xc), self.get(dpc + 0x10); need(routine, 'a DPC without a routine')
        self.put(dpc + 0x14, a); self.put(dpc + 0x18, b)
        t = self.spawn('dpc', routine, dpc, context, a, b, irql=2, cpu=cpu); self.dpcs[dpc] = t
        t.wait = Suspend('its turn', lambda: True, lambda: self.dpcs.pop(dpc)); return 1          # from then on it can be queued again

    def KeInsertQueueDpc(self): return self.queue_dpc(self.arg(0), self.arg(1), self.arg(2), self.current.cpu)
    def KeFlushQueuedDpcs(self):
        if any(t.name == 'dpc' for t in self.threads): raise Suspend('the DPCs', lambda: not any(t.name == 'dpc' for t in self.threads))

    def KeInitializeQueue(self): self.write(self.arg(0), struct.pack('<I', 4) + bytes(0x24)); self.queues[self.arg(0)] = collections.deque()
    def KeInsertQueue(self): q = self.queues[self.arg(0)]; q.append(self.arg(1)); self.put(self.arg(0) + 4, len(q)); return len(q) - 1
    def leave_queue(self, queue, timeout, into=0, alertable=0):
        """into: where the entry goes, and what comes back is how many there are. Why there is nothing is told in the place of the entry."""
        q, due, t = self.queues[queue], self.limit(timeout), self.current
        def alerted(): return alertable & 0xff and t.alerted
        def out():
            if q: v = q.popleft()
            elif alerted(): v, t.alerted = ALERTED, False
            else: v = TIMEOUT
            self.put(queue + 4, len(q))
            if into: self.put(into, v)
            return 1 if into else v
        if q or alerted(): return out()
        raise Suspend('work', lambda: bool(q) or alerted() or due is not None and self.ns >= due, out, due)
    def KeRemoveQueue(self): return self.leave_queue(self.arg(0), self.arg(2))
    def KeRemoveQueueEx(self): return self.leave_queue(self.arg(0), self.arg(3), self.arg(4), self.arg(2))

    def handle(self, thing): self.next_handle += 4; self.handles[self.next_handle] = *thing, self.place(self.back).split('+')[0]; return self.next_handle
    def handles_of(self, image): return [h for h in self.handles.values() if h[-1] == image]
    def PsCreateSystemThread(self):
        t = self.spawn('thread', self.arg(5), self.arg(6)); t.object = self.alloc(0x40); self.put(t.object, 6); self.put(self.arg(0), self.handle(('thread', t.object))); return 0
    def PsTerminateSystemThread(self):
        t, status = self.current, self.arg(0); t.frames.clear()
        self.finish(t, status); raise Suspend('nothing, it has ended', lambda: False)
    def KeGetCurrentThread(self): return self.current.stack
    def KeSetPriorityThread(self): return 8
    def KeAlertThread(self):
        for t in self.threads:
            if t.object == self.arg(0): t.alerted = True
        return 0
    def ObReferenceObjectByHandle(self): self.put(self.arg(4), self.handles[self.arg(0)][1]); return 0
    def ObReferenceObjectByPointer(self): self.ObfReferenceObject(); return 0
    def ObfReferenceObject(self):
        if self.arg(0) in self.devices: self.referenced(self.arg(0))
        return 1
    def ObfDereferenceObject(self):
        if self.arg(0) in self.devices: self.let_go(self.arg(0))
        return 1
    def ZwWaitForSingleObject(self): return self.wait_for([self.handles[self.arg(0)][1]], True, self.limit(self.arg(2)), 'a thread')
    def ZwClose(self): need(self.handles.pop(self.arg(0), None), 'closes what is not open'); return 0

    def IoSizeofWorkItem(self): return 0x20
    def IoAllocateWorkItem(self): return self.alloc(0x20, struct.pack('<I', self.arg(0)))
    def IoInitializeWorkItem(self): self.write(self.arg(1), struct.pack('<I', self.arg(0)) + bytes(0x1c))
    def IoFreeWorkItem(self): self.free(self.arg(0))
    def queue_item(self, item, routine, args):
        need(not self.get(item + 4), 'a work item is queued twice'); self.put(item + 4, 1)
        due = self.ns + self.crowded * 1_000_000; self.spawn('work', routine, *args).wait = Suspend('its turn', lambda: self.ns >= due, lambda: self.put(item + 4, 0), due)
    def IoQueueWorkItemEx(self): self.queue_item(self.arg(0), self.arg(1), (self.get(self.arg(0)), self.arg(3), self.arg(0)))
    def IoQueueWorkItem(self): self.queue_item(self.arg(0), self.arg(1), (self.get(self.arg(0)), self.arg(3)))
    def IoTryQueueWorkItem(self):
        if self.get(self.arg(0) + 4): return 0
        self.queue_item(self.arg(0), self.arg(1), (self.get(self.arg(0)), self.arg(3), self.arg(0))); return 1

    # ---- pool, mappings, buffers ----
    def ExAllocatePoolWithTag(self): return 0 if self.arg(2) in self.used_up else self.alloc(self.arg(1), fill=0xcd, tag=self.arg(2))
    def ExFreePoolWithTag(self): self.free(self.arg(0))
    def ExFreePool(self): self.free(self.arg(0))
    def MmAllocateContiguousNodeMemory(self): return self.alloc(self.arg(0) + 0x1000) + 0xfff & ~0xfff
    def MmFreeContiguousMemory(self): return
    def MmGetPhysicalAddress(self): self.uc.reg_write(UC_ARM_REG_R1, 0); return self.arg(0)
    def MmMapIoSpaceEx(self):
        address, high, size = self.arg(0), self.arg(1), self.arg(2)
        model, va = next(((m, v) for m, v in self.windows if m.base & ~0xfff <= address and address + size <= (m.base & ~0xfff) + 0x1000), (None, None)); need(model and not high, f'maps {address:#x}, {size:#x} bytes')
        p = va + (address & 0xfff); self.mapped[p] = size; return p
    def MmUnmapIoSpace(self): need(self.mapped.pop(self.arg(0), None) == self.arg(1), 'unmaps something else')

    def io(self, model):
        """model: base, read(offset, size), write(offset, size, value), next_due(), line()"""
        va = IO + 0x1000 * len(self.windows); page = model.base & ~0xfff
        def inside(at, size): need(any(p <= va + at and va + at + size <= p + n for p, n in self.mapped.items()), f'register {page + at:#x} is not mapped')
        def read(uc, at, size, _):
            try: inside(at, size); self.ns += 150; return model.read(page + at - model.base, size)
            except Exception as e: self.error = self.error or e; return 0
        def write(uc, at, size, value, _):
            try: inside(at, size); self.ns += 100; model.write(page + at - model.base, size, value)
            except Exception as e: self.error = self.error or e
        self.uc.mmio_map(va, 0x1000, read, None, write, None); self.windows.append((model, va))

    def mdl(self, address, length):
        """A list of a buffer in the pool, mapped."""
        p = self.alloc(0x1c + 4 * (length // 0x1000 + 2)); self.write(p, struct.pack('<IHHIIIII', 0, 0x1c, 5, 0, address, address & ~0xfff, length, address & 0xfff)); return p
    def IoAllocateMdl(self): p = self.mdl(self.arg(0), self.arg(1)); self.put(p + 6, 0, 2); return p
    def IoFreeMdl(self): self.free(self.arg(0))
    def MmBuildMdlForNonPagedPool(self): p = self.arg(0); self.put(p + 6, 5, 2); self.put(p + 0xc, self.get(p + 0x10) + self.get(p + 0x18))
    def MmMapLockedPagesSpecifyCache(self): p = self.arg(0); return self.get(p + 0x10) + self.get(p + 0x18)
    def MmUnmapLockedPages(self): return
    def IoBuildPartialMdl(self):
        source, target, address, length = (self.arg(i) for i in range(4)); need(length, 'length')
        self.write(target + 6, struct.pack('<H', 5)); self.write(target + 0xc, struct.pack('<IIII', address, address & ~0xfff, length, address & 0xfff))
    def MmGetSystemRoutineAddress(self): return 0

    # ---- devices ----
    def add_driver(self, name, image):
        d = self.alloc(0xa8); more = self.alloc(0x20); key = '\\registry\\machine\\system\\currentcontrolset\\services\\' + name.lower()
        self.write(d, struct.pack('<HH', 4, 0xa8)); self.put(d + 0xc, image.base); self.put(d + 0x10, image.size); self.put(d + 0x18, more); self.put(more, d)
        self.write(d + 0x1c, self.read(self.unicode('\\Driver\\' + name), 8)); self.registry.setdefault(key, {})
        self.write(more + 0xc, self.read(self.unicode(name), 8))
        refuse = self.stub('invalid_request')
        for i in range(28): self.put(d + 0x38 + 4 * i, refuse)
        self.drivers[d] = name; return d, self.unicode(key)

    def invalid_request(self): irp = self.arg(1); self.put(irp + 0x18, 0xc0000010); return self.complete(irp, 0xc0000010)
    def IoAllocateDriverObjectExtension(self): p = self.alloc(self.arg(2)); self.extensions[self.arg(0), self.arg(1)] = p; self.put(self.arg(3), p); return 0
    def IoGetDriverObjectExtension(self): return self.extensions.get((self.arg(0), self.arg(1)), 0)

    def device(self, driver, extension, kind, name=''):
        p = self.alloc(0xb8); e = self.alloc(extension) if extension else 0
        self.write(p, struct.pack('<HHII', 3, 0xb8, 0, driver)); self.put(p + 0x1c, 0x80); self.put(p + 0x28, e); self.put(p + 0x2c, kind); self.put(p + 0x30, 1, 1)
        if driver: self.put(p + 0xc, self.get(driver + 4)); self.put(driver + 4, p)
        self.devices[p] = dict(references=0, name=name, deleted=False); return p
    def IoCreateDevice(self): self.put(self.arg(6), self.device(self.arg(0), self.arg(1), self.arg(3), self.text(self.arg(2)) if self.arg(2) else '')); return 0
    def IoDeleteDevice(self):
        p = self.arg(0); d = self.devices[p]; need(not self.get(p + 0x10), 'deleted below another device'); need(not d['deleted'], 'deleted twice'); d['deleted'] = True; self.last_one(p)
    def last_one(self, p):
        """The memory of a deleted device goes with the last reference."""
        d = self.devices[p]
        if d['references'] or not d['deleted']: return
        del self.devices[p]
        if self.get(p + 0x28): self.free(self.get(p + 0x28))
        self.free(p)
    def let_go(self, p): d = self.devices[p]; need(d['references'], 'dereferenced too often'); d['references'] -= 1; self.last_one(p)
    def top(self, p):
        while self.get(p + 0x10): p = self.get(p + 0x10)
        return p
    def bottom(self, p):
        while p in self.below: p = self.below[p]
        return p
    def IoAttachDeviceToDeviceStack(self):
        p, t = self.arg(0), self.top(self.arg(1)); self.put(t + 0x10, p); self.below[p] = t; self.put(p + 0x30, self.get(t + 0x30, 1) + 1, 1); self.put(p + 0x5c, self.get(t + 0x5c)); return t
    def IoDetachDevice(self): t = self.arg(0); self.below.pop(self.get(t + 0x10)); self.put(t + 0x10, 0)
    def IoGetAttachedDevice(self): return self.top(self.arg(0))
    def referenced(self, p): self.devices[p]['references'] += 1; return p
    def IoGetAttachedDeviceReference(self): return self.referenced(self.top(self.arg(0)))
    def IoGetDeviceAttachmentBaseRef(self): return self.referenced(self.bottom(self.arg(0)))
    def IoInvalidateDeviceRelations(self): self.invalidated.append(self.arg(0))
    def IoInvalidateDeviceState(self): self.log.append(('state', self.arg(0)))
    def IoRegisterShutdownNotification(self): self.log.append(('shutdown', self.arg(0))); return 0
    def IoRegisterDeviceInterface(self):
        name = f'\\??\\interface{len(self.interfaces)}'; self.interfaces.append([self.read(self.arg(1), 16).hex(), False]); self.write(self.arg(3), self.read(self.unicode(name), 8)); return 0
    def IoSetDeviceInterfaceState(self): i = int(self.text(self.arg(0))[13:]); self.interfaces[i][1] = bool(self.arg(1) & 255); return 0
    def RtlFreeUnicodeString(self): return

    # ---- IRPs ----
    def irp(self, stack):
        p = self.alloc(IRP_SIZE + LOCATION * stack); self.write(p, struct.pack('<HH', 6, IRP_SIZE + LOCATION * stack))
        self.put(p + 0x22, stack, 1); self.put(p + 0x23, stack + 1, 1); self.put(p + 0x60, p + IRP_SIZE + LOCATION * stack); self.put(p + 0x50, self.current.stack if self.current else 0); self.put(p + 0x58, p + 0x58); self.put(p + 0x5c, p + 0x58)
        self.irps[p] = {}; return p
    def IoAllocateIrp(self): return self.irp(self.arg(0) & 255)
    def IoFreeIrp(self): p = self.arg(0); need(p in self.irps, 'not an IRP'); del self.irps[p]; self.free(p)
    def next_location(self, irp): return self.get(irp + 0x60) - LOCATION

    def IoBuildDeviceIoControlRequest(self):
        code, device, data, n, out, size, internal, event, status = (self.arg(i) for i in range(9)); need(code & 3 in (0, 3), 'method')
        p = self.irp(self.get(device + 0x30, 1)); s = self.next_location(p)
        self.write(s, struct.pack('<BBBBI4I', INTERNAL if internal & 255 else DEVICE_CONTROL, 0, 0, 0, 0, size, n, code, data if code & 3 else 0))
        buffer = 0
        if not code & 3 and (n or size): buffer = self.alloc(max(n, size)); self.write(buffer, self.read(data, n)); self.put(p + 0xc, buffer)
        elif code & 3: self.put(p + 0x3c, out)
        self.put(p + 0x28, status); self.put(p + 0x2c, event); self.irps[p] = dict(own=True, buffer=buffer, out=out if buffer else 0, size=size); return p

    def IoBuildSynchronousFsdRequest(self):
        major, device, data, n, offset, event, status = (self.arg(i) for i in range(7)); need(major == PNP or not data, 'major')
        p = self.irp(self.get(device + 0x30, 1)); self.put(self.next_location(p), major, 1); self.put(p + 0x28, status); self.put(p + 0x2c, event); self.irps[p] = dict(own=True, buffer=0, out=0, size=0); return p

    def IofCallDriver(self): return self.call_driver(self.arg(0), self.arg(1))
    def PoCallDriver(self): return self.call_driver(self.arg(0), self.arg(1))
    def PoStartNextPowerIrp(self): return

    def call_driver(self, device, irp):
        need(irp in self.irps and device in self.devices, f'IRP {irp:#x} to device {device:#x}')
        n = self.get(irp + 0x23, 1) - 1; need(n > 0, 'no more stack locations'); s = self.get(irp + 0x60) - LOCATION
        self.put(irp + 0x23, n, 1); self.put(irp + 0x60, s); self.put(s + 0x18, device)
        if device in self.models: return self.models[device](device, irp, s)
        self.uc.reg_write(R[0], device); self.uc.reg_write(R[1], irp); self.uc.reg_write(UC_ARM_REG_LR, self.back)
        self.uc.reg_write(UC_ARM_REG_PC, self.get(self.get(device + 8) + 0x38 + 4 * self.get(s, 1)) | 1); raise Elsewhere

    def IoSynchronousCallDriver(self):
        device, irp = self.arg(0), self.arg(1); s = self.next_location(irp); m = self.irps[irp]; m['synchronous'] = False
        self.put(s + 0x20, self.stub('synchronous_done')); self.put(s + 0x24, 0); self.put(s + 3, 0xe0, 1)
        def then(_):
            def take(): m.pop('synchronous'); return self.get(irp + 0x18)
            if m['synchronous']: return take()
            raise Suspend('an IRP', lambda: m['synchronous'], take)
        self.current.frames.append((self.back, then, 'IoSynchronousCallDriver')); self.back = BACK | 1; self.uc.reg_write(UC_ARM_REG_LR, BACK | 1)
        return self.call_driver(device, irp)
    def synchronous_done(self): self.irps[self.arg(1)]['synchronous'] = True; return MORE

    def IofCompleteRequest(self): return self.complete(self.arg(0), None)

    def complete(self, irp, result):
        """Goes up through the drivers that want to hear about it. The caller gets result."""
        need(irp in self.irps, f'completes something that is not an IRP: {irp:#x}'); need(self.get(irp + 0x18) != PENDING, 'completed as pending')
        while True:
            n, count, s = self.get(irp + 0x23, 1), self.get(irp + 0x22, 1), self.get(irp + 0x60)
            if n > count: return self.arrived(irp, result)
            control, routine, context = self.get(s + 3, 1), self.get(s + 0x20), self.get(s + 0x24); status = self.get(irp + 0x18)
            n += 1; self.put(irp + 0x23, n, 1); self.put(irp + 0x60, s + LOCATION); self.put(irp + 0x21, control & 1, 1); self.put(s + 3, control & 1, 1)
            device = self.get(s + LOCATION + 0x18) if n <= count else 0
            wanted = control & (0x40 if status < 0x80000000 else 0x80) or control & 0x20 and self.get(irp + 0x24, 1)
            if wanted and routine:
                def then(r): return result if r == MORE else self.complete(irp, result)
                return self.invoke(routine, (device, irp, context), then, 'completion')
            if control & 1 and n <= count: at = s + LOCATION + 3; self.put(at, self.get(at, 1) | 1, 1)

    def arrived(self, irp, result):
        m = self.irps[irp]; status, information = self.get(irp + 0x18), self.get(irp + 0x1c)
        if m.get('own'):                # from IoBuild...: the I/O manager finishes and frees it
            if m['buffer']:
                if m['out'] and status >> 30 != 3: self.write(m['out'], self.read(m['buffer'], min(information, m['size'])))
                self.free(m['buffer'])
            if self.get(irp + 0x28): self.write(self.get(irp + 0x28), struct.pack('<II', status, information))
            if self.get(irp + 0x2c): self.put(self.get(irp + 0x2c) + 4, 1)
            del self.irps[irp]; self.free(irp)
        else: need('done' in m, 'an IRP has come to its end and nobody has asked for it'); m['done'](status, information)
        return result

    def send(self, device, major, minor=0, parameters=b'', information=0, buffer=0, mdl=0, ms=60000, wait=True):
        """An IRP from above, as Windows sends it. Gives status and information, or without wait the list where they will be."""
        device = self.top(device); irp = self.irp(self.get(device + 0x30, 1) + 1); done = []
        s = self.next_location(irp); self.put(s, major, 1); self.put(s + 1, minor, 1); self.write(s + 8, parameters.ljust(16, b'\0')[:16])
        self.put(irp + 0x18, NOT_SUPPORTED if major in (PNP, POWER, SYSTEM_CONTROL) else 0); self.put(irp + 0x1c, information); self.put(irp + 0xc, buffer); self.put(irp + 4, mdl)
        self.irps[irp]['done'] = lambda *r: done.append(r)
        t = self.spawn(f'irp {major:x}.{minor:x}', self.stub('IofCallDriver'), device, irp)
        if not wait: return done
        need(self.run(ms, lambda: done and t.done), f'IRP {major:#x} {minor:#x} does not come back: ' + self.who())
        need(t.result in (done[0][0], PENDING), f'IRP {major:#x} {minor:#x}: returns {t.result:#x}, status {done[0][0]:#x}')
        del self.irps[irp]; self.free(irp); return done[0]
    def pnp(self, device, minor, parameters=b'', awake=True, **more):
        """A request of plug and play. awake: the device is woken up for it, and stays awake until the request is over."""
        pdo, top = self.bottom(device), self.referenced(self.top(device))
        if awake: self.keep_awake(pdo)
        done = self.send(device, PNP, minor, parameters, **more)
        if awake: self.let_rest(pdo)
        self.let_go(top)
        if minor == REMOVE: self.abandon(pdo)
        return done
    def unload(self, driver):
        """A driver without a device is unloaded, if it can be."""
        if self.get(driver + 0x34) and not any(self.get(p + 8) == driver for p in self.devices): self.call(self.get(driver + 0x34), driver)
    def IoCancelIrp(self): irp = self.arg(0); self.put(irp + 0x24, 1, 1); need(not self.get(irp + 0x38), 'cancel routine'); return 0
    def IoSetStartIoAttributes(self): return
    def IoGetIoPriorityHint(self): return 2
    def IoGetActivityIdIrp(self): return NOT_SUPPORTED

    def complete_with(self): irp = self.arg(0); self.put(irp + 0x18, self.arg(1)); self.put(irp + 0x1c, self.arg(2)); return self.complete(irp, 0)

    def IoGetDeviceProperty(self):
        p, what, size, out, needed = (self.arg(i) for i in range(5)); need(p in self.properties, 'not a PDO'); need(what in self.properties[p], f'not modelled: property {what:#x}')
        data = self.properties[p][what]; self.put(needed, len(data))
        if size < len(data): return 0xc0000023
        self.write(out, data); return 0

    # ---- the interrupt ----
    def IoConnectInterruptEx(self):
        p = self.arg(0); version = self.get(p); need(version == 1, f'interrupt of version {version}')
        o = self.alloc(0x40); vector, irql = self.get(p + 0x1c), self.get(p + 0x20, 1); need(vector in self.lines, f'vector {vector}')
        need(self.get(p + 4) in self.devices, 'PDO'); need(irql == self.get(p + 0x18, 1), 'IRQL')
        self.interrupts.append(dict(object=o, routine=self.get(p + 0xc), context=self.get(p + 0x10), lock=self.get(p + 0x14) or o, irql=irql, line=self.lines[vector], active=True, running=False))
        self.put(self.get(p + 8), o); return 0
    def interrupt(self, o): return next(i for i in self.interrupts if i['object'] == o)
    def IoDisconnectInterrupt(self):
        i = self.interrupt(self.arg(0)); i['active'] = False
        if i['running']: raise Suspend('the interrupt', lambda: not i['running'], lambda: self.interrupts.remove(i))
        self.interrupts.remove(i)
    def IoReportInterruptActive(self): self.interrupt(self.get(self.arg(0) + 4))['active'] = True
    def IoReportInterruptInactive(self): self.interrupt(self.get(self.arg(0) + 4))['active'] = False
    def KeSynchronizeExecution(self):
        i, routine, context, t, back = self.interrupt(self.arg(0)), self.arg(1), self.arg(2), self.current, self.back; old = t.irql
        def begin():
            self.hold(i['lock'], t); t.irql = max(old, i['irql']); self.back = back
            def end(r): self.drop(i['lock'], t); t.irql = old; return r & 0xff
            self.invoke(routine, (context,), end, 'KeSynchronizeExecution')
        if i['lock'] in self.locks: raise Suspend('the lock of the interrupt', lambda: i['lock'] not in self.locks, begin)
        begin()

    # ---- the registry ----
    def key(self, path): return path.lower().rstrip('\\')
    def ZwOpenKey(self):
        a = self.arg(2); root, name = self.get(a + 4), self.text(self.get(a + 8)); path = self.key((self.handles[root][1] + '\\' if root else '') + name)
        if path not in self.registry: return NOT_FOUND
        self.put(self.arg(0), self.handle(('key', path))); return 0
    def ZwQueryValueKey(self):
        values = self.registry[self.handles[self.arg(0)][1]]; name = self.text(self.arg(1)).lower(); kind, out, size, needed = (self.arg(i) for i in range(2, 6))
        if name not in values: return NOT_FOUND
        t, data = values[name]; raw = name.encode('utf-16le')
        if kind == 2: info = struct.pack('<III', 0, t, len(data)) + data; head = 12
        elif kind == 1: at = 20 + len(raw) + 7 & ~7; info = (struct.pack('<IIIII', 0, t, at, len(data), len(raw)) + raw).ljust(at, b'\0') + data; head = 20
        else: need(0, f'information class {kind}')
        self.put(needed, len(info))
        if size < head: return 0xc0000023
        self.write(out, info[:size]); return 0 if size >= len(info) else 0x80000005
    def ZwEnumerateValueKey(self): return 0x8000001a
    def ZwSetValueKey(self): self.registry[self.handles[self.arg(0)][1]][self.text(self.arg(1)).lower()] = self.arg(3), self.read(self.arg(4), self.arg(5)); self.registry_writes += 1; return 0
    def ZwFlushKey(self): need(self.handles[self.arg(0)][0] == 'key', 'not a key'); self.flushes += 1; return 0
    def IoOpenDeviceRegistryKey(self):
        p = self.arg(0); need(p in self.devices and p not in self.below, 'not the lowest device'); path = f'device\\{p:x}\\{self.arg(1)}'; self.registry.setdefault(path, {}); self.put(self.arg(3), self.handle(('key', path))); return 0
    def printed(self, wide):
        out, room, form, args = (self.arg(i) for i in range(4)); narrow = lambda p: self.read(p, 256).split(b'\0')[0].decode('latin-1')
        def one(m):
            nonlocal args
            v = self.get(args); args += 4; kind, size = m[3], m[2] or ''
            if kind in 'sS': return (self.wide(v) if (wide and kind == 's' and size != 'h') or size in ('l', 'w') or not wide and kind == 'S' else narrow(v)).rjust(int(m[1] or 0))
            need(kind in 'dixXu' and 'I' not in size, f'not modelled: {m[0]}'); return format(signed(v, 32) if kind in 'di' else v, (m[1] or '') + ('d' if kind in 'diu' else kind))
        text = re.sub(r'%(\d*)([hlw]|I64)?([a-zA-Z])', one, self.wide(form) if wide else narrow(form)); raw = text[:room].encode('utf-16le' if wide else 'latin-1')
        self.write(out, raw + (bytes(1 + wide) if len(text) < room else b'')); return len(text) if len(text) <= room else -1
    def _vsnwprintf(self): return self.printed(True)
    def _vsnprintf(self): return self.printed(False)
    def RtlIntegerToUnicodeString(self):
        v, base, u = (self.arg(i) for i in range(3)); raw = format(v, {0: 'd', 10: 'd', 16: 'X'}[base]).encode('utf-16le'); need(self.get(u + 2, 2) >= len(raw) + 2, 'buffer')
        self.put(u, len(raw), 2); self.write(self.get(u + 4), raw + bytes(2)); return 0
    def RtlCheckRegistryKey(self): return NOT_FOUND
    def RtlQueryRegistryValuesEx(self):
        where = {1: 'services', 2: 'control'}[self.arg(0) & 0xffff]; path = f'\\registry\\machine\\system\\currentcontrolset\\{where}\\' + self.key(self.wide(self.arg(1)))
        need(path not in self.registry, 'not modelled: a list of values'); return 0 if self.arg(0) >> 31 else NOT_FOUND          # optional
    def ZwOpenFile(self): return NOT_FOUND
    def RtlxAnsiStringToUnicodeSize(self): return 2 * self.get(self.arg(0), 2) + 2
    def RtlAnsiStringToUnicodeString(self):
        u, a, new = self.arg(0), self.arg(1), self.arg(2) & 255; raw = self.read(self.get(a + 4), self.get(a, 2)).decode('latin-1').encode('utf-16le')
        if new: self.put(u + 2, len(raw) + 2, 2); self.put(u + 4, self.alloc(len(raw) + 2))
        need(self.get(u + 2, 2) >= len(raw), 'buffer'); self.put(u, len(raw), 2); self.write(self.get(u + 4), raw + (b'\0\0' if self.get(u + 2, 2) > len(raw) else b'')); return 0

    # ---- nothing behind it ----
    def EtwRegister(self): self.put(self.arg(3), 0, 8); return 0
    def EtwSetInformation(self): return 0
    def EtwUnregister(self): return 0
    def EtwWrite(self): return 0
    def EtwWriteTransfer(self): return 0
    def IoWMIRegistrationControl(self): return 0

    # ---- lookaside lists ----
    def ExInitializeNPagedLookasideList(self):
        p, take, give, flags, size, tag = (self.arg(i) for i in range(6)); e = self.kernel.exports
        self.write(p, struct.pack('<8xHH16xIIIII', 4, 0x100, 0x200 | flags, tag, size, take or e['ExAllocatePoolWithTag'] | 1, give or e['ExFreePool'] | 1).ljust(0x80, b'\0'))
    def ExDeleteNPagedLookasideList(self): return
    def ExQueryDepthSList(self): return 0
    def ExpInterlockedPopEntrySList(self):
        p = self.arg(0); first = self.get(p)
        if first: self.put(p, self.get(first)); self.put(p + 4, self.get(p + 4, 2) - 1, 2)
        return first
    def ExpInterlockedPushEntrySList(self):
        p, entry = self.arg(0), self.arg(1); first = self.get(p); self.put(entry, first); self.put(p, entry); self.put(p + 4, self.get(p + 4, 2) + 1, 2); return first

    # ---- power ----
    def system_power(self, device, state):
        """The power manager tells a device that the whole computer goes to sleep (4) or is switched off (6)."""
        return self.send(device, POWER, 2, struct.pack('<IIII', 0, 0, state, 6))
    def PoRequestPowerIrp(self):
        device, minor, state, routine, context, out = (self.arg(i) for i in range(6)); need(not out and minor in (2, 3), 'power IRP'); self.powers.append((device, minor, state))
        irp = self.irp(self.get(self.top(device) + 0x30, 1) + 1); s = self.next_location(irp); self.put(s, POWER, 1); self.put(s + 1, minor, 1)
        self.write(s + 8, struct.pack('<IIII', 0, 1, state, 0)); self.put(irp + 0x18, NOT_SUPPORTED)
        queue = self.power_queues[self.bottom(device)]              # ntoskrnl.exe, RVA 0xbaec8: a device gets the next one when it has finished with the one before (0xba234)
        def go(): self.spawn(f'power {minor}.{state}', self.stub('IofCallDriver'), self.top(device), irp)
        def over(_=None):
            queue.popleft()
            if queue: queue[0]()
        def tell(status, information):
            iosb = self.alloc(8, struct.pack('<II', status, information)); self.spare.append(irp)
            if routine: self.spawn('power is there', routine, device, minor, state, context, iosb).at_end = over
            else: over()
        def begin():
            above = self.above.get(device) if minor == 2 else None  # drivers above, that are not here: they do something before and after it
            if above: back = []; self.irps[irp]['done'] = lambda *r: back.append(r); self.jobs.append([above(state, go, lambda: back, lambda: tell(*back[0])), None])
            else: self.irps[irp]['done'] = tell; go()
        queue.append(begin)
        if len(queue) == 1: begin()
        return PENDING

    # The power framework: a device may rest when nobody uses it, and is asked to come back before it is used.
    def PoFxRegisterDevice(self):
        pdo, d, out = self.arg(0), self.arg(1), self.arg(2); version = self.get(d); need(version in (1, 2), f'PoFx version {version}')
        at, count, context = (8, self.get(d + 4), self.get(d + 0x20)) if version == 1 else (0x10, self.get(d + 0x2c), self.get(d + 0x28))
        f = dict(zip('active idle state required not_required control'.split(), (self.get(d + at + 4 * i) for i in range(6))), context=context, pdo=pdo, count=count,
                 uses=[1] * count, resting=[False] * count, last=[0] * count, deep=[0] * count, started=False, power=True, wake=False, gone=False, calm=None, timeout=None, said=set(), busy=False)
        h = 0x7f000000 + 16 * (len(self.framework) + 1); self.framework[h] = f; self.put(out, h); self.jobs.append([self.care(f), None]); return 0

    def care(self, f):
        """What the framework does by itself, one step after the other."""
        def said(what): return lambda: what in f['said']
        def call(what, *args): f['said'].discard(what); return self.spawn('PoFx ' + what, f[what], f['context'], *args)
        while True:
            yield lambda: f['gone'] or f['wake'] or f['power'] and f['calm'] is not None and f['timeout'] is not None and self.ns >= f['calm'] + f['timeout']
            if f['gone']: return
            f['busy'] = True
            if f['wake']:
                f['wake'] = False
                if not f['power']:
                    if f['required']: t = call('required'); yield lambda: t.done; yield said('required')
                    f['power'] = True
                for c in range(f['count']):
                    if f['deep'][c]: t = call('state', c, 0); yield lambda: t.done and 'state' in f['said']; f['deep'][c] = 0
                f['busy'] = False
                for c in range(f['count']):
                    if f['uses'][c] and f['resting'][c]:
                        if f['active']: t = call('active', c); yield lambda: t.done
                        self.woken(f, c)
                if all(f['resting']): f['calm'] = self.ns
            else:
                f['calm'] = None
                for c in range(f['count']):
                    if f['state']: t = call('state', c, 1); yield lambda: t.done and 'state' in f['said']; f['deep'][c] = 1
                if f['not_required'] and not f['wake']: f['power'] = False; self.rests += 1; t = call('not_required'); yield lambda: t.done; yield said('not_required')
                f['busy'] = False

    def PoFxStartDevicePowerManagement(self):
        """What plug and play holds at this moment (ntoskrnl.exe, RVA 0xdbef4) counts as use, so nothing rests before the request is finished."""
        h = self.arg(0); f = self.framework[h]; f['started'] = True; f['uses'] = [n - 1 + self.held[self.bottom(f['pdo'])] for n in f['uses']]
        need(f['count'] == 1 or all(f['uses']), 'not modelled: more than one component at rest from the start')
        if not f['uses'][0]: return self.unused(h, 0)
    def PoFxUnregisterDevice(self): self.framework.pop(self.arg(0))['gone'] = True
    def abandon(self, pdo):
        """0x43ecec in ntoskrnl.exe: the device has gone, and its driver has not told the framework. The kernel does it, but it wants the device to be awake for that."""
        for h, f in list(self.framework.items()):
            if self.bottom(f['pdo']) != pdo: continue
            for c in range(f['count']): self.call(self.kernel.exports['PoFxActivateComponent'], h, c, 2)
            need(self.run(60000, lambda: not any(f['resting'])), 'a device that has gone does not wake up: ' + self.who()); self.framework.pop(h); f['gone'] = True
    def keep_awake(self, pdo):
        """PoFxActivateDevice and PoFxIdleDevice: plug and play keeps a device awake while it talks to it."""
        self.held[pdo] += 1
        for h, f in list(self.framework.items()):
            if f['started'] and self.bottom(f['pdo']) == pdo:
                for c in range(f['count']): self.call(self.kernel.exports['PoFxActivateComponent'], h, c, 1)
    def let_rest(self, pdo):
        self.held[pdo] -= 1
        for h, f in self.framework.items():
            if f['started'] and self.bottom(f['pdo']) == pdo:
                for c in range(f['count']):
                    f['uses'][c] -= 1; need(f['uses'][c] >= 0, 'idle too often')
                    if not f['uses'][c]: self.unused(h, c, True)
    def unused(self, h, c, aside=False):
        """0x44364: nobody uses the component any more. After less than 50 us it is looked at again by a timer, a second later. aside: from a DPC."""
        f = self.framework[h]
        def look():
            if h in self.framework and not f['uses'][c]: self.spawn('PoFx dpc', self.stub('component_rests'), h, c, irql=2)
        if self.ns - f['last'][c] < 50_000: self.later.append((self.ns + 1_000_000_000, look))
        elif aside: look()
        else: return self.rest(f, c)
    def component_rests(self):
        f, c = self.framework.get(self.arg(0)), self.arg(1)
        if f and not f['uses'][c] and not f['resting'][c]: return self.rest(f, c)
    def rest(self, f, c):
        """0x43fc0: the driver is told at DISPATCH_LEVEL, with the lock of the component held."""
        f['resting'][c], f['last'][c] = True, self.ns
        if all(f['resting']): f['calm'] = self.ns
        if not f['idle']: return
        t = self.current; before, t.irql = t.irql, 2; need(before <= 2, f'idle at IRQL {before}')
        def after(result): t.irql = before
        return self.invoke(f['idle'], (f['context'], c), after, 'idle')
    def PoFxActivateComponent(self):
        f, c = self.framework[self.arg(0)], self.arg(1); wait = self.arg(2) & 1; f['uses'][c] += 1; f['calm'] = None
        if not f['resting'][c]: return
        if f['uses'][c] == 1:
            if f['busy'] or f['wake'] or not f['power'] or f['deep'][c]: f['wake'] = True
            elif f['active']: return self.invoke(f['active'], (f['context'], c), lambda r: self.woken(f, c), 'active')
            else: return self.woken(f, c)
        if wait: raise Suspend('the component', lambda: not f['resting'][c])
    def woken(self, f, c):
        f['resting'][c] = False
        if not f['uses'][c]: self.unused(next(h for h, g in self.framework.items() if g is f), c, True)
    def PoFxIdleComponent(self):
        f, c = self.framework[self.arg(0)], self.arg(1); f['uses'][c] -= 1; need(f['uses'][c] >= 0, 'idle too often')
        if not f['uses'][c]:
            if f['resting'][c]: return          # was wanted, but has not come back yet
            return self.unused(self.arg(0), c, bool(self.arg(2) & 2))
    def PoFxCompleteIdleCondition(self): return
    def PoFxCompleteIdleState(self): self.framework[self.arg(0)]['said'].add('state')
    def PoFxCompleteDevicePowerNotRequired(self): self.framework[self.arg(0)]['said'].add('not_required')
    def PoFxReportDevicePoweredOn(self): self.framework[self.arg(0)]['said'].add('required')
    def PoFxSetDeviceIdleTimeout(self): self.framework[self.arg(0)]['timeout'] = 100 * self.arg64(2)
    def PoFxSetComponentLatency(self): return
    def PoFxSetComponentResidency(self): return
    def PoFxSetComponentWake(self): return
    def PoFxPowerControl(self): return NOT_SUPPORTED
    def PoUnregisterPowerSettingCallback(self): return 0

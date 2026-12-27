"""The driver with the battery and battc.sys of 15035, both executed as they are. New next to ../../keys-2/tests/arm_driver.py: threads that wait for
each other, what battc.sys asks of the kernel, I2C2 with its two chips (bus2.c), and a small Windows that asks for the battery."""
import bisect
import hashlib
from pathlib import Path
import random
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'keys-2/tests'))
from arm_driver import *
HERE = Path(__file__).resolve().parent      # after the names of arm_driver

BATTC_SHA256 = '3802de4642b686603e72c54d375201f1af8ab7c50225b51de0a359215d34edb0'      # 15035, and on the card
STACKS, POOL, BATTC, BATTERY_IO = 0x04000000, 0x05000000, 0x10000, 0x50000000       # battc.sys is where it was linked for
STACK_SIZE, POOL_SIZE = 0x3000, 0x80000         # 12 KB, as a kernel thread has
PAGES = {0x60006000: 0x500, 0x6000d000: 0x800, 0x70003000: 0x400, 0x7000c000: 0x800}
GAUGE, CHARGER = 0, 1
NOBODY, LOST_BUS, ONES, WRONG, HOLD, HANG = range(1, 7)
ON_LINE, DISCHARGING, CHARGING = 1, 2, 4
TAG, INFORMATION, STATUS, SET = 0x294040, 0x294044, 0x29404c, 0x298048
PENDING, NO_DEVICE, NOT_SUPPORTED, REMOVED, INVALID, CANCELLED = 0x103, 0xc000000e, 0xc00000bb, 0xc00002b6, 0xc0000010, 0xc0000120
FOR_EVER = 0xffffffff
BATTERY_GUID, METER_GUID = '541e6372a478d011bcf700aa00b7b32a', '4e8049e819c7d843ac8896b894c191e2'
PASSIVE_ONLY = {'WdfTimerStop', 'WdfDeviceOpenRegistryKey', 'WdfRegistryAssignValue', 'WdfRegistryClose', 'IoRegisterDeviceInterface', 'IoSetDeviceInterfaceState',
                'IoRegisterPlugPlayNotification', 'IoUnregisterPlugPlayNotificationEx', 'WdfTimerCreate', 'WdfSpinLockCreate', 'WdfWaitLockCreate', 'KeAcquireGuardedMutex'}
BELOW_DISPATCH = {'WdfWaitLockAcquire', 'WdfWaitLockRelease', 'KeDelayExecutionThread', 'KeWaitForSingleObject', 'ExAcquireFastMutex', 'ExReleaseFastMutex', 'KeReleaseGuardedMutex'}


def compile_battery_model(folder): return compile_model(folder, [HERE / 'bus2.c'])


class Suspend(Exception):
    """The running thread has to wait until ready(). Then take() gives the result of the call. due: when the clock alone will make it ready."""
    def __init__(self, what, ready, take=lambda: 0, due=None): self.what, self.ready, self.take, self.due = what, ready, take, due


class Thread:
    def __init__(self, name, address, args, irql, stack):
        self.name, self.address, self.args, self.irql, self.stack = name, address, args, irql, stack
        self.context = self.resume = self.wait = self.result = self.at_end = self.at_begin = None
        self.done, self.locks = False, []


class Lock:
    def __init__(self, name, irql): self.name, self.irql, self.owner = name, irql, None


class Request:
    """One IRP_MJ_DEVICE_CONTROL."""
    def __init__(self, code, irp, buffer, out, sent): self.code, self.irp, self.buffer, self.out, self.sent = code, irp, buffer, out, sent; self.status = self.data = self.done = self.by = None


class BatteryDriver(Driver):
    def __init__(self, image, mapping, model, battc, chip=S7040, seed=None, connected_standby=True, battery=True, **k):
        """seed: the threads change at random at their calls into the kernel. battery: False for a tablet that has none. More things to refuse: 'battery spin', 'battery wait 0', 'battery wait 1',
        'battery timer', 'battery map 0' to 'battery map 3', 'interface 0', 'interface 1', 'notification', 'pool 0' and 'pool 1', 'work item'."""
        self.threads, self.current, self.suspend, self.back = [], None, None, 0
        self.shuffle = random.Random(seed) if seed is not None else None
        self.stacks, self.locks, self.objects, self.order = [], {}, {}, {}
        self.battery_timer, self.battery_due, self.battery_callback = None, None, None
        self.round_lock, self.due_at_stop = None, False         # due_at_stop: the timer is due in the very moment in which the driver stops it
        self.kernel_events, self.kernel_timers, self.dpcs, self.items, self.allocated, self.freed = {}, {}, {}, {}, {}, []
        self.interfaces, self.notifications, self.requests, self.clients = {}, {}, {}, []
        self.battery_windows, self.battery_mapped, self.attached, self.connected_standby = {}, {}, False, connected_standby
        self.battery_writes, self.battery_touched, self.pool_next, self.deepest = 0, 0, POOL, 0
        self.battery_preempt, self.battery_looks, self.rounds, self.longest, self.stalled = None, 0, 0, 0, 0        # longest round, and the longest time that one keeps a processor (us)
        super().__init__(image, mapping, model, chip, **k)
        self.m.bus2_fault.restype = ctypes.c_char_p; self.m.bus2_read.restype = ctypes.c_uint
        self.m.bus2_start()
        self.uc.mem_map(STACKS, 0x100000); self.uc.mem_map(POOL, POOL_SIZE)
        self.names = sorted((int(a, 16), n, o) for n, a, o in re.findall(r'^ 0001:[\da-f]{8}\s+(\S+)\s+([\da-f]{8}) f (?:i )?\s*(\S+)', mapping, re.M)); self.places = [a for a, _, _ in self.names]
        self.ticks_of_windows = self.alloc(16)
        self.pdo = self.alloc(0x100); self.put(self.pdo + 8, 0x7008)
        self.load(battc)
        if battery: self.cell(60); self.charger()
        self.call(BATTC + 0x9000, self.alloc(8))        # DllInitialize()

    def load(self, data):
        need(hashlib.sha256(data).hexdigest() == BATTC_SHA256, 'another battc.sys')
        pe = pefile.PE(data=data); need(pe.OPTIONAL_HEADER.ImageBase == BATTC, 'battc.sys')
        self.uc.mem_map(BATTC, (pe.OPTIONAL_HEADER.SizeOfImage + 0xfff) & ~0xfff); self.uc.mem_write(BATTC, pe.get_memory_mapped_image())
        self.put(pe.DIRECTORY_ENTRY_LOAD_CONFIG.struct.SecurityCookie, 0x5a351503)
        for d in pe.DIRECTORY_ENTRY_IMPORT:
            for i in d.imports: self.put(i.address, self.ticks_of_windows if i.name == b'KeTickCount' else self.stub(i.name.decode()))
        exports = {e.name: e.address for e in pe.DIRECTORY_ENTRY_EXPORT.symbols}
        for d in self.pe.DIRECTORY_ENTRY_IMPORT:
            if d.dll.lower() == b'battc.sys':
                for i in d.imports: self.put(i.address, BATTC + exports[i.name])

    # ---- threads ----
    @property
    def now(self): return self.m.model_now()

    def advance_to(self, t):
        while self.now < t: self.m.model_advance(min(t - self.now, 1 << 30))

    def spawn(self, name, address, *args, irql=0):
        if not self.stacks: self.stacks = [STACKS + STACK_SIZE * n for n in range(80)]
        t = Thread(name, address & ~1, args, irql, self.stacks.pop(0)); self.threads.append(t); return t

    def can(self, t): return t.wait is None or t.wait.ready()

    def slice(self, t):
        """Lets a thread run until it waits, rests or ends."""
        uc, self.current, self.suspend = self.uc, t, None
        top = t.stack + STACK_SIZE - 0x40
        if t.context is None:
            if t.at_begin: t.at_begin()
            for i, a in enumerate(t.args[:4]): uc.reg_write(R[i], a)
            for i, a in enumerate(t.args[4:]): self.put(top + 4 * i, a)
            uc.reg_write(UC_ARM_REG_SP, top); uc.reg_write(UC_ARM_REG_LR, RETURN | 1); at = t.address
            self.uc.mem_write(t.stack, bytes(16))
        else:
            uc.context_restore(t.context); wait, t.wait = t.wait, None; uc.reg_write(UC_ARM_REG_R0, wait.take() & 0xffffffff); at = t.resume
        ticks = self.now * 10 // 156250 + 0x1503500000; self.uc.mem_write(self.ticks_of_windows, struct.pack('<III', ticks & 0xffffffff, ticks >> 32, ticks >> 32))
        self.m.model_driver(1)
        try: uc.emu_start(at | 1, RETURN, count=60_000_000)
        except UcError as e: raise self.error or AssertionError(f'{t.name}: {e} at {uc.reg_read(UC_ARM_REG_PC):#x}, from {self.place(uc.reg_read(UC_ARM_REG_LR))}')
        self.m.model_driver(0)
        if self.error: raise self.error
        for fault in (self.m.model_fault().decode(), self.m.bus2_fault().decode()): need(not fault, f'{t.name}: {fault}')
        if self.suspend: t.context, t.resume, t.wait = uc.context_save(), self.back & ~1, self.suspend; return
        need(uc.reg_read(UC_ARM_REG_PC) == RETURN and uc.reg_read(UC_ARM_REG_SP) == top, f'{t.name} did not return: {uc.reg_read(UC_ARM_REG_PC):#x}')
        need(not t.locks, f'{t.name} still holds {[l.name for l in t.locks]}'); need(self.get(t.stack, 16) == 0, f'{t.name}: the stack is too small')
        t.done, t.result = True, uc.reg_read(UC_ARM_REG_R0); self.threads.remove(t); self.stacks.append(t.stack)
        if t.at_end: t.at_end(t.result)

    def fire(self):
        """What the clock starts: the timer of the battery and those of battc.sys."""
        if self.battery_due is not None and self.now >= self.battery_due and not any(t.name == 'round' for t in self.threads):
            self.battery_due = None; self.rounds += 1; begin = self.now
            t = self.spawn('round', self.battery_callback, self.battery_timer); t.stalled = 0
            def end(_): self.longest = max(self.longest, self.now - begin); self.stalled = max(self.stalled, t.stalled)
            t.at_end = end
        for timer, (due, dpc) in list(self.kernel_timers.items()):
            if self.now >= due:
                del self.kernel_timers[timer]; routine, context = self.dpcs[dpc]; self.spawn('dpc', routine, dpc, context, 0, 0, irql=2)

    def pick(self):
        ready = [t for t in self.threads if self.can(t)]
        return (self.shuffle.choice(ready) if self.shuffle else ready[0]) if ready else None

    def next_due(self):
        due = [t.wait.due for t in self.threads if t.wait and t.wait.due is not None] + [d for d, _ in self.kernel_timers.values()]
        if self.battery_due is not None and not any(t.name == 'round' for t in self.threads): due.append(self.battery_due)
        return min(due, default=None)

    def turn(self, end=None):
        """One step of the scheduler. False: nobody has anything to do before end."""
        self.fire()
        for c in list(self.clients): c.look()
        t = self.pick()
        if t: self.slice(t); return True
        due = self.next_due()
        if due is None or end is not None and due > end: return False
        self.advance_to(due); return True

    def run(self, ms, until=lambda: False):
        """The time passes for the battery. The timer of the touch screen rests, tick() of the base class runs it. Gives whether until() came true."""
        end = self.now + int(1000 * ms)
        while not until():
            if self.now > end: return False
            if not self.turn(end): self.advance_to(end + 1)
        return True

    def call(self, address, *args):
        t = self.spawn('call', address, *args)
        while not t.done:
            if self.can(t) and not self.shuffle: self.slice(t)
            elif not self.turn(): raise AssertionError('everybody waits: ' + ', '.join(f'{x.name} for {x.wait and x.wait.what}' for x in self.threads))
        need(not self.locked and not self.spin, 'a lock is still held')
        return t.result

    def tick(self, n=1):
        for _ in range(n):
            if self.timer_due is not None:
                while self.turn(self.timer_due) and self.now < self.timer_due: pass
            super().tick()

    def call_out(self, uc, address, size, unused):
        try:
            name = self.stubs[address]; t = self.current; sp = uc.reg_read(UC_ARM_REG_SP); self.deepest = max(self.deepest, t.stack + STACK_SIZE - 0x40 - sp)
            if name.startswith('Wdf') and not name.startswith('WdfVersion'): need(self.arg(0) == self.globals, name + ': wrong globals')
            method = getattr(self, name, None); need(method, 'not modelled: ' + name)
            need(t.irql <= (0 if name in PASSIVE_ONLY else 1 if name in BELOW_DISPATCH else 2), f'{name} at IRQL {t.irql}')
            self.back = uc.reg_read(UC_ARM_REG_LR)
            try: result = method()
            except Suspend as s: self.suspend = s; uc.emu_stop(); return
            if result is not None: uc.reg_write(UC_ARM_REG_R0, result & 0xffffffff)
            if self.shuffle and self.shuffle.random() < .15:
                value = uc.reg_read(UC_ARM_REG_R0); self.suspend = Suspend('its turn', lambda: True, lambda: value); uc.emu_stop()
        except Exception as e:
            self.error = self.error or e; uc.emu_stop()

    def place(self, address):
        """The function and the object file that this belongs to."""
        i = bisect.bisect_right(self.places, address & ~1) - 1
        return self.names[i][1:] if i >= 0 and address < self.base + self.pe.OPTIONAL_HEADER.SizeOfImage else (f'{address:#x}', 'battc.sys' if BATTC <= address < BATTC + 0xd000 else '?')

    # ---- locks. Everybody has to take them in the same order ----
    def lock(self, key, name, irql):
        o = self.locks.setdefault(key, Lock(name, irql)); t = self.current; need(o.owner is not t, f'{name} is taken twice')
        for held in t.locks:
            self.order.setdefault((held.name, name), t.name); need((name, held.name) not in self.order, f'{held.name} and {name} are taken in both orders')
        def take(): o.owner = t; t.locks.append(o); o.before = t.irql; t.irql = max(t.irql, irql); return 0
        if o.owner: raise Suspend(name, lambda: o.owner is None, take)
        return take()

    def unlock(self, key):
        o = self.locks[key]; t = self.current; need(o.owner is t, f'{o.name} is not ours'); need(t.locks[-1] is o or o.irql < 2, 'order of the releases')
        o.owner = None; t.locks.remove(o); t.irql = o.before; return 0

    def create(self, kind, original):
        """The first lock or timer of a kind is that of the touch screen."""
        n = sum(k == kind for k in self.objects.values()); base = {'spin': 0x7002, 'wait': 0x7003, 'timer': 0x7004}[kind]
        attributes = self.arg(2 if kind == 'timer' else 1); need(self.get(attributes) == 32 and self.get(attributes + 20) == self.device, kind + ': parent')
        if not n: self.objects[base] = kind; return original()
        if f'battery {kind}' in self.refuse or f'battery {kind} {n - 1}' in self.refuse: return 0xc000009a
        handle = 0x7200 + len(self.objects); self.objects[handle] = kind
        if kind == 'wait' and n == 1: self.round_lock = handle
        self.put(self.arg(3 if kind == 'timer' else 2), handle)
        if kind == 'timer':
            config = self.arg(1); need(self.get(config + 8) == 0 and not self.get(config + 12, 1) and self.get(attributes + 12) == 2, 'timer: not passive, or periodic')
            self.battery_timer, self.battery_callback = handle, self.get(config + 4)
        return 0

    def WdfSpinLockCreate(self): return self.create('spin', super().WdfSpinLockCreate)
    def WdfWaitLockCreate(self): return self.create('wait', super().WdfWaitLockCreate)
    def WdfTimerCreate(self): return self.create('timer', super().WdfTimerCreate)
    def WdfSpinLockAcquire(self): return super().WdfSpinLockAcquire() if self.arg(1) == 0x7002 else self.lock(self.arg(1), 'shown lock', 2)
    def WdfSpinLockRelease(self): return super().WdfSpinLockRelease() if self.arg(1) == 0x7002 else self.unlock(self.arg(1))
    def WdfWaitLockAcquire(self):
        if self.arg(1) == 0x7003: return super().WdfWaitLockAcquire()
        need(not self.arg(2), 'timeout'); taken = self.lock(self.arg(1), f'wait lock {self.arg(1):#x}', 0)
        if self.due_at_stop and self.arg(1) == self.round_lock and self.current.name == 'call' and self.battery_due is not None: self.battery_due = self.now; self.fire()
        return taken
    def WdfWaitLockRelease(self): return super().WdfWaitLockRelease() if self.arg(1) == 0x7003 else self.unlock(self.arg(1))
    def WdfTimerStart(self):
        if self.arg(1) == 0x7004: return super().WdfTimerStart()
        due = self.signed64(self.arg(2) | self.arg(3) << 32); need(self.arg(1) == self.battery_timer and -30000 * 10000 <= due < 0, 'timer')
        was = self.battery_due; self.battery_due = self.now - due // 10; return was is not None

    def WdfTimerStop(self):
        if self.arg(1) == 0x7004: return super().WdfTimerStop()
        need(self.arg(1) == self.battery_timer and self.arg(2), 'does not wait'); was, self.battery_due = self.battery_due, None
        running = [t for t in self.threads if t.name == 'round']; need(self.current not in running, 'the timer waits for itself')
        if running: raise Suspend('the round', lambda: all(t.done for t in running), lambda: was is not None)
        return was is not None

    # ---- kernel ----
    def KeStallExecutionProcessor(self):
        if self.current.name == 'round': self.current.stalled += self.arg(0)
        super().KeStallExecutionProcessor()

    def KeDelayExecutionThread(self):
        if self.current.name == 'call' and self.battery_due is None: return super().KeDelayExecutionThread()
        due = self.now - self.signed64(self.get(self.arg(2), 8)) // 10; raise Suspend('time', lambda: self.now >= due, due=due)

    def RtlInitUnicodeString(self):
        if self.arg(1): return super().RtlInitUnicodeString()
        self.uc.mem_write(self.arg(0), bytes(8))

    def ExAllocatePoolWithTag(self):
        size = (self.arg(1) + 23) & ~15; self.battery_touched += 1
        if f'pool {self.battery_touched - 1}' in self.refuse: return 0
        for i, (p, n) in enumerate(self.freed[:-16]):       # what has just been freed is not used again so soon
            if n == size: del self.freed[i]; break
        else: p = self.pool_next; self.pool_next += size; need(self.pool_next <= POOL + POOL_SIZE, 'the pool is empty')
        self.uc.mem_write(p, b'\xcd' * size); self.allocated[p] = size; return p

    def ExFreePoolWithTag(self):
        p = self.arg(0); need(p in self.allocated, f'{p:#x} is freed and was not allocated'); n = self.allocated.pop(p); self.uc.mem_write(p, b'\xdd' * n); self.freed.append((p, n))

    def IoAllocateWorkItem(self):
        need(self.arg(0) == 0x7005, 'work item of another device')
        if 'work item' in self.refuse: return 0
        p = self.alloc(32); self.items[p] = None; return p

    def IoFreeWorkItem(self): need(self.items.pop(self.arg(0), 1) is None, 'a work item is freed while it runs')
    def IoQueueWorkItem(self):
        item, routine, queue, context = (self.arg(i) for i in range(4)); need(self.items[item] is None, 'a work item is queued twice'); self.items[item] = 'queued'
        t = self.spawn('worker', routine, 0x7005, context)
        def begin(): self.items[item] = None        # it may be queued again as soon as the routine runs
        t.at_begin = begin

    def KeInitializeGuardedMutex(self): self.locks[self.arg(0)] = Lock('mutex of the class', 0)
    def KeAcquireGuardedMutex(self): return self.lock(self.arg(0), 'mutex of the class', 1)
    def KeReleaseGuardedMutex(self): return self.unlock(self.arg(0))
    def ExAcquireFastMutex(self): need(self.get(self.arg(0)) == 1, 'a mutex that was not set up'); return self.lock(self.arg(0), 'mutex of battc.sys', 1)
    def ExReleaseFastMutex(self): return self.unlock(self.arg(0))
    def IoAcquireCancelSpinLock(self):
        p, before = self.arg(0), self.current.irql
        try: self.lock('cancel', 'cancel lock', 2)
        except Suspend as s:
            take = s.take
            def later(): self.put(p, before, 1); return take()
            s.take = later; raise
        self.put(p, before, 1)

    def IoReleaseCancelSpinLock(self): need(self.arg(0) == self.locks['cancel'].before, 'IRQL'); return self.unlock('cancel')
    def KeGetCurrentIrql(self): return self.current.irql
    def KeInitializeEvent(self): self.kernel_events[self.arg(0)] = bool(self.arg(2))
    def KeSetEvent(self):
        p = self.arg(0)
        if p == self.event: return super().KeSetEvent()
        need(p in self.kernel_events, 'an unknown event'); was, self.kernel_events[p] = self.kernel_events[p], True; return was

    def KeWaitForSingleObject(self):
        p = self.arg(0)
        if p == self.event: return super().KeWaitForSingleObject()
        need(p in self.kernel_events and not self.arg(4), 'an unknown event')
        def take(): self.kernel_events[p] = False; return 0
        if self.kernel_events[p]: return take()
        raise Suspend('an event', lambda: self.kernel_events[p], take)

    def KeInitializeTimer(self): pass
    def KeInitializeDpc(self): self.dpcs[self.arg(0)] = self.arg(1), self.arg(2)
    def set_timer(self, dpc):
        due = self.signed64(self.arg(2) | self.arg(3) << 32); need(due < 0, 'absolute time'); was = self.arg(0) in self.kernel_timers; self.kernel_timers[self.arg(0)] = self.now - due // 10, dpc; return was

    def KeSetTimer(self): return self.set_timer(self.arg(4))
    def KeSetCoalescableTimer(self): need(not self.arg(4), 'period'); return self.set_timer(self.arg(6))
    def KeCancelTimer(self): return self.kernel_timers.pop(self.arg(0), None) is not None
    def KeQueryTimeIncrement(self): return 156250
    def EtwRegister(self): self.put(self.arg(3), 0x7700, 8); return 0
    def EtwEventEnabled(self): return 0
    def RtlQueryRegistryValuesEx(self): return 0xc0000034
    def ZwPowerInformation(self): need((self.arg(0), self.arg(1), self.arg(4)) == (0x42, 0, 1), 'power information'); self.put(self.arg(3), int(self.connected_standby), 1); return 0

    def IoRegisterDeviceInterface(self):
        n = len(self.interfaces)
        if f'interface {n}' in self.refuse: return 0xc000009a
        need(self.arg(0) == self.pdo and not self.arg(2), 'interface'); guid = bytes(self.uc.mem_read(self.arg(1), 16)).hex(); name = f'\\??\\battery{n}'.encode('utf-16le')
        need(guid not in [g for g, _ in self.interfaces.values()] or not self.attached, 'the same interface again')
        p = POOL + POOL_SIZE - 0x40 * (n + 1); self.uc.mem_write(p, name); self.allocated[p] = 0x30; self.put(self.arg(3), len(name), 2); self.put(self.arg(3) + 2, len(name) + 2, 2); self.put(self.arg(3) + 4, p)
        self.interfaces[name.decode('utf-16le')] = guid, False; return 0

    def IoSetDeviceInterfaceState(self): name = self.text(self.arg(0)); self.interfaces[name] = self.interfaces[name][0], bool(self.arg(1)); return 0
    def IoRegisterPlugPlayNotification(self):
        if 'notification' in self.refuse: return 0xc000009a
        need((self.arg(0), self.arg(1), self.arg(3)) == (2, 1, 0x7008), 'notification'); h = 0x7800 + len(self.notifications); self.notifications[h] = True; self.put(self.arg(6), h); return 0

    def IoUnregisterPlugPlayNotificationEx(self): need(self.notifications.pop(self.arg(0), None), 'notification'); return 0

    # ---- framework ----
    def WdfDeviceInitSetPnpPowerEventCallbacks(self): super().WdfDeviceInitSetPnpPowerEventCallbacks(); p = self.arg(2); self.managed_cleanup, self.managed_init = self.get(p + 28), self.get(p + 36)
    def WdfDeviceWdmGetPhysicalDevice(self): return self.pdo
    def WdfDeviceOpenRegistryKey(self):
        if self.place(self.back)[1] != 'batdev.obj': return super().WdfDeviceOpenRegistryKey()
        need((self.arg(1), self.arg(2)) == (self.device, 1), 'registry key'); self.put(self.arg(5), 0x7009)
        return 0xc0000034 if 'registry' in self.refuse else 0

    def WdfRegistryAssignValue(self):
        if self.arg(1) != 0x7009: return super().WdfRegistryAssignValue()
        need(self.arg(3) == 3 and self.text(self.arg(2)) == 'MochaBattery', 'registry value'); self.registry['MochaBattery'] = bytes(self.uc.mem_read(self.arg(5), self.arg(4))); self.battery_writes += 1; return 0

    def WdfRegistryClose(self): return None if self.arg(1) == 0x7009 else super().WdfRegistryClose()

    # ---- the registers of the battery ----
    def MmMapIoSpace(self):
        if self.place(self.back)[1] != 'bus2.obj': return super().MmMapIoSpace()
        address, size = self.arg(0), self.arg(2); need(not self.arg(1) and self.arg(3) == 0 and PAGES.get(address) == size, 'mapping')
        if 'map' in self.refuse or f'battery map {list(PAGES).index(address)}' in self.refuse: return 0
        if address not in self.battery_windows:
            va = self.battery_windows[address] = BATTERY_IO + 0x1000 * len(self.battery_windows); self.uc.mmio_map(va, 0x1000, self.battery_read, address, self.battery_write, address)
        va = self.battery_windows[address]; need(va not in self.battery_mapped, 'mapped twice'); self.battery_mapped[va] = address, size; return va

    def MmUnmapIoSpace(self):
        if self.arg(0) not in self.battery_mapped: return super().MmUnmapIoSpace()
        need(self.battery_mapped.pop(self.arg(0))[1] == self.arg(1), 'unmapping')

    def battery_look(self, offset, size, address):
        if size != 4 or self.battery_windows[address] not in self.battery_mapped or offset >= PAGES[address]: self.error = self.error or AssertionError(f'register {address + offset:#x}, {size} bytes')
        self.battery_looks += 1
        if self.battery_preempt and self.battery_looks % self.battery_preempt[0] == 0: self.m.model_advance(self.battery_preempt[1])

    def battery_read(self, uc, offset, size, address): v = self.m.bus2_read(address + offset); self.battery_look(offset, size, address); return v
    def battery_write(self, uc, offset, size, value, address): self.battery_look(offset, size, address); self.m.bus2_write(address + offset, ctypes.c_uint(value & 0xffffffff))

    # ---- requests ----
    def request(self, code, data=b'', out=0):
        """A program or the kernel sends one. Gives it back at once."""
        irp, buffer = self.pool(0x70 + 3 * 0x28), self.pool(max(len(data), out, 4)); stack = irp + 0x70 + 2 * 0x28
        self.uc.mem_write(irp, bytes(0x70 + 3 * 0x28)); self.uc.mem_write(buffer, data)
        for offset, value, n in ((0, 6, 2), (0xc, buffer, 4), (0x22, 3, 1), (0x23, 3, 1), (0x60, stack, 4)): self.put(irp + offset, value, n)
        for offset, value, n in ((0, 14, 1), (8, out, 4), (0xc, len(data), 4), (0x10, code, 4)): self.put(stack + offset, value, n)
        q = self.requests[irp] = Request(code, irp, buffer, out, self.now); t = self.spawn('request', self.control, self.device, irp)
        def end(status):
            if status == PENDING: need(q.done or self.get(stack + 3, 1) & 1, 'pending, but not marked')
            else: need(q.done and q.status == status, f'returns {status:#x}, but the request has {q.status}')
        t.at_end = end; return q

    def pool(self, size):
        """Memory that belongs to Windows."""
        size = (size + 15) & ~15
        for i, (p, n) in enumerate(self.freed[:-16]):
            if n == size: del self.freed[i]; return p
        p = self.pool_next; self.pool_next += size; need(self.pool_next <= POOL + POOL_SIZE - 0x1000, 'the pool is empty'); return p

    def complete(self, irp, by):
        q = self.requests.pop(irp, None); need(q, 'an unknown request is completed'); need(not self.get(irp + 0x38), 'completed with a cancel routine')
        q.status, n = self.get(irp + 0x18), self.get(irp + 0x1c); need(q.status != PENDING, 'completed as pending'); need(q.status >> 31 or n <= q.out, f'{n} bytes for a buffer of {q.out}')
        q.data = bytes(self.uc.mem_read(q.buffer, n)) if not q.status >> 31 else b''; q.done, q.by = self.now, by
        for p, size in ((irp, 0x70 + 3 * 0x28), (q.buffer, 0)):
            if size: self.uc.mem_write(p, b'\xdd' * size); self.freed.append((p, (size + 15) & ~15))

    def IofCompleteRequest(self): need(self.current.irql <= 2, 'IRQL'); self.complete(self.arg(0), 'driver')
    def WdfDeviceWdmDispatchPreprocessedIrp(self):
        irp = self.arg(2); need(self.arg(1) == self.device and self.get(irp + 0x23, 1) == 4 and self.get(irp + 0x60) == irp + 0x70 + 3 * 0x28, 'the framework needs the stack location again')
        self.put(irp + 0x18, INVALID); self.put(irp + 0x1c, 0); self.complete(irp, 'framework'); return INVALID

    def cancel(self, q):
        """As IoCancelIrp()."""
        if q.done: return
        routine = self.get(q.irp + 0x38); self.put(q.irp + 0x24, 1, 1)
        if not routine: return
        need('cancel' not in self.locks or not self.locks['cancel'].owner, 'model: cancel lock'); self.put(q.irp + 0x38, 0); self.put(q.irp + 0x25, 0, 1)
        t = self.spawn('cancel', routine, 0x7005, q.irp, irql=2); o = self.locks.setdefault('cancel', Lock('cancel lock', 2)); o.owner, o.before = t, 0; t.locks.append(o)

    # ---- the tablet ----
    def gauge(self, **values):
        at = dict(kelvin10=6, mv=8, flags=10, remaining=16, full=18, ma=20, percent=32, design=46)
        for k, v in values.items(): self.m.bus2_gauge(at[k], v & 0xffff)

    def cell(self, percent, ma=-400, mv=None, **more):
        self.gauge(**{**dict(percent=percent, ma=ma, mv=mv or 3400 + 9 * percent, flags=0x108 | (ma <= 0), kelvin10=2981, full=6400, remaining=64 * percent, design=6520), **more})

    def charger(self, kind=0, charge=0, power=None): self.m.bus2_charger(8, kind << 6 | charge << 4 | (4 if (kind in (1, 2) if power is None else power) else 0))
    def trouble(self, chip, count, kind, skip=0): self.m.bus2_trouble(chip, skip, count, kind)

    # ---- the life of the device ----
    def power_on(self):
        super().power_on()
        if not self.attached: need(self.call(self.managed_init, self.device) == 0, 'SelfManagedIoInit'); self.attached = True

    def power_off(self): super().power_off(); need(not self.battery_mapped and self.battery_due is None, 'something of the battery is left behind')

    def remove(self):
        """After power_off(). Nothing may be left."""
        self.call(self.managed_cleanup, self.device); self.attached = False; self.run(10)
        need(not self.requests, 'requests are lost'); need(not self.allocated and not self.items and not self.notifications and not self.kernel_timers, f'left behind: {self.allocated} {self.items} {self.notifications} {self.kernel_timers}')
        need(not self.threads and self.battery_due is None and not any(on for _, on in self.interfaces.values()), 'something still runs')

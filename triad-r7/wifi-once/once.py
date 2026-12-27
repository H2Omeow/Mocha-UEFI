#!/usr/bin/python3 -B
"""How often does Windows get one WLAN request back? once.py DRIVER BUILD.JSON [--most N] [COMMAND ...] prints one line of JSON.

The linked mochawifi.sys and Microsoft's own sdport.sys of 15035 run in one emulated processor. Only the kernel's timers,
queues and locks and the controller's registers are small models. The parts that can meet on different processors are
steps: the interrupt, the DPC of the interrupt (0x42a4), the DPC for the end of a request (0x2a78), the timer that runs
out, its DPC (0x3134), the recovery in a worker thread (0x9e10), and once a full reset of the host. For every command
below, every order of these steps that the queues allow is tried, from the start until nothing is left to do. The recovery
is also stopped before each of its two line resets, so that the other steps can come in between. Each command is started
twice: with the timer running, and with a timer that ran out before the driver saw the command.

In every order the IRP must be completed exactly once, the request must be back on the port's list, no timer may be left,
and the next command must go through (unless the host was not ready). 'twice' and 'never' count the orders in which that is not so.
'polled' says what the driver does with one CMD52 of a port that starts no timer (byte 0xae0 of its slot, for a loop at 0x363c).
--most N stops after N states, for the old driver: there the first hundred already show it.
"""
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / 'windows-desktop/sdmmc3-driver'), str(ROOT / 'wifi-board')]      # both have a build.py; the first one is wanted
import pefile                                                   # noqa: E402
import test_driver as sd                                        # noqa: E402
import verify as board                                          # noqa: E402
from unicorn import UC_HOOK_CODE                                # noqa: E402
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP     # noqa: E402

SDPORT = ROOT / 'build/win15035-idle-check.3nBYD9X5/sdport.sys'
SDPORT_SHA256 = 'ac5249a865f1a233eb975d51d4abea867f160d16e0be019caaad02a484782b6b'
WORK, STUBS = 0x5000000, 0x6000000
CONTROLLER, SLOT, TABLE, FDO, PDO, CHILD, IRP, STACK, EVENTS, LOG, DRIVER, EXTENSION, ITEM, INTERRUPT = (
    WORK + n for n in (0, 0x2000, 0x4800, 0x4900, 0x4a00, 0x4b00, 0x5200, 0x5300, 0x5400, 0x5500, 0x5700, 0x5800, 0x5900, 0x5a00))
R = sd.REQUEST
SYNCHRONIZED = STUBS + 0xf00
ANSWERED, DONE, WRITE_READY, READ_READY, ERROR = 1, 2, 0x10, 0x20, 0x8000
R5_ERROR = 0x0800
# name: (index, direction, blocks, what the controller reports one after the other: (events, errors), answer of the chip)
COMMANDS = {
    'CMD52': (52, 0, 1, [(ANSWERED, 0)], 0),
    'CMD52, the chip says no': (52, 0, 1, [(ANSWERED, 0)], R5_ERROR),
    'CMD52, damaged answer': (52, 0, 1, [(ERROR, 2)], 0),
    'CMD52, no answer': (52, 0, 1, [], 0),
    'CMD52, late error': (52, 0, 1, [(ANSWERED, 0), (ERROR, 1)], 0),
    'CMD53 read': (53, 1, 2, [(ANSWERED | READ_READY, 0), (READ_READY, 0), (DONE, 0)], 0),
    'CMD53 read, damaged data': (53, 1, 2, [(ANSWERED | READ_READY, 0), (ERROR, 0x20)], 0),
    'CMD53 read, data stop': (53, 1, 2, [(ANSWERED | READ_READY, 0)], 0),
    'CMD53 write': (53, 2, 1, [(ANSWERED | WRITE_READY, 0), (DONE, 0)], 0),
    'CMD53 write, the chip says no': (53, 2, 1, [(ANSWERED | WRITE_READY, 0), (DONE, 0)], R5_ERROR),
    'CMD52, the host is not ready': (52, 0, 1, [], 0),
}


class Data:
    """The FIFO never runs dry; which bytes arrive where is checked in ../wifi-start-fix."""
    def popleft(self): return 0x12345678
    def clear(self): pass


class Model(board.WinHost):
    def __init__(self, folder):
        super().__init__(folder)
        self.fifo_in = Data()
        raw = SDPORT.read_bytes()
        sd.check(hashlib.sha256(raw).hexdigest() == SDPORT_SHA256, 'another sdport.sys')
        pe, uc = pefile.PE(data=raw), self.uc
        self.port = pe.OPTIONAL_HEADER.ImageBase
        uc.mem_map(self.port, pe.OPTIONAL_HEADER.SizeOfImage + 0xfff & ~0xfff); uc.mem_write(self.port, pe.get_memory_mapped_image())
        uc.mem_map(WORK, 0x8000); uc.mem_map(STUBS, 0x1000)
        self.names = {}
        for dll in pe.DIRECTORY_ENTRY_IMPORT:
            for entry in dll.imports:
                at = STUBS + 4 * len(self.names)
                self.names[at] = entry.name.decode()
                uc.mem_write(at, b'\x70\x47'); self.put(entry.address, at | 1)
        uc.mem_write(SYNCHRONIZED, b'\x70\x47')
        uc.hook_add(UC_HOOK_CODE, self.kernel, begin=STUBS, end=STUBS + 0xeff)
        uc.hook_add(UC_HOOK_CODE, self.synchronized, begin=SYNCHRONIZED, end=SYNCHRONIZED)
        own = pefile.PE(str(folder / 'mochasd3.sys'))
        ends = next(e.address for e in pe.DIRECTORY_ENTRY_EXPORT.symbols if e.name == b'SdPortCompleteRequest')
        imported = {i.name.decode(): i.address for d in own.DIRECTORY_ENTRY_IMPORT for i in d.imports}
        self.claims = 'KeCancelTimer' in imported
        self.fresh()
        sd.check(self.call('DriverEntry', 0x11, 0x22) == 0 and self.init(0x700b0000) == 0, 'the host driver did not start')
        self.put(imported['SdPortCompleteRequest'], self.port + ends | 1)
        uc.mem_write(TABLE, self.registration)
        for at, value in ((CONTROLLER + 8, FDO), (CONTROLLER + 0x9c, TABLE), (CONTROLLER + 0xbc, sd.SLOT - 8), (CONTROLLER + 0x1288, INTERRUPT), (CONTROLLER + 0x12f8, SLOT),
                          (FDO + 8, DRIVER), (FDO + 0x28, CONTROLLER), (PDO + 0x28, CHILD), (CHILD, 2), (CHILD + 0x580, SLOT),
                          (SLOT + 8, CONTROLLER), (SLOT + 0xa60, sd.SLOT), (SLOT + 0xcfc, 7), (SLOT + 0xd00, LOG),
                          (EVENTS, SLOT), (EVENTS + 0x14, 0x8033), (IRP + 0x60, STACK), (STACK + 0x18, PDO)): self.put(at, value)
        for at in (CONTROLLER + 0x144, CONTROLLER + 0x12f4, SLOT + 0xb44): self.put(at, 1, 1)
        for head in (SLOT + 0xb3c, SLOT + 0xb58, SLOT + 0xb60): self.put(head, head); self.put(head + 4, head)
        self.run(0x4810, EVENTS, irql=3)
        entry = self.base + self.manifest['symbols']['MochaBusOperation']
        uc.hook_add(UC_HOOK_CODE, self.reset_begins, begin=entry, end=entry)
        entry = self.base + self.manifest['symbols']['MochaIssueRequest']
        uc.hook_add(UC_HOOK_CODE, self.issued, begin=entry, end=entry)
        self.ready = self.find_ready()
        self.events, self.reset_left = (), 0
        self.idle = self.save()

    def find_ready(self):
        """Where the driver keeps its flag Ready: the only word whose loss makes the card vanish."""
        present, found = lambda: self.call('MochaGetCardDetectState', sd.SLOT) & 255, []
        sd.check(present() == 1, 'the card is not there')
        for at in range(sd.SLOT, sd.SLOT + self.get(TABLE + 0x44), 4):
            was = self.get(at)
            if was != 1: continue
            self.put(at, 0)
            if not present(): found.append(at)
            self.put(at, was)
        sd.check(len(found) == 1, f'{len(found)} words look like Ready')
        return found[0]

    def issued(self, uc, address, size, _):
        """The repair counts on this: the port never gives the driver a command without a timer (0x2b18 calls 0x314c first)."""
        sd.check(uc.reg_read(UC_ARM_REG_R1) == R and self.timer == self.expect_timer, 'a command without a timer')
        if self.late: self.late = False; self.step('time is up')

    def fresh(self):
        # Once the timer has run out, its DPC is in the queue and nobody can stop it any more, not even by starting the timer again.
        self.timer, self.queue, self.work, self.times, self.back, self.locks, self.said, self.paused, self.stop_at = False, (), (), 0, None, {}, (), None, None

    # ---- the kernel ----

    def external(self, uc, address, size, _):
        if self.stubs[address] == 'KeCancelTimer':
            sd.check(uc.reg_read(UC_ARM_REG_R0) == R + 0xa8 and self.irql <= 2, 'the driver stops another timer')
            uc.reg_write(UC_ARM_REG_R0, self.stop_timer())
        else: super().external(uc, address, size, _)

    def stop_timer(self):
        was, self.timer = self.timer, False
        return int(was)

    def kernel(self, uc, address, size, _):
        name = self.names[address]
        a, b, c, d = (uc.reg_read(r) for r in sd.ARG_REGS)
        result = 0
        if name.startswith('KeAcquireInStackQueuedSpinLock'):
            sd.check(b not in self.locks and a not in (lock for lock, _ in self.locks.values()), 'a lock is taken twice')
            self.locks[b], self.irql = (a, self.irql), max(self.irql, 2)
        elif name.startswith('KeReleaseInStackQueuedSpinLock'): _, self.irql = self.locks.pop(a)
        elif name == 'KeInsertQueueDpc':
            sd.check(a in (FDO + 0x74, SLOT + 0xb6c), 'another DPC')
            what = 'interrupt DPC' if a == FDO + 0x74 else 'end DPC'
            if what not in self.queue: self.queue, result = self.queue + (what,), 1
        elif name == 'KeSetTimer':
            sd.check(a == R + 0xa8 and self.get(uc.reg_read(UC_ARM_REG_SP)) == R + 0xd8, 'another timer')
            result, self.timer = int(self.timer), True
        elif name == 'KeCancelTimer':
            sd.check(a == R + 0xa8, 'another timer')
            result = self.stop_timer()
        elif name in ('IoTryQueueWorkItem', 'IoQueueWorkItemEx'):
            sd.check(b == self.port + 0x9e11 and d == R, 'another work item')
            self.work, result = self.work + ('recovery',), 1
        elif name == 'IoGetDriverObjectExtension': result = EXTENSION
        elif name == 'KeSynchronizeExecution':
            sd.check(a == INTERRUPT and self.back is None, 'another interrupt')
            self.back, self.irql = (uc.reg_read(UC_ARM_REG_LR), self.irql), 3
            uc.reg_write(UC_ARM_REG_R0, c); uc.reg_write(UC_ARM_REG_LR, SYNCHRONIZED | 1); uc.reg_write(UC_ARM_REG_PC, b)
            return
        elif name == 'IofCompleteRequest':
            sd.check(a == IRP, 'another IRP')
            self.times += 1
            self.said += (self.get(IRP + 0x18),)
        elif name in ('KeQueryPerformanceCounter', 'KeQueryInterruptTimePrecise'):
            if a: self.put(a, 10_000_000 if name == 'KeQueryPerformanceCounter' else 0, 8)
            uc.reg_write(UC_ARM_REG_R1, 0)
        elif name not in ('KeSetEvent', 'KeClearEvent', 'KeResetEvent'): raise AssertionError('unexpected import ' + name)
        uc.reg_write(UC_ARM_REG_R0, result)

    def synchronized(self, uc, address, size, _):
        lr, self.irql = self.back
        self.back = None
        uc.reg_write(UC_ARM_REG_LR, lr)

    # ---- running one part ----

    def run(self, rva, *args, irql=2):
        uc, self.irql = self.uc, irql
        for reg, value in ((UC_ARM_REG_SP, sd.STACK + 0xe000), (UC_ARM_REG_LR, sd.STOP | 1), *zip(sd.ARG_REGS, args)): uc.reg_write(reg, value)
        return self.go(self.port + rva | 1, irql)

    def go(self, at, irql):
        uc = self.uc
        uc.emu_start(at, sd.STOP, count=300000)
        if self.paused is None:
            sd.check(uc.reg_read(UC_ARM_REG_PC) == sd.STOP and self.irql == irql and not self.locks and self.lock is None, 'a part did not come back in good order')
        self.irql = 0
        return uc.reg_read(UC_ARM_REG_R0)

    def reset_begins(self, uc, address, size, _):
        """The worker thread stands before a line reset, at PASSIVE_LEVEL and without a lock."""
        if self.stop_at is not None:
            self.stop_at -= 1
            if self.stop_at < 0:
                self.stop_at, self.paused = None, True
                uc.emu_stop()

    # ---- the steps ----

    def begin(self, name, late=False):
        self.late = late
        index, direction, blocks, events, answer = COMMANDS[name]
        self.request(index, direction=direction, blocks=blocks, size=64, response=7)
        self.timer, self.queue, self.work, self.times, self.said, self.paused = False, (), (), 0, (), None
        for head in (SLOT + 0xb58, SLOT + 0xb60): self.put(head, head); self.put(head + 4, head)       # the request is taken from the free list
        self.put(SLOT + 0xb68, 0)
        self.put(R + 0x94, SLOT); self.put(R + 0x54, 0xc0000185)
        self.put(R + 0xa8, 8, 1); self.put(R + 0xd8, 0x13, 1); self.put(R + 0xe8, R)
        self.reg(0x24, 4, 0); self.reg(0x10, 4, answer); self.reg(0x30, 4, 0)
        self.put(self.ready, 'not ready' not in name)
        self.events, self.reset_left = tuple(events), int('not ready' not in name)
        self.run(0x2b18, SLOT, R, IRP, 0, irql=0)

    def steps(self):
        out = []
        if self.events and self.reg(0x38, 4): out.append('interrupt')
        out += self.queue
        if self.timer: out.append('time is up')
        if self.paused: out.append('recovery goes on')
        elif self.work: out += ['recovery', 'recovery until the first reset', 'recovery until the second reset']
        if self.reset_left and not self.paused: out.append('full reset')
        return out

    def step(self, what):
        if what == 'interrupt':
            (events, errors), self.events = self.events[0], self.events[1:]
            self.reg(0x30, 4, events | errors << 16)
            self.run(0x4060, INTERRUPT, CONTROLLER, irql=3)
        elif what == 'interrupt DPC': self.take(what); self.run(0x42a4, FDO + 0x74, FDO, 0, 0)
        elif what == 'end DPC': self.take(what); self.run(0x2a78, SLOT + 0xb6c, SLOT, R, 0)
        elif what == 'time is up':
            self.timer = False
            if 'timer DPC' not in self.queue: self.queue += ('timer DPC',)
        elif what == 'timer DPC': self.take(what); self.run(0x3134, R + 0xd8, R, 0, 0)
        elif what == 'full reset':
            self.reset_left = 0
            self.put(sd.SCRATCH, 2); self.put(sd.SCRATCH + 4, 1)
            self.run(self.base + self.manifest['symbols']['MochaBusOperation'] - self.port, sd.SLOT, sd.SCRATCH, irql=0)
        elif what == 'recovery goes on':
            self.uc.context_restore(self.paused); self.paused = None
            self.uc.mem_write(sd.STACK + 0xc000, self.stack)
            self.go(self.uc.reg_read(UC_ARM_REG_PC) | 1, 0)
        else:
            self.work = self.work[1:]
            self.stop_at = {'recovery': None, 'recovery until the first reset': 0, 'recovery until the second reset': 1}[what]
            self.run(0x9e10, FDO, R, ITEM, irql=0)
            if self.paused: self.paused, self.stack = self.uc.context_save(), bytes(self.uc.mem_read(sd.STACK + 0xc000, 0x2000))
            self.stop_at = None

    def take(self, what): self.queue = tuple(x for x in self.queue if x != what)

    MODEL = 'timer queue work times said events reset_left paused stack'.split()
    stack, late, expect_timer = b'', False, True

    def save(self): return bytes(self.uc.mem_read(sd.MEM, 0x10000)), bytes(self.uc.mem_read(WORK, 0x8000)), bytes(self.mmio), tuple(getattr(self, n) for n in self.MODEL)

    def load(self, state):
        self.uc.mem_write(sd.MEM, state[0]); self.uc.mem_write(WORK, state[1]); self.mmio[:] = state[2]
        for name, value in zip(self.MODEL, state[3]): setattr(self, name, value)

    def key(self, state):
        """What matters for the future. The port's log of events (0xcf8, 0x1d00 and the ring) and the driver's counters of errors do not."""
        work = bytearray(state[1])
        for a, n in ((SLOT + 0xcf8, 0x10), (SLOT + 0x1d00, 0x80), (LOG, 0x100)): work[a - WORK:a - WORK + n] = bytes(n)
        model = [v if n != 'paused' else bool(v) for n, v in zip(self.MODEL, state[3])]
        pc = state[3][self.MODEL.index('paused')] and self.context_pc(state)
        return hashlib.sha256(state[0] + bytes(work) + state[2] + repr((model, pc)).encode()).digest()

    def context_pc(self, state):
        self.uc.context_restore(state[3][self.MODEL.index('paused')])
        return self.uc.reg_read(UC_ARM_REG_PC), self.uc.reg_read(UC_ARM_REG_R1)

    def in_order(self):
        """The request is on the list of free ones, and nothing is pending."""
        get, head, entry = self.get, SLOT + 0xb58, R + 0x58
        return ([get(head), get(head + 4), get(entry), get(entry + 4)] == [entry, entry, head, head] and get(SLOT + 0xb60) == SLOT + 0xb60 and
                not self.timer and not self.queue and not self.work)


def polled(model):
    """A port that starts no timer (its byte 0xae0): does the driver finish an answered command by itself?"""
    model.load(model.idle)
    model.put(SLOT + 0xae0, 1, 1)
    model.expect_timer = False
    model.begin('CMD52')
    model.run(model.base + model.manifest['symbols']['MochaRequestDpc'] - model.port, sd.SLOT, R, ANSWERED, 0)
    model.expect_timer = True
    return f"{model.get(R + 0x54):#x}, {'given back' if model.queue == ('end DPC',) else 'left to the port'}"


def every_order(model, name, most=None):
    todo = []
    for late in (True, False):
        model.load(model.idle)
        model.begin(name, late)
        todo.append((model.save(), ('time is up before the driver sees it',) if late else ()))
    seen, out = {model.key(state) for state, _ in todo}, dict(states=0, ends=0, once=0, twice=0, never=0, example=None, answers=set())
    while todo:
        if out['states'] == most: break
        state, how = todo.pop()
        model.load(state)
        steps = model.steps()
        out['states'] += 1
        # The IRP has gone back a second time: on a real Windows this is the blue screen.
        if model.times > 1:
            out['twice'] += 1; out['ends'] += 1
            if not out['example'] or ('full reset' in how, len(how)) < ('full reset' in out['example'], len(out['example'])): out['example'] = how
            continue
        # A reset may come at any time, or not at all; an order may end without it.
        if not [s for s in steps if s != 'full reset']:
            out['ends'] += 1
            out['answers'] |= {f'{s:#x}' for s in model.said}
            # A host that is not ready refuses the port's line resets as well. The port then masks all events until the host starts again.
            good = model.times == 1 and model.in_order() and ('not ready' in name or next_one(model, state))
            out['once' if good else 'never'] += 1
            if not good and not out['example']: out['example'] = how
        for s in steps:
            model.load(state)
            model.step(s)
            now = model.save()
            k = model.key(now)
            if k not in seen: seen.add(k); todo.append((now, how + (s,)))
    out['answers'] = sorted(out['answers'])
    return out


def next_one(model, state):
    """Does the slot take the next command, and does Windows get it back as well?"""
    model.load(state)
    model.begin('CMD52')
    for s in ('interrupt', 'interrupt DPC', 'end DPC'):
        if s not in model.steps(): return False
        model.step(s)
    return model.times == 1 and model.said == (0,) and model.in_order()


def main():
    driver, manifest, names, most = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:], None
    if names[:1] == ['--most']: most, names = int(names[1]), names[2:]
    with tempfile.TemporaryDirectory(dir=os.environ.get('MOCHA_TMP', '/var/tmp'), prefix='mocha-once-') as tmp:
        folder = Path(tmp)
        (folder / 'mochasd3.sys').write_bytes(driver.read_bytes()); (folder / 'build.json').write_text(manifest.read_text())
        model = Model(folder)
        print(json.dumps(dict(driver_sha256=hashlib.sha256(driver.read_bytes()).hexdigest(), stops_the_timer=model.claims, polled=polled(model), commands={n: every_order(model, n, most) for n in names or COMMANDS})))


if __name__ == '__main__':
    main()

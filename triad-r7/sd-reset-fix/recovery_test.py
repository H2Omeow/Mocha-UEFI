"""How often does Windows get the same request back? recovery_test.py TESTS BUILD prints four things.

result: {case: [times, status, works again]}, 27 cases of a read or a write.

The linked driver and Microsoft's own sdport.sys of 15035 run together in Unicorn, as in test_pio_path_15035.py in the
folder TESTS, whose Port this extends. New here is what the port does after a request's timer has run out: the timer's
DPC (0x3134), the recovery in a work item (0x9e10) and the end of the request (0x2dac). All of that is Microsoft's code;
only the kernel's timers, queues and locks are small models. A second IofCompleteRequest for one request ends a case:
on a real Windows that is bug check 0x44, or 0xA when the request's memory already serves something else. After every
other case the request must be back on the port's list, and the next read and write must go through with the right data.
(When the reset of the lines fails as well, the port leaves the host's interrupts off. One more request runs out then,
and its recovery switches them on.)

commands: {case: [ends, status, the next one waits for its own answer]}, 9 cases of a command without data. While the
port looks at a card, its own thread sends such commands and waits for each of them; no IRP belongs to them, and each
has one second. The one here is CMD7 (0x7c58). A thread that is woken goes on at once, as on another processor, and
sends the next command, as after CMD8 and CMD5, which many cards do not answer. When a command is ended twice, the
second end falls on the next one, and that counts as over before the card has said anything.

Two faults of the port itself, the same with every driver here:
port_alone: a new request that is sent when the port has already marked the card as taken out. The port then finishes
it three times by itself and never asks the driver.
too_fast: the port sends a data command of its own, here CMD6 (0x7f88), and looks at the request only after the driver
has started it (0x2c9c): has it reached its second stage, the transfer, then the port does not wait. That is meant for
the start of the second stage, but it is also true when the card answers so fast that the interrupt has been handled
before the thread comes back. The thread then goes on in the middle of the transfer, nobody clears the event of its
end, and the next command counts as over as soon as it is sent. When it was the last one, the port puts the request
back on the list of free ones while it is still on the list of active ones (0x3098). The routine that goes through the
active ones (0x4394) then comes to the head of the free list and gives it to the driver as a request.
check.py runs this for each driver.
"""
import hashlib
import json
from collections import deque
from pathlib import Path
import sys

sys.dont_write_bytecode = True
TESTS, BUILD = map(Path, sys.argv[1:3])
sys.path.insert(0, str(TESTS))
import test_sdport_policy_15035                                 # noqa: E402,F401  first: the INF files it knows belong to the original build
import replay_wp_15035 as replay                                # noqa: E402
replay.OUT, replay.BOARD_SHA = BUILD, hashlib.sha256((BUILD / 'mochasd3.sys').read_bytes()).hexdigest()
import test_pio_path_15035 as pio                               # noqa: E402
from test_pio_path_15035 import *                               # noqa: E402,F403
from test_driver import SCRATCH                                 # noqa: E402
RECOVERY, WORK, CARD_WORK, DRIVER, EXTENSION = 0x9e10, *(ARENA + n for n in (0x3f00, 0x3f40, 0x3f80, 0x3fc0))
LIST_HEAD = PORT_SLOT + 0xb58 - 0x58                            # the head of the list of free requests, taken for a request
R0, R1, LR, PC, SP = arm.UC_ARM_REG_R0, arm.UC_ARM_REG_R1, arm.UC_ARM_REG_LR, arm.UC_ARM_REG_PC, arm.UC_ARM_REG_SP


class Port(pio.Port):
    """pio.Port with the request timer and the work items. A DPC that is queued at PASSIVE_LEVEL runs at once."""

    most = 1                                                    # a case ends when a request is finished more often than this
    depth, due, times, waiting, ended, meanwhile = 0, False, 0, None, 0, None

    def __init__(self, pe):
        self.set = {PORT_SLOT + 0xb48}                          # the events that are set: the port is idle
        super().__init__(pe, V2, V2_INF_SHA256)
        h = self.h
        self.work, self.back, self.by, self.answers = deque(), None, [], []
        imports = {i.name.decode(): i.address for d in pe.DIRECTORY_ENTRY_IMPORT for i in d.imports if i.name}
        for i, name in enumerate(('IoTryQueueWorkItem', 'IoQueueWorkItemEx', 'IoGetDriverObjectExtension', 'KeWaitForSingleObject'), 32):
            h.put(imports[name], KERNEL + 4 * i | 1)
            h.uc.mem_write(KERNEL + 4 * i, bytes.fromhex('7047'))
            h.uc.hook_add(UC_HOOK_CODE, self.kernel, user_data=name, begin=KERNEL + 4 * i, end=KERNEL + 4 * i)
        self.synchronized = KERNEL + 0x100
        h.uc.mem_write(self.synchronized, bytes.fromhex('7047'))
        h.uc.hook_add(UC_HOOK_CODE, self.leave_synchronized, begin=self.synchronized, end=self.synchronized)
        for at, value in ((FDO + 8, DRIVER), (REQUEST + 0xfc, WORK), (CONTROLLER + 0x78, CARD_WORK), (EVENT_CONTEXT, PORT_SLOT), (EVENT_CONTEXT + 0x14, 0x80f3)):
            h.put(at, value)
        check(self.call(0x4810, EVENT_CONTEXT, irql=3) == 1, 'all events on, card insertion and removal included')

    def kernel(self, uc, address, size, name):
        h = self.h
        a, b, c, d = (uc.reg_read(r) for r in ARG_REGS)
        if name in ('IoTryQueueWorkItem', 'IoQueueWorkItemEx'):
            self.work.append((b - self.base - 1, d, a))
            uc.reg_write(R0, 1)
        elif name == 'IoGetDriverObjectExtension':
            uc.reg_write(R0, EXTENSION)
        elif name == 'KeSynchronizeExecution' and b != self.base + 0x4255:
            check(b in (self.base + 0x4811, self.base + 0x4849) and h.irql == 0 and self.back is None, 'only the recovery switches events here')
            self.back, h.irql = uc.reg_read(LR), 3
            uc.reg_write(R0, c), uc.reg_write(LR, self.synchronized | 1), uc.reg_write(PC, b)
        elif name == 'IofCompleteRequest':
            check(a == IRP, 'another IRP')
            self.times += 1
            self.by.append(hex(uc.reg_read(LR) - 1 - self.base))
            self.finished.append((h.get(a + 0x18), h.get(a + 0x1c)))
            uc.reg_write(R0, 0)
            if self.times > self.most:
                uc.emu_stop()
        elif name == 'KeInsertQueueDpc':
            super().kernel(uc, address, size, name)
            if h.irql < 2:
                self.due = True
                uc.emu_stop()
        elif name in ('KeSetTimer', 'KeCancelTimer'):
            check(a == REQUEST + 0xa8, 'not the request\'s timer')
            self.timer_pending = name == 'KeSetTimer'
            uc.reg_write(R0, 0)
        elif name in ('KeSetEvent', 'KeClearEvent', 'KeWaitForSingleObject'):       # both events stay set until somebody clears them
            check(a in (REQUEST + 0x98, PORT_SLOT + 0xb48), 'another event')
            if name == 'KeSetEvent':
                self.set.add(a)
                self.ended += a == REQUEST + 0x98
            elif name == 'KeClearEvent':
                self.set.discard(a)
            elif a not in self.set:
                check(h.irql == 0 and self.waiting is None, 'only one thread can wait here')
                self.waiting = a, uc.context_save()
                uc.emu_stop()
            uc.reg_write(R0, 0)
        elif name == 'KeAcquireInStackQueuedSpinLockAtDpcLevel' and a == LIST_HEAD + 0xf8:
            self.locks[b] = a, h.irql                           # the lock of a request that is none
            uc.reg_write(R0, 0)
        else:
            super().kernel(uc, address, size, name)
            if self.meanwhile and name == 'KeReleaseInStackQueuedSpinLock' and uc.reg_read(LR) - 1 - self.base == 0x2c9c:
                self.due = True                                 # the driver has started a request; what comes now is faster than the thread
                uc.emu_stop()

    def callback(self, uc, address, size, name):
        if name == 'MochaRequestDpc' and uc.reg_read(R1) == LIST_HEAD:
            raise Astray
        super().callback(uc, address, size, name)

    def leave_synchronized(self, uc, address, size, _):
        self.h.irql = 0
        uc.reg_write(LR, self.back)
        self.back = None

    def call(self, rva, *args, irql=0):
        h, uc = self.h, self.h.uc
        level, h.irql = h.irql, irql
        self.depth += 1
        self.enter(rva, args, STACK + 0xe000 - 0x3000 * self.depth)
        self.go(self.base + rva | 1)
        check(uc.reg_read(PC) == STOP and h.irql == irql and not self.locks and h.lock is None, f'{rva:x} did not return in good order')
        h.irql = level
        self.depth -= 1
        return uc.reg_read(R0)

    def enter(self, rva, args, stack):
        for reg, value in ((SP, stack), (LR, STOP | 1), *zip(ARG_REGS, args)):
            self.h.uc.reg_write(reg, value)

    def go(self, at):
        uc = self.h.uc
        while True:
            uc.emu_start(at, STOP, count=1000000)
            if self.times > self.most:
                raise Twice
            if not self.due:
                break
            self.due = False
            saved, at = uc.context_save(), uc.reg_read(LR) | 1
            step, self.meanwhile = self.meanwhile, None
            if step:
                step(self)
            self.dpcs()
            self.wake()
            uc.context_restore(saved)

    def thread(self, *calls):
        """A thread of the port makes these calls (address, arguments), on a stack of its own; self.answers is what they came back with."""
        self.calls = list(calls)
        self.next_call()

    def next_call(self):
        while self.calls and not self.waiting:
            rva, *args = self.calls.pop(0)
            self.enter(rva, args, STACK + 0x2000)
            self.go_on(self.base + rva | 1)

    def go_on(self, at):
        self.go(at)
        if not self.waiting:
            check(self.h.uc.reg_read(PC) == STOP and self.h.irql == 0 and not self.locks, 'the thread did not come back in good order')
            self.answers.append(self.h.uc.reg_read(R0))

    def wake(self):
        """The waiting thread goes on, if its event has been set."""
        if self.waiting and self.waiting[0] in self.set:
            (_, saved), self.waiting, uc = self.waiting, None, self.h.uc
            uc.context_restore(saved)
            uc.reg_write(R0, 0)
            self.go_on(uc.reg_read(LR) | 1)
            self.next_call()

    def dpcs(self):
        while self.queue:
            dpc = self.queue.popleft()
            if dpc == IRQ_DPC:
                self.call(0x42a4, dpc, FDO, 0, 0, irql=2)
            else:
                self.call(0x2a78, dpc, PORT_SLOT, REQUEST, 0, irql=2)

    def interrupt(self, events):
        h = self.h
        shown = events & h.reg(0x34, 4) & h.reg(0x38, 4)
        h.reg(0x30, 4, h.reg(0x30, 4) | events)
        if shown and self.call(0x4060, INTERRUPT, CONTROLLER, irql=3) == 1:
            self.dpcs()

    def timer(self):
        check(self.timer_pending, 'no timer is running')
        self.timer_pending = False
        self.call(0x3134, REQUEST + 0xd8, REQUEST, 0, 0, irql=2)

    def recovery(self):
        """What is in the queue of work items. Whether the card is still there is not asked: no other request waits here."""
        while self.work:
            rva, context, item = self.work.popleft()
            if rva == RECOVERY:
                self.call(rva, FDO, context, item)

    def pull(self):
        self.h.aml['MCDS'] = 0
        self.interrupt(0x80)

    def full_reset(self):
        """As the port does when a card has come: the whole host, then the events on again."""
        self.h.put(SCRATCH, 2)
        self.h.put(SCRATCH + 4, 1)
        self.call(self.h.base + self.h.manifest['symbols']['MochaBusOperation'] - self.base, SLOT, SCRATCH)
        self.call(0x4810, EVENT_CONTEXT, irql=3)

    def start(self, reading, done):
        """Three blocks on their way through SDSTOR and SDPORT, 'done' of them moved; -1: the command is not answered either."""
        self.storage.submit(self.h, reading, 8, 3 * SECTOR, READ_BUFFER if reading else WRITE_BUFFER)
        check(self.call(0x1a10, PDO, IRP) == PENDING, 'submission')
        ready = 0x20 if reading else 0x10
        if done >= 0:
            self.interrupt(1 | ready)
        for _ in range(done):
            self.interrupt(ready)
        check(not self.times, 'finished early')

    def works_again(self):
        h, head, entry, get = self.h, PORT_SLOT + 0xb58, REQUEST + 0x58, self.h.get
        check([get(head), get(head + 4), get(entry), get(entry + 4)] == [entry, entry, head, head] and get(PORT_SLOT + 0xb60) == PORT_SLOT + 0xb60 and
              not (self.timer_pending or self.queue or self.work), 'the request is not back on the list, or something is still pending')
        h.aml['MCDS'], h.self_clear_reset, self.card.pos, self.card.end = 1, True, 0, 0           # the card was taken out and put in again
        h.fifo_in.clear()
        check(h.call('MochaGetCardDetectState', SLOT) == 1, 'card present')
        if not h.reg(0x34, 4):
            self.times = 0
            self.start(True, -1)
            self.timer()
            self.recovery()
            check(self.times == 1 and h.reg(0x34, 4) == h.reg(0x38, 4) != 0, 'the next recovery must switch the interrupts on')
            self.card.pos = self.card.end = 0
            h.fifo_in.clear()
        for reading in (True, False):
            self.times = 0
            self.transfer(reading, 40, 3)
        return True


def register(self, uc, address, size, reading, data_only=pio.RamCard.register):
    """The card also takes commands without data, and CMD6 with its 64 bytes."""
    offset, value = (uc.reg_read(r) for r in ARG_REGS[1:3])
    if offset == 0x0c and not reading and (not value & 0x20ffff or value == 0x063a0010):
        self.commands.append((value >> 24, self.h.reg(8, 4), 0))
        if value & 0x200000:
            self.reading, self.pos, self.end = True, 0, 64
            self.h.fifo_in.extend(word for word, in struct.iter_unpack('<I', self.data[:64]))
    else:
        data_only(self, uc, address, size, reading)


pio.RamCard.register = register


class Twice(Exception):
    pass


class Astray(Exception):
    pass


PE = pefile.PE(data=(ORIGINALS / 'sdport.sys').read_bytes())
told, commands = {}, {}


def case(name, *steps, reading=True, done=1, reset_works=True):
    port = Port(PE)
    port.start(reading, done)
    port.h.self_clear_reset = reset_works
    try:
        for step in steps:
            step(port)
        port.dpcs()
        port.recovery()
    except Twice:
        pass
    told[name] = [port.times, hex(port.finished[-1][0]) if port.finished else None, port.times == 1]
    if port.times == 1:
        port.works_again()


timer, recovery, pull, full_reset = Port.timer, Port.recovery, Port.pull, Port.full_reset
for works in (True, False):
    for reading in (True, False):
        for done in (-1, 0, 1, 2):
            case(f"timeout: {'read' if reading else 'write'}, {'command not answered' if done < 0 else f'{done} of 3 blocks moved'}{'' if works else ', and the line reset fails as well'}",
                 timer, recovery, reading=reading, done=done, reset_works=works)
case('the host reports a data timeout itself', lambda p: p.interrupt(0x108000), recovery)
case('the host reports a command timeout itself', lambda p: p.interrupt(0x18000), recovery, done=-1)
case('card pulled while blocks move', pull)
case('card pulled while blocks move, then the recovery', pull, recovery)
case('full reset while blocks move', full_reset)
case('timeout and recovery, then the card is pulled', timer, recovery, pull)
case('timeout and recovery, then a full reset', timer, recovery, full_reset)
case('between timeout and recovery: the card is pulled', timer, pull, recovery)
case('between timeout and recovery: a late interrupt', timer, lambda p: p.interrupt(0x20), recovery)
case('between timeout and recovery: a late error', timer, lambda p: p.interrupt(0x108000), recovery)
case('between timeout and recovery: a full reset', timer, full_reset, recovery)


def after_removal(reading):
    """A new request after 0xa7c8 has set the mark "taken out" (bit 0 at +4) in the disk's own extension of the port."""
    port, asked = Port(PE), []
    h, port.most = port.h, 9
    issue, disk = h.base + h.manifest['symbols']['MochaIssueRequest'], h.get(PDO + 0x28)
    h.uc.hook_add(UC_HOOK_CODE, lambda *_: asked.append(1), begin=issue, end=issue)
    h.put(disk + 4, h.get(disk + 4) | 1)
    port.storage.submit(h, reading, 8, 3 * SECTOR, READ_BUFFER if reading else WRITE_BUFFER)
    port.call(0x1a10, PDO, IRP)
    return dict(sdport_returns_to=port.by, driver_asked=len(asked))


ANSWER, TAKE, SELECT = 3, (0x30c4, PORT_SLOT), (0x7c58, PORT_SLOT, REQUEST)      # command and transfer complete: the answer to CMD7 ends with a busy signal


def command(name, *steps, reset_works=True):
    port = Port(PE)
    port.thread(TAKE, SELECT, SELECT)
    check(port.answers == [REQUEST] and port.waiting, 'the port takes its request structure, sends a command and waits')
    port.h.self_clear_reset = reset_works
    for step in (*steps, recovery):
        step(port)
        port.wake()
    own = port.ended == 1 and len(port.answers) == 2 and bool(port.waiting)
    commands[name] = [port.ended, hex(port.answers[1]), own]
    if own:                                                     # nobody has answered the next command yet
        port.h.aml['MCDS'], port.h.self_clear_reset = 1, True
        check(port.h.call('MochaGetCardDetectState', SLOT) == 1, 'card present')
        if port.h.reg(0x34, 4) and not port.work:
            port.interrupt(ANSWER)
        elif not port.work:
            port.timer()                                        # the interrupts are off
        port.recovery()                                         # without a card the driver has refused the command already
        port.wake()
        check(port.ended == 2 and not port.waiting, 'the next command does not end')
        port.call(0x30f4, REQUEST)                              # the port is done with the card
        port.works_again()


command('answered', lambda p: p.interrupt(ANSWER))
command('timeout', timer)
command('timeout, and the line reset fails as well', timer, reset_works=False)
command('the host reports a command timeout itself', lambda p: p.interrupt(0x18000))
command('card pulled', pull)
command('between timeout and recovery: the card is pulled', timer, pull)
command('between timeout and recovery: a late answer', timer, lambda p: p.interrupt(ANSWER))
command('between timeout and recovery: a late error', timer, lambda p: p.interrupt(0x18000))
command('between timeout and recovery: a full reset', timer, full_reset)


def too_fast(fast):
    """CMD6, then CMD7, then the port is done with its request. The card answers CMD6 before the thread is back, or after it."""
    port, answered = Port(PE), lambda p: p.interrupt(0x21)
    h, mdl = port.h, READ_BUFFER + 0x100
    for at, value in ((mdl + 4, 5 << 16), (mdl + 12, READ_BUFFER), (mdl + 16, READ_BUFFER & ~0xfff), (mdl + 20, 64), (mdl + 24, READ_BUFFER & 0xfff),
                      (PORT_SLOT + 0xaa0, mdl), (PORT_SLOT + 0xaa4, READ_BUFFER)):
        h.put(at, value)
    port.meanwhile = answered if fast else None
    port.thread(TAKE, (0x7f88, PORT_SLOT, REQUEST))
    waited = [bool(port.waiting)]
    if not fast:
        answered(port)
    check(h.get(REQUEST) == 3 and bool(port.waiting) != fast, 'CMD6 is in its second stage')
    port.interrupt(2)
    port.wake()
    port.thread(SELECT)
    waited.append(bool(port.waiting))
    if port.waiting:
        port.interrupt(ANSWER)
        port.wake()
    port.call(0x30f4, REQUEST)
    both = h.get(PORT_SLOT + 0xb58) == h.get(PORT_SLOT + 0xb60) == REQUEST + 0x58
    try:
        port.interrupt(ANSWER)
        head = False
    except Astray:
        head = True
    if not fast:
        port.works_again()
    return dict(waits_for_the_end_of_the_data_command=waited[0], waits_for_the_answer_to_the_next_one=waited[1], request_is_free_and_active_at_once=both,
                driver_gets_the_head_of_the_free_list_as_a_request=head)


print(json.dumps(dict(result=told, commands=commands, port_alone=dict(read=after_removal(True), write=after_removal(False)), too_fast={name: too_fast(name == 'answer first') for name in ('thread first', 'answer first')}), indent=1))

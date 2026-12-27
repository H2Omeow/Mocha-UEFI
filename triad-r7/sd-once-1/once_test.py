"""once_test.py TESTS BUILD BEFORE [GROUP ...]: does every request come back exactly once, whenever the port's timer runs out? Prints JSON.

All situations of ../sd-speed-1/speed_test.py again, but here the driver finds the port's timer in the request, as on the tablet,
and Windows' KeCancelTimer works. (In speed_test.py itself the request carries no timer that the driver knows; there it must do the
same as before.) And one more kind of situation, for which that model with its single processor had no room: the timer runs out just
before a part of the port runs, or while it runs, so that the timer's own DPC comes right after it. A part is an interrupt (0x4060),
its DPC (0x42a4), the DPC for the end of a phase (0x2a78), the recovery in a worker thread (0x9e10), or the driver's start of a phase.
Every part of a request gets its turn, for reading and writing, with a card that works and with one that reports an error first.
"""
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'sd-speed-1'))
import speed_test as t                                          # noqa: E402
from sd_machine import PORT_SLOT, R0, REQUEST, UC_HOOK_CODE, check       # noqa: E402

PARTS, MOST = {0x4060: 'interrupt', 0x42a4: 'DPC of the interrupt', 0x2a78: 'end of a phase', 0x9e10: 'recovery', 0: 'start of a phase'}, 14


class Host(t.Host):
    def external(self, uc, address, size, _):
        if self.stubs[address] != 'KeCancelTimer':
            return super().external(uc, address, size, _)
        check(uc.reg_read(R0) == REQUEST + 0xa8 and self.irql <= 2, 'the driver stops another timer')
        self.registers.answer(int(self.sim.timer is not None))
        self.sim.timer = None
        self.sim.preempt()


class Machine(t.Machine):
    aim, count, hit = None, 0, None

    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        h = self.h
        for at, value, width in ((0xa8, 8, 1), (0xd8, 0x13, 1), (0xe8, REQUEST, 4)):       # KeInitializeTimer and KeInitializeDpc at 0xfc0a
            h.put(REQUEST + at, value, width)
        entry = h.base + h.manifest['symbols']['MochaIssueRequest']
        h.uc.hook_add(UC_HOOK_CODE, self.phase, begin=entry, end=entry)

    def now_(self, part):
        """Is this the part at which the timer runs out?"""
        if not self.aim or self.hit is not None:
            return False
        self.count += 1
        if self.count != self.aim[0]:
            return False
        self.hit = PARTS[part] if self.timer is not None else ''
        self.timer = None
        return bool(self.hit)

    def phase(self, uc, address, size, _):
        if self.now_(0):
            self.expired = True                                 # its DPC has to wait, the port holds this processor

    def time_is_up(self):
        quiet, self.quiet = self.quiet, True                    # on another processor: an interrupt that is waiting stays with this one
        super().call(0x3134, REQUEST + 0xd8, REQUEST, 0, 0, irql=2)
        self.quiet = quiet

    def call(self, rva, *args, irql=0):
        if rva not in PARTS or not self.now_(rva):
            return super().call(rva, *args, irql=irql)
        if self.aim[1] == 'before':
            self.time_is_up()
        result = super().call(rva, *args, irql=irql)
        if self.aim[1] == 'during':
            self.time_is_up()
        return result


t.replay.ArmHost, t.Machine = Host, Machine


def runs_out(p, speed, reading, number, when, broken):
    """Without the value "Speed", nobody sends the card a stop command after an error in the middle of a transfer (../sd-speed-1/README.md).
    The model's card then refuses every repetition. Each of these requests must still come back once; wait() looks after that."""
    if broken:
        t.fault(p, 'crc')
    p.aim, p.count, p.hit = (number, when), 0, None
    tries = p.disk(reading, 900, 8, t.content('once', 8), tries=3 if speed else 2)
    p.aim = None
    check(tries in (1, 2, 3) or not speed and tries is None and (p.hit or broken), f'{tries} tries')
    uses = t.level(p) if tries else None
    return dict(at=p.hit or ('no timer runs then' if p.hit == '' else 'already finished'), tries=tries, then_uses=uses)


for speed in (None, 1, 2, 3):
    add = t.group(f'the timer runs out, value {speed}', lambda speed=speed: t.started(speed))
    for reading in (True, False):
        for broken in (False, True):
            for number in range(1, MOST + 1):
                for when in ('before', 'during'):
                    add(f"{'read' if reading else 'write'}{', first an error' if broken else ''}: {when} part {number}")(
                        lambda p, a=(speed, reading, number, when, broken): runs_out(p, *a))


def polling(p):
    """The port has a mode without timers (the byte 0xae0 of its slot, read at 0x315a). Nobody but the driver can finish a phase then."""
    p.timer = None
    p.h.put(REQUEST + 0x54, 0x103)
    p.h.put(REQUEST + 0x94, PORT_SLOT)
    p.h.put(PORT_SLOT + 0xae0, 1, 1)
    without = p.h.call('MochaClaim', REQUEST) & 255
    p.h.put(PORT_SLOT + 0xae0, 0, 1)
    out = p.h.call('MochaClaim', REQUEST) & 255
    check((without, out) == (1, 0), f'{without} {out}')
    return dict(a_port_without_timers='the driver finishes the phase', the_timer_is_already_out='the port does')


t.group('who finishes a phase', lambda: t.started(None))('a port without timers')(polling)

if __name__ == '__main__':
    t.main()

"""What can happen to the driver on a tablet, played through on the computer: the compiled SdhciEmmc.sys under the genuine sdport.sys and sdstor.sys of 15035
(machine.py), on a model of the controller and of the chip (hardware.py) that stops the test at everything the standards do not allow.

Every scenario gets make(content, ...), which gives a tablet that has not been switched on yet. CASES at the end has them all."""
import hashlib
import importlib.util
from pathlib import Path
import random
import struct
import types
import uuid

import machine
import test_core
from machine import TABLET, Disk
from small_windows import CANCEL_REMOVE, CANCEL_STOP, NO_MEMORY, NOT_FOUND, PNP, QUERY_REMOVE, QUERY_STOP, REMOVE, START, STOP, SURPRISE, need

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('mocha_emmc_1_notes', HERE.parent / 'notes.py'); notes = importlib.util.module_from_spec(spec); spec.loader.exec_module(notes)
SECTORS = 122142720
EMMC = {'\\_SB.SDC4.EMMC._ADR': 8, '\\_SB.SDC4.EMMC._RMV': 0}
FINE, READY = 1, notes.STEP_READY           # SRB_STATUS_SUCCESS


class Content:
    """The sectors of the chip: what was put there, and something different in every other one."""
    def __init__(self, seed=1, sectors=SECTORS): self.seed, self.sectors, self.there, self.random = seed, sectors, {}, random.Random(seed)
    def __call__(self, n): return self.there.get(n) or hashlib.shake_128(struct.pack('<II', self.seed, n)).digest(512)
    def put(self, at, data): self.there.update({at + i // 512: data[i:i + 512] for i in range(0, len(data), 512)})
    def uuid(self): return self.random.randbytes(16)

    def partitions(self, first, kind=None):
        """As many and as large as on the tablet, one behind the other."""
        at, parts, raw = first, [], b''
        for name, n in test_core.of_tablet(): parts.append((kind or self.uuid(), self.uuid(), at, at + n - 1)); raw += test_core.entry(*parts[-1], 0, name); at += n
        return parts, raw.ljust(16384, b'\0')

    def android(self, first=4096, entries_at=4063):
        """The table where the Tegra of the tablet has it."""
        parts, raw = self.partitions(first); self.put(entries_at, raw); self.put(4095, test_core.head(4095, self.sectors - 1, 34, self.sectors - 34, self.uuid(), entries_at, raw)); return parts

    def field(self, first=4096, kind=None):
        """The partitions of the tablet with a table as every PC has it. That is how the tablet was on 2026-12-27."""
        parts, raw = self.partitions(first, kind); self.whole(raw); return parts

    def usual(self):
        """A table as every PC has it."""
        parts = [(self.uuid(), self.uuid(), 2048, 2048 + 99999), (self.uuid(), self.uuid(), 204800, 9999999)]; self.whole(b''.join(test_core.entry(*p, 0, 'usual') for p in parts).ljust(16384, b'\0'))

    def whole(self, raw):
        disk = self.uuid()
        self.put(0, bytes(446) + struct.pack('<4B4BII', 0, 0, 2, 0, 0xee, 255, 255, 255, 1, self.sectors - 1) + bytes(48) + b'\x55\xaa')
        for here, other, at in ((1, self.sectors - 1, 2), (self.sectors - 1, 1, self.sectors - 33)): self.put(at, raw); self.put(here, test_core.head(here, other, 34, self.sectors - 34, disk, at, raw))


def begin(m):
    """Switches everything on, as Windows does. Gives the disk."""
    m.add(); need(m.start() == 0, 'START_DEVICE'); child, = m.children(m.fdo)
    need(m.ids(child, 2) == ['SD\\CLASS_MMC'] and m.abilities(child) == (0x80, 8), f'the device on the bus: {m.ids(child, 2)}, {m.abilities(child)}')
    need(m.storage(child) == 0, 'START_DEVICE of sdstor.sys'); m.child = child; disk, = m.children(child); need('GenDisk' in m.ids(disk, 2), 'not a disk'); return Disk(m.w, disk)


def absent(m, touched=None):
    """Windows goes on without the storage, and nothing hangs."""
    m.add(); need(m.start() == 0, 'START_DEVICE'); need(m.children(m.fdo) == [], 'there is a device on the bus')
    if touched is not None: need(m.host.touched == touched, f'{m.host.touched} registers used')
    return end(m)


def end(m, seconds=5):
    """After a while: nothing lost, nothing broken. Gives the record of the driver."""
    w = m.w; w.run(1000 * seconds); w.run(100, lambda: all(t.wait for t in w.threads))
    for p in w.pool: w.check(p)
    need(not w.locks, f'still locked: {w.locks}'); need(all(t.wait for t in w.threads), 'something still runs')
    need(m.chip.stops_for_nothing == 0, 'CMD12 although nothing was to stop')
    blob = m.record(); need(blob, 'no record'); n = notes.parse(blob); text = [*notes.tell(n), *notes.details(n)]; need(all(text) and not any('原因不明' in t or '编号' in t for t in text), text)
    return n


def good(m, r, sector, count):
    """A read that Windows can use: with the right content."""
    status, srb, n, sense, data = r; need(status == 0 and srb == FINE and n == 512 * count, f'read of {count} at {sector}: {status:#x} {srb:#x} {n} {sense.hex()}')
    for i in range(count): need(data[512 * i:512 * i + 512] == m.chip.content(sector + i), f'wrong content in sector {sector + i} (read of {count} at {sector})')


def stubborn(m, d, sector, count, tries=8):
    """As classpnp.sys: once more after an error. Gives how often."""
    for i in range(tries):
        r = d.read(sector, count)
        if r[1] == FINE: good(m, r, sector, count); return i
        need(r[4] == b'\xee' * len(r[4]) or r[1] != FINE, 'success without content')
        m.w.run(100)
    raise AssertionError(f'cannot be read after {tries} tries: {r[0]:#x} {r[1]:#x} {r[3].hex()}')


# ---- the usual way ----

def tablet(make, seed, first, more=0, at=4095):
    """From nothing to a disk with the partitions of the tablet. Where they start is not known, so: at the first sector, behind the table, or later."""
    c = Content(seed or 1, SECTORS + more); place = at; parts = c.field(first) if at == 1 else c.android(first); m = make(c, seed=seed, sectors=c.sectors); d = begin(m)
    need(d.scsi([0x25] + [0] * 9, into=8)[4] == struct.pack('>II', c.sectors - 1, 512), 'capacity')
    mode = d.scsi([0x1a, 0, 0x3f, 0, 192, 0], into=192); need(mode[1] == FINE and mode[4][2] & 0x80, 'Windows does not know that it cannot write')
    status, about = d.ask(0x2d1400, struct.pack('<III', 1, 0, 0), 64); need(status == 0 and struct.unpack_from('<I', about, 8)[0] >= 65536, 'about the controller')
    blocks = {}
    for at, count in ((0, 34), (c.sectors - 33, 33)):            # in one go, as partmgr.sys does, and across the border
        r = d.read(at, count); need(r[1] == FINE, 'the table'); blocks.update({at + i: r[4][512 * i:512 * i + 512] for i in range(count)})
    good(m, d.read(34, 1), 34, 1); r = d.read(30, 10); need(r[4] == b''.join(blocks.get(30 + i) or c(30 + i) for i in range(10)), 'across the border')
    r = d.read(c.sectors - 40, 40); need(r[4] == b''.join(blocks.get(c.sectors - 40 + i) or c(c.sectors - 40 + i) for i in range(40)), 'across the border at the end')
    n = end(m); need(n['look'] == 2 and n['found'] == place and n['step'] == READY and not n['status'], notes.LOOKS[n['look']])
    def sector(i):
        if i in blocks: return blocks[i]
        got = d.read(i, 1)[4] if i < c.sectors else c(i); return None if got == c(i) else got
    seen, out, shorter = test_core.expected(parts, c.sectors)
    test_core.check_view(types.SimpleNamespace(view=types.SimpleNamespace(**{k: n[k] for k in ('sectors', 'shown', 'left_out', 'shortened')}), sector=sector), c.sectors, seen, out, shorter)
    for name, _, a, b in random.Random(seed).sample([(0, *p[1:]) for p in parts if (p[2], p[3]) in seen], 6): good(m, d.read(a, 3), a, 3); good(m, d.read(b, 1), b, 1)
    need(n['chip_width'] == 8 and m.host.khz() == 48000 and m.chip.fast, f'slow: {n["chip_width"]} lines, {m.host.khz()} kHz'); need(not n['writes_refused'] and not n['crc_errors'] and not n['line_resets'] - 4, 'errors')


def usual(make, seed, how):
    """A table where Windows looks for it: everything as it is on the chip. PC: nothing in the hardware description says that this is Android's storage.
    old: it does, but the table is of the old kind, which Android never has."""
    c = Content(seed or 1); c.android(); more = {}
    if how == 'PC': c.usual(); rows = [r for r in TABLET['_DSD'][1] if r[0] != 'gpt-sector']; more['methods'] = dict(EMMC, SDCK=machine.switch_on, _DSD=[TABLET['_DSD'][0], rows])
    else: c.put(0, bytes(446) + struct.pack('<4B4BII', 0, 0, 2, 0, 7, 255, 255, 255, 2048, 99999) + bytes(48) + b'\x55\xaa')
    m = make(c, seed=seed, **more); d = begin(m)
    for at, count in ((0, 34), (SECTORS - 33, 33), (4063, 33)): good(m, d.read(at, count), at, count)
    n = end(m); need(n['look'] == 1 and not n['replaced'] and not n['found'], 'the table')


def nothing(make, seed):
    """No table at all: everything as it is on the chip, and nothing is offered."""
    m = make(Content(seed or 1), seed=seed); d = begin(m)
    for at, count in ((0, 34), (SECTORS - 33, 33)): good(m, d.read(at, count), at, count)
    n = end(m); need(n['look'] == 3 and not n['replaced'], 'the table')


def reads(make, seed):
    """Short and long ones, anywhere, into buffers that begin anywhere."""
    c = Content(seed or 1); m = make(c, seed=seed); d = begin(m); r = random.Random(seed)
    for count in (1, 2, 3, 7, 8, 9, 16, 17, 64, 127, 128, 129, 255, 256, 300, 1024, 2048):
        at = r.randrange(40, SECTORS - 4096); good(m, d.read(at, count, r.choice((0, 0, 2, 6, 510, 512, 4094))), at, count)
    good(m, d.read(SECTORS - 34, 1), SECTORS - 34, 1); good(m, d.read(SECTORS - 1, 1), SECTORS - 1, 1); n = end(m); need(not n['errors'] - n['refused'] - n['silent'], 'errors'); heard = len(m.chip.heard)
    for at, count in ((SECTORS, 1), (SECTORS - 1, 2), (0xffffffff, 1)): need(d.read(at, count)[1] != FINE, 'read past the end'); w = m.w.run(100)
    need(all(i in (8, 13) for i, _ in m.chip.heard[heard:]), f'the chip was asked for sectors that it does not have: {m.chip.heard[heard:]}'); good(m, d.read(5000, 9), 5000, 9); end(m)


def queue(make, seed):
    """Many requests at once, as Windows sends them."""
    c = Content(seed or 1); m = make(c, seed=seed); d = begin(m); r = random.Random(seed); asked = []
    for _ in range(12): at, count = r.randrange(40, SECTORS - 4096), r.choice((1, 8, 16, 128, 200)); asked.append((d.begin(struct.pack('>BBIBHB', 0x28, 0, at, 0, count, 0), into=512 * count), at, count))
    for one, at, count in asked: good(m, d.finish(one), at, count)
    end(m)


def rest(make, seed):
    """Windows sends the chip to sleep when nobody reads. Waking it up is a second identification, now at the full clock."""
    c = Content(seed or 1); c.android(); m = make(c, seed=seed); d = begin(m); w = m.w; r = random.Random(seed)
    for i, ms in enumerate((60000, 11000, None, 200, 45000, None, None)):           # None: the read comes while it is falling asleep, after 30 s
        before = len(w.powers)
        if ms: w.run(ms); need((len(w.powers) > before) == (ms > 31000), f'after {ms} ms: {w.powers[before:]}'); need(ms < 31000 or not m.host.power, 'has power while it rests')
        else: need(w.run(60000, lambda: len(w.powers) > before), 'does not rest'); w.run(r.choice((0, .01, .1, 1, 5, 9.9, 10.1, 12)) if seed else 0)
        at = 5000 + 1000 * i; need(stubborn(m, d, at, 9) == 0, 'the first read after a rest failed'); need(m.host.khz() == 48000 and m.chip.width == 8, 'slower after a rest')
    need(m.chip.reads.count(4095) == 1, 'looked for the table again'); r = d.read(0, 2); need(r[4][510:520] == b'\x55\xaaEFI PART', 'the table has gone'); n = end(m); need(n['resets'] >= 4, 'resets')


# ---- when something goes wrong ----

ERRORS = {'bad answer': 0xc000003f, 'data crc': 0xc000003f, 'bad block': 0xc000003f, 'data end': 0xc000009c, 'error bit': 0xc0000185}          # the others: nothing came in time
def fault(make, seed, kind, block=0, count=16, times=1):
    """An error in a read. Windows gets the content all the same, at the latest when it asks again, and afterwards everything is as before."""
    c = Content(seed or 1); m = make(c, seed=seed); d = begin(m); index = 18
    m.host.faults.append(dict(kind=kind, index=[17, 18], block=block, times=times, bit=19)); again = stubborn(m, d, 777, count); need(kind in m.host.used and not m.host.faults, f'there was no {kind}')
    for at, n in ((9000, 1), (9001, 40), (777, count)): need(stubborn(m, d, at, n) == 0, 'errors go on')
    n = end(m); need(n['errors'] > n['refused'] + n['silent'], 'the error is not in the record'); need(not n['slower'] and m.host.khz() == 48000, 'slower after one error')
    need(n['last_error'] == ERRORS.get(kind, 0xc00000b5), f'{kind}: the driver says {notes.status(n["last_error"])}'); return again


def late(make, seed, what, strange=False):
    """The port gives up after 10 seconds, and just then the event comes after all. Two sides want to give the request back, and only one may do it.
    strange: a Windows whose port keeps its timers in another way."""
    c = Content(seed); m = make(c, seed=seed); m.w.strange = strange; d = begin(m); r = random.Random(seed); m.host.faults.append(dict(kind='lost ' + what, index=[18])); stubborn(m, d, 777, 16); need(m.host.patience, 'nobody gave up')
    for i in range(12):
        m.host.faults.append(dict(kind='late ' + what, index=[18], delay=m.host.patience + r.randrange(-8000, 4000))); at = 5000 + 1000 * i; stubborn(m, d, at, r.choice((2, 16, 40)))
        need(not m.host.faults, 'it was not late'); m.host.missed = None; need(stubborn(m, d, at + 100, 9) == 0, 'errors go on')
    end(m)


def crowded(make, seed, kind, ms, index=18):
    """The recovery after an error waits for a thread of Windows, and the timer of the port is not stopped by an error. If the thread comes after the timer,
    both finish the request (0x2d0c in sdport.sys). It is 1 s for a command and 10 s for data. index 16: a command without data, while the chip wakes up."""
    c = Content(seed or 1); c.android(); m = make(c, seed=seed); d = begin(m); r = random.Random(seed); good(m, d.read(5000, 9), 5000, 9)
    for i in range(3):
        if index == 16: m.w.run(60000); need(not m.host.power, 'does not rest')
        m.w.crowded = ms + (r.randrange(-300, 300) if seed else 0); m.host.faults.append(dict(kind=kind, index=[17, 18] if index == 18 else [index], block=0, bit=19)); stubborn(m, d, 6000 + 100 * i, 16, 20)
        need(kind in m.host.used and not m.host.faults, f'there was no {kind}'); m.w.crowded = 0; m.w.run(15000);          # whatever still waits comes now, and the chip does not go to sleep yet
        need(stubborn(m, d, 7000 + i, 9) == 0, 'errors go on')
    end(m)


def untimed(make, seed):
    """The port has a flag in its slot (0xae0) for a time without threads and timers, as after a crash: it starts no timer then (0x315a), and polls. Nobody but
    the driver ends a phase. Seen here is only that the driver does so for the three of the first command; who asked for the read would have to poll for the rest."""
    c = Content(seed or 1); c.android(); m = make(c, seed=seed); d = begin(m); w = m.w; port = w.images['sdport.sys']; slots, ends = set(), []; set_timer, queue_dpc = w.set_timer, w.queue_dpc
    def seen(timer, due, dpc, period=0):
        if w.back & ~1 in port and w.get(timer + 0x40) == timer - 0xa8: slots.add(w.get(timer - 0x14))
        return set_timer(timer, due, dpc, period)
    def queued(dpc, *more):
        if w.get(dpc + 0xc) & ~1 == port.base + 0x2a78: ends.append(dpc)
        return queue_dpc(dpc, *more)
    w.set_timer, w.queue_dpc = seen, queued; good(m, d.read(5000, 9), 5000, 9); need(len(slots) == 1 and len(ends) >= 3, f'{len(slots)} slots, {len(ends)} phases'); slot, = slots
    need(w.get(slot + 0xae0, 1) == 0, 'the flag is set already'); w.put(slot + 0xae0, 1, 1); slots.clear(); ends.clear()
    d.begin([0x28, 0, 0, 0, 0x17, 0x70, 0, 0, 9, 0], into=9 * 512); w.run(500); need(not slots, 'there was a timer'); need(len(ends) == 3, f'the driver has ended {len(ends)} of 3 phases')


def wakes(make, seed, kind, index, after=0, times=1):
    """An error while the chip wakes up after a rest. Windows has to get its disk back. (If nothing at all comes for CMD16, sdstor.sys keeps the read for good.
    But a controller always says that no answer came.)"""
    c = Content(seed or 1); c.android(); m = make(c, seed=seed); d = begin(m); good(m, d.read(5000, 9), 5000, 9); m.w.run(60000); need(not m.host.power, 'does not rest')
    m.host.faults.append(dict(kind=kind, index=[index], after=after, times=times)); again = stubborn(m, d, 6000, 9); need(kind in m.host.used and not m.host.faults, f'there was no {kind}')
    for i in range(2): m.w.run(60000); need(stubborn(m, d, 7000 + i, 9) == 0, 'errors go on')
    r = d.read(0, 2); need(r[4][510:520] == b'\x55\xaaEFI PART', 'the table has gone'); end(m); return again


def crc_storm(make, seed):
    """Too fast for this board: after three errors on the way the clock goes down, and stays there."""
    c = Content(seed or 1); m = make(c, seed=seed); d = begin(m); m.host.faults.append(dict(kind='data crc', index=[17, 18], block=1, times=4))
    stubborn(m, d, 100, 8, 12); need(m.host.khz() == 24000, f'{m.host.khz()} kHz'); m.w.run(60000); need(stubborn(m, d, 5000, 300) == 0 and m.host.khz() == 24000, 'fast again after a rest'); n = end(m); need(n['slower'] == 1 and n['crc_errors'] == 4, 'the record')


def bad_start(make, seed, kind, index, after=0, times=1):
    """An error while the chip is identified. Either the storage is there or it is not, but Windows goes on, and nothing hangs."""
    c = Content(seed or 1); c.android(); m = make(c, seed=seed); m.host.faults.append(dict(kind=kind, index=[index], after=after, times=times)); m.add(); need(m.start() == 0, 'START_DEVICE')
    children = m.children(m.fdo)
    if children:
        if m.storage(children[0]) == 0:
            for disk in m.children(children[0]): d = Disk(m.w, disk); stubborn(m, d, 5000, 9)
    need(kind in m.host.used, f'there was no {kind}'); n = end(m); need(index != 17 or n['look'] == (2 if times < 3 else 4), f'the table after {times} errors: {notes.LOOKS[n["look"]]}'); return 'there' if children else 'absent'


def sleepy(make, seed, wake):
    """The chip needs long until it is awake. The standard allows it a second."""
    c = Content(seed or 1); m = make(c, seed=seed, wake=wake); d = begin(m); good(m, d.read(5000, 9), 5000, 9); end(m)


def dead(make, seed):
    """The chip never wakes up, or there is none."""
    for faults in ([], [dict(kind='deaf', index=range(64), times=10**9)]):
        m = make(Content(), seed=seed, wake=3 if faults else 10**9); m.host.faults += faults; m.add(); need(m.start() == 0, 'START_DEVICE')
        for child in m.children(m.fdo):             # the port shows one all the same, but there must not be a disk that seems to work
            if m.storage(child) == 0:
                for disk in m.children(child): d = Disk(m.w, disk); need(d.read(0, 1)[1] != FINE, 'there is something to read')
        n = end(m); need(n['errors'] and not n['blocks'], 'the record'); m.w = None


def no_clock(make, seed, case):
    """Without the word of the board that the clock is on, not one register may be touched."""
    from uuid import UUID
    here = {k: v for k, v in TABLET.items()}; clock = machine.switch_on
    def rows(*r): return dict(here, _DSD=[here['_DSD'][0], list(r)])
    fine = here['_DSD'][1]; cases = {
        'no method': (here, None), 'fails': (here, (0xc0000001, 0)), 'zero': (here, 0), 'too fast': (here, 500_000_000), 'a word': (here, 'on'), 'two numbers': (here, [48_000_000, 1]), 'empty': (here, (0, 0)),
        'cut off': (dict(here, _DSD=[bytearray(b'\2\0\x10\0' + bytes(6))]), clock), 'no package': (dict(here, _DSD=[here['_DSD'][0], 5]), clock), 'other chip': (rows(['compatible', 'nvidia,tegra999-sdhci']), clock),
        'odd width': (rows(*fine[:1], ['bus-width', 3]), clock), 'no answer': (dict(here, _DSD=(0xc0000001, 0)), clock), 'empty words': (dict(here, _DSD=(0, 0)), clock)}
    methods, sdck = cases[case]; methods = dict(methods, **EMMC)
    if sdck is not None: methods['SDCK'] = sdck
    m = make(Content(), seed=seed, methods=methods); n = absent(m, touched=0); need(n['step'] < notes.STEPS.index('第一次读寄存器') and n['status'], f'step {n["step"]}, {n["status"]:#x}')


def slow_acpi(make, seed):
    """acpi.sys answers later, from another thread."""
    c = Content(seed or 1); c.android(); m = make(c, seed=seed, slow=True); d = begin(m); good(m, d.read(5000, 9), 5000, 9); need(end(m)['look'] == 2, 'the table')


def wander(make, seed):
    """The interrupts come now on one processor and now on another one, so two parts of the same request run at the same time."""
    c = Content(seed); m = make(c, seed=seed, done='soon'); d = begin(m); r = random.Random(seed); m.w.wander = True
    for count in (1, 8, 9, 200, *(9, 17) * 10): at = r.randrange(40, SECTORS - 4096); good(m, d.read(at, count), at, count)
    for i in range(6):
        m.host.faults.append(dict(kind='bad block', index=[17, 18], block=7, times=1)); stubborn(m, d, 5000 + 100 * i, 16); m.w.run(3000)
        need(notes.parse(m.record())['last_error'] == ERRORS['bad block'], 'the driver did not see the error, and waited for the rest')
    end(m)


def ends(make, seed, done):
    """The end of a transfer is told before or after the last block was fetched, or once so and once so."""
    c = Content(seed or 1); m = make(c, seed=seed, done=done); d = begin(m); r = random.Random(seed)
    for count in (1, 8, 9, 16, 128, 200, 1, *((9, 17) * 12 if done == 'soon' else ())): at = r.randrange(40, SECTORS - 4096); good(m, d.read(at, count), at, count)
    end(m)


# ---- another computer ----

def others(make, seed, case):
    """The same driver on a board that says little: a controller that keeps to the standard, without a method for the clock."""
    cases = {'standard': dict(hz=200_000_000, capabilities=0x0104c8b2 | 1 << 18), 'four lines': dict(hz=200_000_000, capabilities=0x0100c8b2), 'old': dict(hz=50_000_000, capabilities=0x01043280, version=0x0301),
             '1.8 V': dict(hz=100_000_000, capabilities=0x040464b2)}
    methods = dict(EMMC); more = cases[case]; c = Content(seed or 1); c.android(); m = make(c, seed=seed, tegra=False, methods=methods, **more); d = begin(m)
    for at, count in ((0, 34), (4063, 33), (99999, 300)): good(m, d.read(at, count), at, count)          # the table of Android is only for boards that ask for it
    m.w.run(60000); good(m, d.read(5000, 9), 5000, 9); n = end(m); width = 4 if case == 'four lines' else 8
    need(n['look'] == 3 and n['settings_status'] == n['clock_status'] == NOT_FOUND and m.chip.width == width and m.host.khz() == 50000, f'{m.chip.width} lines, {m.host.khz()} kHz, {notes.LOOKS[n["look"]]}')


def neighbour(make, seed):
    """Another device on the same interrupt line. The driver is asked all the time whether it was its own, and must not take away an event that somebody else waits for."""
    c = Content(seed); c.android(); m = make(c, seed=seed); w, r, its = m.w, random.Random(seed), dict(due=0, on=True, times=0)
    def line():
        if m.host.line(): return True
        if not its['on'] or w.ns < its['due']: return False
        its['due'] = w.ns + r.choice((5_000, 40_000, 150_000)); its['times'] += 1; w.unclaimed = 0; return True
    w.lines[m.vector] = line; d = begin(m)
    for count in (1, 8, 200): at = r.randrange(40, SECTORS - 4096); good(m, d.read(at, count), at, count)
    its['on'] = False; need(its['times'] > 100, f'only {its["times"]} times'); n = end(m); need(n['look'] == 2 and not n['errors'] - n['refused'] - n['silent'], 'errors')
    need(all(m.chip.reads.count(at) == 1 for at in (4095, *range(4063, 4095))), 'the driver did not see an event, and had to read again')


def two(make, seed):
    """Two controllers with a chip each. One goes without a word, the first one or the second one, and the other one goes on."""
    c, other = Content(seed or 1), Content(77, 30535680); c.android(); m = make(c, seed=seed); d = begin(m); w = m.w
    o = m.another(other, other.sectors, 0x7e001000, 71, '\\_SB.SDC1', hz=200_000_000, capabilities=0x0104c8b2 | 1 << 18); e = begin(o)
    for i in range(3):
        one, two = (x.begin(struct.pack('>BBIBHB', 0x28, 0, 5000 + 1000 * i, 0, 100, 0), into=51200) for x in (d, e)); good(o, e.finish(two), 5000 + 1000 * i, 100); good(m, d.finish(one), 5000 + 1000 * i, 100)
    for x in (m, o): need(w.pnp(x.fdo, QUERY_REMOVE)[0] == 0x80000011 and w.pnp(x.fdo, CANCEL_REMOVE)[0] == 0, 'the controller lets itself be disabled')
    n = end(o); need(n['look'] == 3 and n['sectors'] == other.sectors and end(m)['look'] == 2, 'the tables')
    if seed == 2: (m, d), (o, e) = (o, e), (m, d)
    for x in (e.pdo, o.child, o.fdo): need(w.pnp(x, SURPRISE)[0] == 0, 'surprise')
    for x in (e.pdo, o.child): need(w.pnp(x, REMOVE)[0] == 0, 'it does not go')
    need(o.leave() == 0, 'it does not go')
    need(not o.host.signals and len([t for t in w.threads if t.address in m.image]) == 1, 'something of it is left'); o.host.clocked = False
    w.run(60000); good(m, d.read(9000, 100), 9000, 100); need(w.pnp(m.fdo, QUERY_REMOVE)[0] == 0x80000011 and w.pnp(m.fdo, CANCEL_REMOVE)[0] == 0, 'now the other one can be disabled'); end(m)


def beside(make, seed, last, how):
    """The card that Windows was started from has another driver, and that uses sdport.sys too. Whatever becomes of our controller, the card goes on. last: ours was added last"""
    c, card = Content(seed or 1), Content(77, 30535680); c.android(); m = make(c, seed=seed); w = m.w; o = m.another(card, card.sectors, 0x7e001000, 71, '\\_SB.SDC3', 'Card', hz=200_000_000, capabilities=0x0104c8b2 | 1 << 18)
    if last: e = begin(o)
    if how == 'cannot be added': w.broken['IoCreateDevice'] = NO_MEMORY; m.add(NO_MEMORY); w.broken.clear()
    else: m.add()
    if not last: e = begin(o)
    good(o, e.read(5000, 9), 5000, 9)
    if how == 'cannot start': w.broken['IoConnectInterruptEx'] = NO_MEMORY; need(m.start() == NO_MEMORY and m.leave() == 0, 'it does not go'); w.broken.clear()
    if how == 'goes at once': need(m.leave() == 0, 'it does not go')
    if how == 'goes by surprise':
        need(m.start() == 0, 'START_DEVICE'); m.child, = m.children(m.fdo); need(w.pnp(m.child, SURPRISE)[0] == 0 and w.pnp(m.fdo, SURPRISE)[0] == 0 and w.pnp(m.child, REMOVE)[0] == 0 and m.leave() == 0, 'it does not go')
    for i in range(2): good(o, e.read(7000 + i, 9), 7000 + i, 9); w.run(60000)
    gone(m); good(o, e.read(9000, 100), 9000, 100); end(o)


def small(make, seed):
    """A chip of 1 GiB, that counts in bytes. The table of Android is not looked for there, everything else goes as usual."""
    c = Content(seed or 1, 1 << 21); m = make(c, seed=seed, sectors=c.sectors); d = begin(m); need(d.scsi([0x25] + [0] * 9, into=8)[4] == struct.pack('>II', c.sectors - 1, 512), 'capacity')
    for at, count in ((0, 34), (1, 1), (c.sectors - 33, 33), (999999, 300)): good(m, d.read(at, count), at, count)
    n = end(m); need(n['look'] == 0 and not n['replaced'] and n['sectors'] == c.sectors, 'the table')


def said(make, seed):
    """The board gives the clock as a number, a limit and the place of the table, all by _DSD."""
    dsd = [TABLET['_DSD'][0], [['clock-frequency', 100_000_000], ['max-frequency', 30_000_000], ['bus-width', 4], ['gpt-sector', 777], ['something else', 1]]]
    c = Content(seed or 1); parts, raw = c.partitions(4096); c.put(745, raw); c.put(777, test_core.head(777, SECTORS - 1, 34, SECTORS - 34, c.uuid(), 745, raw))
    m = make(c, seed=seed, tegra=False, methods=dict(EMMC, _DSD=dsd), hz=100_000_000, capabilities=0x01040000); d = begin(m); good(m, d.read(5000, 40), 5000, 40)
    n = end(m); need(n['look'] == 2 and n['found'] == 777 and m.chip.width == 4 and m.host.khz() == 25000, f'{notes.LOOKS[n["look"]]}, {m.chip.width} lines, {m.host.khz()} kHz')


# ---- writing, and the end ----

def writes(make, seed, known):
    """This version only reads. Whatever Windows or a program sends to change something: the chip hears nothing of it. known: Windows has heard that it cannot
    write, and does not even ask. Otherwise it tries, and the driver refuses. Yes comes only to requests that sdstor.sys forgets without telling anybody."""
    c = Content(seed or 1); c.android(); m = make(c, seed=seed); w = m.w; r = random.Random(seed); data = r.randbytes(4096)
    if not known:
        init = next(p for e in w.extensions.values() for p in range(e, e + w.pool[e][0] - 0x4b, 4) if w.get(p) == 0x4c and w.get(p + 4) in m.image)
        w.write(w.get(init + 0x38) & ~1, bytes.fromhex('00207047'))             # GetWriteProtectState: no
    d = begin(m); heard = len(m.chip.heard)
    def ten(op, count=8, flags=0, at=5000): return struct.pack('>BBIBHB', op, flags, at, 0, count, 0)
    def unmap(at, count): return struct.pack('>HHIQII', 22, 16, 0, at, count, 0)
    def told(): w.run(3000); return notes.parse(m.record())['writes_refused']
    asks, no, yes = range(3); refused = told(); need(not refused, 'something was refused at the start')
    for name, cdb, more, what in (('WRITE(10)', ten(0x2a), data, asks), ('WRITE(10) FUA', ten(0x2a, flags=8), data, asks), ('one sector', ten(0x2a, count=1, at=0), data[:512], asks),
                                  ('WRITE(6)', bytes((0x0a, 0, 1, 0, 8, 0)), data, no), ('WRITE(16)', struct.pack('>BBQIBB', 0x8a, 0, 5000, 8, 0, 0), data, asks),
                                  ('UNMAP', ten(0x42, count=24, at=0), unmap(5000, 8), yes), ('UNMAP of 1 GiB', ten(0x42, count=24, at=0), unmap(1 << 22, 1 << 21), yes),
                                  ('FORMAT UNIT', bytes((4, 0, 0, 0, 0, 0)), b'', yes), ('MODE SELECT', bytes((0x15, 0x10, 0, 0, 16, 0)), bytes(16), no), ('WRITE SAME', ten(0x41, flags=8), data[:512], no)):
        got = d.scsi(cdb, data=more); before, refused = refused, told(); need((got[1] == FINE) == (what == yes) and refused - before == (what == asks and not known), f'{name}: {got[0]:#x} {got[1]:#x}, refused {before}, {refused}')
    d.scsi(ten(0x35, count=0, at=0))                                # flushing: allowed to fail or to do nothing
    need(all(i in (0, 1, 2, 3, 6, 7, 8, 9, 10, 13, 16) for i, _ in m.chip.heard[heard:]), f'the chip heard {m.chip.heard[heard:]}')
    good(m, d.read(5000, 8), 5000, 8); end(m)


def goes(make, seed, how):
    """The device is to go. In the Device Manager: Windows has to start anew for that, and until then everything goes on. It cannot stop for a while either."""
    c = Content(seed or 1); c.android(); m = make(c, seed=seed); d = begin(m); w = m.w; good(m, d.read(5000, 9), 5000, 9); devices = d.pdo, m.child, m.fdo
    if how != 'at work': w.run(60000)                               # it rests before
    def ask(device, minor): return w.pnp(device, minor, awake=how != 'asleep')[0]
    for i, (question, never_mind) in enumerate(((QUERY_REMOVE, CANCEL_REMOVE), (QUERY_STOP, CANCEL_STOP)) if how not in ('surprise', 'remove') else ()):
        need([ask(x, question) for x in devices] == [0, 0, 0x80000011], 'the controller lets itself be disabled')
        for x in devices: need(ask(x, never_mind) == 0, 'never mind')
        need(stubborn(m, d, 6000 + i, 9) == 0, 'the disk does not work any more')
    if how not in ('surprise', 'remove'): end(m); return
    for x in devices[:2]:
        for minor in ((SURPRISE, REMOVE) if how == 'surprise' else (QUERY_REMOVE, REMOVE)): need(ask(x, minor) == 0, f'{minor:#x} for {x:#x}')
    for minor in (SURPRISE, REMOVE)[how == 'remove':]: need(ask(m.fdo, minor) == 0, f'{minor:#x} for the controller')
    gone(m)


def gone(m):
    """Nothing of the driver is left, and nobody touches a register any more, or memory that is gone."""
    w = m.w; left = [hex(p) for p, (n, tag) in w.pool.items() if tag == 0x456d6d63]; need(not left, f'memory of the driver: {left}')
    need(not [t for t in w.threads if t.address in m.image], 'the thread of the driver still runs'); need(not w.handles_of('SdhciEmmc.sys'), 'open handles')
    need(not m.host.signals, 'the controller can still interrupt'); need(not w.devices[m.board.pdo]['references'] and w.top(m.board.pdo) == m.board.pdo, 'the device below is still held'); m.host.clocked = False; w.run(20000)
    if m.fdo in w.devices: w.send(m.fdo, 0x10)       # IRP_MJ_SHUTDOWN: the port has asked for it, and what is left of the controller still hears it


def fails(make, seed, what, times=1):
    """Windows cannot start the device after all, takes it away, and tries again."""
    c = Content(seed or 1); m = make(c, seed=seed); w = m.w; m.add()
    for i in range(times + 1):
        if i < times: w.broken[what] = NO_MEMORY; need(m.start() == NO_MEMORY, 'START_DEVICE does not fail'); w.broken.clear(); w.run(3000)
        else: need(m.start() == 0, 'the next START_DEVICE'); child, = m.children(m.fdo); need(m.ids(child, 2) == ['SD\\CLASS_MMC'], 'not there'); end(m); return
        need(m.leave() == 0 and not w.interrupts and not w.mapped, 'something is still connected'); need(not [t for t in w.threads if t.address in m.image], 'the thread of the driver still runs')
        m.add()


def shutdown(make, seed):
    """Windows is shut down while the storage is in use a moment before."""
    c = Content(seed or 1); c.android(); m = make(c, seed=seed); d = begin(m); w = m.w; good(m, d.read(5000, 9), 5000, 9)
    d.scsi(struct.pack('>BBIBHB', 0x35, 0, 0, 0, 0, 0)); d.scsi([0x1b, 0, 0, 0, 0, 0])      # flush, stop the unit
    for device in (d.pdo, m.fdo): w.send(device, 0x10)              # IRP_MJ_SHUTDOWN
    for device in (d.pdo, m.child, m.fdo): w.system_power(device, 6)
    end(m)


CASES = {}
def cases(f, *arguments, seeds=(None,)):
    for a in arguments or [{}]:
        for seed in seeds: CASES[' '.join([f.__name__, *(f'{v}' for v in a.values()), *([f'#{seed}'] if seed is not None else [])])] = f, dict(a, seed=seed)


cases(tablet, dict(first=4096), dict(first=0), dict(first=8192), dict(first=8192, more=16384), dict(first=4096, more=0, at=1), seeds=(None, 1))
cases(usual, dict(how='PC'), dict(how='old')); cases(nothing); cases(slow_acpi, seeds=(None, 1, 2)); cases(writes, dict(known=True), dict(known=False), seeds=(None, 1))
cases(reads, seeds=(None, 1, 2, 3)); cases(queue, seeds=(None, 1, 2, 3)); cases(rest, seeds=(None, 1, 2, 3))
KINDS = ('deaf', 'mute', 'bad answer', 'lost answer', 'data crc', 'data end', 'data timeout', 'silence', 'lost ready', 'lost end', 'error bit', 'bad block')
cases(fault, *(dict(kind=k) for k in KINDS), *(dict(kind=k, block=3) for k in (*KINDS[4:8], 'bad block')), *(dict(kind=k, count=1) for k in KINDS), seeds=(None, 1)); cases(fault, dict(kind='bad block', block=7), seeds=(1, 2, 3, 4))
cases(crc_storm, seeds=(None, 1))
cases(bad_start, *(dict(kind=k, index=i, after=a) for i, a, kinds in ((0, 1, ('deaf',)), (1, 0, ('deaf', 'lost answer')), (2, 0, ('mute', 'bad answer', 'lost answer')), (3, 0, ('mute', 'bad answer')), (7, 0, ('mute', 'lost answer')), (9, 0, ('bad answer',)),
      (8, 0, ('mute', 'data crc', 'data timeout')), (8, 2, ('data crc', 'lost end')), (6, 0, ('mute', 'lost answer')), (6, 1, ('bad answer',)), (6, 2, ('mute',)), (17, 0, ('data crc', 'silence')), (17, 3, ('data crc',)), (13, 0, ('mute',))) for k in kinds))
cases(bad_start, dict(kind='data crc', index=17, after=0, times=3)); cases(wakes, *(dict(kind=k, index=i, after=a) for i, a, kinds in ((0, 0, ('lost answer',)), (1, 0, ('lost answer', 'deaf')), (2, 0, ('mute', 'bad answer')), (3, 0, ('mute', 'lost answer')), (7, 0, ('mute', 'bad answer', 'lost answer')), (6, 0, ('mute', 'lost answer')),
      (6, 1, ('bad answer',)), (8, 0, ('mute', 'data crc', 'silence', 'bad block')), (16, 0, ('mute', 'bad answer')), (13, 1, ('mute', 'bad answer'))) for k in kinds))
cases(sleepy, dict(wake=0), dict(wake=60), dict(wake=300)); cases(dead)
cases(no_clock, *(dict(case=c) for c in ('no method', 'fails', 'zero', 'too fast', 'a word', 'two numbers', 'empty', 'cut off', 'no package', 'other chip', 'odd width', 'no answer', 'empty words')))
cases(ends, dict(done='early'), dict(done='late'), dict(done='either'), seeds=(1, 2)); cases(ends, dict(done='soon'), seeds=(1, 2, 3)); cases(wander, seeds=(1, 2, 3, 4))
cases(late, dict(what='answer'), dict(what='ready'), dict(what='end'), dict(what='end', strange=True), dict(what='ready', strange=True), seeds=(1, 2, 3))
cases(untimed); cases(crowded, dict(kind='data crc', ms=11000), dict(kind='bad answer', ms=11000), seeds=(2, 3)); cases(crowded, *(dict(kind=k, ms=ms) for k in ('bad answer', 'mute', 'data crc', 'data end', 'error bit') for ms in (9900, 11000)), dict(kind='data crc', ms=300), seeds=(None, 1))
cases(crowded, *(dict(kind=k, ms=ms, index=16) for k in ('bad answer', 'mute') for ms in (950, 1500)), seeds=(None, 1))
cases(small); cases(neighbour, seeds=(1, 2, 3)); cases(two, seeds=(None, 1, 2)); cases(beside, *(dict(last=b, how=h) for b in (True, False) for h in ('cannot be added', 'cannot start', 'goes at once', 'goes by surprise')), seeds=(None, 1)); cases(others, *(dict(case=c) for c in ('standard', 'four lines', 'old', '1.8 V'))); cases(said)
cases(goes, *(dict(how=h) for h in ('at work', 'at rest', 'asleep', 'surprise', 'remove')), seeds=(None, 1)); cases(shutdown, seeds=(None, 1))
cases(fails, *(dict(what=n) for n in ('IoConnectInterruptEx', 'IoRegisterDeviceInterface')), seeds=(None, 1))

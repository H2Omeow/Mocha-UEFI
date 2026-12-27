"""speed_test.py TESTS BUILD BEFORE: the driver with the faster transfers in every situation that I could think of. Prints JSON.

TESTS is the folder with the driver's own tests, BUILD the driver to test, BEFORE the same driver without faster transfers.
sd_machine.py is the computer around it. Every situation gets a fresh copy (fork) of a machine that has already started, so
none depends on another; as many run at once as there are processors. All of it is offline, and no Windows runs.

A situation passes when
  every request comes back to Windows exactly once, and nothing waits for ever
  a request that counts as done has the right data, in memory and on the card
  the card runs at 48 MHz only after it has agreed and the test at the start has passed
  after a failure the driver goes back as far as it should, and no further
"""
import hashlib
import json
import os
from pathlib import Path
import random
import resource
import signal
import sys
import tempfile
import traceback

sys.dont_write_bytecode = True
TESTS, BUILD, BEFORE = map(Path, sys.argv[1:4])
ONLY = [a for a in sys.argv[4:] if not a.isdigit()]             # names of groups, for a part of it
sys.path[:0] = [str(TESTS), str(Path(__file__).resolve().parent)]
import test_sdport_policy_15035 as policy                       # noqa: E402  first: the INF files it knows belong to the original build
import replay_wp_15035 as replay                                # noqa: E402
replay.OUT, replay.BOARD_SHA = BUILD, hashlib.sha256((BUILD / 'mochasd3.sys').read_bytes()).hexdigest()
import pefile                                                   # noqa: E402
import test_pio_path_15035 as pio                               # noqa: E402
from package_review import V2_INF_SHA256                        # noqa: E402
import sd_machine as m                                          # noqa: E402
from sd_machine import MS, SECOND, SECTOR, Card, Host, Machine, check       # noqa: E402

replay.ArmHost = Host
PORT = pefile.PE(data=(replay.ORIGINALS / 'sdport.sys').read_bytes())
DATA = (17, 18, 24, 25)
PROTECTED, LOCKED, ANY_ERROR = 1 << 26, 1 << 25, 1 << 19        # bits of the card's answer
READS, WRITES, FAST = 1, 2, 4
TESTED, WRITES_CHECKED, SLOWED_DOWN = 0x40040001, 0x40040002, 0x80040003
FIELDS = ('signature', 'reason', 'speed', 'use', 'card', 'step', 'status', 'interrupts', 'cpu_us', 'dma_us', 'fast_us', 'reads', 'writes', 'checked', 'command', 'argument', 'blocks')


def machine(speed, build=BUILD, **more):
    replay.OUT = pio.OUT = build
    p = Machine(PORT, policy.V2, V2_INF_SHA256, speed=speed, **more)
    p.hits = []
    return p


def started(speed, **more):
    p = machine(speed, **more)
    check(p.look() == 0 and p.begin() == 0, 'the card does not start')
    return p


def reports(p):
    """The entries for the System log since the last time."""
    out = [(code, dict(zip(FIELDS, m.struct.unpack('<17I', data)))) for code, data in p.h.told]
    p.h.told.clear()
    check(all(x['signature'] == 0x3144534d and x['reason'] == code & 0xffff for code, x in out), 'form of a report')
    return out


def content(seed, blocks):
    return hashlib.shake_256(f'{seed}'.encode()).digest(blocks * SECTOR)


def level(p):
    """What the driver uses now, as seen from outside: clock, DMA for reads, DMA for writes."""
    p.h.trouble, at = lambda **_: None, len(p.h.commands)
    check(p.disk(False, 4000, 2, content('level', 2)) == 1 and p.disk(True, 4000, 2) == 1, 'does not work any more')
    seen = {c['index']: c for c in p.h.commands[at:]}
    clock = {c['khz'] for c in seen.values()}
    check(len(clock) == 1, 'two clocks')
    return (FAST if clock == {48000} else 0) | (READS if seen[18]['dma'] else 0) | (WRITES if seen[25]['dma'] else 0)


FULL = {0: 0, 1: READS, 2: READS | WRITES, 3: READS | WRITES | FAST}


def fault(p, kind, when=lambda c: c['index'] in DATA, times=1, skip=0, **more):
    """The commands for which 'when' is true fail, after 'skip' that do not, 'times' in a row (None: always)."""
    left = [skip, times]

    def trouble(**c):
        if not when(c) or left[1] == 0:
            return None
        if left[0]:
            left[0] -= 1
            return None
        if left[1] is not None:
            left[1] -= 1
        p.hits.append(c['index'])
        return dict(kind=kind, **more)
    p.h.trouble = trouble


# ---------------------------------------------------------------- groups: a function that makes the machine, and the situations

GROUPS = {}


def group(name, make):
    cases = GROUPS[name] = (make, {})
    return lambda case: lambda f: cases[1].__setitem__(case, f)


# 1. Without the value in the registry, or without memory, the driver does exactly what it did before.
def tour(build, speed, pull_at, **more):
    """A start, transfers, errors, a card pull and another card; everything the driver has done, step by step."""
    Host.recording, Host.burst = True, False                    # word by word, so that a card pull can come at any of them
    p = machine(speed, build, **more)
    out = [p.look(), p.begin()]
    for blocks in (1, 3, 8, 40):
        for reading in (False, True):
            out.append(p.disk(reading, 100, blocks, content(blocks, blocks)))
    for kind, more_ in (('crc', {}), ('no answer', {}), ('silent', {}), ('refused', dict(bits=PROTECTED)), ('timeout', {})):
        for reading in (True, False):
            fault(p, kind, **more_)
            out.append(p.disk(reading, 200, 1, content(kind, 1)))
    p.h.trouble = lambda **_: None
    p.submit(True, 300, 8)
    p.h.later(pull_at, p.pull)
    out.append(p.wait()[:2])
    while p.card.present:
        p.step()
    p.settle()
    p.insert(Card(2048, blocks=False))
    out += [p.begin(), p.disk(False, 7, 3, content('other card', 3)), p.disk(True, 7, 3)]
    fault(p, 'crc', after=3)                                    # in the middle of a transfer
    out += [p.disk(True, 20, 8), p.disk(True, 30, 1), p.returns]
    ready = p.h.trace.index('SdPortInitialize')
    check(set(p.h.trace[:ready]) <= {'KeGetCurrentIrql', 'ZwOpenKey', 'ZwQueryValueKey', 'ZwClose'}, 'before the driver registers')
    return out, [x for x in p.h.trace[ready:] if not (isinstance(x, str) and x.startswith('Mm'))], p


AS_BEFORE = {'no value': (None, {}), 'value 0': (0, {}), 'a text instead of a number': ((1, b'3\0\0\0'), {}), 'a number of 8 bytes': ((11, b'\3' + bytes(7)), {}),
             'an empty value': ((4, b''), {}), 'no memory': (3, dict(memory=False)), 'memory above 4 GB': (3, dict(memory='high')), 'memory that is not aligned': (2, dict(memory='crooked'))}
PULLS = (200, 3300)
same = group('as before', lambda: {at: tour(BEFORE, None, at)[:2] for at in PULLS})
for name, (speed, more) in AS_BEFORE.items():
    for number, pull_at in enumerate(PULLS):
        if number and more:
            continue

        def as_before(before, speed=speed, more=more, pull_at=pull_at):
            old, new = before[pull_at], tour(BUILD, speed, pull_at, **more)
            check(old[0] == new[0], f'results {old[0]} {new[0]}')
            check(old[1] == new[1], 'another step: ' + str(next((i, a, b) for i, (a, b) in enumerate(zip(old[1], new[1])) if a != b)) if old[1] != new[1] else '')
            check(not new[2].h.told and not new[2].h.owned and all(not c['dma'] and c['khz'] <= 24000 for c in new[2].h.commands), 'something faster')
            return dict(steps=len(new[1]), sha256=hashlib.sha256(repr(new[1]).encode()).hexdigest(), after_an_error_in_the_middle=new[0][-3:-1])
        same(name + (', card pulled later' if number else ''))(as_before)

# 2. Without errors: every size, and how many commands and interrupts that takes.
SIZES = (1, 2, 3, 7, 8, 64, 511, 512, 513, 1024, 1537, 2047, 2048)


def sizes(p, speed, reading):
    begin, = reports(p)
    check(begin[0] == TESTED and begin[1]['use'] == FULL[speed] and begin[1]['status'] == 0 and begin[1]['speed'] == speed, 'report of the test')
    table = {}
    for blocks in SIZES if FULL[speed] & (READS if reading else WRITES) else (1, 3, 130):
        at, before, words, interrupts = len(p.h.commands), p.h.now, p.h.words, p.h.interrupts
        check(p.disk(reading, 1234, blocks, content(blocks, blocks)) == 1, 'an error')
        seen = p.h.commands[at:]
        table[blocks] = dict(commands=len(seen), interrupts=p.h.interrupts - interrupts, microseconds=(p.h.now - before) // 10)
        dma = bool(FULL[speed] & (READS if reading else WRITES))
        check(all(c['dma'] == dma and c['khz'] == (48000 if speed == 3 else 24000) for c in seen) and (p.h.words == words) == dma, 'not as the registry says')
        check(sum(c['blocks'] for c in seen if (c['index'] < 20) == reading) == blocks and (not dma or max(c['blocks'] for c in seen) <= 512), 'blocks')
    check(not reports(p), 'a report without a reason')
    return table


def one_by_one(p, reading):
    """For comparison: how much work it is for the CPU to move everything itself."""
    check(not reports(p), 'a report without a reason')
    table = {}
    for blocks in (1, 8, 2048):
        at, before, words, interrupts = len(p.h.commands), p.h.now, p.h.words, p.h.interrupts
        check(p.disk(reading, 1234, blocks, content(blocks, blocks)) == 1, 'an error')
        seen = p.h.commands[at:]
        check(len(seen) == 1 and not seen[0]['dma'] and seen[0]['khz'] == 24000 and p.h.words - words == blocks * 128, 'not as before')
        table[blocks] = dict(commands=1, interrupts=p.h.interrupts - interrupts, microseconds=(p.h.now - before) // 10)
    return table


normal = group('speed 0', lambda: started(None))
for reading in (True, False):
    normal('reads' if reading else 'writes')(lambda p, reading=reading: one_by_one(p, reading))
for speed in (1, 2, 3):
    normal = group(f'speed {speed}', lambda speed=speed: started(speed))
    for reading in (True, False):
        normal('reads of every size' if reading else 'writes of every size')(lambda p, speed=speed, reading=reading: sizes(p, speed, reading))


def checked_writes(p, speed):
    """The first 64 parts of writes are read back, the others are not. Also: how long 1 MiB takes from then on."""
    reports(p)
    at, n = len(p.h.commands), 0
    while n < 70:
        blocks = 1 + n * 37 % 90
        check(p.disk(False, 500 + n, blocks, content(n, blocks)) == 1, 'an error')
        n += 1
        if n == 64:
            (code, x), = reports(p)
            check(code == WRITES_CHECKED and x['checked'] == 64 == x['writes'] and x['use'] == FULL[speed] and x['status'] == 0, 'the report')
    seen = [c['index'] for c in p.h.commands[at:]]
    check(seen.count(24) + seen.count(25) == 70 and seen.count(17) + seen.count(18) == 64 and not reports(p), 'which writes were read back')
    at, before, interrupts = len(p.h.commands), p.h.now, p.h.interrupts
    check(p.disk(False, 1234, 2048, content('later', 2048)) == 1 and len(p.h.commands) == at + 4, 'an error')
    return dict(writes=70, read_back=64, then_2048_blocks=dict(commands=4, interrupts=p.h.interrupts - interrupts, microseconds=(p.h.now - before) // 10))


for speed in (2, 3):
    GROUPS[f'speed {speed}'][1]['the first writes are read back'] = lambda p, speed=speed: checked_writes(p, speed)


def again(p):
    """The device sleeps and starts again, with the same card: no new test, the same speed. With 'look' the whole controller has slept."""
    def once_more(look, uses):
        at = len(p.h.commands)
        check(p.sleep() == 0 and (not look or p.look() == 0 and not p.gone) and p.begin() == 0, 'start')
        check(not reports(p) and not any(c['dma'] for c in p.h.commands[at:]) and 'CMD0' in p.card.log[-40:] and level(p) == uses, 'the next start')
        return len(p.h.commands) - at

    reports(p)
    commands = [once_more(look, 7) for look in (False, True)]
    fault(p, 'crc')
    check(p.disk(True, 9, 9) == 2 and level(p) == 3 and len(reports(p)) == 1, 'an error at 48 MHz')
    commands += [once_more(look, 3) for look in (False, True)]  # such a card stays at 24 MHz
    return dict(commands=commands)


GROUPS['speed 3'][1]['the device starts again'] = again

# 3. Errors during a transfer.
REPORTED = {'crc': {}, 'end': {}, 'timeout': {}, 'no answer': {}, 'refused': dict(bits=ANY_ERROR)}
STUCK = {'hang': {}, 'silent': {}, 'lost': {}}
REFUSED = {'write protected': (PROTECTED, 0xc00000a2), 'locked': (LOCKED, 0xc0000022)}


def after(speed, reading, stuck):
    """What the driver may still use after a failure of that kind."""
    if speed == 3 and not stuck:
        return READS | WRITES
    return 0 if speed > 1 or reading else READS


def one_error(p, speed, reading, blocks, kind, skip, more):
    reports(p)
    fault(p, kind, skip=skip, **more)
    begin = p.h.now
    tries = p.disk(reading, 1000, blocks, content('error', blocks))
    check(p.hits and tries == 2, f'{tries} tries')
    seconds, told = round((p.h.now - begin) / SECOND, 1), reports(p)
    now = level(p)
    dma = bool(FULL[speed] & (READS if reading else WRITES))
    want = after(speed, reading, kind in STUCK)
    check(now == want, f'uses {now}, should be {want}')
    check((seconds >= 10) == (kind in ('hang', 'silent')) and seconds < 10.5, f'{seconds} s')
    if dma:
        (code, x), = told
        check(code == SLOWED_DOWN and x['use'] == want and x['blocks'] and x['status'], 'the report')
        check(p.returns == ['0xc00000b5'], f'Windows sees {p.returns}')
    else:
        check(not told, 'a report without a reason')
    return dict(tries=tries, seconds=seconds, uses=now, **(dict(log=f"{told[0][1]['status']:#x}", interrupts=f"{told[0][1]['interrupts']:#x}") if dma else {}))


for speed in (1, 2, 3):
    errors = group(f'errors at speed {speed}', lambda speed=speed: started(speed))
    for reading in (True, False):
        dma = bool(FULL[speed] & (READS if reading else WRITES))
        for kind, more in {**REPORTED, **STUCK}.items():
            if kind == 'lost' and not dma:
                continue
            for blocks, skip, some in ((1, 0, 0), (8, 0, 0), (8, 0, 5), (515, 0, 300), (515, 1 if reading or not dma else 2, 1)):
                if (blocks == 515 and (not dma or kind in ('end', 'no answer', 'silent'))) or some and kind in ('no answer', 'refused', 'silent') and blocks == 8:
                    continue
                what = f"{'read' if reading else 'write'} of {blocks}, {kind} in command {skip + 1}" + (f' after {some} blocks' if some else '')
                errors(what)(lambda p, a=(speed, reading, blocks, kind, skip, dict(more, after=some)): one_error(p, *a))
        if not reading and dma:
            for blocks, skip, kind, more in ((8, 1, 'crc', {}), (8, 1, 'hang', {}), (8, 1, 'lost', {}), (8, 0, 'flip', dict(at=700)), (8, 1, 'flip', dict(at=4095, bit=0x80)), (515, 3, 'timeout', {})):
                errors(f'write of {blocks}, {kind} in command {skip + 1}' + (', which reads back' if skip % 2 else ''))(
                    lambda p, a=(speed, False, blocks, kind, skip, more): one_error(p, *a))


STUCK['flip'] = {}


def refused(p, speed, reading, bits, want):
    """The card does not want this. That is no reason to go slower, and Windows must hear the true reason."""
    reports(p)
    fault(p, 'refused', bits=bits)
    p.submit(reading, 50, 8, content('refused', 8))
    status = p.wait()[0]
    check(p.hits and status == want, f'{status:#x}')
    now, told = level(p), reports(p)
    check(now == FULL[speed] and not told, f'{now} {told}')
    return hex(status)


for speed in (1, 2, 3):
    for name, (bits, want) in REFUSED.items():
        for reading in (True, False):
            GROUPS[f'errors at speed {speed}'][1][f"{'read' if reading else 'write'}: {name}"] = lambda p, a=(speed, reading, bits, want): refused(p, *a)


def stays_bad(p, reading, when, uses, tries, kind='crc'):
    """An error that comes back as long as the same thing is in use."""
    reports(p)
    fault(p, kind, when=lambda c: c['index'] in DATA and when(c), times=None)
    begin = p.h.now
    check(p.disk(reading, 77, 8, content('bad', 8)) == tries, 'tries')
    seconds, told = round((p.h.now - begin) / SECOND, 1), reports(p)
    check([x['use'] for _, x in told] == uses and level(p) == uses[-1], str(told))
    return dict(tries=tries, seconds=seconds, uses=uses)


bad = GROUPS['errors at speed 3'][1]
for reading in (True, False):
    word = 'reads' if reading else 'writes'
    bad[f'{word}: every transfer at 48 MHz fails'] = lambda p, r=reading: stays_bad(p, r, lambda c: c['khz'] == 48000, [3], 2)
    bad[f'{word}: every transfer by DMA fails'] = lambda p, r=reading: stays_bad(p, r, lambda c: c['dma'], [3, 0], 3)
    bad[f'{word}: every transfer by DMA hangs'] = lambda p, r=reading: stays_bad(p, r, lambda c: c['dma'], [0], 2, 'hang')


def never(p, kind, seconds):
    """Nothing helps. Windows gives up after five tries, and when the card is well again, everything works."""
    fault(p, kind, times=None)
    begin = p.h.now
    check(p.disk(True, 60, 8) is None and p.disk(False, 60, 8, content('never', 8)) is None, 'success with a broken card')
    took = round((p.h.now - begin) / SECOND)
    check(level(p) == 0 and took == seconds, f'{took} s')
    return dict(seconds=took)


bad['every transfer hangs, whatever the driver does'] = lambda p: never(p, 'hang', 100)
bad['every transfer fails, whatever the driver does'] = lambda p: never(p, 'crc', 0)

# 4. An interrupt that comes at the same moment as the port's own timer (10 s), or long before it.
late = group('late answers', lambda: started(3))


def at_the_timer(p, reading, offset):
    fault(p, 'late', late=10 * SECOND + offset)
    begin = p.h.now
    tries = p.disk(reading, 900, 8, content('late', 8))
    now = level(p)
    check((tries, now) in ((1, 7), (2, 0)), f'{tries} tries, then {now}')
    return dict(tries=tries, seconds=round((p.h.now - begin) / SECOND, 1))


for reading in (True, False):
    for offset in range(-6000, 1001, 250):
        late(f"{'read' if reading else 'write'}: {offset / 10:g} us")(lambda p, r=reading, o=offset: at_the_timer(p, r, o))
    late(f"{'read' if reading else 'write'}: the card is busy for 9 s")(lambda p, r=reading: at_the_timer(p, r, -SECOND))

# 5. The card goes on writing after the end of a transfer, for a while. The controller may show that or not.
busy = group('the card is still busy', lambda: started(3))


def still_busy(p, shown, milliseconds, blocks):
    """After every write. Up to 50 ms the driver waits. For a longer time it gives the request back, waits elsewhere, and Windows repeats
    it. Then the CPU does the writes, because it needs only one command for each; everything else stays as fast as it was."""
    reports(p)
    p.h.shows_busy = shown
    p.h.trouble = lambda **c: dict(kind='none', busy_after=milliseconds * MS)
    begin = p.h.now
    tries = [p.disk(False, 600, blocks, content('busy', blocks)), p.disk(True, 600, blocks), p.disk(False, 700, 1, content('busy', 1)), p.disk(False, 800, 2, content('busy', 2))]
    seconds = round((p.h.now - begin) / SECOND, 2)
    p.h.pass_time(SECOND)
    long = milliseconds > 45
    check(tries == ([2, 2, 1, 2] if long else [1, 1, 1, 1]) and set(p.returns) == ({'0xc00000b5'} if long else set()), f'{tries} {p.returns}')
    now, told = level(p), reports(p)
    check(now == (READS | FAST if long else 7) and len(told) == long, f'{now} {told}')
    if long:
        (code, x), = told
        check(code == SLOWED_DOWN and x['use'] == now and x['status'] == 0x80000011 and x['command'] in (24, 25) and not x['interrupts'] >> 20 & 1, f'{x}')
    return dict(tries=tries, seconds=seconds, uses=now)


for shown in (True, False):
    for milliseconds in (0.02, 1, 10, 45, 60, 400):
        for blocks in (1, 8, 700):
            busy(f"{milliseconds} ms after {blocks} blocks, {'shown' if shown else 'not shown'} by the controller")(lambda p, a=(shown, milliseconds, blocks): still_busy(p, *a))

# 6. The card is pulled out.
pulled = group('card pulled', lambda: started(3))


def pull(p, reading, blocks, microseconds, other):
    reports(p)
    p.submit(reading, 1000, blocks, content('pull', blocks))
    p.h.later(microseconds * 10, p.pull)
    while p.card.present:
        p.step()
    status = p.wait()[0] if not p.irps or p.queue or p.work or p.h.line() else p.finished[0][0]
    check(p.irps == 1, 'how often the request came back')
    p.settle()
    if not other:
        return hex(status)
    p.insert(other())
    check(p.begin() == 0, 'the next card does not start')
    begin, = (x for code, x in reports(p) if code == TESTED) if p.card.counts_blocks else (dict(use=0),)
    check(level(p) == begin['use'] == (7 if p.card.counts_blocks else 0), 'the next card')
    return hex(status)


for reading in (True, False):
    for blocks, moments in ((8, (0, 5, 20, 60, 100, 200, 300, 350, 400, 440, 480, 600, 700, 900, 1100, 2000)), (1200, (3000, 11300, 11450, 11600, 14000))):
        for us in moments:
            pulled(f"{'read' if reading else 'write'} of {blocks}, after {us} us")(lambda p, a=(reading, blocks, us, None): pull(p, *a))
for name, card in {'the same kind of card': lambda: Card(4096 * 2), 'an old card that counts bytes': lambda: Card(8192, blocks=False)}.items():
    for us in (0, 330, 5000):
        pulled(f'then {name}, after {us} us')(lambda p, a=(True, 8, us, card): pull(p, *a))


def pull_in_recovery(p, wait):
    """The card is pulled while the driver tries to stop it."""
    fault(p, 'crc', after=2)
    p.submit(True, 1000, 8)
    while not p.work:
        p.step()
    p.h.later(wait, p.pull)
    p.wait()
    while p.card.present:
        p.step()
    p.settle()
    p.h.trouble = lambda **_: None
    if p.h.get(m.PORT_SLOT + 0xae2, 1):
        return False                                            # the port still believes in the card
    p.insert(Card())
    check(p.begin() == 0, 'the next card')
    return True


def in_recovery(p, wait):
    noticed = pull_in_recovery(p, wait)
    if noticed:
        check(level(p) == 7, 'the next card')
        return 'the next card works'
    old = machine(0, BEFORE)
    check(wait == 0 and old.look() == 0 and old.begin() == 0 and not pull_in_recovery(old, wait), 'the port has overlooked the pull')
    return 'the port has switched its events off for a moment and does not hear of it; the same without faster transfers'


for wait in (0, 100, 2000, 60_000, 120_000):
    pulled(f'in the error recovery, after {wait // 10} us')(lambda p, w=wait: in_recovery(p, w))

# 7. The test at the start fails in one of its steps.
test = group('test at the start fails', lambda: machine(3))


def failing_test(p, step, kind, more):
    check(p.look() == 0, 'first look')
    fault(p, kind, when=lambda c: c['index'] == 18, skip=step, **more)
    begin = p.h.now
    check(p.begin() == 0 and p.hits, 'the card does not start')
    seconds = round((p.h.now - begin) / SECOND, 2)
    (code, x), = reports(p)
    want = READS | WRITES if step == 2 else 0
    check(code == TESTED and x['step'] == step + 1 and x['use'] == want and x['status'] and level(p) == want and seconds < 2, f'{x}, {seconds} s')
    return dict(status=hex(x['status']), interrupts=hex(x['interrupts']), seconds=seconds, uses=want)


for step, name in enumerate(('by the CPU', 'by DMA', 'at 48 MHz')):
    for kind, more in {'crc': dict(after=100), 'end': dict(after=1), 'timeout': dict(after=0), 'hang': dict(after=511), 'no answer': {}, 'silent': {}, 'refused': dict(bits=ANY_ERROR),
                       **({} if not step else {'lost': dict(after=511), 'flip': dict(at=0x3ffff), 'elsewhere': {}})}.items():
        if kind == 'refused':
            continue                                            # the answer's error bits are not looked at here; the data decide
        test(f'{name}: {kind}')(lambda p, a=(step, kind, more): failing_test(p, *a))


def always_wrong(p):
    """DMA never stores the last word of a block, at any clock."""
    p.h.trouble = lambda **c: dict(kind='lost', after=0) if c['dma'] else None
    check(p.look() == 0 and p.begin() == 0, 'start')
    (_, x), = reports(p)
    check(x['use'] == 0 and x['status'] == 0xc000003e and level(p) == 0, 'DMA in use')
    return 'the CPU moves everything'


test('DMA stores nothing at all')(always_wrong)


def pull_in_test(p, after_):
    check(p.look() == 0, 'first look')
    p.h.later(after_ * MS, p.pull)
    result = p.begin()
    while p.card.present:
        p.step()
    p.settle()
    p.insert(Card())
    reports(p)
    check(p.begin() == 0 and level(p) == 7, 'the next card')
    return hex(result)


for after_ in (45, 60, 75, 88, 92, 104, 110, 115):
    test(f'card pulled {after_} ms after the start')(lambda p, a=after_: pull_in_test(p, a))

# 8. Other cards, other values.
cards = group('other cards and values', lambda: None)


def other(speed, uses, clocks, told, **card):
    more = {k: card.pop(k) for k in ('log_entries',) if k in card}
    p = machine(speed, card=Card(**card), **more)
    check(p.look() == 0 and p.begin() == 0, 'start')
    seen = [x['use'] for _, x in reports(p)]
    check(p.h.clock_log == clocks and seen == told, f'{p.h.clock_log} {seen}')
    check(level(p) == uses, 'what is in use')
    return dict(clocks=p.h.clock_log, uses=uses)


SLOW, QUICK = [400, 400, 24000], [400, 400, 24000, 48000]
for name, a, more in (('value 4', (4, 7, QUICK, [7]), {}), ('value 0xffffffff', (0xffffffff, 7, QUICK, [7]), {}),
                      ('the log is full', (3, 7, QUICK, []), dict(log_entries=False)),
                      ('a card that counts bytes', (3, 0, SLOW, []), dict(blocks=False)),
                      ('a card without the high-speed mode', (3, 3, SLOW, [3]), dict(switches=False)),
                      ('a card that offers the high-speed mode and then does not switch', (3, 3, SLOW, [3]), dict(switches='only says so')),
                      ('a card whose CSD never says more than 25 MHz', (3, 3, SLOW, [3]), dict(csd=0x32))):
    cards(name)(lambda _, a=a, more=more: other(*a, **more))

def without_dat0(_, speed):
    """The controller never shows the state of the data line. Then the test at the start does not pass, and nobody waits for the line."""
    p = machine(speed)
    p.h.shows_dat0, p.h.exact = False, True                     # short waits last as long as the driver says
    begin = p.h.now
    check(p.look() == 0 and p.begin() == 0, 'start')
    seconds = round((p.h.now - begin) / SECOND, 2)
    (_, x), = reports(p)
    check(x['use'] == 0 and x['step'] == 1 and x['status'] == 0x80000011 and seconds < 0.2 and level(p) == 0 and not p.returns, f'{x} {seconds}')
    begin = p.h.now
    check(p.disk(True, 5, 1) == 1 and p.h.now - begin < 5 * MS, 'somebody still waits')
    return dict(seconds=seconds, uses=0)


for speed in (1, 3):
    cards(f'the controller never shows the data line, value {speed}')(lambda _, speed=speed: without_dat0(_, speed))

def crash_dump(_):
    """Windows starts a second copy of the driver to write a crash dump: at a high IRQL, without a driver object, and the other argument
    is not the name of a key. It must not touch the registry or ask for memory, and it still refuses to work, as before."""
    seen = []
    for build, speed in ((BEFORE, None), (BUILD, 3)):
        Host.recording = True
        h = machine(speed, build).h
        del h.trace[:]
        h.owned, h.irql = False, 15
        check(h.call('DriverEntry', 0, 0x1234) == 0 and h.registration, 'the driver\'s entry')
        check(h.init(dump=1) == 0xc0000182, 'the driver works for a crash dump')
        seen.append([x for x in h.trace if x != 'KeGetCurrentIrql'])
    check(seen[0] == seen[1] == ['SdPortInitialize'], f'{seen}')
    return 'the registry and the memory stay untouched'


cards('a second copy for a crash dump')(crash_dump)

def decoder(_):
    """log.py finds the driver's entries in the bytes of a file and in a text, and says the same about them."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('sd_speed_log', Path(__file__).resolve().parent / 'log.py')
    log = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(log)
    p = started(3)
    for n in range(64):
        check(p.disk(False, 500 + n, 1, content(n, 1)) == 1, 'an error')
    fault(p, 'crc')
    check(p.disk(True, 9, 9) == 2, 'tries')
    raw = [data for _, data in p.h.told]
    check(len(raw) == 3, 'reports')
    lines = [log.line(x) for x in log.entries(b'\x01MSD1\0\xff'.join([b'ElfFile\0', *raw, b'MSD1']))]
    for text in ('<Binary>0000' + '</Binary>\r\n<Binary>0000'.join(x.hex().upper() for x in raw) + '</Binary>',):
        for code in ('utf-16', 'ascii'):
            check([log.line(x) for x in log.entries(text.encode(code))] == lines, 'the text says something else')
    return lines


cards('what log.py says')(decoder)

# 9. Everything at random, with errors of every kind that can be noticed.
def at_random(p, speed, seed):
    r = random.Random(seed)
    reports(p)
    uses, failed, errors = FULL[speed], 0, 0

    def trouble(**c):
        nonlocal errors
        extra = dict(late=r.choice((0, 0, 0, r.randrange(20_000)))) if c['blocks'] else {}
        if r.random() > share or c['index'] in (12, 13):
            return dict(kind='none', **extra)
        kinds = ['crc', 'end', 'timeout', 'no answer', 'refused']
        if c['index'] in DATA:
            kinds += ['hang', 'silent'] if r.random() < 0.3 else []
            kinds += ['lost'] if c['dma'] and c['reading'] else []
        errors += 1
        return dict(kind=r.choice(kinds) if c['blocks'] else 'no answer', after=r.randrange(c['blocks'] + 1) if r.random() < 0.7 else 0, bits=1 << r.choice((19, 20, 21, 23, 31)), **extra)
    share = 0
    p.h.trouble = trouble
    wanted = bytearray(p.card.data)
    for i in range(24):
        share = r.choice((0, 0.05, 0.3))
        reading, blocks = r.random() < 0.5, r.choice((1, 1, 2, 8, 8, 16, 33, r.randrange(1, 90)))
        lba, data = r.randrange(0, 4000), content((seed, i), blocks)
        done = p.disk(reading, lba, blocks, data, tries=5)
        failed += done is None
        if not reading:
            region = slice(lba * SECTOR, (lba + blocks) * SECTOR)
            wanted[region] = data if done else p.card.data[region]
        check(p.card.data == wanted, 'something else on the card has changed')
        for code, x in reports(p):
            check(code in (SLOWED_DOWN, WRITES_CHECKED) and x['use'] & ~uses == 0, 'faster again')
            uses = x['use']
    share = 0
    check(level(p) == uses, 'what the log says and what is in use')
    return dict(errors=errors, requests_given_up=failed, uses=uses)


for speed in (1, 2, 3):
    chance = group(f'at random, speed {speed}', lambda speed=speed: started(speed))
    for seed in range(16):
        chance(f'seed {seed}')(lambda p, a=(speed, seed): at_random(p, *a))

# 10. The order of accesses to memory: the CPU's data are out before the command, and the controller's are only read after a barrier.
order = group('order of memory accesses', lambda: started(3))


def barriers(p, reading, blocks):
    uc, seen = p.h.uc, []
    code = bytes(uc.mem_read(p.h.base, 0x4000))
    for at in range(0, len(code), 2):
        if code[at:at + 4] == bytes.fromhex('bff34f8f'):        # dsb sy
            uc.hook_add(m.UC_HOOK_CODE, lambda *_: seen.append('barrier'), begin=p.h.base + at, end=p.h.base + at)
    note = lambda uc, access, address, size, value, _: seen.append('out' if access == m.UC_MEM_WRITE else 'in')
    uc.hook_add(m.UC_HOOK_MEM_READ | m.UC_HOOK_MEM_WRITE, note, begin=m.BUFFER, end=m.BUFFER + m.BUFFER_BYTES - 1)
    send, done = p.h.send, p.h.end_of_data
    p.h.send = lambda *a: (seen.append('command'), send(*a))
    p.h.end_of_data = lambda: (seen.append('end'), done())
    check(p.disk(reading, 70, blocks, content('order', blocks)) == 1, 'an error')
    short = [x for i, x in enumerate(seen) if not i or seen[i - 1] != x]
    running, clean, commands = False, True, 0
    for x in short:
        if x == 'command':
            check(clean, 'data not out before the command')
            running, commands = True, commands + 1
        elif x == 'end':
            running, clean = False, False
        elif x == 'barrier':
            clean = True
        elif x == 'out':
            check(not running, 'the CPU writes while the controller works')
            clean = False
        else:
            check(not running, 'the CPU reads while the controller works')
            check(clean or 'out' in short, 'read before a barrier')
    return dict(commands=commands, order=' '.join(short))


for reading in (True, False):
    order('read' if reading else 'write, and read back')(lambda p, r=reading: barriers(p, r, 3))


# ---------------------------------------------------------------- run it

def run_case(f, p, place):
    signal.alarm(100)
    try:
        out = dict(ok=True, seen=f(p))
    except BaseException as error:                              # an assertion of a test, of the model, or the model has come to a stop
        where = traceback.extract_tb(error.__traceback__)
        out = dict(ok=False, error=f'{type(error).__name__}: {error}', where=' < '.join(f'{x.name}:{x.lineno}' for x in reversed(where) if 'unicorn' not in x.filename)[:600])
    place.write_text(json.dumps(out))


def main():
    from multiprocessing import Semaphore
    free = Semaphore(int(os.environ.get('WORKERS', 0)) or max(4, os.cpu_count() - int(os.getloadavg()[0])))     # as many as the computer has to spare
    names = [g for g in GROUPS if not ONLY or g in ONLY]
    with tempfile.TemporaryDirectory(prefix='mocha-sd-speed-test-') as tmp:
        places = {(g, c): Path(tmp) / f'{i}-{j}' for i, g in enumerate(names) for j, c in enumerate(GROUPS[g][1])}
        parents = []
        for g in names:
            make, cases = GROUPS[g]
            pid = os.fork()
            if pid:
                parents.append(pid)
                continue
            children, code = [], 0
            try:
                free.acquire()
                try:
                    p = make()
                finally:
                    free.release()
                for c, f in cases.items():
                    free.acquire()
                    child = os.fork()
                    if not child:
                        try:
                            run_case(f, p, places[g, c])
                        finally:
                            free.release()
                            os._exit(0)
                    children.append(child)
                for child in children:
                    os.waitpid(child, 0)
                used = resource.getrusage(resource.RUSAGE_CHILDREN)
                print(f'{g}: {len(cases)} situations, {used.ru_utime + used.ru_stime:.0f} s of a processor', file=sys.stderr, flush=True)
            except BaseException:
                traceback.print_exc()
                code = 1
            os._exit(code)
        for pid in parents:
            os.waitpid(pid, 0)
        result = {}
        for (g, c), place in places.items():
            result.setdefault(g, {})[c] = json.loads(place.read_text()) if place.exists() else dict(ok=False, error='did not end')
    print(json.dumps(result, indent=1))


if __name__ == '__main__':
    main()

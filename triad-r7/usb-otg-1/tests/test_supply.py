"""supply.c against its own rules, with a plug, a chip and a battery that do anything at random. Host only.

The C file is compiled as it is. A simple chip follows the orders, sometimes late, sometimes not at all, and answers wrongly now and then. After every
step the rules of supply.h are checked from what the world really is, not from what the logic says about it."""
import ctypes
from pathlib import Path
import random
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / 'src'
NOTHING, FEED, CUT, RESTORE, LOOK, LIMIT = range(6)
OFF, BEGINS, ON, ENDS = range(4)
UNKNOWN, OPEN, GROUND, OTHER = range(4)
NO_PORT, COMPUTER, CHARGER, DIVIDER = range(4)
MA = (100, 150, 500, 900, 1200, 1500, 2000, 3000)


class Look(ctypes.Structure):
    _fields_ = [('now', ctypes.c_uint), *((n, ctypes.c_ubyte) for n in ('bus', 'input', 'config', 'timer', 'status', 'id', 'pin', 'port', 'battery', 'percent')), ('kelvin10', ctypes.c_ushort)]


class State(ctypes.Structure):
    _fields_ = [('phase', ctypes.c_int), *((n, ctypes.c_ubyte) for n in ('ground', 'lost', 'id_lost', 'odd', 'tries', 'why', 'blocked', 'paused')), *((n, ctypes.c_uint) for n in ('since', 'pause', 'kicked')),
                *((n, ctypes.c_ubyte) for n in ('powered', 'looked', 'limit', 'before', 'own', 'ceiling', 'misses', 'given_up')), *((n, ctypes.c_uint) for n in ('power_since', 'power_gone', 'raised', 'seen'))]


def library(folder, source=SRC / 'supply.c'):
    out = Path(folder) / 'supply.so'
    subprocess.run(['gcc', '-std=c99', '-O1', '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror', '-I', SRC, '-o', out, source], check=True)
    c = ctypes.CDLL(str(out)); c.mocha_supply_step.restype = c.mocha_supply_end.restype = ctypes.c_int; return c


class World:
    """What is in the plug, and a chip as in the data sheet, as far as registers 0, 1, 5 and 8 go."""
    def __init__(self, r, start):
        self.r, self.now = r, start
        self.source = self.pending = None       # (kind, mA that it can give)
        self.adapter = 'none'; self.percent, self.warm, self.known = r.choice((3, 14, 15, 19, 20, 50, 100)), 2980, True
        self.input, self.config, self.timer = 0x32, r.choice((0x1b, 0x1b, 0x2a, 0x3b)), r.choice((0x9a, 0x8a, 0x8a)); self.boost_at = None; self.pin = r.random() < .2; self.dead = False
        self.fails = self.mute = 0; self.raised = None

    def status(self):
        if self.source: return {'computer': 0x44, 'wall': 0x44, 'adapter': 0x84, 'divider': 0x44}[self.source[0]]
        return 0xc0 if self.fed() else 0

    def fed(self): return self.config & 0x20 and self.pin and not self.source and self.boost_at is not None and self.now - self.boost_at >= 220 and not self.dead

    def tick(self, ms):
        self.now = (self.now + ms) & 0xffffffff
        if self.source and self.source[0] == 'wall' and MA[self.input & 7] > self.source[1]: self.pending = self.source; self.source = None; self.back = 700      # the power breaks down, and comes back
        elif self.pending:
            self.back -= ms
            if self.back <= 0: self.source, self.pending = self.pending, None; self.input = self.input & ~7 | (7 if self.source[0] == 'adapter' else 2)
        if self.config & 0x20 and self.pin and not self.source and self.boost_at is None: self.boost_at = self.now
        if not self.config & 0x20 or not self.pin or self.source: self.boost_at = None; self.dead = self.dead and bool(self.config & 0x20)

    def plug(self, source=None, adapter='none', at_once=False):
        """A hand needs more than a second from one cable to the next."""
        self.adapter = adapter
        if self.source and source and source != self.source and not at_once: self.source, self.pending, self.back = None, source, 1200; return
        if source and source != self.source: self.input = self.input & ~7 | (7 if source[0] == 'adapter' else 2)
        self.source, self.pending = source, None

    def happens(self):
        r = self.r; what = r.random()
        if what < .06: self.plug(r.choice((None, None, ('computer', 500), ('wall', r.choice((800, 1000, 1300, 2000, 3000))), ('adapter', 3000), ('divider', 2000))), r.choice(('none', 'ground', 'ground', 'ground', 'other')) if r.random() < .6 else 'none')
        elif what < .07: self.dead = True
        elif what < .075: self.fails = r.randrange(1, 9)
        elif what < .09: self.percent = max(0, min(100, self.percent + r.randrange(-9, 9)))
        elif what < .095: self.warm = r.choice((2700, 2780, 2990, 3100, 3190, 3300))
        elif what < .097: self.known = not self.known
        elif what < .102: self.mute = r.randrange(1, 6)


def rules(w, s, was, act, l, history):
    """history: the looks and acts before."""
    phase, true_id = s.phase, {'none': OPEN, 'ground': GROUND, 'other': OTHER}[w.adapter]
    power = bool(w.source); external = l.bus and (l.status & 0xc0) != 0xc0 and l.status & 0xc4
    if act == FEED:
        assert l.bus and l.id == GROUND and history[-1][0].id == GROUND, 'feeds without an adapter seen twice'
        assert not external and l.battery and l.percent >= 20 and l.pin, 'feeds against the rules'
        assert was == OFF
    if was in (BEGINS, ON):
        if l.id in (OPEN, OTHER) or external or not l.battery or l.percent < 15: assert act == CUT and phase == ENDS, 'does not end at once'
        if len(history) >= 3 and all(not h[0].bus for h in history[-2:]) and not l.bus: assert act == CUT, 'goes on with a silent charger'
        if len(history) >= 3 and all(h[0].id == UNKNOWN for h in history[-2:]) and l.id == UNKNOWN: assert act == CUT, 'goes on with a silent power chip'
    if was == ENDS:
        off = l.bus and not l.config & 0x20 and (l.status & 0xc0) != 0xc0
        assert (act, phase) == ((RESTORE, OFF) if off else (CUT, ENDS)), 'an end without proof'
    if act == LOOK: assert external and l.id != GROUND and phase == OFF, 'looks at the data lines without power, or with a device there'
    if act == LIMIT:
        assert was == OFF == phase, 'changes the limit while it feeds'
        now, to = l.input & 7, s.limit
        if to > now and external:
            assert l.port == CHARGER and l.status & 0xc4 == 0x44, 'more current from a plug that is no charger'
            assert 3 <= to <= 5 and to <= max(now + 1, 3), f'a step from {now} to {to}'
            assert l.battery and 2782 <= l.kelvin10 <= 3182, 'more current, and the battery is too warm or cold'
            assert w.raised is None or l.now - w.raised & 0xffffffff >= 3000, 'the next step comes too soon'
            w.raised = l.now


def part(seed, rounds=60, lib=None, folder=None):
    c = lib or library(folder)
    fed = raised = 0
    for n in range(rounds):
        r = random.Random((seed << 20) + n); w = World(r, r.choice((0, 5, 0xffffff00, 0xfffe0000, r.getrandbits(32)))); s = State(); c.mocha_supply_init(ctypes.byref(s)); port = NO_PORT; history = [(Look(), 0)]; fails = ons = failed_at = 0
        noisy = r.random() < .3
        for step in range(700):
            w.happens(); quiet, mute = w.fails > 0, w.mute > 0; w.fails -= quiet; w.mute -= mute; answer = r.random() > (.03 if noisy else 0) and not quiet
            idd = {'none': OPEN, 'ground': GROUND, 'other': OTHER}[w.adapter] if r.random() > (.03 if noisy else 0) and not mute and not (quiet and r.random() < .5) else UNKNOWN
            l = Look(w.now, answer, w.input, w.config, w.timer, w.status(), idd, idd != UNKNOWN, port, w.known, w.percent, w.warm)
            if not answer: l.input = l.timer = l.status = 0; l.config = 0x10
            was = s.phase; act = c.mocha_supply_step(ctypes.byref(s), ctypes.byref(l)); rules(w, s, was, act, l, history); history.append((l, act)); history = history[-4:]
            if not s.powered: port = NO_PORT
            # Failures of the chip since the adapter came, or since a minute without one.
            if idd in (OPEN, OTHER): fails = 0
            ons = ons + 1 if s.phase == ON else 0
            if ons >= 120: fails = 0
            if act == CUT and was in (BEGINS, ON) and s.why in (5, 6, 7): fails += 1; failed_at = w.now
            if act == FEED:
                fed += 1; assert fails < 3, 'tries again and again'; assert not fails or (w.now - failed_at & 0xffffffff) >= 5000, 'tries again at once'
                if r.random() > .05: w.config = w.config & ~0x31 | 0x20; w.pin = True; w.timer |= 0x10
            if act == CUT and answer and r.random() > .1: w.config = w.config & ~0x30 | 0x10
            if act == CUT and r.random() > .1: w.pin = False
            if act == RESTORE: w.pin = False
            if act == LOOK: port = NO_PORT if not w.source else {'computer': COMPUTER, 'wall': CHARGER, 'adapter': COMPUTER, 'divider': DIVIDER}[w.source[0]]
            if act == LIMIT and r.random() > .05:
                raised += s.limit > (w.input & 7); w.input = w.input & ~0x87 | s.limit
                if w.source and w.source[0] == 'computer': assert MA[s.limit] <= 500, 'too much from a computer'
            kick = c.mocha_supply_kick(ctypes.byref(s), ctypes.byref(l)) if act == NOTHING else 0
            if kick: assert l.bus and l.timer & 0x30 and (s.phase == ON or s.own), 'writes for nothing'
            w.tick(500 if s.phase != OFF or l.id == GROUND else 1000)
        # The plug becomes quiet: what has to be the case then?
        w.fails = w.mute = 0; w.dead = False; w.known, w.percent, w.warm = True, 60, 2990; w.plug(None, 'none')
        def rest(k):
            nonlocal port
            for _ in range(k):
                l = Look(w.now, 1, w.input, w.config, w.timer, w.status(), {'none': OPEN, 'ground': GROUND, 'other': OTHER}[w.adapter], 1, port, 1, w.percent, w.warm); act = c.mocha_supply_step(ctypes.byref(s), ctypes.byref(l))
                if not s.powered: port = NO_PORT
                if act == FEED: w.config = w.config & ~0x31 | 0x20; w.pin = True
                if act == CUT: w.config = w.config & ~0x30 | 0x10; w.pin = False
                if act == LOOK: port = {'computer': COMPUTER, 'wall': CHARGER}[w.source[0]]
                if act == LIMIT: w.input = w.input & ~0x87 | s.limit
                w.tick(500 if s.phase != OFF or l.id == GROUND else 1000)
        rest(20); assert s.phase == OFF and not w.config & 0x20 and not s.own, 'does not come to rest'
        w.plug(None, 'ground'); rest(12); assert w.fed() and s.phase == ON, f'no 5 V for a device: {s.phase} {s.why}'
        w.plug(); rest(3); assert not w.config & 0x20 and s.phase == OFF, '5 V without an adapter'
        rest(15); w.plug(('wall', 3000)); rest(20); assert w.input & 7 == 5, f'a charger gives {MA[w.input & 7]} mA'
        w.plug(('computer', 500), at_once=True); rest(20); assert w.input & 7 == 2, 'too much from a computer'
        w.plug(); rest(15); w.plug(('wall', 1000)); rest(60); assert w.source and w.input & 7 == 3, f'a small charger: {MA[w.input & 7]} mA, {w.source}'
    assert fed and raised, 'nothing has happened'
    return fed, raised


if __name__ == '__main__':
    import tempfile
    with tempfile.TemporaryDirectory(dir='/dev/shm') as t: print(part(int(sys.argv[1]) if len(sys.argv) > 1 else 1, 200, folder=t))

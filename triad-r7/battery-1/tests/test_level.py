"""level.c against the rules in its header, written down a second time here in another way: from the whole history of answers, without counters."""
import ctypes
from pathlib import Path
import random
import subprocess
import sys

SRC = Path(__file__).resolve().parents[1] / 'src'
ON_LINE, DISCHARGING, CHARGING = 1, 2, 4


class Reading(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ubyte) for n in ('asked', 'gauge', 'charger', 'status')] + [(n, ctypes.c_ushort) for n in ('flags', 'percent', 'mv', 'kelvin10')] + [('ma', ctypes.c_short), ('full', ctypes.c_ushort)]


class Level(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ubyte) for n in ('present', 'state', 'percent')] + [(n, ctypes.c_ushort) for n in ('mv', 'kelvin10', 'unit')] + [('ma', ctypes.c_short)] + \
               [(n, ctypes.c_ubyte) for n in ('next', 'agree', 'misses', 'charger_misses', 'input', 'input_seen', 'drain')]


def need(condition, message):
    if not condition: raise AssertionError(message)


def compile_level(out, src=SRC):
    """With checks for undefined behaviour. A function for the sizes, so that the two structures above cannot be wrong."""
    code = '#include "level.h"\n#include <stddef.h>\nunsigned level_sizes(int n) { unsigned s[] = { sizeof(MochaReading), sizeof(MochaLevel), offsetof(MochaReading, full), offsetof(MochaLevel, drain), offsetof(MochaLevel, ma) }; return s[n]; }\n'
    extra = Path(out).with_suffix('.c'); extra.write_text(code)
    subprocess.run(['gcc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Wconversion', '-Werror', '-fsanitize=undefined', '-fno-sanitize-recover=undefined', '-shared', '-fPIC', '-I', src, src / 'level.c', extra, '-o', out], check=True)
    lib = ctypes.CDLL(str(out)); lib.mocha_level_rate.restype = ctypes.c_int
    need([lib.level_sizes(n) for n in range(5)] == [ctypes.sizeof(Reading), ctypes.sizeof(Level), Reading.full.offset, Level.drain.offset, Level.ma.offset], 'the structures are others')
    return lib


class Rules:
    """What Windows has to be told after each round, found from the history."""
    def __init__(self): self.gauge, self.charger = [], []; self.present, self.percent, self.unit, self.waiting, self.input = False, None, None, [], None

    @staticmethod
    def sense(r): return bool(r.flags & 8) and r.flags != 0xffff and r.percent <= 100 and 2500 <= r.mv <= 4600

    def step(self, r):
        if r.asked: self.ask(r)
        self.charger.append((r.status if r.charger else None, self.gauge[-1:] and self.last_ma()))
        self.plug()
        good = [g for g in self.gauge]
        if not self.input & ON_LINE: self.offline = len(self.gauge); state = DISCHARGING
        else:
            # good readings since the plug came
            since = [g.ma for g in good[self.offline:] if g is not None]
            state = ON_LINE | DISCHARGING if len(since) >= 3 and all(a <= -50 for a in since[-3:]) else self.input
        return self.present, state, self.percent, self.unit
    offline = 0

    def last_ma(self): return next((g.ma for g in reversed(self.gauge) if g is not None), 0)

    def ask(self, r):
        good = r.gauge and self.sense(r); self.gauge.append(r if good else None)
        if not good:
            if r.gauge: self.waiting = []
            if len(self.gauge) >= 6 and not any(self.gauge[-6:]) and self.first_of_six(): self.present, self.waiting = False, []
            return
        p = 10 if r.percent < 10 and r.mv >= 3800 else r.percent
        if self.present and (p == self.percent or p >= 10 and abs(p - self.percent) <= 3): self.percent, self.waiting = p, []; return
        self.waiting = self.waiting + [p] if self.waiting and abs(self.waiting[-1] - p) <= 1 else [p]
        far = not self.present or abs(p - self.percent) > 3
        if len(self.waiting) >= (10 if p < 10 and far else 3):
            if not self.present: self.unit = int(r.full * .038 + .5) if 1000 <= r.full <= 10000 else 248
            self.present, self.percent, self.waiting = True, p, []

    def first_of_six(self):
        """The sixth in a row, not one after it: nothing happens then any more."""
        return len(self.gauge) == 6 or self.gauge[-7] is not None

    def plug(self):
        def meaning(s): return (ON_LINE | (CHARGING if s >> 4 & 3 in (1, 2) else 0)) if s & 4 and s >> 6 != 3 else 0
        status, _ = self.charger[-1]
        if status is None:
            silent = 0
            for s, _ in reversed(self.charger):
                if s is not None: break
                silent += 1
            if silent > 3 and abs(self.last_ma()) >= 50: self.input = ON_LINE | CHARGING if self.last_ma() > 0 else 0; self.seen = self.input
            if self.input is None: self.input = 0
            return
        now = meaning(status)
        if now == self.seen: self.input = now       # twice the same
        elif self.input is None: self.input = 0
        self.seen = now
    seen = 0


def random_day(lib, rnd, rounds=600):
    """A battery that goes up and down, with every kind of trouble in between."""
    level, rules = Level(), Rules(); lib.mocha_level_init(ctypes.byref(level)); need(bytes(level) == bytes(ctypes.sizeof(Level)), 'not empty')
    percent, ma, status, full = rnd.randrange(101), rnd.randrange(-2000, 2000), 0, rnd.choice((0, 999, 1000, 6400, 6520, 10000, 10001, 0xffff))
    trouble, events = rnd.choice((0, .02, .1, .4)), 0
    for n in range(rounds):
        if rnd.random() < .2: percent = max(0, min(100, percent + rnd.choice((-1, -1, -1, 1, -2, 2, 3, -3, 4, -4))))
        if rnd.random() < .01: percent = rnd.choice((0, 3, 9, 10, 50, 100))
        if rnd.random() < .05: ma = rnd.choice((-2000, -51, -50, -49, 0, 49, 50, 51, 1500, -32768, 32767))
        if rnd.random() < .05: status = rnd.randrange(256)
        r = Reading(asked=rnd.random() < .7, gauge=1, charger=1, status=status, flags=rnd.choice((8, 9, 0x108, 0x308, 0x109)), percent=percent, mv=rnd.choice((3799, 3800, 3400, 4350)) if percent < 13 else 3900, kelvin10=2980, ma=ma, full=full)
        if rnd.random() < trouble: r.gauge = 0
        if rnd.random() < trouble: r.charger = 0
        if rnd.random() < trouble: r.percent = rnd.choice((0, 1, 5, 101, 255, 0xffff, rnd.randrange(101)))
        if rnd.random() < trouble / 3: r.flags = rnd.choice((0, 0xffff, 0x100))
        if rnd.random() < trouble / 3: r.mv = rnd.choice((0, 2499, 2500, 4600, 4601, 0xffff))
        if rnd.random() < trouble / 20: gone = rnd.randrange(3, 12)
        else: gone = 0
        for _ in range(gone + 1):       # now and then the gauge is silent for a while
            if gone: r.gauge = 0
            if not r.asked: r.gauge = 0
            before = bytes(level); news = lib.mocha_level_step(ctypes.byref(level), ctypes.byref(r)); old = Level.from_buffer_copy(before)
            present, state, at, unit = rules.step(r); events += 1
            need(bool(level.present) == present and level.state == state, f'round {events}: present {level.present} and {present}, state {level.state} and {state}')
            if present: need((level.percent, level.unit) == (at, unit), f'round {events}: {level.percent} % of {level.unit} and {at} % of {unit}')
            need(bool(news) == (old.present != level.present or bool(level.present) and (old.percent, old.state) != (level.percent, level.state)), 'news')
            need(bool(lib.mocha_level_doubt(ctypes.byref(level))) == (bool(rules.waiting) or bool(rules.gauge) and rules.gauge[-1] is None and any(rules.gauge[-6:]) or 0 < len(rules.gauge) < 6 and not any(rules.gauge)), f'round {events}: doubt')
            if present:
                rate = lib.mocha_level_rate(ctypes.byref(level)); true = int(level.ma * level.mv / 1000)
                need(rate == (-0x80000000 if state & DISCHARGING and true > 0 or state & CHARGING and true < 0 else true), f'rate {rate}, {true}, {state}')
    return events


def main(folder, seeds, src=SRC):
    lib = compile_level(Path(folder) / 'level.so', src)
    return sum(random_day(lib, random.Random(s)) for s in seeds)


if __name__ == '__main__':
    print(main(sys.argv[1], range(int(sys.argv[2]), int(sys.argv[3]))), 'rounds agree')

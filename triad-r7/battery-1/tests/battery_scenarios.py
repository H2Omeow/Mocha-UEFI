"""What Windows has to see of the battery, tried on the linked ARM file together with battc.sys. Each function is one test, new(...) makes a driver on
fresh hardware. The slow ones take a part at a time, see PARTS."""
import importlib.util
from struct import pack, unpack

from arm_battery import *

sys.path.insert(0, str(HERE.parents[1] / 'keys-2'))      # for the scenarios of the keys, whose helpers are used in refused()

_spec = importlib.util.spec_from_file_location('mocha_battery_notes', HERE.parent / 'notes.py')
reader = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(reader)       # the tests see the record through the script that will read the card

MINUTE, HOUR = 60_000, 3_600_000
KINDS = {NOBODY: 'no answer', LOST_BUS: 'bus lost', ONES: 'all ones', WRONG: 'a wrong byte', HOLD: 'clock held for 144 ms', HANG: 'clock held for ever'}


def ask(d, code, data=b'', out=0, ms=500):
    q = d.request(code, data, out); need(d.run(ms, lambda: q.done), f'{code:#x} is not answered'); return q


def tag_now(d): q = ask(d, TAG, pack('<I', 0), 4); return unpack('<I', q.data)[0] if not q.status else None


def everything(d):
    """The four questions of the taskbar. None if one of them fails: then it shows no battery."""
    tag = tag_now(d)
    if tag is None: return None
    a = ask(d, INFORMATION, pack('<Iii', tag, 0, 0), 36); t = ask(d, INFORMATION, pack('<Iii', tag, 3, 0), 4); s = ask(d, STATUS, pack('<5I', tag, 0, 0, 0, 0), 16)
    if a.status or t.status or s.status: return None
    can, technology, chemistry, designed, full, low, warning, bias, cycles = unpack('<IB3x4s6I', a.data); state, capacity, mv, rate = unpack('<IIIi', s.data)
    return dict(tag=tag, can=can, technology=technology, chemistry=chemistry, designed=designed, full=full, low=low, warning=warning, time=unpack('<I', t.data)[0], state=state, percent=100 * capacity / full, mv=mv, rate=rate, more=(bias, cycles))


class Kernel:
    """Asks as the kernel of 15035 does: for the tag, however long it takes, then the information, the time and the status, and then for the next status that is another one. If one of them
    fails there is no battery, and it starts again."""
    def __init__(self, d): self.d, self.seen, self.acts, self.tags, self.begun = d, [], [], [], 0; d.clients.append(self); self.tag = None; self.see(None); self.ask(TAG, pack('<I', FOR_EVER), 4, self.got_tag)
    def ask(self, code, data, out, then): self.q, self.then = self.d.request(code, data, out), then
    def look(self):
        while self.q and self.q.done: q, self.q = self.q, None; self.then(q)

    def see(self, what):
        if not self.seen or self.seen[-1][1] != what: self.seen.append((self.d.now // 1000, what))

    @property
    def last(self): return self.seen[-1][1]
    def again(self): self.begun += 1; need(self.begun < 99, 'Windows finds the battery and loses it, again and again'); self.see(None); self.ask(TAG, pack('<I', FOR_EVER), 4, self.got_tag)
    def got_tag(self, q):
        if q.status == REMOVED or q.by == 'framework': self.see(None); return
        need(not q.status, f'tag: {q.status:#x}'); self.tag, = unpack('<I', q.data); self.tags.append(self.tag); self.ask(INFORMATION, pack('<Iii', self.tag, 0, 0), 36, self.got_information)

    def got_information(self, q):
        if q.status: return self.again()
        self.full, self.alert, self.warning = unpack('<3I', q.data[16:28]); self.armed = None; self.ask(INFORMATION, pack('<Iii', self.tag, 3, 0), 4, self.got_time)

    def got_time(self, q):
        if q.status: return self.again()
        self.ask(STATUS, pack('<5I', self.tag, 0, 0, 0, 0), 16, self.got_status)

    def got_status(self, q):
        if q.status: return self.again()
        state, capacity, mv, rate = unpack('<IIIi', q.data); need(100 * capacity % self.full == 0, 'not a whole percent'); self.see((100 * capacity // self.full, state)); need(self.last[0] <= 100, 'more than full')
        low = capacity < max(self.alert, self.full * 55 // 1000)
        if low and self.armed: self.acts.append((self.d.now // 1000, self.last))       # Windows shuts down
        self.armed = not low; self.ask(STATUS, pack('<5I', self.tag, FOR_EVER, state, capacity, capacity), 16, self.got_status)


def begin(new, percent=60, ma=-400, plug=(0, 0), chip=S7040, before=lambda d: None, **k):
    """The tablet after its start, with the kernel, until it knows the battery."""
    d = new(chip, **k); d.cell(percent, ma); d.charger(*plug); before(d); d.start(); w = Kernel(d); d.run(6000); return d, w


def known(d, w, what, seconds, why=''): need(d.run(1000 * seconds, lambda: w.last == what), f'{why}: {w.last} and not {what} after {seconds} s')
def quiet(d, w, seconds, why=''): n = len(w.seen); d.run(1000 * seconds); need(len(w.seen) == n, f'{why}: Windows has seen {w.seen[n - 1:]}')
def notes(d): return reader.parse(d.registry['MochaBattery'])
def words(d): return '\n'.join((*reader.tell(notes(d)), *reader.details(notes(d))))


# ---- every day ----
def first_look(new):
    """A few seconds after the start Windows knows the battery. A low one takes longer."""
    for percent in (100, 60, 10, 9, 5, 1, 0):
        for ma, plug, state in ((-700, (0, 0), DISCHARGING), (1800, (2, 2), ON_LINE | CHARGING), (400, (1, 1), ON_LINE | CHARGING), (0, (2, 3), ON_LINE), (-300, (3, 0), DISCHARGING)):
            d = new(); d.cell(percent, ma); d.charger(*plug); d.start(); w = Kernel(d); begin = d.now
            need(d.run(30_000, lambda: w.last), f'{percent} %: nothing'); took = (d.now - begin) / 1e6
            need(w.last == (percent, state) and len(w.seen) == 2, f'{percent} %, charger {plug}: {w.seen}'); need(3 < took < 6 if percent >= 10 else 15 < took < 23, f'{percent} %: after {took} s')
            e = everything(d); mv = 3400 + 9 * percent; unit = 243        # 6400 mAh, 3.8 V
            need(e == dict(tag=1, can=0x80000000, technology=1, chemistry=b'LION', designed=24800, full=24300, low=1215, warning=2430, time=0xffffffff, state=state, percent=percent, mv=mv, rate=int(ma * mv / 1000), more=(0, 0)), f'{e}')
            need(not w.acts, 'a tablet that is started with an empty battery is switched off at once'); d.power_off(); d.remove()


def every_percent(new):
    """Down to 0 and up again, a percent every 40 s: Windows sees each of them once, within 20 s, and shuts down at 5 % and only then."""
    d, w = begin(new, 100, -900); w.seen = w.seen[-1:]
    for p in range(99, -1, -1):
        d.cell(p, -900); at = d.now; known(d, w, (p, DISCHARGING), 20, 'down'); d.run(40_000 - (d.now - at) // 1000)
    need([x for _, x in w.seen] == [(p, DISCHARGING) for p in range(100, -1, -1)], f'{w.seen}'); need([x for _, x in w.acts] == [(5, DISCHARGING)], f'{w.acts}')
    d.charger(2, 2); d.cell(0, 1500); known(d, w, (0, ON_LINE | CHARGING), 6, 'plug'); w.seen = w.seen[-1:]
    for p in range(1, 101): d.cell(p, 1500, mv=3500 + 8 * p); known(d, w, (p, ON_LINE | CHARGING), 20, 'up')
    need([x for _, x in w.seen] == [(p, ON_LINE | CHARGING) for p in range(101)], f'{w.seen}'); need(d.longest < 10_000, f'a round takes {d.longest} us')


def plug(new):
    """The charger comes and goes: Windows knows within 5 s. A plug that makes contact several times is seen once."""
    d, w = begin(new)
    for kind, charge, ma, state in ((2, 2, 1500, 5), (0, 0, -400, 2), (1, 1, 300, 5), (1, 3, 0, 1), (0, 0, -400, 2), (2, 0, 0, 1), (2, 2, 1500, 5), (3, 0, -900, 2), (1, 2, 400, 5), (0, 0, -400, 2)):
        d.charger(kind, charge); d.cell(60, ma); known(d, w, (60, state), 5, f'{kind}, {charge}'); quiet(d, w, 60, 'later')
    n = len(w.seen)
    for _ in range(6): d.charger(2, 2); d.run(1500); d.charger(); d.run(700)
    d.charger(2, 2); d.cell(60, 900); d.run(20_000); need([x for _, x in w.seen[n:]] == [(60, 5)], f'contact: {w.seen[n:]}')
    d.charger(2, 0, power=False); d.cell(60, -400); known(d, w, (60, DISCHARGING), 5, 'a plug without power')
    d.charger(1, 2); d.cell(60, 400); known(d, w, (60, 5), 5); d.charger(3, 0, power=True); d.cell(60, -900); known(d, w, (60, DISCHARGING), 5, 'the tablet feeds a device')


def weak_supply(new):
    """The tablet needs more than the plug gives. Windows sees that the battery goes down although the plug is in, and the current that belongs to it."""
    d, w = begin(new, plug=(1, 2), ma=300); known(d, w, (60, 5), 1); d.cell(60, -450); known(d, w, (60, ON_LINE | DISCHARGING), 35); need(everything(d)['rate'] == int(-450 * 3940 / 1000), 'rate'); quiet(d, w, 120)
    d.cell(60, 200); known(d, w, (60, 5), 12); d.cell(60, -49); quiet(d, w, 120, 'a small current'); need(everything(d)['rate'] == -0x80000000, 'charging, and a rate out of the battery')
    d.cell(60, -400); d.run(11_000); d.charger(); known(d, w, (60, DISCHARGING), 6); d.charger(1, 2); known(d, w, (60, 5), 6); quiet(d, w, 18, 'the current before the plug'); need(everything(d)['rate'] == -0x80000000, 'the current from before the plug')


def two_programs(new):
    """The taskbar and others ask while the kernel waits. An answer is at most as old as the last round."""
    d, w = begin(new)
    for n in range(8):
        d.cell(60 - n, -400 - n); d.run(25_000); e = everything(d); need((e['percent'], e['rate']) == (60 - n, int((-400 - n) * (3940 - 9 * n) / 1000)), f'{e}'); need(e['tag'] == w.tag == 1, 'tag')
    q = [d.request(STATUS, pack('<5I', 1, 3000 + 1000 * n, DISCHARGING, 0, FOR_EVER), 16) for n in range(5)]; d.run(10_000)
    need([round((x.done - x.sent) / 1e6) for x in q] == [3, 4, 5, 6, 7] and not any(x.status for x in q), f'timeouts: {[(x.done or 0) - x.sent for x in q]}')
    q = [d.request(STATUS, pack('<5I', 1, FOR_EVER, DISCHARGING, low, high), 16) for low, high in ((0, 100 * 243), (0, 53 * 243), (52 * 243, FOR_EVER), (50 * 243, FOR_EVER))]
    d.cell(51); d.run(21_000); need([bool(x.done) for x in q] == [False, False, True, False], 'limits'); d.charger(1, 2); d.run(5000); need(all(x.done for x in q), 'plug')


# ---- requests of other kinds ----
def other_requests(new):
    d, w = begin(new)
    for tag, want in ((1, 0), (2, NO_DEVICE), (0, NO_DEVICE), (FOR_EVER, NO_DEVICE)):
        for level, out, length in ((0, 64, 36), (1, 64, 8), (2, 64, 4), (3, 64, 4), (4, 64, 14)): q = ask(d, INFORMATION, pack('<Iii', tag, level, 0), out); need((q.status, len(q.data)) == (want, 0 if want else length), f'tag {tag}, level {level}: {q.status:#x}, {len(q.data)}')
        q = ask(d, STATUS, pack('<5I', tag, 0, 0, 0, 0), 16); need(q.status == want, f'status of {tag}: {q.status:#x}')
    need(ask(d, INFORMATION, pack('<Iii', 1, 4, 0), 64).data.decode('utf-16le') == 'Mi Pad\0', 'name'); need(unpack('<II', ask(d, INFORMATION, pack('<Iii', 1, 1, 0), 32).data) == (243, 24300), 'scale')
    need(unpack('<I', ask(d, INFORMATION, pack('<Iii', 1, 2, 0), 4).data) == (2981,), 'temperature')
    for level in (5, 6, 7, 8, 9, 100, -1): need(ask(d, INFORMATION, pack('<Iii', 1, level, 0), 64).status >> 31, f'level {level}')
    for level, length in ((0, 36), (1, 8), (2, 4), (3, 4), (4, 14)):
        for out in {0, 1, length // 2, length - 1}: need(ask(d, INFORMATION, pack('<Iii', 1, level, 0), out).status == 0xc0000023, f'level {level} into {out} bytes')
    for code, data, out in ((TAG, b'', 3), (TAG, b'ab', 4), (INFORMATION, b'', 36), (INFORMATION, bytes(11), 36), (STATUS, bytes(20), 15), (STATUS, bytes(4), 16)): need(ask(d, code, data, out).status == 0xc0000206, f'{code:#x} with wrong sizes')
    for what, more in ((0, 4), (1, 0), (2, 0), (3, 4), (4, 16)): need(ask(d, SET, pack('<Ii', 1, what) + bytes(more), 0).status >> 31, f'setting {what}')
    need(ask(d, 0x454004, b'', 64).status == 0xc0000002, 'meter'); q = ask(d, 0x45400c, b'', 8); need(q.status == 0 and len(q.data) == 8, 'meter')
    for code in (0x222000, 0x294050, 0x29c000, 0x450000, 0x45e000, 0x2a4040, 0x294041, 0xb0191): q = ask(d, code, bytes(16), 64); need((q.status, q.by) == (INVALID, 'framework'), f'{code:#x}: {q.status:#x} by {q.by}')
    stats = next(int(x, 16) for x in re.findall(r'define\s+IOCTL_MOCHA_GET_STATS\s+(0x[0-9a-fA-F]+)', (ROOT / 'touch/vhf/diagnostics.h').read_text()) or ['0x22a000']); q = ask(d, stats, b'', 1024); need(q.by == 'driver' and not q.status and q.data, f'the touch screen: {q.status:#x}')
    tags, status = d.request(TAG, pack('<I', FOR_EVER), 4), d.request(STATUS, pack('<5I', 1, FOR_EVER, DISCHARGING, 0, FOR_EVER), 16); d.run(3000); need(tags.done and not status.done, 'how?')
    d.cancel(status); d.run(100); need(status.done and status.status == CANCELLED, f'cancelled: {status.status}'); need(w.last == (60, DISCHARGING) and set(w.tags) == {1}, f'{w.seen}')      # a wrong tag makes battc.sys ask everybody to begin again


def no_battery_yet(new):
    """A question for the tag waits as long as it says, and can be cancelled."""
    d = new(battery=False).start(); d.run(3000); need(tag_now(d) is None, 'a tag'); q = d.request(TAG, pack('<I', 7000), 4); r = d.request(TAG, pack('<I', FOR_EVER), 4); s = d.request(TAG, pack('<I', FOR_EVER), 4)
    d.run(20_000); need(q.done and 6.9e6 < q.done - q.sent < 8.2e6 and q.status == NO_DEVICE and not r.done, f'{q.status} after {(q.done or 0) - q.sent} us'); d.cancel(s); d.run(100); need(s.status == CANCELLED and not r.done, 'cancelled')
    d.cell(33); d.charger(); d.run(16_000); need(r.done and r.data == pack('<I', 1), 'the battery is not told')


# ---- trouble on the bus ----
def one_message_is_lost(new):
    """Any one message, in every way: Windows sees nothing of it. The answer that is wrong by chance may be off by three percent, until the next."""
    for kind, name in KINDS.items():
        for chip in (GAUGE, CHARGER):
            d, w = begin(new); need(w.last == (60, DISCHARGING), 'start'); d.longest = tries = 0
            for skip in range(5 if chip == GAUGE else 2):
                for dice in range(4 if kind == WRONG else 1):
                    d.m.bus2_noise(1 + 2 * dice, 0, 0); d.trouble(chip, 1, kind, skip); n = len(w.seen); d.run(45_000); tries += 1
                    seen = [x for _, x in w.seen[n:]]; need(all(x and x[1] == DISCHARGING and abs(x[0] - 60) <= (3 if kind == WRONG else 0) for x in seen), f'{name}, message {skip} of chip {chip}: {seen}'); need(w.last == (60, DISCHARGING) and not w.acts, f'{name}: {w.last}')
            need(d.longest < 260_000, f'{name}: {d.longest} us'); d.run(12_000); failures = notes(d)['gauge_failures' if chip == GAUGE else 'charger_failures']; need(failures >= tries if kind in (NOBODY, LOST_BUS, HANG) else not failures, f'{name}: {failures} failures in the notes')


def near_the_end(new, percents=(6, 7, 8, 9, 10, 12)):
    """The same when the battery is nearly empty. Windows would shut down at once if one wrong answer came through. A wrong voltage may show 10 % for a moment."""
    for percent in percents:
        d, w = begin(new, percent); known(d, w, (percent, DISCHARGING), 20, 'start')
        for kind, name in KINDS.items():
            for skip in range(5):
                for n in range(4 if kind == WRONG else 1):
                    d.m.bus2_noise(1 + 2 * (skip + 5 * n), 0, 0); d.trouble(GAUGE, 1 + n % 2, kind, skip); d.run(31_000)
                    need(not w.acts and w.last == (percent, DISCHARGING), f'{percent} %, {name}, message {skip}: {w.seen[-4:]}, {w.acts}')
        for wrong in range(max(percent - 6, 0), 6):         # once or twice the same wrong level, below the critical one
            for times in (1, 2):
                before = d.m.bus2_messages(GAUGE); d.gauge(percent=wrong, mv=3400); need(d.run(15_000, lambda: d.m.bus2_messages(GAUGE) >= before + 5 * times), 'not asked'); d.cell(percent); d.run(20_000)
                need(not w.acts and w.last == (percent, DISCHARGING), f'{percent} %, {times} times {wrong} %: {w.seen[-4:]}, {w.acts}')
        need(all(x is None or x[0] == percent or x[0] >= 10 and abs(x[0] - percent) <= 3 for _, x in w.seen), f'{percent} %: {w.seen}')


def gauge_starts_again(new):
    """It says 0 % for up to 18 s, or something else that is far away. Windows must not shut down."""
    for percent, mv in ((0, 3750), (0, 3950), (3, 3600), (7, 3799)):
        for seconds in (1, 3, 7, 12, 17):
            d, w = begin(new, 45); d.cell(percent, 0, mv=mv, flags=0x108); d.run(1000 * seconds); d.cell(45); d.run(20_000)
            if mv < 3800: need([x for _, x in w.seen] == [None, (45, DISCHARGING)], f'{percent} % for {seconds} s: {w.seen}')
            need(not w.acts and w.last == (45, DISCHARGING), f'{percent} %, {mv} mV: {w.seen}')
    d, w = begin(new, 45); d.cell(0, 0, mv=3850); d.run(5 * MINUTE); need(w.last == (10, DISCHARGING) and not w.acts, f'0 % and 3850 mV: {w.seen}')     # that is no empty cell
    d.cell(4, -400, mv=3500); known(d, w, (4, DISCHARGING), 32, 'really empty'); need(len(w.acts) == 1, 'then it has to shut down')


def nonsense(new):
    """Answers that no battery gives."""
    for wrong in (dict(percent=101), dict(percent=0xffff), dict(flags=0), dict(flags=0xffff), dict(flags=0x100), dict(mv=2499), dict(mv=4601), dict(mv=0)):
        d, w = begin(new, 45); d.cell(45); d.gauge(**wrong); d.run(9000); need(w.last == (45, DISCHARGING), f'{wrong}: {w.seen}'); known(d, w, None, 14, f'{wrong}'); quiet(d, w, 60)
        d.cell(45); known(d, w, (45, DISCHARGING), 18, 'again'); need(w.tags == [1, 2] and not w.acts, f'{w.tags}'); d.run(11_000); need(notes(d)['nonsense'] >= 6 and notes(d)['batteries'] == 2, 'notes')
    d = new(); d.cell(45); d.gauge(flags=0); d.charger(); d.start(); d.run(MINUTE); need(everything(d) is None and tag_now(d) is None, 'a battery that is not there')


def chips_are_silent(new):
    for kind in (NOBODY, LOST_BUS, HANG):
        d, w = begin(new, 45, 500, (1, 2)); need(w.last == (45, 5), 'start'); d.run(100); d.stalled = 0; d.trouble(GAUGE, 10**6, kind); d.trouble(CHARGER, 10**6, kind)
        d.run(5000); need(d.stalled < 3000, f'{KINDS[kind]}: a processor is busy for {d.stalled} us')
        known(d, w, None, 25, KINDS[kind]); need(d.now // 1000 - w.seen[-2][0] > 10_000, 'too early'); before, rounds, d.longest, d.stalled = d.m.bus2_messages(GAUGE) + d.m.bus2_messages(CHARGER), d.rounds, 0, 0; quiet(d, w, 600)
        need(d.m.bus2_messages(GAUGE) + d.m.bus2_messages(CHARGER) - before < 380 and d.longest < 220_000 and d.stalled < 3000, f'{KINDS[kind]}: busy with it, {d.longest} and {d.stalled} us'); need(d.rounds - rounds > 240, 'given up')
        d.trouble(GAUGE, 0, 0); d.trouble(CHARGER, 0, 0); known(d, w, (45, 5), 20, 'again'); need(w.tags == [1, 2], 'the same tag for another battery'); d.power_off(); d.remove()
        d, w = begin(new, 45, 500, (1, 2)); d.trouble(CHARGER, 10**6, kind)       # the charger alone
        if kind == HANG: known(d, w, None, 80, 'a dead bus'); continue
        quiet(d, w, 60, 'charger'); d.cell(45, -300); known(d, w, (45, DISCHARGING), 12, 'charger away: the current decides'); d.cell(45, 20); quiet(d, w, 60, 'a small current'); d.cell(45, 700); known(d, w, (45, 5), 12, 'the current decides'); d.cell(45, 0); quiet(d, w, 60, 'no current')
        d.trouble(CHARGER, 0, 0); d.charger(); known(d, w, (45, DISCHARGING), 6, 'charger again')
        d = new(); d.trouble(CHARGER, 10**6, kind); d.cell(45, 900); d.start(); w = Kernel(d); known(d, w, (45, 5), 14, 'never a charger')


def slow_gauge(new):
    """It holds the clock: 4 ms in every message, and now and then 144 ms. That is allowed and no failure."""
    d, w = begin(new, before=lambda d: d.m.bus2_stretch(4000)); need(w.last == (60, DISCHARGING), '4 ms'); quiet(d, w, 60); d.m.bus2_stretch(144_000); quiet(d, w, 60); d.cell(59); known(d, w, (59, DISCHARGING), 12); d.run(11_000)
    n = notes(d); need(not n['gauge_failures'] and not n['charger_failures'] and d.longest < 900_000, f"{n['gauge_failures']}, {d.longest} us"); d.m.bus2_stretch(250_000); known(d, w, None, 60, '250 ms are too many')
    d.m.bus2_stretch(0); known(d, w, (59, DISCHARGING), 22, 'again')


def noisy_bus(new, seeds=range(6)):
    """One message in twenty fails, in any way, for an hour and a half. Windows sees no jump, no shutdown, and at most a battery that is away for a moment."""
    out = {}
    for seed in seeds:
        d, w = begin(new, 80, seed=None); d.m.bus2_noise(2 * seed + 1, 50, 0x7e); percent = 80; gone = 0; w.seen = w.seen[-1:]
        for n in range(90):
            if n % 6 == 5: percent -= 1; d.cell(percent)
            d.run(MINUTE); need(w.last is None or abs(w.last[0] - percent) <= 4 and w.last[1] == DISCHARGING, f'{w.last} at {percent} %')
        need(not w.acts, f'{w.acts}'); gone = sum(x is None for _, x in w.seen); need(gone <= 1, f'gone {gone} times'); need(len(w.seen) < 90, f'{len(w.seen)} changes'); n = notes(d); out[seed] = (len(w.seen), n['gauge_failures'], n['nonsense'], d.battery_writes); need(n['gauge_failures'] > 50, 'no noise?')
    return out


def as_the_firmware_leaves_it(new):
    """Clock, reset, pins and lines in every state. The notes say how it was."""
    for clock, reset in ((0, 1), (0, 0), (1, 1), (1, 0)):
        for pins in ((0x20, 0x20), (0x3f, 0x10), (0x120, 0x33)):
            for mode in (0, 0x60, 0xff):
                d = new(); d.m.bus2_left(clock, reset, 0x40000007, *pins, mode); d.start(); w = Kernel(d); known(d, w, (60, DISCHARGING), 6, f'{clock} {reset} {pins} {mode}'); n = notes(d)
                need(n['found'] == (*pins, mode, 4 | reset << 1 | clock, 0x40000007, 0) and d.m.bus2_connected(), f"{n['found']}")


def busy_processor(new):
    """Windows takes the processor away again and again, also in the middle of a message. No failure."""
    for every, us in ((7, 30_000), (13, 250_000), (40, 1_000_000), (97, 300_000)):
        d = new(); d.battery_preempt = every, us; d.start(); w = Kernel(d); known(d, w, (60, DISCHARGING), 60, f'{every}'); d.run(MINUTE); d.cell(59); known(d, w, (59, DISCHARGING), 60); n = notes(d); need(not n['gauge_failures'] and not n['charger_failures'], f"every {every}: {n['gauge_failures']} {n['charger_failures']}")


# ---- the life of the device ----
def stop_and_start(new):
    """Windows stops the device and starts it again, with questions waiting. After that the battery is a new one."""
    d, w = begin(new, 50)
    for n in range(3):
        d.power_off(); need(d.battery_due is None, 'the timer runs on'); before = d.m.bus2_messages(GAUGE); d.run(MINUTE); need(d.m.bus2_messages(GAUGE) == before, 'the bus is used'); need(everything(d)['percent'] == 50 - n, 'the last answer')
        d.cell(49 - n); d.power_on(); known(d, w, (49 - n, DISCHARGING), 7, 'again'); need(w.tags == list(range(1, n + 3)), f'{w.tags}')
    d.power_off(); d.remove(); need(w.last is None, 'gone')


def timer_is_due_while_it_stops(new):
    """The round begins, finds that the device stops, and must not start the timer again."""
    d, w = begin(new, 50); d.due_at_stop, rounds, messages = True, d.rounds, d.m.bus2_messages(CHARGER); d.power_off(); need(d.rounds == rounds + 1 and d.m.bus2_messages(CHARGER) == messages, f'{d.rounds - rounds} rounds, {d.m.bus2_messages(CHARGER) - messages} messages')
    d.due_at_stop = False; d.run(MINUTE); d.power_on(); known(d, w, (50, DISCHARGING), 7, 'again'); d.power_off(); d.remove()


def taken_away(new):
    """The device goes for good, at any moment of a round. Questions that wait are answered, nothing is left, and a new device works."""
    for ms, into in ((0, None), (300, None), (600, None), (9000, None), *((ms, into) for ms in (0, 4300, 9000) for into in (0, 2, 5, 9, 13, 17))):       # into: so many ms into the next round, with a gauge that holds the clock for 3 ms
        d = new(); d.m.bus2_stretch(0 if into is None else 3000); d.start(); w = Kernel(d); d.run(ms)
        if into is not None: need(d.run(3000, lambda: any(t.name == 'round' for t in d.threads)), 'no round'); d.run(into)
        extra = [d.request(TAG, pack('<I', FOR_EVER), 4), d.request(STATUS, pack('<5I', 1, FOR_EVER, DISCHARGING, 0, FOR_EVER), 16)]; d.run(.1)
        need(into is None or any(t.name == 'round' for t in d.threads), f'{ms} ms, {into}: not in the middle'); d.power_off(); d.remove(); need(all(q.done for q in extra) and w.last is None and not w.q, f'{ms} ms, {into}')
        q = d.request(TAG, pack('<I', 0), 4); d.run(1); need(q.by == 'framework', 'a question after the end')


def refused(new):
    """Whatever Windows refuses for the battery: the touch screen and the keys work, and there is no battery."""
    # Not 'interface 1': there battc.sys itself (0x60e0) looks at one notification and gives back another that does not exist.
    from scenarios import touches, button, LOUDER, UP
    for what in ('battery spin', 'battery wait 0', 'battery wait 1', 'battery timer', 'battery map 0', 'battery map 1', 'battery map 2', 'battery map 3', 'interface 0', 'notification', 'pool 0', 'pool 1', 'work item'):
        d = new(refuse=[what]).start(); d.tick(5); touches(d); button(d, LOUDER); need(d.take(1) == [bytes([2, UP]), bytes([2, 0])], 'keys'); w = Kernel(d); d.run(20_000); need(w.last is None and tag_now(d) is None, f'{what}: {w.last}')
        if what.startswith('battery') and 'map' not in what: need('MochaBattery' not in d.registry and not d.interfaces and not d.rounds, what)
        else:
            need(bool(d.rounds) == ('map' not in what), f'{what}: {d.rounds} rounds'); n = notes(d); need((n['open_status'], n['class_status']) == ((0xc000009a, 0) if 'map' in what else (0, 0xc000009a)), f"{what}: {n['open_status']:#x} {n['class_status']:#x}"); need(('没有启用' in words(d)) == ('map' in what) and '0xc000009a' in words(d), words(d))
        d.power_off(); d.remove()
    d = new(refuse=['registry']).start(); w = Kernel(d); known(d, w, (60, DISCHARGING), 6, 'without the registry')


def threads(new, seeds=range(25)):
    """All threads change at random at every call into the kernel, while the plug, the level, the bus, the requests and the device itself change at random too."""
    for seed in seeds:
        rnd = random.Random(seed); d = new(seed=seed); d.start(); w = Kernel(d); waiting = []; percent = 60
        for n in range(40):
            what = rnd.randrange(12)
            if what < 3: percent = max(20, percent - 1); d.cell(percent, rnd.choice((-300, 500)))
            elif what == 3: d.charger(rnd.choice((0, 1, 2)), rnd.randrange(4))
            elif what == 4: d.trouble(rnd.randrange(2), rnd.randrange(1, 9), rnd.randrange(1, 7))
            elif what < 8:
                tag = rnd.choice((d.m.bus2_messages(0) and w.tag or 0, 1, 2, 77))
                waiting.append(d.request(*rnd.choice(((TAG, pack('<I', rnd.choice((0, 900, FOR_EVER))), 4), (INFORMATION, pack('<Iii', tag, rnd.randrange(7), 0), 64), (STATUS, pack('<5I', tag, rnd.choice((0, 700, FOR_EVER)), rnd.randrange(8), 0, FOR_EVER), 16)))))
            elif what == 8 and waiting: q = rnd.choice(waiting); d.cancel(q) if 'cancel' not in d.locks or not d.locks['cancel'].owner else None
            elif what == 9:
                if rnd.random() < .7: d.run(2500, lambda: any(t.name == 'round' for t in d.threads)); d.run(rnd.randrange(6))       # in the middle of a round
                d.power_off(); d.run(rnd.randrange(3000)); d.power_on()
            d.run(rnd.choice((1, 3, 40, 700, 5000)))
        for chip in (GAUGE, CHARGER): d.trouble(chip, 0, 0)
        d.charger(2, 2); d.cell(percent, 900); known(d, w, (percent, 5), 40, f'seed {seed}'); need(not w.acts, f'{w.acts}')
        waiting += [d.request(TAG, pack('<I', FOR_EVER), 4), d.request(STATUS, pack('<5I', w.tag, FOR_EVER, 5, 0, FOR_EVER), 16)]; d.power_off(); d.remove(); need(all(q.done for q in waiting), f'seed {seed}: a request is lost')


# ---- what stays on the card ----
def notes_are_rare(new):
    """A write for what is new and one every ten minutes, never two within ten seconds."""
    d, w = begin(new, 100); times = []; writes = d.battery_writes; need(writes >= 1, 'the first notes')
    for n in range(100):
        d.cell(100 - n if n < 90 else 10, -300)
        for _ in range(4):
            before = d.battery_writes; d.run(15_000); times.append(d.battery_writes - before)
    need(max(times) <= 2, f'{max(times)} in 15 s'); need(80 < d.battery_writes < 150, f'{d.battery_writes} writes in 100 minutes')


def notes_are_rare_with_trouble(new):
    """A silent gauge, and one that never says the same twice."""
    d, w = begin(new, 50); d.trouble(GAUGE, 10**9, NOBODY); d.run(MINUTE); need(w.last is None, 'still there'); lines, writes = notes(d)['count'], d.battery_writes; d.run(HOUR); d.power_off()
    need(notes(d)['count'] - lines <= 7 and d.battery_writes - writes <= 8, f"{notes(d)['count'] - lines} lines and {d.battery_writes - writes} writes in an hour")
    d, w = begin(new, 50); d.run(12_000); writes = d.battery_writes
    for n in range(300): d.cell(20 + n % 2 * 10); d.run(2000)
    need(w.last == (50, DISCHARGING), f'{w.last}'); need(notes(d)['count'] > 250 and d.battery_writes - writes <= 61, f"{notes(d)['count']} lines and {d.battery_writes - writes} writes in ten minutes")


def notes_in_words(new):
    d, w = begin(new, 45, 800, (1, 2)); d.run(9000); text = words(d)
    for t in ('Windows 的电池接口: 登记好了', '最后报给 Windows 的: 45%，接着电源，在充', '电池出现过 1 次；当时剩 2880 mAh，充满是 6400 mAh，出厂 6520 mAh；每 1% 按 243 mWh 报', '电量芯片: 问了', '充电芯片: 问了', '细节: 固件留下的 I2C2: 时钟关、在复位', '型号字节 0x23',
              '0:00:00 电量芯片说 45%（3805 mV，+800 mA，25.0°C，标志 0x108）；充电芯片 0x64: 电脑 USB 口，有电，正在充；报给 Windows: 没有电池，已有 1 次一致（在等读数一致）', '报给 Windows: 45%，接着电源，在充（报给 Windows 的变了）'): need(t in text, f'{t!r} is not in\n{text}')
    d.charger(); d.cell(45, -500); d.run(20_000); need('最后报给 Windows 的: 45%，用电池' in words(d), words(d)); d.trouble(GAUGE, 10**6, NOBODY); d.run(40_000); text = words(d)
    for t in ('最后报给 Windows 的: 没有电池', '芯片没有应答（0xc000000e）', '（报给 Windows 的变了）', '（电量芯片没答）'): need(t in text, f'{t!r} is not in\n{text}')
    d.trouble(GAUGE, 0, 0); d.gauge(percent=250); d.run(11 * MINUTE); need('答得不像话: ' in words(d), words(d)); d.cell(44)
    for n in range(60): d.run(11_000); d.cell(44 - n % 2)
    n = notes(d); need(n['count'] > 50 and n['lost'] == n['count'] - 40 and len(n['lines']) == 40, f"{n['count']}"); seconds = [l['second'] for l in n['lines']]; need(seconds == sorted(seconds) and seconds[0] == 0 and seconds[-1] > 700, f'{seconds}'); need('……' in words(d), 'the gap')
    d.run(12 * MINUTE); a = notes(d); need('定时记一笔' in words(d), words(d)); d.power_off(); b = notes(d); need(b['rounds'] > a['rounds'], 'the last notes'); d.power_on(); d.run(9000); need(notes(d)['lines'], 'after the next start')


def small_and_quick(new):
    """The stack of the threads, the length of a round, the traffic on the bus."""
    d, w = begin(new, 50); d.run(HOUR); hour = d.m.bus2_messages(GAUGE), d.m.bus2_messages(CHARGER); need(hour[0] < 1900 and hour[1] < 1850, f'{hour} messages in an hour'); need(d.longest < 7000 and d.stalled < 6000, f'{d.longest} and {d.stalled} us'); need(d.deepest < 1200, f'{d.deepest} bytes of stack')
    return dict(round_us=d.longest, busy_us=d.stalled, stack_bytes=d.deepest, messages_per_hour=hour, writes_per_hour=d.battery_writes)


PARTS = {near_the_end: [(6, 7), (8, 9), (10, 12)], noisy_bus: [[n] for n in range(6)], threads: [range(n, n + 18) for n in range(0, 144, 18)]}
TESTS = [v for v in list(globals().values()) if hasattr(v, '__code__') and v.__module__ == __name__ and v.__code__.co_varnames[:1] == ('new',) and v is not begin]

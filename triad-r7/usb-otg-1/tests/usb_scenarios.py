"""What has to happen at the plug, tried on the linked ARM file with the battery and battc.sys beside it. Each function is one test, new(...) makes a
driver on fresh hardware. plug.c refuses by itself: 5 V without an adapter or against another power, more than 0.5 A of a computer, a changed voltage
or battery current, I2C5 without the lock, a register of a USB controller without a clock."""
import importlib.util

from arm_usb import *

_spec = importlib.util.spec_from_file_location('mocha_usb_notes', HERE.parent / 'notes.py')
reader = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(reader)
MINUTE, HOUR = 60_000, 3_600_000
KINDS = {NOBODY: 'no answer', LOST_BUS: 'bus lost', HANG: 'clock held for ever'}
FIRST = dict(input=0x30, config=0x1b, watch=0x8a, pin=0x8202)


def begin(new, percent=60, ma=-400, before=lambda d: None, ms=9000, **k):
    d = new(**k); d.cell(percent, ma); before(d); d.start(); d.run(ms); return d


def soon(d, seconds, what, why): need(d.run(1000 * seconds, what), f'{why}: not after {seconds} s; {state(d)}')
def state(d): return f'5 V {d.fed}, registers {d.it(LIMIT):#x} {d.it(MODE):#x} {d.it(WATCH):#x}, pin {d.it(PIN):#x}'
def as_before(d, limit=None, **first):
    f = {**FIRST, **first}; have = dict(input=d.it(LIMIT), config=d.it(MODE), watch=d.it(WATCH), pin=d.it(PIN)); need(not d.fed and have == f, f'{have} and not {f}')
def notes(d): return reader.parse(d.registry['MochaUsb'])
def words(d): return '\n'.join((*reader.tell(notes(d)), *reader.details(notes(d))))
def end(d): d.power_off(); d.remove()


# ---- 5 V for a device ----
def nothing_in_the_plug(new):
    """Twenty minutes with an empty plug: nothing is written but the switch of the ID contact, and little is asked."""
    d = begin(new); need(d.usb_longest < 11_000 and d.usb_stalled < 10_000, f'the first round: {d.usb_longest} and {d.usb_stalled} us'); first, d.usb_longest, d.usb_stalled = d.usb_longest, 0, 0; d.run(HOUR // 3); need(d.it(CHARGER_WRITES) == 0 and d.it(CHIP_WRITES) == 1 and not d.it(LOOKS), f'{d.it(CHARGER_WRITES)} and {d.it(CHIP_WRITES)} writes'); as_before(d); need(d.it(SENSE) == 0x14, 'ID')
    need(d.it(CHIP_MESSAGES) < 2500 and d.usb_longest < 1100 and d.usb_stalled < 1000, f'{d.it(CHIP_MESSAGES)} messages, {d.usb_longest} and {d.usb_stalled} us'); need(d.usb_writes < 4, f'{d.usb_writes} notes'); need(d.deepest < 1200, f'{d.deepest} bytes of stack')
    end(d); need(d.it(SENSE) == 0, 'the ID contact is not as it was'); need('没在供电；原因: 没有转接头' in words(d) and '转接头（ID 接地）' not in words(d), words(d)); return dict(first_round_us=first, round_us=d.usb_longest, busy_us=d.usb_stalled, stack_bytes=d.deepest)


BEFORE = (0x8a, 0x8202, 0x1b), (0x9a, 0x8202, 0x1b), (0xba, 0x0202, 0x1a), (0x8a, 0x8282, 0x1b), (0x9a, 0x0282, 0x1b)       # register 5 of the charger, the pin, register 1
def adapter(new, parts=range(5)):
    """5 V within three seconds, for as long as the adapter is there, and none half a second after it. Then everything is as before."""
    for part in parts:
        watch, pin, config = BEFORE[part]; minutes = 10 if part < 2 else 2
        def before(d): d.m.plug_register(5, watch); d.m.plug_register(1, config); d.m.plug_chip(0x81, pin >> 8); d.m.plug_chip(0x82, pin & 255)
        d = begin(new, before=before); d.adapter(GROUND); soon(d, 3, lambda: d.fed, 'adapter'); need(d.it(MODE) & 0x31 == 0x20, state(d)); need(d.it(WATCH) & 0x30, 'without its watch'); d.m.plug_load(450); d.run(minutes * MINUTE)
        need(d.fed and not d.it(BITTEN) and d.it(BOOSTS) == 1, f'does not last: {state(d)}'); d.adapter(OPEN); soon(d, 1, lambda: not d.fed, 'adapter out'); d.run(3000); as_before(d, watch=watch, pin=pin, config=config)
        d.adapter(GROUND); soon(d, 3, lambda: d.fed, 'the second time'); d.run(5000); d.adapter(OPEN); d.run(3000); as_before(d, watch=watch, pin=pin, config=config); end(d); need(notes(d)['feeds'] == 2 and 60 * minutes + 4 < notes(d)['fed_s'] < 60 * minutes + 12, words(d)); need('正在供 5V' in words(d), words(d))


def adapter_at_the_start(new):
    d = new(); d.cell(60); d.adapter(GROUND); d.start(); soon(d, 12, lambda: d.fed, 'adapter at the start'); d.power_off(); as_before(d); need(d.it(SENSE) == 0, 'ID'); d.remove()


def loose_contact(new):
    d = begin(new)
    for n in range(12): d.adapter(GROUND if n % 2 else OPEN); d.run(300 + 70 * n)
    d.adapter(GROUND); soon(d, 4, lambda: d.fed, 'contact'); d.adapter(OTHER); soon(d, 1, lambda: not d.fed, 'another adapter'); d.run(20_000); need(not d.fed, 'another adapter'); as_before(d); end(d)


def battery_is_low(new):
    """None below 20 %, and it ends below 15 %. None while the battery is unknown."""
    d = begin(new, 19); d.adapter(GROUND); d.run(MINUTE); need(not d.fed and not d.it(CHARGER_WRITES), 'at 19 %'); d.cell(20); soon(d, 15, lambda: d.fed, 'at 20 %'); d.cell(15); d.run(MINUTE); need(d.fed, 'at 15 %'); d.cell(14); soon(d, 15, lambda: not d.fed, 'at 14 %')
    need('电量太低' in words(d) or d.run(11_000) or '电量太低' in words(d), words(d)); d.cell(18); d.run(MINUTE); need(not d.fed, 'at 18 % again'); as_before(d); d.cell(25); soon(d, 15, lambda: d.fed, 'at 25 %'); d.trouble(GAUGE, 10**6, NOBODY); soon(d, 80, lambda: not d.fed, 'no gauge'); as_before(d) if d.run(2000) is None else None; end(d)


def overload(new):
    """The device takes too much: the chip gives up. Three tries, then none until the adapter was out."""
    d = begin(new); d.m.plug_load(900); d.adapter(GROUND); d.run(2 * MINUTE); need(d.it(BOOSTS) == 3 and not d.fed, f'{d.it(BOOSTS)} tries'); as_before(d); need('故障寄存器 0x40' in words(d) and '已失败 3 次' in words(d), words(d)); d.m.plug_load(100); d.run(MINUTE); need(d.it(BOOSTS) == 3, 'again')
    d.adapter(OPEN); d.run(3000); d.adapter(GROUND); soon(d, 4, lambda: d.fed, 'another device'); 
    for n in range(4): d.run(62_000); d.m.plug_load(2000); d.run(100); d.m.plug_load(100); need(not d.fed, 'model'); soon(d, 9, lambda: d.fed, f'after moment {n + 1} of too much, a minute after the last one')
    end(d); as_before(d)


def no_volts(new):
    """The order is taken, and nothing comes: gpio7 is not the pin that the chip needs, or the chip is broken."""
    d = begin(new); d.m.plug_load(0xffffffff - 5); d.adapter(GROUND); d.run(MINUTE); need(not d.fed, 'model'); as_before(d); n = notes(d); need(n['feeds'] == 3 and any(l['why'] in (6, 7) for l in n['lines']), words(d)); end(d)


# ---- power in the plug ----
def wall_charger(new, watches=(0x8a, 0x9a)):
    """In steps to 1.5 A, a step every three seconds, for as long as the cable is there. Then the register is as it was."""
    for watch in watches:
        d = begin(new, before=lambda d: d.m.plug_register(5, watch)); d.power(WALL, 2000); seen = []
        for _ in range(400): d.run(100); seen += [d.limit] if not seen or seen[-1] != d.limit else []
        need(seen in ([0, 3, 4, 5], [3, 4, 5]), f'{seen}'); d.run(20 * MINUTE); need(d.limit == 5 and d.it(COLLAPSES) == 0 and d.it(BITTEN) == 0 and d.it(LOOKS) == 1, f'{state(d)}'); need(d.it(DETECT) == 1, 'the detection is still on')
        d.power(); d.run(4000); need(d.limit == 0 and not d.fed, state(d)); need('认出: 充电器' in words(d) and '最多取 1500 mA' in words(d), words(d)); end(d); need(d.it(WATCH) == watch and d.it(MODE) == 0x1b, state(d))


def small_chargers(new, which=range(4)):
    """The voltage breaks down after one step too many: one step back, and no more tries with this charger."""
    for n in which:
        ma, step = ((600, 0), (1000, 3), (1300, 4), (1500, 5))[n]; d = begin(new); d.power(WALL, ma); d.run(MINUTE); falls = d.it(COLLAPSES); d.run(5 * MINUTE); need(d.limit == step and falls == d.it(COLLAPSES) <= 1, f'{ma} mA: {state(d)}, {falls} and {d.it(COLLAPSES)} times')
        d.power(); d.run(15_000); d.power(WALL, 2000); d.run(MINUTE); need(d.limit == 5, f'another charger after that of {ma} mA: {state(d)}'); end(d)


def computers_and_others(new, sources=(COMPUTER, ADAPTER, DIVIDER)):
    """Whatever is not certainly a charger stays at what the chip has chosen."""
    for source in sources:
        ma = {COMPUTER: 500, ADAPTER: 3000, DIVIDER: 2000}[source]
        for pin in (0x8202, 0x8282):
            d = begin(new, before=lambda d: (d.m.plug_chip(0x82, pin & 255), d.m.plug_chip(0x81, pin >> 8))); d.power(source, ma); d.run(2 * MINUTE); need(not d.it(CHARGER_WRITES) and d.it(POWER_THERE) and d.it(LOOKS) == (0 if source == DIVIDER else 1), f'{source}: {state(d)}'); d.power(WALL, 2000); d.run(MINUTE); need(d.limit == 5, 'then a charger')
            d.power(source, ma); d.run(MINUTE); need(d.limit == (7 if source == ADAPTER else 2 if pin & 0x80 else 0), f'then {source} again: {state(d)}'); end(d)


def port_is_not_open(new):
    """The ACPI table is not on the card, or the transceiver did not come up: the USB registers are left alone, and nothing says that it is a charger."""
    for how in ((0, 0, 0, 0), (1, 1, 0, 0), (1, 0, 0, 0), (1, 0, 1, 2)):
        d = begin(new, before=lambda d: d.m.plug_port(*how)); d.power(WALL, 2000); d.run(MINUTE); need(not d.it(CHARGER_WRITES) and not d.it(LOOKS), f'{how}: {state(d)}'); d.power(); d.run(3000); d.adapter(GROUND); soon(d, 4, lambda: d.fed, 'the 5 V do not need it'); end(d); need('没有打开' in words(d), words(d))


def too_warm(new):
    d = begin(new); d.power(WALL, 2000); d.run(MINUTE); need(d.limit == 5, 'start'); d.gauge(kelvin10=3200); soon(d, 15, lambda: d.limit == 0, '46 degrees'); d.run(MINUTE); need(d.limit == 0, 'still warm'); d.gauge(kelvin10=3000); soon(d, 30, lambda: d.limit == 5, 'cool again'); d.gauge(kelvin10=2700); soon(d, 15, lambda: d.limit == 0, 'frost'); end(d)


def power_against_the_adapter(new):
    """A hub with its own power, or a charger that comes while the tablet feeds: no 5 V against it."""
    d = begin(new); d.power(WALL, 2000); d.run(4000); d.adapter(GROUND); d.run(MINUTE); need(not d.fed and not d.it(BOOSTS), 'against a charger'); d.power(); soon(d, 4, lambda: d.fed, 'the hub without its power'); d.power(COMPUTER, 500); d.run(3000); need(d.it(MODE) == 0x1b, state(d)); as_before(d, input=d.it(LIMIT)); d.run(MINUTE); need(d.it(BOOSTS) == 1, 'against a computer')
    d.adapter(OPEN); d.power(); d.run(3000); as_before(d, input=0x32); end(d)      # 500 mA is what the chip took from the computer by itself


def power_in_the_last_moment(new):
    """The charger comes after the look and before the order."""
    d = begin(new); d.m.plug_surprise(COMPUTER, 500); d.adapter(GROUND); d.run(MINUTE); need(d.it(POWER_THERE) and not d.it(BOOSTS), 'model'); d.power(); soon(d, 8, lambda: d.fed, 'without it'); d.adapter(OPEN); d.run(3000); as_before(d); end(d)


def swaps(new):
    """From the adapter to a charger to a computer and back, as fast as a hand can do it."""
    d = begin(new)
    for n in range(6):
        d.adapter(GROUND); soon(d, 4, lambda: d.fed, f'adapter {n}'); d.adapter(OPEN); d.run(1100); d.power(WALL, 2000); d.run(30_000); need(d.limit == 5 and not d.fed, state(d)); d.power(COMPUTER, 500); d.run(30_000); need(d.limit in (0, 2), state(d)); d.power(); d.run(1100)
    end(d); as_before(d)


def swap_in_a_silence(new):
    """The charger chip does not answer for a while, and meanwhile the charger becomes a computer. The battery is too warm, so the limit does not show it."""
    for warm in (3200, 3000):
        for ms in (1600, 2500, 4000):
            d = begin(new); d.gauge(kelvin10=warm); d.run(11_000); d.power(WALL, 2000); d.run(9000); d.trouble(CHARGER, 10**6, NOBODY); d.power(COMPUTER, 500); d.run(ms); d.trouble(CHARGER, 0, 0); d.gauge(kelvin10=3000); d.run(MINUTE); need(d.limit in (0, 2), state(d))
            d.power(WALL, 2000); d.run(MINUTE); need(d.limit == 5, f'the charger again: {state(d)}'); end(d)


def asleep(new):
    """The boot loader or the chip has put its input to sleep, as it does at a weak computer."""
    d = begin(new, before=lambda d: d.m.plug_register(0, 0xb0)); d.adapter(GROUND); soon(d, 4, lambda: d.fed, 'adapter'); d.adapter(OPEN); d.run(3000); need(d.it(LIMIT) & 0x80 == 0, state(d)); end(d)


# ---- the bus of the power chip belongs to the graphics driver too ----
def no_lock(new):
    """An older graphics driver, or none: I2C5 is not touched and there are no 5 V. A charger still gives more. The lock may come later."""
    d = begin(new, lock=False); d.adapter(GROUND); d.run(MINUTE); need(not d.fed and d.it(CHIP_MESSAGES) == 0 and not d.it(CHARGER_WRITES), 'I2C5 is used'); need('显卡驱动还没有共用锁' in words(d), words(d)); d.adapter(OPEN); d.power(WALL, 2000); d.run(MINUTE); need(d.limit == 5, 'a charger'); d.power(); d.run(4000)
    d.adapter(GROUND); d.lock_there = True; soon(d, 4, lambda: d.fed, 'the lock is there now'); end(d); need(d.it(SENSE) == 0, 'ID')
    d = begin(new, lock=False); end(d); need(d.it(CHIP_MESSAGES) == 0, 'I2C5 at the end')


def graphics_uses_the_bus(new):
    """It holds the lock for a while, at any moment. The 5 V go on through a short time, and end if it does not give it back."""
    d = begin(new); d.adapter(GROUND); soon(d, 4, lambda: d.fed, 'adapter')
    for ms in (1, 20, 90, 110, 300, 900):
        for wait in (0, 130, 270, 410):
            d.run(500 + wait); need(d.lock_owner is None, 'model'); d.take_lock('graphics'); d.run(ms); d.lock_owner = None; need(d.fed, f'{ms} ms'); d.run(100)
    d.take_lock('graphics'); soon(d, 4, lambda: not d.fed, 'it never gives it back'); need(d.it(MODE) & 0x30 == 0x10, state(d)); d.run(MINUTE); need(not d.it(BITTEN), 'watch'); d.lock_owner = None; soon(d, 12, lambda: d.fed, 'it is back'); end(d); as_before(d)


def bus_in_another_state(new):
    """The controller is not as U-Boot leaves it."""
    for clock, config in ((0, 0xc00), (1, 0), (1, 0xe00)):
        d = begin(new, before=lambda d: d.m.plug_bus(clock, config)); d.adapter(GROUND); d.run(MINUTE); need(not d.fed and d.it(CHIP_MESSAGES) == 0, f'{clock} {config:#x}'); need('不是固件留下的样子' in words(d) or '出错' in words(d), words(d)); d.lock_owner = None; d.m.plug_bus(0, 0xc00); end(d)


# ---- trouble on the wires ----
def one_message_is_lost(new, chips=(0, 1), kinds=tuple(KINDS)):
    """Any one message, in every way, in every phase: at the end there are 5 V if there should be, or none."""
    for chip in chips:
        for kind in kinds:
            name = KINDS[kind]
            for skip in range(0, 26):
                d = begin(new, ms=7000 + 37 * skip); lose = (lambda n: d.trouble(CHARGER, 1, kind, n)) if chip else (lambda n: d.chip_trouble(1, kind, n)); why = f'{name}, message {skip} of chip {chip}'
                d.adapter(GROUND); lose(skip); soon(d, 13, lambda: d.fed, why); d.run(3000); need(d.fed, why); lose(skip % 7); d.run(400 * (skip % 5)); d.adapter(OPEN); soon(d, 3, lambda: not d.fed, why + ', out'); d.run(4000); as_before(d); lose(skip % 9); d.run(5000); d.adapter(GROUND); soon(d, 13, lambda: d.fed, why + ', again')
                lose(skip); d.power_off(); need(not d.fed and d.it(MODE) == 0x1b, f'{why}, stopped: {state(d)}'); as_before(d); d.remove()


def wrong_bytes(new, kinds=(ONES, WRONG), chips=(0, 1)):
    """Answers of the two chips that are wrong. Nothing of that is written back, and it must not come to rest in a wrong state."""
    for kind, chip, skip in ((k, c, s) for k in kinds for c in chips for s in range(24)):
        if chip:
            d = begin(new); d.m.bus2_noise(2 * skip + 1, 0, 0); d.adapter(GROUND); d.trouble(CHARGER, 1 + (kind == ONES and skip % 2), kind, skip); soon(d, 15, lambda: d.fed, f'{kind}, {skip}'); d.run(2000); times = d.it(BOOSTS)
            for n in range(3): d.trouble(CHARGER, 1, kind, (skip + n) % 9); d.run(1500); need(d.fed and d.it(BOOSTS) == times, f'{kind}, {skip}: interrupted')
            d.adapter(OPEN); d.run(6000); need(not d.fed and d.it(MODE) & 0x30 == 0x10, state(d)); end(d)
        else:
            d = begin(new, ms=5000 + 90 * skip, before=lambda d: d.m.plug_chip(0x81, 2)); d.adapter(GROUND); d.chip_trouble(1, kind, skip); soon(d, 15, lambda: d.fed, f'power chip, {kind}, {skip}'); d.run(2000); times = d.it(BOOSTS)
            for n in range(3): d.chip_trouble(1, kind, (skip + n) % 5); d.run(1500); need(d.fed and d.it(BOOSTS) == times, f'power chip, {kind}, {skip}: interrupted')
            d.chip_trouble(1, kind, skip); d.run(200 * skip); d.adapter(OPEN); d.run(6000); as_before(d, pin=0x202); end(d); need(d.it(SENSE) == 0, 'ID')


def other_pins(new, bits=tuple(range(8))):
    """The direction of the power chip's pins is one byte for all eight, and one answer about it has one wrong bit: each bit, at each message of the start and of the end."""
    for bit in bits:
        for skip in range(3, 17):
            d = begin(new, ms=5000 + 1000 * bit, before=lambda d: d.m.plug_chip(0x81, 2)); d.adapter(GROUND); d.chip_trouble(1, WRONG, skip); soon(d, 13, lambda: d.fed, f'bit {bit}, message {skip}')
            d.run(1000); d.chip_trouble(1, WRONG, skip); d.adapter(OPEN); d.run(4000); as_before(d, pin=0x202); end(d); need(d.it(PIN) == 0x202 and d.it(SENSE) == 0, 'at the end')


def chips_are_silent(new):
    """While it feeds: each of the two ways switches the 5 V off alone. With both silent the chip's own watch does it."""
    for kind in KINDS:
        d = begin(new); d.adapter(GROUND); soon(d, 4, lambda: d.fed, 'adapter'); d.run(2000); d.trouble(CHARGER, 10**6, kind); soon(d, 4, lambda: not d.fed, f'{KINDS[kind]}: the charger'); need(d.it(PIN) & 0x80 == 0 and d.it(MODE) & 0x20, state(d)); d.trouble(CHARGER, 0, 0); d.run(MINUTE); need(d.it(MODE) & 0x31 == 0x20 if d.fed else d.it(MODE) == 0x1b, state(d)); d.adapter(OPEN); d.run(3000); as_before(d); end(d)
        d = begin(new); d.adapter(GROUND); soon(d, 4, lambda: d.fed, 'adapter'); d.run(2000); d.chip_trouble(10**6, kind); soon(d, 4, lambda: not d.fed, f'{KINDS[kind]}: the power chip'); d.run(MINUTE); need(not d.fed and d.it(MODE) == 0x1b, state(d)); end(d)
        d = begin(new); d.adapter(GROUND); soon(d, 4, lambda: d.fed, 'adapter'); d.run(2000); d.trouble(CHARGER, 10**6, kind); d.chip_trouble(10**6, kind); soon(d, 41, lambda: not d.fed, f'{KINDS[kind]}: both'); need(d.it(BITTEN) == 1, 'watch'); need(d.usb_longest < 900_000, f'{d.usb_longest} us')


def power_chip_is_dead(new):
    """It never answers again: the driver gives it up after ten rounds, and the battery and chargers go on."""
    for kind in KINDS:
        d = begin(new); d.chip_trouble(10**9, kind); d.run(MINUTE); before = d.it(CHIP_MESSAGES); d.adapter(GROUND); d.run(5 * MINUTE); need(d.it(CHIP_MESSAGES) == before and not d.fed, f'{d.it(CHIP_MESSAGES) - before} more'); d.adapter(OPEN); d.power(WALL, 2000); d.run(MINUTE); need(d.limit == 5, state(d)); d.chip_trouble(0, 0); end(d)


def noise(new, seeds=range(6)):
    """One message in thirty fails for a quarter of an hour, with the adapter and without."""
    for seed in seeds:
        d = begin(new); d.m.bus2_noise(2 * seed + 1, 33, 0x4e); on = off = 0
        for n in range(15):
            d.adapter(GROUND)
            for _ in range(30): d.run(1000); on += d.fed
            d.adapter(OPEN); d.run(4000)
            for _ in range(26): d.run(1000); off += d.fed
        need(off <= 6 and on > 200, f'seed {seed}: {on} s with 5 V, {off} s without an adapter'); d.m.bus2_noise(1, 0, 0); d.run(5000); as_before(d); end(d)


# ---- the life of the device ----
MOMENTS = *range(0, 3600, 90), 12_000, 47_000
def stops_while_it_feeds(new, moments=MOMENTS):
    """Shutdown or restart of the device at any moment: afterwards there are no 5 V, the chips are as before, and I2C5 is empty for the firmware."""
    for ms in moments:
        d = begin(new); d.adapter(GROUND); d.run(ms); d.power_off(); need(d.it(SENSE) == 0, f'after {ms} ms: ID'); as_before(d); before = d.it(CHIP_MESSAGES), d.m.bus2_messages(CHARGER); d.run(MINUTE); need(not d.fed and before == (d.it(CHIP_MESSAGES), d.m.bus2_messages(CHARGER)), 'goes on after the end'); need('停下时' in words(d), words(d))
        d.power_on(); soon(d, 12, lambda: d.fed, 'the device starts again'); end(d); as_before(d)
    d = begin(new); d.power(WALL, 2000); d.run(MINUTE); need(d.limit == 5, 'charger'); d.power_off(); need(d.limit == 0, state(d)); d.remove()


def timer_is_due_while_it_stops(new):
    d = begin(new); d.adapter(GROUND); soon(d, 4, lambda: d.fed, 'adapter'); d.due_at_stop = True; d.power_off(); as_before(d); d.due_at_stop = False; rounds = d.usb_rounds; d.run(MINUTE); need(d.usb_rounds == rounds, 'goes on'); d.power_on(); soon(d, 12, lambda: d.fed, 'again'); end(d)


def windows_dies(new):
    """Nobody switches anything off: the chip does it, 40 s later."""
    d = begin(new); d.adapter(GROUND); soon(d, 4, lambda: d.fed, 'adapter'); d.run(30_000); d.usb_due = d.battery_due = None; d.advance_to(d.now + 39_000_000 - 9_000_000); need(d.fed, 'too early'); d.advance_to(d.now + 12_000_000); need(not d.fed and d.it(BITTEN) == 1, state(d))


def left_on(new):
    """The tablet was forced off or the driver died while it fed: the next one finds the chip in that mode."""
    for ident in (OPEN, GROUND):
        def before(d): d.m.plug_register(1, 0x2a); d.m.plug_chip(0x81, 0x82); d.m.plug_chip(0x82, 0x82); d.adapter(ident)
        d = new(); d.cell(60); before(d); d.m.plug_load(100); d.start(); d.run(4000)
        if ident == OPEN: need(not d.fed and d.it(MODE) == 0x1b, state(d)); need(d.run(12_000) is not None and '不是我们开的' in words(d), words(d))
        else: soon(d, 12, lambda: d.fed and d.it(MODE) & 0x31 == 0x20, 'with an adapter')
        end(d)


def refused(new):
    """Whatever Windows refuses: the touch screen, the keys and the battery work."""
    from battery_scenarios import Kernel
    for what in ('usb timer', 'usb map 0', 'usb map 1'):
        d = new(refuse=[what]); d.cell(60); d.start(); w = Kernel(d); d.adapter(GROUND); d.tick(5); d.run(20_000); need(w.last == (60, DISCHARGING), f'{what}: {w.last}'); need(not d.fed or what == 'usb map 1', what); d.power(); need(d.it(CHARGER_WRITES) == 0 or what == 'usb map 1', what); end(d)
        if what != 'usb timer': need('没有启用' in words(d), words(d))
    d = new(refuse=['battery map 3']); d.start(); d.adapter(GROUND); d.run(9000); need(not d.usb_rounds, 'the plug without the bus of the battery'); d.power_off()
    d = new(refuse=['battery timer']); d.start(); d.run(9000); need(not d.usb_rounds, 'the plug without the battery'); d.power_off()
    d = new(refuse=['registry']); d.cell(60); d.start(); d.adapter(GROUND); soon(d, 12, lambda: d.fed, 'without the registry'); end(d)


def battery_goes_on(new):
    """What Windows knows about the battery while the tablet feeds a device, and while a charger works."""
    from battery_scenarios import Kernel, everything
    d = new(); d.cell(60, -400); d.start(); w = Kernel(d); d.run(9000); need(w.last == (60, DISCHARGING), f'{w.last}'); d.adapter(GROUND); d.cell(60, -1100); soon(d, 4, lambda: d.fed, 'adapter'); d.run(MINUTE); need(w.last == (60, DISCHARGING), f'feeds: {w.last}'); d.adapter(OPEN); d.run(1500); d.power(WALL, 2000); d.cell(60, 1500); d.run(MINUTE)
    need(w.last == (60, ON_LINE | CHARGING) and everything(d)['rate'] > 0, f'charger: {w.last}'); need(len(w.seen) <= 5, f'{w.seen}'); end(d)


def busy_processor(new):
    """Windows takes the processor away again and again, also in the middle of a message and with the lock."""
    for every, us in ((7, 30_000), (13, 250_000), (97, 300_000)):
        d = new(); d.cell(60); d.battery_preempt = every, us; d.start(); d.adapter(GROUND); need(d.run(5 * MINUTE, lambda: d.fed), f'{every}: {state(d)}'); d.adapter(OPEN); need(d.run(MINUTE, lambda: not d.fed), f'{every}: {state(d)}'); d.battery_preempt = None; d.run(5000); as_before(d); end(d)


def threads(new, seeds=range(24)):
    """All threads change at random at every call into the kernel, while the plug, the buses, the graphics driver, and the device itself change at random too."""
    from battery_scenarios import Kernel
    for seed in seeds:
        rnd = random.Random(seed); d = new(seed=seed); d.cell(60); d.start(); w = Kernel(d); held = False
        for n in range(45):
            what = rnd.randrange(12)
            if held and rnd.random() < .7: d.lock_owner, held = None, False
            if what < 3: d.power(); d.run(1200); d.adapter(GROUND)
            elif what == 3: d.adapter(OPEN)
            elif what < 6: d.adapter(OPEN); d.run(1200); d.power(*rnd.choice(((WALL, 2000), (WALL, 1000), (COMPUTER, 500), (NONE, 0))))
            elif what == 6: d.trouble(CHARGER, rnd.randrange(1, 5), rnd.choice((1, 2, 6)))
            elif what == 7: d.chip_trouble(rnd.randrange(1, 5), rnd.choice((1, 2, 6)))
            elif what == 8 and d.lock_owner is None: d.take_lock('graphics'); held = True
            elif what == 9:
                if held: d.lock_owner, held = None, False
                if rnd.random() < .7: d.run(1500, lambda: any(t.name == 'usb round' for t in d.threads)); d.run(rnd.randrange(3))
                d.trouble(CHARGER, 0, 0); d.chip_trouble(0, 0); d.power_off(); need(not d.fed and d.it(MODE) & 0x30 == 0x10, state(d)); d.run(rnd.randrange(3000)); d.power_on()
            elif what == 10: d.m.plug_load(rnd.choice((0, 100, 400, 700)))
            d.run(rnd.choice((1, 3, 40, 700, 5000)))
        if held: d.lock_owner = None
        d.trouble(CHARGER, 0, 0); d.chip_trouble(0, 0); d.m.plug_load(100); d.power(); d.adapter(OPEN); d.run(12_000); need(not d.fed and d.it(MODE) == 0x1b, f'seed {seed}: {state(d)}'); d.adapter(GROUND); soon(d, 5, lambda: d.fed, f'seed {seed}') if d.it(CHIP_MESSAGES) else None
        need(w.last == (60, DISCHARGING), f'{w.last}'); end(d); need(d.it(LIMIT) in (0x30, 0x32), state(d)); as_before(d, input=d.it(LIMIT))     # 0x32: what the chip takes from a computer by itself


# ---- the notes ----
def notes_in_words(new):
    d = begin(new); text = None; d.adapter(GROUND); d.run(20_000); d.adapter(OPEN); d.run(1500); d.power(WALL, 2000); d.run(7 * MINUTE); d.power(); d.run(12_000); text = words(d)
    for t in ('电源芯片（认转接头、供电引脚）: 正常', '供电: 打开过 1 次', '充电: 认过 1 次充电器', 'USB 主机控制器: 打开了，是主机', '充电芯片开始时的寄存器 0–7: 30 1b 60 11 b2 8a 03 4b', 'ID 控制 0x00', '引脚方向 0x82，输出 0x02', 'USB 收发器的电 0x11 0x31', '正在供 5V', '转接头（ID 接地）', '动作: 打开 5V', '动作: 改限流', '最多取 1500 mA', '（定时记一笔）', '电池 60%，3940 mV，-400 mA', 'PLLU 0x4823c00c'):
        need(t in text, f'{t!r} is not in\n{text}')
    for n in range(40): d.adapter(GROUND if n % 2 == 0 else OPEN); d.run(6000)
    d.run(11_000); n = notes(d); need(n['count'] > 60 and n['lost'] == n['count'] - 48 and len(n['lines']) == 48, f"{n['count']}"); seconds = [l['second'] for l in n['lines']]; need(seconds == sorted(seconds), f'{seconds}'); need('……' in words(d), 'gap'); end(d)


def notes_are_rare(new, silent=(0, 1)):
    for quiet in silent:
        d = begin(new)
        if quiet: d.trouble(CHARGER, 10**9, NOBODY); d.run(HOUR // 2); need(d.usb_writes < 15, f'{d.usb_writes} with a silent charger'); continue
        d.power(WALL, 2000); d.run(10 * MINUTE); writes = d.usb_writes; need(writes < 14, f'{writes} in ten minutes'); d.run(HOUR // 2); need(d.usb_writes - writes <= 4, f'{d.usb_writes - writes} in half an hour'); end(d)


# A part is one argument, or a tuple of several.
PARTS = {other_pins: [[n] for n in range(8)], notes_are_rare: [[0], [1]], small_chargers: [[n] for n in range(4)], computers_and_others: [[COMPUTER], [ADAPTER], [DIVIDER]], one_message_is_lost: [([c], [k]) for c in (0, 1) for k in KINDS], wrong_bytes: [([k], [c]) for k in (ONES, WRONG) for c in (0, 1)], adapter: [[n] for n in range(5)], wall_charger: [[0x8a], [0x9a]], stops_while_it_feeds: [list(MOMENTS[n::4]) for n in range(4)], noise: [[n] for n in range(3)], threads: [range(n, n + 12) for n in range(0, 96, 12)]}
TESTS = [v for v in list(globals().values()) if hasattr(v, '__code__') and v.__module__ == __name__ and v.__code__.co_varnames[:1] == ('new',) and v is not begin]

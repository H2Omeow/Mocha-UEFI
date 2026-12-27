"""What the driver has to do, tried on the linked ARM file. Each function is one test. new(...) makes a driver on fresh hardware, old(...) the
driver of release 0.2.1.0. The slow tests take one touch chip at a time, see PARTS."""
import random

from arm_driver import *
import notes as reader      # ../notes.py: the tests see the record through the script that will read the card

CHIPS = {S7040: 'S7040', S7040_NO_KEYS: 'S7040 without keys', MXT_1664T: 'mXT1664T', MXT_1664T_KEYS_OFF: 'mXT1664T, keys off', MXT_1664T_NO_KEYS: 'mXT1664T without keys',
         MXT_1066T: 'mXT1066T', MXT_1066T_HID: 'mXT1066T in HID mode', NO_CHIP: 'no touch chip'}
WITH_KEYS = (S7040, MXT_1664T, MXT_1066T, MXT_1066T_HID)
OWN = (MXT_1664T, MXT_1066T, MXT_1066T_HID)         # the driver reads these itself
WIN, TAB, F24 = 1, 2, 4
UP, DOWN, BACK = 1, 2, 4
SEEN = dict(power=1, louder=2, quieter=4, menu=8, home=16, back=32)


def chip_bits(chip, name):
    """The bit of a key in the numbering of the chip, from the stock device trees."""
    order = ('back', 'home', 'menu') if chip == MXT_1664T else ('menu', 'home', 'back')
    return 1 << order.index(name)


def keyboard(d): return [r[1] for r in d.take(1) if r[0] == 1]
def pressed(reports, ident): return [r[1] for r in reports if r[0] == ident]


def notes(d): return reader.parse(d.registry['MochaKeys'])
def words(d): return '\n'.join((*reader.tell(notes(d)), *reader.details(notes(d))))


def touch_reports(d):
    """The touch reports without the time. The driver repeats the last one every 100 ms while a finger rests; that is left out."""
    found = [r[:7] + r[9:] for r in d.take(0)]
    return [r for i, r in enumerate(found) if not i or r != found[i - 1]]


def tap(d, x=300, y=400, slot=0):
    """A finger comes and goes. Gives the touch reports: 1 for a touch, 0 for the lift."""
    d.take(0)
    d.m.model_finger(slot, 1, x, y); d.tick(4)
    d.m.model_finger(slot, 0, x, y); d.tick(4)
    return [r[1] for r in touch_reports(d)]


def touches(d): need(tap(d) == [1, 0], 'the touch screen does not work')
def dead(d): need(tap(d) == [], 'the touch screen works behind the dark screen')


def button(d, which, ticks=4):
    d.m.model_buttons(which); d.tick(ticks); d.m.model_buttons(0); d.tick(4)


# ---- the touch screen is as before ----
def same_touch_screen(new, old, chips=CHIPS):
    """Random gestures of up to three fingers give exactly the reports of the old driver, whoever reads the chip."""
    for chip in chips:
        both = []
        for make in (new, old):
            rnd = random.Random(chip); d = make(chip).start(); d.tick(10)
            where = {}
            for step in range(150):
                for slot in range(3):
                    if rnd.random() < .2:
                        if slot in where and rnd.random() < .5: d.m.model_finger(slot, 0, *where.pop(slot))
                        else:
                            where[slot] = (rnd.randrange(1536), rnd.randrange(2048)); d.m.model_finger(slot, 1, *where[slot])
                d.tick(3)
            both.append(touch_reports(d))
            need(not d.m.firmware_offline(), 'the firmware has given up') if chip != NO_CHIP else None
            need(d.take(1) == [], 'keys without a hand')
        need(both[0] == both[1], f'{CHIPS[chip]}: {len(both[0])} and {len(both[1])} reports differ')
        need(chip == NO_CHIP or len(both[0]) > 35, 'nothing happened')
        need(chip == NO_CHIP or len({r[3:7] for r in both[0]}) > 15, 'always the same place')


def who_reads_the_chip(new, old):
    """The driver reads only the chips whose keys it could not get otherwise. The notes say what it found."""
    expected = {S7040: (1, 0, 2, 0x20, 0, 0x202), S7040_NO_KEYS: (0, 5, 2, 0x20, 0, 0), MXT_1664T: (2, 0, 3, 0x4a, 4, 2), MXT_1664T_KEYS_OFF: (0, 6, 3, 0x4a, 4, 2),
                MXT_1664T_NO_KEYS: (0, 5, 3, 0x4a, 4, 0), MXT_1066T: (2, 0, 3, 0x4a, 11, 2), MXT_1066T_HID: (2, 0, 4, 0x4a, 11, 2), NO_CHIP: (0, 2, 0, 0, 0, 0)}
    for chip, e in expected.items():
        d = new(chip).start(); d.tick(3); n = notes(d)
        got = tuple(n[k] for k in ('kind', 'result', 'mode', 'address', 'variant', 'where'))
        need(got == e, f'{CHIPS[chip]}: {got}')
        need((d.asked.count('MochaTouchState') > 0) == (chip not in OWN), f'{CHIPS[chip]}: {d.asked}')
        need((n['version'], n['size'], n['create'], n['board']) == (2, 164, 0, 0) and n['lines'][0] & 0xc1 == 0xc1 and not n['lines'][1] & 0xc1, 'notes')
        need(n['control'] == (3 if chip in OWN else 0), 'control byte')


# ---- the keys ----
def every_key(new, old):
    for chip in WITH_KEYS:
        d = new(chip).start(); d.tick(5)
        for name, ident, value in (('home', 1, WIN), ('back', 2, BACK)):
            d.m.model_touch_keys(chip_bits(chip, name)); d.tick(5); d.m.model_touch_keys(0); d.tick(5)
            need(d.take(1) == [bytes([ident, value]), bytes([ident, 0])], f'{CHIPS[chip]}: {name}')
        d.m.model_touch_keys(chip_bits(chip, 'menu')); d.tick(100)
        need(keyboard(d) == [WIN, WIN | TAB, WIN, 0], f'{CHIPS[chip]}: menu')     # held for two seconds: still one tap
        d.m.model_touch_keys(0); d.tick(5); need(d.take(1) == [], 'menu released')
        for which, value in ((LOUDER, UP), (QUIETER, DOWN)):
            d.m.model_buttons(which); d.tick(30); need(d.take(1) == [bytes([2, value])], 'volume, held'); d.m.model_buttons(0); d.tick(3); need(d.take(1) == [bytes([2, 0])], 'volume, released')
        need(d.light == 0x1f and not d.m.model_light_writes(), 'the light has changed')
        touches(d); d.wait(2100); d.tick(2)
        need(notes(d)['seen'] == 63 - SEEN['power'], 'keys in the notes')


def together(new, old):
    d = new(S7040).start(); d.tick(5)
    d.m.model_buttons(LOUDER); d.m.model_touch_keys(chip_bits(S7040, 'back')); d.tick(4)
    d.m.model_buttons(0); d.tick(4); d.m.model_touch_keys(0); d.tick(4)
    reports = d.take(1)
    need(pressed(reports, 2)[-3:] == [UP | BACK, BACK, 0], f'{reports}')


def bouncing(new, old):
    """A contact that chatters is one press."""
    d = new(S7040).start(); d.tick(5)
    for v in (2, 0, 2, 2, 2, 2, 0, 2, 0, 0, 0, 0): d.m.model_buttons(v); d.tick()
    need(d.take(1) == [bytes([2, UP]), bytes([2, 0])], 'chatter')


def held_at_the_start(new, old):
    """A key that is held when Windows starts counts only after a release."""
    d = new(S7040); d.m.model_buttons(POWER | QUIETER); d.m.model_touch_keys(2)
    d.start(); d.tick(150)
    need(d.take(1) == [] and d.light, 'counted')
    d.m.model_buttons(0); d.m.model_touch_keys(0); d.tick(5); need(d.take(1) == [] and d.light, 'release counted')
    button(d, QUIETER); need(d.take(1) == [bytes([2, DOWN]), bytes([2, 0])], 'dead afterwards')


def hand_on_the_screen(new, old):
    """A key that is touched while a finger is on the screen does nothing until it is touched again."""
    for chip in WITH_KEYS:
        d = new(chip).start(); d.tick(5); home = chip_bits(chip, 'home')
        d.m.model_finger(0, 1, 700, 1900); d.tick(4)
        d.m.model_touch_keys(home); d.tick(5); d.m.model_finger(0, 0, 700, 1900); d.tick(5)
        need(d.take(1) == [], f'{CHIPS[chip]}: brushed key'); d.m.model_touch_keys(0); d.tick(4); need(d.take(1) == [], 'brushed key, released')
        d.m.model_touch_keys(home); d.tick(4); need(keyboard(d) == [WIN], 'key')
        d.m.model_finger(0, 1, 700, 1900); d.tick(4); need(keyboard(d) == [], 'a finger must not release a key')
        d.m.model_touch_keys(0); d.tick(4); need(keyboard(d) == [0], 'release under a finger')


# ---- the power key ----
def screen_off_and_on(new, old):
    for chip in CHIPS:
        d = new(chip).start(); d.tick(5)
        d.m.model_buttons(POWER); d.tick(10); need(d.light == 0x1f, 'off while the key is held'); d.m.model_buttons(0); d.tick(4)
        need(d.light == 0 and d.take(1) == [], f'{CHIPS[chip]}: off'); need(d.m.model_light_control() == 0x82, 'the chip is still on')
        if chip != NO_CHIP: dead(d); dead(d)
        if chip in WITH_KEYS:
            d.m.model_touch_keys(7); d.tick(5); d.m.model_touch_keys(0); d.tick(5); need(d.take(1) == [], 'touch keys in the dark')
        button(d, LOUDER); need(d.take(1) == [bytes([2, UP]), bytes([2, 0])] and d.light == 0, 'volume in the dark')
        d.m.model_buttons(POWER); d.tick(3); need(d.light == 0x1f, 'on at once')
        d.tick(20); d.m.model_buttons(0); d.tick(5); need(d.light == 0x1f and d.take(1) == [bytes([1, F24]), bytes([1, 0])], f'{CHIPS[chip]}: on')
        if chip != NO_CHIP: touches(d)
        d.wait(2100); d.tick(2); need(d.m.model_light_control() == 0x83 == notes(d)['light_control'] and notes(d)['brightness'] == 0x1f and notes(d)['lit'] == 1 and not notes(d)['light_failures'], 'notes')


def light_however_the_bus_is_left(new, old):
    """I2C1 as on the board, with its busy sign always on; without a clock and in reset; and in a message of somebody else that never ends."""
    for how in ('board', 'off', 'message'):
        d = new(S7040)
        if how == 'off': d.m.model_bus1_off()
        d.start(); d.tick(5)
        for _ in range(2):
            if how == 'message':
                d.m.model_fail(1, 0, 1, SILENT)
                for word in (0x10, 0, 0x2c << 1 | 1 << 19 | 1 << 17): d.m.model_write(0x7000c050, word)
            button(d, POWER); need(d.light == 0, how + ': lit'); button(d, POWER); need(d.light == 0x1f, how + ': dark')
        d.wait(2100); d.tick(2); need(notes(d)['light_failures'] == 0 and notes(d)['lights'] >= 3, f'{how}: {notes(d)}')


def light_message_is_lost(new, old):
    """One message to the backlight chip, whichever, gets no answer: the screen is lit or dark as the driver believes, and the next press works."""
    def lit(d, what): need(d.light == 0x1f and d.m.model_light_control() == 0x83, what); touches(d)
    for kind in (NAK, SILENT):
        for n in range(6):
            d = new(S7040).start(); d.tick(5); d.m.model_fail(1, n, 1, kind); button(d, POWER); d.tick(3); lit(d, f'off, message {n}'); need(d.m.model_transfers(1) == n + 1 + 5, 'how?')
            button(d, POWER); need(d.light == 0 and d.m.model_light_control() == 0x82, f'message {n}: the next press'); dead(d)
            if n < 5: d.m.model_fail(1, n, 1, kind)
            button(d, POWER); d.tick(3); lit(d, f'on, message {n}')


def chip_that_forgets(new, old):
    """A backlight chip that would lose its settings when it is switched off only gets brightness 0. A chip that is off comes on."""
    d = new(S7040); d.m.model_light_chip(0x03); d.start(); d.tick(5)
    for _ in range(2): button(d, POWER); need(d.light == 0 and d.m.model_light_control() == 0x03, 'off'); dead(d); button(d, POWER); need(d.light == 0x1f, 'on'); touches(d)


def sound_begins(new, old):
    """The audio driver has the bus for up to a second: the light goes off as soon as it is free, and comes back."""
    d = new(S7040).start(); d.tick(5); d.hold_bus(True); d.m.model_buttons(POWER); d.tick(4); d.m.model_buttons(0); d.tick(6); need(d.light == 0x1f, 'how?')
    d.hold_bus(False); d.tick(2); need(d.light == 0, 'given up'); dead(d)
    d.hold_bus(True); d.m.model_buttons(POWER); d.tick(4); d.m.model_buttons(0); d.tick(6); need(d.light == 0, 'how?'); d.hold_bus(False); d.tick(2); need(d.light == 0x1f, 'dark'); touches(d)


def windows_switches_its_display_off(new, old):
    """After its timeout, and on again: the light follows. The power key keeps the last word, and one press is enough."""
    for chip in WITH_KEYS:
        for first in (None, 0, 1):      # what Windows says when the driver asks to be told
            d = new(chip); d.first_display = first; d.start(); d.tick(5); need(d.light == 0x1f and d.glow, 'dark at the start'); d.display(1); d.tick(2)
            for _ in range(2):
                d.display(0); d.tick(2); need(not d.light and not d.glow and d.take(1) == [], 'still lit'); dead(d); d.display(1); d.tick(2); need(d.light == 0x1f, 'does not come back'); touches(d)
            d.display(2); d.tick(2); need(d.light == 0x1f, 'dimmed is not off'); d.display(0); d.tick(2); need(not d.light, 'off after dimmed')
            for _ in range(3):          # Windows takes its time, or does not wake at all
                d.take(1); button(d, POWER); need(d.light == 0x1f and d.take(1) == [bytes([1, F24]), bytes([1, 0])], 'one press does not wake Windows')
            d.display(1); d.tick(2); need(d.light == 0x1f, 'dark'); touches(d)
            button(d, POWER); need(not d.light, 'the key does nothing'); d.display(0); d.tick(2); d.display(1); d.tick(2); need(not d.light, 'lit against the power key'); dead(d); button(d, POWER); need(d.light == 0x1f, 'the next press'); touches(d)
            d.display(0); d.tick(2); d.take(1); button(d, LOUDER); need(len(d.take(1)) == 2, 'volume'); d.display(1); d.tick(2); need(d.light == 0x1f, 'the volume keys wake Windows')
            d.display(0); d.tick(2); d.power_off(); need(d.light == 0x1f, 'dark when Windows stops the device'); d.first_display = 0; d.power_on(); d.tick(5); need(d.light == 0x1f, 'dark after the next start'); touches(d)
    d = new(S7040).start(); d.tick(3); d.display(0, 1); d.tick(2); need(d.light, 'one byte is no answer'); d.wait(2100); need(notes(d)['display'] == 1, 'notes')
    d.display(0); d.wait(2100); n = notes(d); need((n['display'], n['displays'], n['lit']) == (0, 2, 0), f'{n}')
    d = new(S7040, refuse=['display']).start(); d.tick(5); touches(d); button(d, POWER); need(not d.light, 'off'); button(d, POWER); need(d.light, 'on'); d.power_off()


def finger_and_the_light(new, old):
    """The finger that is on the screen when the light goes off is lifted for Windows. One that lies there when the light comes back does not count."""
    for chip in (S7040, MXT_1664T, MXT_1066T_HID):
        d = new(chip).start(); d.tick(5)
        d.m.model_finger(0, 1, 100, 100); d.tick(4); need([r[1] for r in d.take(0)][:1] == [1], 'touch')
        button(d, POWER); need([r[1] for r in d.take(0)][-1:] == [0] and d.light == 0, 'no lift')
        d.m.model_finger(0, 1, 200, 200); d.tick(4); button(d, POWER); need(d.light and d.take(0) == [], 'finger from the dark')
        d.m.model_finger(0, 1, 300, 300); d.tick(4); d.m.model_finger(0, 0, 300, 300); d.tick(4); need(d.take(0) == [], 'finger from the dark, moved')
        touches(d)


def shut_down(new, old):
    for dark in (False, True):
        d = new(S7040).start(); d.tick(5)
        if dark: button(d, POWER); need(d.light == 0, 'off')
        d.take(1); d.m.model_buttons(POWER); d.tick(3); begin = d.m.model_now()
        while not (r := pressed(d.take(1), 3)): d.tick(); need(d.m.model_now() - begin < 2_100_000, 'no shutdown')
        need(r == [1] and d.m.model_now() - begin > 1_900_000 and d.light == 0x1f, 'shutdown')
        d.tick(300); need(d.take(1) == [bytes([3, 0])], 'one report, then nothing more'); d.m.model_buttons(0); d.tick(5)
        need(d.light == 0x1f and d.take(1) == [], 'the release does nothing')
        button(d, POWER); need(d.light == 0, 'the next press works again')


def stopped_in_the_dark(new, old):
    """Windows stops the device: the light comes back, held keys are released, and everything works after the next start."""
    for chip in (S7040, MXT_1066T):
        d = new(chip).start(); d.tick(5)
        d.m.model_buttons(LOUDER); d.tick(4); d.m.model_buttons(LOUDER | POWER); d.tick(4); d.m.model_buttons(LOUDER); d.tick(4); need(d.light == 0, 'off'); d.take(1)
        d.power_off(); need(d.light == 0x1f and d.take(1) == [bytes([2, 0])], 'stop')
        d.m.model_buttons(0); d.power_on(); d.tick(5); touches(d); button(d, QUIETER); need(d.take(1) == [bytes([2, DOWN]), bytes([2, 0])], 'after the next start')
        d.m.model_touch_keys(2); d.tick(4); need(keyboard(d) == [WIN], 'touch key after the next start')


# ---- the lights of the touch keys ----
HALF = 128


def key_lights(new, old):
    """They shine from the start, a touch or a key on, and five seconds longer. Never below a dark screen."""
    def lasts(d, what):
        begin = d.m.model_now()
        while d.glow: need(d.glow == HALF, 'half'); d.tick(); need(d.m.model_now() - begin < 6_000_000, what + ': they stay on')
        need(d.m.model_now() - begin > 4_800_000, f'{what}: out after {(d.m.model_now() - begin) // 1000} ms')
    for chip in WITH_KEYS:
        d = new(chip).start(); d.tick(); need(d.glow == HALF, 'dark after the start'); lasts(d, 'start')
        d.m.model_finger(0, 1, 100, 100); d.tick(3); need(d.glow == HALF, 'finger')
        d.wait(9000); need(d.glow == HALF, 'they go out under a resting finger'); d.m.model_finger(0, 0, 100, 100); d.tick(3); lasts(d, 'finger')
        d.m.model_touch_keys(chip_bits(chip, 'back')); d.tick(3); need(d.glow == HALF, 'touch key'); d.m.model_touch_keys(0); d.tick(2); lasts(d, 'touch key')
        d.m.model_buttons(LOUDER); d.tick(4); need(d.glow == HALF, 'volume'); d.m.model_buttons(0); d.tick(4)
        button(d, POWER); need(not d.light and not d.glow, 'dark screen'); dead(d); d.m.model_touch_keys(7); d.tick(5); d.m.model_touch_keys(0); d.tick(5); button(d, LOUDER); need(not d.glow, 'light below the dark screen')
        button(d, POWER); need(d.light and d.glow == HALF, 'on again'); lasts(d, 'power')
        d.m.model_buttons(QUIETER); d.tick(4); d.power_off(); need(not d.glow, 'they stay on when the device stops')
        d.m.model_buttons(0); d.power_on(); d.tick(); need(d.glow == HALF, 'after the next start'); d.power_off()


def key_lights_and_the_firmware(new, old):
    """Whatever the firmware has left: the lights work, and another channel of the controller goes on as it was."""
    screen = 0x81000001
    left = {'reset': (0, 1, 0xc0000000, 0, 0x3a, 0x0a), 'clock off': (0, 0, 0x0000000f, 0, 0x20, 0x08), 'running': (1, 0, 0xc0000002, 0, 0x00, 0x02),
            'screen, 408 MHz': (1, 0, 0, screen, 0x00, 0x08), 'screen, 48 MHz': (1, 0, 0xf, screen, 0x12, 0x0a), 'screen, 12 MHz': (1, 0, 0xc0000000, screen, 0x3f, 0x08), 'screen, clock off': (0, 0, 0xf, screen, 0x01, 0x0a)}
    for name, state in left.items():
        d = new(S7040); d.m.model_pwm(*(ctypes.c_uint(x) for x in state)); d.start(); d.tick(2)
        source, two = d.m.model_pwm_source() & 0xffffffff, d.m.model_pwm_channel(2) & 0xffffffff
        need(d.glow == HALF, f'{name}: dark'); need(two == state[3] and source == (state[2] if state[3] else 0xf), f'{name}: the other channel has {two:#x}, clock {source:#x}')
        n = notes(d); need(n['glow_found'] == (4 | state[1] << 1 | state[0], state[2], 0, 0, state[3], 0, state[4], state[5] | 0x080900), f"{name}: found {[hex(x) for x in n['glow_found']]}")
        need(n['glow_lit'][0] == 5 and n['glow_lit'][3] >> 16 == 0x8080 and not n['glow_lit'][6] & 0x3f and not n['glow_lit'][7] & 2, f"{name}: lit {[hex(x) for x in n['glow_lit']]}")
        d.wait(5200); need(not d.glow and d.m.model_pwm_channel(2) & 0xffffffff == state[3], f'{name}: out')
    d = new(S7040, refuse=['map lights']).start(); d.tick(3); touches(d); button(d, LOUDER); need(d.take(1) and not d.glow, 'without the registers of the lights'); d.power_off()


# ---- trouble ----
def without_the_keys(new, old):
    """Whatever Windows refuses for the keys, the touch screen works."""
    for refused in ('keys', 'keys start', 'map', 'registry'):
        for chip in (S7040, MXT_1664T):
            d = new(chip, refuse=[refused]).start(); d.tick(5); touches(d); d.m.model_buttons(LOUDER); d.tick(5)
            need(bool(d.take(1)) == (refused == 'registry'), refused)
            if refused == 'map': need(notes(d)['board'] == 0xc000009a and d.asked.count('MochaTouchState'), 'notes')
            if refused == 'keys': need(notes(d)['create'] == 0xc000009a and not d.mapped, 'notes')
            d.power_off()


def without_touch_in_the_firmware(new, old):
    """An older firmware has no touch variables. The buttons work without delay, and the firmware is not asked more often than before."""
    d = new(S7040, firmware=False).start(); d.tick(3); before = len(d.asked); d.tick(100); need(len(d.asked) - before == 4, f'{len(d.asked) - before} questions')
    begin = d.m.model_now(); d.m.model_buttons(LOUDER)
    while not d.take(1): d.tick()
    need(d.m.model_now() - begin < 70_000, 'slow'); need(notes(d)['result'] == 1, 'notes')


def windows_is_busy(new, old):
    """Reports that Windows does not take at once come later, in order, and none is lost."""
    d = new(S7040).start(); d.tick(5); d.refuse.add('submit')
    d.m.model_touch_keys(chip_bits(S7040, 'menu')); d.tick(10); d.refuse.clear(); d.tick(10); d.m.model_touch_keys(0); d.tick(5)
    need(keyboard(d) == [WIN, WIN | TAB, WIN, 0], 'menu'); d.wait(2100); d.tick(2); need(notes(d)['submit_failures'] >= 9, 'notes')


def light_does_not_answer(new, old):
    for what in ('chip', 'silent chip', 'bus busy', 'no event'):
        d = new(S7040, refuse=['event'] if what == 'no event' else []).start(); d.tick(5)
        if what == 'chip': d.m.model_fail(1, 0, 3, NAK)
        if what == 'silent chip': d.m.model_fail(1, 0, 2, SILENT)
        if what == 'bus busy': d.hold_bus(True)
        button(d, POWER); d.tick(10 if what == 'bus busy' else 0); need(d.light == 0x1f, f'{what}: dark'); touches(d)
        if what == 'bus busy': d.hold_bus(False); d.tick(3)
        d.wait(2100); d.tick(5); n = notes(d); need(n['light_failures'] and (n['lit'] == 1) == (what != 'no event'), f'{what}: {n}')
        d.take(1); button(d, POWER); need(d.light == (0x1f if what == 'no event' else 0), f'{what}: next press'); touches(d) if what == 'no event' else dead(d)


def light_stays_away(new, old):
    """It went off and does not come back at once: the driver goes on trying, whatever it is, and the touch screen works meanwhile."""
    for what in ('chip', 'bus busy'):
        d = new(S7040).start(); d.tick(5); button(d, POWER); need(d.light == 0, 'off')
        if what == 'chip': d.m.model_fail(1, 0, 200, NAK)
        else: d.hold_bus(True)
        d.m.model_buttons(POWER); d.tick(3); d.m.model_buttons(0); d.tick(5); need(d.light == 0, 'how?'); touches(d)
        d.wait(20_000 if what == 'chip' else 3000); need(d.light == 0, 'how?')
        if what == 'chip': need(d.m.model_transfers(1) < 90, f'{d.m.model_transfers(1)} attempts'); d.m.model_fail(1, 0, 0, 0)
        else: d.hold_bus(False)
        d.wait(1100); need(d.light == 0x1f, f'{what}: still dark')


def key_register_does_not_answer(new, old):
    """S7040: a failed read of the keys must not cost the touch screen: the firmware gives up for good when it finds the bus untidy."""
    for kind in (NAK, SILENT):
        for skip in (0, 1):         # the page or the register
            d = new(S7040).start(); d.tick(5)
            d.m.model_touch_keys(2); d.tick(3); need(keyboard(d) == [WIN], 'key')
            d.m.model_fail(4, skip, 3, kind | DRIVER_ONLY); d.tick(12); need(keyboard(d)[0] == 0, 'a key stays held'); need(d.m.model_bus4_ready() and not d.m.firmware_offline(), 'the firmware is lost')
            touches(d); d.m.model_touch_keys(0); d.tick(5); d.take(1); d.m.model_touch_keys(2); d.tick(4); need(keyboard(d) == [WIN], 'the keys do not come back')
    d = new(S7040).start(); d.tick(5); d.m.model_fail(4, 0, 10**6, NAK | DRIVER_ONLY); before = d.m.model_transfers(4); d.wait(60_000); need(not d.m.firmware_offline(), 'the firmware is lost')
    touches(d); d.wait(2100); need((notes(d)['kind'], notes(d)['result'], notes(d)['failures']) == (0, 7, 60), f'{notes(d)}')


def own_reading_fails(new, old, chips=OWN):
    """mXT: a few failed transfers end the touch, and it goes on. After many in a row the firmware reads again, without the keys."""
    for chip in chips:
        for kind in (NAK, SILENT):
            d = new(chip).start(); d.tick(5); home = chip_bits(chip, 'home')
            d.m.model_finger(0, 1, 100, 100); d.m.model_touch_keys(home); d.tick(4); d.take(0); d.take(1)
            d.m.model_fail(4, 0, 4, kind | DRIVER_ONLY); d.m.model_finger(0, 1, 200, 200); d.tick(7)
            need([r[1] for r in d.take(0)][:1] == [0], f'{CHIPS[chip]}: no lift'); d.m.model_finger(0, 0, 200, 200); d.m.model_touch_keys(0); d.tick(8); touches(d); d.take(1)
            d.m.model_finger(0, 1, 100, 100); d.tick(4); d.m.model_finger(0, 0, 100, 100); d.m.model_fail(4, 0, 1, kind | DRIVER_ONLY | LOST); d.tick(8); d.take(0)
            touches(d)      # although nobody has seen the lift
            d.m.model_touch_keys(home); d.tick(5); need(keyboard(d) == [WIN], 'keys'); d.m.model_touch_keys(0); d.tick(5)
            d.m.model_fail(4, 0, 10, kind | DRIVER_ONLY); d.m.model_finger(0, 1, 300, 300); d.tick(14); d.m.model_finger(0, 0, 300, 300); d.tick(6)
            need('MochaTouchState' in d.asked and not d.m.firmware_offline(), 'the firmware does not take over'); touches(d); touches(d)
            d.wait(2100); d.tick(2); need((notes(d)["kind"], notes(d)["result"], notes(d)["failures"]) == (0, 7, 15), f'{notes(d)}')


def chip_answers_later(new, old):
    """The first looks at the chip fail. The firmware reads it meanwhile, then the driver takes over, and samples are not taken for old ones."""
    for chip in (S7040, MXT_1664T, MXT_1066T_HID):
        d = new(chip); d.m.model_fail(4, 0, 2, NAK | DRIVER_ONLY); d.start(); d.tick(3)
        for _ in range(3): touches(d)
        d.wait(3000); touches(d); d.take(1); d.m.model_touch_keys(chip_bits(chip, 'home')); d.tick(4); need(keyboard(d) == [WIN], f'{CHIPS[chip]}: no keys')
        need(notes(d)['kind'] == (1 if chip == S7040 else 2) and not d.m.firmware_offline(), 'notes')


def clock_is_off(new, old):
    """Reading a controller without a clock stops the processor. The model takes every such access as a fault."""
    for chip in (S7040, MXT_1664T):
        d = new(chip).start(); d.tick(5); d.m.model_bus4_clock(0); d.m.model_finger(0, 1, 5, 5); d.tick(60); button(d, LOUDER); need(d.take(1)[-2:] == [bytes([2, UP]), bytes([2, 0])], 'volume keys')


def other_threads(new, old, chips=WITH_KEYS):
    """Windows takes the processor away for 30 ms again and again, also in the middle of a transfer. That is not a failed transfer."""
    for chip in chips:
        for every in (10, 31, 97, 263):
            d = new(chip); d.preempt = (every, 30_000); d.start(); d.tick(5)
            for _ in range(5): touches(d)
            d.m.model_touch_keys(chip_bits(chip, 'home')); d.tick(4); need(keyboard(d)[-1:] == [WIN], 'key'); d.wait(2100); d.tick(2); need(notes(d)['failures'] == 0, f'{CHIPS[chip]}: {notes(d)["failures"]} failures')


def many_fingers(new, old):
    """Ten fingers fill the queue of an mXT. The key message is behind them and still counts."""
    for chip in OWN:
        d = new(chip).start(); d.tick(5)
        for slot in range(10): d.m.model_finger(slot, 1, 100 + 100 * slot, 500)
        for slot in range(10): d.m.model_finger(slot, 0, 100 + 100 * slot, 500)
        d.m.model_touch_keys(chip_bits(chip, 'home')); d.tick(40); need(keyboard(d) == [WIN], f'{CHIPS[chip]}: key'); d.m.model_touch_keys(0); d.tick(4); touches(d)


def notes_are_rare(new, old):
    d = new(S7040).start(); d.tick(1); need(d.registry_writes == 1, 'the first tick writes')
    d.tick(200); need(d.registry_writes == 1, 'written again without news')
    for _ in range(100): button(d, LOUDER, 2)
    need(d.registry_writes == 2, f'{d.registry_writes} writes'); need(notes(d)['seen'] == SEEN['louder'], 'seen')


def notes_in_words(new, old):
    """What notes.py will say about the tablet."""
    chips = {S7040: ('新思 S7040（地址 0x20，F12）', '找到了按键；固件读触摸，驱动读三个触摸键'), S7040_NO_KEYS: ('新思 S7040', '芯片说自己没有按键；固件读触摸，三个触摸键不能用'),
             MXT_1664T: ('爱特梅尔 maXTouch 1664T（地址 0x4a，普通模式）', '找到了按键；驱动自己读触摸和三个触摸键'), MXT_1664T_KEYS_OFF: ('1664T', '芯片里的按键功能是关着的；固件读触摸'),
             MXT_1066T: ('1066T（地址 0x4a，普通模式）', '驱动自己读'), MXT_1066T_HID: ('1066T（地址 0x4a，HID 模式）', '驱动自己读'), NO_CHIP: ('触摸芯片: 不知道', '固件没找到触摸芯片')}
    for chip, expected in chips.items():
        d = new(chip); d.m.model_buttons(QUIETER); d.start(); d.tick(3)
        for text in (*expected, '认了的键: 没有', '还没有见过的键: 电源、音量加、音量减、菜单、主页、返回', '是输入，设置正确；驱动启动时按着的键: 音量减', '屏幕灯: 亮，开关过 0 次', '按键消息: 0 条'):
            need(text in words(d), f'{CHIPS[chip]}: {text!r} is not in\n{words(d)}')
    d = new(MXT_1066T).start(); d.tick(5); button(d, POWER); d.wait(2100); need('屏幕灯: 灭，开关过 1 次，原来的亮度 0x1f' in words(d), words(d))
    button(d, POWER); button(d, LOUDER); d.m.model_touch_keys(chip_bits(MXT_1066T, 'back')); d.tick(4); d.m.model_touch_keys(0); d.wait(2100); d.tick(2)
    for text in ('驱动也认了的键: 电源、音量加、返回', '还没有见过的键: 音量减、菜单、主页', '屏幕灯: 亮，开关过 2 次，原来的亮度 0x1f', '按键消息: 6 条'): need(text in words(d), f'{text!r} is not in\n{words(d)}')
    d.power_off(); d.power_on(); d.tick(2); need('认了的键: 没有' in words(d), 'the record is that of the last run')
    d = new(S7040).start(); d.tick(3); need('按键灯: 亮过 1 次，寄存器正确' in words(d) and '固件留下的: 时钟关\n' in words(d), words(d))
    d = new(S7040); d.m.model_pwm(0, 1, 0, 0, 0, 8); d.start(); d.tick(3); need('固件留下的: 时钟关、在复位\n' in words(d), words(d))
    d = new(S7040); d.m.model_pwm(1, 0, 0, ctypes.c_uint(0x81000001), 0, 8); d.start(); d.tick(3); need('固件留下的: 时钟开，第 2 路在用' in words(d), words(d))
    d = new(S7040, refuse=['map lights']).start(); d.tick(3); need('按键灯: 不能用，驱动没拿到寄存器' in words(d) and '自己的显示: 开着，报过 1 次' in words(d), words(d))
    d.display(0); d.wait(2100); need('自己的显示: 关着，报过 2 次' in words(d) and '屏幕灯: 灭' in words(d), words(d)); d = new(S7040, refuse=['display']).start(); d.tick(3); need('自己的显示: 没有报过' in words(d), words(d))
    d = new(S7040, refuse=['map']).start(); d.tick(3); need('按键没有启用: 驱动没拿到寄存器' in words(d) and '0xc000009a' in words(d), words(d))
    d = new(S7040, refuse=['keys']).start(); d.tick(3); need('按键没有启用: Windows 没有接受按键设备' in words(d), words(d))


def quick(new, old):
    """How long one tick keeps the processor, in the time of the model."""
    slow = {}
    for chip in WITH_KEYS:
        d = new(chip).start(); d.tick(3); first = d.slow; d.slow = 0; d.m.model_finger(0, 1, 9, 9); d.m.model_touch_keys(7); d.tick(20); slow[CHIPS[chip]] = (first, d.slow)
        need(first < 60_000 and d.slow < 6000, f'{slow}')
    return slow


PARTS = {same_touch_screen: CHIPS, own_reading_fails: OWN, other_threads: WITH_KEYS}
TESTS = [v for v in list(globals().values()) if callable(v) and getattr(v, '__module__', '') == __name__ and v.__code__.co_varnames[:2] == ('new', 'old')]

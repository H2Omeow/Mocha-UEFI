#!/usr/bin/python3 -B
"""Do the tests notice a mistake? Host only.

Makes one mistake at a time in a copy of the sources, links that driver, and runs the test that has to refuse it. A driver that passes is
a gap in the tests. Prints what the test said.

defects.py [WORD...]     all, or those whose name contains one of the words; about a minute for all
defects.py --write       all, and stores the answers in defects.json
--prefix FOLDER          a wine prefix to use again, as for build.py
"""
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build
import check

KEYS, CHIP, BOARD, DEVICE = 'keys/keys.c', 'keys/chip.c', 'keys/board.c', 'keys/keydev.c'
DRIVER, PACKET, DECODER = 'touch/vhf/driver.c', 'touch-platform/mocha_touch_packet.c', 'touch/mocha_touch_decoder.c'
RANDOM = 'random'
DEFECTS = {     # name: test, file, what is there, what is there instead
    'every bounce of a contact counts': ('bouncing', KEYS, 'same = ~(buttons ^ k->last);', 'same = ~0u;'),
    'a key that is held at the start counts': ('held_at_the_start', KEYS, 'k->ignore = raw; ', 'k->ignore = 0; '),
    'touch keys count under a hand': ('hand_on_the_screen', KEYS, 'if (finger || !k->light) k->ignore', 'if (!k->light) k->ignore'),
    'touch keys count in the dark': ('screen_off_and_on', KEYS, 'if (finger || !k->light) k->ignore', 'if (finger) k->ignore'),
    'the task view opens and closes while Menu is held': ('every_key', KEYS, 'if (pressed & KEY_MENU) k->macro', 'if (held & KEY_MENU) k->macro'),
    'letting go after a long press switches the light off': ('shut_down', KEYS, 'k->light = k->used = k->off_sent = 1;', 'k->light = k->off_sent = 1;'),
    'the shutdown is asked for again and again': ('shut_down', KEYS, '(held & KEY_POWER) && !k->off_sent &&', '(held & KEY_POWER) &&'),
    'Menu and Back are swapped on the mXT1664T': ('every_key', CHIP, 'c->variant == 0x04 ? reversed : usual;', 'c->variant == 0x05 ? reversed : usual;'),
    'a failed transfer leaves the bus untidy': ('key_register_does_not_answer', CHIP, '    ++c->streak;\n    (void)reset_bus();\n', '    ++c->streak;\n'),
    'the same, while the driver looks at the chip': ('chip_answers_later', CHIP, 'if (ret && ret != -EINVAL) (void)reset_bus();', ''),
    'an S7040 without answer is asked for ever': ('key_register_does_not_answer', CHIP, 'GIVE_UP_AFTER 60u', 'GIVE_UP_AFTER 60000u'),
    'an mXT without answer is kept': ('own_reading_fails', CHIP, 'MXT_GIVE_UP_AFTER 10u', 'MXT_GIVE_UP_AFTER 10000u'),
    'switched off keys are waited for': ('who_reads_the_chip', CHIP, '(c->control & 3) != 3', '0'),
    'the time limit counts from the first word': ('other_threads', PACKET, '\tbegin = mt_ticks();\n\tfor (spins', '\tfor (spins'),
    'the clock is looked at after the registers': ('other_threads', PACKET, '\t\tif (late)\n', '\t\tif (mt_ticks() - begin >= hw->timeout_ticks)\n'),
    'key messages of an mXT are not understood': ('many_fingers', DECODER, '\tif (state.key_id && msg[0] == state.key_id) {', '\tif (0) {'),
    'a finger stays after a failed transfer': ('own_reading_fails', DECODER, '\tfor (i = 0; i < MAX_CONTACTS; ++i) state.contacts[i].down = 0;\n\tstate.keys', '\t(void)i;\n\tstate.keys'),
    'nonsense in the table of an mXT is believed': (RANDOM, DECODER, 'if (!info[6] || info[6] > 128) return 0;', ''),
    'touches count behind the dark screen': ('screen_off_and_on', DRIVER, '    if (!device->keys.keys.light) p->contact.wait_for_lift = 1;\n', ''),
    'a finger from the dark counts': ('finger_and_the_light', DRIVER, 'p->contact.wait_for_lift = p->contact.have_sample && p->contact.last_sample.down;', 'p->contact.wait_for_lift = 0;'),
    'the first touch after a stop in the dark is lost': ('stopped_in_the_dark', DRIVER, '    if (!device->keys.keys.light) device->poll.contact.wait_for_lift = 0;\n', ''),
    'the numbers of two readers are compared': ('own_reading_fails', DRIVER, '        mocha_stop(p, start, emit_report, device);\n', ''),
    'without the keys there is no touch screen': ('without_the_keys', DRIVER, '(void)mocha_keydev_create(', 'status = mocha_keydev_create('),
    'a firmware without touch is asked all the time': ('without_touch_in_the_firmware', DRIVER, '++device->skipped >= MT_IDLE_MS / MT_POLL_MS', '1'),
    'the light stays off when Windows stops the device': ('stopped_in_the_dark', DEVICE, '        k->dark_streak = 0;\n        follow_light(k);\n', '        k->dark_streak = 0;\n'),
    'a light that did not go off is taken as off': ('light_does_not_answer', DEVICE, 'k->lit = UNKNOWN;', 'k->lit = DARK;'),
    'a press waits for the next attempt': ('light_does_not_answer', DEVICE, '    if (!k->keys.light) k->dark_streak = 0; ', '    '),
    'the light is given up': ('light_stays_away', DEVICE, 'if (k->dark_streak > 50 && ++k->dark_streak % 50) return;', 'if (k->dark_streak > 50) return;'),
    'a report that Windows refused is lost': ('windows_is_busy', DEVICE, '            return FALSE;\n        }\n        k->sent[i]', '        }\n        k->sent[i]'),
    'the notes are written all the time': ('notes_are_rare', DEVICE, 'FIELD_OFFSET(MOCHA_KEY_NOTES, reports)', 'sizeof(*n)'),
    'the driver waits for the audio driver without end': ('light_does_not_answer', BOARD, 'Executive, KernelMode, FALSE, &wait)', 'Executive, KernelMode, FALSE, NULL)'),
    'the lines keep their other function': ('every_key', BOARD, '(LINES << 8) | LINES);', 'LINES << 8);'),
    'the busy sign is believed at the start of a message': ('light_however_the_bus_is_left', BOARD, '    if ((get(b->i2c, 0x60) & 0xff) != 0x80) return', '    if (get(b->i2c, 0x1c) & 0x100) return STATUS_DEVICE_BUSY;\n    if ((get(b->i2c, 0x60) & 0xff) != 0x80) return'),
    'the busy sign is believed at its end': ('light_however_the_bus_is_left', BOARD, 'if (have && (irq & 0x80) && ', 'if (have && (irq & 0x80) && !(get(b->i2c, 0x1c) & 0x100) && '),
    'the controller keeps what somebody else has left': ('light_however_the_bus_is_left', BOARD, '    put(b->car, 0x300, I2C1);\n', ''),
    'the backlight chip stays on in the dark': ('screen_off_and_on', BOARD, '(on || (control & LIGHT_KEEPS))', '(on)'),
    'the backlight chip stays off': ('screen_off_and_on', BOARD, '(on || (control & LIGHT_KEEPS))', '(!on && (control & LIGHT_KEEPS))'),
    'a chip that forgets is switched off': ('chip_that_forgets', BOARD, '(on || (control & LIGHT_KEEPS))', '(1)'),
    'no pause for the backlight chip': ('screen_off_and_on', BOARD, '        KeDelayExecutionThread(KernelMode, FALSE, &wait);\n', ''),
    'nobody looks whether the chip has taken it': ('light_message_is_lost', BOARD, '    if (NT_SUCCESS(status)) status = transfer(b, reg, &now, TRUE);\n    return NT_SUCCESS(status) && now != value ? STATUS_DEVICE_DATA_ERROR : status;', '    (void)now; return STATUS_SUCCESS;'),
    'a sound keeps the screen lit': ('sound_begins', DEVICE, 'if (status == STATUS_DEVICE_BUSY && ++k->waits < WAITS) return;', ''),
    'the light stays on when Windows switches its display off': ('windows_switches_its_display_off', KEYS, '        k->light = 0;\n        k->windows = DISPLAY_ASLEEP;', '        k->windows = DISPLAY_ASLEEP;'),
    'it does not come back with that display': ('windows_switches_its_display_off', KEYS, '        if (k->by_windows) k->light = 1;\n', ''),
    'it comes back against the power key': ('windows_switches_its_display_off', KEYS, '        if (k->by_windows) k->light = 1;\n', '        k->light = 1;\n'),
    'a display that is off when Windows starts counts': ('windows_switches_its_display_off', KEYS, 'display == DISPLAY_OFF && k->windows == DISPLAY_AWAKE', 'display == DISPLAY_OFF && k->windows != DISPLAY_ASLEEP'),
    'after the timeout of Windows one press is not enough': ('windows_switches_its_display_off', KEYS, 'if (!k->light || k->windows == DISPLAY_ASLEEP) {', 'if (!k->light) {'),
    'the key and the timeout of Windows at the same moment': (RANDOM, KEYS, 'k->light = k->by_windows = 0;', 'k->light = 0;'),
    'Windows calls a driver that is gone': ('windows_switches_its_display_off', DEVICE, '    if (k->display_handle) (void)PoUnregisterPowerSettingCallback(k->display_handle);\n', ''),
    'the lights of the touch keys never go out': ('key_lights', KEYS, 'k->glow = k->light && now - k->touched < KEYS_GLOW_MS;', 'k->glow = k->light;'),
    'they shine below a dark screen': ('key_lights', KEYS, 'k->glow = k->light && now', 'k->glow = now'),
    'they go out under a resting finger': ('key_lights', KEYS, 'if (finger || held) k->touched = now;', 'if (held) k->touched = now;'),
    'they stay on when Windows stops the device': ('key_lights', DEVICE, '    mocha_keys_stop(&k->keys);\n    follow_glow(k);\n', '    mocha_keys_stop(&k->keys);\n'),
    'their controller has no clock': ('key_lights_and_the_firmware', BOARD, '    put(b->car, 0x320, PWM);\n', ''),
    'their controller stays in reset': ('key_lights_and_the_firmware', BOARD, '    put(b->car, 0x304, PWM);\n', ''),
    'the clock of another channel is changed': ('key_lights_and_the_firmware', BOARD, 'others = (b->glow_found[2] | b->glow_found[4] | b->glow_found[5]) & PWM_RUNS;', 'others = 0;'),
    'their speed does not fit a clock of others': ('key_lights_and_the_firmware', BOARD, 'b->pwm_scale = others ? 15 : 1;', 'b->pwm_scale = 1;'),
    'their pin keeps its other function': ('key_lights_and_the_firmware', BOARD, 'bits(b->pins, PIN_GLOW, 0x3f, 0); ', '                                  '),
    'their pin stays a GPIO': ('key_lights_and_the_firmware', BOARD, 'put(b->gpio, H_MODE + MASKED, LINE_GLOW << 8); ', ''),
    'without the registers of the lights the driver writes to nowhere': ('key_lights_and_the_firmware', BOARD, 'if (b->pwm) put(b->pwm, PWM_CHANNEL(1),', 'put(b->pwm, PWM_CHANNEL(1),'),
    'the bus of the backlight has no clock': ('light_however_the_bus_is_left', BOARD, '    put(b->car, 0x320, I2C1);\n', ''),
}


def spoil(file, was, now):
    def change(root):
        path = root / file
        text = path.read_text()
        build.need(text.count(was) == 1, f'{file}: {text.count(was)} times {was!r}')
        path.write_text(text.replace(was, now))
    return change


def noticed(test, folder, model):
    """What the test says about this driver, or None if it likes it."""
    chips = [[c] for c in check.scenarios.PARTS.get(getattr(check.scenarios, test, None), [])] or [[]]
    try:
        if test == RANDOM: return next((r for r in (check.job(('', check.random_part, (folder / 'random', n))) for n in range(4)) if not r[1]), (0, 0, None))[2]
        for part in chips: check.scenario(test, folder, model, *([part] if part else []))
    except AssertionError as e: return str(e)
    return None


def main():
    words = [a for a in sys.argv[1:] if not a.startswith('--')]
    prefix = None
    if '--prefix' in sys.argv: prefix = Path(sys.argv[sys.argv.index('--prefix') + 1]).resolve(); words.remove(sys.argv[sys.argv.index('--prefix') + 1])
    names = [n for n in DEFECTS if not words or any(w in n for w in words)]
    build.inputs()
    answers = {}
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-keys-defects-') as tmp, ProcessPoolExecutor(7) as tests:
        work = Path(tmp)
        model = check.compile_model(work)
        with build.Compiler(work, prefix) as compiler, ThreadPoolExecutor(7) as pool:
            (work / 'good-tree').mkdir()
            good = compiler.driver(build.tree(work / 'good-tree'), 'good')[0].parent

            def one(item):
                number, name = item
                test, file, was, now = DEFECTS[name]
                root = work / f'tree-{number}'
                root.mkdir()
                build.tree(root, change=spoil(file, was, now))
                if test == RANDOM:
                    folder = work / f'random-{number}'; folder.mkdir()
                    check.compile_random(root, folder / 'random')
                else: folder = compiler.driver(root, f'driver-{number}', base=(good, {file}))[0].parent
                return name, test, tests.submit(noticed, test, folder, model).result()
            for name, test, answer in pool.map(one, enumerate(names)):
                answers[name] = answer
                print('noticed' if answer else 'NOT NOTICED', f'{name} ({test}):', (answer or '').strip().splitlines()[-1:] or '', flush=True)
    missed = [n for n, a in answers.items() if not a]
    if '--write' in sys.argv:
        build.need(not missed and len(answers) == len(DEFECTS), 'nothing stored')
        store = {n: dict(test=DEFECTS[n][0], file=DEFECTS[n][1], noticed=a.strip().splitlines()[-1][:200]) for n, a in answers.items()}
        (build.HERE / 'defects.json').write_text(json.dumps(dict(label='离线', patch_sha256=build.sha(build.PATCH.read_bytes()), src_sha256={p.name: build.sha(p.read_bytes()) for p in build.SRC},
                                                              scripts_sha256={p.name: build.sha(p.read_bytes()) for p in (build.HERE / 'defects.py', build.HERE / 'check.py', *sorted(check.TESTS.iterdir())) if p.is_file()},
                                                              defects=store), indent=1, ensure_ascii=False) + '\n')
    print(f'{len(answers) - len(missed)} of {len(answers)} noticed')
    return bool(missed)


if __name__ == '__main__':
    sys.exit(main())

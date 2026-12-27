#!/usr/bin/python3 -B
"""Do the tests notice a mistake? Host only.

Makes one mistake at a time in a copy of the sources, links that driver, and runs the test that has to refuse it. A driver that passes is
a gap in the tests. Prints what the test said.

defects.py [WORD...]     all, or those whose name contains one of the words; about a minute for all
defects.py --write       all, and stores the answers in defects.json
--prefix FOLDER          a wine prefix to use again, as for build.py
"""
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import sys
import tempfile
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import check
build = check.build

BUS, LEVEL, RULES, DEVICE, LIMITS, DRIVER = 'battery/bus2.c', 'battery/level.c', 'battery/level.h', 'battery/batdev.c', 'battery/batdev.h', 'touch/vhf/driver.c'
USERS = {RULES: {LEVEL, DEVICE, DRIVER}, LIMITS: {DEVICE, DRIVER}}
HISTORY = 'level'       # tests/test_level.py
DEFECTS = {     # name: test, file, what is there, what is there instead
    # what Windows gets to know
    'one wrong answer counts': ('near_the_end', RULES, 'LEVEL_READINGS = 3,', 'LEVEL_READINGS = 1,'),
    'a small wrong step counts near the end': ('near_the_end', LEVEL, '(percent >= LEVEL_LOW && apart(', '(apart('),
    'every step counts at once': ('near_the_end', RULES, 'LEVEL_STEP = 3,', 'LEVEL_STEP = 100,'),
    'a gauge that starts again is believed too soon': ('gauge_starts_again', RULES, 'LEVEL_LOW_READINGS = 10,', 'LEVEL_LOW_READINGS = 3,'),
    'the first level of all is believed too soon': ('first_look', LEVEL, '(!l->present || apart(percent, l->percent) > LEVEL_STEP)', '(l->present && apart(percent, l->percent) > LEVEL_STEP)'),
    'empty with the voltage of a full cell': ('gauge_starts_again', LEVEL, 'if (percent < LEVEL_LOW && r->mv >= LEVEL_LOW_MV) percent = LEVEL_LOW;', ''),
    'a battery that is not there': ('nonsense', LEVEL, '(r->flags & 8) && ', ''),
    'flags that are all ones': ('nonsense', LEVEL, 'r->flags != 0xffff && ', ''),
    'more than full': ('nonsense', LEVEL, 'r->percent <= 100 && ', ''),
    'no voltage': ('nonsense', LEVEL, 'r->mv >= 2500 && ', ''),
    'too much voltage': ('nonsense', LEVEL, ' && r->mv <= 4600', ''),
    'nonsense between two readings is overlooked': (HISTORY, LEVEL, '        if (r->gauge) l->agree = 0;\n', ''),
    'a lost message begins the count again': (HISTORY, LEVEL, 'if (r->gauge) l->agree = 0;', 'l->agree = 0;'),
    'readings that wander off agree': (HISTORY, LEVEL, 'apart(percent, l->next) <= 1 ?', 'apart(percent, l->next) <= 20 ?'),
    'a silent gauge is a battery for ever': ('chips_are_silent', LEVEL, 'l->present = l->agree = 0;', 'l->agree = 0;'),
    'a battery goes with the first lost message': ('one_message_is_lost', RULES, 'LEVEL_MISSES = 6,', 'LEVEL_MISSES = 1,'),
    'old misses count': (HISTORY, LEVEL, '    l->misses = 0;\n', ''),
    'the size of a percent changes': ('gauge_starts_again', LEVEL, 'if (!l->present) l->unit =', 'l->unit ='),
    'the size of a percent is made of anything': (HISTORY, LEVEL, 'r->full >= 1000 && r->full <= 10000 ?', '1 ?'),
    'a tablet that feeds a device is on line': ('plug', LEVEL, ' && r->status >> 6 != 3', ''),
    'a plug without power is on line': ('plug', LEVEL, '(r->status & 4) && ', ''),
    'a full battery is charged': ('plug', LEVEL, 'charge == 1 || charge == 2 ?', 'charge ?'),
    'a slow charge is none': ('first_look', LEVEL, 'charge == 1 || charge == 2 ?', 'charge == 2 ?'),
    'every contact of the plug counts': ('plug', LEVEL, 'if (input == l->input_seen) l->input', 'l->input'),
    'a weak supply is not told': ('weak_supply', LEVEL, 'else if (l->drain == LEVEL_READINGS)', 'else if (0)'),
    'the current from before the plug counts': ('weak_supply', LEVEL, 'l->drain = 0, l->state = LEVEL_DISCHARGING;', 'l->state = LEVEL_DISCHARGING;'),
    'a small current counts': ('weak_supply', RULES, 'LEVEL_CLEAR_MA = 50,', 'LEVEL_CLEAR_MA = 40,'),
    'a rate that contradicts the state': ('weak_supply', LEVEL, 'return (int)0x80000000;', 'return rate;'),
    'without the charger nobody knows': ('chips_are_silent', LEVEL, 'else if (l->ma <= -LEVEL_CLEAR_MA) l->input = l->input_seen = 0;', ''),
    'the same in the other direction': ('chips_are_silent', LEVEL, 'else if (l->ma >= LEVEL_CLEAR_MA) l->input = l->input_seen = LEVEL_ON_LINE | LEVEL_CHARGING;', ''),
    'the current decides at once': (HISTORY, RULES, 'LEVEL_CHARGER_MISSES = 3,', 'LEVEL_CHARGER_MISSES = 1,'),
    'a change of the state is no news': (HISTORY, LEVEL, 'was.state != l->state || ', ''),
    # the bus
    'the controller has no clock': ('as_the_firmware_leaves_it', BUS, '    put(b->car, 0x328, I2C2);\n', ''),
    'the controller stays in reset': ('as_the_firmware_leaves_it', BUS, '    put(b->car, 0x30c, I2C2);\n', ''),
    'the controller keeps what was left in it': ('one_message_is_lost', BUS, '    put(b->car, 0x308, I2C2);\n', ''),
    'the controller has the clock of the firmware': ('as_the_firmware_leaves_it', BUS, '    bits(b->car, SOURCE, SOURCE_MASK, SOURCE_20_MHZ);\n', ''),
    'the clock line keeps its other function': ('as_the_firmware_leaves_it', BUS, '    if ((get(b->pins, PIN_CLOCK) & PIN_MASK) != PIN_RIGHT) bits(b->pins, PIN_CLOCK, PIN_MASK, PIN_RIGHT);\n', ''),
    'the data line keeps its other function': ('as_the_firmware_leaves_it', BUS, '    if ((get(b->pins, PIN_DATA) & PIN_MASK) != PIN_RIGHT) bits(b->pins, PIN_DATA, PIN_MASK, PIN_RIGHT);\n', ''),
    'the lines stay GPIOs': ('as_the_firmware_leaves_it', BUS, '    put(b->gpio, T_MODE_MASKED, T_LINES << 8);', '    '),
    'the other lines of the port are changed': ('as_the_firmware_leaves_it', BUS, 'T_LINES << 8);', '0xff << 8);'),
    'the controller is read without a clock': ('as_the_firmware_leaves_it', BUS, 'b->found[3] == 5 ? get(b->i2c, BUS) : 0;', 'get(b->i2c, BUS);'),
    'no pause for the gauge': ('small_and_quick', BUS, '    KeStallExecutionProcessor(PAUSE_US);\n    status', '    status'),
    'a gauge that holds the clock is given up': ('slow_gauge', BUS, '#define LIMIT_MS 200 ', '#define LIMIT_MS 100 '),
    'a dead bus is waited for without end': ('chips_are_silent', BUS, '        if (late) break;\n', '        (void)late;\n'),
    'the processor is kept busy while the bus is silent': ('chips_are_silent', BUS, 'if (i < 50) {', 'if (i < 50000) {'),
    'the clock is looked at after the registers': ('busy_processor', BUS, '        if (late) break;\n', '        if (KeQueryInterruptTime() - begin >= LIMIT_MS * 10000ull) break;\n        (void)late;\n'),
    'after a failure the controller is used as it is': ('one_message_is_lost', BUS, '        b->ready = FALSE;                           /*', '        /*'),
    'a silent chip and a dead bus are the same': ('chips_are_silent', BUS, 'if (irq & 0x3c) {', 'if (0) {'),
    'the charger is asked for two bytes': ('small_and_quick', DEVICE, 'CHIP_CHARGER, CHARGER_STATUS, 1, &value)', 'CHIP_CHARGER, CHARGER_STATUS, 2, &value)'),
    'the faults of the charger are read': ('small_and_quick', DEVICE, 'CHARGER_ID = 0x0a', 'CHARGER_ID = 0x09'),
    # the questions of Windows
    'the time that is left cannot be asked': ('first_look', DEVICE, '    case BatteryEstimatedTime:\n        answer.number = BATTERY_UNKNOWN_TIME; ', '    case BatteryEstimatedTime:\n        return STATUS_INVALID_DEVICE_REQUEST; '),
    'a tag that is over is answered': ('other_requests', DEVICE, 'l->present && tag == b->tag;', 'l->present;'),
    'a battery that comes back has its old tag': ('nonsense', DEVICE, '            ++b->tag;\n', '            b->tag = 1;\n'),
    'more is written than fits': ('other_requests', DEVICE, '    if (length < size) return STATUS_BUFFER_TOO_SMALL;\n', '    (void)length;\n'),
    'Windows shuts down with a third left': ('first_look', DEVICE, 'DefaultAlert1 = 5 * l.unit;', 'DefaultAlert1 = 33 * l.unit;'),
    'it is not the battery of the system': ('first_look', DEVICE, '        answer.information.Capabilities = BATTERY_SYSTEM_BATTERY;\n', ''),
    'the current has the wrong sign': ('first_look', DEVICE, 'r->ma = (SHORT)current;', 'r->ma = (SHORT)-(SHORT)current;'),
    'nobody tells Windows about a change': ('plug', DEVICE, '    if (!news) return;\n', '    return;\n'),
    'a request that battc.sys does not know is lost': ('other_requests', DEVICE, 'return *status != STATUS_NOT_SUPPORTED;', 'return TRUE;'),
    'the power meter has no answers': ('other_requests', DEVICE, '(kind != FILE_DEVICE_BATTERY && kind != FILE_DEVICE_PMI)', 'kind != FILE_DEVICE_BATTERY'),
    # when
    'the gauge is asked in every round': ('small_and_quick', LIMITS, 'BATTERY_GAUGE_ROUNDS = 5,', 'BATTERY_GAUGE_ROUNDS = 1,'),
    'a doubt waits for the usual time': ('first_look', DEVICE, '!b->until_gauge || mocha_level_doubt(&b->level);', '!b->until_gauge;'),
    'a dead bus is asked twice in a round': ('chips_are_silent', DEVICE, 'return status != STATUS_IO_TIMEOUT;', 'return TRUE;'),
    # the life of the device
    'the rounds go on after the stop': ('stop_and_start', DEVICE, '    WdfTimerStop(b->timer, TRUE);\n', ''),
    'a round starts the timer again while the device stops': ('timer_is_due_while_it_stops', DEVICE, '    b->polling = FALSE;\n', ''),
    'after a stop the old battery is still there': ('stop_and_start', DEVICE, '    mocha_level_init(&b->level);\n', ''),
    'the battery does not know of the stop': ('stop_and_start', DRIVER, '    mocha_batdev_stop(&device->battery);\n', ''),
    'the registers stay mapped': ('stop_and_start', DRIVER, '    mocha_batdev_close(&device->battery);\n', ''),
    'battc.sys does not know that the device goes': ('taken_away', DEVICE, '    if (battery) (void)BatteryClassUnload(battery); ', '    (void)battery; '),
    'battc.sys is asked after its end': ('taken_away', DEVICE, '    b->battery = NULL;\n    WdfWaitLockRelease(b->class_lock);\n    if (battery)', '    WdfWaitLockRelease(b->class_lock);\n    if (battery)'),
    'without the battery there is no touch screen': ('refused', DRIVER, '(void)mocha_batdev_create(', 'status = mocha_batdev_create('),
    'what battc.sys refuses is used': ('refused', DEVICE, '    if (!NT_SUCCESS(status)) b->battery = NULL;\n', '    if (!NT_SUCCESS(status)) b->battery = b;\n'),
    'without its registers the battery is asked': ('refused', DEVICE, 'if (!b->timer || !b->bus.i2c) return;', 'if (!b->timer) return;'),
    # the notes
    'the notes are written all the time': ('notes_are_rare_with_trouble', DEVICE, 'now - b->written < BATTERY_WRITE_AGAIN_MS || ', ''),
    'a counter alone is worth a write': ('notes_are_rare', DEVICE, 'FIELD_OFFSET(MOCHA_BATTERY_NOTES, asked)', 'sizeof(*n)'),
    'the last notes are lost': ('notes_in_words', DEVICE, '    WdfTimerStop(b->timer, TRUE);\n    write_notes(b, TRUE);\n', '    WdfTimerStop(b->timer, TRUE);\n'),
    'the first lines of the diary are lost': ('notes_in_words', DEVICE, 'n->lines < DIARY_FIRST ? n->lines : DIARY_FIRST + (n->lines - DIARY_FIRST) % (DIARY - DIARY_FIRST)', 'n->lines % DIARY'),
    'a silent gauge fills the diary': ('notes_are_rare_with_trouble', DEVICE, 'if (r->asked && l->misses && l->misses < LEVEL_MISSES) why', 'if (r->asked && l->misses) why'),
}


def spoil(file, was, now):
    def change(root):
        path = root / file
        text = path.read_text()
        build.need(text.count(was) == 1, f'{file}: {text.count(was)} times {was!r}')
        path.write_text(text.replace(was, now))
    return change


def noticed(test, folder, model, battc):
    """What the test says about this driver, or None if it likes it. And the seconds."""
    begin = time.time()
    try:
        if test == HISTORY: check.test_level.main(folder, range(150), folder / 'src')
        else:
            for part in check.battery.PARTS.get(getattr(check.battery, test), [None]): check.scenario(test, folder, model, battc, *([part] if part is not None else []))
    except AssertionError as e: return str(e) or 'an assertion', time.time() - begin
    return None, time.time() - begin


def main():
    words = [a for a in sys.argv[1:] if not a.startswith('--')]
    prefix = None
    if '--prefix' in sys.argv: prefix = Path(sys.argv[sys.argv.index('--prefix') + 1]).resolve(); words.remove(sys.argv[sys.argv.index('--prefix') + 1])
    names = [n for n in DEFECTS if not words or any(w in n for w in words)]
    build.keys.inputs()
    answers = {}
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-battery-defects-') as tmp, ProcessPoolExecutor(8) as tests:
        tests.submit(int).result()       # starts all processes now: a copy of a program with several threads can hang
        work = Path(tmp)
        model, battc = check.battery.compile_battery_model(work), check.the_real_battc(work)
        with build.Compiler(work, prefix) as compiler, ThreadPoolExecutor(8) as pool:
            good = compiler.battery(build.tree(work / 'good-tree'), 'good')[0].parent

            def one(item):
                number, name = item
                test, file, was, now = DEFECTS[name]
                if test == HISTORY:
                    folder = work / f'level-{number}'
                    (folder / 'src').mkdir(parents=True)
                    for n in (LEVEL, RULES): (folder / 'src' / Path(n).name).write_bytes((work / 'good-tree' / n).read_bytes())
                    spoil(Path(file).name, was, now)(folder / 'src')
                else: folder = compiler.battery(build.tree(work / f'tree-{number}', change=spoil(file, was, now)), f'driver-{number}', base=(good, USERS.get(file, {file})))[0].parent
                return name, test, *tests.submit(noticed, test, folder, model, battc).result()
            for f in as_completed([pool.submit(one, item) for item in enumerate(names)]):
                name, test, answer, seconds = f.result()
                answers[name] = answer
                print('noticed' if answer else 'NOT NOTICED', f'{name} ({test}, {seconds:.0f} s):', (answer or '').strip().splitlines()[-1:] or '', flush=True)
    missed = [n for n, a in answers.items() if not a]
    if '--write' in sys.argv:
        build.need(not missed and len(answers) == len(DEFECTS), 'nothing stored')
        store = {n: dict(test=DEFECTS[n][0], file=DEFECTS[n][1], noticed=a.strip().splitlines()[-1][:200]) for n in DEFECTS for a in [answers[n]]}
        (build.HERE / 'defects.json').write_text(json.dumps(dict(label='离线', patch_sha256=build.sha(build.PATCH.read_bytes()), src_sha256={p.name: build.sha(p.read_bytes()) for p in build.SRC},
                                                              scripts_sha256={p.name: build.sha(p.read_bytes()) for p in (build.HERE / 'defects.py', build.HERE / 'check.py', *sorted(check.TESTS.iterdir())) if p.is_file()},
                                                              defects=store), indent=1, ensure_ascii=False) + '\n')
    print(f'{len(answers) - len(missed)} of {len(answers)} noticed')
    return bool(missed)


if __name__ == '__main__':
    sys.exit(main())

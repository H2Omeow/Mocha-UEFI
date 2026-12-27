#!/usr/bin/python3 -B
"""Do the tests notice a mistake? Host only.

Makes one mistake at a time in a copy of the sources, links that driver, and runs the test that has to refuse it. A driver that passes is
a gap in the tests. Prints what the test said.

defects.py [WORD...]     all, or those whose name contains one of the words; two minutes for all
defects.py --write       all, and stores the answers in defects.json
--prefix FOLDER          a wine prefix to use again, as for build.py
"""
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import importlib.util
_spec = importlib.util.spec_from_file_location('mocha_usb_otg_1_check', Path(__file__).resolve().parent / 'check.py')
check = sys.modules['mocha_usb_otg_1_check'] = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(check)
build = check.build

LOGIC, RULES, PMIC, PORT, DEVICE, LIMITS, BUS, DRIVER, ASL = 'usb/supply.c', 'usb/supply.h', 'usb/pmic.c', 'usb/port.c', 'usb/usbdev.c', 'usb/usbdev.h', 'battery/bus2.c', 'touch/vhf/driver.c', 'USB1.asl'
USERS = {RULES: {LOGIC, DEVICE, DRIVER, PORT}, LIMITS: {DEVICE, DRIVER}}
SUPPLY, UBOOT, REFUSES, RESET = 'supply', 'uboot', 'refuses', 'reset'      # tests/test_supply.py and tests/test_table.py
DEFECTS = {     # name: test, file, what is there, what is there instead
    # 5 V
    'without an adapter': (SUPPLY, LOGIC, 'if (l->id != ID_GROUND && (l->id != ID_UNKNOWN || s->id_lost >= SUPPLY_LOST || s->phase == SUPPLY_OFF)) return WHY_NO_ADAPTER;', ''),
    'one look at the contact is enough': (SUPPLY, RULES, 'SUPPLY_GROUND = 2,', 'SUPPLY_GROUND = 1,'),
    'every adapter is one': ('loose_contact', DEVICE, '*id == PMIC_ID_OPEN ? ID_OPEN : ID_OTHER', '*id == PMIC_ID_OPEN ? ID_OPEN : ID_GROUND'),
    'against another power': (SUPPLY, LOGIC, 'if (l->bus && power(l)) return WHY_POWER;', ''),
    'with an empty battery': ('battery_is_low', RULES, 'SUPPLY_START_PERCENT = 20', 'SUPPLY_START_PERCENT = 16'),
    'until the battery is empty': ('battery_is_low', RULES, 'SUPPLY_STOP_PERCENT = 15', 'SUPPLY_STOP_PERCENT = 5'),
    'with a battery that nobody knows': ('battery_is_low', LOGIC, '!l->battery || l->percent', 'l->percent'),
    'it goes on while the charger is silent': (SUPPLY, LOGIC, 'if (s->lost >= SUPPLY_LOST) return failed(s, l, WHY_SILENT);\n        if (l->bus) s->odd', 'if (l->bus) s->odd'),
    'it goes on while the power chip is silent': (SUPPLY, LOGIC, 's->id_lost >= SUPPLY_LOST || ', ''),
    'it tries again and again': ('overload', LOGIC, 'if (++s->tries >= SUPPLY_TRIES) s->blocked = 1;', ''),
    'it tries again at once': (SUPPLY, LOGIC, 's->paused = 1;', 's->paused = 0;'),
    'it never tries again': ('overload', LOGIC, 's->blocked = s->tries = 0;', 's->tries = 0;'),
    'old failures count for ever': ('overload', LOGIC, 'if (s->tries && past(l->now, s->since) >= SUPPLY_FINE_MS) s->tries = 0;', ''),
    'one wrong byte ends it': ('wrong_bytes', DEVICE, 'u->state.phase == SUPPLY_OFF ? ask(u, 8, &l->status) : ask_sure(u, 8, &l->status);', 'ask(u, 8, &l->status);'),
    'one wrong byte about the contact ends it': ('wrong_bytes', PMIC, 'if (NT_SUCCESS(status) && *id != p->id_last) status = in_sure(p, MORE, ID_ANSWER, id);', ''),
    'an end is believed': (SUPPLY, LOGIC, '    default:\n        if (!l->bus || told_to(l) || feeds(l)) return ACT_CUT;\n', '    default:\n'),
    'what was left on stays on': ('left_on', LOGIC, 'if (told_to(l) || feeds(l)) return cut(s, WHY_LEFT_ON);', ''),
    '1.3 A': ('adapter', DEVICE, '(BQ_RESETS | BQ_MODE | BQ_MORE)) | BQ_BOOST | BQ_KICK', '(BQ_RESETS | BQ_MODE)) | BQ_BOOST | BQ_KICK'),
    'the chip is not asked again before the order': ('power_in_the_last_moment', DEVICE, 'if (!ask(u, 8, &status) || (status & (BQ_SOURCE | BQ_GOOD))) return;', '(void)status;'),
    'the watch of the chip stays off': ('adapter', DEVICE, 'if (!(l->timer & BQ_WATCH)) {', 'if (0) {'),
    'nobody tells the watch': ('adapter', DEVICE, 'if (act == ACT_NOTHING && mocha_supply_kick', 'if (0 && mocha_supply_kick'),
    'the watch is told once': ('adapter', DEVICE, 'if (tell(u, 1, (UCHAR)((l.config & ~BQ_RESETS) | BQ_KICK))) (void)tell', 'if (0) (void)tell'),
    'the watch is told too seldom': ('adapter', RULES, 'SUPPLY_KICK_MS = 8000,', 'SUPPLY_KICK_MS = 45000,'),
    'the watch stays on': ('adapter', DEVICE, '| (u->watch_before & BQ_WATCH))); ++i) ;', '| BQ_WATCH_40)); ++i) ;'),
    'an input that sleeps goes on sleeping': ('asleep', DEVICE, 'if ((l->input & BQ_ASLEEP) && !tell(u, 0, (UCHAR)(l->input & ~BQ_ASLEEP))) return;', ''),
    'the pin stays on': ('chips_are_silent', DEVICE, 'if (u->pmic.pin_ours) (void)mocha_pmic_pin(&u->pmic, FALSE);', ''),
    'the pin is not put back': ('adapter', DEVICE, 'for (i = 0; i < 3 && !NT_SUCCESS(mocha_pmic_pin_back(&u->pmic)); ++i) ;', 'u->pmic.pin_ours = FALSE;'),
    'the mode is not put back': ('adapter', DEVICE, '| (before & (BQ_MODE | BQ_MORE)))', '| BQ_CHARGE | BQ_MORE)'),
    'one answer is enough for a write': ('wrong_bytes', DEVICE, 'if (first == second && first != 0xff) {', 'if (1) { second = first;'),
    'all ones are an answer': ('wrong_bytes', DEVICE, 'first == second && first != 0xff', 'first == second'),
    # chargers
    'a computer is a charger': ('computers_and_others', LOGIC, 'l->port != PORT_CHARGER || ', ''),
    'an unknown plug is a charger': ('port_is_not_open', PORT, 'return PORT_UNKNOWN;', 'return PORT_CHARGER;'),
    'a sign on the data lines is a charger': ('computers_and_others', PORT, 'return PORT_DIVIDER;', 'return PORT_CHARGER;'),
    'more than 1.5 A': (SUPPLY, RULES, 'LIMIT_LAST = 5,', 'LIMIT_LAST = 6,'),
    'in one step': (SUPPLY, LOGIC, 'want = now + 1 < LIMIT_FIRST ? LIMIT_FIRST : now + 1;', 'want = s->ceiling;'),
    'the steps are too quick': (SUPPLY, LOGIC, 'if (s->own && past(l->now, s->raised) < LIMIT_STEP_MS) return ACT_NOTHING;', ''),
    'a small charger is asked again and again': ('small_chargers', LOGIC, 's->ceiling = s->limit - 1;', '(void)0;'),
    'the next charger is a small one too': ('small_chargers', RULES, 'LIMIT_NEW_MS = 10000,', 'LIMIT_NEW_MS = 100000000,'),
    'a warm battery gets more': ('too_warm', RULES, 'LIMIT_WARM = 3182', 'LIMIT_WARM = 3400'),
    'a cold battery gets more': ('too_warm', RULES, 'LIMIT_COLD = 2782,', 'LIMIT_COLD = 2482,'),
    'a computer after a charger gets the same': (SUPPLY, LOGIC, 's->own = s->looked = 0;\n        s->power_since', 's->own = 0;\n        s->power_since'),
    'a plug that changes while the chip is silent': ('swap_in_a_silence', LOGIC, '} else if (gap) {', '} else if (0) {'),
    'the limit stays without the plug': ('wall_charger', LOGIC, '        s->limit = s->before;\n        return ACT_LIMIT;\n    }\n    if (!s->powered)', '        s->own = 0;\n        return ACT_NOTHING;\n    }\n    if (!s->powered)'),
    'the lowest voltage of the plug changes': ('wall_charger', DEVICE, 'l->input & ~(BQ_ASLEEP | BQ_LIMIT)', 'l->input & 0'),
    'the look at the data lines goes on': ('wall_charger', PORT, '(before & ~DETECT_ON) | DETECT_OFF', '(before & ~DETECT_ALL) | DETECT_ON'),
    'the controller is asked without a clock': ('port_is_not_open', PORT, "if (!p->usb || !(get(p->car, 0x010) & USBD) || (get(p->car, 0x004) & USBD)) return FALSE;", 'if (!p->usb) return FALSE;'),
    'the transceiver has no clock and is asked': ('port_is_not_open', PORT, 'return (get(p->usb, WRAPPER) & (WRAPPER_NEEDS | WRAPPER_RESET)) == WRAPPER_NEEDS;', 'return TRUE;'),
    'a port in the wrong mode is asked': ('port_is_not_open', PORT, ' || (get(p->usb, MODE) & 3) != HOST', ''),
    # the bus of the power chip
    'without the lock it goes too': ('no_lock', PMIC, '    if (!NT_SUCCESS(status)) return status;\n    wait.QuadPart', '    if (!NT_SUCCESS(status)) return STATUS_SUCCESS;\n    wait.QuadPart'),
    'the lock is not waited for': ('graphics_uses_the_bus', PMIC, 'if (KeWaitForSingleObject(p->lock, Executive, KernelMode, FALSE, &wait) != STATUS_SUCCESS) return STATUS_DEVICE_BUSY;', '(void)KeWaitForSingleObject(p->lock, Executive, KernelMode, FALSE, &wait);'),
    'the lock is not given back': ('adapter_at_the_start', PMIC, '    KeSetEvent(p->lock, IO_NO_INCREMENT, FALSE);\n    if (NT_SUCCESS(status)) p->failures = 0;', '    if (NT_SUCCESS(status)) p->failures = 0;'),
    'the lock stays open': ('adapter_at_the_start', PMIC, '    if (p->lock_handle) (void)ZwClose(p->lock_handle);\n    p->i2c', '    p->i2c'),
    'the bus is used as it is': ('bus_in_another_state', PMIC, 'if (bus_free(p)) return STATUS_SUCCESS;', 'return STATUS_SUCCESS;'),
    'an error is left in the bus': ('one_message_is_lost', PMIC, 'put(p->i2c, 0x5c, get(p->i2c, 0x5c) | 3);', ''),
    'a silent power chip is asked for ever': ('power_chip_is_dead', PMIC, '#define PMIC_GIVE_UP 10', '#define PMIC_GIVE_UP 1000000000'),
    'the contact is read too early': ('nothing_in_the_plug', PMIC, '#define ID_SETTLE_MS 300 ', '#define ID_SETTLE_MS 0 '),
    'the contact stays switched on': ('nothing_in_the_plug', DEVICE, ' && NT_SUCCESS(mocha_pmic_id_back(&u->pmic))', ''),
    'the other pins change': ('other_pins', PMIC, 'status = in_sure(p, MORE, PIN_DIR, &dir);', 'status = in(p, MORE, PIN_DIR, &dir);'),
    # the life of the device
    'the 5 V stay on after the stop': ('stops_while_it_feeds', DRIVER, '    mocha_usbdev_stop(&device->usb);\n', ''),
    'the order at the stop is not repeated': ('one_message_is_lost', LIMITS, 'USB_END_TRIES = 12', 'USB_END_TRIES = 2'),
    'a round starts the timer again while the device stops': ('timer_is_due_while_it_stops', DEVICE, '    u->polling = FALSE;\n', ''),
    'the round and the battery use the bus together': ('threads', DEVICE, '    (void)WdfWaitLockAcquire(u->battery->round_lock, NULL);\n    if (u->polling) {', '    if (u->polling) {'),
    'the registers stay mapped': ('adapter_at_the_start', DRIVER, '    mocha_usbdev_close(&device->usb);\n', ''),
    'without the bus it runs': ('refused', DEVICE, '    if (!u->timer || !u->battery->bus.i2c) return;\n    u->started', '    if (!u->timer) return;\n    u->started'),
    'without the plug there is no touch screen': ('refused', DRIVER, '(void)mocha_usbdev_create(', 'status = mocha_usbdev_create('),
    # the notes
    'the notes are written all the time': ('notes_are_rare', DEVICE, 'FIELD_OFFSET(MOCHA_USB_NOTES, rounds)', 'sizeof(*n)'),
    'the last notes are lost': ('stops_while_it_feeds', DEVICE, '    write_notes(u, TRUE);\n', ''),
    'the first lines of the diary are lost': ('notes_in_words', DEVICE, 'n->lines < USB_FIRST_LINES ? n->lines : USB_FIRST_LINES + (n->lines - USB_FIRST_LINES) % (USB_LINES - USB_FIRST_LINES)', 'n->lines % USB_LINES'),
    'the fault is not in the notes': ('overload', DEVICE, 'u->fault = (USHORT)(first << 8 | second);', ';'),
    # the table
    'the numbers for another crystal': (REFUSES, ASL, 'If ((OSCC >> 26) != 0x20)', 'If (Zero)'),
    'a clock that is off': (REFUSES, ASL, '(Local0 & 0xA0100000) || ', '(Local0 & 0x20100000) || '),
    'another frequency': (REFUSES, ASL, ' || (((Local0 >> 8) & 0x03FF) != (Local1 * 80))', ''),
    'an override that is off': (REFUSES, ASL, 'If ((Local0 & 0x01000000) && ((Local0 & 0x40200000) != 0x40200000))', 'If (Zero)'),
    'a dead transceiver is shown to Windows': (REFUSES, ASL, '                        ECLR = 0x00400000\n                        Return (Zero)', '                        Break'),
    'a wrong delay': (UBOOT, ASL, '0x00200BC0', '0x00200B40'),
    'old bits stay in a delay': (UBOOT, ASL, '0xFF80003F', '0xFF83003F'),
    'the reset is forgotten': (UBOOT, ASL, '                RSET = 0x00400000\n                Stall (2)\n                RCLR', '                RCLR'),
    'the power stays off': (UBOOT, ASL, 'XCV1 = XCV1 & 0xFFFFFFEA', 'XCV1 = XCV1 & 0xFFFFFFFE'),
    'it is not a host': (UBOOT, ASL, 'UMOD = UMOD | 0x03 ', 'UMOD = UMOD | 0x02 '),
    'each question begins again': (UBOOT, ASL, '                        DONE = One\n', '                        DONE = Zero\n                        Return (0x0F)\n'),
    'after a reset it is no host': (RESET, ASL, 'UMOD = (Local0 & 0xFFFF0000) | 0x03', 'UMOD = (Local0 & 0xFFFF0000) | 0x02'),
    'a sleeping port is written': (RESET, ASL, 'If (((SUSP & 0x18C0) == 0x10C0) &&', 'If (((SUSP & 0x1880) == 0x1080) &&'),
}


def spoil(file, was, now):
    def change(root):
        path = root / file; text = path.read_text(); build.need(text.count(was) == 1, f'{file}: {text.count(was)} times {was!r}'); path.write_text(text.replace(was, now))
    return change


def noticed(test, folder, model, battc):
    """What the test says about this driver, or None if it likes it. And the seconds."""
    begin = time.time()
    try:
        if test == SUPPLY:
            for seed in range(3): check.test_supply.part(seed, 120, check.test_supply.library(folder, folder / 'supply.c'))
        elif test in (UBOOT, REFUSES): (check.test_table.same_as_uboot if test == UBOOT else check.test_table.refuses)(folder, range(4), folder / ASL)
        elif test == RESET: check.test_table.after_a_reset(folder, folder / ASL)
        else:
            for part in check.plug.PARTS.get(getattr(check.plug, test), [None]): check.scenario(test, folder, model, battc, part)
    except AssertionError as e: return str(e) or 'an assertion', time.time() - begin
    return None, time.time() - begin


def main():
    given, prefix = sys.argv[1:], None
    if '--prefix' in given: n = given.index('--prefix'); prefix = Path(given[n + 1]).resolve(); del given[n:n + 2]
    words = [a for a in given if not a.startswith('--')]; names = [n for n in DEFECTS if not words or any(w in n for w in words)]
    build.battery.keys.inputs(); answers = {}
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-usb-defects-') as tmp, ProcessPoolExecutor(9) as tests:
        list(tests.map(int, range(9)))      # starts the processes now: a copy of a program with several threads can hang
        work = Path(tmp); model, battc = check.plug.compile_usb_model(work), check.old.the_real_battc(work)
        with build.Compiler(work, prefix) as compiler, ThreadPoolExecutor(9) as pool:
            good = compiler.plug(build.tree(work / 'good-tree'), 'good')[0].parent

            def one(item):
                number, name = item; test, file, was, now = DEFECTS[name]
                if test in (SUPPLY, UBOOT, REFUSES, RESET):
                    folder = work / f'alone-{number}'; folder.mkdir()
                    if file == ASL: shutil.copyfile(build.ASL, folder / ASL); spoil(ASL, was, now)(folder)
                    else:
                        for n in ('supply.c', 'supply.h'): shutil.copyfile(build.HERE / 'src' / n, folder / n)
                        spoil(Path(file).name, was, now)(folder)
                else: folder = compiler.plug(build.tree(work / f'tree-{number}', change=spoil(file, was, now)), f'driver-{number}', base=(good, USERS.get(file, {file})))[0].parent
                return name, test, *tests.submit(noticed, test, folder, model, battc).result()
            for f in as_completed([pool.submit(one, item) for item in enumerate(names)]):
                name, test, answer, seconds = f.result(); answers[name] = answer
                print('noticed' if answer else 'NOT NOTICED', f'{name} ({test}, {seconds:.0f} s):', ((answer or '').strip().splitlines() or [''])[-1][:200], flush=True)
    missed = [n for n, a in answers.items() if not a]
    if '--write' in sys.argv:
        build.need(not missed and len(answers) == len(DEFECTS), 'nothing stored')
        (build.HERE / 'defects.json').write_text(json.dumps(dict(label='离线', patch_sha256=build.sha(build.PATCH.read_bytes()), asl_sha256=build.sha(build.ASL.read_bytes()), src_sha256={p.name: build.sha(p.read_bytes()) for p in build.SRC},
                                                              scripts_sha256={p.name: build.sha(p.read_bytes()) for p in (build.HERE / 'defects.py', build.HERE / 'check.py', *sorted(check.TESTS.iterdir())) if p.is_file()},
                                                              defects={n: dict(test=DEFECTS[n][0], file=DEFECTS[n][1], noticed=answers[n].strip().splitlines()[-1][:200]) for n in DEFECTS}), indent=1, ensure_ascii=False) + '\n')
    print(f'{len(answers) - len(missed)} of {len(answers)} noticed')
    return bool(missed)


if __name__ == '__main__':
    sys.exit(main())

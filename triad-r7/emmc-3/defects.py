#!/usr/bin/python3 -B
"""Do the tests notice a mistake? Each defect here is put into a copy of the sources, and the test that is named with it has to refuse the result. Host only.

defects.py [WORDS…] [--prefix FOLDER]     only defects with one of these words in their name; prefix: as for build.py
defects.py --write                        stores the answers in defects.json too; a minute and a half
"""
from concurrent.futures import ThreadPoolExecutor
import ctypes
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'tests'))
import play
from play import machine, scenarios, test_core

build = scenarios.notes.module('mocha_emmc_3_build', HERE / 'build.py')
need = build.need
GATE, CLOCK, BOARD, TABLE = range(4)            # the parts of tests/test_core.py
CORE, DRIVER = 'core.c', 'emmc.c'

# Name: the test (a part of test_core, or scenarios of which one has to notice it), the file, what is there, and what is there instead.
DEFECTS = {
    # ---- what may reach the chip ----
    'any byte of the chip can be changed': (GATE, CORE, 'case POWER_CLASS: return GATE_SEND;\n    default: return GATE_REFUSE;', 'case POWER_CLASS: return GATE_SEND;\n    default: return GATE_SEND;'),
    'changes what the tablet boots from': (GATE, CORE, 'return value & 7 ? GATE_REFUSE : GATE_STATUS;', 'return GATE_SEND;'),
    'data goes to the chip': (GATE, CORE, 'if (c->write) return GATE_WRITE;', 'if (c->write) return GATE_SEND;'),
    'a command that erases goes to the chip': (GATE, CORE, 'case 38: case 42: return GATE_WRITE;', 'case 42: return GATE_WRITE;\n    case 38: return GATE_SEND;'),
    'the rest of the argument does not matter': (GATE, CORE, 'case 13: return c->argument & 0xffff ? GATE_REFUSE : GATE_SEND;', 'case 13: return GATE_SEND;'),
    'asks an eMMC what only SD cards know': (GATE, CORE, 'if (c->app) return GATE_SILENT;', ''),
    'an old error counts for a new command': (GATE, CORE, 'status & 0xe4380000', 'status & 0xe4f80000'),
    'the bus test writes past its buffer': (GATE, CORE, 'if (length >= 2) { data[0] = 0xaa; data[1] = 0x55; }', '{ data[0] = 0xaa; data[1] = 0x55; }'),
    # ---- the clock ----
    'a bit too fast': (CLOCK, CORE, 'base_hz / wanted + (base_hz % wanted ? 1 : 0)', 'base_hz / wanted'),
    'the upper bits of the divider are in the wrong place': (CLOCK, CORE, '(code & 0x300) >> 2', '(code & 0x300) >> 4'),
    'faster than the timing allows': (CLOCK, CORE, 'high_speed ? 52000 : 26000', '52000'),
    # ---- the words of the board ----
    'reads past the end of the words': (BOARD, CORE, 'if (left - 4 < room) return -1;', ''),
    'a similar name is good enough': (BOARD, CORE, '    return !text[i];\n}\n\nstatic int find_chip', '    return 1;\n}\n\nstatic int find_chip'),
    'an odd width is taken': (BOARD, CORE, 'if (v != 4 && v != 8) return DSD_VALUE; s->width = v;', 's->width = v;'),
    # ---- the partition table ----
    'a table that belongs somewhere else': (TABLE, CORE, 'if (get64(data + T_HERE) != sector) return TABLE_ELSEWHERE;', ''),
    'entries beyond the end of the chip': (TABLE, CORE, 'if (!entries || entries >= sectors || entries + emmc_table_sectors(t) > sectors)', 'if (!entries)'),
    'entries that do not fit their checksum': (TABLE, CORE, ' || emmc_crc(v->entries, length) != t->crc) return 0;', ') return 0;'),
    'partitions over each other': (TABLE, CORE, ' || taken(v->entries, i, first, last)', ''),
    'a partition over the second table': (TABLE, CORE, 'if (shorter) last = sectors - VIEW_BACK - 1;', ''),
    'Windows offers to format the partitions of Android': (TABLE, CORE, 'memcpy(e + E_TYPE, recovery, 16);', ''),
    'Windows remembers the letters of the first version': (TABLE, CORE, 'v->entries[i * VIEW_ENTRY + E_ID + 13] ^= 0xa5;', ';'),
    'the partitions are not marked': (TABLE, CORE, '0x8000000000000001', '1'),
    'two partitions with the same number': (TABLE, CORE, 'if (known(v->entries, i, e + E_ID))', 'if (0 && known(v->entries, i, e + E_ID))'),
    'the entry that only points to a newer table counts': (TABLE, CORE, 'if (e[4] == 0xee || !first', 'if (!first'),
    'looks for the table beyond the end of the chip': (TABLE, CORE, 's->table > 1 && s->table < z->sectors', 's->table > 1'),
    'a sector of the second table is missing': (TABLE, CORE, 'if (sector >= v->sectors - VIEW_BACK) return', 'if (sector > v->sectors - VIEW_BACK) return'),

    # ---- the start ----
    'touches a register before the clock is on': (['tablet 4096'], DRIVER, '    status = emmc_board_clock(s, &hz);', '    (VOID)look_at_controller(s, 0);\n    status = emmc_board_clock(s, &hz);'),
    'goes on without the method for the clock': (['no_clock no method'], 'board.c', ' && !(s->settings.chip->flags & CHIP_BOARD_CLOCK)) status', ') status'),
    'believes any frequency': (['no_clock zero'], 'board.c', 'if (*hz < 1000000 || *hz > 416000000) { *hz = 0; status = STATUS_DEVICE_CONFIGURATION_ERROR; }', ''),
    'goes on although the board says something wrong': (['no_clock other chip'], 'board.c', 'if (s->notes.settings_error != DSD_OK) status = STATUS_DEVICE_CONFIGURATION_ERROR;', ''),
    'takes an empty answer of ACPI': (['no_clock empty'], 'board.c', 'if (io.Information < sizeof(*head) || head->Signature != ACPI_EVAL_OUTPUT_BUFFER_SIGNATURE || head->Length > io.Information || head->Length < sizeof(*head))\n        return STATUS_DEVICE_CONFIGURATION_ERROR;', ''),
    'does not wait for ACPI': (['slow_acpi #1', 'slow_acpi #2'], 'board.c', 'if (status == STATUS_PENDING) {', 'if (FALSE) {'),
    'every controller has the new divider': (['others old'], DRIVER, 's->wide = version >= 2;', 's->wide = TRUE;'),
    'always eight lines': (['others four lines'], DRIVER, 's->settings.width = s->can & CAN_8 ? 8 : 4;', 's->settings.width = 8;'),
    'always 3.3 V': (['others 1.8 V'], DRIVER, '(s->can & CAN_33 ? POWER_33 : s->can & CAN_30 ? POWER_30 : POWER_18)', 'POWER_33'),
    'does not listen to the frequency of the board': (['said'], DRIVER, 'if (!hz) hz = s->settings.clock_hz;', ''),
    'does not listen to the limit of the board': (['said'], DRIVER, 'emmc_speed(khz, s->fast, most)', 'emmc_speed(khz, s->fast, 0)'),
    'nothing is cleaned up when the start fails': (['fails IoConnectInterruptEx'], DRIVER, 'if (miniport->SlotExtensionList[i]) stop((EmmcSlot *)miniport->SlotExtensionList[i]->PrivateExtension);', ';'),
    # ---- the identification ----
    'gives up while the chip wakes up': (['sleepy 300'], DRIVER, 'ASK_AGAIN = 20', 'ASK_AGAIN = 0'),
    'the clock goes out before it is stable': (['tablet 4096'], DRIVER, '!(read16(s, R_CLOCK) & CLOCK_STABLE)', 'FALSE'),
    'the high speed bit on a Tegra': (['tablet 4096'], DRIVER, 's->fast && !(s->settings.chip->flags & CHIP_NO_HIGH_SPEED_BIT)', 's->fast'),
    'the delays are lost with a reset': (['tablet 4096'], DRIVER, 'if (NT_SUCCESS(status)) prepare(s); }', '}'),
    'the controller has another width than the chip': (['tablet 4096'], DRIVER, 'if (width != s->chip_width) return STATUS_SUCCESS;', ''),
    'answers by itself without asking the chip': (['tablet 4096'], DRIVER, 'if (!s->address) return STATUS_DEVICE_NOT_READY;', 'if (gate == GATE_STATUS) return STATUS_SUCCESS;'),
    'long answers are read at one place': (['tablet 4096'], DRIVER, 'read32(s, R_RESPONSE + 4 * i)', 'read32(s, R_RESPONSE)'),
    # ---- the partition table on the chip ----
    'the table of the tablet goes to Windows as it is': (['tablet 4096 0 1'], DRIVER, 'if (usual && s->settings.table <= 1) return', 'if (usual) return'),
    'a PC loses its drive letters': (['usual PC'], DRIVER, 'if (usual && s->settings.table <= 1) return', 'if (FALSE) return'),
    'a table of the old kind is forgotten': (['usual old'], DRIVER, 'return usual ? LOOK_USUAL : result;', 'return result;'),
    'does not look for the table': (['tablet 4096'], DRIVER, 'if (width != 1) look_once(s);', ''),
    'one bad read and the table is gone': (['bad_start data crc 17 0'], DRIVER, 'for (i = 0; i < 3; ++i) if (NT_SUCCESS(status = command_now(s, 17,', 'for (i = 0; i < 1; ++i) if (NT_SUCCESS(status = command_now(s, 17,'),
    'counts sectors where the chip counts bytes': (['small'], DRIVER, 's->looked || s->size.sectors <= COUNTS_BYTES || ', 's->looked || '),
    'every sector of a read is like the first': (['tablet 4096'], DRIVER, 'emmc_view_sector(&s->view, s->sector++)', 'emmc_view_sector(&s->view, s->sector)'),
    # ---- reading ----
    'only small requests': (['reads'], DRIVER, 'MOST_BLOCKS = 2048', 'MOST_BLOCKS = 128'),
    'asks for sectors that the chip does not have': (['reads'], DRIVER, 'if (index != 8 && s->size.sectors > COUNTS_BYTES && (argument >= s->size.sectors || c->BlockCount > s->size.sectors - argument)) return STATUS_NONEXISTENT_SECTOR;', ''),
    'nobody ends a long read': (['reads'], DRIVER, 'mode |= MODE_STOP;', ';'),
    'reads the port before a block is there': (['said', 'reads'], DRIVER, 'if (!block_ready(s, n ? NEXT_BLOCK_US : 0)) break;', ''),
    'an end that came early is forgotten': (['ends early #1', 'ends early #2'], DRIVER, 'if (s->early & EVENT_DONE) return STATUS_SUCCESS;', ''),
    'an end between two phases is forgotten': (['wander #1', 'wander #2', 'wander #3', 'wander #4'], DRIVER, '            s->early |= events & EVENT_DONE;\n', ''),
    'takes away an event that the driver itself waits for': (['neighbour #1', 'neighbour #2', 'neighbour #3'], DRIVER, '!ReadAcquire(&s->ready) || s->polling', '!ReadAcquire(&s->ready)'),
    # ---- when something goes wrong ----
    'a broken block counts as good': (['fault bad block', 'fault bad block #1', 'fault bad block 3', 'fault bad block 3 #1'], DRIVER, '    if (errors) {\n', '    if (FALSE) {\n'),
    'the chip says no, and nobody listens': (['fault error bit'], DRIVER, 'if (emmc_status_errors(answer)) return STATUS_IO_DEVICE_ERROR; break;', 'break;'),
    'an error between two phases is forgotten': (['wander #1', 'wander #2', 'wander #3', 'wander #4'], DRIVER, 'if (!NT_SUCCESS(status) && NT_SUCCESS(s->trouble)) s->trouble = status;', ''),
    'the chip goes on with a read that failed': (['fault data crc 3'], DRIVER, 'if (type == SdResetTypeDat && s->open) stop_reading(s);', ''),
    'stops a read that has never begun': (['fault deaf'], DRIVER, 'if (NT_SUCCESS(command_now(s, 13, s->address, ANSWER_R1, NULL)) && (read32(s, R_RESPONSE) & R1_STATE) == R1_WAITS) return;', ''),
    'the failed request stays with the driver': (['fault silence'], DRIVER, '        s->active = NULL;\n        s->transfer = NULL;\n        active = NULL;', '        active = NULL;'),
    'gives a request back twice': (['late end #1', 'late end #2', 'late end #3', 'late ready #1', 'late answer #1'], DRIVER, 'if (give) SdPortCompleteRequest(r, status);', 'SdPortCompleteRequest(r, status);'),
    'a result in the last moment is still given back': (['late end True #1', 'late end True #2', 'late end True #3'], DRIVER, 'PATIENCE_DATA_MS = 10000, TOO_LATE_MS = 100', 'PATIENCE_DATA_MS = 20000, TOO_LATE_MS = 100'),
    'the timer of the port runs on after an error': (['crowded data crc 11000', 'crowded bad answer 1500 16'], DRIVER, 'return KeCancelTimer(timer);', ';'),
    'the timer is stopped, but nobody asks whether it was too late': (['late end #1', 'late end #2', 'late end #3', 'late ready #1', 'late answer #1'], DRIVER, 'return KeCancelTimer(timer);', '{ KeCancelTimer(timer); return TRUE; }'),
    'waits for a timer that was never started': (['untimed'], DRIVER, 'if (slot && slot[SLOT_NO_TIMERS]) return TRUE;', ''),
    'stops a timer that it does not know': (['late end True #1'], DRIVER, 'timer->Header.Type == IS_TIMER && ', ''),
    'a command without an answer is not sent again': (['wakes mute 16 0'], DRIVER, 'SEND_AGAIN = 3', 'SEND_AGAIN = 0'),
    'never gets slower': (['crc_storm'], DRIVER, 'CRC_LIMIT = 3', 'CRC_LIMIT = 100'),
    'as fast as before after a rest': (['crc_storm'], DRIVER, 'if (s->notes.slower && (!most || most > SAFE_KHZ)) most = SAFE_KHZ;', 'if (s->notes.slower && s->resetting) most = SAFE_KHZ;'),
    # ---- writing ----
    'Windows does not hear that it cannot write': (['writes True'], DRIVER, 'return TRUE;                /* Windows hears', 'return FALSE;               /* Windows hears'),
    'a write comes back as done': (['writes False'], CORE, 'if (c->write) return GATE_WRITE;', 'if (c->write) return GATE_STATUS;'),
    # ---- the device goes ----
    'can be disabled while Windows runs': (['goes at work'], DRIVER, 'BOOLEAN question = minor == IRP_MN_QUERY_REMOVE_DEVICE || minor == IRP_MN_QUERY_STOP_DEVICE;', 'BOOLEAN question = FALSE;'),
    'nothing below the controller can go either': (['goes at work'], DRIVER, 'if (s && question) {', 'if (question) {'),
    'goes on when the device has gone': (['goes remove', 'goes surprise'], DRIVER, '    if (s) stop(s);\n    irp->IoStatus', '    irp->IoStatus'),
    'the port hears that a controller goes': (['two #2', 'beside False cannot start', 'beside False goes at once'], DRIVER, 'if (minor != IRP_MN_REMOVE_DEVICE || (next', 'if (s) stop(s);\n    if (TRUE || (next'),
    'Windows can unload the driver': (['beside True cannot be added'], DRIVER, '    ((PDRIVER_OBJECT)driver)->DriverUnload = NULL;\n', ''),
    'stays on the device below': (['goes remove'], DRIVER, '    IoDetachDevice(next);\n', ''),
    'the chip is taken for a controller': (['goes remove'], DRIVER, 'return d == device ? NULL : d;', 'return d;'),
    'the controller may still interrupt': (['goes surprise'], DRIVER, '        write32(s, R_SIGNALS_ON, 0);\n        write32(s, R_EVENTS_ON, 0);\n    }\n    emmc_notes_stop', '    }\n    emmc_notes_stop'),
    'leaves its thread behind': (['goes remove'], DRIVER, '    emmc_notes_stop(s);\n    if (s->board)', '    if (s->board)'),
    'keeps the device below for good': (['goes remove'], DRIVER, 'if (s->board) { ObDereferenceObject(s->board); s->board = NULL; }', 's->board = NULL;'),
    'leaves a handle open with every record': (['goes remove'], 'notes.c', '    ZwClose(key);\n', ''),
}


def core(part, folder):
    ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)          # some of them have to crash: no report about it, that takes ten seconds
    test_core.SRC, test_core.STRICT = folder, False; n, error = test_core.part(part, 1)
    if error: raise AssertionError(error)


def main():
    words = sys.argv[1:]; write = '--write' in words; prefix = None
    if '--prefix' in words: at = words.index('--prefix'); prefix = Path(words[at + 1]).resolve(); del words[at:at + 2]
    words = [w for w in words if w != '--write']; names = [n for n in DEFECTS if not words or any(w in n for w in words)]; since = time.time()
    need(names and not (write and words), 'nothing to do')
    for n in names: need(isinstance(DEFECTS[n][0], int) or set(DEFECTS[n][0]) <= set(scenarios.CASES), 'no such scenario: ' + n)
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-emmc-defects-') as tmp:
        work, folders = Path(tmp), {}
        for i, n in enumerate(names):
            _, file, was, now = DEFECTS[n]; folders[n] = folder = work / f'src-{i}'; shutil.copytree(HERE / 'src', folder); text = (folder / file).read_text()
            need(text.count(was) == 1, f'{n}: {text.count(was)} times in {file}'); (folder / file).write_text(text.replace(was, now))
        drivers = {n: i for i, n in enumerate(names) if not isinstance(DEFECTS[n][0], int)}; images = {}
        if drivers:
            with build.Compiler(work, prefix) as compiler, ThreadPoolExecutor(6) as pool:
                good = compiler.emmc(HERE / 'src', 'good')[0].parent
                made = {n: pool.submit(compiler.emmc, folders[n], f'driver-{i}', (good, {DEFECTS[n][1]})) for n, i in drivers.items()}
                images = {n: f.result()[0].read_bytes() for n, f in made.items()}
            print(f'{len(images)} drivers after {time.time() - since:.0f} s', flush=True)
        files = machine.files_of(build.card.target_file, b''); prepared, jobs, answers = play.prepare(files), [], {}
        for n in names:
            if n in images: jobs += [((n, s), play.scenario, (s, dict(files, driver=images[n]), prepared)) for s in DEFECTS[n][0]]
            else: jobs.append(((n, 'core'), core, (DEFECTS[n][0], folders[n])))
        for (n, test), (fine, said, _) in play.run(jobs, 7).items():
            if not fine and n not in answers: answers[n] = test, (said.strip().splitlines() or ['?'])[-1][:200]
    for n in names: print('noticed    ' if n in answers else 'NOT NOTICED', n, *([f'({answers[n][0]}):', answers[n][1]] if n in answers else []), flush=True)
    if write:
        need(len(answers) == len(DEFECTS), 'nothing stored')
        scripts = [HERE / 'defects.py', HERE / 'notes.py', *sorted((HERE / 'tests').glob('*.py'))]
        store = {n: dict(test=t, file=DEFECTS[n][1], noticed=said) for n in DEFECTS for t, said in [answers[n]]}
        (HERE / 'defects.json').write_text(json.dumps(dict(label='离线', src_sha256={p.name: build.sha(p.read_bytes()) for p in build.SRC}, scripts_sha256={p.name: build.sha(p.read_bytes()) for p in scripts}, defects=store), indent=1, ensure_ascii=False) + '\n')
    print(f'{len(answers)} of {len(names)} noticed in {time.time() - since:.0f} s'); return len(answers) < len(names)


if __name__ == '__main__':
    sys.exit(main())

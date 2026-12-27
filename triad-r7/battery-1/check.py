#!/usr/bin/python3 -B
"""Does the driver with the battery work, as far as this computer can tell? Host only: no tablet, no card, no virtual machine.

  battery     the linked ARM file runs together with battc.sys of 15035, on a model of the two chips (tests/battery_scenarios.py says what has
              to happen, tests/bus2.c is the model)
  keys        the scenarios of ../keys-2 again, while the battery runs beside them
  windows     15035 has every imported function, and its own parser reads the report descriptor in the file
  level       level.c against the rules in its header, written down a second time (tests/test_level.py)
  notes       notes.py finds the record in a registry of the card (a copy on this computer, the record is put into a copy of that)

What ../keys-2/check.py does with the sources alone (random hands and chips, the older touch tests) is not repeated: these sources are the same.

check.py [FOLDER]     the driver in FOLDER, normally that of build.py --write; about a minute
check.py --write      stores the results in checks.json too
"""
from concurrent.futures import ProcessPoolExecutor
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TESTS = HERE / 'tests'
sys.path.insert(0, str(TESTS))
import importlib.util


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = sys.modules[name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = load('mocha_battery_1_build', HERE / 'build.py')
import battery_scenarios as battery
sys.path[:0] = [str(HERE.parent / 'keys-2'), str(HERE.parent / 'keys-2/tests')]
keys = load('mocha_keys_2_check', HERE.parent / 'keys-2/check.py')
import test_level

need = keys.need


def make(folder, model, battc):
    image, mapping = (folder / 'MochaTouchVhf.sys').read_bytes(), (folder / 'MochaTouchVhf.map').read_text()
    return lambda chip=battery.S7040, **k: battery.BatteryDriver(image, mapping, model, battc.read_bytes(), chip, **k)


def scenario(name, folder, model, battc, *part): return getattr(battery, name)(make(folder, model, battc), *part) or 'pass'


def scenario_of_the_keys(name, folder, model, battc, *part):
    old = keys.OLD_IMAGE.read_bytes(), keys.OLD_MAP.read_text(); need(build.sha(old[0]) == build.keys.OLD, 'the driver to compare with is another one')
    return getattr(keys.scenarios, name)(make(folder, model, battc), lambda chip, **k: keys.scenarios.Driver(*old, model, chip, **k), *part) or 'pass'


def level(folder, first):
    return f'{test_level.main(folder, range(first, first + 150))} rounds agree'


def windows(folder):
    """The check of keys-2, with battc.sys among the files of 15035."""
    source, files = inspect.getsource(keys.windows), "'drivers/vhf.sys'):"
    need(source.count(files) == 1, 'keys-2/check.py is another one'); scope = dict(vars(keys)); exec(source.replace(files, "'drivers/vhf.sys', 'drivers/battc.sys'):"), scope)
    return scope['windows'](folder)


def notes_from_a_registry(work, folder, model, battc):
    """The registry of the card as it was read on 2026-12-26 01:17, without and with a record that the driver has made."""
    hive, copy = ROOT / 'build/windows-triad-r7/card-wifi-1/read-2026-12-26T011753+0800/SYSTEM', work / 'registry'
    copy.mkdir(); (copy / 'SYSTEM').write_bytes(hive.read_bytes())
    ask = lambda *how: subprocess.run([sys.executable, '-B', HERE / 'notes.py', *how], capture_output=True, text=True, timeout=60)
    r = ask('--copy', copy); need(r.returncode == 1 and '没有电量的记录' in r.stderr, r.stdout + r.stderr)
    d, w = battery.begin(make(folder, model, battc), 45, 800, (1, 2)); d.run(20_000); d.power_off(); record = d.registry['MochaBattery']; (work / 'record').write_bytes(record)
    code = """import sys; sys.path.insert(0, sys.argv[1]); import logs
h = logs.desk.dm.hivex_module().Hivex(sys.argv[2], write=True); _, now = logs.registry(logs.Path(sys.argv[2]).parent)
n = h.node_get_child(logs.desk.dm.hive_node(h, f'ControlSet{now:03}\\\\Enum\\\\ACPI\\\\MCHA0001\\\\0'), 'Device Parameters')
h.node_set_value(n, dict(key='MochaBattery', t=3, value=bytes.fromhex(sys.argv[3]))); h.commit(None)"""
    keys.run(sys.executable, '-B', '-c', code, HERE.parent / 'wifi-card-1', copy / 'SYSTEM', record.hex())
    for r in (ask('--copy', copy), ask('--record', work / 'record')):
        need(not r.returncode and '最后报给 Windows 的: 45%，接着电源，在充' in r.stdout and '型号字节 0x23' in r.stdout, r.stdout + r.stderr)
    (work / 'record').write_bytes(record[:-4]); r = ask('--record', work / 'record'); need(r.returncode and '不是这个驱动的电量记录' in r.stderr, r.stdout + r.stderr)
    return 'pass'


SLOW = ['near_the_end', 'noisy_bus', 'threads', 'light_message_is_lost', 'one_message_is_lost', 'notes_are_rare', 'windows_switches_its_display_off', 'chips_are_silent', 'key_lights', 'every_percent', 'first_look']


def the_real_battc(work):
    battc = work / 'battc.sys'      # arm_battery.py compares its hash
    battc.write_bytes(__import__('target_15035').media.run('wimlib-imagex', 'extract', keys.WIM, 1, 'Windows/System32/drivers/battc.sys', '--to-stdout', '--no-acls').stdout)
    return battc


def jobs(folder, work):
    model, battc = battery.compile_battery_model(work), the_real_battc(work)
    yield 'windows', windows, (folder,)
    yield 'notes: from a registry', notes_from_a_registry, (work, folder, model, battc)
    for n in range(4): (work / f'level-{n}').mkdir(); yield f'level: {n}', level, (work / f'level-{n}', 150 * n)
    for t in battery.TESTS:
        for n, part in enumerate(battery.PARTS.get(t, [None])): yield f'battery: {t.__name__}' + (f' {n}' if part is not None else ''), scenario, (t.__name__, folder, model, battc, *([part] if part is not None else []))
    for t in keys.scenarios.TESTS:
        for c in keys.scenarios.PARTS.get(t, [None]): yield f'keys: {t.__name__}' + (f', {keys.scenarios.CHIPS[c]}' if c is not None else ''), scenario_of_the_keys, (t.__name__, folder, model, battc, *([[c]] if c is not None else []))


def main():
    write = '--write' in sys.argv
    given = [a for a in sys.argv[1:] if not a.startswith('--')]
    folder = Path(given[0]).resolve() if given else build.OUT
    if not given: need(json.loads(build.RECEIPT.read_text())['files']['MochaTouchVhf.sys']['sha256'] == build.sha((folder / 'MochaTouchVhf.sys').read_bytes()), 'not the driver of receipt.json')
    need(not (write and given), '--write is for the driver of receipt.json')
    results = {}
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-battery-check-') as tmp:
        everything = list(jobs(folder, Path(tmp))); weight = lambda j: next((i for i, s in enumerate(SLOW) if s in j[0]), len(SLOW))
        with ProcessPoolExecutor(9) as pool:
            for name, good, result, seconds in pool.map(keys.job, sorted(everything, key=weight)):
                results[name] = result if good else 'FAILS: ' + result
                print('ok   ' if good else 'FAILS', name, f'{seconds:.1f} s', '' if good and result == 'pass' else result, flush=True)
    bad = [n for n, r in results.items() if str(r).startswith('FAILS')]
    if write:
        need(not bad, 'nothing stored')
        (HERE / 'checks.json').write_text(json.dumps(dict(
            label='离线', files_sha256={p.name: build.sha(p.read_bytes()) for p in sorted(folder.iterdir())}, patch_sha256=build.sha(build.PATCH.read_bytes()), battc_sys_sha256=battery.BATTC_SHA256,
            scripts_sha256={p.name: build.sha(p.read_bytes()) for p in (HERE / 'check.py', HERE / 'notes.py', *sorted(TESTS.iterdir())) if p.is_file()}, results=dict(sorted(results.items()))), indent=1, ensure_ascii=False) + '\n')
    print(f'{len(results) - len(bad)} of {len(results)} passed')
    return bool(bad)


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/python3 -B
"""Do the driver with the plug and the ACPI table work, as far as this computer can tell? Host only: no tablet, no card, no virtual machine.

  plug        the linked ARM file runs together with battc.sys of 15035, on a model of the charger, the power chip and the USB port
              (tests/usb_scenarios.py says what has to happen, tests/plug.c is the model)
  battery     the scenarios of ../battery-1 again, with the new file
  keys        the scenarios of ../keys-2 again, while battery and plug run beside them
  supply      supply.c against its rules, with a plug that does anything at random (tests/test_supply.py)
  table       USB1.asl writes what U-Boot's own code writes, and nothing where it should not (tests/test_table.py)
  windows     15035 has every imported function
  notes       notes.py finds the record in a registry of the card (a copy on this computer, the record is put into a copy of that)

check.py [FOLDER]     the files in FOLDER, normally those of build.py --write; a few minutes
check.py --only WORD  only what begins with this word, for example "table"
check.py --write      everything, and stores the results in checks.json too
"""
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile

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


build = load('mocha_usb_otg_1_build', HERE / 'build.py')
old = load('mocha_battery_1_check', HERE.parent / 'battery-1/check.py')
import usb_scenarios as plug
import test_supply
import test_table
need, battery, keys = old.need, old.battery, old.keys


def make(folder, model, battc, **always):
    image, mapping = (folder / 'MochaTouchVhf.sys').read_bytes(), (folder / 'MochaTouchVhf.map').read_text()
    return lambda chip=plug.S7040, **k: plug.UsbDriver(image, mapping, model, battc.read_bytes(), chip, **{**always, **k})


def arguments(part): return part if isinstance(part, tuple) else () if part is None else (part,)
def scenario(name, folder, model, battc, part): return getattr(plug, name)(make(folder, model, battc), *arguments(part)) or 'pass'
def of_the_battery(name, folder, model, battc, part): return getattr(battery, name)(make(folder, model, battc, usb=False), *arguments(part)) or 'pass'


def of_the_keys(name, folder, model, battc, part):
    was = keys.OLD_IMAGE.read_bytes(), keys.OLD_MAP.read_text(); need(build.sha(was[0]) == build.battery.keys.OLD, 'the driver to compare with is another one')
    return getattr(keys.scenarios, name)(make(folder, model, battc), lambda chip, **k: keys.scenarios.Driver(*was, model, chip, **k), *arguments(part)) or 'pass'


def supply(folder, seed): fed, raised = test_supply.part(seed, 150, folder=folder); return f'{fed} times 5 V, {raised} times more current'
def table(folder, what, seeds): return test_table.same_as_uboot(folder, seeds) if what == 'uboot' else test_table.refuses(folder, seeds) if what == 'refuses' else test_table.after_a_reset(folder)


def the_table_is_this_one(folder, work):
    need(test_table.compiled(work).read_bytes() == (folder / 'USB1.aml').read_bytes(), 'USB1.aml is not from USB1.asl'); return 'pass'


def notes_from_a_registry(work, folder, model, battc):
    """The registry of the card as it was read on 2026-12-26 01:17, without and with a record that the driver has made."""
    hive, copy = ROOT / 'build/windows-triad-r7/card-wifi-1/read-2026-12-26T011753+0800/SYSTEM', work / 'registry'
    copy.mkdir(); (copy / 'SYSTEM').write_bytes(hive.read_bytes())
    ask = lambda *how: subprocess.run([sys.executable, '-B', HERE / 'notes.py', *how], capture_output=True, text=True, timeout=60)
    r = ask('--copy', copy); need(r.returncode == 1 and '没有 USB 口的记录' in r.stderr, r.stdout + r.stderr)
    d = plug.begin(make(folder, model, battc)); d.adapter(plug.GROUND); d.run(20_000); d.power_off(); record = d.registry['MochaUsb']; (work / 'record').write_bytes(record)
    code = """import sys; sys.path.insert(0, sys.argv[1]); import logs
h = logs.desk.dm.hivex_module().Hivex(sys.argv[2], write=True); _, now = logs.registry(logs.Path(sys.argv[2]).parent)
n = h.node_get_child(logs.desk.dm.hive_node(h, f'ControlSet{now:03}\\\\Enum\\\\ACPI\\\\MCHA0001\\\\0'), 'Device Parameters')
h.node_set_value(n, dict(key='MochaUsb', t=3, value=bytes.fromhex(sys.argv[3]))); h.commit(None)"""
    keys.run(sys.executable, '-B', '-c', code, HERE.parent / 'wifi-card-1', copy / 'SYSTEM', record.hex())
    for r in (ask('--copy', copy), ask('--record', work / 'record')): need(not r.returncode and '供电: 打开过 1 次' in r.stdout and '（停下时）' in r.stdout, r.stdout + r.stderr)
    (work / 'record').write_bytes(record[:-4]); r = ask('--record', work / 'record'); need(r.returncode and '不是这个驱动的 USB 口记录' in r.stderr, r.stdout + r.stderr)
    return 'pass'


def jobs(folder, work):
    model, battc = plug.compile_usb_model(work), old.the_real_battc(work); own = lambda name: (work / name).mkdir() or work / name
    for t in plug.TESTS:
        for n, part in enumerate(plug.PARTS.get(t, [None])): yield f'plug: {t.__name__}' + (f' {n}' if part is not None else ''), scenario, (t.__name__, folder, model, battc, part)
    for t in battery.TESTS:
        for n, part in enumerate(battery.PARTS.get(t, [None])): yield f'battery: {t.__name__}' + (f' {n}' if part is not None else ''), of_the_battery, (t.__name__, folder, model, battc, part if part is None else (part,))
    for t in keys.scenarios.TESTS:
        for c in keys.scenarios.PARTS.get(t, [None]): yield f'keys: {t.__name__}' + (f', {keys.scenarios.CHIPS[c]}' if c is not None else ''), of_the_keys, (t.__name__, folder, model, battc, None if c is None else ([c],))
    for n in range(8): yield f'supply: {n}', supply, (own(f'supply-{n}'), n)
    for n in range(2): yield f'table: as U-Boot {n}', table, (own(f'table-{n}'), 'uboot', range(20 * n, 20 * n + 20))
    yield 'table: refuses', table, (own('table-refuses'), 'refuses', range(8))
    yield 'table: after a reset', table, (own('table-reset'), 'reset', ())
    yield 'table: compiled', the_table_is_this_one, (folder, own('table-file'))
    yield 'windows', old.windows, (folder,)
    yield 'notes: from a registry', notes_from_a_registry, (own('notes'), folder, model, battc)


def main():
    write, only = '--write' in sys.argv, None
    given = [a for a in sys.argv[1:] if a != '--write']
    if '--only' in given: n = given.index('--only'); only = given[n + 1]; del given[n:n + 2]
    folder = Path(given[0]).resolve() if given else build.OUT
    if not given:
        files = json.loads(build.RECEIPT.read_text())['files']
        for n in ('MochaTouchVhf.sys', 'USB1.aml'): need(files[n]['sha256'] == build.sha((folder / n).read_bytes()), f'{n} is not the one of receipt.json')
    need(not (write and (given or only)), '--write is for the driver of receipt.json, and for everything')
    results = {}
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-usb-check-') as tmp:
        everything = [j for j in jobs(folder, Path(tmp)) if not only or j[0].startswith(only)]
        with ProcessPoolExecutor(10) as pool:
            for name, good, result, seconds in pool.map(keys.job, everything):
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

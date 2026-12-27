#!/usr/bin/python3 -B
"""Does the driver for the internal storage work, as far as this computer can tell? Host only: no tablet, no card, no virtual machine.

  play      the compiled ARM file runs together with the genuine sdport.sys, sdstor.sys and ntoskrnl.exe of 15035, on a model of the controller and the
            chip (tests/scenarios.py says what has to happen, tests/hardware.py is the model)
  core      core.c against the rules, written down a second time (tests/test_core.py)
  table     what the method in the ACPI table does, run by the interpreter of ACPICA, and what the table says about the device
  inf       the tables of commands in our INF are those of Windows, and it has both names that Windows makes out of EMMC0001
  letters   the genuine mountmgr.sys and volmgr.sys of 15035 give the partitions no drive letters, so Windows does not offer to format them
  windows   15035 has every function that the driver imports
  notes     notes.py finds the record in a registry of the card (a copy on this computer, the record is put into a copy of that)

check.py [FOLDER]     the driver in FOLDER, normally that of build.py --write; a bit more than a minute
check.py --write      stores the results in checks.json too
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE / 'tests'))
import letters
import play
from play import machine, scenarios, test_core

build = scenarios.notes.module('mocha_emmc_2_build', HERE / 'build.py')
need, sha = build.need, build.sha
HIVE = ROOT / 'build/windows-triad-r7/card-wifi-1/read-2026-12-26T011753+0800/SYSTEM'


def core(part, seed):
    n, error = test_core.part(part, seed); need(not error, error); return f'{n} rounds agree'


def table(aml):
    """The clock in this order: reset on, source, clock on, reset off. Otherwise the first read of a register would stop the tablet. And the words that the tests give the driver."""
    words, rows = machine.TABLET['_DSD']; expected = {'SDCK': [48_000_000], '_DSD': [words, *(v for row in rows for v in row)], '_HID': ['MOCH0004'], '_CID': ['EMMC0001'], 'EMMC._ADR': [8], 'EMMC._RMV': [0],
        '_CRS': [bytes.fromhex('8609000100060b7000020000 89060001013f0000007900')]}      # 0x700b0600, 0x200 bytes; line 63, level, high
    with tempfile.TemporaryDirectory() as t:
        shutil.copyfile(aml, Path(t) / 'SDC4.aml')
        out = subprocess.run([ROOT / '.deps/acpica/usr/bin/acpiexec', '-vr', '-b', ';'.join(f'execute \\_SB_.SDC4.{name}' for name in expected), 'SDC4.aml'], cwd=t, capture_output=True, text=True, timeout=30).stdout
    answers = re.split(r'(?m)^Evaluating ', out)[1:]; need(len(answers) == len(expected), out)
    for (name, wanted), answer in zip(expected.items(), answers):
        values = []; need(answer.startswith('\\_SB_.SDC4.' + name), answer)
        for line in answer.partition('Evaluation of ')[2].splitlines()[1:]:         # without the brackets around the values
            if m := re.search(r'\[String\] Length \w+ = "(.*)"', line): values.append(m[1])
            elif m := re.search(r'\[Integer\] = (\w+)', line): values.append(int(m[1], 16))
            elif m := re.search(r'\b[0-9A-F]{4}: ((?:[0-9A-F]{2} )+)', line): values.append((values.pop() if values and isinstance(values[-1], bytes) else b'') + bytes.fromhex(m[1]))
        need(values == wanted, f'{name}: {values}')
        writes = [(int(a, 16), int(v, 16)) for v, a in re.findall(r'SystemMemory Write: Val (\w+) Addr (\w+)', answer)]
        need(writes == ([(0x60006300, 0x8000), (0x60006164, 0xf), (0x60006320, 0x8000), (0x60006304, 0x8000)] if name == 'SDCK' else []), f'{name} writes {writes}')
    return 'reset, source, clock, reset off: 48 MHz'


def commands():
    ours, windows = (HERE / 'SdhciEmmc.inf').read_text(), build.card.target_file('INF/sdbus.inf').decode('utf-16')
    need(machine.registry_of(ours, 'ours') == machine.registry_of(windows, 'sdbus'), 'our INF has other tables than Windows')
    names = re.findall(r'(?m)^%Device%=Emmc,(\S+)$', ours); need(names == ['ACPI\\EMMC0001', '*EMMC0001'], f'names in the INF: {names}'); return 'the same, ' + ' and '.join(names)


def windows(image): return f'{sum(map(len, build.imports(image).values()))} functions'


def no_letters(files):
    """All the way: the driver under Windows' own drivers, the partitions as Windows reads them from the disk, and what mountmgr.sys then wants for each.
    With the table at the beginning, as the tablet has it, and with one that only Android finds."""
    need(all(letters.wanted(k, f) for k in (test_core.BASIC.bytes_le, test_core.LINUX.bytes_le) for f in (0, 1)), 'the test does not show what the tablet has shown')
    for kind in ('field', 'android'):
        c = scenarios.Content(1); on_chip = {p[1] for p in (c.field(4096, test_core.BASIC.bytes_le) if kind == 'field' else c.android())}; m = machine.Machine(files, c); d = scenarios.begin(m)
        status, about = d.ask(0x2d1400, bytes(12), 1024); need(status == 0 and len(about) > 36 and not about[10], f'the disk says that it can be taken out: {status:#x} {about[:40].hex()}')
        for at in (2, scenarios.SECTORS - 33):
            parts = [d.read(at + 8 * i, 8) for i in range(4)]; need(all(p[1] == scenarios.FINE and len(p[4]) == 4096 for p in parts), 'the table cannot be read')
            raw = b''.join(p[4] for p in parts); rows = [raw[i:i + 128] for i in range(0, len(raw), 128) if any(raw[i:i + 16])]
            kinds = {(r[:16], int.from_bytes(r[48:56], 'little')) for r in rows}; need(len(rows) == 29, f'{len(rows)} partitions')
            need(not any(letters.wanted(*k, mini=mini) for k in kinds for mini in (0, 1)), f'Windows gives letters ({kind})')
            need(not on_chip & {r[16:32] for r in rows} and len({r[16:32] for r in rows}) == 29, 'names under which Windows may have kept a letter')
        scenarios.end(m)
    return '29 partitions, no letter, with both places of the table'


def notes(files):
    """The registry of the card as it was read on 2026-12-26 01:17, without and with a record that the driver has made."""
    with tempfile.TemporaryDirectory() as t:
        copy = Path(t) / 'registry'; copy.mkdir(); shutil.copyfile(HIVE, copy / 'SYSTEM')
        def ask(*how): return subprocess.run([sys.executable, '-B', HERE / 'notes.py', *how], capture_output=True, text=True, timeout=60)
        r = ask('--copy', copy); need(r.returncode == 1 and '还没有内部存储的记录' in r.stderr, r.stdout + r.stderr)
        c = scenarios.Content(1); c.android(); m = machine.Machine(files, c); d = scenarios.begin(m); scenarios.good(m, d.read(5000, 9), 5000, 9); scenarios.end(m); record = m.record(); (Path(t) / 'record').write_bytes(record)
        code = """import sys; sys.path.insert(0, sys.argv[1]); import logs
h = logs.desk.dm.hivex_module().Hivex(sys.argv[2], write=True); _, now = logs.registry(logs.Path(sys.argv[2]).parent)
n = logs.desk.dm.hive_node(h, f'ControlSet{now:03}\\\\Enum\\\\ACPI')
for name in ('MOCH0004', '4', 'Device Parameters'): n = h.node_add_child(n, name)
h.node_set_value(n, dict(key='EmmcNotes', t=3, value=open(sys.argv[3], 'rb').read())); h.commit(None)"""
        r = subprocess.run([sys.executable, '-B', '-c', code, HERE.parent / 'wifi-card-1', copy / 'SYSTEM', Path(t) / 'record'], capture_output=True, text=True, timeout=60); need(not r.returncode, r.stderr)
        for r in (ask('--copy', copy), ask('--record', Path(t) / 'record')):
            need(not r.returncode and '控制器: 可以用，时钟源 48 MHz，8 根数据线' in r.stdout and '给 Windows 另做了一张，不给盘符（原表在扇区 4095' in r.stdout and 'CMD18' in r.stdout, r.stdout + r.stderr)
        (Path(t) / 'record').write_bytes(record[:-4]); r = ask('--record', Path(t) / 'record'); need(r.returncode and '不是这个驱动的记录' in r.stderr, r.stdout + r.stderr)
    return f'{len(record)} bytes'


def main():
    write, given = '--write' in sys.argv, [a for a in sys.argv[1:] if not a.startswith('--')]; since = time.time()
    folder = Path(given[0]).resolve() if given else build.OUT; image = folder / 'SdhciEmmc.sys'
    if not given:
        receipt = json.loads(build.RECEIPT.read_text())
        for name in ('SdhciEmmc.sys', 'SDC4.aml'): need(receipt['files'][name]['sha256'] == sha((folder / name).read_bytes()), f'{name} is not the one of receipt.json')
        need(receipt['inf_sha256'] == sha(build.INF.read_bytes()), 'the INF is not the one of receipt.json')
    need(not (write and given), '--write is for the driver of receipt.json')
    files = machine.files_of(build.card.target_file, image.read_bytes()); prepared = play.prepare(files)
    jobs = [('notes', notes, (files,)), ('table', table, (folder / 'SDC4.aml',)), ('inf', commands, ()), ('windows', windows, (image,)), ('letters', no_letters, (files,))]
    jobs += [(f'core {i} #{seed}', core, (i, seed)) for i in range(4) for seed in (1, 2, 3)]
    jobs += [('play ' + n, play.scenario, (n, files, prepared)) for n in scenarios.CASES]
    results = play.run(jobs, 7, 60, play.line); bad = [n for n, (ok, _, _) in results.items() if not ok]
    if write:
        need(not bad, 'nothing stored'); scripts = [HERE / 'check.py', HERE / 'notes.py', *sorted((HERE / 'tests').glob('*.py'))]
        (HERE / 'checks.json').write_text(json.dumps(dict(
            label='离线', files_sha256={n: sha((folder / n).read_bytes()) for n in ('SdhciEmmc.sys', 'SDC4.aml')}, inf_sha256=sha(build.INF.read_bytes()), windows_sha256={**{path: h for path, h in machine.WINDOWS.values()}, **{'System32/drivers/' + n: h for n, h in letters.FILES.items()}},
            scripts_sha256={p.name: sha(p.read_bytes()) for p in scripts}, results={n: str(results[n][1]) or 'pass' for n in sorted(results)}), indent=1, ensure_ascii=False) + '\n')
    print(f'{len(results) - len(bad)} of {len(results)} passed in {time.time() - since:.0f} s', *bad, sep='\n    '); return bool(bad)


if __name__ == '__main__':
    sys.exit(main())

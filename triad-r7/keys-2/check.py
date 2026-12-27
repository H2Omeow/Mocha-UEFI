#!/usr/bin/python3 -B
"""Does the touch driver with the keys work, as far as this computer can tell? Host only: no tablet, no card, no virtual machine.

  scenarios   the linked ARM file runs instruction by instruction on a model of the chips (tests/model.c) next to the unchanged touch
              code of the firmware (tests/scenarios.py says what has to happen)
  windows     the parser of 15035 itself (hidparse.sys) reads the report descriptor in the ARM file, and 15035 has every imported function
  random      keys.c, chip.c and the touch sources with memory checks: random hands, chips with senseless tables, a noisy bus
  as before   the older touch tests of the project give the same with the patched sources
  notes       notes.py finds the record of the driver in a registry of the card (a copy on this computer, the record is put into a copy of that)

check.py [FOLDER]     the driver in FOLDER, normally that of build.py --write; about half a minute
check.py --write      stores the results in checks.json too
"""
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TESTS = HERE / 'tests'
sys.path[:0] = [str(HERE), str(TESTS), str(ROOT / 'touch/vhf/tests')]
import build
import scenarios
from arm_driver import compile_model, map_symbols

OLD_IMAGE, OLD_MAP = ROOT / 'touch/vhf/.build/15035/MochaTouchVhf.sys', ROOT / 'touch/vhf/.build/MochaTouchVhf-15035.map'
WIM = ROOT / '.deps/windows-media/15035-arm32/sources/install.wim'
CC = ['gcc', '-O2', '-Wall', '-Wextra', '-Werror']
UNDEFINED = ['-fsanitize=undefined', '-fno-sanitize-recover=undefined']


def need(condition, message):
    if not condition: raise AssertionError(message)


def scenario(name, folder, model, *part):
    image, mapping = (folder / 'MochaTouchVhf.sys').read_bytes(), (folder / 'MochaTouchVhf.map').read_text()
    old = OLD_IMAGE.read_bytes(), OLD_MAP.read_text()
    need(build.sha(old[0]) == build.OLD, 'the driver to compare with is another one')
    return getattr(scenarios, name)(lambda chip, **k: scenarios.Driver(image, mapping, model, chip, **k), lambda chip, **k: scenarios.Driver(*old, model, chip, **k), *part) or 'pass'


def run(*command, **more):
    r = subprocess.run([str(c) for c in command], capture_output=True, text=True, timeout=300, **more)
    need(not r.returncode, (r.stdout + r.stderr).strip()[-1500:] or f'exit code {r.returncode}')
    return r.stdout.strip()


def compile_random(tree, out):
    run(*CC, '-std=gnu11', '-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-fno-omit-frame-pointer', '-DMOCHA_TOUCH_HOST', '-DMOCHA_TOUCH_WINDOWS',
        '-DMOCHA_TOUCH_HOST_TEST', '-I', tree / 'keys', '-I', tree / 'touch-platform', '-I', TESTS, TESTS / 'test_host.c', TESTS / 'model.c', tree / 'keys/keys.c', tree / 'keys/chip.c',
        tree / 'touch/mocha_touch_decoder.c', tree / 'touch-platform/mocha_touch_packet.c', '-o', out)
    return out


def random_part(program, part):
    return run(program, part)


def as_before(name, tree, work):
    """The compiler lines are those of touch-platform/verify_platform.py and touch/tests/test_report_chain.py."""
    platform, efi, vhf, tests = ROOT / 'touch-platform', ROOT / 'touch-efi', ROOT / 'touch/vhf', ROOT / 'touch/tests'
    packet, decoder, exe = tree / 'touch-platform/mocha_touch_packet.c', tree / 'touch/mocha_touch_decoder.c', work / ('as-before-' + name)
    include = [x for p in (efi / 'overlay', efi / 'tests/stubs', platform, tests / 'include', vhf) for x in ('-I', p)]
    chain = [tests / 'test_decoder.c', tests / 'test_packet_io.c', packet, decoder]
    arguments = [[]]
    if name == 'packet': command = ['-DMOCHA_TOUCH_HOST_TEST', '-I', platform, '-I', platform / 'tests', packet, platform / 'tests/test_packet.c']
    if name == 'board': command = ['-ffunction-sections', '-fdata-sections', '-Wl,--gc-sections,--wrap=mt_transfer', '-DMOCHA_TOUCH_HOST_TEST', '-I', platform / 'tests', '-I', platform, platform / 'tests/test_boot.c', packet]
    if name == 'decoder': command = [*UNDEFINED, '-DMOCHA_TOUCH_HOST', '-I', tests / 'include', '-I', platform, tests / 'test_decoder.c', decoder]
    if name == 'decoder and packet': command = [*UNDEFINED, '-DMOCHA_TOUCH_HOST_TEST', '-DMOCHA_TOUCH_INTEGRATION', *include, *chain]
    if name == 'report chain':
        command = [*UNDEFINED, '-DMOCHA_TOUCH_HOST_TEST', '-DMOCHA_TOUCH_INTEGRATION', '-DMOCHA_TOUCH_REPORT_CHAIN', *include, tests / 'test_report_chain.c', *chain, efi / 'overlay/mocha_touch.c', ROOT / 'touch-win32/contact.c', vhf / 'report.c']
        arguments = [['s7040-f12'], ['mxt1664t-native'], ['mxt1066t-hid']]
    run(*CC, '-std=c11', *command, '-o', exe)
    for a in arguments: run(exe, *a)
    return 'pass'


def notes_from_a_registry(work):
    """The registry of the card as it was read on 2026-12-26 01:17, without and with a record."""
    import notes
    hive, folder = ROOT / 'build/windows-triad-r7/card-wifi-1/read-2026-12-26T011753+0800/SYSTEM', work / 'registry'
    folder.mkdir(); (folder / 'SYSTEM').write_bytes(hive.read_bytes())
    ask = lambda: subprocess.run([sys.executable, '-B', HERE / 'notes.py', '--copy', folder], capture_output=True, text=True, timeout=60)
    r = ask(); need(r.returncode == 1 and '没有按键驱动的记录' in r.stderr, r.stdout + r.stderr)
    record = struct.pack('<41I', 2, 164, 0, 0, 0xc3, 0, 0xff, 0x28, 0x28, 0x28, 0x4a030002, 0x20304, 0, 0, 0x31, 0x11f, 0, 0, 0, 0,
                         6, 0xc0000000, 0, 0, 0, 0, 0, 0x80908, 5, 15, 0, 0x80800001, 0, 0, 0, 0x80908, 7, 2, 3, 999, 4)
    code = """import sys; sys.path.insert(0, sys.argv[1]); import logs
h = logs.desk.dm.hivex_module().Hivex(sys.argv[2], write=True); _, now = logs.registry(logs.Path(sys.argv[2]).parent)
n = h.node_get_child(logs.desk.dm.hive_node(h, f'ControlSet{now:03}\\\\Enum\\\\ACPI\\\\MCHA0001\\\\0'), 'Device Parameters')
h.node_set_value(n, dict(key='MochaKeys', t=3, value=bytes.fromhex(sys.argv[3]))); h.commit(None)"""
    run(sys.executable, '-B', '-c', code, HERE.parent / 'wifi-card-1', folder / 'SYSTEM', record.hex())
    r = ask(); need(not r.returncode and '正常关机的' in r.stdout and 'maXTouch 1664T' in r.stdout and '认了的键: 电源、主页、返回' in r.stdout and '7 条' in r.stdout and '按键灯: 亮过 3 次，寄存器正确' in r.stdout, r.stdout + r.stderr)
    whole = (folder / 'SYSTEM').read_bytes(); at = whole.index(record); page, bins = (at - 4096) // 512 * 512, struct.unpack_from('<I', whole, 40)[0]
    number, = struct.unpack_from('<I', whole, 4)
    def cut(first_byte):          # power cut: the hive has another first byte in its record, and is not closed
        h = bytearray(whole); h[at + 13] ^= first_byte; struct.pack_into('<II', h, 4, number + 1, number); (folder / 'SYSTEM').write_bytes(h)
    def entry(n, offset, data): return struct.pack('<4s5IQQII', b'HvLE', 1024, 0, n, bins, 1, 0, 0, offset, len(data)) + data + bytes(1024 - 48 - len(data))
    log = lambda *entries: (folder / 'SYSTEM.LOG1').write_bytes(b'regf' + bytes(508) + b''.join(entries) + bytes(512))
    right = whole[4096 + page:4096 + page + 512]
    cut(1); r = ask(); need('没有正常关机' in r.stdout and '更早一次' in r.stdout, 'no log: ' + r.stdout + r.stderr)
    log(entry(number, page, bytes(512)), entry(number + 1, page, right), entry(number + 3, page, bytes(512)))      # in order, and not beyond a gap
    r = ask(); need(not r.returncode and '还有 2 条，已经补上' in r.stdout and '认了的键: 电源、主页、返回' in r.stdout, 'log: ' + r.stdout + r.stderr)
    log(entry(number - 1, page, bytes(512))); r = ask(); need('更早一次' in r.stdout, 'an old entry: ' + r.stdout + r.stderr)
    return 'pass'


def windows(folder):
    """What 15035 itself makes of the file."""
    import pefile
    import target_15035 as target
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R1, UC_ARM_REG_R2

    path, mapping = folder / 'MochaTouchVhf.sys', folder / 'MochaTouchVhf.map'
    driver, names, before = pefile.PE(str(path)), target.symbols(mapping), pefile.PE(str(OLD_IMAGE))
    head = lambda pe: (pe.FILE_HEADER.Machine, pe.OPTIONAL_HEADER.Subsystem, pe.OPTIONAL_HEADER.DllCharacteristics, pe.OPTIONAL_HEADER.MajorOperatingSystemVersion)
    need(head(driver) == head(before), 'another kind of file than the driver of release 0.2.1.0')
    parts = {}
    for name in ('ntoskrnl.exe', 'hal.dll', 'drivers/WdfLdr.sys', 'drivers/hidparse.sys', 'drivers/vhf.sys'):
        raw = target.media.run('wimlib-imagex', 'extract', WIM, 1, 'Windows/System32/' + name, '--to-stdout', '--no-acls').stdout
        parts[Path(name).name.lower()] = pefile.PE(data=raw)
    count = 0
    for dll in driver.DIRECTORY_ENTRY_IMPORT:
        has = target.export_names(parts[dll.dll.decode().lower()])
        for i in dll.imports: need(i.name.decode() in has, f'{dll.dll} lacks {i.name}'); count += 1
    target.check_vhf_create(driver, names, parts['vhf.sys'])

    p = target.ArmParser(parts['hidparse.sys'], driver, names)
    description, report, result, usages, state = (p.work + n * 0x100 for n in range(5))
    codes, insert = [], p.traps + 8
    p.cpu.mem_write(insert, bytes.fromhex('01207047'))      # returns TRUE
    p.cpu.hook_add(UC_HOOK_CODE, lambda cpu, *_: codes.append(bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1), cpu.reg_read(UC_ARM_REG_R2))).hex()), begin=insert, end=insert)
    length, = p.read(p.functions['mocha_keys_descriptor_size'], 'I')
    need(p.call('HidP_GetCollectionDescription', p.functions['mocha_keys_descriptor'], length, 0, description) == 0, 'the parser refuses the descriptor')
    collections, n, _, _ = p.read(description, '4I')
    need(n == 3, 'collections'); found = {}
    for c in range(n):
        at = collections + 32 * c; page, usage, number = p.read(at, 'HHB'); sizes = p.read(at + 20, '3H'); data, = p.read(at + 28, 'I')
        need(number == c + 1 and sizes == (2, 0, 0), 'reports')
        p.cpu.mem_write(result, bytes(4)); p.call('HidP_SysPowerCaps', data, result); power, = p.read(result, 'I')
        need(power == (c == 2), 'which collection is the power button')
        for bit in range(8):
            p.cpu.mem_write(report, bytes([number, 1 << bit])); p.cpu.mem_write(result, struct.pack('<I', 8))
            need(p.call('HidP_GetUsagesEx', 0, 0, usages, result, data, report, 2) == 0x110000, 'usages'); k, = p.read(result, 'I')
            if not k: continue
            what = '{1:02x}/{0:02x}'.format(*p.read(usages, 'HH')); need(k == 1, 'one bit, one usage')
            if usage == 6:
                for down in (1, 0):
                    p.cpu.mem_write(state, bytes(4)); need(p.call('HidP_TranslateUsageAndPagesToI8042ScanCodes', usages, 1, down, state, insert | 1, 0) == 0x110000, 'scan code')
                what += ' scan code ' + ', '.join(codes); codes.clear()
            if c == 2:
                p.cpu.mem_write(result, bytes(4)); p.call('HidP_SysPowerEvent', report, 2, data, result); need(p.read(result, 'I') == (1,), 'power event'); what += ' power button'
            found[f'{number}.{bit}'] = what
    p.call('HidP_FreeCollectionDescription', description); need(not p.allocations, 'the parser keeps memory')
    need(found == {'1.0': '07/e3 scan code e05b, e0db', '1.1': '07/2b scan code 0f, 8f', '1.2': '07/73 scan code 76, f6', '2.0': '0c/e9', '2.1': '0c/ea', '2.2': '0c/224', '3.0': '01/81 power button'}, f'{found}')
    target.ArmParser(parts['hidparse.sys'], driver, names).hid_reports()       # the touch screen, as in touch/vhf/tests
    return dict(imports=count, keys=found)


def job(item):
    name, function, arguments = item
    os.nice(5)
    begin = time.time()
    try: result, good = function(*arguments), True
    except Exception as e: result, good = f'{type(e).__name__}: {e}', False
    return name, good, result, time.time() - begin


def jobs(folder, work, tree):
    model = compile_model(work)
    program = compile_random(tree, work / 'random')
    yield 'windows', windows, (folder,)
    yield 'notes: from a registry', notes_from_a_registry, (work,)
    for t, chips in scenarios.PARTS.items():
        for c in chips: yield f'scenarios: {t.__name__}, {scenarios.CHIPS[c]}', scenario, (t.__name__, folder, model, [c])
    for t in scenarios.TESTS:
        if t not in scenarios.PARTS: yield 'scenarios: ' + t.__name__, scenario, (t.__name__, folder, model)
    for n in range(4): yield f'random: {n}', random_part, (program, n)
    for n in ('packet', 'board', 'decoder', 'decoder and packet', 'report chain'): yield 'as before: ' + n, as_before, (n, tree, work)


def main():
    write = '--write' in sys.argv
    given = [a for a in sys.argv[1:] if not a.startswith('--')]
    folder = Path(given[0]).resolve() if given else build.OUT
    if not given: need(json.loads(build.RECEIPT.read_text())['files']['MochaTouchVhf.sys']['sha256'] == build.sha((folder / 'MochaTouchVhf.sys').read_bytes()), 'not the driver of receipt.json')
    need(not (write and given), '--write is for the driver of receipt.json')
    results = {}
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-keys-check-') as tmp:
        work = Path(tmp); (work / 'tree').mkdir()
        with ProcessPoolExecutor(8) as pool:
            for name, good, result, seconds in pool.map(job, list(jobs(folder, work, build.tree(work / 'tree')))):
                results[name] = result if good else 'FAILS: ' + result
                print('ok   ' if good else 'FAILS', name, f'{seconds:.1f} s', '' if good and result == 'pass' else result, flush=True)
    bad = [n for n, r in results.items() if str(r).startswith('FAILS')]
    if write:
        need(not bad, 'nothing stored')
        scripts = [HERE / 'check.py', *sorted(TESTS.iterdir())]
        (HERE / 'checks.json').write_text(json.dumps(dict(
            label='离线', files_sha256={p.name: build.sha(p.read_bytes()) for p in sorted(folder.iterdir())}, patch_sha256=build.sha(build.PATCH.read_bytes()),
            scripts_sha256={p.name: build.sha(p.read_bytes()) for p in scripts if p.is_file()}, results=results), indent=1, ensure_ascii=False) + '\n')
    print(f'{len(results) - len(bad)} of {len(results)} passed')
    return bool(bad)


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/python3 -B
"""Does mochacpu.sys do what it should, as far as this computer can tell? Host only: no tablet, no card, no virtual machine. The
finished ARM files run on an emulated Cortex-A15 inside this process, with the parts of the tablet and of Windows made in Python.

  scenes     what Windows and programs may do with the driver, and a tablet that is not as expected (test/scenes.py)
  program    the window of cputest.exe for good and bad tablets (test/program.py)
  layout     the places in Windows' structures that the scenes use
  imports    that ntoskrnl.exe and hal.dll of 15035 have every function that the driver calls
  defects    the driver with one thing wrong, once for each of DEFECTS: the scene that is named has to notice it

check.py [FOLDER]     the files in FOLDER (build.py --out), normally a new build; under a minute
check.py --write      stores the results in checks.json too
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from multiprocessing import get_context
import os
from pathlib import Path
import shutil
import signal
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / 'test')]
import build                                                    # noqa: E402
import program                                                  # noqa: E402
import scenes                                                   # noqa: E402

WINDOWS = build.ROOT / 'x86run/build/kern'                      # out of the installed 15035
WORLD = HERE.parent / 'display-modes-1/test/world.py'

# what is wrong, file, what stands there, what stands there instead, the scene that has to notice it
DEFECTS = [
    ('the block is used although somebody has it', 'thermal.c', 'if (rd(s->car, ENB_U) & U_THERMAL)', 'if (0)', 'refusals'),
    ('the source of the clock is not looked at', 'thermal.c', '!= (PLL_ENABLE | PLL_LOCK))\n\t\treturn STATUS_DEVICE_CONFIGURATION_ERROR',
     '!= (PLL_ENABLE | PLL_LOCK) && 0)\n\t\treturn STATUS_DEVICE_CONFIGURATION_ERROR', 'refusals'),
    ('blank fuses are taken for good ones', 'thermal.c', '!(common & 0x3ff) || !(common >> 10 & 0x7ff) || counts <= 0', 'counts <= 0', 'refusals'),
    ('a slope beyond its 16 bits', 'thermal.c', 'if (a <= 0 || a > 0x7fff || b < -0x8000 || b > 0x7fff)', 'if (0)', 'refusals'),
    ('no difference between the counts', 'thermal.c', 'counts <= 0', 'counts < 0', 'refusals'),
    ('the fuses are read without clock', 'thermal.c', '\t\twr(s->car, ENB_H_SET, H_FUSE);\n', '\t\t;\n', 'fuses_off'),
    ('the fuses stay visible', 'thermal.c', '\t\twr(s->car, MISC_ENB, seen);\n', '\t\t;\n', 'fuses_off'),
    ('cold and hot counts mixed up', 'thermal.c', 'with_sign(own >> 13, 13)', 'with_sign(own, 13)', 'normal'),
    ('the sign of the cold shift is lost', 'thermal.c', 'with_sign(fuses[MOCHA_FUSE_REALIGN], 6)', '(s32)(fuses[MOCHA_FUSE_REALIGN] & 63)',
     'random_order'),
    ('the correction of another sensor', 'thermal.c', '[MOCHA_CPU3] = { 0x22c, 1110900, -6232000 }', '[MOCHA_CPU3] = { 0x22c, 1135400, -6266900 }',
     'chips'),
    ('below zero without a sign', 'thermal.c', 'return v & 1 ? -t : t;', 'return t;', 'chips'),
    ('the block out of reset before it has a clock', 'thermal.c', '\twr(s->car, ENB_U_SET, U_THERMAL);\n', '', 'normal'),
    ('the clocks stay on at the end', 'thermal.c', '\twr(s->car, ENB_U_CLR, U_THERMAL);\n', '', 'normal'),
    ('the clock of the sensors goes off although it was on', 'thermal.c', 'if (!s->sensor_clock)', 'if (1)', 'taken_away'),
    ('no way back after a failed start', 'thermal.c', '\tif (!NT_SUCCESS(s->thermal_status))\n\t\tthermal_stop(s);\n', '', 'trouble'),
    ('it waits for ever for the first temperature', 'thermal.c', 'if (i >= FIRST_MS)', 'if (i >= 100000000)', 'trouble'),
    ('a look at a block that is off', 'thermal.c', 'if (!runs(s)) {', 'if (0) {', 'taken_away'),
    ('the bus without the lock', 'rail.c', '\tr->rail = find_lock(s);\n\tif (!NT_SUCCESS(r->rail))\n\t\treturn;\n',
     '\t(void)find_lock(s);\n\tif (!s->bus_lock)\n\t\tgoto go;\n', 'supply'),
    ('the lock is not given back', 'rail.c', '\tKeSetEvent(s->bus_lock, IO_NO_INCREMENT, FALSE);\n', '', 'supply'),
    ('the words of somebody else on the bus are not noticed', 'rail.c', ' && (rd(s->bus, FIFO_STATUS) & 0xff) == EMPTY;', ';', 'bad_bus'),
    ('it never gives up on the bus', 'rail.c', '\t\t++s->bus_failures;\n', '', 'bad_bus'),
    ('the upper bit of FORCE doubles the voltage', 'rail.c', '(r->rail_register[2] & 0x7f) | (r->rail_register[3] & 0x80)', 'r->rail_register[2]',
     'normal'),
    ('the divider of the PLL is not in the table', 'clock.c', '{ 1, 2, 3, 4, 5, 6, 8,', '{ 1, 2, 4, 8, 16, 6, 8,', 'speeds'),
    ('a PLL without lock counts', 'clock.c', '(PLL_BYPASS | PLL_ENABLE | PLL_LOCK)) != (PLL_ENABLE | PLL_LOCK)', 'PLL_ENABLE) != PLL_ENABLE',
     'speeds'),
    ('time and cycles from different moments', 'clock.c', 'if ((after - before) * 500000 <= frequency->QuadPart)', 'if (1)', 'counting'),
    ('counting where other threads run', 'clock.c', '\tKeRaiseIrql(DISPATCH_LEVEL, &irql);\n', '\tirql = PASSIVE_LEVEL;\n', 'counting'),
    ('it stays on the last processor', 'clock.c', '\t\tKeRevertToUserGroupAffinityThread(&before);\n', '', 'normal'),
    ('every caller makes a reading of its own', 'driver.c', 'now - all.when >= FRESH_MS * 10000ull', '1', 'callers'),
    ('two readings at the same time', 'driver.c', '\tKeAcquireGuardedMutex(&all.one);\n', '', 'callers'),
    ('a small buffer is written beyond its end', 'driver.c', 'OutputBufferLength < sizeof(struct mocha_cpu_reading)', 'OutputBufferLength < 4',
     'callers'),
    ('mappings stay behind', 'driver.c', '\tsoc_unmap(&all.soc);\n\tIoDeleteDevice(driver->DeviceObject);\n', '\tIoDeleteDevice(driver->DeviceObject);\n',
     'normal'),
    ('the link stays behind', 'driver.c', '\t(void)IoDeleteSymbolicLink(&link_name);\n', '', 'normal'),
]


def defect(what, name, old, new, scene):
    signal.alarm(60)                                            # one that hangs ends the whole check
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-cpu-defect-') as tmp:
        tmp = Path(tmp)
        shutil.copytree(HERE / 'src', tmp / 'src')
        text = (tmp / 'src' / name).read_text()
        build.need(text.count(old) == 1, f'"{what}": the place in {name} is there {text.count(old)} times')
        text = text.replace(old, new)
        if 'goto go' in new:
            text = text.replace('\tr->rail = bus_free(s) ?', 'go:\n\tr->rail = bus_free(s) ?').replace(
                '\tKeSetEvent(s->bus_lock, IO_NO_INCREMENT, FALSE);\n', '\tif (s->bus_lock)\n\t\tKeSetEvent(s->bus_lock, IO_NO_INCREMENT, FALSE);\n')
        (tmp / 'src' / name).write_text(text)
        build.WARN = [w for w in build.WARN if w != '-Werror'] + ['-w']
        driver = build.driver(tmp, tmp, tmp / 'src')
        try:
            scenes.play(scene, driver)
        except (scenes.Wrong, LookupError) as e:
            signal.alarm(0)
            return dict(noticed_by=scene, how=str(e)[:160])
    raise SystemExit(f'FAIL: "{what}" goes unnoticed in "{scene}"')


def imports(driver):
    import pefile
    counts = {}
    for name, functions in build.describe(driver)['imports'].items():
        pe = pefile.PE(str(WINDOWS / name), fast_load=True)
        pe.parse_data_directories(directories=[0])
        have = {e.name.decode() for e in pe.DIRECTORY_ENTRY_EXPORT.symbols if e.name}
        build.need(have >= set(functions), f'no {sorted(set(functions) - have)} in {name}')
        counts[name] = len(functions)
    return counts


def layout():
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-cpu-layout-') as tmp:
        build.tool('clang-18', *build.FLAGS, *build.WARN, *build.overlay(Path(tmp)), '-c', 'layout.c', '-o', Path(tmp) / 'x.obj', cwd=HERE / 'test')
    return {}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('folder', type=Path, nargs='?')
    ap.add_argument('--write', action='store_true')
    args = ap.parse_args()
    began, results, wrong = time.monotonic(), {}, []
    os.nice(5)
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-cpu-check-') as tmp:
        folder = (args.folder or Path(tmp)).resolve()
        if not args.folder:
            build.build(folder)
        if build.OUT.exists() and args.write:
            for n in (build.NAME + '.sys', 'cputest.exe'):
                build.need((folder / n).read_bytes() == (build.OUT / n).read_bytes(), f'{n} is not the one of build.py --write')
        driver = folder / (build.NAME + '.sys')
        with ProcessPoolExecutor(8, get_context('fork')) as pool:
            jobs = {f'scene {n}': pool.submit(scenes.play, n, driver) for n in scenes.SCENES}
            jobs.update(program=pool.submit(program.check, folder / 'cputest.exe'), layout=pool.submit(layout), imports=pool.submit(imports, driver))
            jobs.update({f'defect {d[0]}': pool.submit(defect, *d) for d in DEFECTS})
            for name, job in jobs.items():
                try:
                    results[name] = job.result()
                    shown = {k: v for k, v in results[name].items() if k != 'window'}
                    print(name, json.dumps(shown, ensure_ascii=False)[:300], flush=True)
                except (SystemExit, Exception) as e:            # all of them, not only the first one
                    wrong.append(name)
                    print(name, 'WRONG:', str(e)[:1500], flush=True)
        files = {n: build.sha((folder / n).read_bytes()) for n in (build.NAME + '.sys', 'cputest.exe')}
    print(f'{len(results)} right, {len(wrong)} wrong, {time.monotonic() - began:.0f} s')
    build.need(not wrong, ', '.join(wrong))
    if args.write:
        tests = [HERE / 'check.py', *sorted((HERE / 'test').iterdir()), WORLD]
        (HERE / 'checks.json').write_text(json.dumps(dict(label='离线', files_sha256=files, results=results, tests_sha256={
            str(f.relative_to(HERE.parent)): build.sha(f.read_bytes()) for f in tests}), indent=1, ensure_ascii=False) + '\n')
    print('OK')


if __name__ == '__main__':
    main()

#!/usr/bin/python3 -B
"""Offline checks of the driver that build.py made. Host only, no Windows; some minutes on a computer that has something else to do.

1. All checks of ../sd-speed-1/check.py. The requests there carry no timer that the driver knows; it must do exactly the same as
   the driver of sd-speed-1, in every situation of ../sd-speed-1/check.json.
2. once_test.py: the same situations with the timer in the request, and the timer that runs out at every part of a request.
   Every request must come back exactly once.
3. The driver of sd-speed-1 in the situations with the timer: it must fail, or they show nothing.

--write creates check.json once; --verify runs again and compares.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = load('mocha_sd_once_build', HERE / 'build.py')
before = load('mocha_sd_speed_check', build.speed.HERE / 'check.py')
fix, need, sha = build.fix, build.need, build.sha
RESULT, TWICE = HERE / 'check.json', 'the same IRP was finished twice'


def situations(script, tests, new, old, *groups):
    done = subprocess.run([sys.executable, '-B', script, tests, new, old, *groups], capture_output=True, text=True, timeout=1500)
    need(done.returncode == 0, f'{script.name}: ' + done.stderr[-1500:])
    print(done.stderr, end='', file=sys.stderr, flush=True)      # the time that each group took
    return json.loads(done.stdout)


def good(name, seen):
    failed = [f"{group}, {case}: {x['error']}" for group, cases in seen.items() for case, x in cases.items() if not x['ok']]
    need(not failed, f'{name}: {len(failed)} situations failed: ' + '; '.join(failed[:6]))
    return {group: {case: x['seen'] for case, x in cases.items()} for group, cases in seen.items()}


def check(work):
    receipt, repaired = json.loads(build.RECEIPT.read_text()), json.loads(fix.RECEIPT.read_text())
    known, earlier = json.loads(before.RESULT.read_text()), json.loads(build.speed.RECEIPT.read_text())
    images = {name: (path / 'mochasd3.sys').read_bytes() for name, path in (('new', build.OUT), ('card', build.speed.OUT), ('repaired', fix.OUT))}
    need((sha(images['new']), sha(images['card']), sha(images['repaired'])) == (receipt['sha256'], known['driver_sha256'], known['repaired_driver_sha256']), 'not the files in the receipts')
    tests = fix.tree(work / 'tests', *build.PATCHES, build.PATCH)
    made = lambda use, name='new', symbols=receipt['symbols']: before.product(work / use, images[name], symbols)
    old = lambda use: made(use, 'repaired', repaired['symbols']['fixed'])
    speed_test, once_test = build.speed.HERE / 'speed_test.py', HERE / 'once_test.py'
    with ThreadPoolExecutor(6) as pool:
        jobs = dict(own=pool.submit(before.old.driver_test, tests, made('own')), port=pool.submit(before.old.port_test, tests, made('port')),
                    recovery=pool.submit(before.old.recovery, tests, made('recovery')), same=pool.submit(situations, speed_test, tests, made('a'), old('a-old')),
                    timer=pool.submit(situations, once_test, tests, made('b'), old('b-old')),
                    control=pool.submit(situations, once_test, tests, made('c', 'card', earlier['symbols']), old('c-old'), *(f'the timer runs out, value {s}' for s in (None, 3))))
        code, _, done = jobs['own'].result()
        need(code == 0, 'test_driver.py: ' + done.stderr[-1500:])
        own, port, recovery = json.loads(done.stdout), jobs['port'].result(), jobs['recovery'].result()
        same, timer, control = good('speed_test.py', jobs['same'].result()), good('once_test.py', jobs['timer'].result()), jobs['control'].result()
    want = json.loads(before.old.RESULT.read_text())
    for name, where in dict(result='times_a_request_comes_back', commands='times_a_command_without_data_ends').items():
        need(recovery[name] == want[where]['fixed'], f'recovery_test.py: {where} is not the same as with the repaired driver')
    mine = dict(test_driver=dict(groups=own['arm_callback_groups'], aml_cases=own['aml_cases'], with_the_port=own['joint_15035']['cases']), test_pio_path_15035=port)
    mine['test_pio_path_15035'].pop('driver_sha256')
    was = json.loads(json.dumps(known['own_tests_without_the_value']))
    was['test_pio_path_15035'].pop('driver_sha256')
    need(all(was[k] == v for k, v in json.loads(json.dumps(mine)).items()), 'the driver\'s own tests say something else than before')
    same = json.loads(json.dumps(same))
    differ = [f'{g}: {c}' for g, cases in same.items() for c, x in cases.items() if x != known['seen'][g].get(c)]
    need(not differ and same.keys() == known['seen'].keys(), f'other than the driver of sd-speed-1: {differ[:6]}')
    races = {g: cases for g, cases in timer.items() if g not in same}
    hits = {g: sum(x['at'] in ('interrupt', 'DPC of the interrupt', 'end of a phase', 'recovery', 'start of a phase') for x in cases.values()) for g, cases in races.items() if 'value' in g}
    need(len(hits) == 4 and min(hits.values()) >= 20, f'the timer hardly ever ran out: {hits}')
    others = [f'{g}: {c}' for g, cases in same.items() for c, x in cases.items() if json.loads(json.dumps(timer[g][c])) != x]
    errors = {g: [x['error'] for x in cases.values() if not x['ok']] for g, cases in control.items()}
    twice = {g: sum(TWICE in e for e in all_) for g, all_ in errors.items()}
    need(all(twice.values()), f'the driver of sd-speed-1 passes as well: {twice}')
    return dict(label='离线', driver_sha256=receipt['sha256'], driver_before_sha256=sha(images['card']), own_tests=mine, recovery_test='same as the repaired driver',
                same_as_before=sum(map(len, same.values())), again_with_the_timer=dict(situations=sum(map(len, same.values())), other_outcome=others),
                timer_ran_out_in=hits, driver_before=dict(situations={g: len(c) for g, c in control.items()}, finished_twice=twice, failed={g: len(e) for g, e in errors.items()}), races=races,
                sources_sha256={p.relative_to(build.ROOT).as_posix(): sha(p.read_bytes()) for p in
                                (Path(__file__), once_test, speed_test, build.speed.HERE / 'sd_machine.py', Path(before.__file__), build.PATCH, *build.PATCHES)})


def text(result):
    races = result['races']
    lines = ',\n'.join(f'  {json.dumps(g)}: {{\n' + ',\n'.join(f'   {json.dumps(c)}: {json.dumps(x)}' for c, x in cases.items()) + '\n  }' for g, cases in races.items())
    return json.dumps(dict(result, races='@'), indent=1, ensure_ascii=False).replace('"races": "@"', f'"races": {{\n{lines}\n }}') + '\n'


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    need(not (args.write and RESULT.exists()), 'check.json exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-sd-once-check-') as tmp:
        result = json.loads(text(check(Path(tmp))))
    if args.write:
        RESULT.write_text(text(result))
    else:
        known = json.loads(RESULT.read_text())
        need(known == result, f'check.json differs from this run: {[k for k in result if known.get(k) != result[k]]}')
    print(f"same as before: {result['same_as_before']}; again with the timer: other outcome in {len(result['again_with_the_timer']['other_outcome'])}")
    print('timer ran out:', result['timer_ran_out_in'], '| the driver before:', result['driver_before'])
    print('OK')


if __name__ == '__main__':
    main()

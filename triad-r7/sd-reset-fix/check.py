#!/usr/bin/python3 -B
"""Offline checks of the driver that build.py made. Host only, no Windows; about half a minute.

1. The driver's own tests, test_driver.py (card pull, card swap, reads, writes, reset timeout and more) and
   test_pio_path_15035.py (transfers through Microsoft's sdstor.sys and sdport.sys): unchanged on the original build, as
   they were before; with card-0.2.1.0.patch on the card's driver; with reset-fix.patch on the result.
2. Crosswise: the changed lines of the tests must tell the drivers apart, so three pairs must fail at a known place.
3. recovery_test.py: how often Windows gets one read or write back, in 27 situations, and how often a command without
   data ends, in 9 situations.
4. Two faults of Microsoft's port itself, the same whichever driver it is, see README.md. A request that is sent after
   the port has marked the card as taken out is finished three times, and the driver is not asked at all. And when the
   card answers a data command of the port faster than its thread comes back, the port loses count of its commands.

--write creates check.json once; --verify runs again and compares.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('mocha_sd_reset_build', HERE / 'build.py')       # the driver's own build.py has the name build
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)
need, sha, OUT, DRIVER = build.need, build.sha, build.OUT, build.DRIVER
RESULT = HERE / 'check.json'
PORT_PATH = ('import sys, json, hashlib, pathlib; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); import test_sdport_policy_15035, replay_wp_15035 as r; '
             'r.OUT = pathlib.Path(sys.argv[2]); r.BOARD_SHA = hashlib.sha256((r.OUT / "mochasd3.sys").read_bytes()).hexdigest(); import test_pio_path_15035 as t; print(json.dumps(t.run()))')
CROSSWISE = {'the card\'s tests on the result': ('card', 'fixed', 'wrong completion []'),
             'the new tests on the card\'s driver': ('fixed', 'card', 'the line reset completed the request as well'),
             'the new tests on the driver without the part in MochaCompleteLocked': ('fixed', 'half', 'interrupt finished an expired request as well')}


def product(folder, name, receipt):
    """A build in the form which the tests expect."""
    folder.mkdir()
    image = (OUT / ('mochasd3.sys' if name == 'fixed' else f'control/{name}.sys')).read_bytes()
    need(sha(image) == receipt['files']['mochasd3.sys' if name == 'fixed' else f'control/{name}.sys'], f'{name}: not the file in receipt.json')
    (folder / 'mochasd3.sys').write_bytes(image)
    (folder / 'build.json').write_text(json.dumps(dict(sha256=sha(image), symbols=receipt['symbols'][name])))
    shutil.copy(build.base.OUT / 'SDC3.aml', folder)
    return folder


def python(*args):
    return subprocess.run([sys.executable, '-B', *map(str, args)], capture_output=True, text=True, timeout=300)


def last_line(done):
    return (done.stderr.strip().splitlines() or ['no message'])[-1]


def driver_test(tests, folder):
    done = python(tests / 'test_driver.py', '--output', folder)
    return done.returncode, last_line(done), done


def port_test(tests, folder):
    done = python('-c', PORT_PATH, tests, folder)
    need(done.returncode == 0, f'test_pio_path_15035.py: {done.stderr[-1500:]}')
    seen = json.loads(done.stdout)
    need(seen['status'] == 'PASS', 'test_pio_path_15035.py did not pass')
    return dict(driver_sha256=seen['inputs_sha256']['mochasd3.sys'], transfers=len(seen['v2']))


def recovery(tests, folder):
    done = python(HERE / 'recovery_test.py', tests, folder)
    need(done.returncode == 0, 'recovery_test.py: ' + done.stderr[-1500:])
    return json.loads(done.stdout)


def check(work):
    receipt = json.loads(build.RECEIPT.read_text())
    tests = {'original': build.tree(work / 'original'), 'card': build.tree(work / 'card', build.CARD_PATCH), 'fixed': build.tree(work / 'fixed', build.CARD_PATCH, build.FIX_PATCH)}
    shutil.copytree(build.base.OUT, work / 'b-original')
    folder = {'original': work / 'b-original'}
    made = lambda name, use: product(work / f'b-{name}-{use}', name, receipt)          # test_driver.py leaves a file in it
    with ThreadPoolExecutor(4) as pool:
        own = {name: pool.submit(driver_test, tests[name], folder.get(name) or made(name, 'own')) for name in tests}
        cross = {what: pool.submit(driver_test, tests[a], made(b, f'cross-{a}')) for what, (a, b, _) in CROSSWISE.items()}
        port = {name: pool.submit(port_test, tests[name], made(name, 'port')) for name in ('card', 'fixed')}
        plain = pool.submit(python, tests['original'] / 'test_pio_path_15035.py')
        times = {name: pool.submit(recovery, tests['fixed' if name == 'half' else name], made(name, 'recovery')) for name in ('card', 'half', 'fixed')}
        out = {'driver_tests': {}, 'crosswise': {}}
        for name, job in own.items():
            code, _, done = job.result()
            need(code == 0, f'test_driver.py on {name}: {done.stderr[-1500:]}')
            seen = json.loads(done.stdout)
            out['driver_tests'][name] = dict(groups=seen['arm_callback_groups'], aml_cases=seen['aml_cases'], with_the_port=seen['joint_15035']['cases'])
        for what, job in cross.items():
            code, line, _ = job.result()
            need(code != 0 and line.endswith(CROSSWISE[what][2]), f'{what}: ended with {code}, {line}')
            out['crosswise'][what] = line
        need(plain.result().returncode == 0, 'test_pio_path_15035.py, unchanged: ' + plain.result().stderr[-1500:])
        out['port_path'] = {'original': 'PASS', **{name: job.result() for name, job in port.items()}}
        seen = {name: job.result() for name, job in times.items()}
        out['times_a_request_comes_back'] = {name: x['result'] for name, x in seen.items()}
        out['times_a_command_without_data_ends'] = {name: x['commands'] for name, x in seen.items()}
        out['a_new_request_after_the_card_is_marked_as_taken_out'] = {name: x['port_alone'] for name, x in seen.items()}
        out['the_card_answers_faster_than_the_thread_of_the_port'] = {name: x['too_fast'] for name, x in seen.items()}
    count = {name: {case: x[0] for case, x in seen.items()} for name, seen in out['times_a_request_comes_back'].items()}
    late = {case for case in count['fixed'] if case.startswith('between timeout and recovery')}
    need(len(late) == 4 and len(count['fixed']) == 27, 'the list of situations')
    need(all(x[0] == 1 and x[2] for x in out['times_a_request_comes_back']['fixed'].values()), 'the result does not give every request back exactly once')
    need({case for case, n in count['half'].items() if n == 2} == late, 'the driver without the part in MochaCompleteLocked')
    need({case for case, n in count['card'].items() if n == 2} == {case for case in count['card'] if 'timeout' in case and 'reports' not in case}, 'the driver on the card')
    more = {name: {case for case, x in seen.items() if x[0] != 1 or not x[2]} for name, seen in out['times_a_command_without_data_ends'].items()}
    late = {case for case in out['times_a_command_without_data_ends']['fixed'] if case.startswith('between timeout and recovery')}
    need(len(late) == 4 and len(out['times_a_command_without_data_ends']['fixed']) == 9 and
         more == dict(card=late | {'timeout', 'timeout, and the line reset fails as well'}, half=late, fixed=set()), f'commands without data: {more}')
    alone = dict(sdport_returns_to=['0x2b4c', '0x326a', '0x1e20'], driver_asked=0)
    need(all(x == dict(read=alone, write=alone) for x in out['a_new_request_after_the_card_is_marked_as_taken_out'].values()), 'the port after a removal')
    order = {'thread first': [True, True, False, False], 'answer first': [False, False, True, True]}
    need(all({name: list(x.values()) for name, x in seen.items()} == order for seen in out['the_card_answers_faster_than_the_thread_of_the_port'].values()), 'the port and a fast answer')
    return dict(label='离线', **out, sources_sha256={p.name: sha(p.read_bytes()) for p in (Path(__file__), HERE / 'recovery_test.py', build.CARD_PATCH, build.FIX_PATCH)},
                drivers_sha256={name: receipt['files']['mochasd3.sys' if name == 'fixed' else f'control/{name}.sys'] for name in ('card', 'half', 'fixed')})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    need(not (args.write and RESULT.exists()), 'check.json exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-sd-reset-check-') as tmp:
        result = check(Path(tmp))
    if args.write:
        RESULT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    else:
        need(json.loads(RESULT.read_text()) == result, 'check.json differs from this run')
    for name, seen in result['times_a_request_comes_back'].items():
        ends = result['times_a_command_without_data_ends'][name].values()
        print(f'{name:6}', f'{sum(x[0] == 1 for x in seen.values())} of {len(seen)} situations: the request comes back exactly once;',
              f'{sum(x[0] == 1 for x in ends)} of {len(ends)}: a command without data ends exactly once')
    print('OK')


if __name__ == '__main__':
    main()

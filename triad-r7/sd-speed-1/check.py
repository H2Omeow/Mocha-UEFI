#!/usr/bin/python3 -B
"""Offline checks of the driver that build.py made. Host only, no Windows; about a minute on a computer with nothing else to do.

1. The driver's own tests, without the value "Speed" in the registry: test_driver.py, test_pio_path_15035.py and
   ../sd-reset-fix/recovery_test.py. They must pass, and the last one must say the same as about the repaired driver.
2. speed_test.py: the driver with Microsoft's sdport.sys and sdstor.sys on a model of the controller and the card, in all the
   situations of its list. Without the value every step must be the same as with the repaired driver.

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


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = load('mocha_sd_speed_build', HERE / 'build.py')
fix, need, sha = build.fix, build.need, build.sha
old = load('mocha_sd_reset_check', fix.HERE / 'check.py')
RESULT = HERE / 'check.json'


def product(folder, image, symbols):
    """A build in the form which the tests expect."""
    folder.mkdir()
    (folder / 'mochasd3.sys').write_bytes(image)
    (folder / 'build.json').write_text(json.dumps(dict(sha256=sha(image), symbols=symbols)))
    shutil.copy(fix.base.OUT / 'SDC3.aml', folder)
    return folder


def speed(tests, new, before):
    done = subprocess.run([sys.executable, '-B', HERE / 'speed_test.py', tests, new, before], capture_output=True, text=True, timeout=1500)
    need(done.returncode == 0, 'speed_test.py: ' + done.stderr[-1500:])
    seen = json.loads(done.stdout)
    failed = [f"{group}, {case}: {x['error']}" for group, cases in seen.items() for case, x in cases.items() if not x['ok']]
    need(not failed, f'speed_test.py: {len(failed)} situations failed: ' + '; '.join(failed[:5]))
    return {group: {case: x['seen'] for case, x in cases.items()} for group, cases in seen.items()}


def check(work):
    receipt, repaired = json.loads(build.RECEIPT.read_text()), json.loads(fix.RECEIPT.read_text())
    image, before = (build.OUT / 'mochasd3.sys').read_bytes(), (fix.OUT / 'mochasd3.sys').read_bytes()
    need(sha(image) == receipt['sha256'] and sha(before) == build.REPAIRED, 'not the files in the receipts')
    tests = fix.tree(work / 'speed', fix.CARD_PATCH, fix.FIX_PATCH, build.PATCH)
    made = lambda use: product(work / use, image, receipt['symbols'])      # test_driver.py leaves a file in it
    with ThreadPoolExecutor(4) as pool:
        jobs = dict(own=pool.submit(old.driver_test, tests, made('own')), port=pool.submit(old.port_test, tests, made('port')), recovery=pool.submit(old.recovery, tests, made('recovery')),
                    speed=pool.submit(speed, tests, made('new'), product(work / 'before', before, repaired['symbols']['fixed'])))
        code, _, done = jobs['own'].result()
        need(code == 0, 'test_driver.py: ' + done.stderr[-1500:])
        own, port, recovery, situations = json.loads(done.stdout), *(jobs[name].result() for name in ('port', 'recovery', 'speed'))
    known = json.loads(old.RESULT.read_text())
    for name, where in dict(result='times_a_request_comes_back', commands='times_a_command_without_data_ends', port_alone='a_new_request_after_the_card_is_marked_as_taken_out',
                            too_fast='the_card_answers_faster_than_the_thread_of_the_port').items():
        need(recovery[name] == known[where]['fixed'], f'recovery_test.py: {where} is not the same as with the repaired driver')
    same = {case: x for case, x in situations['as before'].items()}
    need(len({x['sha256'] for case, x in same.items() if 'later' not in case}) == len({x['sha256'] for case, x in same.items() if 'later' in case}) == 1, 'as before')
    return dict(label='离线', driver_sha256=sha(image), repaired_driver_sha256=sha(before),
                own_tests_without_the_value=dict(test_driver=dict(groups=own['arm_callback_groups'], aml_cases=own['aml_cases'], with_the_port=own['joint_15035']['cases']),
                                                 test_pio_path_15035=port, recovery_test=dict(situations=len(recovery['result']) + len(recovery['commands']), same_as_the_repaired_driver=True)),
                situations={group: len(cases) for group, cases in situations.items()}, all_situations=sum(map(len, situations.values())), seen=situations,
                sources_sha256={p.relative_to(build.ROOT).as_posix(): sha(p.read_bytes()) for p in
                                (Path(__file__), HERE / 'speed_test.py', HERE / 'sd_machine.py', HERE / 'log.py', build.PATCH, fix.CARD_PATCH, fix.FIX_PATCH, fix.HERE / 'recovery_test.py')})


def text(result):
    """JSON with one line for each situation."""
    seen = result['seen']
    lines = ',\n'.join(f'  {json.dumps(group, ensure_ascii=False)}: {{\n' + ',\n'.join(f'   {json.dumps(case, ensure_ascii=False)}: {json.dumps(x, ensure_ascii=False)}' for case, x in cases.items()) +
                       '\n  }' for group, cases in seen.items())
    return json.dumps(dict(result, seen='@'), indent=1, ensure_ascii=False).replace('"seen": "@"', f'"seen": {{\n{lines}\n }}') + '\n'


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    need(not (args.write and RESULT.exists()), 'check.json exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-sd-speed-check-') as tmp:
        result = json.loads(text(check(Path(tmp))))
    if args.write:
        RESULT.write_text(text(result))
    else:
        known = json.loads(RESULT.read_text())
        differ = [f'{group}: {case}' for group, cases in result['seen'].items() for case, x in cases.items() if known['seen'].get(group, {}).get(case) != x]
        need(known == result, f'check.json differs from this run {differ[:5]}')
    for group, count in result['situations'].items():
        print(f'{group:34} {count:4} situations passed')
    print(f"{result['all_situations']} situations, and the driver's own tests")
    print('OK')


if __name__ == '__main__':
    main()

#!/usr/bin/python3 -B
"""Checks of the drivers in build/windows-triad-r7/wifi-connect-2. Host only; no guest, no tablet, no card.

Builds the patched tree and that of wifi-connect-1 again (the files must equal the stored ones) and then runs at the same time:
  model, sdio_startup, ndis_regression, power, sdbus_abort, wdk_abi   the project's own tests, extended by the patch
  router      the driver's portable code joins thirteen made-up networks five times each, without a new start of the firmware (router.py)
  sleeping    a chip that sleeps is woken up, or its registers are told
  on the board    both drivers that were on the card, switched off and on again, fail as the tablet noted it (portable code)
  on the card     the driver that is on the card (wifi-connect-1, its real ARM code) fails after Windows' reset as the tablet noted it,
              and in the new checks of the switch and of the address
  imports     every kernel function that is new against wifi-start-fix-2 is exported by the ntoskrnl.exe of 15035
  record      trail.py reads the records that the driver left in ndis_regression and in power
mochawifi.sys is byte for byte that of wifi-start-fix-2; its checks are in ../wifi-start-fix/checks.json.
--write stores checks.json, --verify compares with it.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
RESULT = HERE / 'checks.json'
SCRIPTS = ('check.py', 'router.py', 'trail.py', 'chip_model.c')
# One scenario of power_15035.py with another driver, and what that driver noted at its last start. A second argument: do not ask for the address first.
SCENARIO = '''import sys
sys.path.insert(0, 'wifi-ndis/tests')
import power_15035 as p
made = []
class Seen(p.PowerMiniport):
    def __init__(self, *a):
        super().__init__(*a)
        made.append(self)
p.PowerMiniport = Seen
p.names()
if sys.argv[2:]: p.Net.boot = lambda net: None
try: getattr(p, sys.argv[1])()
except AssertionError as why:
    notes = dict(made[-1].notes)
    result = notes['MochaStartResult']
    raise SystemExit(f"{why}; last start: step {notes['MochaStartStep']}, result {result - (result >> 31 << 32)}")
'''


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


build, router, trail = (load('wifi_connect_2_' + n, HERE / f'{n}.py') for n in ('build', 'router', 'trail'))
before = load('wifi_connect_check', HERE.parent / 'wifi-connect/check.py')
before.trail = trail                    # its record() reads with the new words
need = build.need


def records(folder):
    facts = before.record((folder / 'record.bin').read_bytes())
    _, rows = trail.parse((folder / 'record-sleeping.bin').read_bytes())
    texts = [trail.tell(row)[0] for row in rows]
    told = '芯片没启动成，停在第 3 步（启用功能 1），当时读到 要求打开的: 功能 1，已经就绪的: 没有，时钟寄存器: 0x00，睡眠寄存器: 0x00'
    need(told in texts and not any(t[0].isdigit() for t in texts), f'record of a sleeping chip: {texts}')
    need(trail.tell((0, 21, 0, 4, 0x01210202, 8))[0].endswith('已经就绪的: 功能 1，时钟寄存器: 0x21，睡眠寄存器: 读不到'), 'registers in words')
    return dict(facts, sleeping_chip=told)


def run_all(work):
    (_, old, _), (tree, files, _) = build.both(work)
    names = [n for n in files if (build.OUT / n).exists()]
    need(len(names) == 7 and all(files[n].read_bytes() == (build.OUT / n).read_bytes() for n in names), 'the stored files are not this build')
    need(all(old[n].read_bytes() == (build.connect.OUT / n).read_bytes() for n in names), 'wifi-connect-1 is not what was built from it')

    def timed(name, act):
        start = time.monotonic()
        result = act()
        print(f'{name}: pass ({time.monotonic() - start:.0f} s)', flush=True)
        return name, result

    def python(net, *args):
        env = dict(os.environ, MOCHA_WIFI_BUILD_ROOT=str(net), PYTHONDONTWRITEBYTECODE='1')
        return subprocess.run([sys.executable, '-B', *args], cwd=tree, env=env, capture_output=True, text=True)

    def test(name):
        done = python(work / 'new/out/net', *before.TESTS[name])
        need(done.returncode == 0, f'{name}: {(done.stderr or done.stdout)[-2500:]}')
        return 'pass'

    def old_driver():
        """What stops the driver on the card: a reset, as on the tablet, the switch, and netsh's question for the address."""
        told = {}
        for title, args, want in (('reset', ['reset_first'], 'the chip does not run after the reset; last start: step 3, result -8'),
                                  ('switch', ['switched', 'no address'], 'switched 0: None 1 True; last start: step 16, result 0'),
                                  ('address', ['switched'], '802_3_CURRENT_ADDRESS query returned 0xc00000bb, expected SUCCESS; last start: step 16, result 0')):
            done = python(work / 'old/out/net', '-c', SCENARIO, *args)
            need(done.returncode and done.stderr.strip() == want, f'{title} with the driver on the card: {(done.stdout + done.stderr)[-900:]}')
            told[title] = 'fails: ' + want
        return told
    for part in ('router', 'sleeping', 'board'): (work / part).mkdir()
    own = (files['MochaWlan.sys'], files['MochaWlan.map'])
    acts = {name: lambda name=name: test(name) for name in before.TESTS}
    acts.update({'router': lambda: router.stories(tree, *own, work / 'router'), 'sleeping': lambda: router.awake_again(tree, *own, work / 'sleeping'),
                 'on the board': lambda: router.as_on_the_board(tree, *own, (build.PATCH, build.connect.PATCH), work / 'board'),
                 'on the card': old_driver, 'imports': lambda: before.imports(files)})
    with ThreadPoolExecutor(len(acts)) as pool:
        results = dict(j.result() for j in [pool.submit(timed, *a) for a in acts.items()])
    results['record'] = timed('record', lambda: records(work / 'new/out/net/wifi-ndis/validation'))[1]
    return dict(label='离线', files_sha256={n: build.sha(files[n].read_bytes()) for n in sorted(names)}, patch_sha256=build.sha(build.PATCH.read_bytes()),
                scripts_sha256={n: build.sha((HERE / n).read_bytes()) for n in SCRIPTS}, results={k: results[k] for k in sorted(results)})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-connect-2-check-') as tmp:
        result = run_all(Path(tmp))
    text = json.dumps(result, indent=1, ensure_ascii=False) + '\n'
    if args.write: RESULT.write_text(text)
    if args.verify and RESULT.read_text() != text: raise SystemExit('FAIL: checks.json differs')
    print('OK')


if __name__ == '__main__':
    main()

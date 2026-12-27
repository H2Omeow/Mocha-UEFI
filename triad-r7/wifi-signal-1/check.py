#!/usr/bin/python3 -B
"""Checks of the driver in build/windows-triad-r7/wifi-signal-1. Host only; no guest, no tablet, no card.

Builds the patched tree and that of wifi-connect-2 again (the files must equal the stored ones) and then runs at the same time:
  model, sdio_startup, ndis_regression, power, sdbus_abort, wdk_abi   the project's own tests, extended by the patch (new: "strength")
  router      the driver's portable code joins thirteen made-up networks five times each (../wifi-connect-2/router.py)
  on the card     the driver that is on the card (wifi-connect-2, its real ARM code) in the new test: takes the value that was heard last,
              and does not tell Windows the link quality
  imports     every kernel function that is new against wifi-start-fix-2 is exported by the ntoskrnl.exe of 15035
  record      trail.py reads the records that the driver left in ndis_regression and in power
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
SCRIPTS = ('check.py', 'trail.py')
SCENARIO = '''import sys
sys.path.insert(0, 'wifi-ndis/tests')
import ndis_regression as n
net = n.Net(n.Miniport(n.load()).initialize())
heard = {}
if sys.argv[1] == 'search':
    for name, order in (('own channel last', [(-66, False), (-30, True)]), ('own channel first', [(-30, True), (-66, False)])):
        rid = net.request_scan(())
        for rssi, own in order: net.m.card.report_bss(n.AP, 6, rssi, own=own)
        heard[name] = net.finish_scan(rid)[n.AP]['rssi']
else:
    begun = len(net.m.events)
    net.scan(); net.configure(); net.oid('DOT11_CONNECT_REQUEST')
    net.m.card.notify(kind=16, flags=1); net.m.pump(); net.m.card.ms += 60000; net.m.pump()
    names = {v: k for k, v in net.k.items() if k.startswith('NDIS_STATUS_')}
    heard = dict(told=[names.get(e[0], hex(e[0])).replace('NDIS_STATUS_', '').replace('DOT11_', '') for e in net.m.events[begun:]], asked=net.m.card.commands.count((127, 0)))
import json; print(json.dumps(heard))
'''


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


build, trail = (load('wifi_signal_1_' + n, HERE / f'{n}.py') for n in ('build', 'trail'))
second = load('wifi_connect_2_check', HERE.parent / 'wifi-connect-2/check.py')
first, router, need = second.before, second.router, build.need


def records(folder):
    second.trail.tell = first.trail.tell = trail.tell
    facts = second.records(folder)
    _, rows = trail.parse((folder / 'record.bin').read_bytes())
    texts = [trail.tell(row)[0] for row in rows]
    want = ['这次搜索听到它 1 次，最弱 -57 dBm；用的值是在它自己的频道上量的', '刚连上，用搜索时的信号 -57 dBm，告诉 Windows 86（满分 100）']
    need(all(w in texts for w in want), f'the signal in the record: {[t for t in texts if "dBm" in t]}')
    return dict(facts, signal=want)


def run_all(work):
    (_, old, _), (tree, files, _) = build.both(work)
    names = [n for n in files if (build.OUT / n).exists()]
    need(len(names) == 7 and all(files[n].read_bytes() == (build.OUT / n).read_bytes() for n in names), 'the stored files are not this build')
    need(all(old[n].read_bytes() == (build.before.OUT / n).read_bytes() for n in names), 'wifi-connect-2 is not what was built from it')

    def timed(name, act):
        start = time.monotonic()
        result = act()
        print(f'{name}: pass ({time.monotonic() - start:.0f} s)', flush=True)
        return name, result

    def python(net, *args):
        env = dict(os.environ, MOCHA_WIFI_BUILD_ROOT=str(net), PYTHONDONTWRITEBYTECODE='1')
        return subprocess.run([sys.executable, '-B', *args], cwd=tree, env=env, capture_output=True, text=True)

    def test(name):
        done = python(work / 'new/out/net', *first.TESTS[name])
        need(done.returncode == 0, f'{name}: {(done.stderr or done.stdout)[-2500:]}')
        return 'pass'

    def both_drivers():
        told = {}
        for driver in ('old', 'new'):
            for part in ('search', 'connection'):
                done = python(work / driver / 'out/net', '-c', SCENARIO, part)
                need(done.returncode == 0, f'{driver} driver, {part}: {done.stderr[-1500:]}')
                told[driver, part] = json.loads(done.stdout)
        need(told['old', 'search'] == {'own channel last': -30, 'own channel first': -66}, f'the driver on the card, search: {told}')
        need(told['new', 'search'] == {'own channel last': -30, 'own channel first': -30}, f'the new driver, search: {told}')
        start = ['SCAN_CONFIRM', 'CONNECTION_START', 'ASSOCIATION_START', 'ASSOCIATION_COMPLETION', 'CONNECTION_COMPLETION', 'LINK_STATE']
        need(told['old', 'connection'] == dict(told=start, asked=0), f'the driver on the card, connection: {told}')
        need(told['new', 'connection'] == dict(told=start + ['LINK_QUALITY'], asked=0), f'the new driver, connection: {told}')    # the port is closed
        return {f'{driver}: {part}': value for (driver, part), value in told.items()}
    (work / 'router').mkdir()
    own = (files['MochaWlan.sys'], files['MochaWlan.map'])
    acts = {name: lambda name=name: test(name) for name in first.TESTS}
    acts.update({'router': lambda: router.stories(tree, *own, work / 'router'), 'on the card': both_drivers, 'imports': lambda: first.imports(files)})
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
    with tempfile.TemporaryDirectory(dir=build.TMP, prefix='mocha-wifi-signal-1-check-') as tmp:
        result = run_all(Path(tmp))
    text = json.dumps(result, indent=1, ensure_ascii=False) + '\n'
    if args.write: RESULT.write_text(text)
    if args.verify and RESULT.read_text() != text: raise SystemExit('FAIL: checks.json differs')
    print('OK')


if __name__ == '__main__':
    main()

#!/usr/bin/python3 -B
"""Checks of the drivers in build/windows-triad-r7/wifi-connect-1. Host only; no guest, no tablet, no card.

Builds the patched tree again (the files must equal the stored ones) and then runs at the same time:
  model, sdio_startup, ndis_regression, power, sdbus_abort, wdk_abi   the project's own tests, extended by the patch
  router      the driver's portable code joins twelve made-up networks, or fails to where it should (router.py)
  old order   the same made-up chip with the start order of the driver that was on the card fails as the tablet noted it
  imports     every kernel function that is new against wifi-start-fix-2 is exported by the ntoskrnl.exe of 15035
  record      trail.py reads the record that the driver left in ndis_regression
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

import pefile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RESULT = HERE / 'checks.json'
KERNEL = ROOT / 'build/win15035-idle-check.3nBYD9X5/ntoskrnl.exe'
KERNEL_SHA = '4d543dcdce34d2dbc110'
SCRIPTS = ('check.py', 'router.py', 'trail.py', 'chip_model.c', 'access_point.c')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


build, router, trail = (load('wifi_connect_' + n, HERE / f'{n}.py') for n in ('build', 'router', 'trail'))
TESTS = load('wifi_start_fix_check', HERE.parent / 'wifi-start-fix/check.py').TESTS


def imports(files):
    def functions(path):
        pe = pefile.PE(data=Path(path).read_bytes(), fast_load=True)
        pe.parse_data_directories([pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_IMPORT']])
        return {(d.dll.decode().lower(), i.name.decode()) for d in pe.DIRECTORY_ENTRY_IMPORT for i in d.imports}
    kernel = KERNEL.read_bytes()
    build.need(build.sha(kernel).startswith(KERNEL_SHA), 'another ntoskrnl.exe')
    pe = pefile.PE(data=kernel, fast_load=True)
    pe.parse_data_directories([pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_EXPORT']])
    offered, new = {e.name.decode() for e in pe.DIRECTORY_ENTRY_EXPORT.symbols if e.name}, {}
    for name in build.NEW:
        more = functions(files[name]) - functions(build.start_fix.OUT / name)
        build.need(all(dll == 'ntoskrnl.exe' and f in offered for dll, f in more), f'{name}: 15035 lacks one of {sorted(more)}')
        new[name] = sorted(f for _, f in more)
    return new


def record(blob):
    head, rows = trail.parse(blob)
    texts = [trail.tell(row)[0] for row in rows]
    tries = [end for _, _, end in trail.attempts(rows)]
    build.need(head['run'] == 1 and not head['lost'] and len(rows) == head['total'], 'record: heading')
    build.need(not any(t[0].isdigit() for t in texts), 'record: a row without words')
    build.need(len(tries) == 8 and sum(t.startswith('被驱动拒绝') for t in tries) == 4 and sum(t.startswith('停在“要地址”之前') for t in tries) == 2, f'record: {tries}')
    return dict(rows=len(rows), connection_requests=len(tries))


def run_all(work):
    tree, files, _ = build.link(work / 'new', True)
    names = [n for n in files if (build.OUT / n).exists()]
    build.need(len(names) == 7 and all(files[n].read_bytes() == (build.OUT / n).read_bytes() for n in names), 'the stored files are not this build')
    net = work / 'new/out/net'
    env = dict(os.environ, MOCHA_WIFI_BUILD_ROOT=str(net), PYTHONDONTWRITEBYTECODE='1')

    def timed(name, act):
        start = time.monotonic()
        result = act()
        print(f'{name}: pass ({time.monotonic() - start:.0f} s)', flush=True)
        return name, result

    def test(name):
        done = subprocess.run([sys.executable, '-B', *TESTS[name]], cwd=tree, env=env, capture_output=True, text=True)
        build.need(done.returncode == 0, f'{name}: {(done.stderr or done.stdout)[-2500:]}')
        return 'pass'
    (work / 'router').mkdir()
    own = (files['MochaWlan.sys'], files['MochaWlan.map'])
    acts = {name: lambda name=name: test(name) for name in TESTS}
    acts.update({'router': lambda: router.stories(tree, *own, work / 'router'), 'old order': lambda: router.as_on_the_card(tree, *own, build.PATCH, work),
                 'imports': lambda: imports(files)})
    with ThreadPoolExecutor(len(acts)) as pool:
        results = dict(j.result() for j in [pool.submit(timed, *a) for a in acts.items()])
    results['record'] = timed('record', lambda: record((net / 'wifi-ndis/validation/record.bin').read_bytes()))[1]
    return dict(label='离线', files_sha256={n: build.sha(files[n].read_bytes()) for n in sorted(names)}, patch_sha256=build.sha(build.PATCH.read_bytes()),
                scripts_sha256={n: build.sha((HERE / n).read_bytes()) for n in SCRIPTS}, results={k: results[k] for k in sorted(results)})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-connect-check-') as tmp:
        result = run_all(Path(tmp))
    text = json.dumps(result, indent=1, ensure_ascii=False) + '\n'
    if args.write: RESULT.write_text(text)
    if args.verify and RESULT.read_text() != text: raise SystemExit('FAIL: checks.json differs')
    print('OK')


if __name__ == '__main__':
    main()

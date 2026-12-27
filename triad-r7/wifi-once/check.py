#!/usr/bin/python3 -B
"""Checks of the WLAN host driver in build/windows-triad-r7/wifi-once-1. Host only; no guest, no tablet, no card. About a minute.

Builds the patched tree again (the file must equal the stored one) and runs at the same time:
  new      once.py with the new driver: every order of every command gives the IRP back exactly once
  old      the same with the driver that is on the card now: it must fail, or the model shows nothing
  broken   four repairs with a mistake in them: each must fail
  host     the project's own checks of mochawifi.sys, with those of ../wifi-start-fix/check.py. There the requests carry no
           timer that the driver knows, so they also show that it falls back to the old way with another sdport.sys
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

import pefile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
RESULT, START_CHECK = HERE / 'checks.json', HERE.parent / 'wifi-start-fix/check.py'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build = load('wifi_once_build', HERE / 'build.py')
need, sha = build.need, build.sha
once = load('wifi_once_model', HERE / 'once.py')
NOT_READY = '''        if (!MochaClaim(r)) return STATUS_PENDING;
'''
BROKEN = {'does not look whether the timer was first': ('    return KeCancelTimer(timer);\n', '    KeCancelTimer(timer);\n    return TRUE;\n', 'twice'),
          'forgets the way out for a host that is not ready': (NOT_READY, '', 'twice'),
          'waits for a timer that the port never started': ('    if (slot && slot[PORT_SLOT_POLLED]) return TRUE;', '    if (0) return TRUE;', 'polled'),
          'stops the timer and leaves the request to the port': ('    return KeCancelTimer(timer);\n', '    KeCancelTimer(timer);\n    return FALSE;\n', 'never')}
POLLED = '0x0, given back'
LONG = [['CMD53 read'], ['CMD53 read, damaged data'], ['CMD53 write', 'CMD53 write, the chip says no']]
PARTS = LONG + [[n for n in once.COMMANDS if n not in sum(LONG, [])]]


def python(*args):
    done = subprocess.run([sys.executable, '-B', *map(str, args)], capture_output=True, text=True)
    need(done.returncode == 0, f'{args[0]}: {(done.stderr or done.stdout)[-2500:]}')
    return json.loads(done.stdout.splitlines()[-1])


def host_only(tree, out):
    """In a process of its own: link only mochawifi.sys of this tree, with the table of its symbols."""
    os.environ['_LINK_'] = '/tsaware:no'
    b = load('board_build', tree / 'wifi-board/build.py')
    out.mkdir()
    b.OUT = out
    b.firmware()
    manifest = b.host()
    (out / 'build.json').write_text(json.dumps(manifest))
    print(json.dumps(manifest['sha256']))


def run_all(work):
    def make(name, patched, change=None):
        """The linked host driver of one tree."""
        def apply(root):
            if patched: build.patch(root)
            if change:
                text = (root / build.SOURCE).read_text()
                need(text.count(change[0]) == 1, name + ': the place is not there')
                (root / build.SOURCE).write_text(text.replace(*change[:2]))
        tree = build.start.tree(work / name, True)
        apply(tree)
        python(HERE / 'check.py', '--host-only', tree, work / name / 'host')
        return tree, work / name / 'host'

    def orders(folder, names, *most): return python(HERE / 'once.py', folder / 'mochawifi.sys', folder / 'build.json', *most, *names)

    def new():
        tree, folder = make('new', True)
        need((folder / 'mochawifi.sys').read_bytes() == (build.OUT / build.NAME).read_bytes(), 'the stored file is not this build')
        jobs = [pool.submit(orders, folder, part) for part in PARTS]
        (work / 'check').mkdir()
        more = pool.submit(python, START_CHECK, '--host', tree, folder / 'mochawifi.sys', work / 'check')
        return folder, jobs, more

    def old():
        _, folder = make('old', False)
        return folder, [pool.submit(orders, folder, part, '--most', 600) for part in PARTS]

    def broken(n, name):
        _, folder = make(f'broken-{n}', True, BROKEN[name])
        return orders(folder, ['CMD52', 'CMD52, the host is not ready'], '--most', 600)

    with ThreadPoolExecutor(2) as first, ThreadPoolExecutor(5) as pool:
        a, b = first.submit(new), first.submit(old)
        c = [first.submit(broken, n, name) for n, name in enumerate(BROKEN)]
        folder, jobs, more = a.result()
        was, old_jobs = b.result()
        results = {n: r for j in jobs for n, r in j.result()['commands'].items()}
        before = {n: r for j in old_jobs for n, r in j.result()['commands'].items()}
        wrong = [j.result() for j in c]
        need({j.result()['polled'] for j in (*jobs, *old_jobs)} == {POLLED}, 'without a timer the driver does not finish a command')
        host = more.result()
    imports = [{i.name.decode() for d in pefile.PE(str(f / 'mochawifi.sys')).DIRECTORY_ENTRY_IMPORT for i in d.imports} for f in (was, folder)]
    need(imports[1] - imports[0] == {'KeCancelTimer'} and imports[0] <= imports[1], 'the driver asks Windows for something else as well')
    need(set(results) == set(before) == set(once.COMMANDS), 'a command is missing')
    for n, r in results.items():
        print(f"{n}: new {r['once']} of {r['ends']} orders right, old {before[n]['twice']} of {before[n]['ends']} twice")
        need(r['ends'] == r['once'] > 0 and not r['twice'] and not r['never'], f'{n}: not exactly once: {r}')
        need(before[n]['twice'] > 0, f'{n}: the old driver passes as well')
    seen = {}
    for (name, (_, _, how)), r in zip(BROKEN.items(), wrong):
        seen[name] = r['polled'] if how == 'polled' else {n: x[how] for n, x in r['commands'].items()}
        need(seen[name] != POLLED if how == 'polled' else any(seen[name].values()), name + ': not noticed')
        print(f'broken: {name}: noticed, {how} {seen[name]}')
    print('host: pass')
    return dict(label='离线', file_sha256=sha((folder / 'mochawifi.sys').read_bytes()), before_sha256=sha((was / 'mochawifi.sys').read_bytes()),
                sdport_sha256=once.SDPORT_SHA256, patch_sha256=sha(build.PATCH.read_bytes()), check_py_sha256=sha(Path(__file__).read_bytes()),
                once_py_sha256=sha((HERE / 'once.py').read_bytes()), start_fix_check_py_sha256=sha(START_CHECK.read_bytes()),
                new_import=sorted(imports[1] - imports[0]), new=results, old_first_600_states=before, broken=seen, host=host)


def main():
    if sys.argv[1:2] == ['--host-only']: return host_only(*map(Path, sys.argv[2:4]))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(dir=os.environ.get('MOCHA_TMP', '/var/tmp'), prefix='mocha-wifi-once-check-') as tmp:
        result = run_all(Path(tmp))
    text = json.dumps(result, indent=1, ensure_ascii=False) + '\n'
    if args.write: RESULT.write_text(text)
    if args.verify and RESULT.read_text() != text: raise SystemExit('FAIL: checks.json differs')
    print('OK')


if __name__ == '__main__':
    main()

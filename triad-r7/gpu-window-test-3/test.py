#!/usr/bin/python3 -B
"""Does window-test see what it is to see? It runs here on Wine's Direct3D, on a screen that nobody sees: once as it is, and twice with a mistake
built in; and with the processor of the tablet, as it will be on the card (on_arm.py), also at 200 % as there. Version 2 at 200 % has to say, line
by line, what it said on the tablet on 2026-12-29 (TABLET, kept as sums). That takes some minutes: it looks six times at each wrong window.
Says nothing about our driver.   test.py --prefix FOLDER [--write]   (a wine prefix to use again; a new one takes 1.7 GB)"""
import argparse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build                                                    # noqa: E402
import on_arm                                                   # noqa: E402

OLD = build.OUT.with_name('gpu-window-test-2') / 'window-test.exe'
# of the 243 lines that say how many dots were wrong, and where nothing was; without the colours of what lay around the window
TABLET = '243 lines, c299f31b57e5378189117b31671b2ffeedd73a1d746ea347d1b0c891b3b2a35a'

HOST = ['--target=x86_64-pc-windows-msvc', '-D_AMD64_=1', '-DGPU_NAME=L""']


def play(folder, prefix):
    env = dict(os.environ, WINEPREFIX=str(prefix), WINEDEBUG='-all', WINEDLLOVERRIDES='mscoree=;mshtml=;winemenubuilder.exe=')
    with open(folder / 'said.txt', 'wb') as f:
        code = subprocess.run(['xvfb-run', '-a', '-s', '-screen 0 1280x1024x24', 'wine', 'window-test.exe', 'go'], cwd=folder, env=env, stdout=f,
                              stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=200).returncode
    subprocess.run(['wineserver', '-k'], env=env, timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return code, (folder / 'window-test.txt').read_text(errors='replace').replace('\r', '')


def numbers(text):
    """The sum of the lines that count"""
    lines = [re.sub(r' dots wrong.*|;.*', '', l) for l in text.splitlines() if re.search(r'^== |round|desktop |moved |own |^NOT|screen', l)]
    return f'{len(lines)} lines, {build.sha(chr(10).join(lines).encode())}'


def on_the_tablets_processor(folder):
    """The finished program, at 100 % and at 200 %, the same with a desktop that is late, and version 2 at 200 %, side by side."""
    exe = folder / 'window-test.exe'
    exe.write_bytes(build.build()['window-test.exe'])
    with ProcessPoolExecutor(4) as pool:
        good, large, late, old = pool.map(on_arm.play, (exe, exe, exe, OLD), ('good', 'scaled', 'stale', 'scaled'))
    lines = [l for l in late['text'].splitlines() if 'rounds wrong' in l]
    found = {l.split()[1]: l for l in lines if l.startswith('NOT')}
    fine = lambda r: (r['code'] == 0 and not r['problem'] and r['same_in_the_file'] and not r['left'] and r['text'].count('0 of 10 rounds wrong') == 6 and
                      'screen 1536 x 2048' in r['text'] and '6 kinds, 0 wrong' in r['text'])
    ok = (fine(good), fine(large),
          late['code'] == 1 and not late['problem'] and set(found) == {'resized', 'waited', 'fresh'} and
          all('own 0, later' in l and 'again 0' in l for l in found.values()),
          old['code'] == 1 and not old['problem'] and 'screen 768 x 1024' in old['text'] and numbers(old['text']) == TABLET)
    for what, yes in zip(('it runs to its end and finds nothing wrong', 'the same at 200 %', 'a desktop that is late is found', 'version 2 at 200 % says what it said on the tablet'), ok):
        print('OK ' if yes else 'NOT', 'the processor of the tablet:', what)
    return all(ok), dict(good=good['text'].splitlines(), late=lines, at_200_percent=large['text'].splitlines(), version_2_at_200_percent=dict(ends=[l for l in old['text'].splitlines() if 'rounds wrong' in l], sum=numbers(old['text'])), exe_sha256=build.sha(exe.read_bytes()))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--prefix', type=Path, required=True)
    p.add_argument('--write', action='store_true')
    a = p.parse_args()
    prefix, results, wrong = a.prefix.resolve(), {}, 0
    prefix.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, WINEPREFIX=str(prefix), WINEDEBUG='-all', WINEDLLOVERRIDES='mscoree=;mshtml=;winemenubuilder.exe=')
    if not (prefix / 'system.reg').exists():
        subprocess.run(['xvfb-run', '-a', 'wineboot', '-u'], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=200)
    with tempfile.TemporaryDirectory(dir='/dev/shm') as t:
        jobs = []
        for spoil in range(3):
            folder = Path(t) / str(spoil)
            folder.mkdir()
            build.make(folder, HOST, 'x64', f'-DSPOIL={spoil}', '-DROUNDS=6')
            jobs.append(folder)
        with ThreadPoolExecutor(1) as beside:                               # with the tablet's processor at the same time
            arm = beside.submit(on_the_tablets_processor, Path(t))
            played = [play(folder, prefix) for folder in jobs]              # one after the other: one wine prefix has one screen
            arm_ok, arm_said = arm.result()
    details, wrong = {}, int(not arm_ok)
    for spoil, (code, text) in enumerate(played):
        details[str(spoil)] = text.splitlines()
        ends = {l.split()[1]: l for l in text.splitlines() if l.startswith(('OK ', 'NOT', '---')) and 'rounds wrong' in l}
        print(f'---- mistake {spoil}, exit {code}\n' + (text if spoil == 0 or a.write is False else '\n'.join(ends.values())))
        good = {k for k, l in ends.items() if l.startswith('OK ')}
        if spoil == 0:
            ok = len(ends) == 6 and len(good) == 6 and code == 0
        elif spoil == 1:                                                    # Wine shows no paint of the processor over Direct3D's pictures
            # (now and then Wine leaves the new part of a window black that has grown; that is found, too, and says nothing here)
            ok = code == 1 and '1 of 6' in ends['gdi'] and 'own 1, later 1, moved 1, touched 1, again 0' in ends['gdi']
        else:                                                               # not shown: every kind that shows pictures must notice
            ok = code == 1 and all('1 of 6' in ends[k] and 'again 0' in ends[k] for k in ends if k not in ('gdi',)) and 'gdi' in good
        print('OK ' if ok else 'NOT', ['nothing wrong is found where nothing is', 'a strip painted over is found', 'a picture that was not shown is found'][spoil])
        wrong += not ok
        results[str(spoil)] = dict(as_expected=bool(ok), exit=code, ends=list(ends.values()))
    if a.write and not wrong:
        (build.HERE / 'checks.json').write_text(json.dumps(dict(
            label='离线', what='window-test on the Direct3D of Wine; says nothing about our driver', results=results, on_the_tablets_processor=arm_said,
            output=details, wine=subprocess.run(['wine', '--version'], capture_output=True, text=True).stdout.strip(),
            source_sha256=build.sha((build.HERE / 'window-test.c').read_bytes()), on_arm_py_sha256=build.sha((build.HERE / 'on_arm.py').read_bytes())), indent=1, ensure_ascii=False) + '\n')
    return bool(wrong)


if __name__ == '__main__':
    raise SystemExit(main())

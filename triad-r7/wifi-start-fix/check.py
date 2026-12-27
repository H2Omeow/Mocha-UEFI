#!/usr/bin/python3 -B
"""Regression of the drivers in build/windows-triad-r7/wifi-start-fix-2. Host only; no guest, no tablet, no card.

Builds the patched tree again (the files must equal the stored ones) and runs at the same time:
  model, sdio_startup, ndis_regression, power, sdbus_abort, wdk_abi   the project's own tests, on the patched code
  host        the project's own checks of mochawifi.sys, and four more:
              a request for 50 MHz runs the bus at 24 MHz, 8 blocks of 64 bytes go through in both directions,
              a request that sdport gives up is not finished a second time,
              and Microsoft's sdport.sys 15035 starts function 2 with this host (replay.py, where the old one fails)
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
ROOT = HERE.parents[1]
RESULT = HERE / 'checks.json'
TESTS = {'model': ['wifi/model.py'], 'sdio_startup': ['wifi-ndis/tests/sdio_startup.py', '--r2b', 'build/windows-avwifi-15035/wifi-ndis'],
         'ndis_regression': ['wifi-ndis/tests/ndis_regression.py'], 'power': ['wifi-ndis/tests/power_15035.py'],
         'sdbus_abort': ['wifi-ndis/tests/sdbus_abort.py'], 'wdk_abi': ['wifi-ndis/tests/wdk_abi.py']}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def host(tree, sys_file, tmp):
    """In a process of its own: the checks of wifi-board/verify.py with their folder replaced by tmp."""
    os.environ['_LINK_'] = '/tsaware:no'
    build = load('board_build', tree / 'wifi-board/build.py')
    build.OUT = built = tmp / 'built'
    built.mkdir()
    build.firmware()
    manifest = build.host()
    assert manifest['sha256'] == build.sha(sys_file.read_bytes()), 'another mochawifi.sys'
    (built / 'build.json').write_text(json.dumps(manifest))
    v = load('board_verify', tree / 'wifi-board/verify.py')
    v.OUT, sd = built, v.sd
    out = dict(windows=v.windows(tmp), aml=v.aml(tmp), inbox_completion=v.target_completions(tmp))

    h = v.WinHost(tmp)
    assert h.init(0x700b0000) == 0
    clock = {}
    for khz in (400, 24000, 25000, 25001, 50000, 208000):
        assert h.bus(3, khz) == 0
        value = h.reg(0x2c, 2)
        half = (value >> 8) | (value & 0xc0) << 2
        assert value & 7 == 7, 'the clock is not running'
        clock[khz] = 48000 // (2 * half or 1)
    assert clock == {400: 400, 24000: 24000, 25000: 24000, 25001: 24000, 50000: 24000, 208000: 24000}, clock
    out['requested_and_real_khz'] = clock

    req, buf = sd.REQUEST, sd.BUFFER
    for direction, ready in ((1, 0x20), (2, 0x10)):
        h.request(53, direction=direction, blocks=8, size=64, response=7)
        h.put(req + 36, (0x80000000 if direction == 2 else 0) | 1 << 28 | 1 << 27 | 1 << 26 | 0x8000 << 9 | 8)
        h.reg(0x10, 4, 0)
        data = bytes(i * 7 + 3 & 255 for i in range(512))
        words = [int.from_bytes(data[i:i + 4], 'little') for i in range(0, 512, 4)]
        h.fifo_in.clear(); h.fifo_out.clear()
        h.uc.mem_write(buf, bytes(516) if direction == 1 else data + bytes(4))
        if direction == 1: h.fifo_in.extend(words)
        assert h.issue() == sd.PENDING and h.writes[-1] == (12, 4, 0x353a0022 | (16 if direction == 1 else 0))
        assert (h.reg(4, 2) & 0xfff, h.reg(6, 2)) == (64, 8), 'block size or count'
        h.dpc(1 | ready); h.finish_one(0)
        h.put(req, 3)
        for block in range(8):          # one block per buffer-ready event, then the end of the transfer
            assert h.issue() == sd.PENDING
            if block < 7: h.dpc(ready); h.finish_one(sd.MORE, block + 2)
        h.dpc(2); h.finish_one(0, 9)
        if direction == 1: assert bytes(h.uc.mem_read(buf, 516)) == data + bytes(4) and not h.fifo_in
        else: assert h.fifo_out == words
    out['blocks'] = '8 x 64 bytes, read and write'

    # 15035 sdport watches every request: after 1 s (commands) or 10 s (data) it resets both lines and finishes the
    # request itself. The driver must forget it then, and not finish it a second time; chain_test.py D runs the real thing.
    recovered = []
    for name, direction, phase in (('command without an answer', 0, 1), ('data never asked for', 1, 1), ('data stopped half way', 1, 3), ('between the phases', 1, 2)):
        for reset_ok in (True, False):
            h.self_clear_reset = reset_ok
            h.request(53 if direction else 52, direction=direction, blocks=2, size=64, response=7)
            assert h.issue() == sd.PENDING
            finished = 0
            if phase > 1:
                h.dpc(1 | 0x20); h.finish_one(0); finished = 1
            if phase == 3:
                h.fifo_in.extend([0] * 16); h.put(req, 3)
                assert h.issue() == sd.PENDING
            results = [h.bus(2, kind) for kind in (2, 3)]
            assert results == [0 if reset_ok else sd.TIMEOUT] * 2, results
            h.put(req, 3)
            if phase == 2: assert h.issue() == sd.BUSY      # the data phase comes too late; the port still finishes the request
            h.dpc(0xffff, 1)
            assert len(h.completed) == finished, (name, h.completed)
            h.self_clear_reset = True
            h.request(52, response=7)                       # and the slot is free again
            assert h.issue() == sd.PENDING
            h.reg(0x10, 4, 0); h.dpc(1); h.finish_one(0)
        recovered.append(name)
    h.request(52, response=7)                               # a full reset is no such recovery: there the driver answers
    assert h.issue() == sd.PENDING and h.bus(2, 1) == 0
    h.finish_one(0xc0000120)
    out['left_to_the_port_after_its_timeout'] = recovered

    replay = load('replay', HERE / 'replay.py')
    (tmp / 'pair').mkdir()
    (tmp / 'pair/mochasd3.sys').write_bytes(sys_file.read_bytes())
    (tmp / 'pair/build.json').write_text(json.dumps(manifest))
    out['sdport_starts_function_2'] = []
    for speed, high in ((0x32, 0), (0x32, 1), (0x5a, 1), (0, 1)):
        p = replay.Pair(tmp / 'pair', speed, high)
        found, _ = p.run(replay.IDENTIFY, replay.SLOT)
        started, steps = p.run(replay.START, replay.PDO)
        clocks = [s for s in steps if s.startswith('SetClock')]
        assert (found, started) == (0, 0) and clocks[-1] == 'SetClock(50000) -> 00000000', (hex(found), hex(started), steps[-5:])
        out['sdport_starts_function_2'].append(dict(tran_speed=f'{speed:#04x}', high_speed=high, status='00000000', clocks=clocks))
    return out


def run_all(work):
    build = load('start_fix_build', HERE / 'build.py')
    tree, files = build.link(work / 'new', True)
    names = [n for n in files if (build.OUT / n).exists()]
    build.need(len(names) == 7 and all(files[n].read_bytes() == (build.OUT / n).read_bytes() for n in names), 'the stored files are not this build')
    env = dict(os.environ, MOCHA_WIFI_BUILD_ROOT=str(work / 'new/out/net'), PYTHONDONTWRITEBYTECODE='1')

    def test(name):
        start = time.monotonic()
        done = subprocess.run([sys.executable, '-B', *TESTS[name]], cwd=tree, env=env, capture_output=True, text=True)
        build.need(done.returncode == 0, f'{name}: {(done.stderr or done.stdout)[-2500:]}')
        print(f'{name}: pass ({time.monotonic() - start:.0f} s)', flush=True)
        return name, 'pass'

    def host_test():
        tmp = work / 'host'
        tmp.mkdir()
        done = subprocess.run([sys.executable, '-B', str(HERE / 'check.py'), '--host', tree, files['mochawifi.sys'], tmp], capture_output=True, text=True)
        build.need(done.returncode == 0, f'host: {done.stderr[-2500:]}')
        print('host: pass', flush=True)
        return 'host', json.loads(done.stdout.splitlines()[-1])
    with ThreadPoolExecutor(7) as pool:
        jobs = [pool.submit(host_test)] + [pool.submit(test, name) for name in TESTS]
        results = dict(j.result() for j in jobs)
    return dict(label='离线', files_sha256={n: build.sha(files[n].read_bytes()) for n in sorted(names)},
                patch_sha256=build.sha(build.PATCH.read_bytes()), check_py_sha256=build.sha(Path(__file__).read_bytes()),
                replay_py_sha256=build.sha((HERE / 'replay.py').read_bytes()), results={k: results[k] for k in sorted(results)})


def main():
    if sys.argv[1:2] == ['--host']:
        print(json.dumps(host(*map(Path, sys.argv[2:5]))))
        return
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-start-check-') as tmp:
        result = run_all(Path(tmp))
    text = json.dumps(result, indent=1, ensure_ascii=False) + '\n'
    if args.write: RESULT.write_text(text)
    if args.verify and RESULT.read_text() != text: raise SystemExit('FAIL: checks.json differs')
    print('OK')


if __name__ == '__main__':
    main()

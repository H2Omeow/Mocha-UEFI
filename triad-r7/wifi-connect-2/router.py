#!/usr/bin/python3 -B
"""The driver's portable code (wifi/wire.c, chip.c, fullmac.c) joins made-up networks, again and again without a new start of the firmware.
Host only; no guest, no tablet, no card.

The chip (chip_model.c) has learned from the tablet: function 1, taken back without a clock request, does not get ready again. The rest is
../wifi-connect/router.py with its router and its other half of the handshake. What this cannot show: the driver's NDIS side
(wifi-ndis/tests runs that), Windows, and everything a real chip and a real router do differently.

router.py TREE MochaWlan.sys MochaWlan.map      tell every story with the sources of TREE; check.py does the same for a fresh build
"""
import ctypes as C
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('wifi_connect_router', HERE.parent / 'wifi-connect/router.py')
before = importlib.util.module_from_spec(_spec)
sys.modules['wifi_connect_router'] = before
_spec.loader.exec_module(before)
before.HERE = HERE                      # its World compiles the chip_model.c of this folder
before.chip.COUNT += 'aborts ups downs wakes taken_back'.split()

SECURED, OPEN, PASSWORD, ADDRESS, ASKED, TKIP, NO_JOIN = (getattr(before, n) for n in 'SECURED OPEN PASSWORD ADDRESS ASKED TKIP NO_JOIN'.split())
STORIES = dict(before.STORIES, **{
    'the end of a connection told 300 ms late': dict(options=['-DMODEL_LATE_END=300']),
    'the end of a connection never told': dict(options=['-DMODEL_LATE_END=0xffffffffu']),
    'mixed mode, the end told 300 ms late': dict(options=[TKIP, '-DMODEL_LATE_END=300'])})
del STORIES['clock 50 ms late'], STORIES['clock 3 s late']        # they need a clock that was switched off, and the driver does not do that any more


class World(before.World):
    """Functions are switched on and off by the driver's own mw_cccr_enable()."""
    def __init__(self, *a):
        super().__init__(*a)
        (io, bus, calls), model = self.keep, self.model
        own = model.Io(None, *io[:2])
        switch = model.Enable(lambda _, fn, on: self.driver.mw_cccr_enable(C.byref(own), fn, on, io[4], io[3]))
        bus.enable, self.keep = switch, (io, bus, calls, own, switch)


def search(w):
    w.found.clear(); w.ended.clear()
    assert w.driver.mw_scan_mode(w.context, None, 3, 0) == 0
    while not w.ended: w.run(50)
    assert w.ended == [0] and w.found == {SECURED: (ADDRESS[SECURED], 6), OPEN: (ADDRESS[OPEN], 36)}, (w.ended, w.found)


def story(tree, blobs, driver, work, options=(), name=SECURED, password=PASSWORD, element=True, channel=True):
    """Search, connect, use; then Windows' reset, twice the switch off and on, a reset in a search, each time followed by the same again, and at
    last a real stop and start of the chip."""
    w = World(tree, blobs, driver, work, options)
    d = w.driver
    try:
        told = dict(start=w.start())
        assert told['start'] == [0, 16], told
        search(w)
        router, at = w.found.get(name, (bytes.fromhex('024d4f4348ff'), 6))
        unknown, wrong = name not in w.found, password != PASSWORD
        why, ends, took = (3, 0) if unknown else (0, 15) if wrong else (0, 3), [], []
        for again, then in (('first', 'reset'), ('after a reset', 'switch'), ('after the switch', 'switch'), ('after the switch again', 'reset in a search'), ('after a reset in a search', 'reset')):
            w.links.clear(); w.frames.clear()
            assert w.join(name, router, at if channel else 0, ASKED[w.group] if element and name != OPEN else b'') == 0, again
            w.run(300)
            if unknown:
                assert [(up, *rest) for up, _, *rest in w.links] == [(0, *why)], (again, w.links)
            else:
                assert w.links == [(1, router, 0, 0)], (again, w.links)
                missing = 0 if name == OPEN else before.handshake(w, router, password)
                if wrong:
                    w.run(16000)
                    assert missing == 3 and w.links[1:] == [(0, router, *why)], (again, missing, w.links)
                else:
                    assert not missing, f'{again}: message {missing} did not come'
                    told['network'] = before.network(w, router)
            if then == 'switch':
                assert d.mw_radio(w.context, 0) == 0 and d.mw_phase(w.context) == 1
                assert d.mw_scan_mode(w.context, None, 3, 0) == -10 and d.mw_idle(w.context) == 0
                w.run(2000)
                assert d.mw_radio(w.context, 1) == 0
                search(w)
            else:
                if then == 'reset in a search':     # it ends with the reset, and none of it reaches the next one
                    assert d.mw_scan_mode(w.context, None, 3, 0) == 0
                    w.run(350)
                began = w.chip.ms
                assert d.mw_idle(w.context) == 0 and d.mw_phase(w.context) == 1
                took.append(w.chip.ms - began)
                if then == 'reset in a search': search(w)
            if not unknown and not wrong: assert w.links[1:] == [(0, router, *why)], (again, w.links)
        assert d.mw_disconnect(w.context) == 0
        d.mw_stop(w.context, 0)
        told['again'] = w.start()
        count, joins = w.chip.counters()[0], 5
        fine = 0 if unknown or wrong else joins
        want = dict(boots=2, broken=0, short_values=0, early=0, blank=0, joins=joins, handshakes=0 if name == OPEN else fine, wrong_code=joins * wrong, keys=0 if name == OPEN else 2 * fine,
                    leases=fine, pings=fine, aborts=1, downs=2, ups=4, taken_back=0, wakes=0)
        assert told['again'] == [0, 16] and not w.mic and {k: count[k] for k in want} == want, (told, {k: (count[k], v) for k, v in want.items() if count[k] != v})
        refused = [(command, struct.pack('>I', letters).decode(), error - (error >> 31 << 32)) for what, command, letters, error in w.notes if what == 15]
        assert sorted(set(refused)) == sorted([(263, 'esca', -4)] + [(263, 'join', -23)] * (NO_JOIN in options)), refused
        limit = 500 if 'MODEL_LATE_END=0x' in ''.join(options) else 300 if 'MODEL_LATE_END=300' in ''.join(options) else 20
        assert max(took) < limit + 60 and (unknown or wrong or min(took) >= limit), took
        told.update(connections=joins, firmware_starts=count['boots'], ended='refused: status 3, no such network' if unknown else 'no message 3; ended by the router, reason 15' if wrong else
                    'by a reset or by the switch', reset_ms=[min(took), max(took)])
        return told
    except AssertionError as wrong:
        raise AssertionError(f'{wrong}\nlast lines of the chip:\n' + '\n'.join(f'{ms:8} {text}' for ms, text in w.chip.counters()[1][-25:])) from None


def stories(tree, sys_file, map_file, work, jobs=6):
    """Each story in a process of its own: the chip keeps its state in its library, and a fork beside other threads can hang."""
    driver = Path(work) / 'driver.so'
    before.compile_driver(tree, driver)

    def tell(name):
        done = subprocess.run([sys.executable, '-B', __file__, tree, sys_file, map_file, driver, name], capture_output=True, text=True, timeout=300)
        if done.returncode: raise SystemExit(f'FAIL: {name}: {(done.stderr or done.stdout)[-2500:]}')
        return name, json.loads(done.stdout)
    with ThreadPoolExecutor(jobs) as pool:
        return dict(pool.map(tell, STORIES))


def as_on_the_board(tree, sys_file, map_file, patches, work):
    """The two drivers that were on the card, switched off and on again, must fail here as the tablet's registry says: that of 2026-12-25 with
    step 2, result -5 (the card information is empty), that of 2026-12-26 with step 3, result -8 (function 1 does not get ready).
    patches: those of this folder and of ../wifi-connect."""
    told = {}
    for day, undone, want in (('2026-12-26', [('wifi/*', patches[0])], [-8, 3]), ('2026-12-25', [('wifi/*', patches[0]), ('wifi/chip.c', patches[1])], [-5, 2])):
        old = Path(work) / f'driver of {day}'
        shutil.copytree(tree / 'wifi', old / 'wifi', ignore=shutil.ignore_patterns('__pycache__'))
        for names, patch in undone:
            subprocess.run(['git', 'apply', '-R', f'--include={names}', patch], cwd=old, check=True)
        before.compile_driver(old, old / 'driver.so')
        w = World(old, before.chip.firmware(sys_file, map_file), old / 'driver.so', old)
        told[day] = dict(start=w.start())
        w.driver.mw_stop(w.context, 0)
        told[day].update(again=w.start(), function_1_taken_back=w.chip.counters()[0]['taken_back'])
        assert told[day]['start'] == [0, 16] and told[day]['again'] == want and told[day]['function_1_taken_back'], (day, told[day])
    return told


def awake_again(tree, sys_file, map_file, work):
    """A chip that sleeps for whatever reason: the new driver wakes it if it can be woken, and else says what it read."""
    told = {}
    for wakes in (1, 3, None):
        place = Path(work) / f'sleeps {wakes}'
        place.mkdir(parents=True)
        before.compile_driver(tree, place / 'driver.so')
        w = World(tree, before.chip.firmware(sys_file, map_file), place / 'driver.so', place, [f'-DMODEL_WAKES={wakes}'] * bool(wakes))
        for fn, register, value in ((0, 2, 2), (1, 0x1000e, 0), (0, 2, 0)):         # as the driver before this one left it
            w.chip.direct(fn, 1, register, value)
        result = w.start()
        notes = [n for n in w.notes if n[0] == 21]
        assert result == ([0, 16] if wakes else [-8, 3]) and notes == ([] if wakes else [(21, 3, 2, 0)]), (wakes, result, notes)
        told[f'wakes after {wakes}' if wakes else 'never wakes'] = result
    return told


if __name__ == '__main__':
    if len(sys.argv) not in (4, 6):
        raise SystemExit(__doc__)
    tree, sys_file, map_file = map(Path, sys.argv[1:4])
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-router-') as tmp:
        if sys.argv[4:]:                # one story, with a driver that is compiled already
            print(json.dumps(story(tree, before.chip.firmware(sys_file, map_file), Path(sys.argv[4]), Path(tmp), **STORIES[sys.argv[5]])))
        else:
            for title, facts in stories(tree, sys_file, map_file, Path(tmp)).items():
                print(title + ':', json.dumps(facts))
            print('a sleeping chip:', json.dumps(awake_again(tree, sys_file, map_file, Path(tmp) / 'awake')))

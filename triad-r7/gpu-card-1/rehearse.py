#!/usr/bin/python3 -B
"""Rehearse card.py on a made-up card in a temporary folder: no card, nothing written in the project. The registry in it is a private
copy of the card's own (HIVE; normally the one that card.py kept), the files are the real ones. Half a minute.

  rehearse.py [HIVE]
"""
from concurrent.futures import ProcessPoolExecutor
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('mocha_gpu_card_1', HERE / 'card.py')
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
sha = lambda b: c.base.sha256(b).hexdigest()
CS = 'ControlSet001'
NEW_KEYS = {f'\\{CS}\\Services\\mochagpu', f'\\{CS}\\Control\\Class\\{c.CLASS}\\0000'}
CHANGED_KEYS = {f'\\{CS}\\Enum\\ACPI\\MOCH0016\\0', f'\\{CS}\\Control\\GraphicsDrivers'}
HIVE = Path(sys.argv[1]) if len(sys.argv) > 1 else c.WORK / 'SYSTEM.old'


class Break(BaseException):
    """Somebody pulls the card out."""


class Card:
    def __init__(self, folder, hive):
        self.top, self.root, self.old = folder, folder / 'card', hive
        c.TRIAD, c.WORK, c.Mounted = folder, folder / 'work', self.mounted
        c.desk.card = lambda device: (dict(tran='made up', size=1), None, dict(path='FAKE'))
        c.desk.now = lambda: f'T{len(list(folder.glob("T*.json"))):02}'
        self.said = []
        for f in ('System32/drivers', 'System32/config', 'INF', 'System32/DriverStore/FileRepository/mochaaud.inf_arm_1',
                  'System32/CatRoot/{F750E6C3-38EE-11D1-85E5-00C04FC295EE}'):
            (self.root / 'Windows' / f).mkdir(parents=True)
        (self.root / 'Users/Public/Desktop').mkdir(parents=True)
        for f in ('Windows/System32/drivers/MochaAud.sys', 'Windows/System32/config/SOFTWARE', 'Windows/INF/oem5.inf', 'song.mp3',
                  'Windows/System32/DriverStore/FileRepository/mochaaud.inf_arm_1/MochaAud.sys', 'Users/Public/Desktop/x.lnk'):
            (self.root / f).write_bytes(f.encode())
        (self.root / 'Users/Public/Desktop').chmod(0o555)          # as on the card; the first write stopped there
        self.hive.write_bytes(hive)

    @contextlib.contextmanager
    def mounted(self, path, readonly):
        assert path == 'FAKE'
        yield self.root

    @property
    def hive(self):
        return self.root / 'Windows/System32/config/SYSTEM'

    def path(self, name):
        folder = next(f for f, n in c.PLACES if n == name)
        return self.root.joinpath(*folder, name)

    def ours(self):
        return {n for _, n in c.PLACES if self.path(n).exists()}

    def others(self):
        mine = {self.path(n) for _, n in c.PLACES} | {self.hive}
        return {str(p.relative_to(self.root)): sha(p.read_bytes()) for p in self.root.rglob('*') if p.is_file() and p not in mine}

    def map(self, data=None):
        p = self.top / 'map'
        p.write_bytes(self.hive.read_bytes() if data is None else data)
        return c.desk.hive_map(p)

    def edit(self, change):
        hive = c.open_hive(self.hive, write=True)
        change(hive)
        hive.commit(str(self.hive))

    def unclean(self):
        b = bytearray(self.hive.read_bytes())
        struct.pack_into('<I', b, 4, struct.unpack_from('<I', b, 4)[0] + 1)
        self.hive.write_bytes(b)

    def go(self, want, **how):
        """Runs card.py; want: what it says if it refuses, or OK. A refusal must not have written anything."""
        others, before = self.others(), (self.hive.read_bytes(), {n: self.path(n).read_bytes() for n in self.ours()})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                c.change('FAKE', **how)
                said = 'OK'
            except SystemExit as e:
                said = str(e)
            except Break:
                said = 'BREAK'
        assert want in said, f'{want!r} was expected, it said {said!r}'
        assert self.others() == others, 'another file changed'
        if said not in ('OK', 'BREAK'):
            assert before == (self.hive.read_bytes(), {n: self.path(n).read_bytes() for n in self.ours()}), 'something was written'
        self.said.append(said.removeprefix('FAIL: ')[:90])
        return out.getvalue()

    def installed(self):
        wanted = {n: d for (_, n), d in c.files().items()}
        assert self.ours() == set(wanted) and all(self.path(n).read_bytes() == d for n, d in wanted.items()), 'files'
        a, b = self.map(self.old), self.map()
        assert set(b) - set(a) == NEW_KEYS and not set(a) - set(b), 'keys'
        assert {k for k in a if a[k] != b[k]} == CHANGED_KEYS, 'values'
        assert b[f'\\{CS}\\Enum\\ACPI\\MOCH0016\\0']['ConfigFlags'] == (4, sha(b'\1\0\0\0')), 'the device is not switched off'

    def gone(self):
        assert not self.ours() and not (self.root / 'MochaGpu').exists() and self.map() == self.map(self.old), 'something is left'


def normal(k):
    k.go('OK')
    k.installed()
    d = json.loads((k.top / 'T00-card-gpu-1.json').read_text())
    assert d['system_hive']['blocks_of_4096_written'] < 40 and not d['went_on_after_a_break'] and len(d['registry_plan']) == 4
    k.go('already')
    k.go('OK', remove=True)
    k.gone()
    k.go('not on the card', remove=True)
    assert k.hive.stat().st_size == len(k.old)


def not_shut_down(k):
    k.unclean()
    k.go('not shut down completely')


def hibernated(k):
    (k.root / 'hiberfil.sys').write_bytes(b'hibr' + bytes(100))
    k.go('hibernated')
    k.go('hibernated', remove=True, forced_off=True)


def strange_file(k):
    k.path('mochagpu.sys').write_bytes(b'somebody else')
    k.go('another content')


def strange_folder(k):
    (k.root / 'MochaGpu').mkdir()
    (k.root / 'MochaGpu/holiday.jpg').write_bytes(b'x')
    k.go('strange files')


def has_a_driver(k):
    k.edit(lambda h: h.node_set_value(c.walk(h, CS, 'Enum', 'ACPI', 'MOCH0016', '0'), dict(key='Service', t=1, value=b'x\0\0\0')))
    k.go('has a driver already')


def never_seen(k):
    k.edit(lambda h: h.node_delete_child(c.walk(h, CS, 'Enum', 'ACPI', 'MOCH0016')))
    k.go('never seen')


def two_control_sets(k):
    k.edit(lambda h: h.node_set_value(c.walk(h, 'Select'), dict(key='LastKnownGood', t=4, value=b'\2\0\0\0')))
    k.go('')                                                # whatever it says, it refuses and writes nothing
    assert k.said[-1] != 'OK' and k.said[-1] != 'BREAK'


def breaks(k, again):
    """The card is pulled out in the middle of a file, before the registry, and in the middle of the registry."""
    put, write = c.put, c.write_blocks

    def half(path, data):
        if path.name == 'NETB_img.bin':
            path.write_bytes(data[:9000])
            raise Break
        put(path, data)

    def never(path, now, new):
        raise Break

    def some(path, now, new):
        size = max(len(now), len(new))
        todo = [i for i, (a, b) in enumerate(zip(c.blocks(now, size), c.blocks(new, size))) if a != b]
        with open(path, 'r+b') as f:
            for i in todo[2:7]:
                f.seek(i * c.BLOCK)
                f.write(new[i * c.BLOCK:(i + 1) * c.BLOCK])
        raise Break
    for name, broken in (('put', half), ('write_blocks', never), ('write_blocks', some)):
        setattr(c, name, broken)
        k.go('BREAK')
        c.put, c.write_blocks = put, write
        said = k.go('OK', remove=not again)
        assert ('goes on' if again else 'taken back') in said
        if again:
            k.installed()
            last = max(p for p in k.top.glob('T*.json'))
            assert len(json.loads(last.read_text())['registry_plan']) == 4, 'the receipt does not name the plan'
            k.go('OK', remove=True)
        k.gone()
    k.go('OK')                                              # and the same on the way back
    c.write_blocks = some
    k.go('BREAK', remove=True)
    c.write_blocks = write
    said = k.go('OK', remove=again)
    if again:
        k.gone()
    else:
        k.installed()


def break_and_go_on(k):
    breaks(k, True)


def break_and_take_back(k):
    breaks(k, False)


def windows_ran(k):
    """Somebody has switched the device on, the driver has written its record, and Windows has changed something else."""
    k.go('OK')

    def run(h):
        h.node_set_value(c.walk(h, CS, 'Enum', 'ACPI', 'MOCH0016', '0'), dict(key='ConfigFlags', t=4, value=bytes(4)))
        r = h.node_add_child(c.walk(h, CS, 'Services', 'mochagpu'), 'Record')
        h.node_set_value(r, dict(key='Stage', t=1, value='started\0'.encode('utf-16le')))
        h.node_add_child(c.walk(h, CS, 'Control', 'Class', c.CLASS, '0000'), 'Properties')
        h.node_set_value(c.walk(h, CS, 'Services', 'Tcpip'), dict(key='Changed', t=4, value=b'\7\0\0\0'))
    k.edit(run)
    (k.root / 'MochaGpu/result.txt').write_text('GPUTEST\n')
    k.path('mochagpu.dat').write_bytes(b'MPGK' + bytes(4092))
    k.go('already')
    (k.root / 'MochaGpu/result.txt').unlink()               # "others" would miss it below
    k.go('OK', remove=True)
    a, b = k.map(k.old), k.map()
    assert set(a) == set(b) and {x for x in a if a[x] != b[x]} == {f'\\{CS}\\Services\\Tcpip'}, 'more or less than ours went'
    assert not k.ours()


def forced_off(k):
    k.go('OK')
    clean = k.hive.read_bytes()
    k.unclean()
    k.go('not shut down completely', remove=True)
    k.go('only for remove', forced_off=True)
    asked = []
    c.repair_file_system = asked.append
    k.go('only after a forced', remove=True, repair=True)
    k.go('OK', remove=True, forced_off=True, repair=True)
    assert asked == ['FAKE'] and k.ours() == {n for _, n in c.PLACES} - {'mochagpu.sys'}
    assert json.loads((k.top / 'T01-card-gpu-1-restore.json').read_text())['after_a_forced_power_off']
    k.go('not on the card', remove=True, forced_off=True)
    k.hive.write_bytes(clean)                               # Windows has started and was shut down
    k.go('OK')
    k.installed()


def not_signed(k):
    c.SIGN_RECEIPT = k.top / 'none.json'
    try:
        c.change('FAKE')
        raise AssertionError('it went on without a signature')
    except FileNotFoundError:
        k.said.append('no signature receipt')
    r = json.loads((HERE / 'sign-receipt.json').read_text())
    r['drivers']['mochagpu.sys']['unsigned_sha256'] = '0' * 64
    c.SIGN_RECEIPT.write_text(json.dumps(r))
    k.go('not the checked one')


CASES = [normal, not_shut_down, hibernated, strange_file, strange_folder, has_a_driver, never_seen, two_control_sets, break_and_go_on,
         break_and_take_back, windows_ran, forced_off, not_signed]


def one(name):
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-card-1-', dir='/var/tmp') as tmp:
        Path(tmp).chmod(0o700)
        k = Card(Path(tmp), HIVE.read_bytes())
        try:
            globals()[name](k)
            return name, True, k.said
        except (AssertionError, SystemExit, KeyError, OSError, RuntimeError) as e:
            return name, False, k.said + [f'{type(e).__name__}: {e}'[:300]]


if __name__ == '__main__':
    bad = 0
    with ProcessPoolExecutor(4, max_tasks_per_child=1) as pool:
        for name, good, said in pool.map(one, [f.__name__ for f in CASES]):
            bad += not good
            print('  ok  ' if good else ' WRONG', name, '->', ' | '.join(said))
    if bad:
        raise SystemExit(f'FAIL: {bad} not as expected')
    print('OK')

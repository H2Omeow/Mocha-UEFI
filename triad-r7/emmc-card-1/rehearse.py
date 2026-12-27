#!/usr/bin/python3 -B
"""Rehearse card.py on a made-up card in a temporary folder: no card, nothing written in the project. The registry in it is a private copy of
the card's own (HIVE; normally the newest one on this computer), the files are the real ones; before the driver is signed, a stand-in for it.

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
spec = importlib.util.spec_from_file_location('mocha_emmc_card_1', HERE / 'card.py')
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
g, sha = c.gpu, lambda b: c.base.sha256(b).hexdigest()
CS, NEWEST = 'ControlSet001', c.ROOT / 'build/windows-triad-r7/card-display-1/SYSTEM.new'
HIVE = Path(sys.argv[1]) if len(sys.argv) > 1 else g.WORK / 'SYSTEM.old' if (g.WORK / 'SYSTEM.old').exists() else NEWEST
SERVICE, DEVICE, DRIVER = f'\\{CS}\\Services\\SdhciEmmc', f'\\{CS}\\Enum\\ACPI\\MOCH0004', f'\\{CS}\\Control\\Class\\{c.CLASS}\\0002'
NEW_KEYS = {SERVICE, SERVICE + '\\Parameters', DEVICE, DEVICE + '\\4', DEVICE + '\\4\\Device Parameters', DRIVER}


class Break(BaseException):
    """Somebody pulls the card out."""


class Card:
    def __init__(self, folder, hive):
        self.top, self.root, self.old = folder, folder / 'card', hive
        c.TRIAD, g.WORK, c.Mounted = folder, folder / 'work', self.mounted
        c.desk.card = lambda device: (dict(tran='made up', size=1), None, dict(path='FAKE'))
        c.desk.now = lambda: f'T{len(list(folder.glob("T*.json"))):02}'
        self.said = []
        if not c.SIGN_RECEIPT.exists():
            unsigned = (c.BUILT / c.SYS).read_bytes()
            (folder / 'signed').mkdir()
            (folder / 'signed' / c.SYS).write_bytes(unsigned + b'stand-in for the signature')
            c.SIGN_RECEIPT = folder / 'sign-receipt.json'
            c.SIGN_RECEIPT.write_text(json.dumps(dict(directory=str(folder / 'signed'), drivers={c.SYS: dict(
                sha256=sha(unsigned + b'stand-in for the signature'), unsigned_sha256=sha(unsigned), everything_else_unchanged=True)})))
        for f in ('System32/drivers', 'System32/config', 'INF', 'System32/DriverStore/FileRepository/mochasd3.inf_arm_1',
                  'System32/CatRoot/{F750E6C3-38EE-11D1-85E5-00C04FC295EE}'):
            (self.root / 'Windows' / f).mkdir(parents=True)
        (self.root / 'MochaGpu').mkdir()
        for f in ('Windows/System32/drivers/mochasd3.sys', 'Windows/System32/config/SOFTWARE', 'Windows/INF/oem5.inf', 'song.mp3', 'MochaGpu/gputest.exe',
                  'Windows/System32/DriverStore/FileRepository/mochasd3.inf_arm_1/mochasd3.sys', 'Windows/System32/winload.efi'):
            (self.root / f).write_bytes(f.encode())
        self.hive.write_bytes(hive)

    @contextlib.contextmanager
    def mounted(self, path, readonly):
        assert path == 'FAKE'
        yield self.root

    @property
    def hive(self):
        return self.root / 'Windows/System32/config/SYSTEM'

    def path(self, name):
        return self.root.joinpath(*next(f for f, n in g.PLACES if n == name), name)

    def ours(self):
        """Our files that are there. A file with the table of another driver alone is none of them."""
        return {n for _, n in g.PLACES if self.path(n).exists() and not (n == c.TABLE and self.path(n).read_bytes() == self.other_table)}
    other_table = None

    def others(self):
        mine = {self.path(n) for _, n in g.PLACES} | {self.hive, self.root / 'MochaEmmc/result.txt'}
        return {str(p.relative_to(self.root)): sha(p.read_bytes()) for p in self.root.rglob('*') if p.is_file() and p not in mine}

    def map(self, data=None):
        p = self.top / 'map'
        p.write_bytes(self.hive.read_bytes() if data is None else data)
        return c.desk.hive_map(p)

    def edit(self, change):
        hive = g.open_hive(self.hive, write=True)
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
        if said not in ('OK', 'BREAK') or how.get('only_check'):
            assert before == (self.hive.read_bytes(), {n: self.path(n).read_bytes() for n in self.ours()}), 'something was written'
        self.said.append(said.removeprefix('FAIL: ')[:90])
        return out.getvalue()

    def installed(self):
        wanted = {n: d for (_, n), d in c.files().items()}
        wanted['acpitabl.dat'] = (self.other_table or b'') + wanted['acpitabl.dat']
        assert self.ours() == set(wanted) == {'SdhciEmmc.sys', 'acpitabl.dat', 'emmctest.exe', 'EMMC-TEST.cmd'} and all(self.path(n).read_bytes() == d for n, d in wanted.items()), 'files'
        a, b = self.map(self.old), self.map()
        assert set(b) - set(a) == NEW_KEYS and not set(a) - set(b), f'keys {sorted(set(b) ^ set(a))}'
        assert all(a[k] == b[k] for k in a), 'values of others'
        assert b[DEVICE + '\\4']['ConfigFlags'] == (4, sha(b'\1\0\0\0')), 'the device is not switched off'
        assert b[SERVICE + '\\Parameters'] == b[f'\\{CS}\\Services\\sdbus\\Parameters'] == b[f'\\{CS}\\Services\\mochasd3\\Parameters'], 'the lists of commands'
        assert self.path('acpitabl.dat').read_bytes()[:4] == b'SSDT'

    def gone(self):
        assert not self.ours() and not (self.root / 'MochaEmmc').exists() and self.map() == self.map(self.old), 'something is left'


def normal(k):
    assert 'blocks of the registry would change' in k.go('OK', only_check=True) and not k.ours() and not (k.root / 'MochaEmmc').exists()
    k.go('OK')
    k.installed()
    d = json.loads((k.top / 'T00-card-emmc-1.json').read_text())
    assert d['system_hive']['blocks_of_4096_written'] < 40 and not d['went_on_after_a_break'] and len(d['registry_plan']) == 6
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


def strange_files(k):
    """There may be such a table for another device one day."""
    k.path('acpitabl.dat').write_bytes(b'SSDT of somebody else')
    k.go('another content')
    k.path('acpitabl.dat').unlink()
    (k.root / 'MochaEmmc').mkdir()
    (k.root / 'MochaEmmc/holiday.jpg').write_bytes(b'x')
    k.go('strange files')


def table_of(name, size=300):
    t = bytearray(b'SSDT' + size.to_bytes(4, 'little') + b'\2\0XIAOMI' + name + bytes(size - 24)); t[9] = -sum(t) % 256
    return bytes(t)


def another_table(k):
    """The table of ../usb-otg-1 is in the file already. It stays, whatever happens, a break in the middle of the file included."""
    k.other_table = table_of(b'MOCHUSB1'); k.path('acpitabl.dat').write_bytes(k.other_table)
    k.go('OK')
    k.installed()
    k.go('already')
    k.go('OK', remove=True)
    k.gone()
    assert k.path('acpitabl.dat').read_bytes() == k.other_table
    put = g.put

    def half(path, data):
        if path.name == 'acpitabl.dat':
            path.write_bytes(data[:333])
            raise Break
        put(path, data)
    for again in (True, False):
        g.put = half
        k.go('BREAK')
        g.put = put
        k.go('OK', remove=not again)
        k.installed() if again else k.gone()
        if again: k.go('OK', remove=True)
        assert k.path('acpitabl.dat').read_bytes() == k.other_table
    k.go('OK')
    mine = c.files()[(g.DRIVERS[:-1], 'acpitabl.dat')]
    k.path('acpitabl.dat').write_bytes(mine + k.other_table)    # the other one came later
    k.go('OK', remove=True)
    assert k.path('acpitabl.dat').read_bytes() == k.other_table
    k.path('acpitabl.dat').write_bytes(k.other_table + table_of(b'MOCHEMMC'))
    k.go('older table')
    k.path('acpitabl.dat').write_bytes(k.other_table + table_of(b'SOMEBODY'))
    k.go('another content')
    k.path('acpitabl.dat').write_bytes(k.other_table[:-1])
    k.go('another content')


def known_device(k):
    k.edit(lambda h: h.node_add_child(g.walk(h, CS, 'Enum', 'ACPI'), 'MOCH0004'))
    k.go('remove first')
    k.go('OK', remove=True)
    k.gone()


def other_commands(k):
    k.edit(lambda h: h.node_set_value(g.walk(h, CS, 'Services', 'mochasd3', 'Parameters'), dict(key='SdCmdFlags', t=3, value=b'\5\1')))
    k.go('different lists')


def two_control_sets(k):
    k.edit(lambda h: h.node_set_value(g.walk(h, 'Select'), dict(key='LastKnownGood', t=4, value=b'\2\0\0\0')))
    k.go('')                                                # whatever it says, it refuses and writes nothing
    assert k.said[-1] != 'OK' and k.said[-1] != 'BREAK'


def breaks(k, again):
    """The card is pulled out in the middle of a file, before the registry, and in the middle of the registry."""
    put, write = g.put, g.write_blocks

    def half(path, data):
        if path.name == 'SdhciEmmc.sys':
            path.write_bytes(data[:9000])
            raise Break
        put(path, data)

    def never(path, now, new):
        raise Break

    def some(path, now, new):
        size = max(len(now), len(new))
        todo = [i for i, (a, b) in enumerate(zip(g.blocks(now, size), g.blocks(new, size))) if a != b]
        with open(path, 'r+b') as f:
            for i in todo[2:7]:
                f.seek(i * g.BLOCK)
                f.write(new[i * g.BLOCK:(i + 1) * g.BLOCK])
        raise Break
    for name, broken in (('put', half), ('write_blocks', never), ('write_blocks', some)):
        setattr(g, name, broken)
        k.go('BREAK')
        g.put, g.write_blocks = put, write
        said = k.go('OK', remove=not again)
        assert ('goes on' if again else 'taken back') in said
        if again:
            k.installed()
            k.go('OK', remove=True)
        k.gone()
    k.go('OK')                                              # and the same on the way back
    g.write_blocks = some
    k.go('BREAK', remove=True)
    g.write_blocks = write
    k.go('OK', remove=again)
    k.gone() if again else k.installed()


def break_and_go_on(k):
    breaks(k, True)


def break_and_take_back(k):
    breaks(k, False)


def windows_ran(k):
    """The test has switched the device on, driver and Windows have written, there is a disk behind it, and something else has changed too."""
    k.go('OK')

    def run(h):
        node = g.walk(h, CS, 'Enum', 'ACPI', 'MOCH0004', '4')
        h.node_set_value(node, dict(key='ConfigFlags', t=4, value=bytes(4)))
        h.node_add_child(node, 'LogConf')
        h.node_set_value(g.walk(h, CS, 'Enum', 'ACPI', 'MOCH0004', '4', 'Device Parameters'), dict(key='EmmcNotes', t=3, value=bytes(1488)))
        h.node_add_child(g.walk(h, CS, 'Control', 'Class', c.CLASS, '0002'), 'Properties')
        h.node_add_child(g.walk(h, CS, 'Enum', 'SD'), 'VID_01&OID_0045&PID_MMC01&REV_1.2')
        h.node_set_value(g.walk(h, CS, 'Services', 'Tcpip'), dict(key='Changed', t=4, value=b'\7\0\0\0'))
    k.edit(run)
    (k.root / 'MochaEmmc/result.txt').write_text('EMMCTEST 1\r\n')
    k.go('already')
    r = c.registry(k.hive)[CS]
    assert r['record_of_the_driver'] and r['device_switched_off'] is False
    k.go('OK', remove=True)
    a, b = k.map(k.old), k.map()
    assert set(b) - set(a) == {f'\\{CS}\\Enum\\SD\\VID_01&OID_0045&PID_MMC01&REV_1.2'} and not set(a) - set(b), 'keys'
    assert {x for x in a if a[x] != b[x]} == {f'\\{CS}\\Services\\Tcpip'} and not k.ours() and not (k.root / 'MochaEmmc').exists()


def uninstalled(k):
    """Somebody has removed the device in the device manager; the service stays then."""
    k.go('OK')

    def run(h):
        h.node_delete_child(g.walk(h, CS, 'Enum', 'ACPI', 'MOCH0004', '4'))
        h.node_delete_child(g.walk(h, CS, 'Control', 'Class', c.CLASS, '0002'))
    k.edit(run)
    k.go('OK', remove=True)
    k.gone()


def forced_off(k):
    k.go('OK')
    clean = k.hive.read_bytes()
    k.unclean()
    k.go('not shut down completely', remove=True)
    k.go('only for remove', forced_off=True)
    asked = []
    g.repair_file_system = asked.append
    k.go('only after a forced', remove=True, repair=True)
    k.go('OK', remove=True, forced_off=True, repair=True)
    assert asked == ['FAKE'] and k.ours() == {'emmctest.exe', 'EMMC-TEST.cmd'}
    assert json.loads((k.top / 'T01-card-emmc-1-restore.json').read_text())['after_a_forced_power_off']
    k.go('not on the card', remove=True, forced_off=True)
    k.hive.write_bytes(clean)                               # Windows has started and was shut down
    k.edit(lambda h: h.node_set_value(g.walk(h, CS, 'Enum', 'ACPI', 'MOCH0004', '4'), dict(key='ConfigFlags', t=4, value=bytes(4))))
    k.go('remove first')                                    # otherwise the driver would be back, and switched on
    k.go('OK', remove=True)
    k.gone()
    k.go('OK')
    k.installed()


def not_signed(k):
    r = json.loads(c.SIGN_RECEIPT.read_text())
    c.SIGN_RECEIPT = k.top / 'none.json'
    try:
        c.change('FAKE')
        raise AssertionError('it went on without a signature')
    except FileNotFoundError:
        k.said.append('no signature receipt')
    r['drivers'][c.SYS]['unsigned_sha256'] = '0' * 64
    c.SIGN_RECEIPT.write_text(json.dumps(r))
    k.go('not the checked one')


CASES = [normal, not_shut_down, hibernated, strange_files, another_table, known_device, other_commands, two_control_sets, break_and_go_on, break_and_take_back, windows_ran, uninstalled,
         forced_off, not_signed]


def one(name):
    with tempfile.TemporaryDirectory(prefix='mocha-emmc-card-1-', dir='/dev/shm') as tmp:
        Path(tmp).chmod(0o700)
        k = Card(Path(tmp), HIVE.read_bytes())
        try:
            globals()[name](k)
            return name, True, k.said
        except (AssertionError, SystemExit, KeyError, OSError, RuntimeError, StopIteration) as e:
            return name, False, k.said + [f'{type(e).__name__}: {e}'[:300]]


if __name__ == '__main__':
    bad = 0
    with ProcessPoolExecutor(6, max_tasks_per_child=1) as pool:
        for name, good, said in pool.map(one, [f.__name__ for f in CASES]):
            bad += not good
            print('  ok  ' if good else ' WRONG', name, '->', ' | '.join(said))
    if bad:
        raise SystemExit(f'FAIL: {bad} not as expected')
    print('OK')

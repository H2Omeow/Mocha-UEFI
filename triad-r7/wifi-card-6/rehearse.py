#!/usr/bin/python3 -B
"""card.py on a made-up card in a temporary folder: no card, nothing written in the project. Before the driver is signed, a stand-in for it."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from zipfile import ZipFile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('mocha_wifi_card_6', HERE / 'card.py')
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
RELEASE = c.ROOT / 'build/windows-triad-r7/wifi-card-4-release/wifi-connect-2/Mocha-AVWiFi-15035-ARM32.zip'
FIRST = c.ROOT / 'build/windows-triad-r7/wifi-card-2-release/wifi-start-fix-2/Mocha-AVWiFi-15035-ARM32.zip'
HOST = c.ROOT / 'build/windows-triad-r7/wifi-card-5-release/wifi-once-1/mochawifi.sys'
HIVE = c.ROOT / 'build/windows-triad-r7/card-display-1/SYSTEM.new'


class Break(BaseException):
    """Somebody pulls the card out."""


def main():
    with ZipFile(RELEASE) as z: old, partner = z.read('packages/02/MochaWlan.sys'), z.read('packages/01/MochaSdio.sys')
    assert c.sha(old) == c.OLD
    done = []
    with tempfile.TemporaryDirectory(dir=os.environ.get('MOCHA_TMP', '/var/tmp'), prefix='mocha-wifi-card-6-') as tmp:
        top = Path(tmp)
        root, count = top / 'card', [0]
        unsigned = (c.ROOT / 'build/windows-triad-r7/wifi-signal-1' / c.NAME).read_bytes()
        if not c.SIGN_RECEIPT.exists():
            (top / c.NAME).write_bytes(unsigned + b'stand-in' * 250)
            c.SIGN_RECEIPT = top / 'sign-receipt.json'
            c.SIGN_RECEIPT.write_text(json.dumps(dict(directory=str(top), drivers={c.NAME: dict(
                sha256=c.sha_file(top / c.NAME), unsigned_sha256=c.sha(unsigned), everything_else_unchanged=True)})))
        new = c.new_driver()
        c.TRIAD, c.WORK = top, top / 'work'
        c.desk.card = lambda device: (dict(tran='made up', size=1), None, dict(path='FAKE'))

        def now(): count[0] += 1; return f'T{count[0]:02}'
        c.desk.now = now

        @contextlib.contextmanager
        def mounted(path, readonly):
            state = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()} if readonly else None
            yield root
            assert not readonly or state == {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}, 'written on a read-only mount'
        c.Mounted = mounted
        s32 = root / 'Windows/System32'
        store = s32 / 'DriverStore/FileRepository/mochawlan.inf_arm_39855a0198d4d649'
        places = [s32 / 'drivers' / c.NAME, store / c.NAME]

        def fresh(work=True):
            shutil.rmtree(root, ignore_errors=True)
            if work: shutil.rmtree(c.WORK, ignore_errors=True)
            for d in (s32 / 'drivers', s32 / 'config', store, s32 / 'CatRoot/{F750E6C3-38EE-11D1-85E5-00C04FC295EE}', root / 'Windows/INF'): d.mkdir(parents=True)
            for p in places: p.write_bytes(old)
            (s32 / 'drivers/MochaSdio.sys').write_bytes(partner)
            (s32 / 'drivers/mochawifi.sys').write_bytes(HOST.read_bytes())
            (s32 / 'config/SYSTEM').write_bytes(HIVE.read_bytes())

        def run(*args, **kw):
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out): c.change('FAKE', *args, **kw)
            except SystemExit as e: return str(e)
            return out.getvalue()
        has = lambda want: all(p.read_bytes() == want for p in places)

        def ok(name, good):
            assert good, name
            done.append(name)

        fresh(); ok('check reads only', run(only_check=True).startswith('ready') and has(old))
        ok('write', 'OK' in run() and has(new))
        ok('a second write refuses', 'already' in run() and has(new))
        ok('restore', 'OK' in run(back=True) and has(old))
        fresh(); hive = bytearray(HIVE.read_bytes()); hive[4] ^= 1; (s32 / 'config/SYSTEM').write_bytes(hive)
        ok('refuses after a forced power-off', 'not shut down' in run() and has(old))
        fresh(); (root / 'hiberfil.sys').write_bytes(b'hibr' + bytes(100)); ok('refuses a hibernated Windows', 'hibernated' in run() and has(old))
        fresh(); places[0].write_bytes(old[:-1] + b'x'); ok('refuses a strange driver', 'neither' in run() and places[1].read_bytes() == old)
        fresh(); (s32 / 'drivers/mochawifi.sys').write_bytes(b'another'); ok('refuses beside another host driver', 'made for' in run() and has(old))
        with ZipFile(FIRST) as z: (s32 / 'drivers/mochawifi.sys').write_bytes(z.read('packages/01/mochawifi.sys'))
        ok('goes with the host driver before it as well', 'OK' in run() and has(new))
        fresh(); (s32 / 'drivers/MochaSdio.sys').write_bytes(partner[:-1] + b'x'); ok('refuses beside another MochaSdio.sys', 'made for' in run() and has(old))
        real = c.base.overwrite
        for at in (0, 1):
            for cut in (0, 4096, 300000, len(new) - 1):
                fresh(); n = [0]

                def broken(path, data):
                    if n[0] == at:
                        whole = path.read_bytes(); path.write_bytes(data[:cut // 4096 * 4096] + whole[cut // 4096 * 4096:])
                        raise Break
                    n[0] += 1
                    real(path, data)
                c.base.overwrite = broken
                try: run()
                except Break: pass
                c.base.overwrite = real
                back = at == 1
                assert 'OK' in run(back=back) and has(old if back else new), (at, cut)
        ok('8 writes that broke off, 4 finished and 4 taken back', True)
        fresh()

        def spoils(path, data): real(path, data); (s32 / 'drivers/MochaSdio.sys').write_bytes(b'other')
        c.base.overwrite = spoils
        ok('notices a changed neighbour', 'neighbouring files changed' in run())
        c.base.overwrite = lambda path, data: real(path, data[:-1] + b'x')
        fresh(); ok('notices a wrong read-back', 'READ BACK DIFFERS' in run())
    print(len(done), 'cases:', '; '.join(done))
    print('OK')


if __name__ == '__main__':
    main()

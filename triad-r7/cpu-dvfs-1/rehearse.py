#!/usr/bin/python3 -B
"""Rehearse card.py on a made-up card in a temporary folder: no card, nothing written in the project. The registry in it is a private copy of
the card's own (HIVE), the files are the real ones; before the driver is signed, a stand-in for it.

  rehearse.py [HIVE]"""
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
spec = importlib.util.spec_from_file_location('mocha_cpu_card_1', HERE / 'card.py')
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
g, sha = c.gpu, lambda b: c.base.sha256(b).hexdigest()
HIVE = Path(sys.argv[1]) if len(sys.argv) > 1 else c.ROOT / 'build/windows-triad-r7/card-display-1/SYSTEM.new'
ALL = {c.SYS, c.PROGRAM, c.SCRIPT}


class Break(BaseException):
    """Somebody pulls the card out."""


class Card:
    def __init__(self, top):
        self.top, self.root, self.old, self.bad, self.n = top, top / 'card', HIVE.read_bytes(), 0, 0
        c.TRIAD, g.WORK, c.Mounted = top, top / 'work', self.mounted
        c.desk.card = lambda device: (dict(tran='made up', size=1), None, dict(path='FAKE'))
        c.desk.now = lambda: f'T{self.n:02}'
        if not c.SIGN_RECEIPT.exists():
            unsigned = (c.BUILT / c.SYS).read_bytes()
            (top / c.SYS).write_bytes(unsigned + b'stand-in for the signature')
            c.SIGN_RECEIPT = top / 'sign-receipt.json'
            c.SIGN_RECEIPT.write_text(json.dumps(dict(directory=str(top), drivers={c.SYS: dict(
                sha256=sha(unsigned + b'stand-in for the signature'), unsigned_sha256=sha(unsigned), everything_else_unchanged=True)})))

    @contextlib.contextmanager
    def mounted(self, path, readonly):
        assert path == 'FAKE'
        yield self.root

    def fresh(self):
        for p in (self.root, g.WORK):
            shutil.rmtree(p, ignore_errors=True)
        for f in ('drivers', 'config', 'DriverStore/FileRepository/mochasd3.inf_arm_1', 'CatRoot/{F750E6C3-38EE-11D1-85E5-00C04FC295EE}'):
            (self.root / 'Windows/System32' / f).mkdir(parents=True)
        (self.root / 'Windows/INF').mkdir()
        for f in ('drivers/mochasd3.sys', 'config/SOFTWARE', 'winload.efi', 'DriverStore/FileRepository/mochasd3.inf_arm_1/mochasd3.sys'):
            (self.root / 'Windows/System32' / f).write_bytes(f.encode())
        self.hive.write_bytes(self.old)
        return self

    @property
    def hive(self):
        return self.root / 'Windows/System32/config/SYSTEM'

    def path(self, name):
        return self.root / ('Windows/System32/drivers' if name == c.SYS else 'MochaCpu') / name

    def tree(self, mine=False):
        ours = {self.path(n) for n in (*ALL, c.SAID)} | {self.hive}
        return {str(p.relative_to(self.root)): sha(p.read_bytes()) for p in self.root.rglob('*') if p.is_file() and (p in ours) <= mine}

    def service(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / 'SYSTEM'
            p.write_bytes(self.hive.read_bytes())
            return c.desk.hive_map(p)

    def go(self, what, want, *how, changes=True):
        others, before, self.n = self.tree(), self.tree(True), self.n + 1
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                c.change('FAKE', *how)
                said = 'OK'
            except SystemExit as e:
                said = str(e)
            except Break:
                said = 'BREAK'
        good = want in said and self.tree() == others and (said in ('OK', 'BREAK') or self.tree(True) == before)
        if said == 'OK' and changes:
            keys, old = self.service(), self.first
            new = {k: v for k, v in keys.items() if old.get(k) != v}
            there = {n for n in ALL if self.path(n).exists()}
            if how[:1] == (True,):
                good &= keys == old and not there and not (self.root / 'MochaCpu').exists()
            else:
                good &= set(new) == {'\\ControlSet001\\Services\\mochacpu'} and len(new.popitem()[1]) == 5 and set(old) < set(keys) and there == ALL
            good &= not (g.WORK / 'writing.json').exists()
        self.bad += not good
        print('  ok   ' if good else ' WRONG ', what, '->', said[:110])


def main():
    with tempfile.TemporaryDirectory(prefix='mocha-cpu-card-', dir='/var/tmp') as tmp:
        k = Card(Path(tmp))
        k.fresh()
        k.first = k.service()
        k.go('check only', 'OK', False, True, changes=False)
        if k.tree(True)['Windows/System32/config/SYSTEM'] != sha(k.old):
            k.bad += 1
        k.go('install', 'OK')
        k.go('install again', 'already')
        (k.root / 'MochaCpu' / c.SAID).write_bytes(b'OK   something\r\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            c.results('FAKE')
        k.bad += 'OK   something' not in out.getvalue()
        k.go('remove, after a test', 'OK', True)
        k.go('remove again', 'not on the card', True)
        shared_put, shared_blocks = g.put, g.write_blocks

        def half_file(path, data):
            if path.name == c.PROGRAM:
                path.write_bytes(data[:1000])
                raise Break
            shared_put(path, data)

        def half_hive(path, now, new):
            shared_blocks(path, now, b''.join(b if i % 2 else a for i, (a, b) in enumerate(zip(g.blocks(now, len(new)), g.blocks(new, len(new))))))
            raise Break
        for later in ((), (True,)):
            word = 'and taken back' if later else 'and goes on'
            k.fresh()
            g.put = half_file
            k.go('a break in the test program', 'BREAK')
            g.put = shared_put
            k.go(word, 'OK', *later)
            k.fresh()
            g.write_blocks = half_hive
            k.go('a break in the registry', 'BREAK')
            g.write_blocks = shared_blocks
            k.go(word, 'OK', *later)
            k.fresh()
            k.go('install', 'OK')
            g.write_blocks = half_hive
            k.go('a break while it is removed', 'BREAK', True)
            g.write_blocks = shared_blocks
            k.go('removed after all' if later else 'and installed again', 'OK', *later)
        k.fresh()
        k.path(c.SYS).write_bytes(b'something else')
        k.go('another file of this name', 'another content')
        k.fresh()
        (k.root / 'MochaCpu').mkdir()
        (k.root / 'MochaCpu/diary.txt').write_bytes(b'x')
        k.go('somebody else has a folder of this name', 'strange files')
        k.fresh()
        k.go('install', 'OK')
        k.path(c.PROGRAM).unlink()
        k.go('a file was deleted: install', 'remove first')
        k.go('a file was deleted: remove', 'OK', True)
        k.fresh()
        b = bytearray(k.old)
        struct.pack_into('<I', b, 4, struct.unpack_from('<I', b, 4)[0] + 1)
        k.hive.write_bytes(b)
        k.go('Windows was switched off by force', 'not shut down completely')
        k.go('the same, remove', 'not shut down completely', True)
        k.fresh()
        (k.root / 'hiberfil.sys').write_bytes(b'hibr' + bytes(100))
        k.go('hibernated', 'hibernated')
        good, c.HERE = c.HERE, Path(tmp)                         # a program that is not the checked one
        for n in ('receipt.json', 'checks.json', c.SCRIPT):
            shutil.copy(good / n, tmp)
        d = json.loads((good / 'checks.json').read_text())
        d['files_sha256'][c.PROGRAM] = '0' * 64
        (Path(tmp) / 'checks.json').write_text(json.dumps(d))
        k.fresh()
        k.go('a test program that was not checked', 'not the checked one')
        c.HERE = good
    if k.bad:
        raise SystemExit(f'FAIL: {k.bad} not as expected')
    print('OK')


if __name__ == '__main__':
    main()

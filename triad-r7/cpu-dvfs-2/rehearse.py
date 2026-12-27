#!/usr/bin/python3 -B
"""Rehearse card.py on a made-up card in a temporary folder: no card, nothing written in the project. The first step is put on it by its own
card.py, with the signed files that are on the real card; the registry is a private copy of the card's own. Before the second driver is
signed, a stand-in for it.

  rehearse.py [HIVE]"""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import struct
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


first = load('mocha_cpu_rehearse_1', HERE.parent / 'cpu-dvfs-1/rehearse.py')     # its made-up card
c = load('mocha_cpu_card_2', HERE / 'card.py')
Break = first.Break


class Card(first.Card):
    def __init__(self, top):
        first.c, first.g = c.one, c.gpu                         # the same modules that card.py works with
        super().__init__(top)
        c.TRIAD = top
        self.signed = HERE / 'sign-receipt.json'
        if not self.signed.exists():
            unsigned = (c.ROOT / 'build/windows-triad-r7/cpu-dvfs-2' / c.one.SYS).read_bytes()
            (top / c.one.SYS).write_bytes(unsigned + b'stand-in for the signature')
            self.signed = top / 'second.json'
            self.signed.write_text(json.dumps(dict(directory=str(top), drivers={c.one.SYS: dict(
                sha256=c.sha(unsigned + b'stand-in for the signature'), unsigned_sha256=c.sha(unsigned), everything_else_unchanged=True)})))
            shared = c.files

            def files(second):
                try:
                    return shared(second)
                except FileNotFoundError:
                    c.one.SIGN_RECEIPT = self.signed
                    return c.one.files()
            c.files = files

    def with_first(self):
        self.fresh()
        c.files(False)
        with contextlib.redirect_stdout(io.StringIO()):
            c.one.change('FAKE')
        (self.root / 'MochaCpu' / c.one.SAID).write_bytes(b'OK   the first step\r\n')
        return self

    def content(self):
        return {p.name: p.read_bytes() for p in (self.path(n) for n in first.ALL) if p.exists()}

    def go(self, what, want, *how, then=None):
        """then: which step's files have to be there afterwards. None: as before."""
        others, hive, before, self.n = self.tree(), self.hive.read_bytes(), self.content(), self.n + 1
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                c.change('FAKE', *how)
                said = 'OK'
            except SystemExit as e:
                said = str(e)
            except Break:
                said = 'BREAK'
        good = want in said and self.tree() == others and self.hive.read_bytes() == hive and (said == 'BREAK' or self.content() == (
            before if then is None else {n: d for (_, n), d in c.files(then == 2).items()}))
        good &= (self.root / 'MochaCpu' / c.one.SAID).exists() and (then is None or not (c.gpu.WORK / 'writing').exists())
        self.bad += not good
        print('  ok   ' if good else ' WRONG ', what, '->', said[:110])


def main():
    with tempfile.TemporaryDirectory(prefix='mocha-cpu-card-', dir='/var/tmp') as tmp:
        k = Card(Path(tmp))
        k.with_first()
        k.go('check only', 'OK', False, True)
        k.go('back, before anything', 'already', True)
        k.go('install', 'OK', then=2)
        k.go('install again', 'already')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            c.one.results('FAKE')
        k.bad += 'the first step' not in out.getvalue()
        k.go('back to the first step', 'OK', True, then=1)
        shared_put = c.gpu.put
        for name in sorted(first.ALL):
            for later, how in ((2, ()), (1, (True,))):
                def half(path, data):
                    if path.name == name:
                        with open(path, 'r+b') as f:
                            f.write(data[:900])
                        raise Break
                    shared_put(path, data)
                k.with_first()
                c.gpu.put = half
                k.go(f'a break in {name}', 'BREAK')
                c.gpu.put = shared_put
                k.go('and goes on' if later == 2 else 'and taken back', 'OK', *how, then=later)
        k.with_first()
        k.path(c.one.PROGRAM).write_bytes(b'something else')
        k.go('another file of this name', 'another content')
        k.with_first()
        k.path(c.one.SCRIPT).unlink()
        k.go('a file is missing', 'is not on the card')
        k.with_first()
        k.hive.write_bytes(k.old)
        k.go('the service is missing', 'service of the first step is not there')
        k.with_first()
        b = bytearray(k.hive.read_bytes())
        struct.pack_into('<I', b, 4, struct.unpack_from('<I', b, 4)[0] + 1)
        k.hive.write_bytes(b)
        k.go('Windows was switched off by force', 'not shut down completely')
        k.with_first()
        (k.root / 'hiberfil.sys').write_bytes(b'hibr' + bytes(100))
        k.go('hibernated', 'hibernated')
        k.with_first()
        k.go('install', 'OK', then=2)
        with contextlib.redirect_stdout(io.StringIO()):
            c.one.change('FAKE', True)                          # everything off the card, by the first step's script
        k.bad += bool(k.content()) or (k.root / 'MochaCpu').exists() or k.service() != first_keys(k)
        print('  taken off the card altogether')
    if k.bad:
        raise SystemExit(f'FAIL: {k.bad} not as expected')
    print('OK')


def first_keys(k):
    """What the registry held before the first step."""
    k.hive.write_bytes(k.old)
    return k.service()


if __name__ == '__main__':
    main()

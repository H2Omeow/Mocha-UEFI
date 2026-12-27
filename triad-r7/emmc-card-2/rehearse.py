#!/usr/bin/python3 -B
"""Rehearse card.py on a made-up tree in a temporary folder: no card, no signature, nothing written in the project. A second.
The second driver is a stand-in (the unsigned one of ../emmc-2 and some bytes), so this runs before sign.py as well."""
import contextlib, hashlib, importlib.util, io, json, shutil, sys, tempfile
from pathlib import Path
sys.dont_write_bytecode = True
P = Path(__file__).resolve().parents[2]; T = tempfile.TemporaryDirectory(prefix='mocha-emmc-card-2-', dir='/dev/shm'); S = Path(T.name)
spec = importlib.util.spec_from_file_location('emmccard2', P / 'triad-r7/emmc-card-2/card.py'); c = importlib.util.module_from_spec(spec); spec.loader.exec_module(c)
sha = lambda b: hashlib.sha256(b).hexdigest(); N = c.NAME
first, unsigned = c.signed('first')[0], (P / 'build/windows-triad-r7/emmc-2' / N).read_bytes(); second = unsigned + b'NOT-A-SIGNATURE!' * 124
HIVE = (P / 'build/windows-triad-r7/card-wifi-1/read-2026-12-26T011753+0800/SYSTEM').open('rb').read(4096)
root = S / 'card'; s32 = root / 'Windows/System32'; f = s32 / 'drivers' / N; system = s32 / 'config/SYSTEM'


def tree(driver=first, registry=HIVE):
    shutil.rmtree(root, ignore_errors=True); (s32 / 'drivers').mkdir(parents=True); (s32 / 'config').mkdir(); (root / 'Windows/INF').mkdir(); (root / 'MochaEmmc').mkdir()
    (s32 / 'DriverStore/FileRepository').mkdir(parents=True); (s32 / 'CatRoot/{F750E6C3-38EE-11D1-85E5-00C04FC295EE}').mkdir(parents=True)
    system.write_bytes(registry); (s32 / 'acpitabl.dat').write_bytes(b'table'); (s32 / 'drivers/sdport.sys').write_bytes(b'other')
    if driver is not None: f.write_bytes(driver)


@contextlib.contextmanager
def mounted(path, readonly): assert path == 'FAKE'; yield root


c.desk.card = lambda device: (dict(tran='made up', size=1), None, dict(path='FAKE')); c.Mounted = mounted; c.TRIAD = S
real, bad, n = c.gpu.put, 0, 0
class Break(BaseException): pass


def go(what, want, content, back=False, **more):
    """want: words of the answer; content: what the driver on the card must be afterwards."""
    global bad, n
    rest = lambda: {str(p.relative_to(root)): sha(p.read_bytes()) for p in root.rglob('*') if p.is_file() and p != f}
    others, out, n = rest(), io.StringIO(), n + 1; c.desk.now = lambda: f'T{n:02}'
    with contextlib.redirect_stdout(out):
        try: c.change('FAKE', back, **more); said = out.getvalue()
        except SystemExit as e: said = str(e)
        except Break: said = 'BREAK'
    ok = want in said and rest() == others and (f.read_bytes() if f.exists() else None) == content; bad += not ok
    print('  ok  ' if ok else ' WRONG', what, '->', said.splitlines()[0][:120])


tree(); c.RECEIPTS['second'] = S / 'none.json'; go('not signed yet', 'not signed yet', first)
def receipt(**k): (S / 'sign.json').write_text(json.dumps(dict(directory=str(S), drivers={N: dict(dict(sha256=sha(second), unsigned_sha256=sha(unsigned), everything_else_unchanged=True), **k)})))
(S / N).write_bytes(second); c.RECEIPTS['second'] = S / 'sign.json'
checks = P / 'triad-r7/emmc-2'
if not (checks / 'checks.json').exists():
    c.DRIVER = S / 'driver'; c.DRIVER.mkdir(); print('(made-up checks.json)')
    (c.DRIVER / 'checks.json').write_text(json.dumps(dict(files_sha256={N: sha(unsigned)}))); shutil.copyfile(checks / 'receipt.json', c.DRIVER / 'receipt.json')
receipt(unsigned_sha256=sha(b'x')); go('a signed file that was not checked', 'not the checked one', first)
receipt(sha256=sha(b'x')); go('the signed file changed', 'not that of its receipt', first); receipt()
go('check', 'ready:', first, only_check=True); go('swap', 'OK', second); go('swap again', 'on the card already', second); go('restore', 'OK', first, True); go('restore again', 'on the card already', first, True)
tree(None); go('no driver on the card', 'not on the card', None)
tree(b'something else' * 1000); go('another driver', 'neither the first nor the second', b'something else' * 1000)
unclean = bytearray(HIVE); unclean[4] ^= 1; tree(second, bytes(unclean)); go('swap after a forced power-off', 'not shut down completely', second); go('restore without the word', 'not shut down completely', second, True)
go('restore after a forced power-off', 'OK', first, True, forced_off=True); go('the word with swap', 'only for restore', first, forced_off=True)
tree(); (root / 'hiberfil.sys').write_bytes(b'hibr' + bytes(99)); go('hibernated', 'hibernated', first); go('hibernated, restore', 'hibernated', first, True, forced_off=True)
for at in (0, 4096, 8192, 20480):
    def broken(path, data):
        with open(path, 'r+b') as h: h.write(data[:at])
        raise Break
    for back, a, b in ((False, first, second), (True, second, first)):
        tree(a); half = b[:at] + a[at:]; c.gpu.put = broken; go(f'the card is pulled out after {at} bytes', 'BREAK', half, back); c.gpu.put = real
        go('    the same again', 'OK' if half != b else 'already', b, back); f.write_bytes(half); go('    the other way', 'OK' if half != a else 'already', a, not back)
def wrong(path, data): real(path, data[:-1] + b'?')
tree(); c.gpu.put = wrong; go('the card stores something else', 'READ BACK DIFFERS', second[:-1] + b'?'); c.gpu.put = real
print('OK' if not bad else f'{bad} WRONG'); sys.exit(bool(bad))

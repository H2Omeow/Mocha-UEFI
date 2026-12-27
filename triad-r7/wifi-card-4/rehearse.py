#!/usr/bin/python3 -B
"""Rehearse card.py on a made-up tree in a temporary folder: no card, no signature, nothing written in the project.
The signed files are stand-ins (the unsigned ones and some bytes), so this runs before sign.py as well. A few seconds."""
import contextlib, hashlib, importlib.util, io, json, os, shutil, struct, sys, tempfile, zipfile
from pathlib import Path
sys.dont_write_bytecode = True
P = Path(__file__).resolve().parents[2]; T = tempfile.TemporaryDirectory(prefix='mocha-card-4-'); S = Path(T.name)
spec = importlib.util.spec_from_file_location('card4', P / 'triad-r7/wifi-card-4/card.py'); c = importlib.util.module_from_spec(spec); spec.loader.exec_module(c)
sha = lambda b: hashlib.sha256(b).hexdigest()
old = {}               # what the card holds: the host driver of ../wifi-card-2, the other two of ../wifi-card-3
for k in (2, 3):
    r = json.loads((P / f'triad-r7/wifi-card-{k}/sign-receipt.json').read_text())
    with zipfile.ZipFile(P / r['directory'] / r['archive']) as z: old.update({n: z.read(d['member']) for n, d in r['drivers'].items()})
unsigned = {n: (P / 'build/windows-triad-r7/wifi-connect-2' / n).read_bytes() for n in c.SWAP}
fake = {n: b + b'NOT-A-SIGNATURE!' * 64 for n, b in unsigned.items()}                 # stands for the signed file; longer than the old one
with zipfile.ZipFile(S / 'release.zip', 'w') as z:
    for n, b in fake.items(): z.writestr(n, b)
receipt = dict(directory=str(S), archive='release.zip', archive_sha256=sha((S / 'release.zip').read_bytes()),
               drivers={n: dict(member=n, sha256=sha(fake[n]), unsigned_sha256=sha(unsigned[n]), everything_else_unchanged=True) for n in fake})
root = S / 'card'; stores = {n: d['store'] for n, d in {**c.SWAP, **c.STAYS}.items()}
hive = bytearray((P / 'build/windows-triad-r7/card-wifi-1/read-2026-12-25T214517+0800/SYSTEM').read_bytes()[:4096])
def tree():
    shutil.rmtree(root, ignore_errors=True); d = root / 'Windows/System32/drivers'; d.mkdir(parents=True); (root / 'Windows/INF').mkdir(); (root / 'Windows/System32/CatRoot/{F750E6C3-38EE-11D1-85E5-00C04FC295EE}').mkdir(parents=True)
    (root / 'Windows/System32/config').mkdir(); (root / 'Windows/System32/config/SYSTEM').write_bytes(hive); (d / 'other.sys').write_bytes(b'x'); (root / 'Windows/INF/oem7.inf').write_bytes(b'y')
    for n, b in old.items():
        f = root / 'Windows/System32/DriverStore/FileRepository' / stores[n]; f.mkdir(parents=True); (f / n).write_bytes(b); (f / 'x.cat').write_bytes(b'z')
        if n == 'mochawifi.sys': (d / n).write_bytes(b)
        else: os.link(f / n, d / n)
@contextlib.contextmanager
def mounted(path, readonly): assert path == 'FAKE'; yield root
c.desk.card = lambda device: (dict(tran='made up', size=1), None, dict(path='FAKE')); c.desk.Mounted = mounted
c.TRIAD, c.ROOT, c.BEFORE, c.SIGN_RECEIPT = S, S, S / 'before', S / 'sign.json'
now = lambda: {n: {sha(p.read_bytes()) for p in c.base.paths(root, n)} for n in c.SWAP}; OLD = {n: {sha(old[n])} for n in c.SWAP}; NEW = {n: {sha(fake[n])} for n in c.SWAP}
def go(what, back, want, state):
    out = io.StringIO(); before = now(); clock = f'T{go.n}'; go.n += 1; c.desk.now = lambda: clock
    with contextlib.redirect_stdout(out):
        try: c.change('FAKE', back); said = 'OK'
        except SystemExit as e: said = str(e)
    ok = want in said and now() == (state or before) and all(sha(p.read_bytes()) == sha(old['mochawifi.sys']) or 'host' in what for p in [root / 'Windows/System32/drivers/mochawifi.sys'])
    print('  ok  ' if ok else ' WRONG', what, '->', said[:110]); go.bad += not ok
go.n = go.bad = 0
tree(); go('not signed yet', False, 'not signed yet', None)
c.SIGN_RECEIPT.write_text(json.dumps(receipt))
go('swap', False, 'OK', NEW); go('swap again', False, 'already has these files', None); go('restore', True, 'OK', OLD); go('restore again', True, 'already has these files', None)
tree(); f = root / 'Windows/System32/drivers/MochaSdio.sys'; f.write_bytes(fake['MochaSdio.sys']); go('goes on after a break between the two files', False, 'OK', NEW)
tree(); f.write_bytes(fake['MochaSdio.sys'][:9000]); go('a half written file', False, 'not an expected file', None)
tree(); f.write_bytes(b'stranger'); go('an unknown file', False, 'not an expected file', None)
tree(); (root / 'Windows/System32/drivers/mochawifi.sys').write_bytes(b'stranger'); go('another host driver', False, 'mochawifi.sys on the card is not', None)
tree(); h = root / 'Windows/System32/config/SYSTEM'; b = bytearray(hive); struct.pack_into('<I', b, 4, struct.unpack_from('<I', b, 4)[0] + 1); h.write_bytes(b); go('registry not clean', False, 'not shut down completely', None)
tree(); (root / 'hiberfil.sys').write_bytes(b'hibr' + bytes(100)); go('hibernated', False, 'not shut down completely', None)
tree(); r = json.loads(json.dumps(receipt)); r['drivers']['MochaWlan.sys']['unsigned_sha256'] = '0' * 64; c.SIGN_RECEIPT.write_text(json.dumps(r)); go('signed files that were not checked', False, 'not the checked ones', None)
made = sorted(p.name for p in S.glob('T*.json')); d = json.loads((S / made[0]).read_text()); print('receipts:', made, d['kind'], '|', d['tested'], '|', list(d['not_written']))
T.cleanup()
if go.bad: raise SystemExit(f'FAIL: {go.bad} not as expected')
print('OK')

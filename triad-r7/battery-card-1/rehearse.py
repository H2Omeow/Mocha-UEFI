#!/usr/bin/python3 -B
"""Rehearse card.py on a made-up tree in a temporary folder: no card, no signature, nothing written in the project.
The signed file is a stand-in (the unsigned one and some bytes), so this runs before sign.py as well. A few seconds."""
import contextlib, hashlib, importlib.util, io, json, os, shutil, struct, sys, tempfile, zipfile
from pathlib import Path
sys.dont_write_bytecode = True
P = Path(__file__).resolve().parents[2]; T = tempfile.TemporaryDirectory(prefix='mocha-battery-card-1-'); S = Path(T.name)
spec = importlib.util.spec_from_file_location('batterycard1', P / 'triad-r7/battery-card-1/card.py'); c = importlib.util.module_from_spec(spec); spec.loader.exec_module(c)
sha = lambda b: hashlib.sha256(b).hexdigest()
N = c.NAME
def signed(folder):
    r = json.loads((P / 'triad-r7' / folder / 'sign-receipt.json').read_text())
    with zipfile.ZipFile(P / r['directory'] / r['archive']) as z: return {n: z.read(d['member']) for n, d in r['drivers'].items()}
old = signed('keys-card-2')[N]; assert sha(old) == c.SWAP[N]['old'], 'the signed file of keys-card-2 is another one'
unsigned = (P / 'build/windows-triad-r7/battery-1' / N).read_bytes(); fake = unsigned + b'NOT-A-SIGNATURE!' * 126          # stands for the signed file
wlan = {**signed('wifi-card-2'), **signed('wifi-card-4')}       # what the card holds
sys.path.insert(0, str(P / 'touch/vhf/tests')); import target_15035
battc = target_15035.media.run('wimlib-imagex', 'extract', P / '.deps/windows-media/15035-arm32/sources/install.wim', 1, 'Windows/System32/drivers/battc.sys', '--to-stdout', '--no-acls').stdout
with zipfile.ZipFile(S / 'release.zip', 'w') as z: z.writestr(N, fake)
receipt = dict(directory=str(S), archive='release.zip', archive_sha256=sha((S / 'release.zip').read_bytes()),
               drivers={N: dict(member=N, sha256=sha(fake), unsigned_sha256=sha(unsigned), everything_else_unchanged=True)})
root = S / 'card'; hive = (P / 'build/windows-triad-r7/card-wifi-1/read-2026-12-26T011753+0800/SYSTEM').open('rb').read(4096)
drivers, store = root / 'Windows/System32/drivers', root / 'Windows/System32/DriverStore/FileRepository'
def tree(two_names=True):
    shutil.rmtree(root, ignore_errors=True); drivers.mkdir(parents=True); (root / 'Windows/INF').mkdir(); (root / 'Windows/System32/CatRoot/{F750E6C3-38EE-11D1-85E5-00C04FC295EE}').mkdir(parents=True)
    (root / 'Windows/System32/config').mkdir(); (root / 'Windows/System32/config/SYSTEM').write_bytes(hive); (drivers / 'other.sys').write_bytes(b'x'); (drivers / 'BATTC.SYS').write_bytes(battc); (drivers / 'mochagpu.sys').write_bytes(b'graphics'); (root / 'Windows/INF/oem8.inf').write_bytes(b'y')
    for n, b, where in ((N, old, c.SWAP[N]['store']), (N, b'the older package 0.2.0.0', 'mochatouchvhf.inf_arm_49b57bd051d4d6b0'), *((n, b, c.WLAN[n]['store']) for n, b in wlan.items())):
        f = store / where; f.mkdir(parents=True); (f / n).write_bytes(b); (f / 'x.cat').write_bytes(b'z')
        if '49b57bd0' in where: continue
        if two_names: os.link(f / n, drivers / n)
        else: (drivers / n).write_bytes(b)
@contextlib.contextmanager
def mounted(path, readonly): assert path == 'FAKE'; yield root
c.desk.card = lambda device: (dict(tran='made up', size=1), None, dict(path='FAKE')); c.Mounted = mounted
c.TRIAD, c.ROOT, c.BEFORE, c.SIGN_RECEIPT = S, S, S / 'before', S / 'sign.json'
now = lambda: {sha(p.read_bytes()) for p in c.base.paths(root, N)}; rest = lambda: {str(p.relative_to(root)): sha(p.read_bytes()) for p in root.rglob('*') if p.is_file() and p not in c.base.paths(root, N)}
def go(what, back, want, state, *more):
    out = io.StringIO(); before, others = now(), rest(); clock = f'T{go.n}'; go.n += 1; c.desk.now = lambda: clock
    with contextlib.redirect_stdout(out):
        try: c.change('FAKE', back, *more); said = 'OK'
        except SystemExit as e: said = str(e)
    ok = want in said and now() == (state or before) and rest() == others
    print('  ok  ' if ok else ' WRONG', what, '->', said[:110]); go.bad += not ok
go.n = go.bad = 0; OLD, NEW, f = {sha(old)}, {sha(fake)}, drivers / N
if not c.CHECKS.exists():                                       # before check.py --write
    c.CHECKS = S / 'checks.json'; c.CHECKS.write_text(json.dumps(dict(files_sha256={N: sha(unsigned)}, battc_sys_sha256=sha(battc)))); print('(checks.json does not exist yet: a made-up one)')
tree(); go('not signed yet', False, 'not signed yet', None)
c.SIGN_RECEIPT.write_text(json.dumps(receipt))
go('swap', False, 'OK', NEW); go('swap again', False, 'already has this file', None); go('restore', True, 'OK', OLD); go('restore again', True, 'already has this file', None)
tree(two_names=False); go('two separate files', False, 'OK', NEW)
tree(two_names=False); f.write_bytes(fake); go('goes on after a break between the two files', False, 'OK', NEW)
tree(); f.write_bytes(fake[:9000]); go('a half written file', False, 'not an expected file', None)
tree(); f.write_bytes(b'stranger'); go('an unknown file', False, 'not an expected file', None)
tree(); h = root / 'Windows/System32/config/SYSTEM'; b = bytearray(hive); struct.pack_into('<I', b, 4, struct.unpack_from('<I', b, 4)[0] + 1); h.write_bytes(b); go('registry not clean', False, 'not shut down completely', None)
go('the same, and somebody says forced off', False, 'not shut down completely', None, True)
f.write_bytes(fake); go('restore, registry not clean', True, 'not shut down completely', None); go('restore after a forced power-off', True, 'OK', OLD, True)
tree(); (root / 'hiberfil.sys').write_bytes(b'hibr' + bytes(100)); go('hibernated', False, 'not shut down completely', None)
f.write_bytes(fake); go('restore, forced off and hibernated', True, 'not shut down completely', None, True)
c.repair_file_system = lambda p: said_repair.append(p); said_repair = []
tree(); f.write_bytes(fake); go('restore with a repair that nobody needs', True, 'only after a forced power-off', None, False, True); go('restore with a repair', True, 'OK', OLD, True, True)
assert said_repair == ['FAKE']
tree(); (drivers / 'BATTC.SYS').write_bytes(battc[:-1] + b'x'); go('another battc.sys', False, 'would not load', None); (drivers / 'BATTC.SYS').unlink(); go('no battc.sys', False, 'would not load', None)
f.write_bytes(fake); go('restore does not need it', True, 'OK', OLD)
tree(); r = json.loads(json.dumps(receipt)); r['drivers'][N]['unsigned_sha256'] = '0' * 64; c.SIGN_RECEIPT.write_text(json.dumps(r)); go('a signed file that was not checked', False, 'not the checked one', None)
made = sorted(p.name for p in S.glob('T*.json')); d = json.loads((S / made[0]).read_text()); print('receipts:', made, d['kind'], '|', d['tested'], '|', list(d['not_written']))
T.cleanup()
if go.bad: raise SystemExit(f'FAIL: {go.bad} not as expected')
print('OK')

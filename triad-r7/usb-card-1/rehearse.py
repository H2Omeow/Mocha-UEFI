#!/usr/bin/python3 -B
"""Rehearse card.py on a made-up tree in a temporary folder: no card, no signature, nothing written in the project.
The signed file is a stand-in (the unsigned one and some bytes), so this runs before sign.py as well. Some seconds.

  rehearse.py [FOLDER]      the unsigned driver and the table in FOLDER; normally those of ../usb-otg-1/build.py --write"""
import contextlib, hashlib, importlib.util, io, json, os, shutil, struct, sys, tempfile, zipfile
from pathlib import Path
sys.dont_write_bytecode = True
P = Path(__file__).resolve().parents[2]; T = tempfile.TemporaryDirectory(prefix='mocha-usb-card-1-', dir='/dev/shm'); S = Path(T.name)
spec = importlib.util.spec_from_file_location('usbcard1', P / 'triad-r7/usb-card-1/card.py'); c = importlib.util.module_from_spec(spec); spec.loader.exec_module(c)
sha = lambda b: hashlib.sha256(b).hexdigest()
N, BUILT = c.NAME, Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else c.BUILT
def signed(folder):
    r = json.loads((P / 'triad-r7' / folder / 'sign-receipt.json').read_text())
    with zipfile.ZipFile(P / r['directory'] / r['archive']) as z: return {n: z.read(d['member']) for n, d in r['drivers'].items()}
old = signed('battery-card-1')[N]; assert sha(old) == c.OLD, 'the signed file of battery-card-1 is another one'
unsigned, usb1 = (BUILT / N).read_bytes(), (BUILT / 'USB1.aml').read_bytes(); fake = unsigned + b'NOT-A-SIGNATURE!' * 126          # stands for the signed file
sdc4 = (P / 'build/windows-triad-r7/emmc-1/SDC4.aml').read_bytes()
wlan = {**signed('wifi-card-2'), **signed('wifi-card-4')}
sys.path.insert(0, str(P / 'touch/vhf/tests')); import target_15035
battc = target_15035.media.run('wimlib-imagex', 'extract', P / '.deps/windows-media/15035-arm32/sources/install.wim', 1, 'Windows/System32/drivers/battc.sys', '--to-stdout', '--no-acls').stdout
with zipfile.ZipFile(S / 'release.zip', 'w') as z: z.writestr(N, fake)
receipt = dict(directory=str(S), archive='release.zip', archive_sha256=sha((S / 'release.zip').read_bytes()), drivers={N: dict(member=N, sha256=sha(fake), unsigned_sha256=sha(unsigned), everything_else_unchanged=True)})
root = S / 'card'; hive = (P / 'build/windows-triad-r7/card-wifi-1/read-2026-12-26T011753+0800/SYSTEM').open('rb').read(4096)
s32 = root / 'Windows/System32'; drivers, store, table, f = s32 / 'drivers', s32 / 'DriverStore/FileRepository', s32 / 'acpitabl.dat', s32 / 'drivers' / N
STORE = c.battery.SWAP[N]['store']
def tree(driver=old, tables=b'', two_names=True):
    shutil.rmtree(root, ignore_errors=True); shutil.rmtree(S / 'before', ignore_errors=True); drivers.mkdir(parents=True); (root / 'Windows/INF').mkdir(); (s32 / 'CatRoot/{F750E6C3-38EE-11D1-85E5-00C04FC295EE}').mkdir(parents=True)
    (s32 / 'config').mkdir(); (s32 / 'config/SYSTEM').write_bytes(hive); (drivers / 'other.sys').write_bytes(b'x'); (drivers / 'BATTC.SYS').write_bytes(battc); (drivers / 'mochagpu.sys').write_bytes(b'graphics'); (s32 / 'winload.efi').write_bytes(b'w')
    for n, b, where in ((N, driver, STORE), (N, b'the older package 0.2.0.0', 'mochatouchvhf.inf_arm_49b57bd051d4d6b0'), *((n, b, c.battery.WLAN[n]['store']) for n, b in wlan.items())):
        d = store / where; d.mkdir(parents=True); (d / n).write_bytes(b); (d / 'x.cat').write_bytes(b'z')
        if '49b57bd0' in where: continue
        if two_names: os.link(d / n, drivers / n)
        else: (drivers / n).write_bytes(b)
    if tables: table.write_bytes(tables)
def kept(): (S / 'before').mkdir(exist_ok=True); (S / 'before' / N).write_bytes(old)
@contextlib.contextmanager
def mounted(path, readonly): assert path == 'FAKE'; yield root
c.desk.card = lambda device: (dict(tran='made up', size=1), None, dict(path='FAKE')); c.Mounted = mounted
c.TRIAD, c.battery.ROOT, c.BEFORE, c.SIGN_RECEIPT, c.BUILT = S, S, S / 'before', S / 'sign.json', BUILT
paths = lambda: c.base.paths(root, N)
now = lambda: ({sha(p.read_bytes()) for p in paths()}, table.read_bytes() if table.exists() else None); rest = lambda: {str(p.relative_to(root)): sha(p.read_bytes()) for p in root.rglob('*') if p.is_file() and p not in (*paths(), table)}
class Break(BaseException): pass
def go(what, back, want, state, *more):
    out = io.StringIO(); before, others = now(), rest(); clock = f'T{go.n:02}'; go.n += 1; c.desk.now = lambda: clock
    with contextlib.redirect_stdout(out):
        try: c.change('FAKE', back, *more); said = 'OK'
        except SystemExit as e: said = str(e)
        except Break: said = 'BREAK'
    ok = want in said and (said == 'BREAK' or now() == (state or before)) and rest() == others and (said != 'OK' or len(more) == 3 or not (S / 'before/writing.json').exists())
    print('  ok  ' if ok else ' WRONG', what, '->', said[:110]); go.bad += not ok
go.n = go.bad = 0; OLD, NEW, BOTH = ({sha(old)}, None), ({sha(fake)}, usb1), ({sha(fake)}, sdc4 + usb1)
if len(sys.argv) > 1 or not c.CHECKS.exists():                  # before check.py --write
    made = S / 'driver'; made.mkdir(); files = {N: sha(unsigned), 'USB1.aml': sha(usb1)}; (made / 'checks.json').write_text(json.dumps(dict(files_sha256=files, battc_sys_sha256=sha(battc)))); (made / 'receipt.json').write_text(json.dumps(dict(files={n: dict(sha256=h) for n, h in files.items()})))
    c.DRIVER, c.CHECKS = made, made / 'checks.json'; print('(made-up checks.json and receipt.json)')
tree(); go('not signed yet', False, 'not signed yet', None)
c.SIGN_RECEIPT.write_text(json.dumps(receipt))
go('check', False, 'OK', OLD, False, False, True); go('swap', False, 'OK', NEW); go('swap again', False, 'already has these files', None); go('restore', True, 'OK', OLD); go('restore again', True, 'already has these files', None)
tree(tables=sdc4); go('with the table of the internal storage', False, 'OK', BOTH); go('restore keeps it', True, 'OK', ({sha(old)}, sdc4))
tree(fake, usb1 + sdc4); kept(); go('restore, that table came later', True, 'OK', ({sha(old)}, sdc4))
tree(two_names=False); go('two separate files', False, 'OK', NEW)
tree(two_names=False); f.write_bytes(fake); go('goes on after a break between the two files', False, 'OK', NEW)
tree(fake); go('only the table is missing', False, 'OK', NEW) if not kept() else None
tree(tables=usb1); go('only the driver is missing', False, 'OK', NEW)
overwrite, put = c.base.overwrite, c.put
def half(path, data):
    was = path.read_bytes()
    with open(path, 'r+b') as g: g.write(data[:9 * 4096]); g.truncate(max(len(was), 9 * 4096))
    raise Break
def half_table(where, data): table.write_bytes(data[:700]); raise Break
for later, state in ((False, BOTH), (True, ({sha(old)}, sdc4))):
    word = 'taken back' if later else 'goes on'
    tree(tables=sdc4); c.base.overwrite = half; go('a break in the driver', False, 'BREAK', None); c.base.overwrite = overwrite; go(word, later, 'OK', state)
    tree(tables=sdc4); c.put = half_table; go('a break in the table', False, 'BREAK', None); c.put = put; go(word, later, 'OK', state)
tree(fake[:9000]); go('a half written file, and not by this script', False, 'not an expected file', None)
tree(b'stranger'); go('an unknown file', False, 'not an expected file', None)
tree(tables=b'SSDT of somebody else'); go('an unknown table', False, 'another content', None); tree(tables=usb1[:-1] + b'x'); go('a damaged table', False, 'another content', None)
other = bytearray(usb1); other[60] ^= 1; other[9] = (other[9] - sum(other)) % 256; tree(tables=bytes(other)); go('an older table', False, 'older table', None)
h = s32 / 'config/SYSTEM'; b = bytearray(hive); struct.pack_into('<I', b, 4, struct.unpack_from('<I', b, 4)[0] + 1)
tree(); h.write_bytes(b); go('registry not clean', False, 'not shut down completely', None); go('the same, and somebody says forced off', False, 'only restore works', None, True)
tree(fake, sdc4 + usb1); kept(); h.write_bytes(b); go('restore, registry not clean', True, 'not shut down completely', None); go('restore after a forced power-off', True, 'OK', ({sha(old)}, sdc4), True)
tree(); (root / 'hiberfil.sys').write_bytes(b'hibr' + bytes(100)); go('hibernated', False, 'not shut down completely', None)
tree(fake, usb1); kept(); (root / 'hiberfil.sys').write_bytes(b'hibr' + bytes(100)); go('restore, forced off and hibernated', True, 'not shut down completely', None, True)
said_repair = []; c.battery.repair_file_system = said_repair.append
tree(fake, usb1); kept(); go('restore with a repair that nobody needs', True, 'only after a forced power-off', None, False, True); go('restore with a repair', True, 'OK', OLD, True, True); assert said_repair == ['FAKE']
tree(); (drivers / 'BATTC.SYS').write_bytes(battc[:-1] + b'x'); go('another battc.sys', False, 'would not load', None); (drivers / 'BATTC.SYS').unlink(); go('no battc.sys', False, 'would not load', None)
tree(); r = json.loads(json.dumps(receipt)); r['drivers'][N]['unsigned_sha256'] = '0' * 64; c.SIGN_RECEIPT.write_text(json.dumps(r)); go('a signed file that was not checked', False, 'not the checked one', None)
made = sorted(p.name for p in S.glob('T*.json')); d = json.loads((S / made[0]).read_text()); print('receipts:', len(made), d['kind'], '|', d['acpitabl_dat'], '|', list(d['not_written']))
T.cleanup()
if go.bad: raise SystemExit(f'FAIL: {go.bad} not as expected')
print('OK')

#!/usr/bin/python3 -B
"""Put the signed touch driver with the battery (../battery-1) on the TF card (card in the computer, tablet not involved).

  card.py look    --device /dev/sdX                              read-only: what is on the card now
  card.py swap    --device /dev/sdX --owner-said-sign-and-write  signed file of ../keys-card-2 -> new signed file
  card.py restore --device /dev/sdX --owner-said-restore         new signed file -> that of ../keys-card-2
          [--after-forced-off [--repair-file-system]]            see below

MochaTouchVhf.sys is overwritten in place under both of its names: System32\\drivers and the package 0.2.1.0 in the driver store, which is the
one in use. The older package 0.2.0.0 in the store stays as it is, and so do the WLAN and graphics drivers. The file that goes back is the one
with which all keys and their lights worked on the tablet on 2026-12-26; ../keys-card-2/card.py restore leads on to the driver before that.
Nothing is written unless the file has the expected content, Windows was shut down completely, and the signed file is that which
../battery-1/checks.json is about. Those checks ran on the computer only: the file has not run in any Windows before.
The new file needs battc.sys of Windows: without it the touch driver would not load at all. So the card must have the one of the checks.
The way back has to work in one more case. If the touch screen is dead, Windows can only be stopped by holding the power key, and then
its registry and perhaps the file system are not closed properly. --after-forced-off allows restore all the same (never swap, and
never with a hibernated Windows): it writes one driver file and does not touch the registry, which Windows repairs from its own log.
If Linux refuses to write to the volume because it is marked dirty, --repair-file-system lets udisks run ntfsfix first; that drops
the unfinished log of the file system, so it needs the owner's word too.
If a write breaks off, the same command goes on where it stopped. After writing: real unmount, read-only mount, read back, and
the neighbours are compared too. Registry, certificates, INF, CAT, boot configuration and the ESP are not touched. The reading
parts are those of ../wifi-card-1/card.py.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
spec = importlib.util.spec_from_file_location('mocha_wifi_card_1', TRIAD / 'wifi-card-1/card.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
desk, need, sha_file, short = base.desk, base.need, base.sha_file, base.short

SIGN_RECEIPT, CHECKS = HERE / 'sign-receipt.json', TRIAD / 'battery-1/checks.json'
BEFORE = ROOT / 'build/windows-triad-r7/card-battery-1/before'
NAME = 'MochaTouchVhf.sys'
SWAP = {NAME: dict(old='fc5422be4ccb061e8a1ab24343a32b499bd1dedfccbee792d4dcd188ad79036f', store='mochatouchvhf.inf_arm_c122fbda94f455a0')}
WLAN = {'mochawifi.sys': dict(store='mochawifi.inf_arm_4932a8966e818836'), 'MochaSdio.sys': dict(store='mochasdio.inf_arm_71559dc6e870fe48'),
        'MochaWlan.sys': dict(store='mochawlan.inf_arm_39855a0198d4d649')}
GRAPHICS = ('drivers/mochagpu.sys', 'drivers/mochagpu.dat', 'drivers/NETB_img.bin')      # ../gpu-card-1
base.SWAP = SWAP


class Mounted(desk.Mounted):
    def __exit__(self, *exc):
        """The desktop opens a new volume in its file manager, and for a moment it cannot be unmounted."""
        os.sync()
        for _ in range(40):
            r = subprocess.run(['udisksctl', 'unmount', '-b', self.part, '--no-user-interaction'], capture_output=True, text=True)
            if not r.returncode: return False
            time.sleep(.5)
        print('WARNING: the volume is still in use: ' + (r.stderr or r.stdout).strip(), file=sys.stderr)
        return False


def wlan_drivers(root):
    """Not written, only noted: the next test on the tablet needs them too."""
    base.SWAP = WLAN
    try:
        return base.drivers(root)
    finally:
        base.SWAP = SWAP


def the_rest(root):
    """Noted only: the WLAN drivers, and those of the graphics unit."""
    s32 = desk.resolve(root, *base.S32); out = dict(wlan_drivers(root))
    for name in GRAPHICS:
        folder, file = name.split('/')
        found = desk.child(desk.resolve(s32, folder), file)
        out[file] = found and dict(bytes=found.stat().st_size, sha256=sha_file(found))
    return out


def battc(root, want):
    """What the new driver imports. Not written."""
    found = desk.child(desk.resolve(root, *base.S32, 'drivers'), 'battc.sys')
    need(found and sha_file(found) == want, 'the card does not have the battc.sys of the checks: the touch driver would not load; nothing written')
    return dict(bytes=found.stat().st_size, sha256=want)


def signed_release():
    need(SIGN_RECEIPT.exists(), 'the driver is not signed yet; nothing written')
    signed, checks = json.loads(SIGN_RECEIPT.read_text()), json.loads(CHECKS.read_text())
    d = signed['drivers']
    need(set(d) == {NAME} and d[NAME]['everything_else_unchanged'] and checks['files_sha256'][NAME] == d[NAME]['unsigned_sha256'],
         'the signed file is not the checked one; nothing written')
    base.SIGNED = signed
    return signed, base.signed_files()[NAME], checks['battc_sys_sha256']


def repair_file_system(partition):
    node = '/org/freedesktop/UDisks2/block_devices/' + Path(partition).name
    r = subprocess.run(['busctl', '--system', 'call', 'org.freedesktop.UDisks2', node, 'org.freedesktop.UDisks2.Filesystem', 'Repair', 'a{sv}', '0'], capture_output=True, text=True)
    need(r.stdout.split() == ['b', 'true'], 'the file system could not be repaired; nothing written: ' + (r.stderr or r.stdout).strip())


def change(device, back, forced_off=False, repair=False):
    release, new, class_driver = signed_release()
    signed, old = release['drivers'][NAME]['sha256'], SWAP[NAME]['old']
    source, target = (signed, old) if back else (old, signed)
    disk, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        state, before, around, wlan = base.windows_state(root), base.drivers(root), base.neighbours(root), the_rest(root)
        found = {path: sha_file(path) for path in base.paths(root, NAME)}
        for path, now in found.items():
            need(now in (source, target), f'{short(root, path)} is not an expected file; nothing written')
        need(source in found.values(), 'the card already has this file; nothing written')
        imported = None if back else battc(root, class_driver)
        need((state['registry_clean'] or back and forced_off) and not state['hibernated'], 'Windows was not shut down completely; nothing written')
        BEFORE.mkdir(mode=0o700, parents=True, exist_ok=True)
        keep = BEFORE / NAME
        if not back and not keep.exists():
            keep.write_bytes(next(p for p, now in found.items() if now == old).read_bytes())
            keep.chmod(0o600)
        need(sha_file(keep) == old, 'local copy of the old ' + NAME)
    data = keep.read_bytes() if back else new
    if repair:
        need(back and forced_off, 'the file system is repaired only after a forced power-off')
        repair_file_system(part['path'])
    with Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        if back and forced_off:                                 # Linux has just finished what the log of the file system had left open
            state, around = base.windows_state(root), base.neighbours(root)
        for path in base.paths(root, NAME):
            now = sha_file(path)
            need(now in (source, target), 'changed since the check: ' + NAME)
            if now != target:                                   # the second name of a file with two names is done already
                base.overwrite(path, data)
    with Mounted(part['path'], readonly=True) as root:
        after, around_after, state_after = base.drivers(root), base.neighbours(root), base.windows_state(root)
        for path in base.paths(root, NAME):
            need(path.read_bytes() == data, f'READ BACK DIFFERS: {short(root, path)}')
    need(around == around_after and state == state_after, 'a neighbouring file changed: ' +
         str([k for k in around if around[k] != around_after.get(k)] + sorted(set(around) ^ set(around_after))))
    need(before[NAME]['one_file_with_two_names'] == after[NAME]['one_file_with_two_names'], 'hard links changed')
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-battery-1{'-restore' if back else ''}.json"
    result = dict(kind='card write, host side; the owner said: ' + ('restore' if back else '签名并写卡'), time=stamp,
                  device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
                  method='overwritten in place, fsync, real unmount, read-only mount, read back byte by byte',
                  after_a_forced_power_off=bool(back and forced_off), file_system_repaired=bool(repair),
                  before=before, after=after, not_written=wlan, battc_sys=imported, windows=state, neighbours_unchanged=len(around),
                  source=dict(directory=release['directory'], archive_sha256=release['archive_sha256'], sign_receipt_sha256=sha_file(SIGN_RECEIPT),
                              checks_sha256=sha_file(CHECKS)),
                  tested='on the computer only (triad-r7/battery-1/checks.json); this file has not run in a Windows before this write, its predecessor (keys-2) has',
                  local_copies_of_the_old_files=BEFORE.relative_to(ROOT).as_posix() + ' (this computer only, mode 600)', undo='card.py restore',
                  not_changed='WLAN and graphics drivers, touch package 0.2.0.0, registry, certificate stores, INF, CAT, boot configuration, ESP',
                  known='Device Manager keeps the version 0.2.1.0 of the touch driver. The catalog of its package does not match the new file, '
                        'which carries its own signature, as MochaAud.sys has done since 2026-12-22.',
                  card_py_sha256=sha_file(__file__), shared_card_py_sha256=sha_file(base.__file__), board='not contacted')
    with open(receipt, 'x') as f:
        f.write(json.dumps(result, indent=1, ensure_ascii=False) + '\n')
    print('OK:', receipt.relative_to(ROOT), sha_file(receipt))
    for path, x in after[NAME].items():
        if isinstance(x, dict):
            print(f"  {path}: {x['bytes']} bytes {x['sha256'][:16]}")
    print(f'  {len(around)} neighbouring files unchanged; registry clean: {state_after["registry_clean"]}')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    for cmd, flag in (('look', None), ('swap', '--owner-said-sign-and-write'), ('restore', '--owner-said-restore')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        if flag:
            p.add_argument(flag, dest='said', action='store_true', required=True)
        if cmd == 'restore':
            p.add_argument('--after-forced-off', action='store_true')
            p.add_argument('--repair-file-system', action='store_true')
    a = cli.parse_args()
    if a.cmd == 'look':
        _, _, part = desk.card(a.device)
        with Mounted(part['path'], readonly=True) as root:
            print(json.dumps(dict(windows=base.windows_state(root), drivers=dict(base.drivers(root), **the_rest(root))), indent=1))
    else:
        change(a.device, a.cmd == 'restore', getattr(a, 'after_forced_off', False), getattr(a, 'repair_file_system', False))

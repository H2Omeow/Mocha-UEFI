#!/usr/bin/python3 -B
"""Swap the two repaired, signed WLAN drivers on the TF card (card in the computer, tablet not involved).

  card.py look    --device /dev/sdX                              read-only: what is on the card now
  card.py swap    --device /dev/sdX --owner-said-sign-and-write  old files -> signed files
  card.py restore --device /dev/sdX --owner-said-restore         signed files -> old files

Every driver is overwritten in place under both of its names (System32\\drivers and the driver store), so that
a later re-installation cannot bring the old file back. Nothing is written unless all files have the expected
old content. After writing: real unmount, read-only mount, read back, and the neighbours are compared too.
Registry, certificates, INF, CAT, boot configuration and the ESP are not touched.
"""
import argparse
import importlib.util
import json
import os
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
spec = importlib.util.spec_from_file_location('desk4card', TRIAD / 'cpu-ap-desk4/card.py')
desk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desk)
need, sha_file = desk.need, desk.sha_file

SIGNED = json.loads((HERE / 'sign-receipt.json').read_text())
BEFORE = ROOT / 'build/windows-triad-r7/card-wifi-1/before'
S32, STORE = ('Windows', 'System32'), ('Windows', 'System32', 'DriverStore', 'FileRepository')
SWAP = {'mochawifi.sys': dict(old='6dd3d3092444a617fd2a2a7e33ca961cf032c2af26e272557b22eb352871c1b0',
                              store='mochawifi.inf_arm_4932a8966e818836'),
        'MochaSdio.sys': dict(old='2b9eea02be39a1eccfa8fa96b4c3eb436a549b011fdbda143d6b3f5c32035255',
                              store='mochasdio.inf_arm_71559dc6e870fe48')}


def paths(root, name):
    return [desk.resolve(root, *S32, 'drivers', name), desk.resolve(root, *STORE, SWAP[name]['store'], name)]


def short(root, path):
    return path.relative_to(root).as_posix()


def drivers(root):
    out = {}
    for name in SWAP:
        found = paths(root, name)
        out[name] = {short(root, p): dict(bytes=p.stat().st_size, sha256=sha_file(p), names=p.stat().st_nlink)
                     for p in found}
        out[name]['one_file_with_two_names'] = found[0].stat().st_ino == found[1].stat().st_ino
    return out


def neighbours(root):
    """Everything near the swapped files that has to stay as it is."""
    swapped = {short(root, p).casefold() for name in SWAP for p in paths(root, name)}
    s32 = desk.resolve(root, *S32)
    folders = [desk.resolve(s32, 'drivers'), desk.resolve(s32, 'config')]
    folders += [p for p in desk.resolve(root, *STORE).iterdir() if p.name.lower().startswith('mocha')]
    files = [p for f in folders for p in f.iterdir() if p.is_file()]
    files += [p for p in desk.resolve(root, 'Windows', 'INF').iterdir() if p.name.lower().startswith('oem')]
    files += [p for p in s32.glob('CatRoot/{F750E6C3-38EE-11D1-85E5-00C04FC295EE}/*') if p.name.lower().startswith('oem')]
    return {short(root, p): sha_file(p) for p in sorted(files) if short(root, p).casefold() not in swapped}


def windows_state(root):
    hive = desk.resolve(root, *S32, 'config', 'SYSTEM')
    header = desk.hive_header(hive.read_bytes())
    hiber = desk.child(root, 'hiberfil.sys')
    return dict(system_sha256=sha_file(hive), registry_clean=header['clean'] and header['checksum_ok'],
                hibernated=bool(hiber and hiber.stat().st_size and hiber.open('rb').read(4).lower() == b'hibr'))


def signed_files():
    archive = ROOT / SIGNED['directory'] / SIGNED['archive']
    need(sha_file(archive) == SIGNED['archive_sha256'], 'the signed archive changed')
    out = {}
    with ZipFile(archive) as z:
        for name in SWAP:
            data = z.read(SIGNED['drivers'][name]['member'])
            need(sha256(data).hexdigest() == SIGNED['drivers'][name]['sha256'], 'signed ' + name)
            out[name] = data
    return out


def overwrite(path, data):
    with open(path, 'r+b') as f:                          # in place: same file record, permissions and hard links
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())


def change(device, back):
    new = signed_files()
    want_old = {n: (SIGNED['drivers'][n]['sha256'] if back else SWAP[n]['old']) for n in SWAP}
    disk, _, part = desk.card(device)
    with desk.Mounted(part['path'], readonly=True) as root:
        state, before, around = windows_state(root), drivers(root), neighbours(root)
        for name in SWAP:
            for path in paths(root, name):
                need(sha_file(path) == want_old[name], f'{short(root, path)} is not the expected file; nothing written')
        need(state['registry_clean'] and not state['hibernated'],
             'Windows was not shut down completely; nothing written')
        BEFORE.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name in SWAP:
            keep = BEFORE / name
            if not back and not keep.exists():
                keep.write_bytes(paths(root, name)[0].read_bytes())
                keep.chmod(0o600)
            need(sha_file(keep) == SWAP[name]['old'], 'local copy of the old ' + name)
    data = {n: (BEFORE / n).read_bytes() if back else new[n] for n in SWAP}
    with desk.Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        for name in SWAP:
            done = set()
            for path in paths(root, name):
                need(sha_file(path) == want_old[name] or path.stat().st_ino in done, 'changed since the check: ' + name)
                if path.stat().st_ino not in done:
                    overwrite(path, data[name])
                    done.add(path.stat().st_ino)
    with desk.Mounted(part['path'], readonly=True) as root:
        after, around_after, state_after = drivers(root), neighbours(root), windows_state(root)
        for name in SWAP:
            for path in paths(root, name):
                need(path.read_bytes() == data[name], f'READ BACK DIFFERS: {short(root, path)}')
    need(around == around_after and state == state_after, 'a neighbouring file changed: ' +
         str([k for k in around if around[k] != around_after.get(k)] + sorted(set(around) ^ set(around_after))))
    need([before[n]['one_file_with_two_names'] for n in SWAP] == [after[n]['one_file_with_two_names'] for n in SWAP],
         'hard links changed')
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-wifi-1{'-restore' if back else ''}.json"
    result = dict(kind='card write, host side; the owner said: ' + ('restore' if back else '签名并写卡'), time=stamp,
                  device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
                  method='overwritten in place, fsync, real unmount, read-only mount, read back byte by byte',
                  before=before, after=after, windows=state, neighbours_unchanged=len(around),
                  source=dict(directory=SIGNED['directory'], archive_sha256=SIGNED['archive_sha256'],
                              sign_receipt_sha256=sha_file(HERE / 'sign-receipt.json')),
                  local_copies_of_the_old_files=BEFORE.relative_to(ROOT).as_posix() + ' (this computer only, mode 600)',
                  undo='card.py restore',
                  not_changed='registry, certificate stores, INF, CAT, boot configuration, ESP, MochaWlan.sys',
                  known='The INF and Device Manager keep the old version number of MochaSdio (0.1.0.0). The catalogs of both '
                        'packages no longer match; the new files carry their own signature, as MochaAud.sys has done since 2026-12-22.',
                  card_py_sha256=sha_file(__file__), board='not contacted')
    with open(receipt, 'x') as f:
        f.write(json.dumps(result, indent=1, ensure_ascii=False) + '\n')
    print('OK:', receipt.relative_to(ROOT), sha_file(receipt)[:16])
    for name in SWAP:
        for path, x in after[name].items():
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
    a = cli.parse_args()
    if a.cmd == 'look':
        _, _, part = desk.card(a.device)
        with desk.Mounted(part['path'], readonly=True) as root:
            print(json.dumps(dict(windows=windows_state(root), drivers=drivers(root)), indent=1))
    else:
        change(a.device, back=a.cmd == 'restore')

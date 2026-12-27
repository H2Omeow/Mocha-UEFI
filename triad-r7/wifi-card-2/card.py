#!/usr/bin/python3 -B
"""Put the three repaired, signed WLAN drivers on the TF card (card in the computer, tablet not involved).

  card.py look    --device /dev/sdX                              read-only: what is on the card now
  card.py swap    --device /dev/sdX --owner-said-sign-and-write  old files -> signed files
  card.py restore --device /dev/sdX --owner-said-restore         signed files -> old files

All three go together, because function 2 and function 1 of different versions refuse each other. Every driver is
overwritten in place under both of its names (System32\\drivers and the driver store). Nothing is written unless every
file has the expected content, Windows was shut down completely, and release-test.json says that Windows took these very
files in QEMU. If a write breaks off, the same command goes on where it stopped. After writing: real unmount, read-only
mount, read back, and the neighbours are compared too. Registry, certificates, INF, CAT, boot configuration and the ESP
are not touched. The reading parts are those of ../wifi-card-1/card.py.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
spec = importlib.util.spec_from_file_location('mocha_wifi_card_1', TRIAD / 'wifi-card-1/card.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
desk, need, sha_file, short = base.desk, base.need, base.sha_file, base.short

SIGN_RECEIPT = HERE / 'sign-receipt.json'
SIGNED = base.SIGNED = json.loads(SIGN_RECEIPT.read_text())
BEFORE = ROOT / 'build/windows-triad-r7/card-wifi-2/before'
SWAP = base.SWAP = {
    'mochawifi.sys': dict(old='fe74523c31fbe790b32792e5972557e91e6fcbe2e1b91ae5d268da62dd0a625d', store='mochawifi.inf_arm_4932a8966e818836'),
    'MochaSdio.sys': dict(old='6920151791bc160fe5acc16be0730911b4adecf5aac51f323a9e652432171385', store='mochasdio.inf_arm_71559dc6e870fe48'),
    'MochaWlan.sys': dict(old='a856d5914d8f3818bca3cacc1053b74ed37855d348035abc91c3c90e7ff76a33', store='mochawlan.inf_arm_39855a0198d4d649')}


def tested():
    need((HERE / 'release-test.json').exists(), 'release_test.py has no result yet; nothing written')
    test = json.loads((HERE / 'release-test.json').read_text())
    need(test['sign_receipt_sha256'] == sha_file(SIGN_RECEIPT) and test['checks'] and all(test['checks'].values()) and
         test['signed_drivers_sha256'] == {n: d['sha256'] for n, d in SIGNED['drivers'].items()}, 'Windows has not taken these signed files in QEMU; nothing written')


def change(device, back):
    tested()
    new = base.signed_files()
    signed = {n: SIGNED['drivers'][n]['sha256'] for n in SWAP}
    old = {n: SWAP[n]['old'] for n in SWAP}
    source, target = (signed, old) if back else (old, signed)
    disk, _, part = desk.card(device)
    with desk.Mounted(part['path'], readonly=True) as root:
        state, before, around = base.windows_state(root), base.drivers(root), base.neighbours(root)
        found = {path: (name, sha_file(path)) for name in SWAP for path in base.paths(root, name)}
        for path, (name, now) in found.items():
            need(now in (source[name], target[name]), f'{short(root, path)} is not an expected file; nothing written')
        need(any(now == source[name] for name, now in found.values()), 'the card already has these files; nothing written')
        need(state['registry_clean'] and not state['hibernated'], 'Windows was not shut down completely; nothing written')
        BEFORE.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name in SWAP:
            keep = BEFORE / name
            if not back and not keep.exists():
                path, = [p for p in base.paths(root, name) if found[p][1] == old[name]][:1] or [None]
                need(path, 'no old copy left of ' + name)
                keep.write_bytes(path.read_bytes())
                keep.chmod(0o600)
            need(sha_file(keep) == old[name], 'local copy of the old ' + name)
    data = {n: (BEFORE / n).read_bytes() if back else new[n] for n in SWAP}
    with desk.Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        for name in SWAP:
            for path in base.paths(root, name):
                now = sha_file(path)
                need(now in (source[name], target[name]), 'changed since the check: ' + name)
                if now != target[name]:                         # the second name of a file with two names is done already
                    base.overwrite(path, data[name])
    with desk.Mounted(part['path'], readonly=True) as root:
        after, around_after, state_after = base.drivers(root), base.neighbours(root), base.windows_state(root)
        for name in SWAP:
            for path in base.paths(root, name):
                need(path.read_bytes() == data[name], f'READ BACK DIFFERS: {short(root, path)}')
    need(around == around_after and state == state_after, 'a neighbouring file changed: ' +
         str([k for k in around if around[k] != around_after.get(k)] + sorted(set(around) ^ set(around_after))))
    need([before[n]['one_file_with_two_names'] for n in SWAP] == [after[n]['one_file_with_two_names'] for n in SWAP], 'hard links changed')
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-wifi-2{'-restore' if back else ''}.json"
    result = dict(kind='card write, host side; the owner said: ' + ('restore' if back else '签名并写卡'), time=stamp,
                  device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
                  method='overwritten in place, fsync, real unmount, read-only mount, read back byte by byte',
                  before=before, after=after, windows=state, neighbours_unchanged=len(around),
                  source=dict(directory=SIGNED['directory'], archive_sha256=SIGNED['archive_sha256'], sign_receipt_sha256=sha_file(SIGN_RECEIPT),
                              release_test_sha256=sha_file(HERE / 'release-test.json')),
                  local_copies_of_the_old_files=BEFORE.relative_to(ROOT).as_posix() + ' (this computer only, mode 600)', undo='card.py restore',
                  not_changed='registry, certificate stores, INF, CAT, boot configuration, ESP',
                  known='The INF and Device Manager keep the old version numbers of MochaSdio (0.1.0.0) and MochaWlan (0.2.0.1). The catalogs of the '
                        'three packages do not match the new files; these carry their own signature, as MochaAud.sys has done since 2026-12-22.',
                  card_py_sha256=sha_file(__file__), shared_card_py_sha256=sha_file(base.__file__), board='not contacted')
    with open(receipt, 'x') as f:
        f.write(json.dumps(result, indent=1, ensure_ascii=False) + '\n')
    print('OK:', receipt.relative_to(ROOT), sha_file(receipt))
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
            print(json.dumps(dict(windows=base.windows_state(root), drivers=base.drivers(root)), indent=1))
    else:
        change(a.device, back=a.cmd == 'restore')

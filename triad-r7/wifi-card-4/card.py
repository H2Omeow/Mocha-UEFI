#!/usr/bin/python3 -B
"""Put the two repaired, signed WLAN drivers of ../wifi-connect-2 on the TF card (card in the computer, tablet not involved).

  card.py look    --device /dev/sdX                              read-only: what is on the card now
  card.py swap    --device /dev/sdX --owner-said-sign-and-write  old files -> signed files
  card.py restore --device /dev/sdX --owner-said-restore         signed files -> old files

MochaSdio.sys and MochaWlan.sys go together, because different versions of them refuse each other. mochawifi.sys stays and has
to be the signed one of ../wifi-card-2. Every driver is overwritten in place under both of its names (System32\\drivers and the
driver store). Nothing is written unless every file has the expected content, Windows was shut down completely, and the signed
files are those which ../wifi-connect-2/checks.json is about. Those checks ran on the computer only: the owner has decided to try
the drivers on the tablet and not in QEMU, so these two files have not run in any Windows before.
If a write breaks off, the same command goes on where it stopped. After writing: real unmount, read-only mount, read back, and
the neighbours are compared too. Registry, certificates, INF, CAT, boot configuration and the ESP are not touched. The reading
parts are those of ../wifi-card-1/card.py.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
spec = importlib.util.spec_from_file_location('mocha_wifi_card_1', TRIAD / 'wifi-card-1/card.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
desk, need, sha_file, short = base.desk, base.need, base.sha_file, base.short

SIGN_RECEIPT, CHECKS = HERE / 'sign-receipt.json', TRIAD / 'wifi-connect-2/checks.json'
BEFORE = ROOT / 'build/windows-triad-r7/card-wifi-4/before'
SWAP = {        # what is on the card since 2026-12-26 00:47 (../wifi-card-3)
    'MochaSdio.sys': dict(old='4f35bc1e4fa377f9d6c393280ac5b95546453ae3b9b2f7254a3621f712f98e78', store='mochasdio.inf_arm_71559dc6e870fe48'),
    'MochaWlan.sys': dict(old='656f41feb92fbe4c959aba6d21d901acbccca486d560ce61bb10aae6e716136b', store='mochawlan.inf_arm_39855a0198d4d649')}
STAYS = {'mochawifi.sys': dict(old='c7d05a8dd3072b937577bd16350308d476a0a2c5ad76c1e2dcdf379a14d28fe7', store='mochawifi.inf_arm_4932a8966e818836')}
base.SWAP = SWAP


def host_driver(root):
    """The third driver is not written, but the other two were built and checked for exactly this one."""
    base.SWAP = STAYS
    try:
        return base.drivers(root)
    finally:
        base.SWAP = SWAP


def signed_release():
    need(SIGN_RECEIPT.exists(), 'the two drivers are not signed yet; nothing written')
    signed, checks = json.loads(SIGN_RECEIPT.read_text()), json.loads(CHECKS.read_text())
    need(set(signed['drivers']) == set(SWAP) and all(d['everything_else_unchanged'] and checks['files_sha256'][n] == d['unsigned_sha256']
         for n, d in signed['drivers'].items()), 'the signed files are not the checked ones; nothing written')
    base.SIGNED = signed
    return signed, base.signed_files()


def change(device, back):
    release, new = signed_release()
    signed = {n: release['drivers'][n]['sha256'] for n in SWAP}
    old = {n: SWAP[n]['old'] for n in SWAP}
    source, target = (signed, old) if back else (old, signed)
    disk, _, part = desk.card(device)
    with desk.Mounted(part['path'], readonly=True) as root:
        state, before, around, host = base.windows_state(root), base.drivers(root), base.neighbours(root), host_driver(root)
        found = {path: (name, sha_file(path)) for name in SWAP for path in base.paths(root, name)}
        for path, (name, now) in found.items():
            need(now in (source[name], target[name]), f'{short(root, path)} is not an expected file; nothing written')
        need(any(now == source[name] for name, now in found.values()), 'the card already has these files; nothing written')
        need(all(x['sha256'] == STAYS['mochawifi.sys']['old'] for x in host['mochawifi.sys'].values() if isinstance(x, dict)),
             'mochawifi.sys on the card is not the one of ../wifi-card-2; nothing written')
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
    receipt = TRIAD / f"{stamp}-card-wifi-4{'-restore' if back else ''}.json"
    result = dict(kind='card write, host side; the owner said: ' + ('restore' if back else '签名并写卡'), time=stamp,
                  device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
                  method='overwritten in place, fsync, real unmount, read-only mount, read back byte by byte',
                  before=before, after=after, not_written=host, windows=state, neighbours_unchanged=len(around),
                  source=dict(directory=release['directory'], archive_sha256=release['archive_sha256'], sign_receipt_sha256=sha_file(SIGN_RECEIPT),
                              checks_sha256=sha_file(CHECKS)),
                  tested='on the computer only (triad-r7/wifi-connect-2/checks.json); never in a Windows before this write',
                  local_copies_of_the_old_files=BEFORE.relative_to(ROOT).as_posix() + ' (this computer only, mode 600)', undo='card.py restore',
                  not_changed='mochawifi.sys, registry, certificate stores, INF, CAT, boot configuration, ESP',
                  known='The INF and Device Manager keep the old version numbers of MochaSdio (0.1.0.0) and MochaWlan (0.2.0.1). The catalogs of the '
                        'packages do not match the new files; these carry their own signature, as MochaAud.sys has done since 2026-12-22.',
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
            print(json.dumps(dict(windows=base.windows_state(root), drivers=dict(base.drivers(root), **host_driver(root))), indent=1))
    else:
        change(a.device, back=a.cmd == 'restore')

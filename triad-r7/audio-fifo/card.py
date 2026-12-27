#!/usr/bin/python3 -B
"""Put the signed sound driver of ../audio-fifo on the TF card (card in the computer, tablet not involved).

  card.py look    --device /dev/sdX                      read-only
  card.py swap    --device /dev/sdX --owner-said-write   MochaAud.sys of ../audio-start -> the new signed file
  card.py restore --device /dev/sdX --owner-said-restore the other way round

Only MochaAud.sys is overwritten in place, under both of its names (System32\\drivers and the driver store). Nothing is written unless
the file has the expected content and Windows was shut down completely. Afterwards: flush, real unmount, read-only mount, read back,
and the neighbours are compared. Finding the card, mounting and reading are those of ../a32test-1/card.py and ../battery-card-1/card.py.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
from zipfile import ZipFile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
spec = importlib.util.spec_from_file_location('mocha_a32_card', TRIAD / 'a32test-1/card.py')
tools = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tools)
lab = tools.shared()
base, desk, need = lab.base, lab.desk, lab.need
NAME, MEMBER = 'MochaAud.sys', 'packages/01/MochaAud.sys'
OLD = '3fcd7b08aec797ccc8525fce3e145f50bba294fa5321373dbfec3e8ed8dc3877'      # ../audio-start, on the card since 2026-12-22 13:44
SIGNED, CHECKED = HERE / 'sign-receipt.json', HERE / 'receipt.json'
BEFORE = ROOT / 'build/windows-triad-r7/card-audio-fifo/before'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def new_file():
    signed, checked = json.loads(SIGNED.read_text()), json.loads(CHECKED.read_text())
    need(signed['unsigned_sys_sha256'] == checked['link']['sys_sha256'], 'the signed file is not the checked one')
    archive = ROOT / signed['directory'] / signed['archive']
    need(sha(archive.read_bytes()) == signed['archive_sha256'], 'the signed archive changed')
    with ZipFile(archive) as z:
        data = z.read(MEMBER)
    need(sha(data) == signed['zip_members'][MEMBER], 'the signed driver changed')
    return data


def aim(root):
    """The driver store folder of the sound driver; there has to be exactly one."""
    store = [p.name for p in desk.resolve(root, *base.STORE).iterdir() if p.name.lower().startswith('mochaaud.inf_arm_')]
    need(len(store) == 1, f'{len(store)} sound driver packages on the card')
    base.SWAP = {NAME: dict(old=OLD, store=store[0])}


def change(device, back):
    new = new_file()
    part = desk.card(device)[2]['path']
    with lab.Mounted(part, readonly=True) as root:
        aim(root)
        state, before, around = base.windows_state(root), base.drivers(root), base.neighbours(root)
        found = [p.read_bytes() for p in base.paths(root, NAME)]
    BEFORE.mkdir(mode=0o700, parents=True, exist_ok=True)
    keep = BEFORE / NAME
    if not back and not keep.exists() and sha(found[0]) == OLD:
        keep.write_bytes(found[0])
        keep.chmod(0o600)
    need(sha(keep.read_bytes()) == OLD, 'local copy of the old driver')
    source, target = (new, keep.read_bytes()) if back else (keep.read_bytes(), new)
    need(all(x in (source, target) for x in found), 'not an expected file on the card: nothing written')
    need(source in found, 'the card already has this file: nothing written')
    need(state['registry_clean'] and not state['hibernated'], 'Windows was not shut down completely: nothing written')
    with lab.Mounted(part, readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume can only be read: nothing written')
        for p in base.paths(root, NAME):
            now = p.read_bytes()
            need(now in (source, target), 'changed since the check')
            if now != target:
                base.overwrite(p, target)
    with lab.Mounted(part, readonly=True) as root:
        after, now, state_after = base.drivers(root), base.neighbours(root), base.windows_state(root)
        need(all(p.read_bytes() == target for p in base.paths(root, NAME)), 'READ BACK DIFFERS')
    need(now == around and state == state_after, 'neighbours changed: ' + ', '.join(k for k in {*now, *around} if now.get(k) != around.get(k)))
    need(before[NAME]['one_file_with_two_names'] == after[NAME]['one_file_with_two_names'], 'hard links changed')
    receipt = TRIAD / f"{desk.now()}-card-audio-fifo{'-restore' if back else ''}.json"
    with receipt.open('x') as f:
        f.write(json.dumps(dict(
            kind='card write, host side: ' + NAME, consent='the owner: ' + ('restore' if back else '那个声卡你也修复一下 … 一块写了上机测试 (2026-12-27 02:11, 02:14)'),
            method='overwritten in place, flushed, real unmount, read-only mount, read back', before=before, after=after,
            neighbours_unchanged=len(around), windows=state, undo='card.py restore',
            not_changed='registry, certificate stores, INF, CAT, boot configuration, other drivers', board='not contacted'), indent=1, ensure_ascii=False) + '\n')
    print('written and read back;', len(around), 'neighbours unchanged; receipt', receipt.name)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    for cmd, flag in (('look', None), ('swap', '--owner-said-write'), ('restore', '--owner-said-restore')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        if flag:
            p.add_argument(flag, action='store_true', required=True)
    a = cli.parse_args()
    if a.cmd == 'look':
        with lab.Mounted(desk.card(a.device)[2]['path'], readonly=True) as root:
            aim(root)
            print(json.dumps(dict(windows=base.windows_state(root), drivers=base.drivers(root)), indent=1))
    else:
        change(a.device, a.cmd == 'restore')

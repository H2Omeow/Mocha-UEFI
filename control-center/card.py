#!/usr/bin/python3 -B
"""Put "Mocha Control Center.exe" into C:\\Mocha Control Center on the TF card (card in the computer, tablet not involved).

  card.py look  --device /dev/sdX                       read-only: is Windows shut down properly, is the program there
  card.py write --device /dev/sdX --owner-said-write    write this one file; needs the owner's own yes each time

It refuses to write unless Windows was shut down completely, touches no other file, and reads the card back afterwards.
Not the public desktop: Windows marks that folder read-only, so Linux makes no file in it (tried 2026-12-27 02:34, nothing was written),
and the mark is not ours to change.
Finding the card, mounting and the neighbours (drivers, registry) are those of ../triad-r7/a32test-1/card.py.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
NAME = 'Mocha Control Center.exe'
FOLDER = 'Mocha Control Center'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def shared():
    spec = importlib.util.spec_from_file_location('mocha_a32test_1', HERE.parent / 'triad-r7/a32test-1/card.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.shared()


def contents(lab, root):
    """The folder or None, and what lies in it: name -> SHA-256, or None for anything that is not a plain file."""
    folder = lab.desk.child(root, FOLDER)
    if folder is None:
        return None, {}
    lab.need(folder.is_dir() and not folder.is_symlink(), FOLDER + ' is not a folder')
    return folder, {p.name: sha(p.read_bytes()) if p.is_file() and not p.is_symlink() else None for p in sorted(folder.iterdir())}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('what', choices=('look', 'write'))
    ap.add_argument('--device', required=True)
    ap.add_argument('--owner-said-write', action='store_true')
    a = ap.parse_args()
    lab = shared()
    need = lab.need
    data = (HERE / NAME).read_bytes()
    need(sha(data) == json.loads((HERE / 'receipt.json').read_text())['output']['sha256'], 'the program is not the one in receipt.json')
    part = lab.desk.card(a.device)[2]['path']
    with lab.Mounted(part, readonly=True) as root:
        state, (folder, before) = lab.base.windows_state(root), contents(lab, root)
        around = lab.base.neighbours(root) if a.what == 'write' else {}
        room = os.statvfs(root)
        room = room.f_bavail * room.f_frsize
    there = {None: 'not there', sha(data): 'this version'}.get(before.get(NAME), 'another version')
    print('Windows:', {k: state[k] for k in ('registry_clean', 'hibernated')})
    print(f'C:\\{FOLDER}:', 'there' if folder else 'not there', '; the program:', there, f'; {room / (1 << 30):.1f} GiB free')
    if a.what != 'write':
        return
    need(a.owner_said_write, 'the owner has to say so first')
    need(state['registry_clean'] and not state['hibernated'], 'Windows was not shut down completely: nothing written')
    need(there != 'this version', 'already there: nothing written')
    need(room > 1 << 28, 'less than 256 MiB free: nothing written')
    with lab.Mounted(part, readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume can only be read: nothing written')
        folder, now = contents(lab, root)
        need(now == before, 'the folder changed since the check: nothing written')
        if folder is None:
            folder = root / FOLDER
            folder.mkdir()
        with (folder / NAME).open('r+b' if NAME in before else 'xb') as f:      # written out by syncfs before the unmount
            f.write(data)
            f.truncate()
    with lab.Mounted(part, readonly=True) as root:
        after, now, state = contents(lab, root)[1], lab.base.neighbours(root), lab.base.windows_state(root)
    need(after == {**before, NAME: sha(data)}, 'read back: not what was written')
    need(now == around, 'neighbours changed: ' + ', '.join(k for k in {*now, *around} if now.get(k) != around.get(k)))
    receipt = HERE / f'card-{lab.desk.now()}.json'
    receipt.write_text(json.dumps(dict(kind=f'card write: C:\\{FOLDER}, one file', consent='the owner said so', file=NAME, bytes=len(data), sha256=sha(data),
                                       replaced=before.get(NAME), other_entries_unchanged=len(before) - (NAME in before), neighbours_unchanged=len(around),
                                       windows_after={k: state[k] for k in ('registry_clean', 'hibernated')}), indent=1) + '\n')
    print('written and read back;', len(around), 'neighbours unchanged; receipt', receipt.name)


if __name__ == '__main__':
    main()

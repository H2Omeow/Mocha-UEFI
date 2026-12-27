#!/usr/bin/python3 -B
"""Put the A32 tests, NekoPlayer and FORMAT-D.cmd into C:\\A32Test on the TF card, and read the logs back (card in the computer, tablet not involved).

  card.py look  --device /dev/sdX                       read-only: is Windows shut down properly, what is in C:\\A32Test
  card.py write --device /dev/sdX --owner-said-write    make C:\\A32Test with the files below; nothing else is touched
  card.py logs  --device /dev/sdX OUT                   read-only: copy the logs into the new folder OUT

It refuses to write unless Windows was shut down completely, and never overwrites a file that is not one of its own.
FORMAT-D.cmd gets the number of partition 4 of this very card, so that it can format no other one; that number stays off the screen and
out of the receipt.
Finding the card, mounting and the comparison of the neighbours are those of ../battery-card-1/card.py; only the flush before the unmount
is its own: os.sync() there waits for every disk of the computer, which took minutes on 2026-12-27.
"""
import argparse
import ctypes
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import zipfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
FOLDER = 'A32Test'
BUILT = ROOT / 'build/windows-triad-r7/a32test-1'
FILES = {'a32fp.exe': (BUILT / 'a32fp.exe', '07755ae0df23aace0aea85985b9d7d4aa2eb58cf7834a4278af72617eb1f694a'),
         'RUN-A32.cmd': (HERE / 'RUN-A32.cmd', None),
         'FORMAT-D.cmd': (HERE / 'FORMAT-D.cmd', None)}
DOWNLOADS = Path.home() / '下载'                                          # from the owner, 2026-12-27 02:05, unpacked as they are
ZIPS = {'arm32-tests_1.zip': '3c83cfa62df842caefc54022d9124455290ec3b83cba3f22cd389ff5e142a38d',
        'NekoPlayer-v2.0.0-windows-arm-test_1.zip': 'ee61dfb15e50f99fbb10f842ce14d8ce41ffc9c00fb54dcfb2fc3a03f42bb1ea'}
DATA = dict(Offset=17178820608, Size=45355106304, Name='Data')           # partition 4, made by ../card-data-1/partition.py
LOGS = ('arm32-tests/a32test.log', 'arm32-tests/dart.log', 'a32fp.log', 'INFO.TXT')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def shared():
    spec = importlib.util.spec_from_file_location('mocha_battery_card_1', TRIAD / 'battery-card-1/card.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class Mounted(module.desk.Mounted):
        def __exit__(self, *exc):
            point = os.open(self.point, os.O_RDONLY)
            try:
                flushed = ctypes.CDLL(None, use_errno=True).syncfs(point) == 0
            finally:
                os.close(point)
            for _ in range(60):                                 # the desktop looks into a new volume for a moment
                r = subprocess.run(['udisksctl', 'unmount', '-b', self.part, '--no-user-interaction'], capture_output=True, text=True)
                if not r.returncode:
                    break
                time.sleep(.5)
            if r.returncode or not flushed:
                print('WARNING: do not pull the card, it is not written out: ' + (r.stderr or r.stdout).strip(), file=sys.stderr)
            return False
    module.Mounted = Mounted
    return module


def data_partition(device):
    """The number (GUID) of the data partition; Windows uses the same one for the name of the volume."""
    spec = importlib.util.spec_from_file_location('mocha_card_data_1', TRIAD / 'card-data-1/partition.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    p = module.table(device).get(4) or {}
    module.desk.need({k: p.get(k) for k in DATA} == DATA, 'partition 4 is not the data partition')
    return p['UUID'].lower()


def unpacked():
    out = {}
    for name, pin in ZIPS.items():
        data = (DOWNLOADS / name).read_bytes()
        if sha(data) != pin:
            raise SystemExit(f'{name} is not the file that was looked at')
        with zipfile.ZipFile(DOWNLOADS / name) as z:
            for i in z.infolist():
                parts = i.filename.split('/')
                if i.is_dir():
                    continue
                if '..' in parts or '' in parts or set(i.filename) & set('\\:*?"<>|'):
                    raise SystemExit('unsafe name in ' + name)
                out[i.filename] = z.read(i)
    return out


def contents(lab, root):
    folder = lab.desk.child(root, FOLDER)
    if folder is None:
        return None, {}
    lab.need(folder.is_dir() and not folder.is_symlink(), f'{FOLDER} is not a folder')
    return folder, {p.relative_to(folder).as_posix(): sha(p.read_bytes()) for p in sorted(folder.rglob('*')) if p.is_file()}


def main(lab=None, guid=data_partition):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('what', choices=('look', 'write', 'logs'))
    ap.add_argument('out', nargs='?', type=Path)
    ap.add_argument('--device', required=True)
    ap.add_argument('--owner-said-write', action='store_true')
    a = ap.parse_args()
    lab = lab or shared()
    need = lab.need
    pack = {name: path.read_bytes() for name, (path, _) in FILES.items()}
    for name, (_, pin) in FILES.items():
        need(pin is None or sha(pack[name]) == pin, f'{name} is not the file that was tested')
    pack['FORMAT-D.cmd'] = pack['FORMAT-D.cmd'].replace(b'@GUID@', guid(a.device).encode())
    need(b'@' not in pack['FORMAT-D.cmd'].replace(b'@echo off', b'', 1), 'FORMAT-D.cmd is not filled in')
    pack.update(unpacked())
    part = lab.desk.card(a.device)[2]['path']
    with lab.Mounted(part, readonly=True) as root:
        state, (folder, before) = lab.base.windows_state(root), contents(lab, root)
        around = lab.base.neighbours(root) if a.what == 'write' else {}
        if a.what == 'logs':
            need(a.out is not None and folder is not None, 'where to, or nothing there')
            a.out.mkdir(parents=True)
            for name in LOGS:
                if (p := folder / name).is_file():
                    (a.out / p.name).write_bytes(p.read_bytes())
    print('Windows:', {k: state[k] for k in ('registry_clean', 'hibernated')})
    print(f'C:\\{FOLDER}:', f'{len(before)} files' if folder else 'not there')
    if a.what != 'write':
        return
    need(a.owner_said_write, 'the owner has to say so first')
    need(state['registry_clean'] and not state['hibernated'], 'Windows was not shut down completely: nothing written')
    with lab.Mounted(part, readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume can only be read: nothing written')
        need(contents(lab, root)[1] == before, 'the folder changed since the check: nothing written')
        room = os.statvfs(root)
        need(room.f_bavail * room.f_frsize > 1 << 30, 'less than 1 GiB free: nothing written')
        folder = folder and lab.desk.child(root, FOLDER)
        if folder is None:
            folder = root / FOLDER
            folder.mkdir()
        for name, data in pack.items():
            p = folder / name
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open('r+b' if p.exists() else 'xb') as f:        # written out by syncfs before the unmount
                f.write(data)
                f.truncate()
    with lab.Mounted(part, readonly=True) as root:
        after, now, state = contents(lab, root)[1], lab.base.neighbours(root), lab.base.windows_state(root)
    need(after == {**before, **{n: sha(d) for n, d in pack.items()}}, 'read back: not what was written')
    need(now == around, 'neighbours changed: ' + ', '.join(k for k in {*now, *around} if now.get(k) != around.get(k)))
    receipt = TRIAD / f'{lab.desk.now()}-card-a32test-1.json'
    receipt.write_text(json.dumps(dict(kind=f'card write: C:\\{FOLDER}, {len(pack)} files', consent='the owner said so', zips=ZIPS, before=before, after=after,
                                       neighbours_unchanged=len(around), windows_after={k: state[k] for k in ('registry_clean', 'hibernated')}), indent=1) + '\n')
    print('written and read back;', len(around), 'neighbours unchanged; receipt', receipt.name)


if __name__ == '__main__':
    main()

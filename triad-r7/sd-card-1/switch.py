#!/usr/bin/python3 -B
"""Put four files to double-click on the TF card, C:\\MochaSd\\SPEED-0.cmd to SPEED-3.cmd, or take them away. Each has the content of
SPEED.cmd and sets the speed level of the new TF card driver (card.py) for the next start of Windows. The card is in the computer.

  switch.py check   --device /dev/sdX                          read-only: everything that write does before it writes
  switch.py write   --device /dev/sdX --owner-said-add
  switch.py remove  --device /dev/sdX --owner-said-remove      a level that was set in the registry stays

Only new files; the registry and every other file stay as they are. Nothing is written unless Windows was shut down completely, the new
driver is on the card, and there is nothing else in the folder. After writing: real unmount, read-only mount, read back, neighbours compared.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('mocha_sd_card_1', HERE / 'card.py')
card = importlib.util.module_from_spec(spec)
spec.loader.exec_module(card)
gpu, base, desk, need, sha_file, Mounted, TRIAD, ROOT = card.gpu, card.base, card.desk, card.need, card.sha_file, card.Mounted, card.TRIAD, card.ROOT
FOLDER, SCRIPT, NAMES = ('MochaSd',), HERE / 'SPEED.cmd', [f'SPEED-{i}.cmd' for i in range(4)]
# what the shared functions list as ours, and leave out when they compare the neighbours
gpu.PLACES, gpu.TEST = [(FOLDER, n) for n in NAMES], FOLDER


def content():
    data = SCRIPT.read_bytes()
    need(data.isascii() and data.count(b'\n') == data.count(b'\r\n'), 'SPEED.cmd: plain text with Windows line ends')
    return data


def see(root):
    """The driver file is a neighbour here; it is looked at on its own."""
    driver, folder = gpu.find(root, gpu.DRIVERS, card.NAME), gpu.find(root, FOLDER)
    return dict(windows=base.windows_state(root), driver_sha256=sha_file(driver), service=card.service(root), files=gpu.present(root),
                folder=sorted(p.name for p in folder.iterdir()) if folder else None, free_bytes=shutil.disk_usage(root).free)


def change(device, remove=False, only_check=False):
    data = content()
    disk, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        before, around = see(root), gpu.neighbours(root)
        need(before['windows']['registry_clean'] and not before['windows']['hibernated'], 'Windows was not shut down completely; nothing written')
        need(remove or before['driver_sha256'] == card.sha(card.new_driver()), 'the new driver is not on the card; nothing written')
        need(set(before['folder'] or []) <= set(NAMES), f'strange files in {FOLDER[0]}: {before["folder"]}; nothing written')
        need(all(data.startswith(gpu.find(root, FOLDER, n).read_bytes().rstrip(b'\0')) for n in before['folder'] or []), 'a file with another content is there; nothing written')
        need(before['folder'] is not None if remove else set(before['folder'] or []) != set(NAMES), 'nothing to do')
        need(before['free_bytes'] > 64 << 20, 'less than 64 MiB free; nothing written')
        shell = bool(gpu.find(root, ('Windows', 'System32', 'WindowsPowerShell', 'v1.0'), 'powershell.exe'))
    if only_check:
        print('ready:', len(data), 'bytes four times |', len(around), 'neighbours | PowerShell, to ask for administrator rights:', shell, '|', json.dumps(before['service']))
        return
    with Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        need(see(root)['folder'] == before['folder'], 'the card changed since the check; nothing written')
        folder = gpu.find(root, FOLDER)
        if remove:
            for n in before['folder']:
                gpu.find(root, FOLDER, n).unlink()
            folder.rmdir()
        else:
            if not folder:
                folder = root / FOLDER[0]
                folder.mkdir()
            for n in NAMES:
                gpu.put(gpu.find(root, FOLDER, n) or folder / n, data)
    with Mounted(part['path'], readonly=True) as root:
        after, around_after = see(root), gpu.neighbours(root)
        need(after['folder'] is None if remove else all(gpu.find(root, FOLDER, n).read_bytes() == data for n in NAMES), 'READ BACK DIFFERS')
    changed = sorted(k for k in set(around) | set(around_after) if around.get(k) != around_after.get(k))
    need(not changed and before['windows'] == after['windows'] and before['driver_sha256'] == after['driver_sha256'], f'{len(changed)} neighbouring files changed: {changed[:8]}')
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-sd-speed-1-switch{'-remove' if remove else ''}.json"
    with open(receipt, 'x') as f:
        f.write(json.dumps(dict(
            kind='card write, host side; the owner said: ' + ('remove' if remove else '加上 (four files that switch the speed level)'), time=stamp,
            device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
            method='new files, fsync, real unmount, read-only mount, read back byte by byte', before=before, after=after, neighbours_unchanged=len(around),
            undo='switch.py remove', not_changed='registry, every driver, driver store, certificate stores, INF, CAT, boot configuration, ESP, D:',
            tested='SPEED.cmd in Wine on the computer only', switch_py_sha256=sha_file(__file__), shared_card_py_sha256=[sha_file(m.__file__) for m in (card, gpu, base, desk)],
            board='not contacted'), indent=1, ensure_ascii=False) + '\n')
    print('OK:', os.path.relpath(receipt, ROOT), sha_file(receipt))
    print(f"  {FOLDER[0]}: {after['folder']}; {len(around)} neighbours unchanged; registry clean: {after['windows']['registry_clean']}")


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    for cmd, flag in (('check', None), ('write', '--owner-said-add'), ('remove', '--owner-said-remove')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        if flag:
            p.add_argument(flag, dest='said', action='store_true', required=True)
    a = cli.parse_args()
    change(a.device, a.cmd == 'remove', a.cmd == 'check')


if __name__ == '__main__':
    main()

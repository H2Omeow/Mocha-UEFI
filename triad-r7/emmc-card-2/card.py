#!/usr/bin/python3 -B
"""Put the second driver for the internal storage (../emmc-2, signed by sign.py) on the TF card, or the first one back (../emmc-1, on the card since
2026-12-27 19:55 by ../emmc-card-1). The card is in the computer; the tablet is not involved.

  card.py look    --device /dev/sdX                                  read-only: what is on the card now
  card.py check   --device /dev/sdX                                  read-only: everything that swap does before it writes
  card.py swap    --device /dev/sdX --owner-said-sign-and-write      the second driver
  card.py restore --device /dev/sdX --owner-said-restore             the first driver
          [--after-forced-off [--repair-file-system]]                see below

One file changes: SdhciEmmc.sys in System32\\drivers. Service, device, ACPI table and test program are those of ../emmc-card-1 and stay as they are, so the
device stays switched on if it is. To take everything off the card: restore, then ../emmc-card-1/card.py remove.
Nothing is written unless Windows was shut down completely and the file on the card is one of the two drivers, or a write from one to the other that broke off.
After writing: real unmount, read-only mount, read back, registry and neighbours compared.
If Windows had to be stopped by force, its registry is not clean: restore --after-forced-off works all the same, because it does not touch the registry.
If this computer refuses to write because the volume is marked dirty, --repair-file-system lets udisks run ntfsfix first; that drops the unfinished log of
the file system, so it needs the owner's word too.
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
TRIAD, ROOT = HERE.parent, HERE.parents[1]
spec = importlib.util.spec_from_file_location('mocha_gpu_card_1', TRIAD / 'gpu-card-1/card.py')
gpu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gpu)
base, desk, need, sha_file, Mounted = gpu.base, gpu.desk, gpu.need, gpu.sha_file, gpu.Mounted

NAME, DRIVER = 'SdhciEmmc.sys', TRIAD / 'emmc-2'
RECEIPTS = {'first': TRIAD / 'emmc-card-1/sign-receipt.json', 'second': HERE / 'sign-receipt.json'}
FIRST = 'fd58a51a0f3d384817c90b9996b34adad93523977440111b5cc6afd9f0c9a546'
sha = lambda data: base.sha256(data).hexdigest()
gpu.PLACES = [(gpu.DRIVERS, NAME)]          # gpu.present and gpu.neighbours take the file from here
hive = lambda root: gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes()


def signed(which):
    path = RECEIPTS[which]
    need(path.exists(), 'the second driver is not signed yet')
    d = json.loads(path.read_text())
    data, d = (ROOT / d['directory'] / NAME).read_bytes(), d['drivers'][NAME]
    need(sha(data) == d['sha256'] and d['everything_else_unchanged'], f'the signed {which} driver is not that of its receipt')
    return data, d


def drivers():
    """The first one and the second one, signed."""
    first, _ = signed('first')
    need(sha(first) == FIRST, 'the first driver is another one')
    second, d = signed('second')
    built, checks = (json.loads((DRIVER / n).read_text()) for n in ('receipt.json', 'checks.json'))
    need(d['unsigned_sha256'] == built['files'][NAME]['sha256'] == checks['files_sha256'][NAME], 'the signed driver is not the checked one')
    return first, second


def on_card(root):
    p = gpu.find(root, *gpu.PLACES[0])
    need(p and p.stat().st_nlink == 1, 'the driver is not on the card, or it has a second name; first ../emmc-card-1/card.py install')
    return p


def between(now, old, new):
    """The old driver, the new one, or a write from one to the other that broke off."""
    size = max(len(old), len(new))
    return len(now) <= size and all(n in (a, b) or any(x.startswith(n.rstrip(b'\0')) for x in (a, b))
                                    for n, a, b in zip(*(gpu.blocks(x, size) for x in (now, old, new))))


def see(root):
    return dict(windows=base.windows_state(root), files=gpu.present(root), free_bytes=shutil.disk_usage(root).free)


def look(device):
    _, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root: print(json.dumps(see(root), indent=1))


def change(device, back=False, forced_off=False, repair=False, only_check=False):
    need(back or only_check, 'the second driver is replaced by the third one, see ../emmc-card-3; nothing written')
    need(back or not (forced_off or repair), '--after-forced-off is only for restore')
    need(not repair or forced_off, 'the file system is repaired only after a forced power-off')
    first, second = drivers()
    data = first if back else second
    disk, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        before, content = see(root), on_card(root).read_bytes()
        around, registry, state = gpu.neighbours(root), sha(hive(root)), before['windows']
        need(not state['hibernated'], 'Windows is hibernated on this card; nothing written')
        need(forced_off or state['registry_clean'], 'Windows was not shut down completely; nothing written')
        need(before['free_bytes'] > 64 << 20, 'less than 64 MiB free; nothing written')
        need(between(content, first, second), 'the driver on the card is neither the first nor the second one; nothing written')
    if only_check:
        print('ready:', len(content), 'bytes', sha(content)[:16], '->', len(data), 'bytes', sha(data)[:16], '|', len(around), 'neighbours')
        return
    need(content != data, 'it is on the card already; nothing written')
    if repair: gpu.repair_file_system(part['path'])
    with Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        path = on_card(root)
        if forced_off: around, registry = gpu.neighbours(root), sha(hive(root))        # Linux has just finished what the log of the file system had left open
        need(path.read_bytes() == content and sha(hive(root)) == registry, 'the card changed since the check; nothing written')
        gpu.put(path, data)
    with Mounted(part['path'], readonly=True) as root:
        after, around_after = see(root), gpu.neighbours(root)
        need(on_card(root).read_bytes() == data, 'READ BACK DIFFERS: ' + NAME)
        need(sha(hive(root)) == registry, 'READ BACK DIFFERS: the registry')
    changed = sorted(k for k in set(around) | set(around_after) if around.get(k) != around_after.get(k))
    need(not changed, f'{len(changed)} neighbouring files changed: {changed[:8]}')
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-emmc-2{'-restore' if back else ''}.json"
    with open(receipt, 'x') as f:
        f.write(json.dumps(dict(
            kind='card write, host side; the owner said: ' + ('restore' if back else '签名并写卡'), time=stamp,
            device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
            method='overwritten in place, fsync, real unmount, read-only mount, read back byte by byte', after_a_forced_power_off=forced_off,
            file_system_repaired=bool(repair), before=before, after=after, system_hive_unchanged=registry, neighbours_unchanged=len(around),
            sign_receipt_sha256=sha_file(RECEIPTS['second']), driver_receipt_sha256=sha_file(DRIVER / 'receipt.json'), checks_sha256=sha_file(DRIVER / 'checks.json'),
            undo='card.py restore', not_changed='registry, ACPI table, test program, every other driver, certificate stores, driver store, boot configuration, ESP, D:',
            card_py_sha256=sha_file(__file__), shared_card_py_sha256=[sha_file(m.__file__) for m in (gpu, base, desk)], board='not contacted'), indent=1, ensure_ascii=False) + '\n')
    print('OK:', os.path.relpath(receipt, ROOT), sha_file(receipt))
    print(f"  {NAME}: {len(data)} bytes {sha(data)[:16]}; registry and {len(around)} neighbours unchanged; registry clean: {after['windows']['registry_clean']}")


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    for cmd, flag in (('look', None), ('check', None), ('swap', '--owner-said-sign-and-write'), ('restore', '--owner-said-restore')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        if flag: p.add_argument(flag, dest='said', action='store_true', required=True)
        if cmd == 'restore':
            p.add_argument('--after-forced-off', action='store_true')
            p.add_argument('--repair-file-system', action='store_true')
    a = cli.parse_args()
    if a.cmd == 'look': look(a.device)
    else: change(a.device, a.cmd == 'restore', getattr(a, 'after_forced_off', False), getattr(a, 'repair_file_system', False), a.cmd == 'check')


if __name__ == '__main__':
    main()

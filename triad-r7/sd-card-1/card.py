#!/usr/bin/python3 -B
"""Put the new driver of the TF card's host (../sd-speed-1, signed by sign.py) on the card, or the old one back. The card is in the
computer; the tablet is not involved.

  card.py look    --device /dev/sdX                               read-only: what is on the card now
  card.py check   --device /dev/sdX                               read-only: everything that write does before it writes
  card.py write   --device /dev/sdX --owner-said-write            copies the old driver to this computer, then swaps it
  card.py results --device /dev/sdX                               read-only: after a test, what the driver has written into the log
  card.py restore --device /dev/sdX --owner-said-restore          the old driver again
          [--after-forced-off [--repair-file-system]]             see below

One file changes: mochasd3.sys in System32\\drivers, from where Windows loads it when it starts. The driver store has copies of its own; they
stay, so the old driver is still on the card as well. Windows starts from this card with this driver, so the way back is the computer: the
old driver and its package are copied to build/windows-triad-r7/card-sd-1/before, read back and compared before anything is written. The
registry is not touched. Without the value "Speed" in the key of the service the new driver transfers as before; write refuses while there
is such a value.

Nothing is written unless Windows was shut down completely and the file on the card is the old driver, the new one, or a write between the
two that broke off. After writing: real unmount, read-only mount, read back, registry and neighbours compared.
If Windows hung and had to be stopped by force, its registry is not clean. restore --after-forced-off works all the same, because it does not
touch the registry. If this computer refuses to write because the volume is marked dirty, --repair-file-system lets udisks run ntfsfix
first; that drops the unfinished log of the file system, so it needs the owner's word too.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
spec = importlib.util.spec_from_file_location('mocha_gpu_card_1', TRIAD / 'gpu-card-1/card.py')
gpu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gpu)
base, desk, need, sha_file, Mounted = gpu.base, gpu.desk, gpu.need, gpu.sha_file, gpu.Mounted

NAME, DRIVER, SIGN_RECEIPT = 'mochasd3.sys', TRIAD / 'sd-speed-1', HERE / 'sign-receipt.json'
WORK = ROOT / 'build/windows-triad-r7/card-sd-1'
BEFORE = WORK / 'before'
STORE = ('Windows', 'System32', 'DriverStore', 'FileRepository')
# the package 0.2.1.0, which has been on the card since 2026-11; see ../sd-reset-fix/README.md
OLD = {'mochasd3.sys': '444cae0c9959272999ef6ba8e8fdac1081118cf1fb7f265643d8c6a7ec65f1fe'}
KNOWN = ROOT / 'build/windows-triad-r7/sd-reset-fix-1/card'
sha = lambda data: base.sha256(data).hexdigest()


def new_driver():
    signed, receipt, checks = (json.loads(p.read_text()) for p in (SIGN_RECEIPT, DRIVER / 'receipt.json', DRIVER / 'check.json'))
    d = signed['drivers'][NAME]
    data = (ROOT / signed['directory'] / NAME).read_bytes()
    need(sha(data) == d['sha256'] and d['everything_else_unchanged'] and d['unsigned_sha256'] == receipt['sha256'] == checks['driver_sha256'],
         'the signed driver is not the checked one')
    return data


def package(root):
    """The folder in the driver store with the old driver, 0.2.1.0. There is one with an older version, 0.2.0.2, too."""
    hits = [p for p in gpu.find(root, STORE).iterdir() if p.name.casefold().startswith('mochasd3.inf_') and sha_file(desk.child(p, NAME)) == OLD[NAME]]
    need(len(hits) == 1, f'{len(hits)} packages with the old driver in the driver store, not one')
    return hits[0]


# gpu.present and gpu.neighbours take the file from here; the folders in the driver store count as neighbours
gpu.PLACES = [(gpu.DRIVERS, NAME)]


def driver_file(root):
    p = gpu.find(root, *gpu.PLACES[0])
    need(p and p.stat().st_nlink == 1, 'the driver is missing, or it has a second name')
    return p


def service(root):
    """What the registry says about the driver, or None when it is not clean."""
    tmp, copy = gpu.private_copy(root)
    with tmp:
        if not desk.hive_header(copy.read_bytes())['clean']:
            return None
        hive = gpu.open_hive(copy)
        out = {}
        for cs in desk.control_sets(hive)[1]:
            values = gpu.values_of(hive, gpu.walk(hive, cs, 'Services', 'mochasd3'))
            number = lambda n: int.from_bytes(values[n][1], 'little') if n in values else None
            out[cs] = dict(start=number('Start'), boot_flags=number('BootFlags'), speed=number('Speed'),
                           image=values['ImagePath'][1].decode('utf-16-le').rstrip('\0') if 'ImagePath' in values else None)
        return out


def ours(now, old, new):
    """The old driver, the new one, or a write from one to the other that broke off."""
    size = max(len(old), len(new))
    return len(now) <= size and all(n in (a, b) or any(x.startswith(n.rstrip(b'\0')) for x in (a, b))
                                    for n, a, b in zip(*(gpu.blocks(x, size) for x in (now, old, new))))


def see(root):
    driver_file(root)
    return dict(windows=base.windows_state(root), files=gpu.present(root), old_driver_in_the_store=package(root).name,
                service=service(root), free_bytes=shutil.disk_usage(root).free)


def look(device):
    _, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        print(json.dumps(see(root), indent=1))


def results(device):
    """The System log goes to this computer (private), and what the driver has written into it is shown."""
    _, _, part = desk.card(device)
    out = WORK / f'read-{desk.now()}'
    out.mkdir(mode=0o700, parents=True)
    with Mounted(part['path'], readonly=True) as root:
        seen = see(root)
        log = gpu.find(root, ('Windows', 'System32', 'winevt', 'Logs'), 'System.evtx').read_bytes()
    with open(os.open(out / 'System.evtx', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
        f.write(log)
    print(json.dumps(seen, indent=1), '\ncopy in', os.path.relpath(out, ROOT), flush=True)
    subprocess.run([sys.executable, '-B', str(DRIVER / 'log.py'), str(out / 'System.evtx')], check=False)


def back_up(root):
    """The old driver with its installation file and catalogue; copied once, compared every time."""
    folder = package(root)
    names = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file() and not p.name.casefold().endswith('.pnf')}
    if BEFORE.exists():
        need(all((BEFORE / name).read_bytes() == data for name, data in names.items()), 'the copy of the old driver on this computer')
    else:
        need(sha_file(driver_file(root)) == OLD[NAME], 'the driver on the card is not the known one, so there is nothing to go back to; nothing written')
        WORK.mkdir(mode=0o700, parents=True, exist_ok=True)
        BEFORE.mkdir(mode=0o700)
        for name, data in names.items():
            with open(os.open(BEFORE / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        os.sync()
    out = {p.name: sha_file(p) for p in sorted(BEFORE.iterdir())}
    need(old_driver() and set(out) == set(names), 'the copy on this computer is not complete; nothing written')
    return out


def old_driver():
    data = next(p for p in BEFORE.iterdir() if p.name.casefold() == NAME).read_bytes()
    need(sha(data) == OLD[NAME], 'the copy of the old driver on this computer changed; nothing written')
    need(data == next(p for p in KNOWN.iterdir() if p.name.casefold() == NAME).read_bytes(), 'the two copies of the old driver differ')
    return data


def change(device, back=False, forced_off=False, repair=False, only_check=False):
    need(back or not (forced_off or repair), '--after-forced-off is only for restore')
    need(not repair or forced_off, 'the file system is repaired only after a forced power-off')
    new = new_driver()
    disk, _, part = desk.card(device)
    hive = lambda root: gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes()
    with Mounted(part['path'], readonly=True) as root:
        before = see(root)
        around, registry = gpu.neighbours(root), sha(hive(root))
        state = before['windows']
        need(not state['hibernated'], 'Windows is hibernated on this card; nothing written')
        need(forced_off or state['registry_clean'], 'Windows was not shut down completely; nothing written')
        need(before['free_bytes'] > 64 << 20, 'less than 64 MiB free; nothing written')
        if not back:
            need(all(x['start'] in (0, 3) and x['image'].casefold().endswith('system32\\drivers\\' + NAME) for x in before['service'].values()),
                 f'the service is not as expected: {before["service"]}')
            need(not any(x['speed'] for x in before['service'].values()), 'the registry has a value "Speed"; the first start is to be without; nothing written')
        content = driver_file(root).read_bytes()
        copies = None
        if only_check:
            old = next(p for p in KNOWN.iterdir() if p.name.casefold() == NAME).read_bytes()
        else:
            copies = back_up(root) if not back else {p.name: sha_file(p) for p in sorted(BEFORE.iterdir())}
            old = old_driver()
        need(ours(content, old, new), 'the driver on the card is neither the old one nor the new one; nothing written')
    data = old if back else new
    if only_check:
        print('ready:', len(content), 'bytes', sha(content)[:16], '->', len(data), 'bytes', sha(data)[:16], '|', len(around), 'neighbours |', json.dumps(before['service']))
        return
    need(content != data, 'it is on the card already; nothing written')
    if repair:
        gpu.repair_file_system(part['path'])
    with Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        path = driver_file(root)
        if forced_off:                                   # Linux has just finished what the log of the file system had left open
            around, registry = gpu.neighbours(root), sha(hive(root))
        need(path.read_bytes() == content and sha(hive(root)) == registry, 'the card changed since the check; nothing written')
        gpu.put(path, data)
    with Mounted(part['path'], readonly=True) as root:
        after = see(root)
        around_after = gpu.neighbours(root)
        need(driver_file(root).read_bytes() == data, 'READ BACK DIFFERS: ' + NAME)
        need(sha(hive(root)) == registry, 'READ BACK DIFFERS: the registry')
    changed = sorted(k for k in set(around) | set(around_after) if around.get(k) != around_after.get(k))
    need(not changed, f'{len(changed)} neighbouring files changed: {changed[:8]}')
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-sd-speed-1{'-restore' if back else ''}.json"
    with open(receipt, 'x') as f:
        f.write(json.dumps(dict(
            kind='card write, host side; the owner said: ' + ('restore' if back else '现在开始写入驱动吧把旧驱动备份一份，以防万一'), time=stamp,
            device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
            method='overwritten in place, fsync, real unmount, read-only mount, read back byte by byte',
            after_a_forced_power_off=forced_off, file_system_repaired=bool(repair), before=before, after=after, system_hive_unchanged=registry,
            neighbours_unchanged=len(around), copies_of_the_old_files=dict(folder=os.path.relpath(BEFORE, ROOT) + ' (this computer only)', sha256=copies),
            sign_receipt_sha256=sha_file(SIGN_RECEIPT), driver_receipt_sha256=sha_file(DRIVER / 'receipt.json'), check_sha256=sha_file(DRIVER / 'check.json'),
            undo='card.py restore', faster_transfers='off: there is no value "Speed" in the registry',
            not_changed='registry, driver store, every other driver, certificate stores, INF, CAT, boot configuration, ESP, D:',
            known='Device Manager keeps the old version number. The new file is in no catalogue; it carries its own signature, as the old one did.',
            tested='on the computer only; this driver has never run in any Windows before this write',
            card_py_sha256=sha_file(__file__), shared_card_py_sha256=[sha_file(m.__file__) for m in (gpu, base, desk)],
            board='not contacted'), indent=1, ensure_ascii=False) + '\n')
    print('OK:', os.path.relpath(receipt, ROOT), sha_file(receipt))
    for name, x in after['files'].items():
        print(f"  {name}: {x['bytes']} bytes {x['sha256'][:16]}")
    print(f"  registry unchanged; {len(around)} neighbours unchanged; registry clean: {after['windows']['registry_clean']}; old files in {os.path.relpath(BEFORE, ROOT)}")


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    for cmd, flag in (('look', None), ('check', None), ('write', '--owner-said-write'), ('results', None), ('restore', '--owner-said-restore')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        if flag:
            p.add_argument(flag, dest='said', action='store_true', required=True)
        if cmd == 'restore':
            p.add_argument('--after-forced-off', action='store_true')
            p.add_argument('--repair-file-system', action='store_true')
    a = cli.parse_args()
    if a.cmd in ('look', 'results'):
        (look if a.cmd == 'look' else results)(a.device)
    else:
        change(a.device, a.cmd == 'restore', getattr(a, 'after_forced_off', False), getattr(a, 'repair_file_system', False), a.cmd == 'check')


if __name__ == '__main__':
    main()

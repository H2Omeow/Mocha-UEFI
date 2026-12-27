#!/usr/bin/python3 -B
"""Put the signed touch driver with the plug (../usb-otg-1) and the ACPI table of the USB port on the TF card (card in the computer, tablet not involved).

  card.py look    --device /dev/sdX                              read-only: what is on the card now
  card.py check   --device /dev/sdX                              read-only: everything that swap does before it writes
  card.py swap    --device /dev/sdX --owner-said-sign-and-write  signed file of ../battery-card-1 -> new signed file, and the table
  card.py restore --device /dev/sdX --owner-said-restore         new signed file -> that of ../battery-card-1, and the table away
          [--after-forced-off [--repair-file-system]]            see below
What the driver has written down after a test: ../usb-otg-1/notes.py --device /dev/sdX

Two things change. MochaTouchVhf.sys is overwritten in place under both of its names, as ../battery-card-1/card.py did it (System32\\drivers and the
package 0.2.1.0 in the driver store). acpitabl.dat in System32 gets the table USB1.aml: the boot loader of Windows adds it to the ACPI tables of the
firmware because test signing is on. With it Windows finds the USB port and takes its own drivers for it. A table of ../emmc-1 in the same file
stays (../emmc-card-1/tables.py). The registry is not touched.
Nothing is written unless both have the expected content, Windows was shut down completely, and the files are those which
../usb-otg-1/checks.json is about. Those checks ran on the computer only: neither has been in a Windows before.
The way back also has to work when Windows could only be stopped by holding the power key: --after-forced-off and --repair-file-system are for
restore only and do the same as in ../battery-card-1/card.py.
If a write breaks off, the same command goes on where it stopped, and the other one takes it back. After writing: real unmount, read-only mount,
read back, and the neighbours are compared too. WLAN, graphics and display drivers, registry, certificates, INF, CAT, boot configuration, the ESP
and D: are not touched.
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


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


battery = load('mocha_battery_card_1', TRIAD / 'battery-card-1/card.py')
tables = load('mocha_acpi_tables', TRIAD / 'emmc-card-1/tables.py')
base, desk, need, sha_file, short, Mounted, NAME = battery.base, battery.desk, battery.need, battery.sha_file, battery.short, battery.Mounted, battery.NAME

SIGN_RECEIPT, DRIVER = HERE / 'sign-receipt.json', TRIAD / 'usb-otg-1'
CHECKS, BUILT = DRIVER / 'checks.json', ROOT / 'build/windows-triad-r7/usb-otg-1'
BEFORE = ROOT / 'build/windows-triad-r7/card-usb-1/before'
OLD = '8c3d5bc85ae51a7b1fc3086d36acd341c88825912c00fd3e069a29288485d913'       # signed file of ../battery-card-1: battery and keys work on the tablet
AML, TABLE = 'USB1.aml', 'acpitabl.dat'
WHERE = '/'.join((*base.S32, TABLE))


def the_table():
    """The checked table."""
    data, receipt, checks = (BUILT / AML).read_bytes(), json.loads((DRIVER / 'receipt.json').read_text()), json.loads(CHECKS.read_text())
    need(base.sha256(data).hexdigest() == receipt['files'][AML]['sha256'] == checks['files_sha256'][AML], 'the ACPI table is not the checked one; nothing written')
    need(tables.of(data) == b'MOCHUSB1', 'the ACPI table has another name; nothing written')
    return data


def signed_release():
    battery.SIGN_RECEIPT, battery.CHECKS = SIGN_RECEIPT, CHECKS
    return battery.signed_release()


def on_card(root):
    p = desk.child(desk.resolve(root, *base.S32), TABLE)
    return p.read_bytes() if p else b''


def put(root, data):
    """The table file: new, longer, shorter, or away."""
    folder = desk.resolve(root, *base.S32)
    p = desk.child(folder, TABLE) or folder / TABLE
    if not data:
        p.unlink(missing_ok=True)
        return
    with open(p, 'r+b' if p.exists() else 'xb') as f:
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())


def neighbours(root):
    """As in ../battery-card-1, and the names in System32: a new file there would be ours."""
    out = dict(base.neighbours(root))
    for p in sorted(desk.resolve(root, *base.S32).iterdir()):
        if p.name.casefold() != TABLE: out.setdefault('name: ' + p.relative_to(root).as_posix(), p.stat().st_size if p.is_file() else 'folder')
    return {k: v for k, v in out.items() if not k.casefold().endswith('/' + TABLE)}


def names(data): return [n.decode() for n in tables.split(data)]


def half_written(path):
    """An earlier write of this script broke off: every sector is that of the old or of the new file."""
    if not (BEFORE / 'writing.json').exists() or not (BEFORE / NAME).exists(): return False
    now, old, new = path.read_bytes(), (BEFORE / NAME).read_bytes(), signed_release()[1]
    return len(now) in (len(old), len(new)) and all(now[i:i + 512] in (old[i:i + 512][:len(now) - i], new[i:i + 512][:len(now) - i]) for i in range(0, len(now), 512))


def keep(name, data):
    BEFORE.mkdir(mode=0o700, parents=True, exist_ok=True)
    p = BEFORE / name
    p.unlink(missing_ok=True)
    with open(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
        f.write(data)
        os.fsync(f.fileno())


def change(device, back, forced_off=False, repair=False, only_check=False):
    need(not (forced_off or repair) or back, 'only restore works after a forced power-off')
    need(not repair or forced_off, 'the file system is repaired only after a forced power-off')
    release, new, class_driver = signed_release()
    signed, mine = release['drivers'][NAME]['sha256'], the_table()
    source, target = (signed, OLD) if back else (OLD, signed)
    disk, _, part = desk.card(device)
    marker = BEFORE / 'writing.json'
    with Mounted(part['path'], readonly=True) as root:
        state, before, around, others = base.windows_state(root), base.drivers(root), neighbours(root), battery.the_rest(root)
        found = {path: sha_file(path) for path in base.paths(root, NAME)}
        for path, now in found.items():
            need(now in (source, target) or half_written(path), f'{short(root, path)} is not an expected file; nothing written')
        there = on_card(root)
        now = bytes.fromhex(json.loads(marker.read_text())['table']) if marker.exists() and not tables.whole(there) else there      # as it was before a write that broke off
        table = tables.without(now, mine) if back else tables.with_it(now, mine)
        need(set(found.values()) != {target} or there != table, 'the card already has these files; nothing written')
        imported = None if back else battery.battc(root, class_driver)
        need((state['registry_clean'] or back and forced_off) and not state['hibernated'], 'Windows was not shut down completely; nothing written')
        old = BEFORE / NAME
        if not back and not old.exists():
            keep(NAME, next(p for p, x in found.items() if x == OLD).read_bytes())
        need(sha_file(old) == OLD, 'local copy of the old ' + NAME)
    data = old.read_bytes() if back else new
    if only_check:
        print(f'ready: {sum(x != target for x in found.values())} driver files and the table file would change ({names(now) or "none"} -> {names(table) or "none"}); {len(around)} neighbours')
        return
    if not marker.exists() or tables.whole(there): keep('writing.json', json.dumps(dict(table=now.hex(), since=desk.now())).encode())
    if repair: battery.repair_file_system(part['path'])
    with Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        if back and forced_off:                                 # Linux has just finished what the log of the file system had left open
            state, around = base.windows_state(root), neighbours(root)
        need(on_card(root) == there, 'changed since the check: ' + TABLE)
        for path in base.paths(root, NAME):
            now = sha_file(path)
            need(now in (found[path], target), 'changed since the check: ' + NAME)
            if now != target: base.overwrite(path, data)        # the second name of a file with two names is done already
        if there != table: put(root, table)
    with Mounted(part['path'], readonly=True) as root:
        after, around_after, state_after = base.drivers(root), neighbours(root), base.windows_state(root)
        for path in base.paths(root, NAME):
            need(path.read_bytes() == data, f'READ BACK DIFFERS: {short(root, path)}')
        need(on_card(root) == table, 'READ BACK DIFFERS: ' + TABLE)
    need(around == around_after and state == state_after, 'a neighbouring file changed: ' + str([k for k in around if around[k] != around_after.get(k)] + sorted(set(around) ^ set(around_after))))
    need(before[NAME]['one_file_with_two_names'] == after[NAME]['one_file_with_two_names'], 'hard links changed')
    marker.unlink()
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-usb-1{'-restore' if back else ''}.json"
    result = dict(kind='card write, host side; the owner said: ' + ('restore' if back else '签名并写卡'), time=stamp, device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
                  method='driver overwritten in place, table file written whole, fsync, real unmount, read-only mount, read back byte by byte',
                  after_a_forced_power_off=bool(back and forced_off), file_system_repaired=bool(repair), before=before, after=after,
                  acpitabl_dat=dict(before=names(there) if tables.whole(there) else 'half written', after=names(table), sha256=base.sha256(table).hexdigest() if table else None, bytes=len(table)),
                  not_written=others, battc_sys=imported, windows=state, neighbours_unchanged=len(around),
                  source=dict(directory=release['directory'], archive_sha256=release['archive_sha256'], sign_receipt_sha256=sha_file(SIGN_RECEIPT), checks_sha256=sha_file(CHECKS)),
                  tested='on the computer only (triad-r7/usb-otg-1/checks.json); neither file has been in a Windows before this write',
                  local_copies_of_the_old_files=os.path.relpath(BEFORE, ROOT) + ' (this computer only, mode 600)', undo='card.py restore',
                  not_changed='WLAN, graphics and display drivers, touch package 0.2.0.0, registry, certificate stores, INF, CAT, boot configuration, ESP, D:',
                  known='Device Manager keeps the version 0.2.1.0 of the touch driver. The catalog of its package does not match the new file, which carries its own signature.',
                  card_py_sha256=sha_file(__file__), shared_card_py_sha256=[sha_file(m.__file__) for m in (battery, base, tables)], board='not contacted')
    with open(receipt, 'x') as f:
        f.write(json.dumps(result, indent=1, ensure_ascii=False) + '\n')
    print('OK:', os.path.relpath(receipt, ROOT), sha_file(receipt))
    for path, x in after[NAME].items():
        if isinstance(x, dict): print(f"  {path}: {x['bytes']} bytes {x['sha256'][:16]}")
    print(f'  {WHERE}: ' + (f'{len(table)} bytes, {names(table)}' if table else 'not there'))
    print(f'  {len(around)} neighbours unchanged; registry clean: {state_after["registry_clean"]}')


if __name__ == '__main__':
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
    if a.cmd == 'look':
        _, _, part = desk.card(a.device)
        with Mounted(part['path'], readonly=True) as root:
            data = on_card(root)
            print(json.dumps(dict(windows=base.windows_state(root), drivers=dict(base.drivers(root), **battery.the_rest(root)), acpitabl_dat=dict(bytes=len(data), tables=names(data) if tables.whole(data) else 'another content')), indent=1))
    else:
        change(a.device, a.cmd == 'restore', getattr(a, 'after_forced_off', False), getattr(a, 'repair_file_system', False), a.cmd == 'check')

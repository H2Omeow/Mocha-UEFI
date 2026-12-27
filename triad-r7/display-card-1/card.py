#!/usr/bin/python3 -B
"""Put the signed display driver (../display-modes-1) on the TF card, or take it off (card in the computer, tablet not involved).

  card.py look    --device /dev/sdX                                  read-only: what is on the card now
  card.py check   --device /dev/sdX                                  read-only: everything that install does before it writes
  card.py install --device /dev/sdX --owner-said-sign-and-write      the two files, then the registry
  card.py results --device /dev/sdX                                  read-only: after a test, what the driver has written down
  card.py remove  --device /dev/sdX --owner-said-restore             the registry as before, then the files away
          [--after-forced-off [--repair-file-system]]                see below

Only new things: mochadisp.sys and its latch mochadisp.dat in System32\\drivers, and one key, Services\\mochadisp (see plan()). Microsoft's
BasicDisplay.sys and its registry stay as they are; Windows takes it in the same start whenever this driver declines.

Nothing is written unless Windows was shut down completely and the registry is clean. The registry is edited on a copy, which may differ
from the original in exactly that key; of the hive only the blocks of 4 KiB that differ are written, the header last. If the write
breaks off, the same command goes on, and the opposite one takes back what was done. Then real unmount, read-only mount, everything is
read back and the neighbours are compared.
If Windows had to be stopped by force, its registry is not clean and must not be edited: --after-forced-off only takes mochadisp.sys away,
and then there is nothing that Windows could load. If this computer refuses to write because the volume is marked dirty,
--repair-file-system lets udisks run ntfsfix first; that drops the unfinished log of the file system, so it needs the owner's word too.
Certificates, driver store, INF, CAT, boot configuration, the other drivers, the ESP and D: are not touched.
"""
import argparse
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
spec = importlib.util.spec_from_file_location('mocha_gpu_card_1', TRIAD / 'gpu-card-1/card.py')
gpu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gpu)
base, desk, need, sha_file = gpu.base, gpu.desk, gpu.need, gpu.sha_file

DRIVER = TRIAD / 'display-modes-1'
SIGN_RECEIPT = HERE / 'sign-receipt.json'
NAME, TITLE = 'mochadisp', 'Mocha display modes'
SYS, LATCH = NAME + '.sys', NAME + '.dat'
LIBC = ctypes.CDLL(None, use_errno=True)


def files():
    """(folder, name) -> content"""
    signed, receipt, checks = (json.loads(p.read_text()) for p in (SIGN_RECEIPT, DRIVER / 'receipt.json', DRIVER / 'checks.json'))
    d = signed['drivers'][SYS]
    data = (ROOT / signed['directory'] / SYS).read_bytes()
    need(base.sha256(data).hexdigest() == d['sha256'] and d['everything_else_unchanged'] and
         d['unsigned_sha256'] == receipt['files'][SYS]['sha256'] == checks['driver'], 'the signed driver is not the checked one')
    return {(gpu.DRIVERS, SYS): data, (gpu.DRIVERS, LATCH): bytes(4096)}


def plan(control_set):
    """The kernel loads it before Microsoft's driver (group Video), and under the name that the graphics kernel lets in without a PCI or
    ACPI device; Microsoft's service, whose name is taken then, is passed over. ErrorControl 0: a failure is no reason to stop."""
    return {f'\\{control_set}\\Services\\{NAME}': {
        'DisplayName': gpu.text(TITLE), 'Type': gpu.number(1), 'Start': gpu.number(1), 'ErrorControl': gpu.number(0),
        'Group': gpu.text('Video Init'), 'ImagePath': gpu.text(f'\\SystemRoot\\System32\\drivers\\{SYS}', 2),
        'ObjectName': gpu.text('\\Driver\\BasicDisplay')}}


def register(hive, control_set):
    need(not gpu.walk(hive, control_set, 'Services', NAME), 'there is a service of this name')
    stock = gpu.walk(hive, control_set, 'Services', 'BasicDisplay')
    values = gpu.values_of(hive, stock) if stock else {}
    need(values.get('Start') == gpu.number(1) and values.get('Group') == gpu.text('Video') and 'ObjectName' not in values,
         "Microsoft's display driver is not entered as expected")       # it is what the tablet falls back to
    need(gpu.walk(hive, control_set, 'Enum', 'ROOT', 'BasicDisplay', '0000'), 'Windows does not know the display device')
    todo = plan(control_set)
    for key, values in todo.items():
        node = gpu.node_of(hive, key, create=True)
        for name, (kind, data) in values.items():
            hive.node_set_value(node, dict(key=name, t=kind, value=data))
    return todo


def unregister(hive, control_set):
    todo = plan(control_set)
    for key in todo:
        node = gpu.node_of(hive, key)
        if node:
            hive.node_delete_child(node)
    return todo


def registry(path):
    """What is there of ours. gpu.decide() asks for "driver_key": whether the driver is entered."""
    if not desk.hive_header(Path(path).read_bytes())['clean']:
        return dict(control_sets=['not clean'], **{'not clean': 'Windows was not shut down completely; it repairs its registry when it starts'})
    hive = gpu.open_hive(path)
    _, sets = desk.control_sets(hive)
    out = dict(control_sets=sets)
    for cs in sets:
        node = gpu.walk(hive, cs, 'Services', NAME)
        there = gpu.values_of(hive, node) if node else {}
        out[cs] = dict(driver_key=NAME if node else None, as_planned=there == next(iter(plan(cs).values())),
                       switched_off=there.get('Start') == gpu.number(4), record=bool(node and hive.node_get_child(node, 'Record')))
    return out


# the shared functions, for this driver
gpu.PLACES = [(gpu.DRIVERS, SYS), (gpu.DRIVERS, LATCH)]
gpu.SYS, gpu.LATCH, gpu.WORK = SYS, LATCH, ROOT / 'build/windows-triad-r7/card-display-1'
gpu.register, gpu.unregister, gpu.registry, gpu.ours_alone = register, unregister, registry, lambda key: True


class Mounted(gpu.Mounted):
    def __exit__(self, *exc):
        """Writes out this volume only: os.sync() waits for every disk of the computer. The desktop looks into a new volume for a moment."""
        folder = os.open(self.point, os.O_RDONLY | os.O_DIRECTORY)
        flushed = not LIBC.syncfs(folder)
        os.close(folder)
        for _ in range(60):
            r = subprocess.run(['udisksctl', 'unmount', '-b', self.part, '--no-user-interaction'], capture_output=True, text=True)
            if not r.returncode:
                break
            time.sleep(.5)
        if r.returncode or not flushed:
            print('WARNING: do not pull the card, it is not written out: ' + (r.stderr or r.stdout).strip(), file=sys.stderr)
        return False


def look(device):
    _, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        tmp, copy = gpu.private_copy(root)
        with tmp:
            print(json.dumps(dict(windows=base.windows_state(root), files=gpu.present(root), registry=registry(copy),
                                  free_bytes=shutil.disk_usage(root).free), indent=1))


def results(device):
    """The hive and the latch go to this computer (private); the driver's record is printed."""
    _, _, part = desk.card(device)
    out = gpu.WORK / f'read-{desk.now()}'
    out.mkdir(mode=0o700, parents=True)
    with Mounted(part['path'], readonly=True) as root:
        state = base.windows_state(root)
        for folder, name in ((gpu.CONFIG, 'SYSTEM'), (gpu.DRIVERS, LATCH)):
            p = gpu.find(root, folder, name)
            if p:
                with open(os.open(out / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
                    f.write(p.read_bytes())
    print('registry clean:', state['registry_clean'], '| copies in', os.path.relpath(out, ROOT), flush=True)
    subprocess.run([sys.executable, '-B', str(DRIVER / 'test/record.py'), *map(str, sorted(out.iterdir()))], check=False)


def change(device, remove=False, forced_off=False, repair=False, only_check=False):
    need(not repair or forced_off, 'the file system is repaired only after a forced power-off')
    content = {} if remove else files()
    disk, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        state, before, around = base.windows_state(root), gpu.present(root), gpu.neighbours(root)
        need(all(gpu.find(root, f) for f in (gpu.DRIVERS, gpu.CONFIG)), 'a folder is missing; nothing written')
        need(shutil.disk_usage(root).free > 64 << 20, 'less than 64 MiB free; nothing written')
        now = gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes()
    new, todo, going_on = gpu.decide(now, state, before, remove, forced_off)
    there = before['/'.join((*gpu.DRIVERS, SYS))]
    need(remove or going_on or there is None or there['sha256'] == base.sha256(content[gpu.DRIVERS, SYS]).hexdigest(),
         SYS + ' is on the card already, with another content; nothing written')
    if only_check:
        size = max(len(now), len(new))
        print('ready:', sum(a != b for a, b in zip(gpu.blocks(now, size), gpu.blocks(new, size))), 'blocks of the registry would change:', {k: sorted(v) for k, v in todo.items()},
              '|', len(around), 'neighbours')
        return
    if not going_on and not forced_off:
        gpu.keep('SYSTEM.old', now)
        gpu.keep('SYSTEM.new', new)
        gpu.keep('writing.json', json.dumps(dict(remove=remove, since=desk.now())).encode())
    if repair:
        gpu.repair_file_system(part['path'])
    written = 0
    with Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        hive = gpu.find(root, gpu.CONFIG, 'SYSTEM')
        if forced_off:                                  # Linux has just finished what the log of the file system had left open
            now = new = hive.read_bytes()
            around = gpu.neighbours(root)
        need(hive.read_bytes() == now, 'the registry changed since the check; nothing written')
        for (folder, name), data in content.items():    # first the files, then what makes Windows look for them
            p = gpu.find(root, folder, name) or gpu.find(root, folder) / name
            if not p.exists() or p.read_bytes() != data:
                gpu.put(p, data)
        if new != now:
            written = gpu.write_blocks(hive, now, new)
        for folder, name in gpu.PLACES[:1] if forced_off else gpu.PLACES if remove else []:
            p = gpu.find(root, folder, name)
            if p:
                p.unlink()
    with Mounted(part['path'], readonly=True) as root:
        after, around_after, state_after = gpu.present(root), gpu.neighbours(root), base.windows_state(root)
        need(gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes() == new, 'READ BACK DIFFERS: the SYSTEM hive')
        for (folder, name), data in content.items():
            need(gpu.find(root, folder, name).read_bytes() == data, 'READ BACK DIFFERS: ' + name)
        need(not remove or not after['/'.join((*gpu.DRIVERS, SYS))] and (forced_off or not any(after.values())), 'a file is still there')
        tmp, copy = gpu.private_copy(root)
        with tmp:
            entered = registry(copy)
    changed = sorted(k for k in set(around) | set(around_after) if around.get(k) != around_after.get(k))
    need(not changed, f'{len(changed)} neighbouring files changed: ' + str([k for k in changed if 'Windows/' in k][:8]))
    need(forced_off or state_after['registry_clean'] and all(bool(entered[cs]['driver_key']) != remove for cs in entered['control_sets']),
         'the registry on the card is not as planned')
    (gpu.WORK / 'writing.json').unlink(missing_ok=True)
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-display-1{'-restore' if remove else ''}.json"
    with open(receipt, 'x') as f:
        f.write(json.dumps(dict(
            kind='card write, host side; the owner said: ' + ('restore' if remove else '签名并写卡'), time=stamp,
            device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
            method='new files; of the SYSTEM hive only the changed blocks, header last; fsync, real unmount, read-only mount, read back byte by byte',
            after_a_forced_power_off=forced_off, file_system_repaired=bool(repair), went_on_after_a_break=going_on, files_before=before,
            files=after, registry=entered, registry_plan={k: sorted(v) for k, v in todo.items()},
            system_hive=dict(before=base.sha256(now).hexdigest(), after=base.sha256(new).hexdigest(), blocks_of_4096_written=written),
            neighbours_unchanged=len(around), sign_receipt_sha256=None if remove else sha_file(SIGN_RECEIPT),
            local_copies_of_the_hive=os.path.relpath(gpu.WORK, ROOT) + ' (this computer only, mode 600)', undo='card.py remove',
            not_changed="Microsoft's BasicDisplay.sys and its entries, every other driver, certificate stores, driver store, INF, CAT, boot configuration, ESP, D:",
            card_py_sha256=sha_file(__file__), shared_card_py_sha256=[sha_file(m.__file__) for m in (gpu, base, desk)],
            board='not contacted'), indent=1, ensure_ascii=False) + '\n')
    print('OK:', os.path.relpath(receipt, ROOT), sha_file(receipt))
    for name, x in after.items():
        print(f"  {name}: " + (f"{x['bytes']} bytes {x['sha256'][:16]}" if x else 'not there'))
    print(f'  registry: {written} blocks written, {json.dumps(entered[entered["control_sets"][0]])}')
    print(f'  {len(around)} neighbours unchanged; registry clean: {state_after["registry_clean"]}')


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    for cmd, flag in (('look', None), ('check', None), ('install', '--owner-said-sign-and-write'), ('results', None), ('remove', '--owner-said-restore')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        if flag:
            p.add_argument(flag, dest='said', action='store_true', required=True)
        if cmd == 'remove':
            p.add_argument('--after-forced-off', action='store_true')
            p.add_argument('--repair-file-system', action='store_true')
    a = cli.parse_args()
    if a.cmd in ('look', 'results'):
        (look if a.cmd == 'look' else results)(a.device)
    else:
        change(a.device, a.cmd == 'remove', getattr(a, 'after_forced_off', False), getattr(a, 'repair_file_system', False), a.cmd == 'check')


if __name__ == '__main__':
    main()

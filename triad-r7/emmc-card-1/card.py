#!/usr/bin/python3 -B
"""Put the signed driver for the internal storage (../emmc-1) on the TF card, or take it off (card in the computer, tablet not involved).

  card.py look    --device /dev/sdX                                  read-only: what is on the card now
  card.py check   --device /dev/sdX                                  read-only: everything that install does before it writes
  card.py install --device /dev/sdX --owner-said-sign-and-write      the files, then the registry; the device is switched off
  card.py remove  --device /dev/sdX --owner-said-restore             the registry as before, then the files away
          [--after-forced-off [--repair-file-system]]                see below
What the driver has written down after a test: ../emmc-1/notes.py --device /dev/sdX

Only new things: SdhciEmmc.sys in System32\\drivers; acpitabl.dat in System32, which the boot loader of Windows adds to the ACPI tables of the
firmware because test signing is on, so that there is a device at all (the table of ../usb-otg-1 may be in the same file, before or after:
tables.py keeps it); the test program and its script in MochaEmmc; and the keys of plan():
the service, the driver key in the class of the SD hosts, and the device itself. Windows has never seen this device. If one appears that is
entered already, with its flags and the very names that ACPI gives it, the kernel takes it as one that it knows, and with it the driver
that is entered there (ntoskrnl 0x34ec9c). ConfigFlags = 1 is "disabled" in the device manager: Windows starts as before and does not even
load the driver until somebody switches the device on; EMMC-TEST.cmd does that.

Nothing is written unless Windows was shut down completely and the registry is clean. The registry is edited on a copy, which may differ
from the original in exactly these keys; of the hive only the blocks of 4 KiB that differ are written, the header last. If the write
breaks off, the same command goes on, and the opposite one takes back what was done. Then real unmount, read-only mount, everything is
read back and the neighbours are compared. install wants a registry without these keys: in old ones the device may be switched on.
remove deletes the keys with all that Windows and the driver have put into them. What Windows has entered elsewhere about the disk behind
the controller stays: without the controller these are devices that are not there.
If Windows had to be stopped by force, its registry is not clean and must not be edited: --after-forced-off only takes the driver and
the table away, and then there is neither a driver nor a device; once Windows has been shut down properly, remove does the rest. If this
computer refuses to write because the volume is marked dirty, --repair-file-system lets udisks run ntfsfix first; that drops the unfinished
log of the file system, so it needs the owner's word too.
Certificates, driver store, INF, CAT, boot configuration, the other drivers, the ESP and D: are not touched. Nor is the internal storage.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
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
spec = importlib.util.spec_from_file_location('mocha_acpi_tables', HERE / 'tables.py')
tables = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tables)

DRIVER, BUILT = TRIAD / 'emmc-1', ROOT / 'build/windows-triad-r7/emmc-1'
SIGN_RECEIPT = HERE / 'sign-receipt.json'
NAME, SYS, AML, TABLE = 'SdhciEmmc', 'SdhciEmmc.sys', 'SDC4.aml', 'acpitabl.dat'
CLASS = '{a0a588a4-c46f-4b37-b7ea-c82fe89870c6}'                        # SD host adapters
OFF = gpu.number(1)
TEST, PROGRAM, SCRIPT = ('MochaEmmc',), 'emmctest.exe', 'EMMC-TEST.cmd'


def said(name, file='SdhciEmmc.inf'):
    """name=value in the installation file, without quotation marks; the last one, because the words are at the end"""
    return re.findall(rf'(?m)^{name}=(.*)$', (DRIVER / file).read_text())[-1].strip('"')


def acpi(name):
    return re.search(rf'Name \({name}, "?(\w+)"?\)', (DRIVER / 'SDC4.asl').read_text())[1]


def files():
    """(folder, name) -> content"""
    signed, receipt, checks = (json.loads(p.read_text()) for p in (SIGN_RECEIPT, DRIVER / 'receipt.json', DRIVER / 'checks.json'))
    d, sha = signed['drivers'][SYS], lambda b: base.sha256(b).hexdigest()
    driver, table = (ROOT / signed['directory'] / SYS).read_bytes(), (BUILT / AML).read_bytes()
    need(sha(driver) == d['sha256'] and d['everything_else_unchanged'] and
         d['unsigned_sha256'] == receipt['files'][SYS]['sha256'] == checks['files_sha256'][SYS], 'the signed driver is not the checked one')
    need(sha(table) == receipt['files'][AML]['sha256'] == checks['files_sha256'][AML], 'the ACPI table is not the checked one')
    known, program, script = json.loads((HERE / 'program.json').read_text()), (ROOT / 'build/windows-triad-r7/emmc-card-1' / PROGRAM).read_bytes(), (HERE / SCRIPT).read_bytes()
    need(sha(program) == known['sha256'], 'the test program is not the checked one')
    need(script.isascii() and script.count(b'\n') == script.count(b'\r\n'), SCRIPT + ': plain text with Windows line ends')
    # what winload.efi asks for (0xf238)
    need(table[:4] == b'SSDT' and int.from_bytes(table[4:8], 'little') == len(table) and not sum(table) % 256, 'the ACPI table is damaged')
    return {(TEST, PROGRAM): program, (TEST, SCRIPT): script, (gpu.DRIVERS, SYS): driver, (gpu.DRIVERS[:-1], TABLE): table}


def device(control_set):
    return f'\\{control_set}\\Enum\\ACPI\\{acpi("_HID")}'


def plan(control_set, instance, commands):
    """key -> its values, the same that the installation file would lead to"""
    hid, cid, text, number = acpi('_HID'), acpi('_CID'), gpu.text, gpu.number
    service, driver = f'\\{control_set}\\Services\\{NAME}', f'{CLASS}\\{instance}'
    date, version = said('DriverVer').split(',')
    here = f'{device(control_set)}\\{acpi("_UID")}'
    return {
        service: {
            'DisplayName': text(said('Device')), 'Type': number(int(said('ServiceType'))), 'Start': number(int(said('StartType'))),
            'ErrorControl': number(int(said('ErrorControl'))), 'Group': text(said('LoadOrderGroup')),
            'ImagePath': text(f'\\SystemRoot\\System32\\drivers\\{SYS}', 2)},
        service + '\\Parameters': commands,
        f'\\{control_set}\\Control\\Class\\{driver}': {
            'DriverDesc': text(said('Device')), 'ProviderName': text(said('Provider')), 'MatchingDeviceId': text(f'*{cid}'),
            'InfSection': text('Emmc.NT'), 'DriverVersion': text(version), 'DriverDate': text(date.replace('/', '-'))},
        device(control_set): {},
        here: {
            'HardwareID': text(f'ACPI\\VEN_{hid[:4]}&DEV_{hid[4:]}\0ACPI\\{hid}\0*{hid}', 7), 'CompatibleIDs': text(f'*{cid}', 7),
            'Capabilities': number(0x30), 'ContainerID': text('{00000000-0000-0000-ffff-ffffffffffff}'),    # as the other devices of the board
            'Service': text(NAME), 'ClassGUID': text(CLASS), 'Driver': text(driver), 'DeviceDesc': text(said('Device')),
            'Mfg': text(said('Provider')), 'ConfigFlags': OFF},
        here + '\\Device Parameters': {}}


def commands_of(hive, control_set):
    """sdport.sys has one list of allowed commands for all its drivers; it must be the same with each of them."""
    lists = []
    for name in ('sdbus', 'mochasd3', 'mochawifi'):
        node = gpu.walk(hive, control_set, 'Services', name, 'Parameters')
        there = gpu.values_of(hive, node) if node else {}
        need({'SdCmdFlags', 'SdAppCmdFlags'} <= set(there), f'{name} has no list of commands')
        lists.append({n: there[n] for n in ('SdCmdFlags', 'SdAppCmdFlags')})
    need(lists[0] == lists[1] == lists[2], 'the SD drivers on the card have different lists of commands')
    return lists[0]


def register(hive, control_set):
    need(not ours(hive, control_set), 'there is a service or a device of this name')
    need(gpu.walk(hive, control_set, 'Enum', 'ACPI'), 'no ACPI devices')
    node = gpu.walk(hive, control_set, 'Control', 'Class', CLASS)
    need(node, 'no class of SD hosts')
    taken = {hive.node_name(c) for c in hive.node_children(node)}
    todo = plan(control_set, next(f'{n:04}' for n in range(10000) if f'{n:04}' not in taken), commands_of(hive, control_set))
    for key, values in todo.items():
        node = gpu.node_of(hive, key, create=True)
        for name, (kind, data) in values.items():
            hive.node_set_value(node, dict(key=name, t=kind, value=data))
    return todo


def ours(hive, control_set):
    """our keys that are there: the service, the driver key that belongs to it, the device"""
    out = [f'\\{control_set}\\Services\\{NAME}', device(control_set)]
    node = gpu.walk(hive, control_set, 'Control', 'Class', CLASS)
    for c in hive.node_children(node) if node else []:
        there = gpu.values_of(hive, c)
        if (there.get('DriverDesc'), there.get('ProviderName')) == (gpu.text(said('Device')), gpu.text(said('Provider'))):
            out.insert(1, f'\\{control_set}\\Control\\Class\\{CLASS}\\{hive.node_name(c)}')
    return [key for key in out if gpu.node_of(hive, key)]


def unregister(hive, control_set):
    todo = {key: {} for key in ours(hive, control_set)}
    for key in todo:
        hive.node_delete_child(gpu.node_of(hive, key))
    return todo


def registry(path):
    """What is there of ours. gpu.decide() asks for "driver_key": whether the driver is entered."""
    if not desk.hive_header(Path(path).read_bytes())['clean']:
        return dict(control_sets=['not clean'], **{'not clean': 'Windows was not shut down completely; it repairs its registry when it starts'})
    hive = gpu.open_hive(path)
    _, sets = desk.control_sets(hive)
    out = dict(control_sets=sets)
    for cs in sets:
        keys = ours(hive, cs)
        node = gpu.walk(hive, cs, 'Enum', 'ACPI', acpi('_HID'), acpi('_UID'))
        there, inside = (gpu.values_of(hive, node), gpu.walk(hive, cs, 'Enum', 'ACPI', acpi('_HID'), acpi('_UID'), 'Device Parameters')) if node else ({}, None)
        out[cs] = dict(driver_key=keys or None, device_switched_off=bool(there.get('ConfigFlags', OFF)[1][0] & 1) if node else None,
                       record_of_the_driver=bool(inside and 'EmmcNotes' in gpu.values_of(hive, inside)))
    return out


# the shared functions, for this driver
gpu.PLACES = [(gpu.DRIVERS[:-1], TABLE), (gpu.DRIVERS, SYS), (TEST, PROGRAM), (TEST, SCRIPT)]       # in the order of removing: without a device nothing is loaded
gpu.TEST, gpu.SYS, gpu.WORK = TEST, SYS, ROOT / 'build/windows-triad-r7/card-emmc-1'
gpu.register, gpu.unregister, gpu.registry, gpu.ours_alone = register, unregister, registry, lambda key: True


class Mounted(gpu.Mounted):
    def __exit__(self, *exc):
        """Writes out this volume only: os.sync() waits for every disk of the computer. The desktop looks into a new volume for a moment."""
        flushed = not subprocess.run(['sync', '-f', str(self.point)]).returncode
        for _ in range(60):
            r = subprocess.run(['udisksctl', 'unmount', '-b', self.part, '--no-user-interaction'], capture_output=True, text=True)
            if not r.returncode:
                break
            time.sleep(.5)
        if r.returncode or not flushed:
            print('WARNING: do not pull the card, it is not written out: ' + (r.stderr or r.stdout).strip(), file=sys.stderr)
        return False


def look(card):
    _, _, part = desk.card(card)
    with Mounted(part['path'], readonly=True) as root:
        tmp, copy = gpu.private_copy(root)
        with tmp:
            print(json.dumps(dict(windows=base.windows_state(root), files=gpu.present(root), registry=registry(copy),
                                  free_bytes=shutil.disk_usage(root).free), indent=1))


def change(card, remove=False, forced_off=False, repair=False, only_check=False):
    need(not repair or forced_off, 'the file system is repaired only after a forced power-off')
    content, mine = {} if remove else files(), (BUILT / AML).read_bytes()
    disk, _, part = desk.card(card)
    with Mounted(part['path'], readonly=True) as root:
        state, before, around = base.windows_state(root), gpu.present(root), gpu.neighbours(root)
        need(all(gpu.find(root, f) for f in (gpu.DRIVERS, gpu.CONFIG)), 'a folder is missing; nothing written')
        need(shutil.disk_usage(root).free > 64 << 20, 'less than 64 MiB free; nothing written')
        now, folder = gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes(), gpu.find(root, TEST)
        need(not folder or {p.name for p in folder.iterdir()} <= {PROGRAM, SCRIPT, 'result.txt'}, 'strange files in ' + TEST[0] + '; nothing written')
        table = gpu.find(root, gpu.DRIVERS[:-1], TABLE)
        table = table.read_bytes() if table else b''
    note = gpu.WORK / 'writing.json'
    if gpu.unfinished(now) and not tables.whole(table): table = bytes.fromhex(json.loads(note.read_text())['table'])       # as it was before
    at, others = '/'.join((*gpu.DRIVERS[:-1], TABLE)), tables.without(table, mine)
    new, todo, going_on = gpu.decide(now, state, before if tables.has(table, mine) else {**before, at: None}, remove, forced_off)
    keeps = others if remove else tables.with_it(table, mine)          # what is in the file at the end; nothing: no file
    content.pop((gpu.DRIVERS[:-1], TABLE), None)
    need(remove or going_on or todo, 'the registry has the device or the service already, but files are missing: remove first; nothing written')
    for (folder, name), data in content.items():
        there = before['/'.join((*folder, name))]
        need(going_on or there is None or there['sha256'] == base.sha256(data).hexdigest(),
             f'{name} is on the card already, with another content; nothing written')
    if only_check:
        size = max(len(now), len(new))
        print('ready:', sum(a != b for a, b in zip(gpu.blocks(now, size), gpu.blocks(new, size))), 'blocks of the registry would change,', len(around), 'neighbours')
        for key, values in todo.items():
            print('  ', key, *sorted(values))
        return
    if not going_on and not forced_off:
        gpu.keep('SYSTEM.old', now)
        gpu.keep('SYSTEM.new', new)
        gpu.keep('writing.json', json.dumps(dict(remove=remove, since=desk.now(), table=table.hex())).encode())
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
        if content and not gpu.find(root, TEST):
            (root / TEST[0]).mkdir()
        for (folder, name), data in content.items():    # first the driver, then the device, then what ties them together
            p = gpu.find(root, folder, name) or gpu.find(root, folder) / name
            if not p.exists() or p.read_bytes() != data:
                gpu.put(p, data)
        p = gpu.find(root, gpu.DRIVERS[:-1], TABLE) or gpu.find(root, gpu.DRIVERS[:-1]) / TABLE
        if keeps and (not p.exists() or p.read_bytes() != keeps):
            gpu.put(p, keeps)
        if new != now:
            written = gpu.write_blocks(hive, now, new)
        for folder, name in gpu.PLACES[:2] if forced_off else [*gpu.PLACES, (TEST, 'result.txt')] if remove else []:
            p = gpu.find(root, folder, name)
            if p and not (name == TABLE and keeps):
                p.unlink()
        if remove and not forced_off and gpu.find(root, TEST):
            gpu.find(root, TEST).rmdir()
    with Mounted(part['path'], readonly=True) as root:
        after, around_after, state_after = gpu.present(root), gpu.neighbours(root), base.windows_state(root)
        need(gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes() == new, 'READ BACK DIFFERS: the SYSTEM hive')
        for (folder, name), data in content.items():
            need(gpu.find(root, folder, name).read_bytes() == data, 'READ BACK DIFFERS: ' + name)
        p = gpu.find(root, gpu.DRIVERS[:-1], TABLE)
        need((p.read_bytes() if p else b'') == keeps, 'READ BACK DIFFERS: ' + TABLE)
        rest = {k: v for k, v in after.items() if k != at}
        need(not remove or not (rest['/'.join((*gpu.DRIVERS, SYS))] if forced_off else any(rest.values())), 'a file is still there')
        tmp, copy = gpu.private_copy(root)
        with tmp:
            entered = registry(copy)
    changed = sorted(k for k in set(around) | set(around_after) if around.get(k) != around_after.get(k))
    need(not changed, f'{len(changed)} neighbouring files changed: ' + str([k for k in changed if 'Windows/' in k][:8]))
    need(forced_off or state_after['registry_clean'] and all(bool(entered[cs]['driver_key']) != remove for cs in entered['control_sets']),
         'the registry on the card is not as planned')
    (gpu.WORK / 'writing.json').unlink(missing_ok=True)
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-emmc-1{'-restore' if remove else ''}.json"
    with open(receipt, 'x') as f:
        f.write(json.dumps(dict(
            kind='card write, host side; the owner said: ' + ('restore' if remove else '签名并写卡'), time=stamp,
            device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
            method='new files; of the SYSTEM hive only the changed blocks, header last; fsync, real unmount, read-only mount, read back byte by byte',
            after_a_forced_power_off=forced_off, file_system_repaired=bool(repair), went_on_after_a_break=going_on, files_before=before,
            files=after, acpi_tables=[n.decode() for n in tables.split(keeps)], registry=entered, registry_plan={k: sorted(v) for k, v in todo.items()},
            system_hive=dict(before=base.sha256(now).hexdigest(), after=base.sha256(new).hexdigest(), blocks_of_4096_written=written),
            neighbours_unchanged=len(around), sign_receipt_sha256=None if remove else sha_file(SIGN_RECEIPT), driver_receipt_sha256=sha_file(DRIVER / 'receipt.json'),
            local_copies_of_the_hive=os.path.relpath(gpu.WORK, ROOT) + ' (this computer only, mode 600)', undo='card.py remove',
            not_changed='every other driver, certificate stores, driver store, INF, CAT, boot configuration, ESP, D:, and the internal storage of the tablet',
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
    for cmd, flag in (('look', None), ('check', None), ('install', '--owner-said-sign-and-write'), ('remove', '--owner-said-restore')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        if flag:
            p.add_argument(flag, dest='said', action='store_true', required=True)
        if cmd == 'remove':
            p.add_argument('--after-forced-off', action='store_true')
            p.add_argument('--repair-file-system', action='store_true')
    a = cli.parse_args()
    if a.cmd == 'look':
        look(a.device)
    else:
        change(a.device, a.cmd == 'remove', getattr(a, 'after_forced_off', False), getattr(a, 'repair_file_system', False), a.cmd == 'check')


if __name__ == '__main__':
    main()

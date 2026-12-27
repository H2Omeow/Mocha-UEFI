#!/usr/bin/python3 -B
"""Put the signed graphics driver (../gpu-windows-driver) on the TF card, or take it off (card in the computer, tablet not involved).

  card.py look    --device /dev/sdX                                  read-only: what is on the card now
  card.py install --device /dev/sdX --owner-said-sign-and-write      the files, then the registry; the device is switched off
  card.py results --device /dev/sdX                                  read-only: after a test, what the driver has written down
  card.py remove  --device /dev/sdX --owner-said-restore             the registry as before, then the files away
          [--after-forced-off [--repair-file-system]]                see below

There has never been a driver for this device on the card, so there are only new files (files()), and one existing file changes: the
SYSTEM hive. It gets a service, a driver key in the display class, the entries that tie the existing device ACPI\\MOCH0016\\0 to
them, and one value under GraphicsDrivers (see plan()). ConfigFlags = 1 is "disabled" in the device manager: Windows starts as
before and does not even load the driver until somebody switches the device on.

Nothing is written unless Windows was shut down completely and the registry is clean. The edit happens on a copy; the copy may
differ from the original in exactly the planned keys and values. Of the hive only the blocks of 4 KiB that differ are written, the
header last; both versions are kept on this computer (WORK). If the write breaks off, the same command goes on where it stopped,
and the opposite one takes back what was done. Then real unmount, read-only mount, everything is read back and the neighbours
are compared.
remove undoes the planned keys and values one by one, because Windows may have changed other ones since.
If Windows had to be stopped by force and does not start any more, its registry is not clean and must not be edited:
--after-forced-off only takes mochagpu.sys away, and then there is nothing that Windows could load. If this computer refuses to
write because the volume is marked dirty, --repair-file-system lets udisks run ntfsfix first; that drops the unfinished log of
the file system, so it needs the owner's word too.
New files get the access rights of the folder that they are in (fs/ntfs3/inode.c): ordinary users cannot write them.
Certificates, driver store, INF, CAT, boot configuration, the other drivers and the ESP are not touched.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


base = load('mocha_wifi_card_1', TRIAD / 'wifi-card-1/card.py')
desk = base.desk
need, sha_file = desk.need, desk.sha_file
base.SWAP = {}

DRIVER = TRIAD / 'gpu-windows-driver'
SIGN_RECEIPT = HERE / 'sign-receipt.json'
WORK = ROOT / 'build/windows-triad-r7/card-gpu-1'                       # this computer only
FIRMWARE = ROOT / '.deps/gk20a-format-8e2ed51f/stock/NETB_img.bin'     # out of the tablet's own Android; opaque, never published
CLASS = '{4d36e968-e325-11ce-bfc1-08002be10318}'
TITLE, PROVIDER = 'Mocha Tegra K1 graphics (GK20A)', 'Mocha board project'
SYS, FW, LATCH = 'mochagpu.sys', 'NETB_img.bin', 'mochagpu.dat'
DRIVERS, CONFIG = ('Windows', 'System32', 'drivers'), ('Windows', 'System32', 'config')
TEST = ('MochaGpu',)                                                    # not the public desktop: Windows keeps that folder read-only
BLOCK = 4096
WITHOUT_DRIVER = 0x40                                                   # ConfigFlags as Windows left it: found no driver


# ---- what goes on the card ------------------------------------------------------------------------------
def files():
    """(folder, name) -> content, in the order of writing"""
    signed, receipt = json.loads(SIGN_RECEIPT.read_text()), json.loads((DRIVER / 'receipt.json').read_text())
    d = signed['drivers'][SYS]
    driver = (ROOT / signed['directory'] / SYS).read_bytes()
    need(base.sha256(driver).hexdigest() == d['sha256'] and d['everything_else_unchanged'] and
         d['unsigned_sha256'] == receipt['files'][SYS]['sha256'], 'the signed driver is not the checked one')
    test = (ROOT / 'build/windows-triad-r7/gpu-windows-driver-1/gputest.exe').read_bytes()
    need(base.sha256(test).hexdigest() == receipt['files']['gputest.exe']['sha256'], 'gputest.exe is not that of the receipt')
    firmware, known = FIRMWARE.read_bytes(), receipt['firmware_not_included']
    need(base.sha256(firmware).hexdigest() == known['sha256'] and len(firmware) == known['bytes'], 'another firmware file')
    script = (HERE / 'GPU-TEST.cmd').read_bytes()
    need(script.isascii() and script.count(b'\n') == script.count(b'\r\n'), 'GPU-TEST.cmd: plain text with Windows line ends')
    return {(DRIVERS, SYS): driver, (DRIVERS, FW): firmware, (DRIVERS, LATCH): bytes(4096), (TEST, 'gputest.exe'): test,
            (TEST, 'GPU-TEST.cmd'): script}


def text(value, kind=1):
    return kind, (value + ('\0\0' if kind == 7 else '\0')).encode('utf-16le')


def number(value):
    return 4, value.to_bytes(4, 'little')


def plan(control_set, instance):
    """key -> the values that are set there; everything else in these keys stays"""
    return {
        f'\\{control_set}\\Services\\mochagpu': {
            'DisplayName': text(TITLE), 'Type': number(1), 'Start': number(3), 'ErrorControl': number(0), 'Group': text('Video'),
            'ImagePath': text('\\SystemRoot\\System32\\drivers\\' + SYS, 2)},
        f'\\{control_set}\\Control\\Class\\{CLASS}\\{instance}': {
            'DriverDesc': text(TITLE), 'ProviderName': text(PROVIDER), 'MatchingDeviceId': text('acpi\\moch0016'), 'InfSection': text('Gpu'),
            'DriverVersion': text('0.1.0.0'), 'DriverDate': text('12-26-2026'),
            # 15035 gives an adapter up that names no user-mode driver; the file does not exist yet
            'UserModeDriverName': text('mochaum.dll\0mochaum.dll\0mochaum.dll', 7)},
        f'\\{control_set}\\Enum\\ACPI\\MOCH0016\\0': {
            'Service': text('mochagpu'), 'ClassGUID': text(CLASS), 'Driver': text(f'{CLASS}\\{instance}'), 'DeviceDesc': text(TITLE),
            'Mfg': text(PROVIDER), 'ConfigFlags': number(1)},
        # this device did not make the first picture; without it the graphics kernel refuses the start (C01E0004). Spelled as it is
        f'\\{control_set}\\Control\\GraphicsDrivers': {'DisableAutoAcpiPostDeivce': number(1)}}


def ours_alone(key):
    """In the two other keys of the plan there are values of Windows as well."""
    return key.split('\\')[2] == 'Services' or '\\Control\\Class\\' in key


# ---- the hive -------------------------------------------------------------------------------------------
def open_hive(path, write=False):
    return desk.dm.hivex_module().Hivex(str(path), write=write)


def walk(hive, *names):
    node = hive.root()
    for name in names:
        node = node and hive.node_get_child(node, name)
    return node


def node_of(hive, key, create=False):
    node = hive.root()
    for name in key.strip('\\').split('\\'):
        node = hive.node_get_child(node, name) or (hive.node_add_child(node, name) if create else None)
        if not node:
            return None
    return node


def values_of(hive, node):
    return {hive.value_key(v): hive.value_value(v) for v in hive.node_values(node)}


def free_instance(hive, control_set):
    node = walk(hive, control_set, 'Control', 'Class', CLASS)
    need(node, 'no display class')
    taken = {hive.node_name(c) for c in hive.node_children(node)}
    return next(f'{n:04}' for n in range(10000) if f'{n:04}' not in taken)


def our_instance(hive, control_set):
    """The driver key that the device names, if the device is ours."""
    node = walk(hive, control_set, 'Enum', 'ACPI', 'MOCH0016', '0')
    there = values_of(hive, node) if node else {}
    if there.get('Service', (0, b''))[1] != text('mochagpu')[1]:
        return None
    return there['Driver'][1].decode('utf-16le').rstrip('\0').rsplit('\\', 1)[1]


def register(hive, control_set):
    """Enter the plan in an open hive. Also used by vm.py. Returns the plan."""
    device = walk(hive, control_set, 'Enum', 'ACPI', 'MOCH0016', '0')
    need(device, 'Windows has never seen the device')
    need(values_of(hive, device).keys().isdisjoint({'Service', 'Driver', 'ClassGUID'}), 'the device has a driver already')
    need(not walk(hive, control_set, 'Services', 'mochagpu'), 'there is a service of this name')
    graphics = walk(hive, control_set, 'Control', 'GraphicsDrivers')
    need(graphics and 'DisableAutoAcpiPostDeivce' not in values_of(hive, graphics), 'GraphicsDrivers is not as expected')
    todo = plan(control_set, free_instance(hive, control_set))
    for key, values in todo.items():
        node = node_of(hive, key, create=True)
        for name, (kind, data) in values.items():
            hive.node_set_value(node, dict(key=name, t=kind, value=data))
    return todo


def unregister(hive, control_set):
    todo = plan(control_set, our_instance(hive, control_set))
    for key, values in todo.items():
        node = node_of(hive, key)
        if not node:
            continue
        if ours_alone(key):
            hive.node_delete_child(node)
            continue
        left = {n: v for n, v in values_of(hive, node).items() if n not in values}
        if key.endswith('\\MOCH0016\\0'):
            left['ConfigFlags'] = number(WITHOUT_DRIVER)
        hive.node_set_values(node, [dict(key=n, t=k, value=d) for n, (k, d) in left.items()])
    return todo


def expected(before, todo, remove):
    """The same change once more, on the list of all keys and values of the hive."""
    sha = lambda v: (v[0], base.sha256(v[1]).hexdigest())
    after = {k: dict(v) for k, v in before.items()}
    for key, values in todo.items():
        if not remove:
            after.setdefault(key, {}).update({n: sha(v) for n, v in values.items()})
        elif ours_alone(key):
            after = {k: v for k, v in after.items() if k != key and not k.startswith(key + '\\')}
        else:
            after[key] = {n: v for n, v in after[key].items() if n not in values}
            if key.endswith('\\MOCH0016\\0'):
                after[key]['ConfigFlags'] = sha(number(WITHOUT_DRIVER))
    return after


def edit(old, remove=False):
    """bytes of a hive -> bytes of the changed hive, and the plan"""
    head = desk.hive_header(old)
    need(head['clean'] and head['checksum_ok'], 'the registry is not clean; nothing written')
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-card-', dir='/var/tmp') as tmp:
        work = Path(tmp) / 'SYSTEM'
        with open(os.open(work, os.O_WRONLY | os.O_CREAT, 0o600), 'wb') as f:
            f.write(old)
        before = desk.hive_map(work)
        hive = open_hive(work, write=True)
        _, sets = desk.control_sets(hive)
        need(len(sets) == 1, 'more than one control set in use')         # so it has been since 2026-12-21
        todo = (unregister if remove else register)(hive, sets[0])
        hive.commit(str(work))
        del hive
        new, after = work.read_bytes(), desk.hive_map(work)
    need(after == expected(before, todo, remove), 'the edit would change something else')
    head = desk.hive_header(new)
    need(head['clean'] and head['checksum_ok'] and len(new) % BLOCK == 0 and len(new) >= BLOCK + head['hive_bins_bytes'] and
         len(new) >= len(old), 'the changed hive has a bad header')
    return new, todo


def blocks(data, size):
    return [data[i:i + BLOCK] for i in range(0, size, BLOCK)]


def partly(now, old, new):
    """Whether a write from old to new, or back, broke off here."""
    size = max(len(old), len(new), len(now))
    return size == max(len(old), len(new)) and all(n in (a, b, b'') for n, a, b in zip(
        blocks(now, size), blocks(old, size), blocks(new, size)))


def write_blocks(path, now, new):
    size = max(len(now), len(new))
    todo = [i for i, (a, b) in enumerate(zip(blocks(now, size), blocks(new, size))) if a != b and b]
    with open(path, 'r+b') as f:                                         # same file record, access rights and names
        for part in ([i for i in todo if i], [i for i in todo if not i]):    # the header is block 0
            for i in part:
                f.seek(i * BLOCK)
                f.write(new[i * BLOCK:(i + 1) * BLOCK])
            f.truncate(len(new))
            f.flush()
            os.fsync(f.fileno())
    return len(todo)


# ---- the card -------------------------------------------------------------------------------------------
class Mounted(desk.Mounted):
    def __exit__(self, *exc):
        """The desktop opens a new volume in its file manager, and for a moment it cannot be unmounted."""
        os.sync()
        for _ in range(40):
            r = subprocess.run(['udisksctl', 'unmount', '-b', self.part, '--no-user-interaction'], capture_output=True, text=True)
            if not r.returncode:
                return False
            time.sleep(.5)
        print('WARNING: the volume is still in use: ' + (r.stderr or r.stdout).strip(), file=sys.stderr)
        return False


def find(root, folder, name=None):
    p = root
    for n in (*folder, *([name] if name else [])):
        p = p and desk.child(p, n)
    return p


def present(root):
    """our files: '/'-path -> bytes and sha256, or None"""
    out = {}
    for folder, name in PLACES:
        p = find(root, folder, name)
        out['/'.join((*folder, name))] = dict(bytes=p.stat().st_size, sha256=sha_file(p)) if p else None
    return out


PLACES = [(DRIVERS, SYS), (DRIVERS, FW), (DRIVERS, LATCH), (TEST, 'gputest.exe'), (TEST, 'GPU-TEST.cmd')]


def neighbours(root):
    """Drivers, registry, driver store, installation files and catalogues, but for ours; of two folders the names only."""
    mine = {'/'.join((*f, n)).casefold() for f, n in PLACES} | {'windows/system32/config/system'}
    out = {k: v for k, v in base.neighbours(root).items() if k.casefold() not in mine}
    for folder in ((), ('Windows', 'System32')):
        where = find(root, folder)
        for p in sorted(where.iterdir()) if where else []:
            name = p.relative_to(root).as_posix()
            if name.casefold() not in mine and name != TEST[0]:
                out.setdefault('name: ' + name, p.stat().st_size if p.is_file() else 'folder')
    return out


def registry(path):
    """What is there of ours, for the reader."""
    if not desk.hive_header(Path(path).read_bytes())['clean']:
        return dict(control_sets=['not clean'], **{'not clean': 'Windows was not shut down completely; it repairs its registry when it starts'})
    hive = open_hive(path)
    named, sets = desk.control_sets(hive)
    out = dict(control_sets=sets)
    for cs in sets:
        n = our_instance(hive, cs)
        device = walk(hive, cs, 'Enum', 'ACPI', 'MOCH0016', '0')
        flags = values_of(hive, device).get('ConfigFlags', (4, b'\0'))[1] if device else b''
        out[cs] = dict(service=bool(walk(hive, cs, 'Services', 'mochagpu')), driver_key=n, device_known=bool(device),
                       config_flags=int.from_bytes(flags, 'little'), record=bool(walk(hive, cs, 'Services', 'mochagpu', 'Record')))
    return out


def private_copy(root, name='SYSTEM'):
    tmp = tempfile.TemporaryDirectory(prefix='mocha-gpu-card-', dir='/var/tmp')
    p = Path(tmp.name) / name
    with open(os.open(p, os.O_WRONLY | os.O_CREAT, 0o600), 'wb') as f:
        f.write(find(root, CONFIG, name).read_bytes())
    return tmp, p


def keep(name, data):
    WORK.mkdir(mode=0o700, parents=True, exist_ok=True)
    p = WORK / name
    p.unlink(missing_ok=True)
    with open(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
        f.write(data)
        os.fsync(f.fileno())


def put(path, data):
    """A new file, or one of ours whose writing broke off."""
    with open(path, 'r+b' if path.exists() else 'xb') as f:
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())


def look(device):
    _, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        tmp, copy = private_copy(root)
        with tmp:
            print(json.dumps(dict(windows=base.windows_state(root), files=present(root), registry=registry(copy),
                                  free_bytes=shutil.disk_usage(root).free), indent=1))


def results(device):
    """The hive, the latch and what gputest has said go to this computer (private); the driver's record is printed."""
    _, _, part = desk.card(device)
    stamp = desk.now()
    out = WORK / f'read-{stamp}'
    out.mkdir(mode=0o700, parents=True)
    with Mounted(part['path'], readonly=True) as root:
        state = base.windows_state(root)
        for folder, name in ((CONFIG, 'SYSTEM'), (CONFIG, 'SYSTEM.LOG1'), (CONFIG, 'SYSTEM.LOG2'), (DRIVERS, LATCH), (TEST, 'result.txt')):
            p = find(root, folder, name)
            if p:
                with open(os.open(out / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
                    f.write(p.read_bytes())
    print('registry clean:', state['registry_clean'], '| copies in', os.path.relpath(out, ROOT))
    if (out / 'result.txt').exists():
        print((out / 'result.txt').read_text(errors='replace'))
    show = [str(out / n) for n in ('SYSTEM', LATCH) if (out / n).exists()]
    subprocess.run([sys.executable, '-B', str(DRIVER / 'test/record.py'), *show], check=False)


def repair_file_system(partition):
    node = '/org/freedesktop/UDisks2/block_devices/' + Path(partition).name
    r = subprocess.run(['busctl', '--system', 'call', 'org.freedesktop.UDisks2', node, 'org.freedesktop.UDisks2.Filesystem', 'Repair',
                        'a{sv}', '0'], capture_output=True, text=True)
    need(r.stdout.split() == ['b', 'true'], 'the file system could not be repaired; nothing written: ' + (r.stderr or r.stdout).strip())


def unfinished(now):
    """What an earlier write that did not come to its end wanted, and the two versions of the hive that it had."""
    note, pair = WORK / 'writing.json', [WORK / 'SYSTEM.old', WORK / 'SYSTEM.new']
    if not note.exists() or not all(p.exists() for p in pair):
        return None
    old, new = (p.read_bytes() for p in pair)
    if not partly(now, old, new):                                        # Windows has run since, or it is another card
        return None
    return json.loads(note.read_text())['remove'], old, new


def decide(now, state, before, remove, forced_off):
    """The hive that is to stand on the card in the end, and the plan if there is a new one. Reads only."""
    need(not state['hibernated'], 'Windows is hibernated on this card; nothing written')
    if forced_off:
        need(remove, '--after-forced-off is only for remove')
        need(before['/'.join((*DRIVERS, SYS))], SYS + ' is not on the card; nothing written')
        return now, {}, False
    earlier = unfinished(now)
    if earlier:
        was_remove, old, new = earlier
        print('an earlier write broke off; ' + ('it goes on' if was_remove == remove else 'it is taken back'))
        return (new if was_remove == remove else old), {}, True
    need(state['registry_clean'], 'Windows was not shut down completely; nothing written')
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-card-', dir='/var/tmp') as tmp:
        copy = Path(tmp) / 'SYSTEM'
        with open(os.open(copy, os.O_WRONLY | os.O_CREAT, 0o600), 'wb') as f:
            f.write(now)
        there = registry(copy)
    entered = any(there[cs]['driver_key'] is not None for cs in there['control_sets'])
    if remove:
        need(entered or any(before.values()), 'the driver is not on the card; nothing written')
    else:
        need(not entered or None in before.values(), 'the driver is on the card already; nothing written')
    return (*(edit(now, remove) if entered == remove else (now, {})), False)


def change(device, remove=False, forced_off=False, repair=False):
    need(not repair or forced_off, 'the file system is repaired only after a forced power-off')
    content = {} if remove else files()
    disk, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        state, before, around = base.windows_state(root), present(root), neighbours(root)
        need(all(find(root, f) for f in (DRIVERS, CONFIG)), 'a folder is missing; nothing written')
        need(shutil.disk_usage(root).free > 64 << 20, 'less than 64 MiB free; nothing written')
        now = find(root, CONFIG, 'SYSTEM').read_bytes()
        folder = find(root, TEST)
        need(not folder or {p.name for p in folder.iterdir()} <= {'gputest.exe', 'GPU-TEST.cmd', 'result.txt'}, 'strange files in ' + TEST[0] + '; nothing written')
    new, todo, going_on = decide(now, state, before, remove, forced_off)
    for (folder, name), data in content.items():
        there = before['/'.join((*folder, name))]
        need(there is None or going_on or there['sha256'] == base.sha256(data).hexdigest() or name == LATCH,
             f'{name} is on the card already, with another content; nothing written')
    if not going_on and not forced_off:
        keep('SYSTEM.old', now)
        keep('SYSTEM.new', new)
        keep('writing.json', json.dumps(dict(remove=remove, since=desk.now())).encode())
    if repair:
        repair_file_system(part['path'])
    written = 0
    with Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        hive = find(root, CONFIG, 'SYSTEM')
        if forced_off:                                  # Linux has just finished what the log of the file system had left open
            now = new = hive.read_bytes()
            around = neighbours(root)
        need(hive.read_bytes() == now, 'the registry changed since the check; nothing written')
        if not remove:                                                  # first the files, then what makes Windows look for them
            if not find(root, TEST):
                (root / TEST[0]).mkdir()
            for (folder, name), data in content.items():
                p = find(root, folder, name) or find(root, folder) / name
                if not p.exists() or p.read_bytes() != data:
                    put(p, data)
        if new != now:
            written = write_blocks(hive, now, new)
        if remove:                                                      # and the other way round
            for folder, name in PLACES[:1] if forced_off else (*PLACES, (TEST, 'result.txt')):
                p = find(root, folder, name)
                if p:
                    p.unlink()
            if not forced_off and find(root, TEST):
                find(root, TEST).rmdir()
        os.sync()
    with Mounted(part['path'], readonly=True) as root:
        after, around_after, state_after = present(root), neighbours(root), base.windows_state(root)
        need(find(root, CONFIG, 'SYSTEM').read_bytes() == new, 'READ BACK DIFFERS: the SYSTEM hive')
        for (folder, name), data in content.items():
            need(find(root, folder, name).read_bytes() == data, 'READ BACK DIFFERS: ' + name)
        need(not remove or not after['/'.join((*DRIVERS, SYS))] and (forced_off or not any(after.values())), 'a file is still there')
        tmp, copy = private_copy(root)
        with tmp:
            there = registry(copy)
    changed = sorted(k for k in set(around) | set(around_after) if around.get(k) != around_after.get(k))
    need(not changed, f'{len(changed)} neighbouring files changed: ' + str([k for k in changed if 'Windows/' in k][:8]))
    need(not state_after['hibernated'] and (forced_off or state_after['registry_clean']), 'the hive on the card is not clean')
    (WORK / 'writing.json').unlink(missing_ok=True)
    if going_on and not remove:                          # what the earlier start had planned
        cs = there['control_sets'][0]
        todo = plan(cs, there[cs]['driver_key'])
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-gpu-1{'-restore' if remove else ''}.json"
    result = dict(
        kind='card write, host side; the owner said: ' + ('restore' if remove else '签名并写卡'), time=stamp,
        device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
        method='new files; of the SYSTEM hive only the changed blocks, header last; fsync, real unmount, read-only mount, read back byte by byte',
        after_a_forced_power_off=forced_off, file_system_repaired=bool(repair), went_on_after_a_break=going_on, files_before=before, files=after,
        registry=there, registry_plan={k: sorted(v) for k, v in todo.items()},
        system_hive=dict(before=base.sha256(now).hexdigest(), after=base.sha256(new).hexdigest(), blocks_of_4096_written=written),
        neighbours_unchanged=len(around),
        source=dict(sign_receipt_sha256=sha_file(SIGN_RECEIPT), driver_receipt_sha256=sha_file(DRIVER / 'receipt.json')),
        local_copies_of_the_hive=os.path.relpath(WORK, ROOT) + ' (this computer only, mode 600)', undo='card.py remove',
        not_changed='every other driver, certificate stores, driver store, INF, CAT, boot configuration, ESP',
        firmware="NETB_img.bin is NVIDIA's file out of this tablet's own Android, unchanged; it is only on this computer and on the owner's card",
        card_py_sha256=sha_file(__file__), shared_card_py_sha256=[sha_file(base.__file__), sha_file(desk.__file__)], board='not contacted')
    with open(receipt, 'x') as f:
        f.write(json.dumps(result, indent=1, ensure_ascii=False) + '\n')
    print('OK:', os.path.relpath(receipt, ROOT), sha_file(receipt))
    for name, x in after.items():
        print(f"  {name}: " + (f"{x['bytes']} bytes {x['sha256'][:16]}" if x else 'not there'))
    print(f'  registry: {written} blocks written, {json.dumps(there[there["control_sets"][0]])}')
    print(f'  {len(around)} neighbours unchanged; registry clean: {state_after["registry_clean"]}')


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    for cmd, flag in (('look', None), ('install', '--owner-said-sign-and-write'), ('results', None), ('remove', '--owner-said-restore')):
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
        change(a.device, a.cmd == 'remove', getattr(a, 'after_forced_off', False), getattr(a, 'repair_file_system', False))


if __name__ == '__main__':
    main()

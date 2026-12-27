#!/usr/bin/python3 -B
"""Make a stop screen of Windows tell its four parameters and stay (card in the computer, tablet not involved).

  card.py try    --copy SYSTEM                                   on a private copy only: what would change; the card is not needed
  card.py check  --device /dev/sdX                               read-only: everything that write does before it writes
  card.py write  --device /dev/sdX --owner-said-write            the two values
  card.py remove --device /dev/sdX --owner-said-restore          as before

Two values in Control\\CrashControl of the SYSTEM hive, nothing else:
  AutoReboot         1 -> 0    the screen stays until the power key is held; before, the tablet started again by itself
  DisplayParameters  new, 1    the four numbers behind the stop code stand in the upper left corner
No dump can be written on this tablet (event 46 at every start), so a photo of these numbers is all that a stop leaves.
Neither value touches a policy, a signature or a driver.

Nothing is written unless Windows was shut down completely and the registry is clean. The hive is edited on a copy; the whole tree is
compared, and it may differ in exactly these values. Only the blocks of 4 KiB that differ are written, the header last; then real
unmount, read-only mount, the hive is read back and the neighbours are compared.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
spec = importlib.util.spec_from_file_location('mocha_display_card_1', TRIAD / 'display-card-1/card.py')
shown = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shown)                  # its Mounted writes out this volume only
gpu, base, desk, need = shown.gpu, shown.base, shown.desk, shown.need
gpu.PLACES, gpu.WORK = [], ROOT / 'build/windows-triad-r7/card-stop-screen-1'
DWORD = 4
BEFORE, AFTER = {'AutoReboot': 1, 'DisplayParameters': None}, {'AutoReboot': 0, 'DisplayParameters': 1}


def raw(number):
    return DWORD, number.to_bytes(4, 'little')


def tree(path):
    """key -> values, the whole hive"""
    hive, out = gpu.open_hive(path), {}

    def walk(node, name):
        need(name not in out, 'two keys of one name: ' + name)
        out[name] = gpu.values_of(hive, node)
        for child in hive.node_children(node):
            walk(child, name + '\\' + hive.node_name(child))
    walk(hive.root(), '')
    return out


def edit(old, remove):
    """The new hive, and the control sets it changes."""
    want, have = (BEFORE, AFTER) if remove else (AFTER, BEFORE)
    with tempfile.TemporaryDirectory(prefix='mocha-stop-screen-', dir='/var/tmp') as tmp:
        a, b = Path(tmp) / 'old', Path(tmp) / 'new'
        for p in (a, b):
            with open(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
                f.write(old)
        need(desk.hive_header(old)['clean'], 'the registry is not clean; nothing written')
        hive = gpu.open_hive(b, write=True)
        _, sets = desk.control_sets(hive)
        for cs in sets:
            node = gpu.node_of(hive, f'\\{cs}\\Control\\CrashControl')
            need(node, 'no CrashControl in ' + cs)
            values = gpu.values_of(hive, node)
            for name, number in have.items():
                need(values.get(name) == (None if number is None else raw(number)), f'{cs}: {name} is {values.get(name)}, not {number}; nothing written')
            for name, number in want.items():
                if number is None:
                    values.pop(name, None)
                else:
                    values[name] = raw(number)
            hive.node_set_values(node, [dict(key=k, t=t, value=v) for k, (t, v) in values.items()])
        hive.commit(str(b))
        new, was, now = b.read_bytes(), tree(a), tree(b)
        for cs in sets:                                         # what is expected, told independently of the edit above
            key = f'\\{cs}\\Control\\CrashControl'
            for name, number in want.items():
                was[key].pop(name, None)
                if number is not None:
                    was[key][name] = raw(number)
        need(was == now, 'the edited registry differs in more than the two values; nothing written')
    need(desk.hive_header(new)['clean'] and len(new) >= len(old), 'the edited registry is not sound; nothing written')
    return new, sets, len(now)


def differ(old, new):
    size = max(len(old), len(new))
    return sum(a != b for a, b in zip(gpu.blocks(old, size), gpu.blocks(new, size)))


def change(device, remove, only_check):
    disk, _, part = desk.card(device)
    with gpu.Mounted(part['path'], readonly=True) if only_check else shown.Mounted(part['path'], readonly=True) as root:
        state, around = base.windows_state(root), gpu.neighbours(root)
        need(not state['hibernated'] and state['registry_clean'], 'Windows was not shut down completely; nothing written')
        now = gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes()
    new, sets, keys = edit(now, remove)
    if only_check:
        print(f'ready: {differ(now, new)} blocks of 4 KiB would change in {sets}; {keys} keys compared; {len(around)} neighbours')
        return
    gpu.keep('SYSTEM.old', now)
    gpu.keep('SYSTEM.new', new)
    with shown.Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        hive = gpu.find(root, gpu.CONFIG, 'SYSTEM')
        need(hive.read_bytes() == now, 'the registry changed since the check; nothing written')
        written = gpu.write_blocks(hive, now, new)
    with shown.Mounted(part['path'], readonly=True) as root:
        need(gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes() == new, 'READ BACK DIFFERS: the SYSTEM hive; the old one is ' + str(gpu.WORK / 'SYSTEM.old'))
        after, around_after = base.windows_state(root), gpu.neighbours(root)
    changed = sorted(k for k in set(around) | set(around_after) if around.get(k) != around_after.get(k))
    need(not changed, f'{len(changed)} neighbouring files changed: {changed[:8]}')
    need(after['registry_clean'], 'the registry on the card is not clean')
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-stop-screen-1{'-restore' if remove else ''}.json"
    with open(receipt, 'x') as f:
        f.write(json.dumps(dict(
            kind='card write, host side: two values of CrashControl; the owner said: ' + ('restore' if remove else 'yes, write them'), time=stamp,
            device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)", control_sets=sets,
            values=dict(before=AFTER if remove else BEFORE, after=BEFORE if remove else AFTER),
            method='only the changed blocks of the SYSTEM hive, header last; fsync, real unmount, read-only mount, read back byte by byte',
            system_hive=dict(before=base.sha256(now).hexdigest(), after=base.sha256(new).hexdigest(), blocks_of_4096_written=written, keys_compared=keys),
            neighbours_unchanged=len(around), local_copies_of_the_hive=os.path.relpath(gpu.WORK, ROOT) + ' (this computer only, mode 600)',
            undo='card.py remove', card_py_sha256=shown.sha_file(__file__), board='not contacted'), indent=1, ensure_ascii=False) + '\n')
    print('OK:', os.path.relpath(receipt, ROOT), shown.sha_file(receipt))
    print(f'  registry: {written} blocks written, read back; {len(around)} neighbours unchanged')


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    sub.add_parser('try').add_argument('--copy', type=Path, required=True)
    for cmd, flag in (('check', None), ('write', '--owner-said-write'), ('remove', '--owner-said-restore')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        if flag:
            p.add_argument(flag, dest='said', action='store_true', required=True)
    a = cli.parse_args()
    if a.cmd == 'try':
        old = a.copy.read_bytes()
        new, sets, keys = edit(old, False)
        back, _, _ = edit(new, True)
        print(f'{sets}: {differ(old, new)} blocks of 4 KiB would change, {keys} keys compared, only the two values differ; taking it back works')
        for wrong, remove in ((new, False), (old, True)):       # what is there already, and what is not there
            try:
                edit(wrong, remove)
            except (SystemExit, Exception) as e:
                print('  refused:', e)
            else:
                raise SystemExit('was not refused')
    else:
        change(a.device, a.cmd == 'remove', a.cmd == 'check')


if __name__ == '__main__':
    main()

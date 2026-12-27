#!/usr/bin/python3 -B
"""Put the TF card's driver of ../sd-once-1 (signed by sign.py) on the card, or an older one back. The card is in the computer; the
tablet is not involved.

  card.py look    --device /dev/sdX                               read-only: what is on the card now
  card.py check   --device /dev/sdX                               read-only: everything that write does before it writes
  card.py write   --device /dev/sdX --owner-said-write            copies the driver on the card to this computer, then swaps it
  card.py results --device /dev/sdX                               read-only: after a test, what the driver has written into the log
  card.py restore --device /dev/sdX --owner-said-restore          the driver of ../sd-speed-1 again, as it was before this write
          [--original]                                            instead of that: the driver 0.2.1.0 from before 2026-12-27
          [--after-forced-off [--repair-file-system]]             see ../sd-card-1/card.py

One file changes: mochasd3.sys in System32\\drivers. The registry is not touched, so the value "Speed" stays as the owner has set it on the
tablet. The driver store on the card still has 0.2.1.0. The parts that both scripts need come from ../sd-card-1/card.py, which is not changed.
Nothing is written unless Windows was shut down completely and the file on the card is one of these three, or a write between them that broke
off. After writing: real unmount, read-only mount, read back, registry and neighbours compared.
"""
import argparse
import ctypes
import importlib.util
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('mocha_sd_card_1', HERE.parent / 'sd-card-1/card.py')
one = importlib.util.module_from_spec(spec)
spec.loader.exec_module(one)
gpu, base, desk, need, sha, sha_file, TRIAD, ROOT, NAME = one.gpu, one.base, one.desk, one.need, one.sha, one.sha_file, one.TRIAD, one.ROOT, one.NAME
WORDS = '签名并写卡'
LAST = one.new_driver()                                          # signed for the first write; read with the paths of that script
one.DRIVER, one.SIGN_RECEIPT, one.WORK = TRIAD / 'sd-once-1', HERE / 'sign-receipt.json', ROOT / 'build/windows-triad-r7/card-sd-2'
BEFORE = one.WORK / 'before'
VERSIONS = {'sd-once-1': one.new_driver(), 'sd-speed-1': LAST, '0.2.1.0': one.old_driver()}
FIRST_WRITE = TRIAD / '2026-12-27T195740+0800-card-sd-speed-1.json'
need([x['sha256'] for x in json.loads(FIRST_WRITE.read_text())['after']['files'].values()] == [sha(LAST)], 'the first write put another file on the card')
name_of = {sha(data): name for name, data in VERSIONS.items()}


class Mounted(desk.Mounted):
    """The shared one calls os.sync(), which waits for every disk of this computer; it hung on 2026-12-27 because of another program's
    loop device, with nothing written to the card yet. Here only the card's own volume is written out."""

    def __exit__(self, *exc):
        point = os.open(self.point, os.O_RDONLY)
        try:
            synced = self.readonly or not ctypes.CDLL(None, use_errno=True).syncfs(point)
        finally:
            os.close(point)
        for _ in range(40):                                      # the desktop opens a new volume in its file manager, for a moment
            r = subprocess.run(['udisksctl', 'unmount', '-b', self.part, '--no-user-interaction'], capture_output=True, text=True)
            if not r.returncode:
                break
            time.sleep(0.5)
        need(not r.returncode, 'STILL MOUNTED, do not pull the card: ' + (r.stderr or r.stdout).strip())
        need(synced, 'the card reported an error while writing')
        return False


one.Mounted = gpu.Mounted = Mounted


def known(content):
    return any(one.ours(content, a, b) for a, b in itertools.combinations(VERSIONS.values(), 2))


def back_up(content):
    """The driver as it is on the card; copied once, compared every time."""
    need(content == LAST, 'the driver on the card is not that of the first write; nothing written')
    copy = BEFORE / NAME
    if not copy.exists():
        BEFORE.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        folder = os.open(BEFORE, os.O_RDONLY)                    # not os.sync(): that waits for everything else this computer writes
        os.fsync(folder)
        os.close(folder)
    need(copy.read_bytes() == content, 'the copy on this computer is not the same; nothing written')
    return {NAME: sha_file(copy)}


def change(device, to='sd-once-1', forced_off=False, repair=False, only_check=False):
    back, data = to != 'sd-once-1', VERSIONS[to]
    need(not repair or forced_off, 'the file system is repaired only after a forced power-off')
    disk, _, part = desk.card(device)
    hive = lambda root: gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes()
    with Mounted(part['path'], readonly=True) as root:
        before, around, registry, content = one.see(root), gpu.neighbours(root), sha(hive(root)), one.driver_file(root).read_bytes()
        state = before['windows']
        need(not state['hibernated'], 'Windows is hibernated on this card; nothing written')
        need(forced_off or state['registry_clean'], 'Windows was not shut down completely; nothing written')
        need(before['free_bytes'] > 64 << 20, 'less than 64 MiB free; nothing written')
        need(known(content), 'the driver on the card is none of ours; nothing written')
        if not back:
            need(all(x['start'] in (0, 3) and x['image'].casefold().endswith('system32\\drivers\\' + NAME) and x['speed'] in (None, 0, 1, 2, 3) for x in before['service'].values()),
                 f'the service is not as expected: {before["service"]}')
        if only_check:
            need(content == LAST, f'on the card: {name_of.get(sha(content), "a broken-off write")}')
            print('ready:', len(content), 'bytes', sha(content)[:16], '->', len(data), 'bytes', sha(data)[:16], '|', len(around), 'neighbours |', json.dumps(before['service']))
            return
        need(content != data, 'it is on the card already; nothing written')
        copies = {NAME: sha_file(BEFORE / NAME)} if back else back_up(content)
    if repair:
        gpu.repair_file_system(part['path'])
    with Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        path = one.driver_file(root)
        if forced_off:                                           # Linux has just finished what the log of the file system had left open
            around, registry = gpu.neighbours(root), sha(hive(root))
        need(path.read_bytes() == content and sha(hive(root)) == registry, 'the card changed since the check; nothing written')
        gpu.put(path, data)
    with Mounted(part['path'], readonly=True) as root:
        after, around_after = one.see(root), gpu.neighbours(root)
        need(one.driver_file(root).read_bytes() == data, 'READ BACK DIFFERS: ' + NAME)
        need(sha(hive(root)) == registry, 'READ BACK DIFFERS: the registry')
    changed = sorted(k for k in set(around) | set(around_after) if around.get(k) != around_after.get(k))
    need(not changed, f'{len(changed)} neighbouring files changed: {changed[:8]}')
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-sd-once-1{'-restore' if back else ''}.json"
    with open(receipt, 'x') as f:
        f.write(json.dumps(dict(
            kind='card write, host side; the owner said: ' + ('restore' if back else WORDS), time=stamp,
            device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)", driver={'from': name_of.get(sha(content), 'a broken-off write'), 'to': to},
            method='overwritten in place, fsync, real unmount, read-only mount, read back byte by byte', after_a_forced_power_off=forced_off, file_system_repaired=bool(repair),
            before=before, after=after, system_hive_unchanged=registry, neighbours_unchanged=len(around),
            copies_of_the_old_files=dict(folder=os.path.relpath(BEFORE, ROOT) + ' (this computer only)', sha256=copies),
            sign_receipt_sha256=sha_file(one.SIGN_RECEIPT), driver_receipt_sha256=sha_file(one.DRIVER / 'receipt.json'), check_sha256=sha_file(one.DRIVER / 'check.json'),
            undo='card.py restore, with --original for 0.2.1.0', not_changed='registry with the value "Speed", driver store, every other driver, certificate stores, INF, CAT, boot configuration, ESP, D:',
            tested='on the computer only; this driver has never run in any Windows before this write',
            card_py_sha256=sha_file(__file__), shared_card_py_sha256=[sha_file(m.__file__) for m in (one, gpu, base, desk)], board='not contacted'), indent=1, ensure_ascii=False) + '\n')
    print('OK:', os.path.relpath(receipt, ROOT), sha_file(receipt))
    for name, x in after['files'].items():
        print(f"  {name}: {x['bytes']} bytes {x['sha256'][:16]} ({to})")
    print(f"  registry unchanged; {len(around)} neighbours unchanged; registry clean: {after['windows']['registry_clean']}; the driver before is in {os.path.relpath(BEFORE, ROOT)}")


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    for cmd, flag in (('look', None), ('check', None), ('write', '--owner-said-write'), ('results', None), ('restore', '--owner-said-restore')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        if flag:
            p.add_argument(flag, dest='said', action='store_true', required=True)
        if cmd == 'restore':
            for more in ('--original', '--after-forced-off', '--repair-file-system'):
                p.add_argument(more, action='store_true')
    a = cli.parse_args()
    if a.cmd == 'look':
        one.look(a.device)
    elif a.cmd == 'results':
        one.DRIVER = TRIAD / 'sd-speed-1'                        # log.py is there
        one.results(a.device)
    elif a.cmd == 'restore':
        change(a.device, '0.2.1.0' if a.original else 'sd-speed-1', a.after_forced_off, a.repair_file_system)
    else:
        change(a.device, only_check=a.cmd == 'check')


if __name__ == '__main__':
    main()

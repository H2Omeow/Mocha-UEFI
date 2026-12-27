#!/usr/bin/python3 -B
"""Put the WLAN driver with the repaired signal strength (../wifi-signal-1, signed by sign.py) on the TF card, or the old one back. The card is in the
computer; the tablet is not involved.

  card.py look    --device /dev/sdX                               read-only: what is on the card now
  card.py check   --device /dev/sdX                               read-only: everything that write looks at before it writes
  card.py write   --device /dev/sdX --owner-said-sign-and-write   keeps the old driver on this computer, then swaps it
  card.py restore --device /dev/sdX --owner-said-restore          the old driver again

One driver changes, MochaWlan.sys, in its two places: System32\\drivers, from where Windows loads it, and the driver store. The other
two WLAN drivers stay, and have to be those it was made for. Nothing is written unless Windows was shut down completely and both files
are the old driver, the new one, or a write between the two that broke off; the same command then goes on. After writing: real unmount, read-only mount, read back, and the
registry and the neighbours are compared. The reading parts are those of ../wifi-card-1/card.py.
"""
import argparse
import ctypes
import importlib.util
import json
import os
from pathlib import Path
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

NAME, DRIVER, SIGN_RECEIPT = 'MochaWlan.sys', TRIAD / 'wifi-signal-1', HERE / 'sign-receipt.json'
WORK = ROOT / 'build/windows-triad-r7/card-wifi-6'
OLD = 'fbcc2f1e95a5249be8598110911c3c5a83e10817ad98b090ed633c9b8528e5a9'          # ../wifi-card-4, on the card since 2026-12-26
PARTNERS = {'mochawifi.sys': ('f21d04167dc0a382fece84fdaa9fafb5be6c235b99b099eb7dbdf32cf0d28b3f',       # ../wifi-card-5
                              'c7d05a8dd3072b937577bd16350308d476a0a2c5ad76c1e2dcdf379a14d28fe7'),      # ../wifi-card-2: the way back of ../wifi-card-5
            'MochaSdio.sys': ('dc2d0fd4418591be7471d02335009e2ba91dc27c24ba44598129513378b99ded',)}     # ../wifi-card-4
base.SWAP = {NAME: dict(old=OLD, store='mochawlan.inf_arm_39855a0198d4d649')}
sha = lambda data: base.sha256(data).hexdigest()


class Mounted(desk.Mounted):
    """As in ../sd-card-2/card.py: the shared one calls os.sync(), which waits for every disk of this computer. Here only the card's own
    volume is written out."""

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


def new_driver():
    signed, receipt, checks = (json.loads(p.read_text()) for p in (SIGN_RECEIPT, DRIVER / 'receipt.json', DRIVER / 'checks.json'))
    d = signed['drivers'][NAME]
    data = (ROOT / signed['directory'] / NAME).read_bytes()
    need(sha(data) == d['sha256'] and d['everything_else_unchanged'] and d['unsigned_sha256'] == receipt['files'][NAME]['sha256'] == checks['files_sha256'][NAME],
         'the signed driver is not the checked one')
    return data


def see(root):
    need(all(p.stat().st_nlink == 1 for p in base.paths(root, NAME)), 'the driver has a second name')
    return dict(windows=base.windows_state(root), files=base.drivers(root))


def ours(now, old, new):
    """The old driver, the new one, or a write from one to the other that broke off."""
    size = max(len(old), len(new))
    return len(now) <= size and all(n in (a, b) for n, a, b in zip(*(gpu.blocks(x.ljust(size, b'\0'), size) for x in (now, old, new))))


def old_driver(root):
    """The copy on this computer; made from the card once."""
    keep = WORK / 'before' / NAME
    if not keep.exists():
        data = next((p.read_bytes() for p in base.paths(root, NAME) if sha_file(p) == OLD), None)
        need(data, 'the old driver is not on the card, so there is nothing to go back to; nothing written')
        keep.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(os.open(keep, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    need(sha_file(keep) == OLD, 'the copy of the old driver on this computer changed; nothing written')
    return keep.read_bytes()


def change(device, back=False, only_check=False):
    new = None if only_check and not SIGN_RECEIPT.exists() else new_driver()
    disk, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        before, around = see(root), base.neighbours(root)
        state = before['windows']
        need(not state['hibernated'], 'Windows is hibernated on this card; nothing written')
        need(state['registry_clean'], 'Windows was not shut down completely; start it once and shut it down; nothing written')
        there = {k.casefold(): v for k, v in around.items()}
        for name, fits in PARTNERS.items():
            need(there.get(f'windows/system32/drivers/{name}'.casefold()) in fits, f'{name} on the card is not the one this driver was made for; nothing written')
        content = [p.read_bytes() for p in base.paths(root, NAME)]
        if only_check:
            need(all(sha(x) == OLD for x in content), 'the driver on the card is not the known old one')
            print('ready:', OLD[:16], 'in two places ->', sha(new)[:16] if new else 'not signed yet', '|', len(around), 'neighbours')
            return
        old = old_driver(root)
        need(all(ours(x, old, new) for x in content), 'the driver on the card is neither the old one nor the new one; nothing written')
    data = old if back else new
    need(any(x != data for x in content), 'it is on the card already; nothing written')
    with Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        need([p.read_bytes() for p in base.paths(root, NAME)] == content, 'the card changed since the check; nothing written')
        for path in reversed(base.paths(root, NAME)):           # the one that Windows loads comes last
            if path.read_bytes() != data:
                base.overwrite(path, data)
    with Mounted(part['path'], readonly=True) as root:
        after, around_after = see(root), base.neighbours(root)
        need(all(p.read_bytes() == data for p in base.paths(root, NAME)), 'READ BACK DIFFERS: ' + NAME)
    changed = sorted(k for k in set(around) | set(around_after) if around.get(k) != around_after.get(k))
    need(not changed and after['windows'] == state, f'{len(changed)} neighbouring files changed: {changed[:8]}')
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-wifi-6{'-restore' if back else ''}.json"
    with open(receipt, 'x') as f:
        f.write(json.dumps(dict(
            kind='card write, host side; the owner said: ' + ('restore' if back else '签名并写卡'), time=stamp,
            device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
            method='overwritten in place, fsync, real unmount, read-only mount, read back byte by byte', before=before, after=after,
            neighbours_unchanged=len(around), local_copy_of_the_old_file=os.path.relpath(WORK / 'before', ROOT) + ' (this computer only, mode 600)',
            sign_receipt_sha256=sha_file(SIGN_RECEIPT), driver_receipt_sha256=sha_file(DRIVER / 'receipt.json'), checks_sha256=sha_file(DRIVER / 'checks.json'),
            undo='card.py restore', not_changed='registry, certificate stores, INF, CAT, boot configuration, ESP, every other driver',
            known='The catalogue of the package does not match the file, as before; it carries its own signature.',
            tested='on the computer only; this driver has never run in any Windows before this write',
            card_py_sha256=sha_file(__file__), shared_card_py_sha256=[sha_file(m.__file__) for m in (gpu, base, desk)],
            board='not contacted'), indent=1, ensure_ascii=False) + '\n')
    print('OK:', os.path.relpath(receipt, ROOT), sha_file(receipt))
    print(f'  {NAME}: {len(data)} bytes {sha(data)[:16]} in two places; {len(around)} neighbours unchanged')


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    for cmd, flag in (('look', None), ('check', None), ('write', '--owner-said-sign-and-write'), ('restore', '--owner-said-restore')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        if flag:
            p.add_argument(flag, dest='said', action='store_true', required=True)
    a = cli.parse_args()
    if a.cmd == 'look':
        _, _, part = desk.card(a.device)
        with Mounted(part['path'], readonly=True) as root:
            print(json.dumps(see(root), indent=1))
    else:
        change(a.device, a.cmd == 'restore', a.cmd == 'check')


if __name__ == '__main__':
    main()

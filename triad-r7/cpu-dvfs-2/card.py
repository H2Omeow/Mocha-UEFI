#!/usr/bin/python3 -B
"""Exchange the processor driver on the TF card for the second one (card in the computer, tablet not involved).

  card.py look    --device /dev/sdX                                  read-only: what is on the card now
  card.py check   --device /dev/sdX                                  read-only: everything that install does before it writes
  card.py install --device /dev/sdX --owner-said-sign-and-write      the three files of this step in place of those of the first
  card.py results --device /dev/sdX                                  read-only: what the test program has written down
  card.py back    --device /dev/sdX --owner-said-restore             the three files of the first step again

Three files are written and nothing else: mochacpu.sys in System32\\drivers, cputest.exe and CPU-TEST.cmd in MochaCpu. The registry is not
written: the service "mochacpu" of ../cpu-dvfs-1/card.py stays as it is. It starts on demand (Start = 3), and nothing demands it but
CPU-TEST.cmd, so Windows never loads the driver on its own. (Its display name still says "reads only".) To take everything off the card:
../cpu-dvfs-1/card.py remove.

Nothing is written unless Windows was shut down completely, the service is there, and the files are those of the other step. If the write
breaks off, the same command goes on, and the opposite one takes back what was done. Then real unmount, read-only mount, everything is
read back and the neighbours are compared, the registry among them.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
FIRST, FIRST_SHA = HERE.parent / 'cpu-dvfs-1', '920a2abaaa0209c80e43bc4df769d606d6bd93df94554bb005880e900c2fbe93'
if hashlib.sha256((FIRST / 'card.py').read_bytes()).hexdigest() != FIRST_SHA:
    raise SystemExit('FAIL: unexpected ../cpu-dvfs-1/card.py')
spec = importlib.util.spec_from_file_location('mocha_cpu_card_1', FIRST / 'card.py')
one = importlib.util.module_from_spec(spec)
spec.loader.exec_module(one)
gpu, base, desk, need, sha_file = one.gpu, one.base, one.desk, one.need, one.sha_file
TRIAD, ROOT = one.TRIAD, one.ROOT
FIRST_BUILT, FIRST_SIGNED = one.BUILT, one.SIGN_RECEIPT
gpu.WORK = ROOT / 'build/windows-triad-r7/card-cpu-2'            # this computer only
sha = lambda b: hashlib.sha256(b).hexdigest()                   # noqa: E731


def files(second):
    """The three files of one step, compared with its receipts by the function of the first."""
    one.HERE, one.BUILT, one.SIGN_RECEIPT = ((HERE, ROOT / 'build/windows-triad-r7/cpu-dvfs-2', HERE / 'sign-receipt.json') if second
                                             else (FIRST, FIRST_BUILT, FIRST_SIGNED))
    return one.files()


def change(card, back=False, only_check=False):
    old, new, marker = files(back), files(not back), gpu.WORK / 'writing'     # in this order: one.SIGN_RECEIPT is then that of the new ones
    disk, _, part = desk.card(card)

    def state(root):
        """Everything that must stay as it is, the registry too."""
        return dict(gpu.neighbours(root), hive=sha(gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes()))
    with one.Mounted(part['path'], readonly=True) as root:
        windows, before, around = base.windows_state(root), gpu.present(root), state(root)
        need(not windows['hibernated'], 'Windows is hibernated on this card; nothing written')
        need(windows['registry_clean'], 'Windows was not shut down completely; nothing written')
        need(shutil.disk_usage(root).free > 64 << 20, 'less than 64 MiB free; nothing written')
        tmp, copy = gpu.private_copy(root)
        with tmp:
            entered = one.registry(copy)
    need(all(entered[cs]['start'] == 3 for cs in entered['control_sets']), 'the service of the first step is not there; nothing written')
    for (folder, name), data in new.items():
        there = before['/'.join((*folder, name))]
        need(there, name + ' is not on the card; nothing written')
        need(marker.exists() or there['sha256'] in (sha(data), sha(old[folder, name])), name + ' has another content; nothing written')
    todo = [k for k, data in new.items() if before['/'.join((*k[0], k[1]))]['sha256'] != sha(data)]
    need(todo, 'these files are on the card already; nothing written')
    if only_check:
        print('ready:', len(todo), 'files,', len(around), 'neighbours')
        return
    gpu.WORK.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker.write_text(desk.now())
    with one.Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        need(state(root) == around, 'the card changed since the check; nothing written')
        for folder, name in todo:
            gpu.put(gpu.find(root, folder, name), new[folder, name])
    with one.Mounted(part['path'], readonly=True) as root:
        for (folder, name), data in new.items():
            need(gpu.find(root, folder, name).read_bytes() == data, 'READ BACK DIFFERS: ' + name)
        after, around_after = gpu.present(root), state(root)
    changed = sorted(k for k in set(around) | set(around_after) if around.get(k) != around_after.get(k))
    need(not changed, f'{len(changed)} neighbouring files changed: {changed[:8]}')
    marker.unlink()
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-cpu-2{'-back' if back else ''}.json"
    with open(receipt, 'x') as f:
        f.write(json.dumps(dict(
            kind='card write, host side; the owner said: ' + ('restore' if back else '签名并写卡'), time=stamp,
            device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
            method='three files in place; fsync, real unmount, read-only mount, read back byte by byte', files_before=before, files=after,
            service=entered, system_hive_unchanged=around['hive'], neighbours_unchanged=len(around),
            sign_receipt_sha256=sha_file(one.SIGN_RECEIPT),
            driver_receipt_sha256=sha_file((FIRST if back else HERE) / 'receipt.json'),
            undo='card.py ' + ('install' if back else 'back') + ', or ../cpu-dvfs-1/card.py remove',
            not_changed='registry, every other driver, certificate stores, driver store, INF, CAT, boot configuration, ESP, D:',
            card_py_sha256=sha_file(__file__), shared_card_py_sha256=[sha_file(m.__file__) for m in (one, gpu, base, desk)],
            board='not contacted'), indent=1, ensure_ascii=False) + '\n')
    print('OK:', os.path.relpath(receipt, ROOT), sha_file(receipt))
    for name, x in after.items():
        print(f"  {name}: {x['bytes']} bytes {x['sha256'][:16]}")
    print(f'  {len(around)} neighbours and the registry unchanged')


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    for cmd, flag in (('look', None), ('check', None), ('install', '--owner-said-sign-and-write'), ('results', None), ('back', '--owner-said-restore')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        if flag:
            p.add_argument(flag, dest='said', action='store_true', required=True)
    a = cli.parse_args()
    if a.cmd in ('look', 'results'):
        getattr(one, a.cmd)(a.device)
    else:
        change(a.device, a.cmd == 'back', a.cmd == 'check')


if __name__ == '__main__':
    main()

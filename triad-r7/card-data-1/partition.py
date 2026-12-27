#!/usr/bin/python3 -B
"""Give the unused rest of the Windows card to a data partition, D:. The desktop's udisks does it; the other partitions are not opened.

  partition.py look   --device /dev/sdX
  partition.py create --device /dev/sdX --owner-asked     make partition 4 behind Windows, up to 1 MiB before the end; not formatted
  partition.py remove --device /dev/sdX --owner-asked     take it away again, with everything on it

The owner wants no NTFS there (2026-12-27): the scripts that write drivers accept a card with one NTFS volume only. Windows formats it, as exFAT.
"""
import argparse
import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
spec = importlib.util.spec_from_file_location('desk4card', HERE.parent / 'cpu-ap-desk4/card.py'); desk = importlib.util.module_from_spec(spec); spec.loader.exec_module(desk)
PRIVATE = ROOT / 'build/windows-triad-r7/card-data-1'
MIB = 1 << 20
DATA = 'ebd0a0a2-b9e5-4433-87c0-68b6b72699c7'                   # "basic data": Windows gives it a letter
KNOWN = [(1, 1048576, 209715200), (2, 210763776, 134217728), (3, 344981504, 16833839104)]
START, END = 344981504 + 16833839104, desk.CARD_BYTES - MIB     # the second copy of the table is in the last 33 sectors
BUS, NODE = 'org.freedesktop.UDisks2', '/org/freedesktop/UDisks2/block_devices/'


def busctl(*a):
    r = subprocess.run(['busctl', '--system', '--json=short', *a], capture_output=True, text=True)
    desk.need(r.returncode == 0, 'udisks: ' + (r.stderr or r.stdout).strip())
    return json.loads(r.stdout) if r.stdout.strip() else None


def table(device):
    """What udisks says of every partition, by number."""
    out = {}
    for p in desk.card(device)[1]:
        one = json.loads(subprocess.run(['busctl', '--system', '--json=short', 'call', BUS, NODE + Path(p['path']).name, 'org.freedesktop.DBus.Properties', 'GetAll', 's', BUS + '.Partition'],
                                        check=True, capture_output=True, text=True).stdout)['data'][0]
        out[one['Number']['data']] = {k: one[k]['data'] for k in ('Offset', 'Size', 'Type', 'Name', 'UUID', 'Flags')} | dict(mounted=p.get('mountpoint'), fs=p.get('fstype'))
    return dict(sorted(out.items()))


def public(t):
    return {n: {k: v for k, v in p.items() if k != 'UUID'} for n, p in t.items()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('what', choices=('look', 'create', 'remove')); ap.add_argument('--device', required=True); ap.add_argument('--owner-asked', action='store_true')
    a = ap.parse_args(); before = table(a.device); name = Path(a.device).name
    desk.need([(n, p['Offset'], p['Size']) for n, p in before.items() if n < 4] == KNOWN and set(before) <= {1, 2, 3, 4}, 'the table is not the expected one; nothing written')
    if a.what == 'look':
        return print(json.dumps(public(before), indent=1, ensure_ascii=False))
    desk.need(a.owner_asked, 'the owner has to ask for it; nothing written'); desk.need(not any(p['mounted'] for p in before.values()), 'a volume of the card is mounted; nothing written')
    desk.need((4 in before) == (a.what == 'remove'), 'partition 4 is ' + ('there already' if 4 in before else 'not there') + '; nothing written')
    stamp = desk.now(); PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True); keep = PRIVATE / f'table-before-{stamp}.json'; keep.write_text(json.dumps(before, indent=1)); keep.chmod(0o600)
    if a.what == 'create': busctl('call', BUS, NODE + name, BUS + '.PartitionTable', 'CreatePartition', 'ttssa{sv}', str(START), str(END - START), DATA, 'Data', '0')
    else: busctl('call', BUS, NODE + name + '4', BUS + '.Partition', 'Delete', 'a{sv}', '0')
    subprocess.run(['sync']); time.sleep(1); after = table(a.device)
    desk.need({n: p for n, p in after.items() if n < 4} == {n: p for n, p in before.items() if n < 4}, 'WARNING: partitions 1 to 3 differ from before: ' + str(keep))
    if a.what == 'create':
        p = after.get(4) or {}; desk.need((p.get('Offset'), p.get('Size'), p.get('Type'), p.get('Name'), p.get('fs')) == (START, END - START, DATA, 'Data', None), f'WARNING: partition 4 is not as wanted: {p}')
    else: desk.need(set(after) == {1, 2, 3}, 'WARNING: partition 4 is still there')
    receipt = HERE.parent / f'{stamp}-card-data-1.json'
    receipt.write_text(json.dumps(dict(kind='card write', done=a.what, at=stamp, asked_by_the_owner=True, script_sha256=desk.sha_file(Path(__file__)), card_bytes=desk.CARD_BYTES, before=public(before), after=public(after),
                                       partitions_1_to_3='unchanged, not opened', file_system='none yet: Windows on the tablet is to format it as exFAT', table_before='kept on this computer, not in this file'), indent=1, ensure_ascii=False) + '\n')
    print(json.dumps(public(after), indent=1, ensure_ascii=False)); print('receipt', receipt.name)


if __name__ == '__main__':
    main()

#!/usr/bin/python3 -B
"""Put the third screen driver (../display-modes-3) and the repaired Direct3D half with its test program (../gpu-direct3d) on the TF card.
The card is in the computer; the tablet is not involved.

  card.py look    --device /dev/sdX                                      read-only: what is on the card now
  card.py check   --device /dev/sdX [--only PART]                        read-only: everything that write does before it writes
  card.py write   --device /dev/sdX [--only PART] --owner-said-sign-and-write
  card.py results --device /dev/sdX                                      read-only: after a test, what the drivers have written down
  card.py restore --device /dev/sdX [--only PART] --owner-said-restore   the second screen driver again, our test files away

PART: "screen" overwrites Windows\\System32\\drivers\\mochadisp.sys, the file of ../gpu-card-2, with the third version. "direct3d" does the
same with the test files in C:\\MochaGpu; nothing in the Windows folder is touched for it, and nothing starts by itself. Without --only: both.
The second screen driver never got the screen: with it, Microsoft's driver has it.

The registry is not touched: the service entry of ../display-card-1 stays, and it must be as that put it there. Nothing is written unless
Windows was shut down completely and every file has the expected content. If a write breaks off, the same command goes on. After writing:
real unmount, read-only mount, read back, registry and neighbours compared.
If Windows had to be stopped by force, restore refuses; then ../display-card-1/card.py remove --after-forced-off takes the screen driver away,
whichever version it is.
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
spec = importlib.util.spec_from_file_location('mocha_display_card_1', TRIAD / 'display-card-1/card.py')
first = importlib.util.module_from_spec(spec)
spec.loader.exec_module(first)
gpu, base, desk, need, sha_file, Mounted = first.gpu, first.base, first.desk, first.need, first.sha_file, first.Mounted

SCREEN, DIRECT3D, SIGN_RECEIPT = TRIAD / 'display-modes-3', TRIAD / 'gpu-direct3d', HERE / 'sign-receipt.json'
WORK = ROOT / 'build/windows-triad-r7/card-gpu-3'
DRIVER, TESTS = (gpu.DRIVERS, first.SYS), [(gpu.TEST, n) for n in ('mochaum.dll', 'mochad3d.exe', 'D3D-TEST.cmd')]
SAID = [(gpu.TEST, f'd3d-{n}') for n in ('1.txt', '2.txt', '3.txt', '2.log', '3.log')]
PARTS = dict(screen=[DRIVER], direct3d=TESTS)
# what ../gpu-card-2 has written: these versions may be overwritten, and nothing else
BUILD = ROOT / 'build/windows-triad-r7'
BEFORE = {
    DRIVER: (BUILD / 'gpu-card-2-release/display-2' / first.SYS, '44784a683c6a8270323e288502940dde2f2b9548dfc6e824840c864a65000fb8'),
    TESTS[0]: (BUILD / 'gpu-direct3d-1/mochaum.dll', 'dea8aacc54330584db2193239cbc4c96cf18c4b48a5262700739ffe1985c69ad'),
    TESTS[1]: (BUILD / 'gpu-direct3d-1/mochad3d.exe', '6d8dd6e36aafbf93d08647fdde3639c6884673871cb966cbceefbd5f4ad83013'),
    TESTS[2]: (TRIAD / 'gpu-card-2/D3D-TEST.cmd', '1a2ba485e42af1708a615a36cfa4fd416e0e45a57632c34d67f98b3092582f11'),
}
# what the shared functions leave out when they compare the neighbours, and list as "files"
gpu.PLACES, gpu.WORK = [DRIVER, *TESTS], WORK
sha = lambda data: base.sha256(data).hexdigest()


def new_files(parts):
    """(folder, name) -> content"""
    out = {}
    if 'direct3d' in parts:
        receipt, checks = (json.loads((DIRECT3D / n).read_text()) for n in ('receipt.json', 'checks.json'))
        for name in ('mochaum.dll', 'mochad3d.exe'):
            data = (BUILD / 'gpu-direct3d-2' / name).read_bytes()
            need(sha(data) == receipt['files'][name]['sha256'] == checks['files'][name], name + ' is not the checked one')
            out[gpu.TEST, name] = data
        script = (HERE / 'D3D-TEST.cmd').read_bytes()
        need(script.isascii() and script.count(b'\n') == script.count(b'\r\n'), 'D3D-TEST.cmd: plain text with Windows line ends')
        out[gpu.TEST, 'D3D-TEST.cmd'] = script
    if 'screen' in parts:
        need(SIGN_RECEIPT.exists(), 'the screen driver is not signed yet; nothing written')
        signed, receipt, checks = (json.loads(p.read_text()) for p in (SIGN_RECEIPT, SCREEN / 'receipt.json', SCREEN / 'checks.json'))
        d = signed['drivers'][first.SYS]
        data = (ROOT / signed['directory'] / first.SYS).read_bytes()
        need(sha(data) == d['sha256'] and d['everything_else_unchanged'] and
             d['unsigned_sha256'] == receipt['files'][first.SYS]['sha256'] == checks['driver'], 'the signed screen driver is not the checked one')
        out[DRIVER] = data
    return out


def hive_of(root):
    return gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes()


def entered(root):
    """Whether the service entry of ../display-card-1 is there and as planned."""
    tmp, copy = gpu.private_copy(root)
    with tmp:
        r = first.registry(copy)
    return all(r[cs]['as_planned'] and not r[cs]['switched_off'] for cs in r['control_sets']) if 'not clean' not in r else False


def begun(now, old, new):
    """Whether a write of new, over old or into a new file, broke off here: every block is of one of the two, not there yet, or empty."""
    size = max(len(old), len(new))
    return len(now) <= size and all(n in (a, b, b + a[len(b):]) or b.startswith(n.rstrip(b'\0'))
                                    for n, a, b in zip(*(gpu.blocks(x, size) for x in (now, old, new))))


def earlier(place):
    """The version that ../gpu-card-2 has put on the card."""
    path, known = BEFORE[place]
    data = path.read_bytes()
    need(sha(data) == known, f'{path.name} of ../gpu-card-2 on this computer is not as noted')
    return data


def allowed(root, parts, new):
    """Every file that is to be written or removed must be ours: the version of ../gpu-card-2, the new one, or something in between."""
    there = {place: (p, p.read_bytes()) if (p := gpu.find(root, *place)) else None for part in parts for place in PARTS[part]}
    for place, x in there.items():
        need(x or place != DRIVER, first.SYS + ' is not on the card; nothing written')
        need(not x or begun(x[1], earlier(place), new[place]) or begun(x[1], b'', new[place]),
             place[1] + ' on the card is neither the version before nor the new one; nothing written')
    return there


def look(device):
    _, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        print(json.dumps(dict(windows=base.windows_state(root), files=gpu.present(root), screen_driver_entered=entered(root),
                              left_in_system32=[n for n in ('mochaum.dll', 'mochaum.ini') if gpu.find(root, ('Windows', 'System32'), n)],
                              free_bytes=shutil.disk_usage(root).free), indent=1))


def results(device):
    """What was written down on the tablet goes to this computer (private) and is shown."""
    _, _, part = desk.card(device)
    out = WORK / f'read-{desk.now()}'
    out.mkdir(mode=0o700, parents=True)
    with Mounted(part['path'], readonly=True) as root:
        state = base.windows_state(root)
        for place in ((gpu.CONFIG, 'SYSTEM'), (gpu.DRIVERS, first.LATCH), *SAID):
            p = gpu.find(root, *place)
            if p:
                with open(os.open(out / place[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
                    f.write(p.read_bytes())
        left = [n for n in ('mochaum.dll', 'mochaum.ini') if gpu.find(root, ('Windows', 'System32'), n)]
    print('registry clean:', state['registry_clean'], '| still in System32:', left or 'nothing', '| copies in', os.path.relpath(out, ROOT), flush=True)
    subprocess.run([sys.executable, '-B', str(SCREEN / 'test/record.py'), *(str(out / n) for n in ('SYSTEM', first.LATCH) if (out / n).exists())], check=False)
    for _, name in SAID:
        if name.endswith('.txt') and (out / name).exists():
            print(f'---- {name}\n' + (out / name).read_text(errors='replace'))


def change(device, parts, back=False, only_check=False):
    new = new_files(parts)
    wanted = {} if back else dict(new)
    disk, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        state, before, around, hive = base.windows_state(root), gpu.present(root), gpu.neighbours(root), sha(hive_of(root))
        need(state['registry_clean'] and not state['hibernated'], 'Windows was not shut down completely; nothing written')
        need(gpu.find(root, gpu.TEST), 'C:\\MochaGpu is missing; nothing written')
        need(shutil.disk_usage(root).free > 64 << 20, 'less than 64 MiB free; nothing written')
        there = allowed(root, parts, new)
        if 'screen' in parts:
            need(entered(root), 'the service entry of the screen driver is not as ../display-card-1 made it; nothing written')
    if back:
        need(any(there.values()), 'none of this is on the card')
        if 'screen' in parts:
            wanted[DRIVER] = earlier(DRIVER)
    todo = {place: data for place, data in wanted.items() if not there[place] or there[place][1] != data}
    gone = [place for place in there if back and place in TESTS and there[place]]
    if only_check:
        print('ready:', ', '.join(f'{n} ({len(d)} bytes, {"new" if not there[f, n] else "instead of " + sha(there[f, n][1])[:16]})' for (f, n), d in todo.items()) or 'nothing to do',
              '|', len(around), 'neighbours')
        return
    need(todo or gone, 'it is on the card already; nothing written')
    with Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        need(sha(hive_of(root)) == hive and {k: x and x[1] for k, x in allowed(root, parts, new).items()} == {k: x and x[1] for k, x in there.items()},
             'the card changed since the check; nothing written')
        for (folder, name), data in todo.items():
            gpu.put(gpu.find(root, folder, name) or gpu.find(root, folder) / name, data)
        for place in [*gone, *(SAID if back and 'direct3d' in parts else [])]:
            p = gpu.find(root, *place)
            if p:
                p.unlink()
    with Mounted(part['path'], readonly=True) as root:
        after, around_after, state_after = gpu.present(root), gpu.neighbours(root), base.windows_state(root)
        for (folder, name), data in wanted.items():
            need(gpu.find(root, folder, name).read_bytes() == data, 'READ BACK DIFFERS: ' + name)
        need(not any(gpu.find(root, *place) for place in gone), 'a file is still there')
        need(sha(hive_of(root)) == hive, 'READ BACK DIFFERS: the registry')
    changed = sorted(k for k in set(around) | set(around_after) if around.get(k) != around_after.get(k))
    need(not changed and state == state_after, f'{len(changed)} neighbouring files changed: ' + str([k for k in changed if 'Windows/' in k][:8]))
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-gpu-3{'-restore' if back else ''}.json"
    with open(receipt, 'x') as f:
        f.write(json.dumps(dict(
            kind='card write, host side; the owner said: ' + ('restore' if back else '签名并写卡'), time=stamp, parts=parts,
            device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
            method='written, fsync, real unmount, read-only mount, read back byte by byte', files_before=before, files=after,
            system_hive_unchanged=hive, neighbours_unchanged=len(around), sign_receipt_sha256=sha_file(SIGN_RECEIPT) if SIGN_RECEIPT.exists() else None,
            checks_sha256={d.name: sha_file(d / 'checks.json') for d in (SCREEN, DIRECT3D)}, undo='card.py restore',
            not_changed='registry, mochagpu.sys, every other driver, certificate stores, driver store, INF, CAT, boot configuration, ESP, D:',
            tested='on the computer only; on the tablet the versions before: the screen driver never got a device, one of the Direct3D tests stopped the GPU',
            card_py_sha256=sha_file(__file__), shared_card_py_sha256=[sha_file(m.__file__) for m in (first, gpu, base, desk)],
            board='not contacted'), indent=1, ensure_ascii=False) + '\n')
    print('OK:', os.path.relpath(receipt, ROOT), sha_file(receipt))
    for name, x in after.items():
        print(f'  {name}: ' + (f"{x['bytes']} bytes {x['sha256'][:16]}" if x else 'not there'))
    print(f'  registry unchanged; {len(around)} neighbours unchanged; registry clean: {state_after["registry_clean"]}')


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    for cmd, flag in (('look', None), ('check', None), ('write', '--owner-said-sign-and-write'), ('results', None), ('restore', '--owner-said-restore')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        if cmd in ('check', 'write', 'restore'):
            p.add_argument('--only', choices=list(PARTS))
        if flag:
            p.add_argument(flag, dest='said', action='store_true', required=True)
    a = cli.parse_args()
    if a.cmd in ('look', 'results'):
        (look if a.cmd == 'look' else results)(a.device)
    else:
        change(a.device, [a.only] if a.only else list(PARTS), a.cmd == 'restore', a.cmd == 'check')


if __name__ == '__main__':
    main()

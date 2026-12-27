#!/usr/bin/python3 -B
"""Put the corrected Direct3D test (../gpu-direct3d, build 3) on the TF card. The card is in the computer; the tablet is not involved.

  card.py look    --device /dev/sdX                           read-only: what is on the card now
  card.py check   --device /dev/sdX                           read-only: everything that write does before it writes
  card.py write   --device /dev/sdX --owner-said-write
  card.py results --device /dev/sdX                           read-only: after a test, what the drivers have written down
  card.py restore --device /dev/sdX --owner-said-restore      our test files away

Three files in C:\\MochaGpu, over those of ../gpu-card-3. No driver of Windows, no registry, nothing that would have to be signed; nothing
starts by itself. Nothing is written unless Windows was shut down completely and every file has the expected content. If a write breaks off,
the same command goes on. After writing: real unmount, read-only mount, read back, registry and neighbours compared.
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

SCREEN, DIRECT3D = TRIAD / 'display-modes-3', TRIAD / 'gpu-direct3d'
BUILD = ROOT / 'build/windows-triad-r7'
WORK, NEW, OLD = BUILD / 'card-gpu-4', BUILD / 'gpu-direct3d-3', BUILD / 'gpu-direct3d-2'
TESTS = [(gpu.TEST, n) for n in ('mochaum.dll', 'mochad3d.exe', 'D3D-TEST.cmd')]
SAID = [(gpu.TEST, f'd3d-{n}') for n in ('1.txt', '2.txt', '3.txt', '2.log', '3.log')]
# what ../gpu-card-3 has written: these versions may be overwritten, and nothing else
BEFORE = {
    TESTS[0]: (OLD / 'mochaum.dll', 'fee5ed0d5685c8f910c105f2d85e97add27aa86697ac506ce456378a282b82d0'),
    TESTS[1]: (OLD / 'mochad3d.exe', '55f00e44f8a97e625fde6412ad87ff047f22b77356bad3eca433fbb84391180b'),
    TESTS[2]: (TRIAD / 'gpu-card-3/D3D-TEST.cmd', '1a2ba485e42af1708a615a36cfa4fd416e0e45a57632c34d67f98b3092582f11'),
}
# what the shared functions leave out when they compare the neighbours, and list as "files"
gpu.PLACES, gpu.WORK = TESTS, WORK
sha = lambda data: base.sha256(data).hexdigest()


def new_files():
    """(folder, name) -> content"""
    out = {}
    receipt, checks, wine = (json.loads((DIRECT3D / n).read_text()) for n in ('receipt.json', 'checks.json', 'checks-wine.json'))
    for name in ('mochaum.dll', 'mochad3d.exe'):
        data = (NEW / name).read_bytes()
        need(sha(data) == receipt['files'][name]['sha256'] == checks['files'][name], name + ' is not the checked one')
        out[gpu.TEST, name] = data
    need(all(sha_file(DIRECT3D / 'test' / n) == h for n, h in wine['sources_sha256'].items()), 'the test program has not run on Wine in this form')
    script = (HERE / 'D3D-TEST.cmd').read_bytes()
    need(script.isascii() and script.count(b'\n') == script.count(b'\r\n'), 'D3D-TEST.cmd: plain text with Windows line ends')
    out[gpu.TEST, 'D3D-TEST.cmd'] = script
    return out


def hive_of(root):
    return gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes()


def begun(now, old, new):
    """Whether a write of new, over old or into a new file, broke off here: every block is of one of the two, not there yet, or empty."""
    size = max(len(old), len(new))
    return len(now) <= size and all(n in (a, b, b + a[len(b):]) or b.startswith(n.rstrip(b'\0'))
                                    for n, a, b in zip(*(gpu.blocks(x, size) for x in (now, old, new))))


def earlier(place):
    """The version that ../gpu-card-3 has put on the card."""
    path, known = BEFORE[place]
    data = path.read_bytes()
    need(sha(data) == known, f'{path.name} of ../gpu-card-3 on this computer is not as noted')
    return data


def allowed(root, new):
    """Every file that is to be written or removed must be ours: the version of ../gpu-card-3, the new one, or something in between."""
    there = {place: (p, p.read_bytes()) if (p := gpu.find(root, *place)) else None for place in TESTS}
    for place, x in there.items():
        need(not x or begun(x[1], earlier(place), new[place]) or begun(x[1], b'', new[place]),
             place[1] + ' on the card is neither the version before nor the new one; nothing written')
    return there


def look(device):
    _, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        print(json.dumps(dict(windows=base.windows_state(root), files=gpu.present(root),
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


def change(device, back=False, only_check=False):
    new = new_files()
    wanted = {} if back else dict(new)
    disk, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        state, before, around, hive = base.windows_state(root), gpu.present(root), gpu.neighbours(root), sha(hive_of(root))
        need(state['registry_clean'] and not state['hibernated'], 'Windows was not shut down completely; nothing written')
        need(gpu.find(root, gpu.TEST), 'C:\\MochaGpu is missing; nothing written')
        need(shutil.disk_usage(root).free > 64 << 20, 'less than 64 MiB free; nothing written')
        there = allowed(root, new)
    if back:
        need(any(there.values()), 'none of this is on the card')
    todo = {place: data for place, data in wanted.items() if not there[place] or there[place][1] != data}
    gone = [place for place in there if back and there[place]]
    if only_check:
        print('ready:', ', '.join(f'{n} ({len(d)} bytes, {"new" if not there[f, n] else "instead of " + sha(there[f, n][1])[:16]})' for (f, n), d in todo.items()) or 'nothing to do',
              '|', len(around), 'neighbours')
        return
    need(todo or gone, 'it is on the card already; nothing written')
    with Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        need(sha(hive_of(root)) == hive and {k: x and x[1] for k, x in allowed(root, new).items()} == {k: x and x[1] for k, x in there.items()},
             'the card changed since the check; nothing written')
        for (folder, name), data in todo.items():
            gpu.put(gpu.find(root, folder, name) or gpu.find(root, folder) / name, data)
        for place in [*gone, *(SAID if back else [])]:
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
    receipt = TRIAD / f"{stamp}-card-gpu-4{'-restore' if back else ''}.json"
    with open(receipt, 'x') as f:
        f.write(json.dumps(dict(
            kind='card write, host side; the owner said: ' + ('restore' if back else '写卡'), time=stamp,
            device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
            method='written, fsync, real unmount, read-only mount, read back byte by byte', files_before=before, files=after,
            system_hive_unchanged=hive, neighbours_unchanged=len(around),
            checks_sha256={n: sha_file(DIRECT3D / n) for n in ('checks.json', 'checks-wine.json')}, undo='card.py restore',
            not_changed='registry, every driver, certificate stores, driver store, INF, CAT, boot configuration, ESP, D:',
            tested='on the computer; of the build before, part 1 was right on the tablet, 30 of 30, and part 2 failed because of the test program itself',
            card_py_sha256=sha_file(__file__), shared_card_py_sha256=[sha_file(m.__file__) for m in (first, gpu, base, desk)],
            board='not contacted'), indent=1, ensure_ascii=False) + '\n')
    print('OK:', os.path.relpath(receipt, ROOT), sha_file(receipt))
    for name, x in after.items():
        print(f'  {name}: ' + (f"{x['bytes']} bytes {x['sha256'][:16]}" if x else 'not there'))
    print(f'  registry unchanged; {len(around)} neighbours unchanged; registry clean: {state_after["registry_clean"]}')


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    for cmd, flag in (('look', None), ('check', None), ('write', '--owner-said-write'), ('results', None), ('restore', '--owner-said-restore')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        if flag:
            p.add_argument(flag, dest='said', action='store_true', required=True)
    a = cli.parse_args()
    if a.cmd in ('look', 'results'):
        (look if a.cmd == 'look' else results)(a.device)
    else:
        change(a.device, a.cmd == 'restore', a.cmd == 'check')


if __name__ == '__main__':
    main()

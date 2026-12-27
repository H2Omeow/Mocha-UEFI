#!/usr/bin/python3 -B
"""Put the signed processor driver on the TF card, or take it off (card in the computer, tablet not involved).

  card.py look    --device /dev/sdX                                  read-only: what is on the card now
  card.py check   --device /dev/sdX                                  read-only: everything that install does before it writes
  card.py install --device /dev/sdX --owner-said-sign-and-write      the files, then the service
  card.py results --device /dev/sdX                                  read-only: what the test program has written down
  card.py remove  --device /dev/sdX --owner-said-restore             the service, then the files away

Only new things: mochacpu.sys in System32\\drivers, the test program and its script in MochaCpu, and one key in the registry, the
service "mochacpu". It starts on demand (Start = 3), and nothing demands it but CPU-TEST.cmd, which also stops it again: Windows starts as
before and never loads the driver on its own. That is why there is no way back for a registry that is not clean: after a forced
power-off Windows starts all the same, repairs its registry, and is shut down properly.

Nothing is written unless Windows was shut down completely and the registry is clean. The registry is edited on a copy, which may differ
from the original in exactly this key; of the hive only the blocks of 4 KiB that differ are written, the header last. If the write
breaks off, the same command goes on, and the opposite one takes back what was done. Then real unmount, read-only mount, everything is
read back and the neighbours are compared. The functions for this are those of ../gpu-card-1/card.py.
Certificates, driver store, INF, CAT, boot configuration, the other drivers, the ESP and D: are not touched.
"""
import argparse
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

BUILT, SIGN_RECEIPT = ROOT / 'build/windows-triad-r7/cpu-dvfs-1', HERE / 'sign-receipt.json'
NAME, SYS, TEST, PROGRAM, SCRIPT, SAID = 'mochacpu', 'mochacpu.sys', ('MochaCpu',), 'cputest.exe', 'CPU-TEST.cmd', 'result.txt'


def files():
    """(folder, name) -> content"""
    signed, receipt, checks = (json.loads(p.read_text()) for p in (SIGN_RECEIPT, HERE / 'receipt.json', HERE / 'checks.json'))
    d, sha = signed['drivers'][SYS], lambda b: base.sha256(b).hexdigest()
    driver, program, script = (ROOT / signed['directory'] / SYS).read_bytes(), (BUILT / PROGRAM).read_bytes(), (HERE / SCRIPT).read_bytes()
    need(sha(driver) == d['sha256'] and d['everything_else_unchanged'] and
         d['unsigned_sha256'] == receipt['files'][SYS]['sha256'] == checks['files_sha256'][SYS], 'the signed driver is not the checked one')
    need(sha(program) == receipt['files'][PROGRAM]['sha256'] == checks['files_sha256'][PROGRAM], 'the test program is not the checked one')
    need(sha(script) == receipt['sources_sha256'][SCRIPT] and script.isascii() and script.count(b'\n') == script.count(b'\r\n'),
         SCRIPT + ' is not that of the receipt, or not plain text with Windows line ends')
    return {(gpu.DRIVERS, SYS): driver, (TEST, PROGRAM): program, (TEST, SCRIPT): script}


def key(control_set):
    return f'\\{control_set}\\Services\\{NAME}'


def register(hive, control_set):
    need(not gpu.node_of(hive, key(control_set)), 'there is a service of this name')
    values = {'DisplayName': gpu.text('Mocha processor clock and temperature (reads only)'), 'Type': gpu.number(1), 'Start': gpu.number(3),
              'ErrorControl': gpu.number(1), 'ImagePath': gpu.text(f'\\SystemRoot\\System32\\drivers\\{SYS}', 2)}
    node = gpu.node_of(hive, key(control_set), create=True)
    for name, (kind, data) in values.items():
        hive.node_set_value(node, dict(key=name, t=kind, value=data))
    return {key(control_set): values}


def unregister(hive, control_set):
    hive.node_delete_child(gpu.node_of(hive, key(control_set)))
    return {key(control_set): {}}


def registry(path):
    """gpu.decide() asks for "driver_key": whether the driver is entered."""
    if not desk.hive_header(Path(path).read_bytes())['clean']:
        return dict(control_sets=['not clean'], **{'not clean': 'Windows was not shut down completely; it repairs its registry when it starts'})
    hive = gpu.open_hive(path)
    _, sets = desk.control_sets(hive)
    out = dict(control_sets=sets)
    for cs in sets:
        node = gpu.node_of(hive, key(cs))
        start = gpu.values_of(hive, node).get('Start', (4, b'\xff'))[1][0] if node else None
        out[cs] = dict(driver_key=key(cs) if node else None, start=start)
    return out


# the shared functions, for this driver
gpu.PLACES = [(gpu.DRIVERS, SYS), (TEST, PROGRAM), (TEST, SCRIPT)]
gpu.TEST, gpu.SYS, gpu.WORK = TEST, SYS, ROOT / 'build/windows-triad-r7/card-cpu-1'          # WORK: this computer only
gpu.register, gpu.unregister, gpu.registry, gpu.ours_alone = register, unregister, registry, lambda _: True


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
            print(json.dumps(dict(windows=base.windows_state(root), files=gpu.present(root), result=bool(gpu.find(root, TEST, SAID)),
                                  registry=registry(copy), free_bytes=shutil.disk_usage(root).free), indent=1))


def results(card):
    _, _, part = desk.card(card)
    with Mounted(part['path'], readonly=True) as root:
        p = gpu.find(root, TEST, SAID)
        need(p, 'no ' + SAID + ' on the card: the test has not run')
        data = p.read_bytes()
    out = gpu.WORK / f'read-{desk.now()}'
    out.mkdir(mode=0o700, parents=True)
    with open(os.open(out / SAID, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
        f.write(data)
    print(data.decode(errors='replace').replace('\r', ''))
    print('copy:', os.path.relpath(out / SAID, ROOT), base.sha256(data).hexdigest())


def change(card, remove=False, only_check=False):
    content = {} if remove else files()
    disk, _, part = desk.card(card)
    with Mounted(part['path'], readonly=True) as root:
        state, before, around = base.windows_state(root), gpu.present(root), gpu.neighbours(root)
        need(all(gpu.find(root, f) for f in (gpu.DRIVERS, gpu.CONFIG)), 'a folder is missing; nothing written')
        need(shutil.disk_usage(root).free > 64 << 20, 'less than 64 MiB free; nothing written')
        now, folder = gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes(), gpu.find(root, TEST)
        need(not folder or {p.name for p in folder.iterdir()} <= {PROGRAM, SCRIPT, SAID}, 'strange files in ' + TEST[0] + '; nothing written')
    new, todo, going_on = gpu.decide(now, state, before, remove, False)
    need(remove or going_on or todo, 'the service is there already, but files are missing: remove first; nothing written')
    for (folder, name), data in content.items():
        there = before['/'.join((*folder, name))]
        need(going_on or there is None or there['sha256'] == base.sha256(data).hexdigest(),
             f'{name} is on the card already, with another content; nothing written')
    if only_check:
        size = max(len(now), len(new))
        print('ready:', sum(a != b for a, b in zip(gpu.blocks(now, size), gpu.blocks(new, size))), 'blocks of the registry would change,',
              len(content), 'files,', len(around), 'neighbours')
        return
    if not going_on:
        gpu.keep('SYSTEM.old', now)
        gpu.keep('SYSTEM.new', new)
        gpu.keep('writing.json', json.dumps(dict(remove=remove, since=desk.now())).encode())
    with Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        hive = gpu.find(root, gpu.CONFIG, 'SYSTEM')
        need(hive.read_bytes() == now, 'the registry changed since the check; nothing written')
        if content and not gpu.find(root, TEST):
            (root / TEST[0]).mkdir()
        for (folder, name), data in content.items():
            p = gpu.find(root, folder, name) or gpu.find(root, folder) / name
            if not p.exists() or p.read_bytes() != data:
                gpu.put(p, data)
        written = gpu.write_blocks(hive, now, new) if new != now else 0
        if remove:
            for folder, name in (*gpu.PLACES, (TEST, SAID)):
                p = gpu.find(root, folder, name)
                if p:
                    p.unlink()
            if gpu.find(root, TEST):
                gpu.find(root, TEST).rmdir()
    with Mounted(part['path'], readonly=True) as root:
        after, around_after, state_after = gpu.present(root), gpu.neighbours(root), base.windows_state(root)
        need(gpu.find(root, gpu.CONFIG, 'SYSTEM').read_bytes() == new, 'READ BACK DIFFERS: the SYSTEM hive')
        for (folder, name), data in content.items():
            need(gpu.find(root, folder, name).read_bytes() == data, 'READ BACK DIFFERS: ' + name)
        need(not remove or not any(after.values()), 'a file is still there')
        tmp, copy = gpu.private_copy(root)
        with tmp:
            entered = registry(copy)
    changed = sorted(k for k in set(around) | set(around_after) if around.get(k) != around_after.get(k))
    need(not changed, f'{len(changed)} neighbouring files changed: ' + str([k for k in changed if 'Windows/' in k][:8]))
    need(state_after['registry_clean'] and all(entered[cs]['start'] == (None if remove else 3) for cs in entered['control_sets']),
         'the registry on the card is not as planned')
    (gpu.WORK / 'writing.json').unlink(missing_ok=True)
    stamp = desk.now()
    receipt = TRIAD / f"{stamp}-card-cpu-1{'-restore' if remove else ''}.json"
    with open(receipt, 'x') as f:
        f.write(json.dumps(dict(
            kind='card write, host side; the owner said: ' + ('restore' if remove else '签名并写卡'), time=stamp,
            device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
            method='new files; of the SYSTEM hive only the changed blocks, header last; fsync, real unmount, read-only mount, read back byte by byte',
            went_on_after_a_break=going_on, files_before=before, files=after, registry=entered,
            system_hive=dict(before=base.sha256(now).hexdigest(), after=base.sha256(new).hexdigest(), blocks_of_4096_written=written),
            neighbours_unchanged=len(around), sign_receipt_sha256=None if remove else sha_file(SIGN_RECEIPT), driver_receipt_sha256=sha_file(HERE / 'receipt.json'),
            local_copies_of_the_hive=os.path.relpath(gpu.WORK, ROOT) + ' (this computer only, mode 600)', undo='card.py remove',
            not_changed='every other driver, certificate stores, driver store, INF, CAT, boot configuration, ESP, D:',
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
    a = cli.parse_args()
    if a.cmd in ('look', 'results'):
        (look if a.cmd == 'look' else results)(a.device)
    else:
        change(a.device, a.cmd == 'remove', a.cmd == 'check')


if __name__ == '__main__':
    main()

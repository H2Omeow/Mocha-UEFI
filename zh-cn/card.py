#!/usr/bin/python3 -B
"""Put the Chinese files of build.py on the TF card and make Chinese the display language of Windows, or take both back
(card in the computer, tablet not involved).

  card.py look   --device /dev/sdX                      read-only: what is on the card now
  card.py check  --device /dev/sdX                      read-only: everything that write does before it writes
  card.py write  --device /dev/sdX --owner-said-write   the files, then the registry
  card.py remove --device /dev/sdX --owner-said-remove  the registry as before, then the files away

There are only new files, each beside its English one; none of Windows' own files is replaced. In the SYSTEM hive a key is added that
says "zh-CN is installed", with the values that Microsoft's own Chinese Windows has there, and two values change (see plan()). If a
user's hive names a display language of its own, that value becomes zh-CN too; else no user's hive is touched.
The files are texts and dialogs without program code. A file that is missing or damaged means English in that place, nothing else.

Nothing is written unless Windows was shut down completely and its English files are those of the installation image of 15035. The
registry is edited on a copy, which may differ from the original in exactly the planned values; of the hive only the blocks of 4 KiB
that differ are written, the header last, and only after all files are there and can be read by users. If the write breaks off, the same
command goes on. Then real unmount, read-only mount, everything is read back and the neighbours are compared.
New files get the access rights of the folder that they are in (fs/ntfs3/inode.c). Ten folders carry the mark "read-only", which for
folders says no more than "has a look of its own", but the Linux driver lets nobody write into them: the mark goes off for the
moment of writing and comes back. Not touched: drivers, certificates, boot configuration, the ESP, D:.
"""
import argparse
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import sources
spec = importlib.util.spec_from_file_location('mocha_gpu_card_1', ROOT / 'triad-r7/gpu-card-1/card.py')
gpu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gpu)
base, desk, need, sha_file = gpu.base, gpu.desk, gpu.need, gpu.sha_file
text, number, walk = gpu.text, gpu.number, gpu.walk

OUT = ROOT / 'build/windows-triad-r7/zh-cn-1'
WORK = ROOT / 'build/windows-triad-r7/card-zh-cn-1'                       # this computer only: copies of the hives, what is being written
CHECKS = HERE / 'checks.json'
SYSTEM, LOGON = '/Windows/System32/config/SYSTEM', '/Windows/System32/config/DEFAULT'
CHINESE, ENGLISH = text('zh-CN', 7), text('en-US', 7)
FREE = 200 << 20
FILES = OUT / 'files'                                                     # or a copy in memory (--files); files.json has the hashes
TMP = '/dev/shm'                                                          # copies of hives for hivex: memory only
LIBC = ctypes.CDLL(None, use_errno=True)
ATTRIBUTES = 'system.ntfs_attrib'


# ---- what goes on the card ------------------------------------------------------------------------------
def content():
    """place -> (file on this computer, sha256): what check.py has found good"""
    need(CHECKS.exists(), 'check.py --write has not run')
    listed, checks = OUT / 'files.json', json.loads(CHECKS.read_text())
    need(not checks['problems'] and checks['files_json_sha256'] == sha_file(listed), 'checks.json is about other files')
    out = {p: (FILES / p[1:], x['sha256']) for p, x in json.loads(listed.read_text())['list'].items()}
    need(all(sha_file(f) == h for f, h in out.values()), 'a file has changed since the check')
    return out


class Tree:
    """Names on the card as Windows sees them: upper and lower case are the same."""
    def __init__(self, root):
        self.root, self.seen = root, {}

    def names(self, folder):
        if folder not in self.seen:
            self.seen[folder] = {e.name.casefold(): e for e in os.scandir(folder)}
        return self.seen[folder]

    def find(self, place):
        at = self.root
        for name in place.strip('/').split('/'):
            e = self.names(at).get(name.casefold()) if at.is_dir() else None
            if not e:
                return None
            at = at / e.name
        return at

    def folder(self, place, made):
        """the folder, made if it is not there"""
        at, so_far = self.root, ''
        for name in place.strip('/').split('/'):
            so_far += '/' + name
            e = self.names(at).get(name.casefold())
            if e:
                at = at / e.name
                continue
            self.seen.pop(at)
            at = at / name
            at.mkdir()
            made.append(so_far)
        need(at.is_dir(), place + ' is not a folder')
        return at


# ---- registry -------------------------------------------------------------------------------------------
def dword(value):
    return int.from_bytes(value[1], 'little') if value else 0


def plan(hive, control_set, remove):
    """key -> values that are set; None: the key goes away"""
    mui = f'\\{control_set}\\Control\\MUI'
    cache = gpu.values_of(hive, walk(hive, control_set, 'Control', 'MUI', 'StringCacheSettings'))
    return {
        mui + '\\UILanguages\\zh-CN': None if remove else {                # as in Microsoft's Chinese Windows RT, byte for byte
            'LCID': number(0x804), 'Type': number(0x92), 'DefaultFallback': text('en-US'), 'en-US': (7, bytes(4))},
        mui + '\\Settings': {'PreferredUILanguages': ENGLISH if remove else CHINESE},
        mui + '\\StringCacheSettings': {'StringCacheGeneration': number(dword(cache.get('StringCacheGeneration')) + 1)}}    # forget kept texts


def language(hive, control_set):
    """(installed languages, display language) of a SYSTEM hive"""
    installed = sorted(hive.node_name(c) for c in hive.node_children(walk(hive, control_set, 'Control', 'MUI', 'UILanguages')))
    return installed, gpu.values_of(hive, walk(hive, control_set, 'Control', 'MUI', 'Settings')).get('PreferredUILanguages')


def on_a_copy(data):
    tmp = tempfile.TemporaryDirectory(prefix='mocha-zh-card-', dir=TMP)
    work = Path(tmp.name) / 'hive'
    with open(os.open(work, os.O_WRONLY | os.O_CREAT, 0o600), 'wb') as f:
        f.write(data)
    return tmp, work


def edit(old, change):
    """bytes of a hive -> (bytes of the changed hive, what changes). change(hive) -> plan"""
    head = desk.hive_header(old)
    need(head['clean'] and head['checksum_ok'], 'the registry is not clean; nothing written')
    tmp, work = on_a_copy(old)
    with tmp:
        before = desk.hive_map(work)
        hive = gpu.open_hive(work, write=True)
        todo = change(hive)
        for key, values in todo.items():
            if values is None:
                node = gpu.node_of(hive, key)
                need(node, key + ' is not there')
                hive.node_delete_child(node)
                continue
            node = gpu.node_of(hive, key, create=True)
            for name, (kind, data) in values.items():
                hive.node_set_value(node, dict(key=name, t=kind, value=data))
        hive.commit(str(work))
        del hive
        new, after = work.read_bytes(), desk.hive_map(work)
    want = {k: dict(v) for k, v in before.items()}
    for key, values in todo.items():
        if values is None:
            want = {k: v for k, v in want.items() if k != key and not k.startswith(key + '\\')}
        else:
            want.setdefault(key, {}).update({n: (t, base.sha256(d).hexdigest()) for n, (t, d) in values.items()})
    need(after == want, 'the edit would change something else')
    head = desk.hive_header(new)
    need(head['clean'] and head['checksum_ok'] and len(new) % gpu.BLOCK == 0 and len(new) >= len(old), 'the changed hive has a bad header')
    return new, {k: v and sorted(v) for k, v in todo.items()}


def the_system(remove):
    def change(hive):
        _, sets = desk.control_sets(hive)
        need(len(sets) == 1, 'more than one control set in use')
        installed, shown = language(hive, sets[0])
        need(('zh-CN' in installed) == remove, 'zh-CN is ' + ('not ' if remove else '') + 'entered in the registry')
        need(remove or shown == ENGLISH, 'the display language is not en-US')
        return plan(hive, sets[0], remove)
    return change


def read(data, reader):
    tmp, work = on_a_copy(data)
    with tmp:
        return reader(gpu.open_hive(work))


def of_user(hive):
    """What a user's hive says about languages; nothing else of it is read."""
    def get(*names):
        node = walk(hive, *names)
        return gpu.values_of(hive, node) if node else {}
    show = lambda v: v and (dword(v) if v[0] == 4 else v[1].decode('utf-16le').rstrip('\0').replace('\0', ' '))
    desktop, region = get('Control Panel', 'Desktop'), get('Control Panel', 'International')
    return {k: show(v) for k, v in dict(
        PreferredUILanguages=desktop.get('PreferredUILanguages'), pending=desktop.get('PreferredUILanguagesPending'),
        cached=get('Control Panel', 'Desktop', 'MuiCached').get('MachinePreferredUILanguages'), LocaleName=region.get('LocaleName'), sShortDate=region.get('sShortDate'),
        Languages=get('Control Panel', 'International', 'User Profile').get('Languages'), keyboards=get('Keyboard Layout', 'Preload').get('1'),
        theme_language=get('Software', 'Microsoft', 'Windows', 'CurrentVersion', 'ThemeManager').get('LastUserLangID')).items() if v}


def hives_of(tree):
    """our name for it -> place of every registry file that may name a display language. The names of the users are not printed anywhere."""
    out = {'SYSTEM': SYSTEM, 'logon': LOGON}
    top = tree.find('/Users')
    folders = sorted((e.name for e in tree.names(top).values() if e.is_dir(follow_symlinks=False)), key=str.casefold) if top else []
    out.update({'default-user' if f.casefold() == 'default' else f'user-{n}': f'/Users/{f}/NTUSER.DAT' for n, f in enumerate(folders)})
    return {k: p for k, p in out.items() if tree.find(p)}


def hives_to_write(tree, remove, begun):
    """our name -> (place, bytes now, bytes wanted, what changes)"""
    out = {}
    wanted = lambda hive: {'\\Control Panel\\Desktop': {'PreferredUILanguages': ENGLISH if remove else CHINESE}}
    for name, place in hives_of(tree).items():
        now = tree.find(place).read_bytes()
        if begun:                                                         # finish exactly what was begun
            old, new = WORK / f'{name}.old', WORK / f'{name}.new'
            if old.exists():
                old, new = old.read_bytes(), new.read_bytes()
                need(now in (old, new) or gpu.partly(now, old, new), name + ': the registry is not the one of the write that broke off')
                out[name] = (place, now, new, {'the rest of': 'the write that broke off'})
            continue
        need(desk.hive_header(now)['clean'], name + ': the registry is not clean; nothing written')
        if name == 'SYSTEM':
            out[name] = (place, now, *edit(now, the_system(remove)))
            continue
        own = read(now, of_user).get('PreferredUILanguages')
        if own and (own.split()[0] == 'zh-CN') == remove:
            out[name] = (place, now, *edit(now, wanted))
    return out


# ---- the card -------------------------------------------------------------------------------------------
def settle(root):
    """Write out what waits for this volume (os.sync() waits for every disk of the computer)."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        return not LIBC.syncfs(fd)
    finally:
        os.close(fd)


class Mounted(gpu.Mounted):
    def __enter__(self):
        root = super().__enter__()
        self.held = os.open(root, os.O_RDONLY | os.O_DIRECTORY)           # nobody else can unmount it meanwhile
        return root

    def __exit__(self, *exc):
        try:
            settle(self.point)
        except OSError as e:
            print('WARNING:', e, file=sys.stderr)
        os.close(self.held)
        for _ in range(40):
            r = subprocess.run(['udisksctl', 'unmount', '-b', self.part, '--no-user-interaction'], capture_output=True, text=True)
            if not r.returncode:
                return False
            time.sleep(.5)
        print('WARNING: the volume is still in use: ' + (r.stderr or r.stdout).strip(), file=sys.stderr)
        return False


def folders_around(tree, ours):
    """The folders on the card that get a file or a folder of ours."""
    out = set()
    for folder in {p.rsplit('/', 1)[0] for p in ours}:
        while not tree.find(folder):
            folder = folder.rsplit('/', 1)[0]
        out.add(folder)
    return sorted(out)


def neighbours(root, tree, ours, folders, hives):
    """Drivers, registry and installation files by content; of the folders the names and sizes of all files. Without what is ours or changes."""
    mine = {p.casefold() for p in ours} | {p.casefold() for p, *_ in hives.values()}
    out = {k: v for k, v in base.neighbours(root).items() if '/' + k.casefold() not in mine}
    for folder in folders:
        at = tree.find(folder)
        for e in tree.names(at).values() if at else []:
            place = '/' + (at / e.name).relative_to(root).as_posix()
            if place.casefold() not in mine and e.is_file(follow_symlinks=False):
                out['name: ' + place] = e.stat(follow_symlinks=False).st_size
        if at:
            out['attributes: ' + folder] = os.getxattr(at, ATTRIBUTES).hex()
    return out


def english(tree):
    """Is Windows on the card the one that these files were made for? Its English files against those of the installation image."""
    same, other = 0, []
    for p, f in sources.image()[1].items():
        if f.stat().st_size > 4 << 20 or p.startswith('/Program Files/WindowsApps/'):    # voices, 121 MB; Store apps update themselves
            continue
        at = tree.find(p)
        if at and at.stat().st_size == f.stat().st_size and at.read_bytes() == f.read_bytes():
            same += 1
        else:
            other.append(p + ('' if at else ' (missing)'))
    return dict(same=same, other=other)


READERS = {bytes.fromhex('01020000000000052000000021020000'): 'Users', bytes.fromhex('010200000000000f0200000001000000'): 'app packages',
           bytes.fromhex('010100000000000100000000'): 'Everyone'}


def descriptor(path):
    """The access rights as NTFS keeps them. Not with os.getxattr: it begins with 128 bytes, and ntfs3 calls too little room "no data"."""
    room = ctypes.create_string_buffer(1 << 16)
    LIBC.getxattr.restype = ctypes.c_ssize_t
    n = LIBC.getxattr(os.fsencode(path), b'system.ntfs_security', room, ctypes.c_size_t(len(room)))
    need(n > 20, f'{path.name}: the driver does not tell the access rights ({os.strerror(ctypes.get_errno())})')
    return room.raw[:n]


def readers(path):
    """who of these may read a file, from its access rights"""
    sd = descriptor(path)
    at, out = int.from_bytes(sd[16:20], 'little'), set()
    pos = at + 8
    for _ in range(int.from_bytes(sd[at + 4:at + 6], 'little') if at else 0):
        kind, flags, size, mask = struct.unpack_from('<BBHI', sd, pos)
        if kind == 0 and not flags & 8 and mask & 0x90000001:             # allowed, for the object itself, to read
            out.add(READERS.get(sd[pos + 8:pos + size]))
        pos += size
    return ' + '.join(sorted(out - {None})) or 'administrators only'


def rights(tree, ours):
    out = {}
    for p in ours:
        out.setdefault(readers(tree.find(p)), []).append(p)
    return out


def keep(name, data):
    gpu.WORK = WORK
    gpu.keep(name, data)


def note(name='writing.json'):
    p = WORK / name
    return json.loads(p.read_text()) if p.exists() else None


def look(device):
    ours = content()
    _, _, part = desk.card(device)
    with Mounted(part['path'], readonly=True) as root:
        tree, state = Tree(root), base.windows_state(root)
        there = {p: tree.find(p) for p in ours}
        result = dict(windows=state, files=dict(ours=len(ours), there=sum(bool(at) for at in there.values()),
                                                as_built=sum(bool(at) and sha_file(at) == ours[p][1] for p, at in there.items())),
                      free_bytes=shutil.disk_usage(root).free, unfinished_write=note())

        def system(hive):
            _, sets = desk.control_sets(hive)
            of = {cs: language(hive, cs) for cs in sets}
            return {cs: dict(installed=i, display_language=s and s[1].decode('utf-16le').rstrip('\0')) for cs, (i, s) in of.items()}
        for name, place in hives_of(tree).items():
            data = tree.find(place).read_bytes()
            result[name] = read(data, system if name == 'SYSTEM' else of_user) if desk.hive_header(data)['clean'] else 'not clean'
    print(json.dumps(result, indent=1, ensure_ascii=False))


def change(device, remove=False, only_check=False):
    start = time.time()
    say = lambda *x: print(f'{time.time() - start:5.0f} s ', *x, flush=True)
    ours = content()
    disk, _, part = desk.card(device)
    earlier = note()
    need(not earlier or earlier['remove'] == remove, 'an earlier ' + ('write' if remove else 'remove') + ' broke off: finish that first')
    begun = bool(earlier and earlier['begun'])
    with Mounted(part['path'], readonly=True) as root:
        tree, state = Tree(root), base.windows_state(root)
        need(state['registry_clean'] and not state['hibernated'], 'Windows was not shut down completely; nothing written')
        need(remove or shutil.disk_usage(root).free > FREE, 'less than 200 MiB free; nothing written')
        there = {p: tree.find(p) for p in ours}
        done = {p for p, at in there.items() if at and sha_file(at) == ours[p][1]}
        strange = sorted(p for p, at in there.items() if at and p not in done)
        need(remove or earlier or not strange, f'the card has other files in {len(strange)} of our places, such as {strange[:2]}; nothing written')
        need(not remove or earlier or done, 'the Chinese files are not on the card; nothing written')
        fits = dict(same=0, other=[]) if remove else english(tree)
        need(not fits['other'], f"{len(fits['other'])} English files are not those of the image, such as {fits['other'][:5]}; nothing written")
        hives = hives_to_write(tree, remove, begun)
        made = (earlier or {}).get('folders') or (remove and note('folders.json')) or []    # by write, for the files
        folders = [f for f in folders_around(tree, ours) if f not in made]
        marks = dict((earlier or {}).get('marks', {}))                    # folders that are marked read-only
        for f in {*folders, *(m.rsplit('/', 1)[0] for m in made)}:
            value = tree.find(f) and os.getxattr(tree.find(f), ATTRIBUTES)
            if value and value[0] & 1:
                marks[f] = value.hex()
        around = neighbours(root, tree, ours, folders, hives)
        around.update({'attributes: ' + f: value for f, value in marks.items() if f in folders})
    say(f"read: {len(done)} of {len(ours)} files there; {fits['same']} English files as in the image; {len(around)} neighbours; {len(marks)} marked folders; registry:",
        json.dumps({k: c for k, (_, _, _, c) in hives.items()}))
    if only_check:
        return
    if not begun:
        for p in [*WORK.glob('*.old'), *WORK.glob('*.new')]:
            p.unlink()
        for name, (_, old, new, _) in hives.items():
            keep(name + '.old', old)
            keep(name + '.new', new)
    log = lambda begun: keep('writing.json', json.dumps(dict(remove=remove, since=desk.now(), begun=begun, folders=made, marks=marks)).encode())
    log(begun)

    def mark(tree, on):
        for place, value in marks.items():
            value = bytes.fromhex(value)
            os.setxattr(tree.find(place), ATTRIBUTES, value if on else bytes([value[0] & ~1]) + value[1:])

    def registry(tree):
        log(True)
        n = 0
        for name, (place, old, new, _) in hives.items():
            at = tree.find(place)
            need(at.read_bytes() == old, 'the registry changed since the check; nothing written there')
            n += gpu.write_blocks(at, old, new) if old != new else 0
        return n
    say('writing')
    may_read = {}
    with Mounted(part['path'], readonly=False) as root:
        need(not os.statvfs(root).f_flag & os.ST_RDONLY, 'the volume mounted read-only; nothing written')
        tree = Tree(root)
        if remove:                                                        # first the registry, then the files
            blocks = registry(tree)
            need(settle(root), 'the card did not take the registry')
            try:
                mark(tree, False)
                for p in done:                                            # by content: only ours
                    tree.find(p).unlink()
                for folder in sorted(made, key=len, reverse=True):        # folders that write had to make, if nothing else has come in
                    at = Tree(root).find(folder)
                    if at and not any(at.iterdir()):
                        at.rmdir()
            finally:                                                      # if the card is gone, the marks are in the note
                mark(tree, True)
        else:                                                             # first the files; without the registry nobody looks for them
            try:
                mark(tree, False)
                for p, (source, _) in ours.items():
                    if p not in done:
                        folder, name = p.rsplit('/', 1)
                        at = tree.folder(folder, made)
                        with open(tree.find(p) or at / name, 'wb') as f:
                            f.write(source.read_bytes())
            finally:
                log(begun)
                mark(tree, True)
            need(settle(root), 'the card did not take the files; the registry is as before')
            say('files written')
            may_read = rights(Tree(root), ours)
            closed = [p for who, ps in may_read.items() for p in ps if 'Users' not in who and 'Everyone' not in who and not p.startswith('/Windows/PLA/')]
            need(not closed, f'users could not read {len(closed)} of the files, such as {closed[:3]}; the registry is as before')
            blocks = registry(tree)
        need(settle(root), 'the card did not take everything')
    say('written; reading back')
    with Mounted(part['path'], readonly=True) as root:
        tree, state_after = Tree(root), base.windows_state(root)
        at = {p: tree.find(p) for p in ours}
        wrong = [p for p in done if at[p]] if remove else [p for p in ours if not at[p] or sha_file(at[p]) != ours[p][1]]
        need(not wrong, f'READ BACK DIFFERS: {len(wrong)} files, such as {wrong[:3]}')
        for name, (place, _, new, _) in hives.items():
            need(tree.find(place).read_bytes() == new, 'READ BACK DIFFERS: the hive ' + name)
        after = neighbours(root, tree, ours, folders, hives)
        free = shutil.disk_usage(root).free
    changed = sorted(k for k in set(around) | set(after) if around.get(k) != after.get(k))
    need(not changed, f'{len(changed)} neighbouring files changed: {changed[:6]}')
    need(state_after['registry_clean'] and not state_after['hibernated'], 'the hive on the card is not clean')
    stamp = desk.now()
    if not remove:
        keep('folders.json', json.dumps(made).encode())
    (WORK / 'writing.json').unlink(missing_ok=True)
    receipt = HERE / f"{stamp}-card-zh-cn-1{'-remove' if remove else ''}.json"
    result = dict(
        kind='card write, host side; the owner said yes to ' + ('taking the Chinese files off' if remove else 'writing them'), time=stamp,
        device=f"{part['path']} (NTFS 'Windows', {disk.get('tran')}, card of {disk['size']} bytes)",
        method='new files; of the hives only the changed blocks, header last; syncfs, real unmount, read-only mount, read back',
        files=dict(count=len(ours), bytes=sum(f.stat().st_size for f, _ in ours.values()), there_before=len(done), folders_made=len(made),
                   other_content_left_alone=strange if remove else []),
        may_be_read_by={who: len(ps) for who, ps in may_read.items()}, english_files_as_in_the_image=fits['same'],
        registry={name: dict(changes=c, before=base.sha256(o).hexdigest(), after=base.sha256(n).hexdigest()) for name, (_, o, n, c) in hives.items()},
        blocks_of_4096_written=blocks, went_on_after_a_break=bool(earlier), neighbours_unchanged=len(around),
        folders_whose_read_only_mark_was_off_meanwhile=sorted(marks), free_bytes=free,
        source=dict(files_json_sha256=sha_file(OUT / 'files.json'), checks_sha256=sha_file(CHECKS)), undo='card.py remove',
        local_copies_of_the_hives=os.path.relpath(WORK, ROOT) + ' (this computer only, mode 600)',
        card_py_sha256=sha_file(__file__), shared_card_py_sha256=[sha_file(m.__file__) for m in (gpu, base, desk)], board='not contacted')
    with open(receipt, 'x', encoding='utf-8') as f:
        f.write(json.dumps(result, indent=1, ensure_ascii=False) + '\n')
    say('OK:', os.path.relpath(receipt, ROOT), sha_file(receipt))
    print(f"  {len(ours)} files {'taken off' if remove else 'on the card, read back'}; {blocks} blocks of the registry; {len(around)} neighbours unchanged; {free >> 20} MiB free")


def main():
    global FILES
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='cmd', required=True)
    for cmd, flag in (('look', None), ('check', None), ('write', '--owner-said-write'), ('remove', '--owner-said-remove')):
        p = sub.add_parser(cmd)
        p.add_argument('--device', required=True)
        p.add_argument('--files', type=Path, default=FILES, help='a copy of the files of build.py, such as one in memory')
        if flag:
            p.add_argument(flag, dest='said', action='store_true', required=True)
    a = cli.parse_args()
    FILES = a.files
    look(a.device) if a.cmd == 'look' else change(a.device, a.cmd == 'remove', a.cmd == 'check')


if __name__ == '__main__':
    main()

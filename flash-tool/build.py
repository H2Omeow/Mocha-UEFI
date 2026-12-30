#!/usr/bin/python3 -B
"""Makes the package that 刷系统.py writes to a card: 刷机包/ in the project folder.

  build.py system    the clean Windows image of 2026-11-29 + drivers, Chinese, registry, programs -> build/flash-tool/{windows.wim, esp.img.gz, …}
  build.py place     only the last step of "system", if there was no room
  build.py package   that, the tool, the firmware and the signed drivers -> 刷机包/
  build.py firmware  only a new boot firmware for 刷机包/; the system, the drivers and the tool in it stay
  build.py verify    every file of 刷机包/ against its list, and the list against the sources

The image was never used by anybody: no account, no WLAN password, no files of the owner. Nothing is taken from the owner's card.
All that has been put on that card since then by the scripts of this project is entered here once more, with the same functions where there are
any, and every file has the SHA-256 that the receipt of its card write names. Tests and other people's programs (C:\\A32Test) stay out.

Needs for a while 2 GB of memory (/dev/shm), and 6 GB in /var/tmp or on the disk of the project. No root: udisks mounts.
"""
import argparse
import ctypes
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import uuid
from zipfile import ZipFile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT, TRIAD = HERE.parent, HERE.parent / 'triad-r7'
BUILD, OUT, PACKAGE = ROOT / 'build/windows-triad-r7', ROOT / 'build/flash-tool', ROOT / '刷机包'
WORK = Path('/dev/shm/mocha-flash-build')
IMAGE = ROOT / 'build/desktop-card-15035-0.2.1.0/Mocha-Windows10-15035-TF-0.2.1.0.img.xz'
IMAGE_SHA = '267fad045cc32234cb5e2f1c4ddaa636a341ac0183ee4e3c6b416c23329afef2'
WIMLIB = ROOT / '.deps/windows-tools/wimlib-noble-1.14.4/sysroot/usr'
WIMLIB = WIMLIB if WIMLIB.is_dir() else Path('/usr')                     # the package wimtools, for the tests on another computer


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


writer = load('mocha_writer', HERE / 'app/writer.py')
ROOM_LEFT = 1 << 29
sha = lambda data: hashlib.sha256(data).hexdigest()


def need(ok, why):
    if not ok:
        raise SystemExit('FAIL: ' + why)


def sha_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(4 << 20):
            h.update(block)
    return h.hexdigest()


def say(*what):
    print(time.strftime('%T'), *what, flush=True)


# ---- what goes in ---------------------------------------------------------------------------------------
def signed(folder, name):
    """A driver of a sign receipt; from its folder, or from the archive in it."""
    receipt = json.loads((TRIAD / folder / 'sign-receipt.json').read_text())
    where, d = ROOT / receipt['directory'], receipt['drivers'][name]
    if (where / name).exists():
        data = (where / name).read_bytes()
    else:
        with ZipFile(where / 'Mocha-AVWiFi-15035-ARM32.zip') as z:
            data = next(z.read(n) for n in z.namelist() if n.endswith('/' + name))
    need(sha(data) == d['sha256'], f'{name} of {folder} is not that of its receipt')
    return data


def sound():
    receipt = json.loads((TRIAD / 'audio-fifo/sign-receipt.json').read_text())
    with ZipFile(ROOT / receipt['directory'] / receipt['archive']) as z:
        data = z.read('packages/01/MochaAud.sys')
    need(sha(data) == receipt['zip_members']['packages/01/MochaAud.sys'], 'MochaAud.sys is not that of its receipt')
    return data


# driver -> (content, short SHA-256, what it is, where it stands). The numbers are those of the receipts of the writes to the owner's card.
def drivers():
    out = {
        'MochaAud.sys': (sound(), None, '声卡', '平板上能用'),
        'MochaTouchVhf.sys': (signed('battery-card-1', 'MochaTouchVhf.sys'), '8c3d5bc85ae51a7b', '触摸、按键、按键灯、电量', '平板上能用'),
        'mochawifi.sys': (signed('wifi-card-5', 'mochawifi.sys'), 'f21d04167dc0a382', 'WiFi 主控，补了一处蓝屏', '平板上能用'),
        'MochaSdio.sys': (signed('wifi-card-4', 'MochaSdio.sys'), 'dc2d0fd4418591be', 'WiFi 传输', '平板上能用'),
        'MochaWlan.sys': (signed('wifi-card-4', 'MochaWlan.sys'), 'fbcc2f1e95a5249b', 'WiFi 网卡', '平板上能用'),
        'mochasd3.sys': (signed('sd-card-2', 'mochasd3.sys'), '71ffb71c363ec29c', 'TF 卡，补了一处蓝屏，提速默认关着，双击 SPEED-1 打开', '平板上能用'),
        'mochagpu.sys': (signed('gpu-card-1', 'mochagpu.sys'), 'ad880868d533ea7e', '显卡，默认关着，双击 GPU-TEST 打开', '平板上能运行，桌面还没有加速'),
        'mochadisp.sys': (signed('gpu-card-3', 'mochadisp.sys'), 'c8241df61b944644', '屏幕分辨率', '平板上能用'),
        'mochacpu.sys': (signed('cpu-dvfs-1', 'mochacpu.sys'), '10770db29471e53c', 'CPU 温度和频率，只读', '平板上能运行'),
        'SdhciEmmc.sys': (signed('emmc-card-3', 'SdhciEmmc.sys'), 'efd05c09eacecd39', '内部存储，只读，默认关着', '第三版还没有上过平板')}
    for name, (data, known, *_) in out.items():
        need(known is None or sha(data).startswith(known), f'{name} is not the one of the card')
    return out


# With an INF in the driver store. Those that Windows installs on the first start are taken from there; the log of the owner's card
# (setupapi.dev.log, MochaWlan) shows that only the signature of the INF is looked at then, and the file is hard-linked into drivers.
PACKAGED = ('MochaAud.sys', 'MochaTouchVhf.sys', 'mochawifi.sys', 'MochaSdio.sys', 'MochaWlan.sys')


def pinned(path, known):
    data = Path(path).read_bytes()
    need(sha(data).startswith(known), f'{path} is not the one of the card')
    return data


def programs():
    """place on C: -> content"""
    out = {}
    folder = BUILD / 'gpu-windows-driver-1'
    gpu = json.loads((TRIAD / 'gpu-windows-driver/receipt.json').read_text())
    out['/MochaGpu/gputest.exe'] = pinned(folder / 'gputest.exe', gpu['files']['gputest.exe']['sha256'])
    out['/MochaGpu/GPU-TEST.cmd'] = pinned(TRIAD / 'gpu-card-1/GPU-TEST.cmd', '70fd047e359014d0')
    out['/MochaGpu/mochaum.dll'] = pinned(BUILD / 'gpu-direct3d-3/mochaum.dll', 'f5564f28981b30c4')
    out['/MochaGpu/mochad3d.exe'] = pinned(BUILD / 'gpu-direct3d-3/mochad3d.exe', 'cc4bf26f13e9bed8')
    out['/MochaGpu/D3D-TEST.cmd'] = pinned(TRIAD / 'gpu-card-4/D3D-TEST.cmd', '45f019673176ac78')
    out['/MochaCpu/cputest.exe'] = pinned(BUILD / 'cpu-dvfs-1/cputest.exe', 'fea3bb5653701319')
    out['/MochaCpu/CPU-TEST.cmd'] = pinned(TRIAD / 'cpu-dvfs-1/CPU-TEST.cmd', 'c120cbbbf9f93374')
    out['/MochaEmmc/emmctest.exe'] = pinned(BUILD / 'emmc-card-1/emmctest.exe', '5509edb34f68b283')
    out['/MochaEmmc/EMMC-TEST.cmd'] = pinned(TRIAD / 'emmc-card-1/EMMC-TEST.cmd', 'd0c606af591f1640')
    for i in range(4):
        out[f'/MochaSd/SPEED-{i}.cmd'] = pinned(TRIAD / 'sd-card-1/SPEED.cmd', '9815573e2ed0ff99')
    out['/Mocha Control Center/Mocha Control Center.exe'] = pinned(
        ROOT / 'control-center/Mocha Control Center.exe', json.loads((ROOT / 'control-center/receipt.json').read_text())['output']['sha256'])
    for p in sorted((OUT / 'x86run-0.12/x86run').rglob('*')):            # kept from the first package; dist/ is made anew while its author works
        if p.is_file():
            out['/x86run/' + p.relative_to(OUT / 'x86run-0.12/x86run').as_posix()] = p.read_bytes()
    last = lambda folder: json.loads(max(folder.glob('card-*.json')).read_text())
    card = last(ROOT / 'x86run/build')['after']
    need({k[len('/x86run/'):]: sha(v) for k, v in out.items() if k.startswith('/x86run/')} == {k: v for k, v in card.items() if k != '崩溃记录.txt'}, 'x86run is not the version of the card')
    need(sha(out['/Mocha Control Center/Mocha Control Center.exe']) == last(ROOT / 'control-center')['sha256'], 'the control center is not the version of the card')
    return out


def on_the_card():
    """place -> (SHA-256, record) of what the last write put there, out of the records of all writes to the owner's card"""
    out = {}

    def walk(x, record):
        for k, v in x.items() if isinstance(x, dict) else []:
            if any(w in k.lower() for w in ('before', 'undo', 'unchanged', 'not_changed')):
                continue
            if re.match(r'(Windows|Mocha\w*)/', k) and isinstance(v, dict):
                h = v.get('after_sha256') or v.get('sha256') or ''
                if re.fullmatch('[0-9a-f]{64}', h):
                    out[k.casefold()] = h, record
                    continue
            walk(v, record)
    time_of = lambda p: re.sub(r'\D', '', p.name[:17]).ljust(14, '0')
    for p in sorted(TRIAD.glob('2026-*card-*.json'), key=time_of):
        walk(json.loads(p.read_text()), p.name)
    need(len(out) > 25, 'the records of the writes are not understood')
    return out


def same_as_card(placed):
    """placed: place -> SHA-256. Whatever was written to the card later than this table was made is noticed here."""
    card, n = on_the_card(), 0
    for place, h in placed.items():
        k = place.strip('/').casefold()
        if k in card:
            need(card[k][0] == h, f'{place}: the card has another version since {card[k][1]}; look at it and enter it in this file')
            n += 1
    return n


# ---- the image, as something that can be changed --------------------------------------------------------
def quiet(*cmd, **kw):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    need(r.returncode == 0, f'{cmd[0]} {cmd[1]}: {(r.stderr or r.stdout).strip()[-400:]}')
    return r.stdout


class Loop:
    def __init__(self, path, readonly, at=0, size=0):
        part = ['-o', at, '-s', size] if size else []
        for tries in range(20):
            q = subprocess.run(['udisksctl', 'loop-setup', '--no-user-interaction', *(['-r'] if readonly else []), *map(str, part), '-f', str(path)], capture_output=True, text=True)
            if not q.returncode or 'busy' not in q.stderr:              # somebody else took the same free number at the same moment
                break
            time.sleep(1)
        need(not q.returncode, 'udisksctl loop-setup: ' + q.stderr.strip()[-300:])
        r = q.stdout
        self.device = re.search(r'/dev/loop\d+', r)[0]

    def close(self):
        for _ in range(40):
            r = subprocess.run(['udisksctl', 'loop-delete', '--no-user-interaction', '-b', self.device], capture_output=True, text=True)
            if not r.returncode:
                return
            time.sleep(.5)
        print('WARNING: still there:', self.device, r.stderr.strip())


class Volume:
    """A file system in a file, mounted by the desktop."""

    def __init__(self, path, readonly, at=0, size=0):
        self.loop, self.readonly = Loop(path, readonly, at, size), readonly

    def __enter__(self):
        for _ in range(40):                                             # the desktop may be faster
            r = subprocess.run(['udisksctl', 'mount', '--no-user-interaction', '-b', self.loop.device, *(['-o', 'ro'] if self.readonly else [])], capture_output=True, text=True)
            point = quiet('lsblk', '-nro', 'MOUNTPOINT', self.loop.device).strip()
            if point:
                break
            time.sleep(.5)
        need(point, 'not mounted: ' + r.stderr.strip())
        self.point = Path(point.encode().decode('unicode_escape').encode('latin-1').decode('utf-8'))
        need(self.readonly or not os.statvfs(self.point).f_flag & os.ST_RDONLY, 'the volume mounted read-only')
        return self.point

    def __exit__(self, *exc):
        fd = os.open(self.point, os.O_RDONLY)
        flushed = ctypes.CDLL(None, use_errno=True).syncfs(fd) == 0
        os.close(fd)
        for _ in range(60):
            r = subprocess.run(['udisksctl', 'unmount', '--no-user-interaction', '-b', self.loop.device], capture_output=True, text=True)
            if not r.returncode:
                break
            time.sleep(.5)
        need(not r.returncode and flushed, 'not unmounted: ' + r.stderr.strip())
        self.loop.close()
        return False


def room(size, *folders):
    """The first folder with this much room and 1.5 GB more"""
    found = [Path(f) for f in folders if shutil.disk_usage(f).free > size + (3 << 29)]
    need(found, f'less than {size / 2**30 + 1.5:.1f} GB free in each of: ' + ', '.join(map(str, folders)))
    return found[0]


def unpack(volume):
    """The Windows partition of the image as a file that can be changed; only what is not zero takes room, 4 GB. Returns (ESP, GUIDs)."""
    need(sha_file(IMAGE) == IMAGE_SHA, 'the image is not the one of 2026-11-29')
    xz = subprocess.Popen(['nice', 'xz', '-dc', str(IMAGE)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)

    def take(n):
        out = bytearray()
        while len(out) < n:
            block = xz.stdout.read(n - len(out))
            need(block, 'the image ends too early')
            out += block
        return bytes(out)
    try:
        head = take(writer.ESP_AT)
        need(head[512:520] == b'EFI PART', 'no partition table in the image')
        entries = [head[1024 + 128 * i:1152 + 128 * i] for i in range(3)]
        guid = lambda b: str(uuid.UUID(bytes_le=b))
        ids = dict(disk=guid(head[568:584]), **{n: guid(e[16:32]) for n, e in zip(('esp', 'msr', 'windows'), entries)})
        first, last = struct.unpack_from('<QQ', entries[2], 32)
        need(first * 512 == writer.WINDOWS_AT, 'the Windows partition is not where it should be')
        esp = take(writer.ESP_SIZE)
        take(writer.WINDOWS_AT - writer.ESP_AT - writer.ESP_SIZE)
        size, at, grain = (last - first + 1) * 512, 0, 65536
        nothing = bytes(4 << 20)
        with open(volume, 'xb') as f:
            f.truncate(size)
            while at < size:
                block = take(min(4 << 20, size - at))
                if block != nothing[:len(block)]:
                    for i in range(0, len(block), grain):
                        piece = block[i:i + grain]
                        if piece != nothing[:len(piece)]:
                            os.pwrite(f.fileno(), piece, at + i)
                at += len(block)
            os.fsync(f.fileno())                                        # here, where it is expected to take a minute
    finally:
        xz.kill()
        xz.wait()
    return esp, ids


# ---- the changes ----------------------------------------------------------------------------------------
def modules():
    zh = load('mocha_zh_card', ROOT / 'zh-cn/card.py')
    return dict(zh=zh, gpu=zh.gpu, desk=zh.desk, emmc=load('mocha_emmc_card', TRIAD / 'emmc-card-1/card.py'), screen=load('mocha_screen_card', TRIAD / 'display-card-1/card.py'))


def system_plan(m, hive):
    """All changes of SYSTEM: key -> values. The same that the scripts have entered on the owner's card."""
    zh, gpu, desk, emmc, screen = (m[k] for k in ('zh', 'gpu', 'desk', 'emmc', 'screen'))
    _, sets = desk.control_sets(hive)
    need(len(sets) == 1, 'more than one control set in use')
    cs, out = sets[0], {}
    for name in ('mochagpu', 'mochadisp', 'mochacpu', 'SdhciEmmc'):
        need(not gpu.walk(hive, cs, 'Services', name), name + ' is there already')
    # four processors: ../triad-r7/cpu-ap-desk4/card.py
    out[f'\\{cs}\\Control\\OSExtensionDatabase\\{desk.KEY}'] = {desk.VALUE: gpu.text(desk.DATA)}
    # graphics: the plan is that of the card, but here Windows has not seen the device yet, so its entry is made as emmc-card-1 makes one
    instance = gpu.free_instance(hive, cs)
    graphics = gpu.plan(cs, instance)
    device = f'\\{cs}\\Enum\\ACPI\\MOCH0016\\0'
    if not gpu.walk(hive, cs, 'Enum', 'ACPI', 'MOCH0016', '0'):
        # switched off (ConfigFlags 1), as it was written to the owner's card: GPU-TEST.cmd switches it on, the desktop does without it
        graphics[device] = {**graphics[device], 'HardwareID': gpu.text('ACPI\\VEN_MOCH&DEV_0016\0ACPI\\MOCH0016\0*MOCH0016', 7),
                            'Capabilities': gpu.number(0x30), 'ContainerID': gpu.text('{00000000-0000-0000-ffff-ffffffffffff}')}
        out[f'\\{cs}\\Enum\\ACPI\\MOCH0016'] = {}
        out[device + '\\Device Parameters'] = {}
    out.update(graphics)
    out.update(screen.plan(cs))
    out[f'\\{cs}\\Control\\CrashControl'] = {'AutoReboot': gpu.number(0), 'DisplayParameters': gpu.number(1)}
    out[f'\\{cs}\\Services\\mochacpu'] = {'DisplayName': gpu.text('Mocha processor clock and temperature (reads only)'), 'Type': gpu.number(1), 'Start': gpu.number(3),
                                         'ErrorControl': gpu.number(1), 'ImagePath': gpu.text('\\SystemRoot\\System32\\drivers\\mochacpu.sys', 2)}
    node = gpu.walk(hive, cs, 'Control', 'Class', emmc.CLASS)
    need(node, 'no class of SD hosts')
    taken = {hive.node_name(c) for c in hive.node_children(node)}
    out.update(emmc.plan(cs, next(f'{n:04}' for n in range(10000) if f'{n:04}' not in taken), emmc.commands_of(hive, cs)))
    installed, shown = zh.language(hive, cs)
    need('zh-CN' not in installed and shown in (None, zh.ENGLISH), f'the language is not as expected: {installed}, {shown}')      # None: never chosen
    out.update(zh.plan(hive, cs, False))
    return out


def policy_plan(m):
    """SOFTWARE: the owner's decision of 2026-12-21 ("改成 0", "改"), without which Microsoft's own programs do not open here."""
    return {'\\Microsoft\\Windows\\CurrentVersion\\Policies\\System': {'EnableLUA': m['gpu'].number(0)}}


def registry(tree, m):
    """file -> (old bytes, new bytes), and what changes"""
    zh, hives, notes = m['zh'], {}, {}
    for name, change in (('SYSTEM', lambda h: system_plan(m, h)), ('SOFTWARE', lambda h: policy_plan(m))):
        at = tree.find('/Windows/System32/config/' + name)
        old = at.read_bytes()
        new, notes[name] = zh.edit(old, change)
        hives[at] = (old, new)
    for name, place in zh.hives_of(tree).items():
        if name in ('logon', 'default-user'):                           # not defaultuser0, who asks for the account and is deleted then:
            at = tree.find(place)                                       # that one names no language, so it follows the system
            old = at.read_bytes()
            new, notes[name] = zh.edit(old, lambda h: {'\\Control Panel\\Desktop': {'PreferredUILanguages': zh.CHINESE}})
            hives[at] = (old, new)
    return hives, notes


def apply(root, m):
    zh, gpu = m['zh'], m['gpu']
    tree, made = zh.Tree(root), []
    fits = zh.english(tree)
    need(not fits['other'], f"{len(fits['other'])} English files are not those of the installation image")
    hives, notes = registry(tree, m)                                    # first: if a plan does not fit, nothing has been changed yet
    say('registry planned:', {k: len(v) for k, v in notes.items()})

    # drivers: over the older version of the same name, in System32\drivers and in the driver store
    store = tree.find('/Windows/System32/DriverStore/FileRepository')
    folder = tree.find('/Windows/System32/drivers')
    replaced = {}
    for name, (data, _, _, _) in drivers().items():
        places = []
        there = gpu.desk.child(folder, name)
        if name in PACKAGED:
            packages = [e for e in os.scandir(store) if e.name.casefold().startswith(name.split('.')[0].casefold() + '.inf_arm_')]
            need(len(packages) == 1, f'{name}: {len(packages)} packages in the driver store')
            places.append(next(p for p in Path(packages[0].path).iterdir() if p.name.casefold() == name.casefold()))
            need((there is None) == (name in ('MochaAud.sys', 'MochaWlan.sys')), name + ': installed already, or not yet')
            places += [there] if there else []
        elif name == 'mochasd3.sys':                                    # as on the owner's card: the installed one only
            need(there, name + ' is not installed')
            places.append(there)
        else:
            need(there is None, name + ' is there already')
            places.append(folder / name)
        for p in places:
            replaced['/' + p.relative_to(root).as_posix()] = sha(p.read_bytes()) if p.exists() else None
            if not p.exists() or p.read_bytes() != data:
                gpu.put(p, data)
    files = {'/Windows/System32/' + m['desk'].DATA: pinned(m['desk'].EXT, m['desk'].EXT_SHA),
             '/Windows/System32/acpitabl.dat': pinned(BUILD / 'emmc-1/SDC4.aml', 'a893346bf4433d70'),
             '/Windows/System32/drivers/mochagpu.dat': bytes(4096), '/Windows/System32/drivers/mochadisp.dat': bytes(4096),
             '/Windows/System32/drivers/' + gpu.FW: gpu.files()[gpu.DRIVERS, gpu.FW], **programs()}
    for place, data in files.items():
        need(tree.find(place) is None, place + ' is there already')
        folder, name = place.rsplit('/', 1)
        gpu.put((tree.folder(folder, made) if folder else root) / name, data)

    placed = {**{p: sha(d) for p, d in files.items()}, **{p: sha((root / p.strip('/')).read_bytes()) for p in replaced}}
    say(same_as_card(placed), 'files are those of the last writes to the card')

    chinese = zh.content()
    marks = {}
    for f in zh.folders_around(tree, chinese):
        value = os.getxattr(tree.find(f), zh.ATTRIBUTES)
        if value[0] & 1:                                                # Linux makes no file in a folder with this mark
            marks[f] = value
            os.setxattr(tree.find(f), zh.ATTRIBUTES, bytes([value[0] & ~1]) + value[1:])
    try:
        for place, (source, _) in chinese.items():
            folder, name = place.rsplit('/', 1)
            need(tree.find(place) is None, place + ' is there already')
            with open(tree.folder(folder, made) / name, 'wb') as f:
                f.write(source.read_bytes())
    finally:
        for f, value in marks.items():
            os.setxattr(tree.find(f), zh.ATTRIBUTES, value)
    for at, (old, new) in hives.items():
        need(at.read_bytes() == old, at.name + ' changed meanwhile')
        gpu.write_blocks(at, old, new)

    # who may read what: the files must be as open as those next to them
    tree = zh.Tree(root)
    may = zh.rights(tree, {p: None for p in [*chinese, *files]})
    closed = [p for who, ps in may.items() for p in ps if 'Users' not in who and 'Everyone' not in who and not p.startswith('/Windows/PLA/')]
    need(not closed, f'users could not read {len(closed)} files, such as {closed[:3]}')
    return dict(registry=notes, drivers_replaced=replaced, chinese_files=len(chinese), other_files={p: sha(d) for p, d in files.items()}, folders_made=len(made),
                may_be_read_by={k: len(v) for k, v in may.items()}, hives={a.name: sha(n) for a, (_, n) in hives.items()})


def check(root, m, notes):
    """Once more, read-only, independent of apply(): what is in the volume."""
    zh = m['zh']
    tree = zh.Tree(root)
    for place, known in notes['other_files'].items():
        need(sha_file(tree.find(place)) == known, place + ' reads back differently')
    for place in notes['drivers_replaced']:
        name = place.rsplit('/', 1)[1]
        want = next(d for n, (d, *_) in drivers().items() if n.casefold() == name.casefold())
        need(tree.find(place).read_bytes() == want, place + ' reads back differently')
    need(all(sha_file(tree.find(p)) == h for p, (_, h) in zh.content().items()), 'a Chinese file reads back differently')
    users = sorted(e.name for e in os.scandir(tree.find('/Users')) if e.is_dir(follow_symlinks=False))
    need(tree.find('/ProgramData/Microsoft/Wlansvc/Profiles/Interfaces') is None, 'there are stored WLAN networks in the image')
    return users


# ---- commands -------------------------------------------------------------------------------------------
def wim(*args, **kw):
    env = dict(os.environ, LD_LIBRARY_PATH=str(WIMLIB / 'lib/x86_64-linux-gnu'), LC_ALL='C.UTF-8')
    r = subprocess.run([str(WIMLIB / 'bin/wimlib-imagex'), *map(str, args)], capture_output=True, text=True, env=env, **kw)
    need(r.returncode == 0, f'wimlib {args[0]}: ' + (r.stderr or r.stdout)[-600:])
    return r.stdout


def system():
    OUT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(exist_ok=True)
    m = modules()
    drivers(), programs()                                               # if a file is not the right one, that is said now
    volume = room(4200 << 20, '/var/tmp', OUT) / 'mocha-flash-volume.ntfs'
    volume.unlink(missing_ok=True)
    say('unpacking the Windows partition')
    try:
        esp, ids = unpack(volume)
        with Volume(volume, False) as root:
            say('changing the system')
            notes = apply(root, m)
        with Volume(volume, True) as root:
            notes['users'] = check(root, m, notes)
        say('packing', notes['chinese_files'], 'Chinese files,', len(notes['other_files']), 'others; users:', notes['users'])
        wim('capture', volume, FRESH, 'Mocha Windows 10 15035', '--compress=LZX', '--strict-acls', '--check', '--threads=8', '--config=' + str(HERE / 'capture.ini'))
    finally:
        volume.unlink(missing_ok=True)
    (WORK / 'esp.img').write_bytes(esp)
    (WORK / 'notes.json').write_text(json.dumps(dict(ids=ids, what=notes)))
    place()


FRESH = WORK / 'windows.wim.new'


def place():
    """From memory to the disk of the project; again after "no room"."""
    made, esp, target = json.loads((WORK / 'notes.json').read_text()), (WORK / 'esp.img').read_bytes(), OUT / 'windows.wim'
    need(shutil.disk_usage(OUT).free > FRESH.stat().st_size + ROOM_LEFT, f'no room on the disk of the project; make some and run "place" (it waits in {FRESH})')
    shutil.copyfile(FRESH, target.with_suffix('.new'))
    os.replace(target.with_suffix('.new'), target)
    (OUT / 'esp.img.gz').write_bytes(gzip.compress(esp, 9, mtime=0))
    with tempfile.TemporaryDirectory(prefix='mocha-flash-', dir='/dev/shm') as tmp:
        tools = Path(tmp) / '程序/tools'
        tools.mkdir(parents=True)
        put_tools(tools)
        entries, listing = writer.listing(tmp, target, 1)
        (OUT / 'files.tsv.gz').write_bytes(hashes(tmp, target))
    result = dict(made=time.strftime('%Y-%m-%d'), image_sha256=IMAGE_SHA, windows=dict(bytes=target.stat().st_size, sha256=sha_file(target), index=1, entries=entries, listing_sha256=listing),
                  esp=dict(bytes=len(esp), sha256=sha(esp), packed_sha256=sha_file(OUT / 'esp.img.gz')), **made)
    need(result['windows']['sha256'] == sha_file(FRESH), 'the copy differs')
    (OUT / 'system.json').write_text(json.dumps(result, indent=1, ensure_ascii=False) + '\n')
    shutil.rmtree(WORK)
    say('done:', target.stat().st_size >> 20, 'MiB,', entries, 'files and folders')


def hashes(folder, wim_file):
    """For the Windows version of the tool, which reads every file back: SHA-1, bytes, path of each name that has a content"""
    out, entry = [], {}
    text = subprocess.run([str(Path(folder) / '程序/tools/wimlib-imagex'), 'dir', str(wim_file), '1', '--detailed'], capture_output=True, check=True,
                          env={'PATH': writer.PATH, 'LC_ALL': 'C.UTF-8', 'LD_LIBRARY_PATH': str(Path(folder) / '程序/tools')}).stdout.decode('utf-8', 'surrogateescape')
    for block in re.split(r'^-{20,}$', text, flags=re.M):
        path = re.search(r'^Full Path\s*= "(.*)"$', block, re.M)
        if not path:
            continue
        attributes = int(re.search(r'^Attributes\s*= 0x([0-9a-f]+)', block, re.M)[1], 16)
        if attributes & 0x410:                                          # folders, links
            continue
        body = block.split('Named data stream', 1)[0]
        digest, size = re.search(r'^\s*Hash\s*= 0x([0-9a-f]{40})', body, re.M), re.search(r'^\s*Uncompressed size\s*= (\d+)', body, re.M)
        out.append(f"{digest[1] if digest and size else 'da39a3ee5e6b4b0d3255bfef95601890afd80709'}\t{size[1] if size else 0}\t{path[1]}")
    need(len(out) > 3 and len(set(out)) == len(out), 'the list of the files is not understood')
    return gzip.compress('\n'.join(sorted(out)).encode('utf-8', 'surrogatepass') + b'\n', 9, mtime=0)


def put_tools(folder):
    shutil.copyfile(WIMLIB / 'bin/wimlib-imagex', folder / 'wimlib-imagex')
    shutil.copyfile((WIMLIB / 'lib/x86_64-linux-gnu/libwim.so.15').resolve(), folder / 'libwim.so.15')
    (folder / 'wimlib-imagex').chmod(0o755)


WINDOWS_TOOL = OUT / '刷系统.exe'                                          # built and tested by GitHub from windows/, taken from the release
WIFI_FIRMWARE = ROOT / 'build' / 'windows-triad-r7/tf-ap-desk4-touch-any-1/mocha-tf-ap-desk4-touch-any-1.img'          # the one that pack.py names
READ_ME = """小米平板 1 刷机包
==================

打开方法
  Windows 电脑：双击“刷系统.exe”，在弹出的窗口里点“是”。需要 64 位的 Windows 10（1703）或更新的版本。
                程序没有数字签名，Windows 可能会提醒“未知发布者”。
  Linux 电脑：  右键点“刷系统”→“作为程序运行”。写卡的时候会问这台电脑的密码。

里面有什么
  刷系统.exe    刷系统工具，Windows 版
  刷系统        刷系统工具，Linux 版
  程序          Linux 版工具本身
  系统          整套 Windows：已经装好下面的驱动、中文界面和软件
  驱动          每个驱动单独一份，要单独换的时候用；平时用不到
  平板固件      带无线的启动固件，从电脑临时启动平板时用。三种触摸芯片都会认，真机上只试过 Atmel 1664T
  清单.txt      每样东西是哪一版、能不能用

要知道的
  * 刷系统会清空整张卡。
  * 只能刷到内存卡。刷到平板的内部存储暂时不支持。
  * 平板要先装好启动菜单。启动菜单的镜像里有机主自己的安卓内核，所以没有放进来。
  * 里面有微软、NVIDIA 和 Broadcom 的文件，只供自己用，请不要发到网上。
"""


def package():
    need(subprocess.run(['pgrep', '-f', '刷系统.py|writer.py'], capture_output=True).returncode, 'the tool is open; close it first')
    made = json.loads((OUT / 'system.json').read_text())
    need(sha_file(OUT / 'windows.wim') == made['windows']['sha256'] and sha_file(OUT / 'esp.img.gz') == made['esp']['packed_sha256'], 'run "system" first')
    logs = PACKAGE / '日志'
    for name in ('刷系统', '刷系统.exe', '程序', '驱动', '平板固件', '先看这里.txt', '清单.txt', '系统'):          # ours; the notes of the tool stay
        p = PACKAGE / name
        shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)
    for d in ('程序/tools', '系统', '驱动', '平板固件'):
        (PACKAGE / d).mkdir(parents=True, exist_ok=True)
    shutil.copy2(HERE / '刷系统', PACKAGE / '刷系统')
    shutil.copyfile(WINDOWS_TOOL, PACKAGE / '刷系统.exe')
    for name in ('刷系统.py', 'maker.py', 'writer.py', 'words.json'):
        shutil.copyfile(HERE / 'app' / name, PACKAGE / '程序' / name)
    put_tools(PACKAGE / '程序/tools')
    for name in ('windows.wim', 'esp.img.gz', 'files.tsv.gz'):                          # the same file, not a second gigabyte
        os.link(OUT / name, PACKAGE / '系统' / name)
    shutil.copyfile(HERE / 'capture.ini', PACKAGE / '系统/capture.ini')
    rows = [('驱动', '用处', '现在怎样', 'SHA-256')]
    for name, (data, _, use, state) in drivers().items():
        (PACKAGE / '驱动' / name).write_bytes(data)
        rows.append((name, use, state, sha(data)[:16]))
    shutil.copyfile(WIFI_FIRMWARE, PACKAGE / '平板固件/带无线-从电脑临时启动.img')
    text = [f"系统：Windows 10 企业版 ARM32，15035，{made['made']} 做好", '', *('  '.join(f'{c}' for c in r) for r in rows), '',
            '软件：设备管理软件（C:\\Mocha Control Center）、x86run 0.12（C:\\x86run）', f"中文界面：{made['what']['chinese_files']} 个文件",
            '测试和换档：C:\\MochaGpu、C:\\MochaCpu、C:\\MochaEmmc、C:\\MochaSd', '用户账户控制：关着（不关的话，好几个自带的程序打不开）', '蓝屏时：停住并显示参数，不自己重启']
    (PACKAGE / '清单.txt').write_text('\n'.join(text) + '\n')
    (PACKAGE / '先看这里.txt').write_text(READ_ME)
    used = ['系统/windows.wim', '系统/esp.img.gz', '系统/files.tsv.gz', '系统/capture.ini', '程序/tools/wimlib-imagex', '程序/tools/libwim.so.15']
    facts = lambda n: dict(bytes=(PACKAGE / n).stat().st_size, sha256=sha_file(PACKAGE / n))
    result = dict(format=2, name='Windows 10 15035 中文版（带全部驱动）', made=made['made'], tested_on_tablet=False, files={n: facts(n) for n in used},
                  esp=dict(file='系统/esp.img.gz', bytes=made['esp']['bytes'], sha256=made['esp']['sha256']),
                  windows=dict(file='系统/windows.wim', capture='系统/capture.ini', hashes='系统/files.tsv.gz', **{k: made['windows'][k] for k in ('index', 'entries', 'listing_sha256')}), ids=made['ids'])
    (PACKAGE / '系统/package.json').write_text(json.dumps(result, indent=1, ensure_ascii=False) + '\n')
    everything = sorted(p for p in PACKAGE.rglob('*') if p.is_file() and logs not in p.parents)
    receipt = dict(kind='刷机包', made=time.strftime('%Y-%m-%dT%H%M%S%z'), files={p.relative_to(PACKAGE).as_posix(): sha_file(p) for p in everything},
                   sources={p.relative_to(ROOT).as_posix(): sha_file(p) for p in sources()}, system_json_sha256=sha_file(OUT / 'system.json'), board='not contacted', card='not written')
    (HERE / 'receipt.json').write_text(json.dumps(receipt, indent=1, ensure_ascii=False) + '\n')
    say(f"刷机包：{len(everything)} 个文件，{sum(p.stat().st_size for p in everything) >> 20} MiB；receipt {sha_file(HERE / 'receipt.json')[:16]}")


def sources():
    return sorted(p for p in HERE.rglob('*') if p.is_file() and p.name not in ('receipt.json', 'README.md') and '__pycache__' not in p.parts)


def tool():
    """A new tool for 刷机包; the system in it stays. (listing_sha256 is what the tool of today makes of the same WIM.)"""
    need(subprocess.run(['pgrep', '-f', '刷系统.py|writer.py'], capture_output=True).returncode, 'the tool is open; close it first')
    receipt, path = json.loads((HERE / 'receipt.json').read_text()), PACKAGE / '系统/package.json'
    p, made = json.loads(path.read_text()), json.loads((OUT / 'system.json').read_text())
    need(sha_file(PACKAGE / '系统/windows.wim') == p['files']['系统/windows.wim']['sha256'] == made['windows']['sha256'], '刷机包 has another system')
    for name in ('刷系统.py', 'maker.py', 'writer.py', 'words.json'):
        shutil.copyfile(HERE / 'app' / name, PACKAGE / '程序' / name)
    entries, there = writer.listing(PACKAGE, PACKAGE / '系统/windows.wim', 1)
    need(entries == p['windows']['entries'], 'another number of files')
    p['windows']['listing_sha256'] = made['windows']['listing_sha256'] = there
    path.write_text(json.dumps(p, indent=1, ensure_ascii=False) + '\n')
    (OUT / 'system.json').write_text(json.dumps(made, indent=1, ensure_ascii=False) + '\n')
    receipt['files'].update({q.relative_to(PACKAGE).as_posix(): sha_file(q) for q in (path, *(PACKAGE / '程序').glob('*.*')) if q.is_file()})
    receipt['system_json_sha256'] = sha_file(OUT / 'system.json')
    (HERE / 'receipt.json').write_text(json.dumps(receipt, indent=1, ensure_ascii=False) + '\n')
    changed()


def firmware():
    """A new boot firmware for 刷机包; everything else in it stays."""
    need(subprocess.run(['pgrep', '-f', '刷系统.py|writer.py'], capture_output=True).returncode, 'the tool is open; close it first')
    want = re.search(r"^BOOT = '([0-9a-f]{64})'$", (HERE / 'pack.py').read_text(), re.M)[1]
    need(sha_file(WIFI_FIRMWARE) == want, 'the firmware is not the one that pack.py names')
    receipt, there = json.loads((HERE / 'receipt.json').read_text()), PACKAGE / '平板固件/带无线-从电脑临时启动.img'
    need(sha_file(there) in (receipt['files'][there.relative_to(PACKAGE).as_posix()], want), 'the firmware in 刷机包 is not that of the receipt')
    new = there.with_suffix('.new')
    shutil.copyfile(WIFI_FIRMWARE, new)
    os.replace(new, there)
    (PACKAGE / '先看这里.txt').write_text(READ_ME)
    receipt['files'].update({p.relative_to(PACKAGE).as_posix(): sha_file(p) for p in (there, PACKAGE / '先看这里.txt')})
    (HERE / 'receipt.json').write_text(json.dumps(receipt, indent=1, ensure_ascii=False) + '\n')
    changed()


def changed():
    """The tool or what is published has changed, 刷机包 has not: only that part of the receipt is new."""
    receipt, made = json.loads((HERE / 'receipt.json').read_text()), OUT / 'additions'
    receipt['sources'] = {p.relative_to(ROOT).as_posix(): sha_file(p) for p in sources()}
    receipt['published'] = dict(made=time.strftime('%Y-%m-%dT%H%M%S%z'), files={n: sha_file(made / n) for n in ('additions.json', 'ours.bin.gz')}, boot_firmware=sha_file(WIFI_FIRMWARE))
    (HERE / 'receipt.json').write_text(json.dumps(receipt, indent=1, ensure_ascii=False) + '\n')
    say('receipt', sha_file(HERE / 'receipt.json')[:16])


def verify():
    receipt = json.loads((HERE / 'receipt.json').read_text())
    there = {p.relative_to(PACKAGE).as_posix(): sha_file(p) for p in PACKAGE.rglob('*') if p.is_file() and PACKAGE / '日志' not in p.parents}
    need(there == receipt['files'], '刷机包 differs: ' + ', '.join(sorted(k for k in {*there, *receipt['files']} if there.get(k) != receipt['files'].get(k))[:6]))
    now = {p.relative_to(ROOT).as_posix(): sha_file(p) for p in sources()}
    need(now == receipt['sources'], 'sources differ: ' + ', '.join(sorted(k for k in {*now, *receipt['sources']} if now.get(k) != receipt['sources'].get(k))))
    need('published' not in receipt or all(sha_file(OUT / 'additions' / n) == h for n, h in receipt['published']['files'].items()), 'additions differ')
    writer.check_package(PACKAGE, writer.package(PACKAGE), lambda _: None)
    say('OK:', len(there), 'files')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument('what', choices=('system', 'place', 'package', 'firmware', 'tool', 'changed', 'verify'))
    globals()[cli.parse_args().what]()

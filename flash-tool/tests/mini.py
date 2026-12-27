#!/usr/bin/python3 -B
"""Small packages, to try the tool in seconds. Everything in them is made up.

  mini.py NEW-FOLDER          a finished package, as 刷机包/ is
  mini.py --make NEW-FOLDER   the tool as it is published: 程序, 制作, and beside them 原版/ with a Windows image to make a package of, and images that must be refused"""
import gzip
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[1]))
import build
import recipe
import wim
w = build.writer
digest = lambda data: hashlib.sha256(data).hexdigest()
sha1 = lambda data: hashlib.sha1(data).digest()
some = lambda seed, n: random.Random(seed).randbytes(n)
FILES = {'Windows/big.bin': 9_000_001, 'Windows/System32/a.dll': 70_000, 'Windows/System32/中文/说明.txt': 300, 'Windows/System32/empty': 0}
MORE = {'Windows/System32/config/SYSTEM': 300_000, 'Windows/Boot/EFI/boot.efi': 200_000}          # what a recipe takes pieces of


def ids():
    return {k: str(uuid.uuid4()) for k in ('disk', 'esp', 'msr', 'windows')}


def image(target, files, *options):
    """An image of an NTFS volume with these files in it, one with a second name and a link to a folder"""
    with tempfile.TemporaryDirectory(prefix='mocha-flash-mini-', dir='/dev/shm') as tmp:
        tree, volume = Path(tmp) / 'tree', Path(tmp) / 'volume.ntfs'
        for i, (name, size) in enumerate(files.items()):
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            (tree / name).write_bytes(some(i, size))
        os.link(tree / 'Windows/System32/a.dll', tree / 'Windows/System32/b.dll')
        os.symlink('Windows', tree / 'link')
        with open(volume, 'wb') as f:
            f.truncate(200 << 20)
        subprocess.run(['/usr/sbin/mkntfs', '-F', '-Q', '-q', str(volume)], check=True, capture_output=True)
        build.wim('capture', tree, Path(tmp) / 'tree.wim', 'x')
        build.wim('apply', Path(tmp) / 'tree.wim', '1', volume)
        build.wim('capture', volume, target, 'mini', '--compress=LZX', '--strict-acls', '--config=' + str(build.HERE / 'capture.ini'), *options)


def make(folder):
    tools, system = folder / '程序/tools', folder / '系统'
    for d in (tools, system):
        d.mkdir(parents=True)
    build.put_tools(tools)
    shutil.copyfile(build.HERE / 'capture.ini', system / 'capture.ini')
    esp = some(1, 1 << 20) + bytes(w.ESP_SIZE - (1 << 20))
    (system / 'esp.img.gz').write_bytes(gzip.compress(esp, 1, mtime=0))
    image(system / 'windows.wim', FILES)
    (system / 'files.tsv.gz').write_bytes(build.hashes(folder, system / 'windows.wim'))
    entries, listing = w.listing(folder, system / 'windows.wim', 1)
    used = ('系统/windows.wim', '系统/esp.img.gz', '系统/files.tsv.gz', '系统/capture.ini', '程序/tools/wimlib-imagex', '程序/tools/libwim.so.15')
    (system / 'package.json').write_text(json.dumps(dict(
        format=2, name='试验用的小包', made='2026-12-27', tested_on_tablet=False,
        files={n: dict(bytes=(folder / n).stat().st_size, sha256=digest((folder / n).read_bytes())) for n in used},
        esp=dict(file='系统/esp.img.gz', bytes=len(esp), sha256=digest(esp)),
        windows=dict(file='系统/windows.wim', index=1, entries=entries, listing_sha256=listing, capture='系统/capture.ini', hashes='系统/files.tsv.gz'),
        ids=ids()), ensure_ascii=False, indent=1))
    print(folder, entries, 'files and folders')


def version(arch=5, build_=15035, edition='Enterprise', language='en-US'):
    return [f'--image-property=WINDOWS/{k}={v}' for k, v in {'ARCH': arch, 'VERSION/MAJOR': 10, 'VERSION/MINOR': 0, 'VERSION/BUILD': build_, 'VERSION/SPBUILD': 0,
                                                            'EDITIONID': edition, 'LANGUAGES/DEFAULT': language}.items()]


def to_make(folder):
    """The same way as ../additions.py goes, with made-up files"""
    tools, given, own = folder / '程序/tools', folder / '制作', folder / '原版'
    for d in (tools, given, own / '固件'):
        d.mkdir(parents=True)
    build.put_tools(tools)
    for p in (build.HERE / 'app').iterdir():
        if p.is_file():
            shutil.copyfile(p, folder / '程序' / p.name)
    shutil.copyfile(build.HERE / 'capture.ini', given / 'capture.ini')
    files = {**FILES, **MORE}
    image(own / 'install.wim', files, *version())
    # images that must be refused
    for name, other in {'x64.wim': version(arch=9), 'newer.wim': version(build_=15063)}.items():
        shutil.copyfile(own / 'install.wim', own / name)
        build.wim('info', own / name, 1, *other)
    image(own / 'changed.wim', {**files, 'Windows/System32/config/SYSTEM': 300_001}, *version())
    image(own / 'missing.wim', {**files, 'Windows/big.bin': 9_000_000}, *version())
    data = (own / 'install.wim').read_bytes()
    (own / 'half.wim').write_bytes(data[:len(data) // 2])
    (own / 'part.swm').write_bytes(data[:40] + struct.pack('<HH', 1, 2) + data[44:])
    (own / 'text.wim').write_bytes(b'this is not an image\n' * 50)
    firmware = {'fw_bcmdhd.bin': some(100, 50_000), 'nvram.txt': some(101, 3000)}
    for n, d in firmware.items():
        (own / '固件' / n).write_bytes(d)
    with zipfile.ZipFile(own / '小米.zip', 'w', zipfile.ZIP_DEFLATED) as z:
        for n, d in firmware.items():
            z.writestr('system/etc/firmware/' + n, d)
    with zipfile.ZipFile(own / '别的.zip', 'w') as z:
        z.writestr('system/build.prop', b'x')

    names = list(files)
    sources = {'/' + n: some(names.index(n), files[n]) for n in MORE}
    hive, boot = sources.values()
    esp = b'our own beginning'.ljust(512, b'.') + boot + bytes(512 - len(boot) % 512) + some(50, 3000) + boot[512:90_000]
    esp += bytes(w.ESP_SIZE - len(esp))
    store = recipe.Store()
    out = dict(format=3, name='试验用的小包（自己做的）', image=dict(arch='5', version='10.0.15035.0', edition='Enterprise', language='en-US'),
               sources={n: dict(bytes=len(d), sha256=digest(d)) for n, d in sources.items()}, firmware={n: dict(bytes=len(d), sha256=digest(d)) for n, d in firmware.items()}, variants={})
    raw = wim.metadata_of(build.WIMLIB, own / 'install.wim', 1)
    known = recipe.Sources({**sources, **firmware})
    result = lambda data, pieces: dict(bytes=len(data), sha256=digest(data), pieces=recipe.finish(data, pieces, store))
    for key in ('', 'uac', 'wlan', 'wlan+uac'):
        ours = {'/Windows/System32/config/SYSTEM': hive[:100_000] + some(60, 5000) + hive[104_000:], '/Windows/System32/ours.sys': some(61, 40_000) + (firmware['fw_bcmdhd.bin'] if 'wlan' in key else b''),
                '/Windows/Setup/Scripts/SetupComplete.cmd': b'rem ' + key.encode()}
        m, sizes = wim.Metadata(raw), {r['sha1']: r['size'] for r in wim.resources(open(own / 'install.wim', 'rb'))}
        for f in ('/Windows/Setup', '/Windows/Setup/Scripts'):
            n = m.find('/Windows/System32')
            m.put(f, None, n, m.security[n.security], 134428896000000000)
        for place, data in ours.items():
            n = m.find('/Windows/System32/a.dll')
            m.put(place, sha1(data), n, m.security[n.security], 134428896000000000)
            sizes[sha1(data)] = len(data)
        whole = b''.join(d for _, d in wim.layout({sha1(d): d for d in ours.values()}, m.bytes(), 'mini', str(uuid.UUID(int=7))))
        rows = ''.join(f'{n.sha1.hex()}\t{sizes.get(n.sha1, 0)}\t{p}\n' for p, n in sorted(m.walk(), key=lambda x: x[0]) if not n.attributes & 0x410).encode()
        with tempfile.TemporaryDirectory(prefix='mocha-flash-mini-', dir='/dev/shm') as tmp:
            (Path(tmp) / 'x.wim').write_bytes(whole)
            entries, facts = w.listing(folder, Path(tmp) / 'x.wim', 1)
        out['variants'][key] = {'windows.wim': result(whole, recipe.cover(whole, known)), 'files.tsv': result(rows, [[None, 0, len(rows)]]), 'entries': entries, 'listing_sha256': facts}
    out['esp'] = result(esp, recipe.cover(esp, known))
    out['ids'] = ids()
    out['ours'] = dict(file='ours.bin.gz', bytes=len(store.data), sha256=digest(store.data))
    (given / 'ours.bin.gz').write_bytes(gzip.compress(bytes(store.data), 6, mtime=0))
    (given / 'additions.json').write_text(json.dumps(out, ensure_ascii=False))
    print(folder, len(store.data), 'bytes of ours')


if __name__ == '__main__':
    if sys.argv[1] == '--make':
        to_make(Path(sys.argv[2]).resolve())
    else:
        make(Path(sys.argv[1]).resolve())

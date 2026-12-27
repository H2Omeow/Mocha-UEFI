#!/usr/bin/python3 -B
"""A small package in the format of 刷机包/, to try the tool in seconds.  mini.py NEW-FOLDER"""
import gzip
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[1]))
import build
w = build.writer


def make(folder):
    tools, system = folder / '程序/tools', folder / '系统'
    for d in (tools, system):
        d.mkdir(parents=True)
    build.put_tools(tools)
    shutil.copyfile(build.HERE / 'capture.ini', system / 'capture.ini')
    esp = bytearray(w.ESP_SIZE)
    esp[:1 << 20] = random.Random(1).randbytes(1 << 20)
    (system / 'esp.img.gz').write_bytes(gzip.compress(bytes(esp), 1, mtime=0))
    with tempfile.TemporaryDirectory(prefix='mocha-flash-mini-', dir='/dev/shm') as tmp:
        tree, volume = Path(tmp) / 'tree', Path(tmp) / 'volume.ntfs'
        (tree / 'Windows/System32/中文').mkdir(parents=True)
        for i, (name, size) in enumerate({'Windows/big.bin': 9_000_001, 'Windows/System32/a.dll': 70_000, 'Windows/System32/中文/说明.txt': 300,
                                          'Windows/System32/empty': 0}.items()):
            (tree / name).write_bytes(random.Random(i).randbytes(size))
        os.link(tree / 'Windows/System32/a.dll', tree / 'Windows/System32/b.dll')
        with open(volume, 'wb') as f:
            f.truncate(200 << 20)
        subprocess.run(['/usr/sbin/mkntfs', '-F', '-Q', '-q', str(volume)], check=True, capture_output=True)
        build.wim('capture', tree, Path(tmp) / 'tree.wim', 'x')
        build.wim('apply', Path(tmp) / 'tree.wim', '1', volume)
        build.wim('capture', volume, system / 'windows.wim', 'mini', '--compress=LZX', '--strict-acls', '--config=' + str(system / 'capture.ini'))
    (system / 'files.tsv.gz').write_bytes(build.hashes(folder, system / 'windows.wim'))
    entries, listing = w.listing(folder, system / 'windows.wim', 1)
    digest = lambda data: hashlib.sha256(data).hexdigest()
    used = ('系统/windows.wim', '系统/esp.img.gz', '系统/files.tsv.gz', '系统/capture.ini', '程序/tools/wimlib-imagex', '程序/tools/libwim.so.15')
    (system / 'package.json').write_text(json.dumps(dict(
        format=2, name='试验用的小包', made='2026-12-27', tested_on_tablet=False,
        files={n: dict(bytes=(folder / n).stat().st_size, sha256=digest((folder / n).read_bytes())) for n in used},
        esp=dict(file='系统/esp.img.gz', bytes=len(esp), sha256=digest(esp)),
        windows=dict(file='系统/windows.wim', index=1, entries=entries, listing_sha256=listing, capture='系统/capture.ini', hashes='系统/files.tsv.gz'),
        ids={k: str(uuid.uuid4()) for k in ('disk', 'esp', 'msr', 'windows')}), ensure_ascii=False, indent=1))
    print(folder, entries, 'files and folders')


if __name__ == '__main__':
    make(Path(sys.argv[1]).resolve())

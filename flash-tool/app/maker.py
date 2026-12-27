#!/usr/bin/python3 -IB
"""Makes the system package out of a Windows image that the user has. Runs without special rights, started by 刷系统.py; standard library only.

  maker.py --package DIR --image install.wim [--firmware DIR|ZIP] [--no-uac]

DIR has 制作/additions.json and 制作/ours.bin.gz (see ../additions.py). The result is DIR/系统: the image as it is, a small WIM with the list of
all files and with the contents that are ours, the boot partition, and the description that writer.py works with.
Output: one JSON object per line, as writer.py does it. A line "stop" on standard input, or its end, stops the work.
"""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
import zlib

MIB = 1 << 20
STEPS = ('检查你的 Windows 映像', '取出要用的几个文件', '拼出系统文件', '核对映像里的文件齐不齐', '复制映像')
ARCH = {'0': '32 位电脑版（x86）', '5': 'ARM32', '9': '64 位电脑版（x64）', '12': 'ARM64'}
WANTED = 'Windows 10 的 ARM32 版，版本号 10.0.15035，企业版，英文（en-US）'
FIRMWARE_AT = 'system/etc/firmware/'                                     # in Android, and in Xiaomi's package of the system
stopped = threading.Event()


class Stop(Exception):
    """What the user reads. Nothing else is raised on purpose."""


def need(ok, why):
    if not ok:
        raise Stop(why)


def say(**what):
    print(json.dumps(what, ensure_ascii=False), flush=True)


def at(n, part=None):
    need(not stopped.is_set(), '已经停止')
    say(step=n, text=STEPS[n], part=part)


# ---- the image of the user ------------------------------------------------------------------------------
def header(f):
    f.seek(0)
    head = f.read(208)
    need(len(head) == 208 and head[:8] == b'MSWIM\0\0\0', '这不是 Windows 映像文件。要选的是 sources 文件夹里的 install.wim')
    version, flags = struct.unpack_from('<II', head, 12)
    need(version != 0xe00, '这是 install.esd，压缩方式不一样。请先把它转换成 install.wim')
    need(struct.unpack_from('<HH', head, 40) == (1, 1), '这个映像被分成了几个文件（.swm），请先合并成一个 install.wim')
    return head


def images(f):
    """what the WIM says about the images in it"""
    size, where, _ = struct.unpack_from('<QQQ', header(f), 72)
    f.seek(where)
    data = f.read(size & (1 << 56) - 1)
    need(data and len(data) == size & (1 << 56) - 1, '映像文件不完整，可能没有下载完或者没有复制完')
    try:
        root = ET.fromstring(data.decode('utf-16'))
    except (ET.ParseError, UnicodeError):
        raise Stop('映像文件坏了：里面的说明读不出来')
    text = lambda i, p: (i.findtext(p) or '').strip()
    return [dict(index=int(i.get('INDEX', '0')), name=text(i, 'NAME'), arch=text(i, 'WINDOWS/ARCH'), edition=text(i, 'WINDOWS/EDITIONID'), language=text(i, 'WINDOWS/LANGUAGES/DEFAULT'),
                 version='.'.join(text(i, 'WINDOWS/VERSION/' + k) or '0' for k in ('MAJOR', 'MINOR', 'BUILD', 'SPBUILD'))) for i in root.findall('IMAGE')]


def choose(found, want):
    """the number of the image that fits, or in words why none does"""
    fits = [i for i in found if i['arch'] == want['arch'] and i['version'] == want['version'] and i['edition'] == want['edition'] and i['language'] == want['language']]
    if fits:
        return fits[0]
    need(found, '这个映像文件里没有 Windows')
    parts = []
    for i in found[:4]:
        parts.append(f"{i['name'] or '没有名字'}：版本 {i['version']}，{ARCH.get(i['arch'], '不认识的处理器')}，{i['edition'] or '版本类型不明'}，{i['language'] or '语言不明'}")
    raise Stop('这个映像不能用。\n要的是：' + WANTED + '。\n你选的是：' + '；'.join(parts) + '。')


def contents(f):
    """the SHA-1 of everything that is in the WIM"""
    size, where, _ = struct.unpack_from('<QQQ', header(f), 48)
    size &= (1 << 56) - 1
    f.seek(where)
    data = f.read(size)
    need(len(data) == size and size % 50 == 0, '映像文件不完整，可能没有下载完或者没有复制完')
    return {data[i + 30:i + 50] for i in range(0, size, 50)}


# ---- pieces ---------------------------------------------------------------------------------------------
def join(pieces, files, target, want, progress):
    """target out of pieces [source, offset, length]; source "0": zeros. files: name -> open file. The result is what it must be, or nothing."""
    h, done = hashlib.sha256(), 0
    with open(target, 'wb') as out:
        for source, where, n in pieces:
            if source != '0':
                files[source].seek(where)
            while n:
                need(not stopped.is_set(), '已经停止')
                data = bytes(min(n, 4 * MIB)) if source == '0' else files[source].read(min(n, 4 * MIB))
                need(data, '制作文件夹里的文件不完整，请重新解压整个工具')
                h.update(data)
                out.write(data)
                n -= len(data)
                done += len(data)
                progress(done / want['bytes'])
    need(done == want['bytes'] and h.hexdigest() == want['sha256'], f'拼出来的 {Path(target).name} 不对。请重新解压整个工具再试')


def firmware(where, want):
    """The two files of the WLAN chip: from a folder with them in it, or from Xiaomi's package (ZIP). {name: bytes}"""
    out, where = {}, Path(where)
    for name, x in want.items():
        data = None
        try:
            if where.is_dir():
                found = [p for p in (where / name, where / 'firmware' / name, where / FIRMWARE_AT / name) if p.is_file()]
                data = found[0].read_bytes() if found and found[0].stat().st_size == x['bytes'] else b'' if found else None
            elif zipfile.is_zipfile(where):
                with zipfile.ZipFile(where) as z:
                    if FIRMWARE_AT + name in z.namelist() and z.getinfo(FIRMWARE_AT + name).file_size <= 1 << 24:
                        data = z.read(FIRMWARE_AT + name)
        except (OSError, zipfile.BadZipFile, RuntimeError):
            data = None
        need(data is not None, f'没有找到无线固件 {name}。要选的是里面有 fw_bcmdhd.bin 和 nvram.txt 的文件夹，或者小米官方系统包（zip）')
        need(hashlib.sha256(data).hexdigest() == x['sha256'], f'{name} 和驱动用的不是同一版。要的是小米官方 V9.2.4.0.KXFCNEK 系统里的那一份')
        out[name] = data
    return out


def tool(folder):
    tools = Path(folder) / '程序/tools'
    if (tools / 'wimlib-imagex').is_file():
        return str(tools / 'wimlib-imagex'), {'PATH': os.defpath, 'LC_ALL': 'C.UTF-8', 'LD_LIBRARY_PATH': str(tools)}
    found = shutil.which('wimlib-imagex')
    need(found, '电脑上缺少 wimlib-imagex，请安装软件包 wimtools')
    return found, {'PATH': os.defpath, 'LC_ALL': 'C.UTF-8'}


def work(folder, image, wlan, uac_off):
    folder, image, begun = Path(folder), Path(image), time.time()
    at(0)
    try:
        plan = json.loads((folder / '制作/additions.json').read_text())
        need(plan.get('format') == 3, '制作文件夹是给别的版本的工具用的')
        packed = folder / '制作' / plan['ours']['file']
        need(packed.is_file(), '')
    except (OSError, ValueError, Stop):
        raise Stop('工具不完整：“制作”文件夹里少了东西。请重新解压整个工具')
    v = plan['variants']['+'.join((['wlan'] if wlan else []) + (['uac'] if uac_off else []))]
    with open(image, 'rb') as f:
        found = choose(images(f), plan['image'])
        have = contents(f)
        size = os.fstat(f.fileno()).st_size
    need(shutil.disk_usage(folder).free > size + plan['esp']['bytes'] + 200 * MIB, f'放这个工具的盘空间不够，要空出 {(size + plan["esp"]["bytes"] >> 30) + 1} GB')
    chip = firmware(wlan, plan['firmware']) if wlan else {}

    new, last = folder / '系统.制作中', folder / '系统'
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir()
    seen = [0]

    def every(n, a=0.0, b=1.0):
        def progress(x):
            if time.time() - seen[0] > .2 or x >= 1:
                seen[0] = time.time()
                at(n, a + (b - a) * x)
        return progress
    try:
        with tempfile.TemporaryDirectory(dir=new, prefix='tmp-') as tmp:
            at(1)
            program, env = tool(folder)
            (Path(tmp) / 'list').write_text('\n'.join(plan['sources']) + '\n')
            p = subprocess.run([program, 'extract', str(image), str(found['index']), '@' + str(Path(tmp) / 'list'), '--dest-dir=' + tmp, '--no-acls', '--preserve-dir-structure'],
                               capture_output=True, env=env)
            need(p.returncode == 0, '从映像里取不出文件，它可能坏了：' + p.stderr.decode('utf-8', 'replace').strip()[-300:])
            files = {}
            try:
                for name, x in plan['sources'].items():
                    path = Path(tmp) / name.strip('/')
                    need(path.is_file() and path.stat().st_size == x['bytes'] and hashlib.sha256(path.read_bytes()).hexdigest() == x['sha256'],
                         f'版本是对的，可是这个映像被别人改过（{name}）。要的是没有改过的原版')
                    files[name] = open(path, 'rb')
                for name, data in chip.items():
                    (Path(tmp) / name).write_bytes(data)
                    files[name] = open(Path(tmp) / name, 'rb')
                at(2, 0)
                h = hashlib.sha256()
                with gzip.open(packed) as f, open(Path(tmp) / 'ours', 'wb') as out:
                    while block := f.read(MIB):
                        h.update(block)
                        out.write(block)
                need(h.hexdigest() == plan['ours']['sha256'], '制作文件夹里的文件坏了，请重新解压整个工具')
                files['o'] = open(Path(tmp) / 'ours', 'rb')
                join(v['windows.wim']['pieces'], files, new / 'windows.wim', v['windows.wim'], every(2, 0, .2))
                join(v['files.tsv']['pieces'], files, new / 'files.tsv', v['files.tsv'], every(2, .2, .3))
                join(plan['esp']['pieces'], files, new / 'esp.img', plan['esp'], every(2, .3, 1))
            except (EOFError, zlib.error, gzip.BadGzipFile):
                raise Stop('制作文件夹里的文件坏了，请重新解压整个工具')
            finally:
                for f in files.values():
                    f.close()
        at(3)
        with open(new / 'windows.wim', 'rb') as f:
            have |= contents(f)
        with open(new / 'files.tsv', encoding='utf-8') as f:
            gone = [line.rstrip('\n').split('\t', 2)[2] for line in f if bytes.fromhex(line[:40]) not in have and line[:40] != '0' * 40]
        need(not gone, f'版本是对的，可是映像里少了 {len(gone)} 个文件（比如 {gone[0] if gone else ""}）。要的是没有改过的原版')

        at(4, 0)
        h, done = hashlib.sha256(), 0
        with open(image, 'rb') as f, open(new / 'install.wim', 'wb') as out:
            while block := f.read(4 * MIB):
                h.update(block)
                out.write(block)
                done += len(block)
                every(4)(min(done / size, 1))
            out.flush()
            os.fsync(out.fileno())
        need(done == size, '映像文件在制作的时候变了，请再试一次')
        shutil.copyfile(folder / '制作/capture.ini', new / 'capture.ini')
        facts = lambda n: dict(bytes=(new / n).stat().st_size, sha256=hashlib.sha256((new / n).read_bytes()).hexdigest())
        listed = {'系统/install.wim': dict(bytes=size, sha256=h.hexdigest()), '系统/capture.ini': facts('capture.ini'),
                  '系统/esp.img': {k: plan['esp'][k] for k in ('bytes', 'sha256')}, **{'系统/' + n: {k: v[n][k] for k in ('bytes', 'sha256')} for n in ('windows.wim', 'files.tsv')}}
        package = dict(format=3, name=plan['name'], made=time.strftime('%Y-%m-%d'), wlan=bool(wlan), uac_off=bool(uac_off), files=listed,
                       esp=dict(file='系统/esp.img', **{k: plan['esp'][k] for k in ('bytes', 'sha256')}),
                       windows=dict(file='系统/windows.wim', base='系统/install.wim', capture='系统/capture.ini', hashes='系统/files.tsv', index=1, entries=v['entries'],
                                    listing_sha256=v['listing_sha256']), ids=plan['ids'])
        (new / 'package.json').write_text(json.dumps(package, indent=1, ensure_ascii=False) + '\n')
        need(not stopped.is_set(), '已经停止')
        if last.exists():
            shutil.rmtree(last)
        os.replace(new, last)
    except BaseException:
        shutil.rmtree(new, ignore_errors=True)
        raise
    return dict(seconds=round(time.time() - begun), wlan=bool(wlan), image=found['name'])


def watch_stdin():
    for line in sys.stdin:
        if line.strip() == 'stop':
            break
    stopped.set()


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument('--package', required=True)
    cli.add_argument('--image', required=True)
    cli.add_argument('--firmware')
    cli.add_argument('--no-uac', action='store_true')
    a = cli.parse_args()
    threading.Thread(target=watch_stdin, daemon=True).start()
    try:
        say(done=work(a.package, a.image, a.firmware, a.no_uac))
    except Stop as e:
        say(error=str(e))
        sys.exit(1)
    except OSError as e:
        say(error='硬盘满了，空出一些地方再试' if e.errno == 28 else f'读写文件的时候出错：{e.strerror}（{e.filename or ""}）')
        sys.exit(1)


if __name__ == '__main__':
    main()

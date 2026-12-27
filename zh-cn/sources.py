#!/usr/bin/python3 -B
"""The inputs of build.py, checked and unpacked into a work folder. Nothing here is changed.

  pack    Microsoft's Chinese language pack of Windows 10 15063 (x86); no pack for 15035 was ever published
  image   Windows 10 15035 (ARM), the one that the tablet runs: its English files, and the Chinese ones that it has already
  rt      six files of the Chinese Windows RT 8.0 image: texts that 15063 no longer has

The files are Microsoft's: they stay on this computer and on the owner's card."""
import base64
import hashlib
import os
import pickle
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / 'windows-desktop')]
import deploy_media as media

CAB = ROOT / '.deps/windows-media/lp-15063-x86-zh-cn/lp_7fcf0963f5cfbb728cbe733c451d4f2f1456e6cf.cab'
CAB_SHA256 = 'f4af14361b6db059a3240eaf318889475c2d5db6162fcbcaf30d017dddb1dde5'
IMAGE = ROOT / '.deps/windows-media/15035-arm32/sources/install.wim'
RT = ROOT / '.deps/windows-media/surface-rt-80-cn/sources/Install.wim'
RT_FILES = ['/Windows/System32/zh-CN/' + n + '.mui' for n in ('ActionCenterCPL.dll', 'AppXDeploymentClient.dll', 'hcproviders.dll', 'ieframe.dll', 'shell32.dll', 'wer.dll')]
WORK = ROOT / 'build/windows-triad-r7/zh-cn-1/work'
VARIABLES = {
    'runtime.system32': '/Windows/System32', 'runtime.system': '/Windows/System32', 'runtime.drivers': '/Windows/System32/drivers', 'runtime.wbem': '/Windows/System32/wbem',
    'runtime.windows': '/Windows', 'runtime.systemroot': '/Windows', 'runtime.windir': '/Windows', 'runtime.help': '/Windows/Help', 'runtime.inf': '/Windows/INF',
    'runtime.fonts': '/Windows/Fonts', 'runtime.apppatch': '/Windows/AppPatch', 'runtime.programfiles': '/Program Files', 'runtime.commonfiles': '/Program Files/Common Files',
    'runtime.programdata': '/ProgramData', 'runtime.startmenu': '/ProgramData/Microsoft/Windows/Start Menu', 'runtime.public': '/Users/Public', 'runtime.bootdrive': ''}


def need(condition, message):
    if not condition:
        raise SystemExit(message)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def once(folder, make):
    """Fill a folder one time; a folder left over from a broken run is an error."""
    if (folder / '.complete').exists():
        return folder
    need(not folder.exists(), f'{folder} is not complete; delete it and start again')
    folder.mkdir(parents=True)
    make(folder)
    (folder / '.complete').touch()
    return folder


# ---- the language pack ----------------------------------------------------------------------------------
def local(tag):
    return tag.rsplit('}', 1)[-1]


def place(folder, name):
    m = re.match(r'\$\(([^)]+)\)\\?(.*)', folder or '')
    if not m:
        return None
    start = VARIABLES.get(m[1].lower())
    return start if start is None else re.sub('/+', '/', f'{start}/{m[2]}/{name}'.replace('\\', '/'))


def component(manifest):
    """One component: [(place in Windows or None, file, language, component)] after comparing every file with the SHA-256 in the manifest"""
    root = ET.fromstring(manifest.read_bytes())
    who = next(dict(e.attrib) for e in root.iter() if local(e.tag) == 'assemblyIdentity')
    folder, out = manifest.with_suffix(''), []
    have = {p.relative_to(folder).as_posix().lower(): p for p in folder.rglob('*') if p.is_file()} if folder.is_dir() else {}
    for e in root:
        if local(e.tag) != 'file':
            continue
        name = e.get('name')
        source = have.get(name.replace('\\', '/').lower())
        need(source, f'{manifest.name}: {name} is not in the pack')
        want = next(c.text for c in e.iter() if local(c.tag) == 'DigestValue')
        need(base64.b64encode(hashlib.sha256(source.read_bytes()).digest()).decode() == want, f'{manifest.name}: {name} is not the file of the manifest')
        out.append((place(e.get('destinationPath'), name), str(source), who.get('language'), manifest.stem))
    return out


def pack(work=WORK):
    """({place in lower case: (file, place, language)}, [files without a place: (file, language, component)])"""
    def unpack(folder):
        need(sha256(CAB) == CAB_SHA256, 'the language pack is another file')
        subprocess.run(['cabextract', '-q', '-d', str(folder), str(CAB)], check=True, stdout=subprocess.DEVNULL)
    folder = once(work / 'pack', unpack)
    placed, loose = defaultdict(list), []
    with ProcessPoolExecutor(6) as pool:
        for rows in pool.map(component, sorted(folder.glob('*.manifest')), chunksize=64):
            for where, file, language, name in rows:
                if where:
                    placed[where.lower()].append((file, where, language))
                else:
                    loose.append((file, language, name))
    return {k: v[0] for k, v in placed.items()}, loose


# ---- the images -----------------------------------------------------------------------------------------
def listing(work=WORK):
    """All files of the 15035 image outside of the component store: [path]"""
    def make(folder):
        files, path = [], None
        for line in media.run('wimlib-imagex', 'dir', IMAGE, 1, '--detailed').stdout.decode('utf-8', 'surrogateescape').splitlines():
            if line.startswith('Full Path'):
                path, attributes = line[line.index('"') + 1:line.rindex('"')], 0
            elif line.startswith('Attributes '):
                attributes = int(line.split('=')[1], 16)
            elif line.startswith('Uncompressed size') and not attributes & 0x10 and not path.startswith('/Windows/WinSxS/'):
                files.append((path, int(line.split('=')[1].split()[0])))
        (folder / 'files.pkl').write_bytes(pickle.dumps(files))
    return pickle.loads((once(work / 'listing', make) / 'files.pkl').read_bytes())


def extract(folder, wim, paths):
    names = folder / '.names'
    names.write_text(''.join(p + '\n' for p in paths), encoding='utf-8')
    media.run('wimlib-imagex', 'extract', wim, 1, '@' + str(names), '--dest-dir=' + str(folder), '--no-acls', '--preserve-dir-structure', '--no-attributes')


def in_folder(work, name, wim, paths):
    folder = once(work / name, lambda f: extract(f, wim, paths))
    out = {p: folder / p.lstrip('/') for p in paths}
    need(all(f.is_file() for f in out.values()), f'{name}: files are missing')
    return out


def is_english(path):
    return bool(re.search(r'(^|[/_.\-])en-us([/_.\-]|$)', path, re.I) or re.search(r'/(assembly|Microsoft\.NET)/.*_en_', path))


def image(work=WORK):
    """(all paths, {English path: file}, {path that is Chinese already})"""
    files = listing(work)
    english = in_folder(work, 'english', IMAGE, [p for p, size in files if size and is_english(p)])
    return [p for p, _ in files], english, {p for p, _ in files if re.search(r'(^|[/_.\-])(zh-cn|zh-hans)([/_.\-]|$)|/0804/', p, re.I)}


def rt(work=WORK):
    return {Path(p).name: f for p, f in in_folder(work, 'rt', RT, RT_FILES).items()}


if __name__ == '__main__':
    placed, loose = pack()
    paths, english, chinese = image()
    print(len(placed), 'files of the pack with a place,', len(loose), 'without;', len(paths), 'files in the image,', len(english), 'English ones,', len(chinese), 'Chinese ones;', len(rt()), 'of RT')
    print(Counter(Path(p).suffix.lower() for p in english).most_common(12))

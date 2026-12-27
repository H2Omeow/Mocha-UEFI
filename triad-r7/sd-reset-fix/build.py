#!/usr/bin/python3 -B
"""Build the TF card's host driver with reset-fix.patch. Host only: signs nothing, writes no card.

windows-desktop/sdmmc3-driver/ stays as it is; other receipts pin it. Its own build.py compiles temporary copies here:
  known   the pinned source as build_pio_1m_15035.py takes it. It must give exactly the file which that script recorded
  card    with card-0.2.1.0.patch. It must be the driver 0.2.1.0 on the card now, byte for byte but for the signature
  half    with reset-fix.patch, but without its part in MochaCompleteLocked: what the wireless host has. For the tests only
  fixed   with reset-fix.patch: the result
So nothing but the patch can be the difference between the card's driver and the result.

--write CARD_FILES puts the result in build/windows-triad-r7/sd-reset-fix-1 and creates receipt.json, once each.
CARD_FILES holds the three files of package 0.2.1.0, taken from the unpacked backup of the card.
--verify builds again and compares with both. The builds take half a minute; making the empty Wine folder for them takes
two to five more, because Wine copies 1.6 GB into it. --wine FOLDER uses one that exists; the result must be the same.
"""
import argparse
import difflib
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pefile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DRIVER = 'windows-desktop/sdmmc3-driver'
sys.path.insert(0, str(ROOT / DRIVER))
import build_pio_1m_15035 as recipe                             # noqa: E402
base, need = recipe.base, recipe.base.require
OUT = ROOT / 'build/windows-triad-r7/sd-reset-fix-1'
RECEIPT = HERE / 'receipt.json'
CARD_PATCH, FIX_PATCH = HERE / 'card-0.2.1.0.patch', HERE / 'reset-fix.patch'
KNOWN = '6b092beea2146e8f43b824fba2aa563e6c9824d022ce49246ba2bff37e45342c'      # recipe.COMPAT_OUTPUT / 'mochasd3.sys'
CARD = {'MOCHASD3.INF': 'ac883b50bbc1fc7499fc82d5d9e0f61c63fb01ba98c2e682caff88c695e2305e',
        'mochasd3.cat': '3d9028e2949357ca93646f2b3b003e8201ea80049d95e39427ed62a50459c4db',
        'mochasd3.sys': '444cae0c9959272999ef6ba8e8fdac1081118cf1fb7f265643d8c6a7ec65f1fe'}
SOURCES = ('mochasd3.c', 'mocha_clock.c', 'sample_helpers.c')
CHANGED = {'card': ['mochasd3.c', 'test_driver.py', 'test_pio_path_15035.py'], 'fixed': ['mochasd3.c', 'test_driver.py', 'test_pio_path_15035.py']}
GUARD = ('    /* Only the port\'s own request timer', '    if (s->TransferRequest == r && (!s->Remaining'), ('if (!expired) SdPortCompleteRequest', 'SdPortCompleteRequest')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def tree(root, *patches):
    """The project as the tests see it: a real copy of the driver's folder, links to all the rest."""
    (root / 'windows-desktop').mkdir(parents=True)
    for top in (ROOT, ROOT / 'windows-desktop'):
        for entry in top.iterdir():
            if entry.name not in ('windows-desktop', 'sdmmc3-driver'):
                (root / entry.relative_to(ROOT)).symlink_to(entry)
    folder = root / DRIVER
    shutil.copytree(ROOT / DRIVER, folder, ignore=shutil.ignore_patterns('__pycache__'))
    for patch in patches:
        subprocess.run(['git', 'apply', '--whitespace=error', patch], cwd=root, check=True)
    return folder


def without_guard(source):
    """reset-fix.patch as far as the wireless host has it."""
    (begin, end), (new, old) = GUARD
    need(source.count(begin) == source.count(end) == source.count(new) == 1, 'the part of the patch in MochaCompleteLocked')
    a, b = source.index(begin), source.index(end)
    return (source[:a] + source[b:]).replace(new, old)


def trees(work):
    """{build: folder with its sources and tests}"""
    out = {name: tree(work / name, *patches) for name, patches in
           (('known', ()), ('card', (CARD_PATCH,)), ('half', (CARD_PATCH, FIX_PATCH)), ('fixed', (CARD_PATCH, FIX_PATCH)))}
    for name, folder in out.items():
        changed = sorted(p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file() and p.read_bytes() != (ROOT / DRIVER / p.relative_to(folder)).read_bytes())
        need(changed == CHANGED.get('card' if name == 'half' else name, []), f'{name}: the patches changed {changed}')
    shutil.rmtree(out['known'])
    recipe.prepare_sources(out['known'], *recipe.BOARD_SOURCES['tegra124-compat'])
    (out['half'] / 'mochasd3.c').write_text(without_guard((out['half'] / 'mochasd3.c').read_text()))
    return out


def wine_folder(work, existing):
    """One for all builds. On a busy computer it takes longer than native_build would wait."""
    if existing:
        (work / 'wine').symlink_to(existing.resolve(strict=True))
        return
    env = dict(os.environ, WINEPREFIX=str(work / 'wine'), WINEARCH='win64', WINEDEBUG='-all', WINEDLLOVERRIDES='mscoree,mshtml=',
               XDG_DATA_HOME=str(work / 'xdg'), XDG_CACHE_HOME=str(work / 'cache'))
    (work / 'xdg/applications').mkdir(parents=True)
    subprocess.run(['wine', 'cmd', '/c', 'exit'], env=env, check=True, timeout=900, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(['wineserver', '-w'], env=env, check=True, timeout=300)


def compile_all(work, folders, wine):
    """{build: (driver, linker map, symbols)}"""
    sample, library = base.inputs(base.CACHE, fetch=False)
    base.verified_inputs()
    wine_folder(work, wine)
    out = {}
    for name, folder in folders.items():
        place = work / ('build-' + name)
        place.mkdir()
        (place / 'wine').symlink_to(work / 'wine')
        image, symbols = base.native_build(place, sample, library, source_dir=folder)
        out[name] = image, (place / 'mochasd3.map').read_bytes(), symbols
    return out


def unsigned(data):
    """Without the signature, its entry in the header and the checksum, which signing changes as well."""
    header = pefile.PE(data=data, fast_load=True).OPTIONAL_HEADER
    entry = header.DATA_DIRECTORY[4]
    plain = bytearray(data[:entry.VirtualAddress] if entry.VirtualAddress else data)
    plain[entry.get_file_offset():entry.get_file_offset() + 8] = bytes(8)
    plain[header.get_file_offset() + 64:header.get_file_offset() + 68] = bytes(4)
    return bytes(plain)


def imports(data):
    pe = pefile.PE(data=data)
    header = pe.OPTIONAL_HEADER
    need((pe.FILE_HEADER.Machine, header.Magic, header.Subsystem) == (0x1c4, 0x10b, 1), 'not a native ARMNT driver')
    need(header.DllCharacteristics & 0x41c0 == 0x41c0 and not header.DATA_DIRECTORY[4].Size, 'image flags or a signature')
    return {module.dll.decode().lower(): sorted(s.name.decode() for s in module.imports) for module in pe.DIRECTORY_ENTRY_IMPORT}


def build(work, card_files, wine):
    card = {name: (card_files / name).read_bytes() for name in CARD}
    need({name: sha(data) for name, data in card.items()} == CARD, 'not the files on the card')
    folders = trees(work / 'trees')
    built = compile_all(work, folders, wine)
    recorded = (recipe.COMPAT_OUTPUT / 'mochasd3.sys').read_bytes()
    need(sha(recorded) == KNOWN and built['known'][0] == recorded, 'without a patch it is not the file which build_pio_1m_15035.py recorded')
    need(unsigned(built['card'][0]) == unsigned(card['mochasd3.sys']) != unsigned(built['known'][0]), 'with card-0.2.1.0.patch it is not the driver on the card')
    need(imports(built['card'][0]) == imports(built['fixed'][0]) == imports(built['half'][0]), 'the fix needs other functions of Windows')
    code = [(folders[name] / 'mochasd3.c').read_text().splitlines(keepends=True) for name in ('card', 'fixed')]
    lines = [x for x in difflib.unified_diff(*code, n=0) if x[0] in '+-' and x[:3] not in ('+++', '---')]
    files = {'mochasd3.sys': built['fixed'][0], 'mochasd3.map': recipe.map_contents(built['fixed'][1])}
    for name in ('card', 'half'):
        files[f'control/{name}.sys'], files[f'control/{name}.map'] = built[name][0], recipe.map_contents(built[name][1])
    files.update({'card/' + name: data for name, data in card.items()})
    receipt = dict(label='离线', what='unsigned mochasd3.sys for the TF card, 0.2.1.0 with reset-fix.patch', signed=False, on_card=False, on_board=False,
                   sha256=sha(built['fixed'][0]), bytes=len(built['fixed'][0]),
                   without_patches=dict(sha256=sha(built['known'][0]), same_as=(recipe.COMPAT_OUTPUT / 'mochasd3.sys').relative_to(ROOT).as_posix()),
                   with_card_patch=dict(sha256=sha(built['card'][0]), without_checksum_sha256=sha(unsigned(built['card'][0])), same_as='the driver on the card, without its signature and checksum'),
                   lines_changed_in_mochasd3_c=dict(added=sum(x[0] == '+' for x in lines), removed=sum(x[0] == '-' for x in lines)),
                   symbols={name: built[name][2] for name in ('card', 'half', 'fixed')}, files={name: sha(data) for name, data in files.items()},
                   patches_sha256={p.name: sha(p.read_bytes()) for p in (CARD_PATCH, FIX_PATCH)},
                   sources_sha256={name: {'pinned': sha((ROOT / DRIVER / name).read_bytes()), **{b: sha((folders[b] / name).read_bytes()) for b in ('card', 'half', 'fixed')}}
                                   for name in (*SOURCES, 'test_driver.py', 'test_pio_path_15035.py')},
                   build_py_sha256=sha(Path(__file__).read_bytes()))
    return files, receipt


def compare(files, receipt, out, record):
    """This build with the recorded one. LINK writes the addresses of the exception records into its map before it sorts
    them, or, about once in ten times, after that. The driver is the same, so these rows are left out of the comparison."""
    rows = lambda data: [row for row in data.splitlines() if b' $pdata' not in row]
    need(sorted(p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file()) == sorted(files), 'other files in ' + out.name)
    for name, data in files.items():
        old = (out / name).read_bytes()
        need(rows(old) == rows(data) if name.endswith('.map') else old == data, f'{name} differs from this build')
        receipt['files'][name] = sha(old)
    need(json.loads(record.read_text()) == receipt, 'receipt.json differs from this build')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', type=Path, metavar='CARD_FILES')
    mode.add_argument('--verify', action='store_true')
    ap.add_argument('--wine', type=Path, metavar='FOLDER')
    args = ap.parse_args()
    if args.write:
        need(not OUT.exists() and not RECEIPT.exists(), 'output or receipt exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-sd-reset-fix-') as tmp:
        files, receipt = build(Path(tmp), args.write or OUT / 'card', args.wine)
    if args.write:
        for name, data in files.items():
            (OUT / name).parent.mkdir(parents=True, exist_ok=True)
            (OUT / name).write_bytes(data)
        RECEIPT.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n')
    else:
        compare(files, receipt, OUT, RECEIPT)
    print('mochasd3.sys', receipt['sha256'], receipt['bytes'])
    print('OK')


if __name__ == '__main__':
    main()

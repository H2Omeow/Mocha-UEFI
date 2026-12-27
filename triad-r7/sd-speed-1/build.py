#!/usr/bin/python3 -B
"""Build the TF card's host driver with the faster transfers. Host only: signs nothing, writes no card.

The driver is the repaired one, triad-r7/sd-reset-fix, with speed.patch on top. windows-desktop/sdmmc3-driver/ stays as it is;
the patches are applied to temporary copies, as there. Two builds:
  before  the repaired driver. It must be exactly the file in build/windows-triad-r7/sd-reset-fix-1, byte for byte
  speed   with speed.patch: the result
So nothing but the patch can be the difference between them. The result may import a few more functions of Windows, and every
one of them must be there in the files of 15035.

--write puts the result in build/windows-triad-r7/sd-speed-1 and creates receipt.json, once each.
--verify builds again and compares with both. The builds take less than half a minute; making the empty Wine folder for them
takes one to five minutes more. --wine FOLDER uses one that exists; the result must be the same.
"""
import argparse
import difflib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

import pefile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
_spec = importlib.util.spec_from_file_location('mocha_sd_reset_build', ROOT / 'triad-r7/sd-reset-fix/build.py')
fix = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fix)
need, sha = fix.need, fix.sha
OUT, RECEIPT, PATCH = ROOT / 'build/windows-triad-r7/sd-speed-1', HERE / 'receipt.json', HERE / 'speed.patch'
REPAIRED = 'e02b6432e010c03a8bebe616d3e6c31a927c2f3c9c26fead3d89215ea8463093'
WINDOWS = ROOT / 'build/win15035-idle-check.3nBYD9X5'
SYSTEM = ('hal.dll', 'ntoskrnl.exe', 'sdport.sys')
MORE = {'ntoskrnl.exe': ['IoAllocateErrorLogEntry', 'IoWriteErrorLogEntry', 'KeQueryInterruptTimePrecise', 'MmAllocateContiguousMemorySpecifyCache',
                         'MmFreeContiguousMemorySpecifyCache', 'MmGetPhysicalAddress', 'ZwClose', 'ZwOpenKey', 'ZwQueryValueKey']}
CHANGED = ['mochasd3.c', 'test_driver.py']


def exports(name):
    pe = pefile.PE(str(WINDOWS / name), fast_load=True)
    pe.parse_data_directories([pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_EXPORT']])
    return {e.name.decode() for e in pe.DIRECTORY_ENTRY_EXPORT.symbols if e.name}


def trees(work):
    """{build: folder with its sources and tests}"""
    out = {'before': fix.tree(work / 'before', fix.CARD_PATCH, fix.FIX_PATCH), 'speed': fix.tree(work / 'speed', fix.CARD_PATCH, fix.FIX_PATCH, PATCH)}
    changed = sorted(p.relative_to(out['speed']).as_posix() for p in out['speed'].rglob('*')
                     if p.is_file() and p.read_bytes() != (out['before'] / p.relative_to(out['speed'])).read_bytes())
    need(changed == CHANGED, f'speed.patch changed {changed}')
    return out


def build(work, wine):
    folders = trees(work / 'trees')
    built = fix.compile_all(work, folders, wine)
    repaired = (fix.OUT / 'mochasd3.sys').read_bytes()
    need(sha(repaired) == REPAIRED and built['before'][0] == repaired, 'without speed.patch it is not the repaired driver')
    before, after = fix.imports(built['before'][0]), fix.imports(built['speed'][0])
    need({dll: sorted(set(names) - set(before.get(dll, []))) for dll, names in after.items() if set(names) - set(before.get(dll, []))} == MORE and
         all(set(names) <= set(after.get(dll, [])) for dll, names in before.items()), f'imports: {after}')
    need(sorted(after) == list(SYSTEM), f'imports from {sorted(after)}')
    for dll, names in after.items():
        need(not set(names) - exports(dll), f'{dll} of 15035 has no {set(names) - exports(dll)}')
    code = [(folders[name] / 'mochasd3.c').read_text().splitlines(keepends=True) for name in ('before', 'speed')]
    lines = [x for x in difflib.unified_diff(*code, n=0) if x[0] in '+-' and x[:3] not in ('+++', '---')]
    image, mapping, symbols = built['speed']
    files = {'mochasd3.sys': image, 'mochasd3.map': fix.recipe.map_contents(mapping)}
    receipt = dict(label='离线', what='unsigned mochasd3.sys for the TF card: the repaired driver with speed.patch', signed=False, on_card=False, on_board=False, ran_in_windows=False,
                   sha256=sha(image), bytes=len(image), registry_value='Speed (REG_DWORD) in the key of the service mochasd3; without it the driver works as before',
                   without_speed_patch=dict(sha256=sha(built['before'][0]), same_as=(fix.OUT / 'mochasd3.sys').relative_to(ROOT).as_posix()),
                   lines_changed_in_mochasd3_c=dict(added=sum(x[0] == '+' for x in lines), removed=sum(x[0] == '-' for x in lines)),
                   more_functions_of_windows=MORE, files_of_15035_sha256={name: sha((WINDOWS / name).read_bytes()) for name in SYSTEM},
                   symbols=symbols, files={name: sha(data) for name, data in files.items()},
                   patches_sha256={p.relative_to(ROOT).as_posix(): sha(p.read_bytes()) for p in (fix.CARD_PATCH, fix.FIX_PATCH, PATCH)},
                   sources_sha256={name: {b: sha((folders[b] / name).read_bytes()) for b in ('before', 'speed')} for name in (*fix.SOURCES, 'test_driver.py')},
                   build_py_sha256=sha(Path(__file__).read_bytes()), helper_build_py_sha256=sha(Path(fix.__file__).read_bytes()))
    return files, receipt


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    ap.add_argument('--wine', type=Path, metavar='FOLDER')
    args = ap.parse_args()
    need(not (args.write and (OUT.exists() or RECEIPT.exists())), 'output or receipt exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-sd-speed-') as tmp:
        files, receipt = build(Path(tmp), args.wine)
    if args.write:
        OUT.mkdir(parents=True)
        for name, data in files.items():
            (OUT / name).write_bytes(data)
        RECEIPT.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n')
    else:
        fix.compare(files, receipt, OUT, RECEIPT)
    print('mochasd3.sys', receipt['sha256'], receipt['bytes'])
    print('OK')


if __name__ == '__main__':
    main()
